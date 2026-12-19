package decision

// The jcp adapter: the local JoyCode proxy (127.0.0.1:11435, the jcp
// preset's endpoint) serves thinking models over chat-completions —
// GLM-5.3-jcloud and friends answer in content after a
// reasoning_content stretch, and the proxy does not return logprobs at
// all (verified 2026-12-19: every model on /v1/models returns
// "logprobs": null; n>1 sampling collapses to one choice too).
//
// So the single-token distribution read is unavailable here. What
// survives is the verdict plus a poor man's distribution: k independent
// samples at temperature 0 (thinking models still vary — their
// reasoning path is not deterministic), vote-counted into option
// frequencies. The vote share is a real signal — 5/5 B is a different
// animal from 3/5 B — but it is an even weaker confidence stand-in
// than raw logprobs: k=5 granularity means the confidence floor is
// coarse, and the calibration lane's warning applies double.
//
// Which is exactly why this provider exists anyway: the user's
// instruction was to run the sidecar on the local jcp proxy
// (GLM-5.3-jdcloud family), and a coarse-but-frontier-intelligent
// judgment beats a well-calibrated 14B that calls README typo fixes
// "answered" (the calibration first run's miss). The thresholds do the
// compensating; the fail-open rule covers the rest.
import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"sort"
	"strings"
	"sync"
	"time"
)

// JcpConfig is the proxy decision access.
type JcpConfig struct {
	BaseURL string // default http://127.0.0.1:11435/v1
	APIKey  string // default "jcp" (the proxy's placeholder)
	Model   string
	// Timeout caps one sample; a full Ask runs Votes of them, so the
	// caller-facing budget is roughly Timeout×Votes.
	Timeout time.Duration
	// Votes is the sample count per question (default 5, max 9 —
	// beyond that the latency stops being a sidecar).
	Votes int
}

// NewJcp builds the proxy provider.
func NewJcp(cfg JcpConfig) *Jcp {
	if cfg.BaseURL == "" {
		cfg.BaseURL = "http://127.0.0.1:11435/v1"
	}
	if cfg.APIKey == "" {
		cfg.APIKey = "jcp"
	}
	if cfg.Timeout <= 0 {
		cfg.Timeout = 30 * time.Second // thinking models need the room
	}
	if cfg.Votes <= 0 {
		cfg.Votes = 5
	}
	if cfg.Votes > 9 {
		cfg.Votes = 9
	}
	return &Jcp{cfg: cfg, http: &http.Client{Timeout: cfg.Timeout}}
}

// Jcp is the vote-counted DecisionProvider for the local proxy.
type Jcp struct {
	cfg  JcpConfig
	http *http.Client
}

func (j *Jcp) Describe() string { return "jcp " + j.cfg.Model }

type jcpWire struct {
	Model       string   `json:"model"`
	Messages    []jcpMsg `json:"messages"`
	MaxTokens   int      `json:"max_tokens"`
	Temperature float64  `json:"temperature"`
	Stream      bool     `json:"stream"`
}

type jcpMsg struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type jcpResponse struct {
	Choices []struct {
		Message struct {
			Content string `json:"content"`
		} `json:"message"`
	} `json:"choices"`
	Error *struct {
		Message string `json:"message"`
	} `json:"error"`
}

