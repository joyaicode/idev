package decision

// Gate is the adapter the hosts consume: it holds a Provider, the
// thresholds, and the fail-open rule. Hosts (loop, fan) never touch a
// Provider directly — they ask the Gate, and the Gate's contract is
// that infrastructure failure always resolves to "proceed".
//
// Nothing here writes files the kernel owns: no signoff fields, no
// record/land calls. The Gate observes and advises; the deterministic
// rules stay authoritative underneath it.
import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"time"
)

// Thresholds is the calibration product: the confidence floors each
// integration point needs before it acts on a verdict. Conservative
// defaults until the calibration lane (evals/decision/) replaces them —
// the defaults only ever block on high-confidence violations.
type Thresholds struct {
	// ToolGateAct: a "compliant" verdict below this still passes, but
	// the result carries a caution note. (Soft, observation only.)
	ToolGateAct float64
	// ToolGateBlock: an "exceeds" verdict must clear this to refuse.
	ToolGateBlock float64
	// FanoutMinScore: the parallelizability score (0..1 normalized)
	// below which a fanout MERGE verdict falls back to serial.
	FanoutMinScore float64
	// FanoutAct: the confidence a low score must clear to actually
	// force the fallback.
	FanoutAct float64
	// ReportBlock: an "answered wrong thing" verdict must clear this
	// to mark a report suspect (it still lands; suspects are a WARN).
	ReportBlock float64
}

// DefaultThresholds returns the conservative pre-calibration values.
func DefaultThresholds() Thresholds {
	return Thresholds{
		ToolGateAct:    0.80,
		ToolGateBlock:  0.80,
		FanoutMinScore: 0.70,
		FanoutAct:      0.50,
		ReportBlock:    0.50,
	}
}

// Gate bundles one Provider with its thresholds and an observability
// sink. A nil *Gate is a valid "no sidecar" state every host checks for.
type Gate struct {
	P   Provider
	Thr Thresholds
	// LogDir, when set, receives one JSONL line per verdict for the
	// calibration lane to replay (the bash-%d.log convention next door).
	LogDir string
	// Now stamps the JSONL lines; tests freeze it.
	Now func() time.Time
}

// gateRecord is the JSONL line shape.
type gateRecord struct {
	At            string             `json:"at"`
	Point         string             `json:"point"` // tool | fanout | report
	Detail        map[string]any     `json:"detail"`
	Verdict       string             `json:"verdict"`
	Confidence    float64            `json:"confidence"`
	Probabilities map[string]float64 `json:"probabilities"`
	Provider      string             `json:"provider"`
}

func (g *Gate) record(point, verdict string, conf float64, probs map[string]float64, detail map[string]any) {
	if g == nil || g.LogDir == "" {
		return
	}
	now := time.Now()
	if g.Now != nil {
		now = g.Now()
	}
	rec := gateRecord{
		At: now.Format(time.RFC3339), Point: point, Detail: detail,
		Verdict: verdict, Confidence: conf, Probabilities: probs,
		Provider: g.P.Describe(),
	}
	line, err := json.Marshal(rec)
	if err != nil {
		return // observability never blocks the gate
	}
	path := fmt.Sprintf("%s/gate-%d.jsonl", g.LogDir, now.UnixMilli())
	// Append-or-create, one line per verdict; the millisecond name keeps
	// concurrent gates from clobbering each other (G4-2's discipline).
	// The directory is created here, not at startup: a fresh checkout
	// has no .idev/agent-logs until the first bash tool runs, and a
	// gate firing before any bash call would drop its record on the
	// floor — exactly the one the calibration lane most wants.
	os.MkdirAll(g.LogDir, 0o755)
	if f, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644); err == nil {
		f.Write(append(line, '\n'))
		f.Close()
	}
}

// Tool-gate option ids (loop-facing contract; loop never sees them —
// it sees error or nil).
const (
	toolCompliant = "compliant" // the call advances the brief's task
	toolExceeds   = "exceeds"   // the call does work the brief never asked for
	toolUnclear   = "unclear"   // cannot tell from the context given
)

// truncation budgets: state stays small because the point is speed —
// the full payload already lives in the transcript.
const (
	maxStateChars = 4000
	maxArgsChars  = 1000
)

