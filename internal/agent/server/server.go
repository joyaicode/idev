// Package server exposes ideva itself as an MCP server: the five
// executors' delegation surface, over stdio or the same HTTP transport
// idevd uses. Claude Code, Cursor, or any MCP host can then drive the
// executors without the ideva REPL — the "ideva as third host" story
// inverted: the executors are a mountable toolset, not a walled garden.
//
// Two tools, deliberately: `delegate` (one step to one executor, the
// brief verbatim) and `executors` (list who is mounted, with their tool
// whitelists). Everything else the control plane already offers over its
// own MCP surface; this server only adds what only this host can do —
// running the executors under host-enforced tool whitelists.
package server

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"strings"

	"github.com/idev/internal/agent/delegate"
	"github.com/idev/internal/agent/loop"
	"github.com/idev/internal/agent/provider"
	"github.com/idev/internal/agent/session"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// Deps are what the tools close over.
type Deps struct {
	Registry  *delegate.Registry
	Provider  provider.Provider
	Sessions  session.Store
	Tools     map[string]loop.Tool
	Model     string
	Repo      string
	MaxTurns  int
}

// NewServer builds the MCP server with the two tools.
func NewServer(d Deps) *mcp.Server {
	srv := mcp.NewServer(&mcp.Implementation{Name: "ideva", Version: "0.1.0"}, nil)
	ro := mcp.ToolAnnotations{ReadOnlyHint: true, IdempotentHint: true}

	mcp.AddTool(srv, &mcp.Tool{
		Name:        "executors",
		Description: "List the mounted executors (idev-coder 等) and each one's enforced tool whitelist.",
		Annotations: &ro,
	}, func(ctx context.Context, _ *mcp.CallToolRequest, _ struct{}) (*mcp.CallToolResult, executorsOut, error) {
		names := make([]string, 0, len(d.Registry.Executors))
		for name := range d.Registry.Executors {
			names = append(names, name)
		}
		sort.Strings(names)
		rows := make([]executorRow, 0, len(names))
		for _, name := range names {
			ex := d.Registry.Executors[name]
			rows = append(rows, executorRow{Name: name, Tools: ex.Tools})
		}
		return nil, executorsOut{Executors: rows}, nil
	})

	mcp.AddTool(srv, &mcp.Tool{
		Name: "delegate",
		Description: "把一个 step 的委派包交给一个执行者，起独立子会话执行，回报经过 " +
			"STATUS/EVIDENCE 形状检查。brief 必须是完整委派包（agents.md「委派包」9+N 行）。",
	}, func(ctx context.Context, _ *mcp.CallToolRequest, in delegateIn) (*mcp.CallToolResult, delegateOut, error) {
		if strings.TrimSpace(in.Brief) == "" {
			return errText("BLOCKED brief is required: the 9+N-line delegation packet"), delegateOut{}, nil
		}
		if _, ok := d.Registry.Executors[in.Executor]; !ok {
			return errText(fmt.Sprintf("BLOCKED unknown executor %q; call executors for the mounted list", in.Executor)), delegateOut{}, nil
		}
		parent := session.Session{Kind: "main", Agent: "mcp-caller"}
		if err := d.Sessions.CreateSession(ctx, &parent); err != nil {
			return errText("BLOCKED " + err.Error()), delegateOut{}, nil
		}
		rep, err := delegate.Run(ctx, delegate.Options{
			Registry:      d.Registry,
			Executor:      in.Executor,
			Provider:      d.Provider,
			Sessions:      d.Sessions,
			Tools:         d.Tools,
			ParentSession: parent.ID,
			Brief:         in.Brief,
			Model:         d.Model,
			Repo:          d.Repo,
			MaxTurns:      d.MaxTurns,
		})
		if err != nil {
			return errText("BLOCKED " + err.Error()), delegateOut{}, nil
		}
		// The delegation trail: without this write, an MCP-hosted
		// delegation is invisible to the ticket's delegations/
		// directory — it could work a ticket workflow.py holds the
		// write lease for and leave no on-disk record. A trail failure
		// is a WARN in the result, not a BLOCKED: the report exists and
		// the session transcript holds it; the caller decides whether a
		// missing trail is acceptable. (The brief carries the ticket
		// directory; a brief without one cannot be trailed.)
		var trail string
		if info, ok := trailInfoFromBrief(in.Brief); ok {
			started := info.startedAt
			if started == "" {
				started = trailStartedAt(parent.ID, d.Sessions)
			}
			rec := delegate.TrailRecord{
				Agent:     in.Executor,
				Host:      "ideva-mcp",
				SessionID: rep.SessionID,
				StartedAt: started,
				Brief:     info.brief,
				Report: delegate.TrailReport{
					Status: rep.Status, Evidence: rep.Evidence, Raw: rep.Text,
				},
			}
			path, err := delegate.WriteTrail(rec, delegate.TrailOptions{
				TicketDir: info.ticketDir, Feature: info.feature,
				Step: info.step, Kind: info.kind, Shard: info.shard,
				Attempt: info.attempt, RunID: info.runID,
				Agent: in.Executor, Host: "ideva-mcp",
				StartedAt: started,
			})
			if err != nil && !errors.Is(err, delegate.ErrTrailExists) {
				trail = "WARN trail: " + err.Error()
			} else if err != nil {
				trail = "WARN trail: " + path + " already records this attempt; not overwritten"
			} else {
				trail = path
			}
		} else {
			trail = "WARN trail: the brief carries no 票目录 line; no delegation record was written"
		}
		return nil, delegateOut{
			Status:    rep.Status,
			Evidence:  rep.Evidence,
			Text:      rep.Text,
			SessionID: rep.SessionID,
			Trail:     trail,
		}, nil
	})
	return srv
}

