package disposable

import (
	"context"
	"encoding/hex"
	"errors"
	"io"
	"io/fs"
	"os"
	"time"

	"github.com/stanimirivanov/deployment-primitives/custody"
	"github.com/stanimirivanov/deployment-primitives/inputset"
)

func Preflight(path, checkout string) (Report, error) {
	t, state, err := selected(path)
	if err != nil {
		return Report{}, err
	}
	defer state.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	inputs := inspectInputs(ctx, state, checkout)
	return AssessCreation(ctx, t, inputs, localHost{state, t.DockerContext}), nil
}

func inspectInputs(ctx context.Context, state *os.Root, checkout string) InputStatus {
	var status InputStatus
	root, err := directory(checkout)
	if err != nil {
		return status
	}
	defer root.Close()
	const prefix = "clusters/local-kind/" + Profile + "/"
	profile, err := read(root, prefix+"profile.yaml", 65536, nil)
	status.Profile = err == nil && ValidateProfile(profile) == nil
	declarations := map[string][]byte{}
	for _, pin := range ReleaseDeclarations() {
		data, err := snapshot(ctx, root, prefix+pin.Name, pin.Digest)
		if err == nil {
			declarations[pin.Key] = data
		}
	}
	_, status.Network = declarations["network"]
	_, status.Values = declarations["values"]
	_, status.Database = declarations["database"]
	if _, err := state.Lstat("release-inputs"); errors.Is(err, fs.ErrNotExist) {
		status.ReleaseInputs = "not-staged"
		return status
	}
	if !status.Network || !status.Values || !status.Database {
		return status
	}
	members, err := ReleaseMembers(declarations["network"], declarations["database"])
	if err == nil && verifyStore(ctx, state, members) == nil {
		status.ReleaseInputs = "digests-verified"
	}
	return status
}

func entry(name, digest string, limit int64) inputset.Entry {
	// Only compiled declarations and checked release pins reach this boundary.
	sum, err := hex.DecodeString(digest)
	if err != nil || len(sum) != 32 {
		return inputset.Entry{}
	}
	return inputset.Entry{Name: name, SHA256: [32]byte(sum), MaxBytes: limit}
}

func snapshot(ctx context.Context, root *os.Root, name, digest string) ([]byte, error) {
	const limit = 1 << 20
	set, err := inputset.Verify(ctx, root, []inputset.Entry{entry(name, digest, limit)}, inputset.Limits{Members: 1, Bytes: limit})
	if err != nil {
		return nil, err
	}
	defer set.Close()
	reader, err := set.Open(name)
	if err != nil {
		return nil, err
	}
	defer reader.Close()
	return io.ReadAll(reader)
}

func verifyStore(ctx context.Context, root *os.Root, members []ReleaseMember) error {
	var entries []inputset.Entry
	var total int64
	var pins []*custody.File
	// Hold private pins across snapshot verification. The shared input set
	// checks integrity but permits public files, unlike this private cache.
	for _, m := range members {
		name := "release-inputs/sha256/" + m.Digest
		f, err := custody.OpenRegular(root, name, private)
		if err != nil {
			return err
		}
		defer f.Close()
		pins = append(pins, f)
		entries = append(entries, entry(name, m.Digest, m.MaxBytes))
		total += m.MaxBytes
	}
	set, err := inputset.Verify(ctx, root, entries, inputset.Limits{Members: len(entries), Bytes: total})
	if err != nil {
		return err
	}
	defer set.Close()
	for _, pin := range pins {
		if err := pin.Check(); err != nil {
			return err
		}
	}
	return nil
}
