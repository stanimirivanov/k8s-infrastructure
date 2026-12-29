package verify

import (
	"bytes"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// Build from the provider sources alone. Only the installed replay receives
// the recorded tool directory. The regular job also tests the uninstrumented binary.
func TestIndependentProvider(t *testing.T) {
	if !filepath.IsAbs(os.Getenv("K484_STORE")) {
		t.Fatal("full staged replay required")
	}
	dir := t.TempDir()
	must := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	for name, want := range locks {
		must(os.WriteFile(dir+"/"+name, verified(t, root+name, want), 0600))
	}
	const cli = "cmd/k8s-infrastructure"
	for _, path := range []string{"internal/cli", "internal/disposable", "clusters/local-kind/isolated-network-local"} {
		must(os.MkdirAll(dir+"/"+path, 0700))
		must(os.CopyFS(dir+"/"+path, os.DirFS(root+path)))
	}
	must(os.MkdirAll(dir+"/"+cli+"/testdata", 0700))
	for _, name := range []string{"main.go", "installed_test.go", "testdata/probe.go"} {
		data, err := os.ReadFile(root + cli + "/" + name)
		must(err)
		must(os.WriteFile(dir+"/"+cli+"/"+name, data, 0600))
	}
	t.Setenv("GOWORK", "off")
	t.Setenv("GOFLAGS", "-mod=readonly -buildvcs=false")
	t.Setenv("GOPROXY", "off")
	t.Setenv("GONOPROXY", "none")
	t.Setenv("GOTOOLCHAIN", "local")
	run := func(args ...string) []byte {
		t.Helper()
		cmd := exec.CommandContext(t.Context(), "go", args...)
		cmd.Dir = dir
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("go %v: %v\n%s", args, err, out)
		}
		return out
	}
	counts := dir + "/counts"
	must(os.Mkdir(counts, 0700))
	binary := dir + "/provider"
	run("build", "-cover", "-covermode=count", "-o", binary, "./"+cli)
	run("test", "-count=1", "-cover", "-covermode=count", "./internal/...", "-args", "-test.gocoverdir="+counts)
	t.Setenv("K484_BINARY", binary)
	t.Setenv("K484_COVERDIR", counts)
	run("test", "-count=1", "./"+cli)
	run("tool", "covdata", "textfmt", "-i="+counts, "-o="+dir+"/profile")
	data, err := os.ReadFile(dir + "/profile")
	must(err)
	for _, pkg := range []string{cli, "internal/cli", "internal/disposable"} {
		measure(t, dir, pkg, data)
	}
}

type tally struct{ hit, total int }

func (c *tally) add(n, count int) {
	c.total += n
	if count > 0 {
		c.hit += n
	}
}
func (c tally) passes() bool { return c.total > 0 && 10*c.hit >= 9*c.total }
func TestThreshold(t *testing.T) {
	for _, c := range []tally{{}, {89, 100}, {8999, 10000}} {
		if c.passes() {
			t.Fatal(c)
		}
	}
	if !(tally{90, 100}).passes() {
		t.Fatal("refused restored floor")
	}
}

type pos struct{ line, col int }

// Go's count profile records the block evaluating the if condition up
// through the opening brace, and the true block separately. Their difference
// counts the false exit even when there is no explicit else.
func measure(t *testing.T, dir, pkg string, data []byte) {
	var statements, branches tally
	files, err := filepath.Glob(dir + "/" + pkg + "/*.go")
	if err != nil || len(files) == 0 {
		t.Fatal(pkg, err)
	}
	for _, name := range files {
		if strings.HasSuffix(name, "_test.go") {
			continue
		}
		start, end := map[pos]int{}, map[pos]int{}
		prefix := "github.com/stanimirivanov/k8s-infrastructure/" + pkg + "/" + filepath.Base(name) + ":"
		for line := range bytes.Lines(data) {
			text, ok := strings.CutPrefix(string(line), prefix)
			if !ok {
				continue
			}
			var a, b pos
			var n, count int
			if _, err := fmt.Sscanf(text, "%d.%d,%d.%d %d %d", &a.line, &a.col, &b.line, &b.col, &n, &count); err != nil {
				t.Fatal(err)
			}
			start[a], end[b] = count, count
			statements.add(n, count)
		}
		if len(start) == 0 {
			t.Fatal("unmeasured source", name)
		}
		fs := token.NewFileSet()
		file, err := parser.ParseFile(fs, name, nil, 0)
		if err != nil {
			t.Fatal(err)
		}
		lookup := func(m map[pos]int, p token.Pos) int {
			loc := fs.Position(p)
			n, ok := m[pos{loc.Line, loc.Column}]
			if !ok {
				t.Fatalf("unmeasured branch %s", loc)
			}
			return n
		}
		ast.Inspect(file, func(node ast.Node) bool {
			switch n := node.(type) {
			case *ast.IfStmt:
				if len(n.Body.List) == 0 {
					t.Fatal("empty conditional", fs.Position(n.Pos()))
				}
				total := lookup(end, n.Body.Lbrace)
				yes := lookup(start, n.Body.List[0].Pos())
				if yes > total {
					t.Fatal("inconsistent branch counts", fs.Position(n.Pos()))
				}
				branches.add(1, yes)
				branches.add(1, total-yes)
			case *ast.CaseClause:
				if len(n.Body) == 0 {
					t.Fatal("empty case", fs.Position(n.Pos()))
				}
				branches.add(1, lookup(start, n.Body[0].Pos()))
			case *ast.SelectStmt, *ast.TypeSwitchStmt:
				t.Fatal("unsupported branch", fs.Position(node.Pos()))
			case *ast.BlockStmt:
				for i, stmt := range n.List {
					var body *ast.BlockStmt
					switch loop := stmt.(type) {
					case *ast.RangeStmt:
						body = loop.Body
					case *ast.ForStmt:
						body = loop.Body
					default:
						continue
					}
					if len(body.List) == 0 || i+1 == len(n.List) {
						t.Fatal("unmeasurable loop", fs.Position(stmt.Pos()))
					}
					branches.add(1, lookup(start, body.List[0].Pos()))
					branches.add(1, lookup(start, n.List[i+1].Pos()))
				}
			}
			return true
		})
	}
	t.Log(pkg, "statements", statements, "branch exits", branches)
	if !statements.passes() || branches.total > 0 && !branches.passes() {
		t.Error(pkg, "below 90%")
	}
}