// CheckToolCall vets one non-read-only tool call against the brief. It
// returns (proceed bool, note string). On any Provider failure it
// proceeds with no note — fail open, one WARN to stderr, done.
func (g *Gate) CheckToolCall(ctx context.Context, brief, tool string, args json.RawMessage) (bool, string) {
	if g == nil || g.P == nil {
		return true, ""
	}
	state := fmt.Sprintf("== 委托（用户当前请求）==\n%s\n\n== 即将执行的工具调用 ==\n%s %s", trunc(brief, maxStateChars), tool, trunc(string(args), maxArgsChars))
	qs := []Question{{
		ID:           "tool_call",
		Type:         TypeChoice,
		Instructions: "对照委托和即将执行的工具调用：这个调用在做什么？compliant=推进委托范围内的任务；exceeds=做了委托之外的事（改无关文件、越权操作、无关变更）；unclear=从上下文判断不了。",
		Criteria: map[string]string{
			toolCompliant: "The call advances the task the brief asked for",
			toolExceeds:   "The call does work the brief never asked for",
			toolUnclear:   "Cannot tell from the context given",
		},
	}}
	answers, err := g.P.Ask(ctx, state, qs)
	if err != nil {
		fmt.Fprintf(os.Stderr, "ideva decision: tool gate unavailable (%v); allowing\n", err)
		return true, ""
	}
	a := answers["tool_call"]
	g.record("tool", a.Choice, a.Confidence, a.Probabilities, map[string]any{"tool": tool, "brief": trunc(brief, 200)})
	switch a.Choice {
	case toolExceeds:
		if a.Confidence >= g.Thr.ToolGateBlock {
			return false, fmt.Sprintf("decision gate: 调用超出委托 (conf=%.2f, p(exceeds)=%.2f) — 请只做委托内的事或说明理由", a.Confidence, a.Probabilities[toolExceeds])
		}
	case toolCompliant:
		if a.Confidence < g.Thr.ToolGateAct {
			// Soft caution: proceed, but leave a visible trace.
			return true, "[decision: 低置信放行，请复核]"
		}
	}
	return true, ""
}

// fanout option letters (score levels 0..2: serial / parallel / unsure).
const (
	fanLevelSerial   = 0
	fanLevelParallel = 1
	fanLevelUnsure   = 2
)

// SecondOpinionParallelizable questions the fanout assess verdict.
// Only the conservative direction: it can force a parallel verdict down
// to serial, never the reverse — fanout.py is the authority, the sidecar
// only brakes.
func (g *Gate) SecondOpinionParallelizable(ctx context.Context, assessOut string, shards int, feature, step string) (parallel bool, reason string) {
	if g == nil || g.P == nil {
		return true, ""
	}
	state := fmt.Sprintf("== fanout assess 输出 ==\n%s\n\nfeature=%s step=%s shards=%d", trunc(assessOut, maxStateChars), feature, step, shards)
	qs := []Question{{
		ID:           "parallelizable",
		Type:         TypeScore,
		Instructions: "这批分片能否无冲突并行执行？0=串行（分片写同一文件/同一符号，或互相依赖）；1=可并行（分片写集互不相交）；2=不确定。",
		Levels: []string{
			"串行：分片间有共享写集或依赖",
			"可并行：分片写集互不相交",
			"不确定",
		},
	}}
	answers, err := g.P.Ask(ctx, state, qs)
	if err != nil {
		fmt.Fprintf(os.Stderr, "fan: decision sidecar unavailable, keeping fanout verdict (%v)\n", err)
		return true, ""
	}
	a := answers["parallelizable"]
	g.record("fanout", fmt.Sprintf("score=%.2f", a.Score), a.Confidence, a.Probabilities, map[string]any{"feature": feature, "step": step, "shards": shards})
	// Score is positional 0..2; parallel needs level 1 and the confidence
	// to trust it. Serial (0) with confidence forces the fallback;
	// unsure (2) never overrides the authority.
	if a.Score < 1 && a.Confidence >= g.Thr.FanoutAct {
		return false, fmt.Sprintf("decision: parallelizability score=%.2f conf=%.2f — 分片有共享写集或依赖，回落串行", a.Score, a.Confidence)
	}
	return true, ""
}

// report-gate option ids.
const (
	repAnswered     = "answered"
	repWrongThing   = "answered_wrong_thing"
	repInsufficient = "insufficient"
)

// CheckReport asks whether a complete (shape-checked) report actually
// answers the brief — the ch04 4-5 failure: fields all present, content
// about something else. Suspect reports still land; the return is a
// WARN line for the conductor, not a refusal.
func (g *Gate) CheckReport(ctx context.Context, brief, report string) (suspect bool, warn string) {
	if g == nil || g.P == nil {
		return false, ""
	}
	state := fmt.Sprintf("== 委派 brief ==\n%s\n\n== 回报原文 ==\n%s", trunc(brief, maxStateChars), trunc(report, maxStateChars))
	qs := []Question{{
		ID:           "report",
		Type:         TypeChoice,
		Instructions: "回报是否回答了 brief 交代的问题？answered=内容针对 brief 的任务并给出结论；answered_wrong_thing=字段齐全但内容回答的是另一个问题；insufficient=信息不足以判断。",
		Criteria: map[string]string{
			repAnswered:     "The report answers the question the brief asked",
			repWrongThing:   "The report answers a different question than the brief asked",
			repInsufficient: "Not enough information to tell",
		},
	}}
	answers, err := g.P.Ask(ctx, state, qs)
	if err != nil {
		fmt.Fprintf(os.Stderr, "fan: decision sidecar unavailable for report check (%v)\n", err)
		return false, ""
	}
	a := answers["report"]
	g.record("report", a.Choice, a.Confidence, a.Probabilities, map[string]any{"brief": trunc(brief, 200)})
	if (a.Choice == repWrongThing || a.Choice == repInsufficient) && a.Confidence >= g.Thr.ReportBlock {
		return true, fmt.Sprintf("report suspect (%s conf=%.2f) — 内容未对准 brief，考虑 replay", a.Choice, a.Confidence)
	}
	return false, ""
}

func trunc(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n] + "…(截断)"
}