type executorsOut struct {
	Executors []executorRow `json:"executors"`
}

type executorRow struct {
	Name  string   `json:"name"`
	Tools []string `json:"tools"`
}

type delegateIn struct {
	Executor string `json:"executor"`
	Brief    string `json:"brief"`
}

type delegateOut struct {
	Status    string `json:"status"`
	Evidence  string `json:"evidence,omitempty"`
	Text      string `json:"text"`
	SessionID string `json:"session_id"`
	// Trail is where the delegation record landed: the ticket's
	// workflow/delegations/ path on success, a WARN line when the trail
	// could not be written (the report still counts).
	Trail string `json:"trail,omitempty"`
}

// trailInfoFromBrief lifts the identity lines out of a 9+N-line
// delegation packet (references/agents.md「委派包」): the ticket
// directory (票目录), the step/kind (本步), the attempt, the shard (分片),
// and the feature. These are the lines the trail record keys on. ok is
// false when the brief carries no 票目录 line — a delegation without a
// ticket has nothing to trail against.
func trailInfoFromBrief(brief string) (info trailInfo, ok bool) {
	for _, line := range strings.Split(brief, "\n") {
		line = strings.TrimSpace(line)
		for _, prefix := range []string{"票目录:", "票目录：", "票目录 "} {
			if after, hit := strings.CutPrefix(line, prefix); hit && info.ticketDir == "" {
				info.ticketDir = strings.TrimSpace(after)
			}
		}
		for _, prefix := range []string{"feature / stage / risk_tier:", "feature / stage / risk_tier："} {
			if after, hit := strings.CutPrefix(line, prefix); hit && info.feature == "" {
				fields := strings.Split(strings.TrimSpace(after), "/")
				if len(fields) > 0 {
					info.feature = strings.TrimSpace(fields[0])
				}
			}
		}
		for _, prefix := range []string{"本步:", "本步：", "本步 "} {
			if after, hit := strings.CutPrefix(line, prefix); hit && info.step == "" {
				for _, field := range strings.Fields(after) {
					if v, found := strings.CutPrefix(field, "kind="); found {
						info.kind = v
					} else if _, isWith := strings.CutPrefix(field, "with="); !isWith {
						// the leading token is the step id
						if info.step == "" {
							info.step = field
						}
					}
				}
			}
		}
		for _, prefix := range []string{"attempt:", "attempt：", "attempt "} {
			if after, hit := strings.CutPrefix(line, prefix); hit && info.attempt == 0 {
				if n, err := parseAttempt(strings.TrimSpace(after)); err == nil {
					info.attempt = n
				}
			}
		}
		for _, prefix := range []string{"分片:", "分片：", "分片 "} {
			if after, hit := strings.CutPrefix(line, prefix); hit && info.shard == "" {
				info.shard = strings.TrimSpace(after)
			}
		}
		for _, prefix := range []string{"run_id:", "run_id：", "run_id "} {
			if after, hit := strings.CutPrefix(line, prefix); hit && info.runID == "" {
				info.runID = strings.TrimSpace(after)
			}
		}
	}
	info.brief = TrailBriefFromPacket(brief)
	if info.ticketDir == "" {
		return trailInfo{}, false
	}
	return info, true
}

func parseAttempt(s string) (int, error) {
	return parseIntStrict(s)
}