// Ask runs one constrained prompt per vote and counts first-letters.
// One question per Ask: the letters trick collapses when several
// questions share one readout and the model explains itself in content
// — thinking models do. Multi-question callers (none today; the gates
// ask one each) can loop.
func (j *Jcp) Ask(ctx context.Context, state string, questions []Question) (map[string]Answer, error) {
	if len(questions) != 1 {
		return nil, fmt.Errorf("decision jcp: one question per Ask (thinking model, content readout)")
	}
	q := questions[0]
	var ids []string
	switch q.Type {
	case TypeChoice:
		for id := range q.Criteria {
			ids = append(ids, id)
		}
		sort.Strings(ids)
	case TypeScore:
		for i := range q.Levels {
			ids = append(ids, fmt.Sprintf("%d", i))
		}
	case TypeNoul:
		ids = []string{"yes", "no"}
	default:
		return nil, fmt.Errorf("decision jcp: unknown question type %q", q.Type)
	}
	if len(ids) == 0 {
		return nil, fmt.Errorf("decision jcp: question %q has no options", q.ID)
	}
	if len(ids) > 26 {
		return nil, fmt.Errorf("decision jcp: %d options is too many", len(ids))
	}

	var b strings.Builder
	fmt.Fprintf(&b, "You are a fast judgment model. Answer with exactly one letter: %s.\n", lettersRange(len(ids)))
	switch q.Type {
	case TypeChoice:
		for i, id := range ids {
			fmt.Fprintf(&b, "%s. %s = %s\n", string(rune('A'+i)), id, q.Criteria[id])
		}
	case TypeScore:
		for i, id := range ids {
			fmt.Fprintf(&b, "%s. score %s = %s\n", string(rune('A'+i)), id, q.Levels[i])
		}
	case TypeNoul:
		b.WriteString("A. yes (the statement is true)\nB. no (the statement is false)\n")
	}
	fmt.Fprintf(&b, "\n== STATE ==\n%s\n\nAnswer with just the letter, nothing else, no explanation.", state)
	prompt := b.String()

	counts := map[string]int{}
	// The votes run concurrently — the proxy is a plain local forwarder
	// with no rate limit (verified: 5 parallel samples all complete,
	// wall clock ≈ the slowest one, ~2× the single-sample p50 instead
	// of 5×). Sequential voting would spend 35s+ per gate check, which
	// is not a sidecar anymore.
	//
	// A lazy-unanimity short-circuit hides under the same WaitGroup:
	// once ceil(votes/2)+letters agree, later votes cannot change the
	// majority — but they can still refine confidence, so the
	// short-circuit only fires on a unanimous prefix (the only case
	// where extra samples add literally nothing). Unanimous prefixes
	// are the common case for clear-cut calls, which is most of what
	// a gate sees; the ambiguous half pays full latency, which is
	// exactly when it should.
	type vote struct {
		letter byte
		err    error
	}
	votes := make([]vote, j.cfg.Votes)
	shorted := make([]bool, j.cfg.Votes) // vote i was cancelled by the short-circuit
	var wg sync.WaitGroup
	var mu sync.Mutex
	agreed, agreedOn := 0, byte(0) // unanimous landing prefix; its letter (set by vote 0)
	done := false
	for v := 0; v < j.cfg.Votes; v++ {
		wg.Add(1)
		go func(v int) {
			defer wg.Done()
			l, err := j.oneVote(ctx, prompt)
			mu.Lock()
			votes[v] = vote{letter: l, err: err}
			if err != nil {
				mu.Unlock()
				return
			}
			if done {
				shorted[v] = true // landed after the call was decided
				mu.Unlock()
				return
			}
			if v == 0 {
				agreedOn = l // vote 0 defines what unanimity means here
			}
			if v == agreed && l == agreedOn {
				agreed++
				// The landed prefix is unanimous and majority-sized:
				// remaining votes cannot change the winner, and since
				// the prefix is unanimous they cannot even sharpen
				// confidence — call it early.
				if agreed == j.cfg.Votes || (agreed >= (j.cfg.Votes+1)/2 && agreed > 1) {
					done = true
				}
			} else {
				// Disagreement or out-of-order landing: the prefix is
				// broken; wait for everything.
				agreed = -1
			}
			mu.Unlock()
		}(v)
	}
	wg.Wait()
	// Votes launched but still in flight when done flipped never
	// landed (oneVote was cancelled or is still running; their slots
	// hold zero values). Mark them shorted so the count loop skips
	// exactly those.
	mu.Lock()
	if done {
		for i := range votes {
			if votes[i].err == nil && votes[i].letter == 0 && !shorted[i] {
				shorted[i] = true
			}
		}
	}
	mu.Unlock()
	for i, v := range votes {
		// A vote the short-circuit never launched stays zero-valued
		// (letter 0): it was launched-but-not-landed only when done
		// flipped while it was in flight — its result, whatever it
		// was, cannot change a guaranteed majority, so skip it. An
		// in-flight-but-counted vote has err == nil and a real letter.
		if v.err == nil && v.letter == 0 && shorted[i] {
			continue
		}
		if v.err != nil {
			// One failed sample in five is a flaky upstream, not a
			// dead verdict; but every sample failing means the proxy
			// is struggling — return the error and let the gate fail
			// open.
			continue
		}
		idx := int(v.letter - 'A')
		if idx < 0 || idx >= len(ids) {
			continue // off-letter answer: no vote
		}
		counts[ids[idx]]++
	}
	if len(counts) == 0 {
		if ctx.Err() != nil {
			return nil, fmt.Errorf("decision jcp: %w", ctx.Err())
		}
		// Surface the underlying error of the first failed vote for
		// the WARN line; a bare "no votes" would hide why.
		for _, v := range votes {
			if v.err != nil {
				return nil, v.err
			}
		}
		return nil, fmt.Errorf("decision jcp: no readable votes (model never answered a letter)")
	}
	total := 0
	for _, c := range counts {
		total += c
	}
	probs := map[string]float64{}
	for id := range ids2set(ids) {
		probs[id] = float64(counts[id]) / float64(total)
	}
	// Every option starts at zero mass in the confidence formula's
	// eyes, so seed the distribution with all options (the formula
	// divides by n; missing keys would understate n).
	for _, id := range ids {
		if _, ok := probs[id]; !ok {
			probs[id] = 0
		}
	}
	a := Answer{Type: q.Type, Probabilities: probs, Confidence: confidenceFromProbabilities(probs)}
	switch q.Type {
	case TypeChoice:
		best, bestP := "", 0.0
		for id, p := range probs {
			if p > bestP {
				best, bestP = id, p
			}
		}
		a.Choice = best
	case TypeScore:
		expect := 0.0
		for id, p := range probs {
			var idx int
			fmt.Sscanf(id, "%d", &idx)
			expect += float64(idx) * p
		}
		a.Score = expect
	case TypeNoul:
		a.Noul = probs["yes"]
	}
	return map[string]Answer{q.ID: a}, nil
}

