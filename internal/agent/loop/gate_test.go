package loop

// Gate integration: a refused call becomes that call's ERROR tool
// result (the model corrects course), read-only calls never see the
// gate, and a nil gate changes nothing. Mirrors the fakeProvider /
// fakeTool conventions above.
import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/idev/internal/agent/provider"
)

// fakeGate refuses every call it sees and records what it saw.
type fakeGate struct {
	refuse bool
	seen   []provider.ToolCall
	briefs []string
}

func (g *fakeGate) CheckCall(ctx context.Context, brief string, call provider.ToolCall) error {
	g.seen = append(g.seen, call)
	g.briefs = append(g.briefs, brief)
	if g.refuse {
		return errors.New("decision gate: 调用超出委托 (conf=0.90)")
	}
	return nil
}

func TestGateRefusalBecomesToolResult(t *testing.T) {
	p := &fakeProvider{responses: []provider.Response{
		{ToolCalls: []provider.ToolCall{{ID: "1", Name: "write", ArgsJSON: json.RawMessage(`{"x":"a"}`)}}},
		{Content: "corrected course"},
	}}
	tool := &fakeTool{name: "write", readOnly: false}
	gate := &fakeGate{refuse: true}
	l := newLoop(p, tool)
	l.Gate = gate
	history := []provider.Message{{Role: provider.RoleSystem, Content: "sys"}}
	res, err := l.Run(context.Background(), &history, "do the task")
	if err != nil {
		t.Fatalf("Run: %v", err)
	}
	if res.Text != "corrected course" {
		t.Errorf("text: %q", res.Text)
	}
	if len(tool.invoked) != 0 {
		t.Errorf("refused call must not execute, got %v", tool.invoked)
	}
	if len(gate.seen) != 1 {
		t.Fatalf("gate saw %d calls, want 1", len(gate.seen))
	}
	if gate.briefs[0] != "do the task" {
		t.Errorf("gate must receive the brief, got %q", gate.briefs[0])
	}
	// The tool result the model saw is the refusal, ERROR-prefixed.
	found := false
	for _, m := range history {
		if m.Role == provider.RoleTool && len(m.Content) > 0 && m.Content[:5] == "ERROR" {
			found = true
		}
	}
	if !found {
		t.Error("history must hold the ERROR tool result for the refusal")
	}
}

func TestGateSkipsReadOnly(t *testing.T) {
	p := &fakeProvider{responses: []provider.Response{
		{ToolCalls: []provider.ToolCall{
			{ID: "1", Name: "read", ArgsJSON: json.RawMessage(`{"x":"a"}`)},
			{ID: "2", Name: "grep", ArgsJSON: json.RawMessage(`{"x":"b"}`)},
		}},
		{Content: "done"},
	}}
	ro := &fakeTool{name: "read", readOnly: true}
	ro2 := &fakeTool{name: "grep", readOnly: true}
	gate := &fakeGate{}
	l := newLoop(p, ro, ro2)
	l.Gate = gate
	if _, err := l.Run(context.Background(), &[]provider.Message{{Role: provider.RoleSystem, Content: "sys"}}, "go"); err != nil {
		t.Fatalf("Run: %v", err)
	}
	if len(gate.seen) != 0 {
		t.Errorf("read-only calls must bypass the gate, saw %v", gate.seen)
	}
}

func TestGateAllowRunsTool(t *testing.T) {
	p := &fakeProvider{responses: []provider.Response{
		{ToolCalls: []provider.ToolCall{{ID: "1", Name: "write", ArgsJSON: json.RawMessage(`{"x":"a"}`)}}},
		{Content: "done"},
	}}
	tool := &fakeTool{name: "write", readOnly: false}
	gate := &fakeGate{} // allow
	l := newLoop(p, tool)
	l.Gate = gate
	if _, err := l.Run(context.Background(), &[]provider.Message{{Role: provider.RoleSystem, Content: "sys"}}, "go"); err != nil {
		t.Fatalf("Run: %v", err)
	}
	if len(tool.invoked) != 1 {
		t.Errorf("allowed call must execute, got %v", tool.invoked)
	}
}

// The caution note must reach the model: a gate that annotates an
// allowed call changes that call's tool result, so a low-confidence
// pass is visible where it matters — in the model's own context, not
// only the JSONL trail.
type fakeAnnotatingGate struct {
	fakeGate
	note string
}

func (g *fakeAnnotatingGate) AnnotateCall(ctx context.Context, brief string, call provider.ToolCall) string {
	return g.note
}

func TestGateCautionNoteRidesToolResult(t *testing.T) {
	p := &fakeProvider{responses: []provider.Response{
		{ToolCalls: []provider.ToolCall{{ID: "1", Name: "write", ArgsJSON: json.RawMessage(`{"x":"a"}`)}}},
		{Content: "done"},
	}}
	tool := &fakeTool{name: "write", readOnly: false}
	gate := &fakeAnnotatingGate{note: "[decision: 低置信放行，请复核]"}
	l := newLoop(p, tool)
	l.Gate = gate
	history := []provider.Message{{Role: provider.RoleSystem, Content: "sys"}}
	if _, err := l.Run(context.Background(), &history, "go"); err != nil {
		t.Fatalf("Run: %v", err)
	}
	found := false
	for _, m := range history {
		if m.Role == provider.RoleTool && strings.Contains(m.Content, "低置信放行") {
			found = true
		}
	}
	if !found {
		t.Error("the caution note must appear in the tool result the model sees")
	}
	// And the tool still ran: annotation decorates, never blocks.
	if len(tool.invoked) != 1 {
		t.Errorf("allowed call must execute, got %v", tool.invoked)
	}
}

// A gate without the annotator face behaves exactly as before — the
// optional interface is genuinely optional.
func TestGateWithoutAnnotatorUnchanged(t *testing.T) {
	p := &fakeProvider{responses: []provider.Response{
		{ToolCalls: []provider.ToolCall{{ID: "1", Name: "write", ArgsJSON: json.RawMessage(`{"x":"a"}`)}}},
		{Content: "done"},
	}}
	tool := &fakeTool{name: "write", readOnly: false, responses: map[string]string{`{"x":"a"}`: "ok"}}
	l := newLoop(p, tool)
	l.Gate = &fakeGate{}
	history := []provider.Message{{Role: provider.RoleSystem, Content: "sys"}}
	if _, err := l.Run(context.Background(), &history, "go"); err != nil {
		t.Fatalf("Run: %v", err)
	}
	for _, m := range history {
		if m.Role == provider.RoleTool && m.Content != "ok:"+`{"x":"a"}` && m.Content != "ok" {
			t.Errorf("tool result must be untouched without an annotator, got %q", m.Content)
		}
	}
}