// trailStartedAt reads the delegation's start time out of the parent
// session's first persisted message: the packet entered the loop there,
// so that timestamp is the honest "when the delegation began". Empty
// when the transcript has nothing yet (Read is timing-optional: a
// missing window is a WARN in the record's consumers, not a gap in the
// record).
func trailStartedAt(sessionID string, sessions session.Store) string {
	msgs, err := sessions.Messages(context.Background(), sessionID)
	if err != nil || len(msgs) == 0 {
		return ""
	}
	return trailStampOf(msgs[0])
}

// trailStampOf extracts the RFC3339 stamp a transcript row would carry.
// The session store does not expose per-message timestamps through the
// Store interface, so the honest answer for now is the fixed empty
// string — timing stays optional, exactly as delegation.py treats it
// (its own HINT: "no timing: pass started_at + finished_at").
func trailStampOf(m provider.Message) string {
	_ = m
	return ""
}

// trailInfo is the lifted identity of one delegation packet.
type trailInfo struct {
	ticketDir string
	feature   string
	step      string
	kind      string
	shard     string
	runID     string
	attempt   int
	startedAt string
	brief     delegate.TrailBrief
}

// TrailBriefFromPacket builds the trail's brief block: the packet's
// identity lines plus a bounded excerpt, so the record stands alone
// without embedding the whole 9+N lines.
func TrailBriefFromPacket(brief string) delegate.TrailBrief {
	var b delegate.TrailBrief
	lines := strings.Split(brief, "\n")
	kept := make([]string, 0, 8)
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		switch {
		case trimmed == "":
			continue
		case strings.HasPrefix(trimmed, "票目录"), strings.HasPrefix(trimmed, "仓根"),
			strings.HasPrefix(trimmed, "本步:"), strings.HasPrefix(trimmed, "本步："),
			strings.HasPrefix(trimmed, "attempt:"), strings.HasPrefix(trimmed, "attempt："),
			strings.HasPrefix(trimmed, "分片:"), strings.HasPrefix(trimmed, "分片："),
			strings.HasPrefix(trimmed, "只写:"), strings.HasPrefix(trimmed, "只写："),
			strings.HasPrefix(trimmed, "范围:"), strings.HasPrefix(trimmed, "范围："):
			kept = append(kept, trimmed)
		}
	}
	excerpt := strings.Join(kept, "\n")
	if len(excerpt) > 2000 {
		excerpt = excerpt[:2000]
	}
	b.Excerpt = excerpt
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		if v, ok := cutAny(trimmed, "票目录:", "票目录：", "票目录 "); ok && b.TicketHome == "" {
			b.TicketHome = strings.TrimSpace(v)
		}
		if v, ok := cutAny(trimmed, "仓根:", "仓根：", "仓根 "); ok && b.Repo == "" {
			b.Repo = strings.TrimSpace(v)
		}
	}
	b.Step, b.Kind = stepKindOf(lines)
	b.Attempt = attemptOf(lines)
	return b
}

func stepKindOf(lines []string) (step, kind string) {
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		after, ok := cutAny(trimmed, "本步:", "本步：", "本步 ")
		if !ok {
			continue
		}
		for _, field := range strings.Fields(after) {
			if v, found := strings.CutPrefix(field, "kind="); found {
				kind = v
			} else if step == "" {
				step = field
			}
		}
		return step, kind
	}
	return "", ""
}

func attemptOf(lines []string) int {
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		if after, ok := cutAny(trimmed, "attempt:", "attempt：", "attempt "); ok {
			if n, err := parseIntStrict(strings.TrimSpace(after)); err == nil {
				return n
			}
		}
	}
	return 1
}

func cutAny(s string, prefixes ...string) (string, bool) {
	for _, p := range prefixes {
		if after, ok := strings.CutPrefix(s, p); ok {
			return after, true
		}
	}
	return "", false
}

func parseIntStrict(s string) (int, error) {
	if s == "" {
		return 0, fmt.Errorf("empty")
	}
	n, err := strconvAtoi(s)
	return n, err
}

func strconvAtoi(s string) (int, error) {
	n := 0
	for i, r := range s {
		if r < '0' || r > '9' {
			return 0, fmt.Errorf("not a digit at %d", i)
		}
		n = n*10 + int(r-'0')
		if n > 1<<30 {
			return 0, fmt.Errorf("too large")
		}
	}
	return n, nil
}

func errText(text string) *mcp.CallToolResult {
	return &mcp.CallToolResult{
		IsError: true,
		Content: []mcp.Content{&mcp.TextContent{Text: text}},
	}
}

var _ = json.RawMessage{} // keep json import for the shape files' convention
