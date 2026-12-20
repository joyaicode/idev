package main

// gateAdapter is the bridge between loop.ToolGate and decision.Gate.
// CheckCall refuses (error) or allows (nil); AnnotateCall surfaces the
// Gate's proceed-with-caution notes so the model sees its own
// uncertainty in the tool result — a JSONL-only trace is for people,
// not for the model about to act on this very call. The note is
// regenerated per AnnotateCall because the Gate's CheckToolCall is
// one-shot: it vets and notes in one pass, so the adapter caches the
// note from the check and hands it back on the annotate call.
import (
	"context"

	"github.com/idev/internal/agent/decision"
	"github.com/idev/internal/agent/provider"
)

type gateAdapter struct {
	g *decision.Gate
	// lastNote is the caution from the most recent CheckCall; the loop
	// always calls CheckCall first, then AnnotateCall for the same
	// call. Single-goroutine by construction: runTurn's phase 2 is
	// serial.
	lastNote string
}

func (a *gateAdapter) CheckCall(ctx context.Context, brief string, call provider.ToolCall) error {
	proceed, note := a.g.CheckToolCall(ctx, brief, call.Name, call.ArgsJSON)
	a.lastNote = note
	if !proceed {
		return errGateRefusal{reason: note}
	}
	return nil
}

func (a *gateAdapter) AnnotateCall(ctx context.Context, brief string, call provider.ToolCall) string {
	return a.lastNote
}

type errGateRefusal struct {
	reason string
}

func (e errGateRefusal) Error() string { return e.reason }
