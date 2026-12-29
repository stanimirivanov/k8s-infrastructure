package disposable

import (
	"errors"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"

	"github.com/stanimirivanov/deployment-primitives/custody"
	"github.com/stanimirivanov/deployment-primitives/strictjson"
)

func private(_ string, i fs.FileInfo) error {
	mode := os.FileMode(0600)
	if i.IsDir() {
		mode = 0700 | os.ModeDir
	}
	if i.Sys().(*syscall.Stat_t).Uid != uint32(os.Geteuid()) || i.Mode() != mode {
		return custody.ErrUnsafe
	}
	return nil
}

// Pin every directory component without following even an intermediate link.
func directory(path string) (*os.Root, error) {
	if path == "/" {
		return os.OpenRoot("/")
	}
	if !filepath.IsAbs(path) || filepath.Clean(path) != path {
		return nil, custody.ErrUnsafe
	}
	f, err := os.Open("/")
	if err != nil {
		return nil, err
	}
	for _, part := range strings.Split(path[1:], "/") {
		fd, err := syscall.Openat(int(f.Fd()), part, syscall.O_DIRECTORY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
		f.Close()
		if err != nil {
			return nil, err
		}
		f = os.NewFile(uintptr(fd), part)
	}
	defer f.Close()
	return os.OpenRoot("/proc/self/fd/" + strconv.Itoa(int(f.Fd())))
}

func read(root *os.Root, name string, limit int64, policy custody.Policy) ([]byte, error) {
	f, err := custody.OpenRegular(root, name, policy)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	raw, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(raw)) > limit {
		return nil, custody.ErrUnsafe
	}
	return raw, f.Check()
}

func selected(path string) (Target, *os.Root, error) {
	root, err := directory(filepath.Dir(path))
	if err != nil {
		return Target{}, nil, err
	}
	raw, err := read(root, "selection.toml", SelectionLimit, private)
	if err != nil {
		root.Close()
		return Target{}, nil, err
	}
	t, err := ParseSelection(path, raw)
	if err != nil {
		root.Close()
		return Target{}, nil, err
	}
	return t, root, nil
}

func stateNames(root *os.Root) ([]string, error) {
	info, err := root.Lstat(".local")
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil || !info.IsDir() || private("", info) != nil {
		return nil, custody.ErrUnsafe
	}
	d, err := root.Open(".local")
	if err != nil {
		return nil, err
	}
	defer d.Close()
	actual, err := d.Stat()
	if err != nil || !os.SameFile(info, actual) {
		return nil, custody.ErrChanged
	}
	names, err := d.Readdirnames(4)
	if err == io.EOF {
		return nil, nil
	}
	return names, err
}

func Preview(path string) (map[string]any, error) {
	t, root, err := selected(path)
	if err != nil {
		return nil, err
	}
	defer root.Close()
	names, err := stateNames(root)
	if err != nil {
		return nil, err
	}
	if len(names) == 0 {
		return t.Preview(false), nil
	}
	name := func(s string) string { return ".local/" + t.StateName(s) }
	if len(names) != 3 {
		return nil, custody.ErrUnsafe
	}
	kube, err := custody.OpenRegular(root, name("kubeconfig"), private)
	if err != nil {
		return nil, err
	}
	defer kube.Close()
	raw, err := read(root, name("owner.json"), 16384, private)
	if err != nil {
		return nil, err
	}
	owner, err := strictjson.DecodeObject(raw, strictjson.Limits{MaxBytes: 16384, MaxDepth: 8})
	if err != nil {
		return nil, err
	}
	config, err := read(root, name("kind.yaml"), 65536, private)
	if err != nil {
		return nil, err
	}
	matching, err := t.ValidateOwner(names, owner, config)
	if err != nil {
		return nil, err
	}
	return t.Preview(matching), kube.Check()
}
