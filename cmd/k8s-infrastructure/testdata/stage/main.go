// Stage public inputs for the installed replay only. Never linked into the CLI.
package main

import (
	"archive/tar"
	"compress/gzip"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"time"

	"github.com/stanimirivanov/k8s-infrastructure/internal/disposable"
)

type asset struct{ URL, SHA256 string }

func main() {
	if tools := os.Getenv("K484_TOOLS"); tools != "" {
		if err := stageTools(tools); err != nil {
			log.Fatal(err)
		}
	}
	if err := stage(os.Getenv("K484_STORE")); err != nil {
		log.Fatal(err)
	}
}

func stage(dest string) error {
	if err := os.Mkdir(dest, 0700); err != nil {
		return err
	}
	var network struct {
		Cilium, Gateway asset
		CiliumCRDs      []asset
	}
	var database struct{ Assets map[string]asset }
	var data = map[string][]byte{}
	for _, pin := range disposable.ReleaseDeclarations() {
		raw, err := os.ReadFile("clusters/local-kind/isolated-network-local/" + pin.Name)
		if err != nil || fmt.Sprintf("%x", sha256.Sum256(raw)) != pin.Digest {
			return fmt.Errorf("invalid declaration %s", pin.Name)
		}
		data[pin.Key] = raw
	}
	if err := json.Unmarshal(data["network"], &network); err != nil {
		return err
	}
	if err := json.Unmarshal(data["database"], &database); err != nil {
		return err
	}
	urls := map[string]string{}
	for _, a := range append(network.CiliumCRDs, network.Cilium, network.Gateway) {
		urls[a.SHA256] = a.URL
	}
	for _, a := range database.Assets {
		urls[a.SHA256] = a.URL
	}
	members, err := disposable.ReleaseMembers(data["network"], data["database"])
	if err != nil {
		return err
	}
	for _, member := range members {
		if err := download(dest, urls[member.Digest], member); err != nil {
			return err
		}
	}
	return nil
}

func download(dest, source string, m disposable.ReleaseMember) error {
	u, err := url.Parse(source)
	if err != nil || u.Scheme != "https" {
		return fmt.Errorf("invalid source")
	}
	client := http.Client{Timeout: 60 * time.Second, CheckRedirect: func(r *http.Request, via []*http.Request) error {
		if len(via) > 5 || r.URL.Scheme != "https" {
			return http.ErrUseLastResponse
		}
		return nil
	}}
	response, err := client.Get(source)
	if err != nil {
		return fmt.Errorf("cannot download %s", m.Digest)
	}
	defer response.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(response.Body, m.MaxBytes+1))
	if err != nil || response.StatusCode != 200 || int64(len(raw)) > m.MaxBytes || fmt.Sprintf("%x", sha256.Sum256(raw)) != m.Digest {
		return fmt.Errorf("invalid release member %s", m.Digest)
	}
	return os.WriteFile(dest+"/"+m.Digest, raw, 0600)
}

// Keep CI inputs separate from the provider store.
func stageTools(dir string) error {
	if err := os.Mkdir(dir, 0700); err != nil {
		return err
	}
	for _, pin := range []struct {
		url, digest string
		limit       int64
	}{
		{"https://raw.githubusercontent.com/argoproj/argo-cd/e258ee23c3e52266d407572f4bcdfe7d9ed36cb5/manifests/install.yaml", "9a87f2b3e14c278f12501eb0ef5c3955b27cf05370ca425381c6a908cf85a5c5", 2_000_000},
		{"https://github.com/opentofu/opentofu/releases/download/v1.13.10/tofu_1.13.10_linux_amd64.zip", "c1f0d6b34d8328f963d3b1ad10896fae30a6c6890596190ffef477dab991090f", 36_000_000},
		{"https://github.com/elioseverojunior/terraform-provider-kind/releases/download/v0.0.4/terraform-provider-kind_0.0.4_linux_amd64.zip", "7c9d7a8817d0a3293e4a358d9ab88f16c69ef13c6479130e5a790c0b2d1a4e46", 17_000_000},
	} {
		if err := download(dir, pin.url, disposable.ReleaseMember{Digest: pin.digest, MaxBytes: pin.limit}); err != nil {
			return err
		}
	}
	kubectl := disposable.ReleaseMember{Digest: "a2e984a18a0c063279d692533031c1eff93a262afcc0afdc517375432d060989", MaxBytes: 60000000}
	if err := download(dir, "https://dl.k8s.io/release/v1.35.0/bin/linux/amd64/kubectl", kubectl); err != nil {
		return err
	}
	if err := os.Rename(dir+"/"+kubectl.Digest, dir+"/kubectl"); err != nil {
		return err
	}
	if err := os.Chmod(dir+"/kubectl", 0500); err != nil {
		return err
	}
	helm := disposable.ReleaseMember{Digest: "70b2c30a19da4db264dfd68c8a3664e05093a361cefd89572ffb36f8abfa3d09", MaxBytes: 32 << 20}
	if err := download(dir, "https://get.helm.sh/helm-v4.1.4-linux-amd64.tar.gz", helm); err != nil {
		return err
	}
	file, err := os.Open(dir + "/" + helm.Digest)
	if err != nil {
		return err
	}
	defer file.Close()
	reader, err := gzip.NewReader(file)
	if err != nil {
		return err
	}
	defer reader.Close()
	archive := tar.NewReader(reader)
	for {
		header, err := archive.Next()
		if err != nil {
			return fmt.Errorf("missing Helm executable: %w", err)
		}
		if header.Name != "linux-amd64/helm" {
			continue
		}
		if header.Typeflag != tar.TypeReg || header.Size > 64<<20 {
			return fmt.Errorf("invalid Helm member")
		}
		data, err := io.ReadAll(archive)
		if err != nil {
			return err
		}
		return os.WriteFile(dir+"/helm", data, 0500)
	}
}
