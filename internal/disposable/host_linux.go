package disposable

import (
	"bufio"
	"context"
	"fmt"
	"io/fs"
	"os"
	"os/exec"
	"syscall"
	"time"
	"unicode/utf8"

	"github.com/stanimirivanov/deployment-primitives/process"
)

type localHost struct {
	state         *os.Root
	dockerContext string
}

func (h localHost) Run(ctx context.Context, args []string) (string, error) {
	path, err := exec.LookPath(args[0])
	if err != nil {
		return "", err
	}
	file, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NONBLOCK, 0)
	if err != nil {
		return "", err
	}
	defer file.Close()
	env := []string{"DOCKER_CONTEXT=" + h.dockerContext, "KIND_EXPERIMENTAL_PROVIDER=docker", "KUBECONFIG=/dev/null"}
	for _, key := range []string{"HOME", "PATH", "DOCKER_CONFIG", "XDG_RUNTIME_DIR"} {
		if value, ok := os.LookupEnv(key); ok {
			env = append(env, key+"="+value)
		}
	}
	spec := process.Spec{Executable: file, Timeout: 8 * time.Second, Cleanup: time.Second, MaxStdout: 1 << 20, MaxStderr: 1 << 20}
	result, err := process.Run(ctx, spec.WithInvocation(args, "/", env, nil))
	if err != nil {
		return "", err
	}
	raw := result.Stdout()
	if !utf8.Valid(raw) {
		return "", fs.ErrInvalid
	}
	return string(raw), nil
}

func (localHost) AvailableMemory() (int64, error) {
	file, err := os.Open("/proc/meminfo")
	if err != nil {
		return 0, err
	}
	defer file.Close()
	lines := bufio.NewScanner(file)
	for lines.Scan() {
		var kb int64
		if _, err := fmt.Sscanf(lines.Text(), "MemAvailable: %d kB", &kb); err == nil {
			return kb * 1024, nil
		}
	}
	return 0, fs.ErrInvalid
}

func (localHost) Disk(path string) (int64, bool, error) {
	var stat syscall.Statfs_t
	root, err := directory(path)
	if err != nil {
		return 0, false, err
	}
	defer root.Close()
	file, err := root.Open(".")
	if err != nil {
		return 0, false, err
	}
	defer file.Close()
	if err := syscall.Fstatfs(int(file.Fd()), &stat); err != nil {
		return 0, false, err
	}
	return int64(stat.Bavail) * stat.Bsize, stat.Files == 0 || stat.Ffree > 0, nil
}

func (h localHost) StateVacant(t Target) bool {
	d, err := h.state.Open(".")
	if err != nil {
		return false
	}
	defer d.Close()
	if syscall.Flock(int(d.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
		return false
	}
	info, err := d.Stat()
	current, e := os.Lstat(t.StateRoot)
	if err != nil || e != nil || !os.SameFile(info, current) {
		return false
	}
	names, err := stateNames(h.state)
	return err == nil && len(names) == 0
}

func (localHost) ListenerAvailable(t Target) bool {
	fd, err := syscall.Socket(syscall.AF_INET, syscall.SOCK_STREAM|syscall.SOCK_CLOEXEC, 0)
	if err != nil {
		return false
	}
	defer syscall.Close(fd)
	return syscall.Bind(fd, &syscall.SockaddrInet4{Port: t.HTTPSPort, Addr: [4]byte{127, 0, 0, 1}}) == nil
}
