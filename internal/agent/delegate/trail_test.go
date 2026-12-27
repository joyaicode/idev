package delegate

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// The trail contract these tests pin is delegation.py's: one file per
// step attempt under the ticket's workflow/delegations/, exclusive
// create (never overwrite), attempt defaulting to 1, run_id filing the
// record into its own directory, and the report's raw text surviving as
// a literal block (newline-preserving) rather than a folded line.

var fixedNow = time.Date(2026, 12, 27, 10, 0, 0, 0, time.UTC)

func trailFixture() (TrailRecord, TrailOptions) {
	rec := TrailRecord{
		Feature: "f-1",
		Host:    "ideva-mcp",
		Report: TrailReport{
			Status: "PASS", Evidence: "docs/x.md",
			Raw: "STATUS: PASS\nEVIDENCE: docs/x.md\nCHANGED: a.go",
		},
	}
	opts := TrailOptions{
		TicketDir: "", // filled per test (t.TempDir)
		Feature:   "f-1",
		Step:      "code-pass",
		Kind:      "deliver.code_pass",
		Agent:     "idev-coder",
		Attempt:   1,
		Now:       func() time.Time { return fixedNow },
	}
	return rec, opts
}

func TestWriteTrailWritesTheRecord(t *testing.T) {
	ticket := t.TempDir()
	rec, opts := trailFixture()
	opts.TicketDir = ticket

	path, err := WriteTrail(rec, opts)
	if err != nil {
		t.Fatalf("write: %v", err)
	}
	if want := filepath.Join(ticket, "workflow", "delegations", "code-pass-1.yaml"); path != want {
		t.Fatalf("path = %s, want %s", path, want)
	}
	body, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read: %v", err)
	}
	text := string(body)
	for _, want := range []string{
		"schema_version: 1",
		"feature: f-1",
		"step: code-pass",
		"kind: deliver.code_pass",
		"agent: idev-coder",
		"attempt: 1",
		"outcome: recorded",
		"host: ideva-mcp",
		"status: PASS",
		"evidence: docs/x.md",
	} {
		if !strings.Contains(text, want) {
			t.Errorf("record missing %q:\n%s", want, text)
		}
	}
	// The raw report must keep its newlines: the Python checks that read
	// report.raw are line-anchored, and a folded scalar would blind them.
	if !strings.Contains(text, "raw: |-") && !strings.Contains(text, "raw: |") {
		t.Errorf("report.raw must be a literal block:\n%s", text)
	}
	if !strings.Contains(text, "    STATUS: PASS") {
		t.Errorf("raw's first line lost its newline:\n%s", text)
	}
}

func TestWriteTrailRefusesToOverwrite(t *testing.T) {
	ticket := t.TempDir()
	rec, opts := trailFixture()
	opts.TicketDir = ticket

	if _, err := WriteTrail(rec, opts); err != nil {
		t.Fatalf("first write: %v", err)
	}
	before := mustRead(t, filepath.Join(ticket, "workflow", "delegations", "code-pass-1.yaml"))

	// The same step+attempt again: refused, file untouched — the attempt
	// number is the only retry key (delegation.py's open(path, "x")).
	_, err := WriteTrail(rec, opts)
	if !errors.Is(err, ErrTrailExists) {
		t.Fatalf("second write err = %v, want ErrTrailExists", err)
	}
	if after := mustRead(t, filepath.Join(ticket, "workflow", "delegations", "code-pass-1.yaml")); after != before {
		t.Error("the existing record was overwritten")
	}

	// The retry key works: attempt 2 writes its own file beside attempt 1.
	opts.Attempt = 2
	path, err := WriteTrail(rec, opts)
	if err != nil {
		t.Fatalf("attempt 2 write: %v", err)
	}
	if want := filepath.Join(ticket, "workflow", "delegations", "code-pass-2.yaml"); path != want {
		t.Fatalf("attempt 2 path = %s, want %s", path, want)
	}
}

func TestWriteTrailFilingRules(t *testing.T) {
	// run_id files the record under delegations/<run_id>/ (record_paths.
	// run_dir); a shard inserts its id into the filename; attempt
	// defaults to 1 when the caller carries none; a non-slug step or
	// shard is refused before anything touches the disk.
	ticket := t.TempDir()
	rec, _ := trailFixture()

	opts := TrailOptions{
		TicketDir: ticket, Feature: "f-1", Step: "review-report", Kind: "review.report",
		Shard: "lens-security", RunID: "run-42", Agent: "idev-reviewer",
		Now: func() time.Time { return fixedNow },
	}
	path, err := WriteTrail(rec, opts)
	if err != nil {
		t.Fatalf("write: %v", err)
	}
	if want := filepath.Join(ticket, "workflow", "delegations", "run-42", "review-report-lens-security-1.yaml"); path != want {
		t.Fatalf("path = %s, want %s", path, want)
	}

	// No run_id: the flat delegations/ directory, like an older run.yaml.
	opts.RunID, opts.Shard = "", ""
	path, err = WriteTrail(rec, opts)
	if err != nil {
		t.Fatalf("flat write: %v", err)
	}
	if want := filepath.Join(ticket, "workflow", "delegations", "review-report-1.yaml"); path != want {
		t.Fatalf("flat path = %s, want %s", path, want)
	}

	// A step that is not a slug never becomes a filename.
	opts.Step = "../escape"
	if _, err := WriteTrail(rec, opts); err == nil {
		t.Fatal("a non-slug step must be refused")
	}
}

func mustRead(t *testing.T, path string) string {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read %s: %v", path, err)
	}
	return string(b)
}
