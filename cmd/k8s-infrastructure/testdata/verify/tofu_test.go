package verify

import (
	"archive/zip"
	"bytes"
	"context"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

// Only the reviewed plan fixtures may reach the provider. Never initialize
// a working checkout or inherit state, CLI overrides or daemon settings.
func TestOfflineTofu(t *testing.T) {
	const tofuDigest = "c1f0d6b34d8328f963d3b1ad10896fae30a6c6890596190ffef477dab991090f"
	const providerDigest = "7c9d7a8817d0a3293e4a358d9ab88f16c69ef13c6479130e5a790c0b2d1a4e46"
	const provider = "registry.terraform.io/elioseverojunior/kind"
	home := t.TempDir()
	tools := os.Getenv("K484_TOOLS")
	if !filepath.IsAbs(tools) {
		t.Fatal("need staged inputs")
	}
	raw := verified(t, tools+"/"+tofuDigest, tofuDigest)
	archive, err := zip.NewReader(bytes.NewReader(raw), int64(len(raw)))
	if err != nil {
		t.Fatal(err)
	}
	file, err := archive.Open("tofu")
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	binary, err := io.ReadAll(io.LimitReader(file, 128<<20))
	if err != nil || len(binary) >= 128<<20 {
		t.Fatal("invalid tofu executable")
	}
	if err := os.WriteFile(home+"/tofu", binary, 0500); err != nil {
		t.Fatal(err)
	}
	mirror := home + "/mirror"
	if err := os.MkdirAll(mirror+"/"+provider, 0700); err != nil {
		t.Fatal(err)
	}
	writeFixture(t, mirror+"/"+provider+"/terraform-provider-kind_0.0.4_linux_amd64.zip", verified(t, tools+"/"+providerDigest, providerDigest))
	config := fmt.Sprintf("provider_installation {\n filesystem_mirror {\n path = %q\n include = [%q]\n }\n}\n", mirror, provider)
	writeFixture(t, home+"/config", []byte(config))
	for _, name := range []string{"iac-pilot", "kind-baseline", "kind-recovery-qualification", "kind-perfeng-checkout"} {
		t.Run(name, func(t *testing.T) {
			dir := t.TempDir()
			files := []string{".terraform.lock.hcl", "main.tf", "substrate.tftest.hcl"}
			if name == "iac-pilot" {
				files = append(files, "profiles/pilot-74/target.auto.tfvars", "profiles/retained-434/retained-lifecycle.tf", "profiles/retained-434/target.auto.tfvars")
			}
			for _, file := range files {
				path := "clusters/local-kind/" + name + "/" + file
				cmd := exec.Command("git", "show", base+":"+path)
				cmd.Dir = root
				frozen, err := cmd.Output()
				if err != nil {
					t.Fatal(err)
				}
				data, err := os.ReadFile(root + path)
				if err != nil || !bytes.Equal(frozen, data) {
					t.Fatal("unreviewed fixture", path)
				}
				if err := os.MkdirAll(filepath.Dir(dir+"/"+file), 0700); err != nil {
					t.Fatal(err)
				}
				writeFixture(t, dir+"/"+file, data)
			}
			for _, args := range [][]string{{"init", "-backend=false", "-lockfile=readonly", "-input=false"}, {"fmt", "-check", "-recursive"}, {"validate"}, {"test"}} {
				ctx, cancel := context.WithTimeout(t.Context(), 2*time.Minute)
				cmd := exec.CommandContext(ctx, home+"/tofu", args...)
				cmd.Dir = dir
				cmd.Env = []string{"HOME=" + home, "PATH=" + home, "CHECKPOINT_DISABLE=1", "TF_CLI_CONFIG_FILE=" + home + "/config", "TF_DATA_DIR=" + dir + "/data", "DOCKER_HOST=unix://" + home + "/no-docker.sock", "KUBECONFIG=" + home + "/no-kubeconfig", "TMPDIR=" + home}
				out, err := cmd.CombinedOutput()
				cancel()
				if err != nil {
					t.Fatalf("%s: %v\n%s", args[0], err, out)
				}
				if args[0] == "test" {
					t.Log(string(out))
				}
			}
		})
	}
}
