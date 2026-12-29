package disposable

import (
	"os"
	"testing"
)

func TestDiskRequiresCanonicalDirectory(t *testing.T) {
	dir := t.TempDir()
	if err := os.Symlink(dir, dir+"/link"); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(dir+"/file", nil, 0600); err != nil {
		t.Fatal(err)
	}
	host := localHost{}
	for _, path := range []string{dir + "/file", dir + "/link", dir + "/../", "relative"} {
		if _, _, err := host.Disk(path); err == nil {
			t.Errorf("accepted %q", path)
		}
	}
	if _, _, err := host.Disk("/"); err != nil {
		t.Fatal(err)
	}
}
