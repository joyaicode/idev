// Package decision is the judgment sidecar: a fast, prefill-only model
// that answers typed questions (choice / score / noul) with probability
// distributions instead of generated text — the TypeSafe "System One"
// shape. Where the chat Provider is the slow deliberator, this is the
// quick gate: ~100ms, one forward pass, no decode.
//
// Why it exists: the kernel's tool guardrails are counters and code —
// Deny regexes, frontmatter pools, the loop's turn budget. They cover
// the black and the white. The gray zone — a tool call whose fields are
// all present and whose path is all legal, but whose content answers a
// question nobody asked — had no check at all (the ch04 experiment 4-5
// failure shape). This package is that check.
//
// Two rules govern everything here:
//
//   - Fail open. A judgment model is an accelerator, not an authority.
//     Every Ask error, timeout, or absent configuration resolves to
//     "allow" — the deterministic Deny rules below it stay in force
//     regardless. The loop's guardrails are counters, not scores; this
//     package is a contained exception, and an exception that blocks on
//     infrastructure failure is a bug.
//
//   - Confidence is concentration, not correctness. The confidence
//     field measures how peaked the probability distribution is
//     ((pmax − 1/n) / (1 − 1/n) for choice). TypeSafe calibrates it with
//     RLCD (a Brier term in the reward); the local ollama emulation does
//     not calibrate at all — its confidence is raw logprob concentration
//     and the thresholds that gate on it must come from the calibration
//     lane (evals/decision/), never from TypeSafe's docs.
package decision

import "context"

// Provider is the one interface the gates depend on. One call carries
// any number of questions because the underlying model evaluates them
// in parallel against the same state — one forward pass, no per-question
// round trip.
type Provider interface {
	// Ask evaluates questions against state and returns one Answer per
	// Question.ID.
	Ask(ctx context.Context, state string, questions []Question) (map[string]Answer, error)
	// Describe names the provider for logs and the calibration lane.
	Describe() string
}

// Question types — the three TypeSafe primitives the gates use.
const (
	TypeChoice = "choice"
	TypeScore  = "score"
	TypeNoul   = "noul"
)

// Question is one typed judgment. Criteria carries the per-type payload:
// a map of option-id → judging text for choice, an ordered level list
// (position is the score) for score, nothing for noul (Instructions
// holds the statement).
type Question struct {
	ID           string
	Type         string
	Instructions string
	Criteria     map[string]string
	Levels       []string
}

// Answer is the model's judgment on one Question. Only the field
// matching Type is meaningful; Probabilities is always the full
// distribution the answer was derived from.
type Answer struct {
	Type          string
	Choice        string
	Score         float64
	Noul          float64
	Confidence    float64
	Probabilities map[string]float64
}

// confidenceFromProbabilities collapses a distribution into the
// concentration scalar, the formula TypeSafe documents for choice:
// (pmax − 1/n) / (1 − 1/n) — 1.0 when all mass sits on one option, 0.0
// when uniform. The local emulation reuses it so both providers report
// the same shape of number (calibration is a separate matter).
func confidenceFromProbabilities(p map[string]float64) float64 {
	if len(p) == 0 {
		return 0
	}
	pmax := 0.0
	for _, v := range p {
		if v > pmax {
			pmax = v
		}
	}
	n := float64(len(p))
	return (pmax - 1/n) / (1 - 1/n)
}
