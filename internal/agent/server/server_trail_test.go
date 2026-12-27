package server

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// The delegate tool's trail coverage: a successful delegation writes the
// ticket's workflow/delegations/<step>-<attempt>.yaml (the on-disk half
// of the kernel's delegation accounting), and a repeat of the same
// step+attempt does not overwrite it. These run through the MCP wire —
// the same path an external host takes.

// packetFor builds a minimal 9-line-shaped packet whose identity lines
// the trail keys on (票目录, feature line, 本步, attempt).

func TestDelegateWritesDelegationTrail(t *testing.T) {
	deps := fixtureDeps(t)
	ticket := t.TempDir()
	srv := NewServer(deps)
	client := mcp.NewClient(&mcp.Implementation{Name: "test-host", Version: "0"}, nil)
	ctrans, strans := mcp.NewInMemoryTransports()
	ss, err := srv.Connect(context.Background(), strans, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer ss.Close()
	sess, err := client.Connect(context.Background(), ctrans, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer sess.Close()

	result, err := sess.CallTool(context.Background(), &mcp.CallToolParams{
		Name:      "delegate",
		Arguments: map[string]any{"executor": "idev-fixture", "brief": packetFor(ticket)},
	})
	if err != nil {
		t.Fatalf("call: %v", err)
	}
	if result.IsError {
		t.Fatalf("delegate errored: %+v", result.Content)
	}
	var payload delegateOut
	if err := decodeStructured(result, &payload); err != nil {
		t.Fatalf("decode: %v", err)
	}

	want := filepath.Join(ticket, "workflow", "delegations", "code-pass-1.yaml")
	if payload.Trail != want {
		t.Fatalf("trail = %q, want %q", payload.Trail, want)
	}
	if _, err := os.Stat(want); err != nil {
		t.Fatalf("the trail file was not written: %v", err)
	}
	body, err := os.ReadFile(want)
	if err != nil {
		t.Fatal(err)
	}
	for _, line := range []string{
		"step: code-pass", "kind: deliver.code_pass", "agent: idev-fixture",
		"attempt: 1", "host: ideva-mcp", "status: PASS",
	} {
		if !contains(string(body), line) {
			t.Errorf("trail missing %q:\n%s", line, body)
		}
	}
	if payload.SessionID == "" {
		t.Error("session_id missing from the result")
	}

	// The same delegation again (same brief, same attempt): the record
	// is already there, must not be overwritten, and the caller is told
	// so instead of getting an error.
	result2, err := sess.CallTool(context.Background(), &mcp.CallToolParams{
		Name:      "delegate",
		Arguments: map[string]any{"executor": "idev-fixture", "brief": packetFor(ticket)},
	})
	if err != nil {
		t.Fatalf("call 2: %v", err)
	}
	if result2.IsError {
		t.Fatalf("a repeat delegation must not error: %+v", result2.Content)
	}
	var payload2 delegateOut
	if err := decodeStructured(result2, &payload2); err != nil {
		t.Fatalf("decode 2: %v", err)
	}
	if payload2.Trail == "" || payload2.Trail == want {
		t.Fatalf("repeat trail = %q, want a WARN line about %s", payload2.Trail, want)
	}
	if !contains(payload2.Trail, "already records") {
		t.Errorf("repeat trail = %q, want the not-overwritten WARN", payload2.Trail)
	}
	// Attempt 2 gets its own file, beside attempt 1.
	brief2 := replaceLine(packetFor(ticket), "attempt: 1", "attempt: 2")
	result3, err := sess.CallTool(context.Background(), &mcp.CallToolParams{
		Name:      "delegate",
		Arguments: map[string]any{"executor": "idev-fixture", "brief": brief2},
	})
	if err != nil {
		t.Fatalf("call 3: %v", err)
	}
	if result3.IsError {
		t.Fatalf("attempt 2 errored: %+v", result3.Content)
	}
	var payload3 delegateOut
	if err := decodeStructured(result3, &payload3); err != nil {
		t.Fatalf("decode 3: %v", err)
	}
	if want2 := filepath.Join(ticket, "workflow", "delegations", "code-pass-2.yaml"); payload3.Trail != want2 {
		t.Fatalf("attempt 2 trail = %q, want %q", payload3.Trail, want2)
	}
}

func packetFor(ticket string) string {
	return "票目录: " + ticket + `
仓根: /repo
feature / stage / risk_tier: f-1 / build / P1
本步: code-pass  kind=deliver.code_pass  label=编码  with={}
attempt: 1
必读: /kernel/references/coding.md
IDEV_ROOT: /kernel
回报: STATUS + EVIDENCE 必填
禁止: 写 sealed
`
}

func replaceLine(s, oldLine, newLine string) string {
	var out []string
	for _, line := range strings.Split(s, "\n") {
		if line == oldLine {
			line = newLine
		}
		out = append(out, line)
	}
	return strings.Join(out, "\n")
}

func contains(haystack, needle string) bool {
	return strings.Contains(haystack, needle)
}
