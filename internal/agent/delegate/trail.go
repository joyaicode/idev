// Delegation-trail writing for the ideva MCP delegate tool.
//
// The delegate tool lets an MCP host (Claude Code, Cursor, anything that
// speaks MCP) drive the five executors. The kernel's own paths —
// workflow.py step/land — write two things per delegation: the SQLite
// audit chain (delegation allocate) and the per-ticket YAML trail under
// <ticket>/workflow/delegations/<run_id>/<step>-<attempt>.yaml
// (scripts/delegation.py write). Until now the MCP host's delegate path
// wrote neither: an executor could work a ticket that workflow.py held
// the write lease for, and neither the audit chain nor the ticket's
// delegations/ directory said it happened.
//
// This file closes the on-disk half. The record mirrors delegation.py's
// cmd_write shape (step/kind/agent/attempt/started_at/finished_at/brief/
// report{status,evidence,raw}) and its write discipline: the filename is
// <step>-<attempt>.yaml (a shard inserts -<shard>), the file is created
// exclusively (`open(path, "x")` there; O_EXCL here), and an existing
// file is never overwritten — the attempt number is the only retry key.
// The audit-chain half stays with delegation allocate, which the MCP
// surface already exposes; Go does not rewrite it here.
package delegate

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"time"

	"go.yaml.in/yaml/v3"
)

// TrailRecord is the YAML trail file's top level, field-for-field the
// subset of delegation.py's record that a Go-side delegation can fill
// honestly. Fields it cannot fill (checks, checker, signals — the Python
// checker's own digest and verdicts) are omitted rather than invented:
// a trail that lied about being checked would be worse than one that
// says it was not.
type TrailRecord struct {
	SchemaVersion int       `yaml:"schema_version"`
	Feature       string    `yaml:"feature"`
	Step          string    `yaml:"step"`
	Kind          string    `yaml:"kind,omitempty"`
	Agent         string    `yaml:"agent"`
	Attempt       int       `yaml:"attempt"`
	Shard         string    `yaml:"shard,omitempty"`
	At            string    `yaml:"at"`
	StartedAt     string    `yaml:"started_at,omitempty"`
	FinishedAt    string    `yaml:"finished_at,omitempty"`
	Outcome       string    `yaml:"outcome"`
	Host          string    `yaml:"host"`
	SessionID     string    `yaml:"session_id"`
	Brief         TrailBrief `yaml:"brief"`
	Report        TrailReport `yaml:"report"`
}

// TrailBrief is the brief as the trail keeps it: not the whole 9+N-line
// packet verbatim (that is what the session transcript already holds),
// but the identity lines every record carries.
type TrailBrief struct {
	TicketHome string `yaml:"ticket_home,omitempty"`
	Repo       string `yaml:"repo,omitempty"`
	Step       string `yaml:"step,omitempty"`
	Kind       string `yaml:"kind,omitempty"`
	Attempt    int    `yaml:"attempt,omitempty"`
	Excerpt    string `yaml:"excerpt,omitempty"`
}

// TrailReport is the parsed report. Raw is the executor's answer verbatim;
// yaml.v3 emits multi-line strings as literal blocks, so the line-anchored
// regexes the Python checks run over report.raw keep working.
type TrailReport struct {
	Status   string `yaml:"status"`
	Evidence string `yaml:"evidence"`
	Raw      string `yaml:"raw"`
}

