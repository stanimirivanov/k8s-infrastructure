// Stage public inputs for the installed replay only. Never linked into the CLI.
package main

import (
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
