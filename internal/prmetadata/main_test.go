package main

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

func TestClosingReferenceAtBlockBoundary(t *testing.T) {
	template, err := os.ReadFile("../../.github/PULL_REQUEST_TEMPLATE.md")
	if err != nil {
		t.Fatal(err)
	}
	if !validEvent(event(strings.Replace(string(template), "Closes #", "Closes #484", 1))) {
		t.Error("rejected completed repository template")
	}
	if !validEvent(event("Closes #484\n\n## Summary")) {
		t.Error("rejected closing paragraph before heading")
	}
	for _, body := range []string{"Closes\n\n#484", "Closes\n\n- #484", "`Closes #484`\n\n## Summary"} {
		if validEvent(event(body)) {
			t.Errorf("accepted %q", body)
		}
	}
}

func TestEvent(t *testing.T) {
	for _, body := range []string{"Closes #18", "Fixes stanimirivanov/k8s-infrastructure#18", "Closes\n#18", "Closes [#18](https://github.com/x/y/issues/18)", "Example <code>Closes #0</code>. Closes #18", "Resolves https://github.com/stanimirivanov/k8s-infrastructure/issues/18"} {
		if !validEvent(event(body)) {
			t.Errorf("rejected %q", body)
		}
	}
	for _, body := range []string{"", "No linkage", "Closes #0", "Closes #18suffix", "Closes #18**suffix**", "Closes &#35;18", "Closes \\#18", "Example <code>Closes #18</code>", "Example <CODE class='sample'>Closes #18</CODE>", "Closes `example` #18", "<!-- Closes #18 -->", "\x60\x60\x60\nCloses #18\n\x60\x60\x60", "`Closes #18`", "Example ``Closes #18`` only", "Example ``code ` and Closes #18 here``", "[details](<Closes #18>)", "![Closes #18](img)", "    Closes #18"} {
		if validEvent(event(body)) {
			t.Errorf("accepted %q", body)
		}
	}
	if validEvent([]byte("{}")) || !validEvent([]byte(`{"pull_request":{"user":{"login":"dependabot[bot]"}}}`)) {
		t.Fatal("missing event or bot handling")
	}
}

func event(body string) []byte {
	data, _ := json.Marshal(map[string]any{"pull_request": map[string]string{"body": body}})
	return data
}

func TestVisibleAutolinks(t *testing.T) {
	for _, body := range []string{"Clos<https://example.com>es #18", "Closes <https://example.com>#18", "<code>Closes <https://github.com/x/y/issues/18></code>"} {
		if validEvent(event(body)) {
			t.Errorf("accepted %q", body)
		}
	}
	if !validEvent(event("Closes <https://github.com/x/y/issues/18>")) {
		t.Fatal("rejected visible issue URL")
	}
}
