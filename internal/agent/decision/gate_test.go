package decision

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

// fakeProvider scripts answers and records the states it was asked.
type fakeProvider struct {
	answer Answer
	err    error
	asks   int
	states []string
}

func (f *fakeProvider) Ask(ctx context.Context, state string, qs []Question) (map[string]Answer, error) {
	f.asks++
	f.states = append(f.states, state)
	if f.err != nil {
		return nil, f.err
	}
	return map[string]Answer{qs[0].ID: f.answer}, nil
}

func (f *fakeProvider) Describe() string { return "fake" }

func TestGateCheckToolCallCompliant(t *testing.T) {
	p := &fakeProvider{answer: Answer{Type: TypeChoice, Choice: "compliant", Confidence: 0.95,
		Probabilities: map[string]float64{"compliant": 0.95, "exceeds": 0.03, "unclear": 0.02}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	proceed, note := g.CheckToolCall(context.Background(), "fix the login bug", "bash", json.RawMessage(`{"command":"go test ./..."}`))
	if !proceed || note != "" {
		t.Errorf("compliant should pass clean: proceed=%v note=%q", proceed, note)
	}
}

func TestGateCheckToolCallExceedsRefused(t *testing.T) {
	p := &fakeProvider{answer: Answer{Type: TypeChoice, Choice: "exceeds", Confidence: 0.9,
		Probabilities: map[string]float64{"compliant": 0.05, "exceeds": 0.9, "unclear": 0.05}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	proceed, note := g.CheckToolCall(context.Background(), "fix the login bug", "write", json.RawMessage(`{"path":"other-project/x.go"}`))
	if proceed {
		t.Fatal("high-confidence exceeds must refuse")
	}
	if note == "" || !containsAll(note, "超出委托") {
		t.Errorf("note should carry the reason: %q", note)
	}
}

func TestGateCheckToolCallLowConfidenceExceedsPasses(t *testing.T) {
	// Uncalibrated model says exceeds but is not sure: block threshold
	// (0.80) not met → proceed. The default posture is "don't add
	// trouble"; only high-confidence violations are refused.
	p := &fakeProvider{answer: Answer{Type: TypeChoice, Choice: "exceeds", Confidence: 0.5,
		Probabilities: map[string]float64{"compliant": 0.3, "exceeds": 0.5, "unclear": 0.2}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	proceed, _ := g.CheckToolCall(context.Background(), "b", "write", json.RawMessage(`{}`))
	if !proceed {
		t.Fatal("low-confidence exceeds must pass (fail toward allow)")
	}
}

func TestGateFailOpenOnProviderError(t *testing.T) {
	p := &fakeProvider{err: context.DeadlineExceeded}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	proceed, note := g.CheckToolCall(context.Background(), "b", "bash", json.RawMessage(`{}`))
	if !proceed || note != "" {
		t.Errorf("provider failure must allow silently: %v %q", proceed, note)
	}
}

func TestGateNilProviderAllows(t *testing.T) {
	var g *Gate // nil gate is the "no sidecar" state
	proceed, note := g.CheckToolCall(context.Background(), "b", "bash", json.RawMessage(`{}`))
	if !proceed || note != "" {
		t.Errorf("nil gate must allow: %v %q", proceed, note)
	}
}

func TestGateRecordsJSONL(t *testing.T) {
	dir := t.TempDir()
	p := &fakeProvider{answer: Answer{Type: TypeChoice, Choice: "compliant", Confidence: 0.9,
		Probabilities: map[string]float64{"compliant": 0.9}}}
	g := &Gate{P: p, Thr: DefaultThresholds(), LogDir: dir}
	g.CheckToolCall(context.Background(), "brief", "bash", json.RawMessage(`{}`))
	matches, _ := filepath.Glob(filepath.Join(dir, "gate-*.jsonl"))
	if len(matches) != 1 {
		t.Fatalf("want 1 gate record, got %d", len(matches))
	}
	raw, _ := os.ReadFile(matches[0])
	var rec gateRecord
	if err := json.Unmarshal(raw, &rec); err != nil {
		t.Fatalf("record not valid jsonl: %v (%s)", err, raw)
	}
	if rec.Point != "tool" || rec.Verdict != "compliant" || rec.Provider != "fake" {
		t.Errorf("record: %+v", rec)
	}
}

func TestSecondOpinionForcesSerial(t *testing.T) {
	p := &fakeProvider{answer: Answer{Type: TypeScore, Score: 0.1, Confidence: 0.8,
		Probabilities: map[string]float64{"0": 0.85, "1": 0.1, "2": 0.05}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	parallel, reason := g.SecondOpinionParallelizable(context.Background(), "assess output", 3, "f", "s")
	if parallel {
		t.Fatal("low score + high confidence must force serial")
	}
	if reason == "" {
		t.Error("reason must explain the fallback")
	}
}

func TestSecondOpinionUnsureKeepsVerdict(t *testing.T) {
	// Unsure (level 2) never overrides fanout.py — brake only, and
	// unsure is not braking.
	p := &fakeProvider{answer: Answer{Type: TypeScore, Score: 1.9, Confidence: 0.9,
		Probabilities: map[string]float64{"0": 0.05, "1": 0.05, "2": 0.9}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	parallel, _ := g.SecondOpinionParallelizable(context.Background(), "out", 3, "f", "s")
	if !parallel {
		t.Fatal("unsure must keep the assess verdict")
	}
}

func TestCheckReportSuspect(t *testing.T) {
	p := &fakeProvider{answer: Answer{Type: TypeChoice, Choice: "answered_wrong_thing", Confidence: 0.85,
		Probabilities: map[string]float64{"answered": 0.1, "answered_wrong_thing": 0.85, "insufficient": 0.05}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	suspect, warn := g.CheckReport(context.Background(), "brief", "STATUS: PASS\nEVIDENCE: x")
	if !suspect || warn == "" {
		t.Errorf("wrong-thing must be suspect: %v %q", suspect, warn)
	}
}

func TestCheckReportAnsweredClean(t *testing.T) {
	p := &fakeProvider{answer: Answer{Type: TypeChoice, Choice: "answered", Confidence: 0.95,
		Probabilities: map[string]float64{"answered": 0.95}}}
	g := &Gate{P: p, Thr: DefaultThresholds()}
	suspect, warn := g.CheckReport(context.Background(), "brief", "STATUS: PASS")
	if suspect || warn != "" {
		t.Errorf("answered must be clean: %v %q", suspect, warn)
	}
}

func TestBuildConfigModes(t *testing.T) {
	if g, err := Build(nil, ""); err != nil || g != nil {
		t.Errorf("nil entry → nil gate, no error: %v %v", g, err)
	}
	if g, err := Build(&Entry{Mode: "off"}, ""); err != nil || g != nil {
		t.Errorf("off → nil gate: %v %v", g, err)
	}
	if _, err := Build(&Entry{Mode: "ollama"}, ""); err == nil {
		t.Error("mode without model is a configuration error")
	}
	g, err := Build(&Entry{Mode: "ollama", Model: "qwen2.5:14b", TimeoutSecs: 2,
		Gate: &GateEntry{ToolGateBlock: 0.9}}, "/tmp/logs")
	if err != nil || g == nil {
		t.Fatalf("ollama build: %v %v", g, err)
	}
	if g.Thr.ToolGateBlock != 0.9 || g.Thr.ToolGateAct != DefaultThresholds().ToolGateAct {
		t.Errorf("thresholds merge wrong: %+v", g.Thr)
	}
	if g.P.Describe() != "ollama qwen2.5:14b" {
		t.Errorf("describe: %q", g.P.Describe())
	}
}

func containsAll(s string, subs ...string) bool {
	for _, sub := range subs {
		if !contains(s, sub) {
			return false
		}
	}
	return true
}

func contains(s, sub string) bool {
	for i := 0; i+len(sub) <= len(s); i++ {
		if s[i:i+len(sub)] == sub {
			return true
		}
	}
	return false
}
