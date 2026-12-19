package main

// gateAdapter is the bridge between loop.ToolGate and decision.Gate:
// the loop asks "may this call run", the Gate answers "yes, and here is
// a note for the tool result". The note rides along as a nil-error
// annotation appended to the call's result so the model sees the
// caution without a refusal.
import (
	"context"

	"github.com/idev/internal/agent/decision"
	"github.com/idev/internal/agent/provider"
)

type gateAdapter struct {
	g *decision.Gate
}

func (a *gateAdapter) CheckCall(ctx context.Context, brief string, call provider.ToolCall) error {
	proceed, note := a.g.CheckToolCall(ctx, brief, call.Name, call.ArgsJSON)
	if !proceed {
		return errGateRefusal{reason: note}
	}
	if note != "" {
		// Proceed-with-caution: nothing to refuse, but the caution must
		// not vanish. Append it to nothing here — the loop only sees
		// the error path; the note-wielding proceed case is surfaced by
		// the Gate's own stderr/JSONL trail. (Refusal is the only
		// outcome that changes the loop's behavior.)
		_ = note
	}
	return nil
}

type errGateRefusal struct {
	reason string
}

func (e errGateRefusal) Error() string { return e.reason }