// trailSlug matches record_paths.SLUG: the step (and shard) ids that may
// appear in a filename.
var trailSlug = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$`)

// TrailOptions binds one trail write.
type TrailOptions struct {
	// Feature is the ticket's feature id; the ticket home is located
	// under it (workspace.Local.LocateTicket semantics live with the
	// caller — here the caller passes the resolved directory).
	TicketDir string
	Feature   string
	Step      string
	Kind      string
	Shard     string
	Agent     string
	Attempt   int
	// RunID files the record under delegations/<run_id>/; empty writes
	// the flat delegations/ directory, exactly as record_paths.run_dir.
	RunID string
	// Host names who drove the delegation ("ideva-mcp" today).
	Host string
	// StartedAt/FinishedAt are RFC3339; empty is allowed — timing is
	// observability, not a gate (delegation.py's own stance).
	StartedAt  string
	FinishedAt string
	// Now stamps `at` when non-nil.
	Now func() time.Time
}

// WriteTrail writes the delegation trail record for one finished
// delegation. It is deliberately not called from Run: Run executes a
// step; the trail is the host's account of having done so, and the
// caller decides what the record says (the MCP delegate tool writes it
// after the report parses; a future caller might not).
//
// The write is exclusive-create, never overwrite — the same discipline
// as delegation.py's open(path, "x"). ErrTrailExists is returned when
// the file is already there: the attempt number is the only retry key.
func WriteTrail(rec TrailRecord, opts TrailOptions) (string, error) {
	step := strings.TrimSpace(opts.Step)
	if step == "" || !trailSlug.MatchString(step) {
		return "", fmt.Errorf("delegate: trail: step %q is not a slug", step)
	}
	shard := strings.TrimSpace(opts.Shard)
	if shard != "" && !trailSlug.MatchString(shard) {
		return "", fmt.Errorf("delegate: trail: shard %q is not a slug", shard)
	}
	if strings.TrimSpace(opts.Agent) == "" {
		return "", fmt.Errorf("delegate: trail: a record needs the agent")
	}
	if strings.TrimSpace(opts.TicketDir) == "" {
		return "", fmt.Errorf("delegate: trail: a record needs the ticket directory")
	}
	attempt := opts.Attempt
	if attempt < 1 {
		// delegation.py's default when the caller carries no attempt
		// information: attempt 1, the filename's only key.
		attempt = 1
	}

	// delegations/<run_id>/ when the run has an id; the flat directory
	// when it does not (record_paths.run_dir's both-layouts rule).
	dir := filepath.Join(opts.TicketDir, "workflow", "delegations")
	if rid := strings.TrimSpace(opts.RunID); rid != "" && trailSlug.MatchString(rid) {
		dir = filepath.Join(dir, rid)
	}
	name := fmt.Sprintf("%s-%d.yaml", step, attempt)
	if shard != "" {
		name = fmt.Sprintf("%s-%s-%d.yaml", step, shard, attempt)
	}

	rec.SchemaVersion = 1
	if rec.Feature == "" {
		rec.Feature = opts.Feature
	}
	rec.Step = step
	if rec.Kind == "" {
		rec.Kind = opts.Kind
	}
	rec.Attempt = attempt
	if shard != "" {
		rec.Shard = shard
	}
	if rec.Agent == "" {
		rec.Agent = opts.Agent
	}
	if rec.Host == "" {
		rec.Host = opts.Host
	}
	if rec.Outcome == "" {
		rec.Outcome = "recorded"
	}
	nowFn := opts.Now
	if nowFn == nil {
		nowFn = time.Now
	}
	at := nowFn().UTC().Format("2006-01-02T15:04:05Z07:00")
	if rec.At == "" {
		rec.At = at
	}
	if rec.FinishedAt == "" {
		rec.FinishedAt = at
	}

	// yaml.v3 keeps multi-line strings as literal blocks, the property
	// delegation.py had to build LiteralString for. Marshal errors are
	// unreachable for this shape; the error path exists for the next
	// field someone adds.
	blob, err := yaml.Marshal(rec)
	if err != nil {
		return "", fmt.Errorf("delegate: trail: marshal: %w", err)
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", fmt.Errorf("delegate: trail: %w", err)
	}
	path := filepath.Join(dir, name)
	fh, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		if os.IsExist(err) {
			return path, fmt.Errorf("%w: %s", ErrTrailExists, path)
		}
		return "", fmt.Errorf("delegate: trail: %w", err)
	}
	defer fh.Close()
	if _, err := fh.Write(blob); err != nil {
		return "", fmt.Errorf("delegate: trail: write: %w", err)
	}
	return path, nil
}

// ErrTrailExists marks the exclusive-create refusal: this step+attempt
// already has its record, and the retry key is the attempt number.
var ErrTrailExists = errTrailExists{}

type errTrailExists struct{}

func (errTrailExists) Error() string { return "delegate: trail: record already exists" }
