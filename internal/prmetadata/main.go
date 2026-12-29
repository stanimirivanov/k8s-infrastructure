// Command prmetadata reads the event as data using only trusted base code.
package main

import (
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"strings"

	"github.com/yuin/goldmark"
	"github.com/yuin/goldmark/ast"
	"github.com/yuin/goldmark/text"
)

func main() {
	raw, err := os.ReadFile(os.Getenv("GITHUB_EVENT_PATH"))
	if err != nil || !validEvent(raw) {
		fmt.Fprintln(os.Stderr, "Expected a pull request event with a visible closing issue reference.")
		os.Exit(1)
	}
}

var closing = regexp.MustCompile(`(?i)\b(?:closes?|fix(?:es)?|resolves?)\s+(?:(?:[a-z0-9_.-]+/[a-z0-9_.-]+)?#|https://github\.com/[a-z0-9_.-]+/[a-z0-9_.-]+/issues/)[1-9][0-9]*($|[\s.,;:)])`)
var codeTag = regexp.MustCompile(`(?i)^<(/?)code(?:\s|>)`)

func validEvent(raw []byte) bool {
	var event struct {
		PR struct {
			Body string
			User struct{ Login string }
		} `json:"pull_request"`
	}
	if json.Unmarshal(raw, &event) != nil {
		return false
	}
	if event.PR.User.Login == "dependabot[bot]" {
		return true
	}
	source := []byte(event.PR.Body)
	doc := goldmark.DefaultParser().Parse(text.NewReader(source))
	// Keep emphasis and link labels in prose, but never join references
	// across blocks, literal examples, HTML or image descriptions.
	var prose strings.Builder
	inCode := false
	ast.Walk(doc, func(n ast.Node, enter bool) (ast.WalkStatus, error) {
		if !enter {
			return ast.WalkContinue, nil
		}
		if n.Type() == ast.TypeBlock {
			// End a complete reference with whitespace, then prevent a
			// keyword from matching an issue number in the next block.
			prose.WriteByte('\n')
			prose.WriteByte(0)
			inCode = false
		}
		switch v := n.(type) {
		case *ast.CodeSpan, *ast.Image:
			prose.WriteByte(0)
			return ast.WalkSkipChildren, nil
		case *ast.RawHTML:
			if tag := codeTag.FindSubmatch(v.Segments.Value(source)); tag != nil {
				inCode = len(tag[1]) == 0
			}
			prose.WriteByte(0)
		case *ast.AutoLink:
			if !inCode {
				prose.Write(v.Label(source))
			}
		case *ast.Text:
			if !inCode {
				prose.Write(v.Value(source))
				if v.SoftLineBreak() || v.HardLineBreak() {
					prose.WriteByte(' ')
				}
			}
		}
		return ast.WalkContinue, nil
	})
	return closing.MatchString(prose.String())
}