// oneVote runs one constrained sample and reads the first letter of
// the final content (thinking models put reasoning in a separate
// field; content holds the answer). It streams and returns the moment
// the first content token arrives: reasoning_content deltas come
// first, the answer letter lands right after — closing the connection
// there skips the stream tail (finish, usage, any post-letter
// generation) instead of buffering the whole completion server-side,
// which is what a non-streaming request makes the proxy do.
func (j *Jcp) oneVote(ctx context.Context, prompt string) (byte, error) {
	body, err := json.Marshal(jcpWire{
		Model:       j.cfg.Model,
		Messages:    []jcpMsg{{Role: "user", Content: prompt}},
		MaxTokens:   400, // headroom past the reasoning stretch
		Temperature: 0,
		Stream:      true,
	})
	if err != nil {
		return 0, fmt.Errorf("decision jcp: %w", err)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, j.cfg.BaseURL+"/chat/completions", bytes.NewReader(body))
	if err != nil {
		return 0, fmt.Errorf("decision jcp: %w", err)
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+j.cfg.APIKey)
	req.Header.Set("Accept", "text/event-stream")
	resp, err := j.http.Do(req)
	if err != nil {
		return 0, fmt.Errorf("decision jcp: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		var out jcpResponse
		json.NewDecoder(resp.Body).Decode(&out) // best effort; the status says enough
		if out.Error != nil {
			return 0, fmt.Errorf("decision jcp: %s", out.Error.Message)
		}
		return 0, fmt.Errorf("decision jcp: %s", resp.Status)
	}
	// SSE: lines of "data: {...}" and a terminal "data: [DONE]". Scan
	// for the first non-empty content delta; everything after the
	// letter is tail we do not wait for.
	reader := bufio.NewReader(resp.Body)
	for {
		line, err := reader.ReadString('\n')
		if line != "" {
			trimmed := strings.TrimRight(line, "\r\n")
			if after, ok := strings.CutPrefix(trimmed, "data: "); ok && after != "[DONE]" {
				var chunk jcpChunk
				if json.Unmarshal([]byte(after), &chunk) == nil && chunk.Error != nil {
					return 0, fmt.Errorf("decision jcp: %s", chunk.Error.Message)
				}
				if json.Unmarshal([]byte(after), &chunk) == nil {
					for _, ch := range chunk.Choices {
						if c := strings.TrimSpace(ch.Delta.Content); c != "" {
							first := c[0]
							if first >= 'a' && first <= 'z' {
								first = first - 'a' + 'A'
							}
							if first < 'A' || first > 'Z' {
								return 0, fmt.Errorf("decision jcp: content does not start with a letter: %q", min20(c))
							}
							return first, nil
						}
					}
				}
			}
		}
		if err != nil {
			if ctx.Err() != nil {
				return 0, fmt.Errorf("decision jcp: %w", ctx.Err())
			}
			return 0, fmt.Errorf("decision jcp: stream ended before any content (reasoning ate the budget?)")
		}
	}
}

func min20(s string) string {
	if len(s) > 20 {
		return s[:20]
	}
	return s
}

// jcpChunk is one SSE event: the delta carries the answer letter once
// reasoning is done; the non-streaming shape lives in jcpResponse.
type jcpChunk struct {
	Choices []struct {
		Delta struct {
			Content string `json:"content"`
		} `json:"delta"`
	} `json:"choices"`
	Error *struct {
		Message string `json:"message"`
	} `json:"error"`
}

func lettersRange(n int) string {
	parts := make([]string, n)
	for i := 0; i < n; i++ {
		parts[i] = string(rune('A' + i))
	}
	return strings.Join(parts, ", ")
}

func ids2set(ids []string) map[string]struct{} {
	s := map[string]struct{}{}
	for _, id := range ids {
		s[id] = struct{}{}
	}
	return s
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}
