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
	type vote struct {
		letter byte
		err    error
	}
	votes := make([]vote, j.cfg.Votes)
	var wg sync.WaitGroup
	for v := 0; v < j.cfg.Votes; v++ {
		wg.Add(1)
		go func(v int) {
			defer wg.Done()
			l, err := j.oneVote(ctx, prompt)
			votes[v] = vote{letter: l, err: err}
		}(v)
	}
	wg.Wait()
	for _, v := range votes {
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
// field; content holds the answer).
func (j *Jcp) oneVote(ctx context.Context, prompt string) (byte, error) {
	body, err := json.Marshal(jcpWire{
		Model:       j.cfg.Model,
		Messages:    []jcpMsg{{Role: "user", Content: prompt}},
		MaxTokens:   400, // headroom past the reasoning stretch
		Temperature: 0,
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
	resp, err := j.http.Do(req)
	if err != nil {
		return 0, fmt.Errorf("decision jcp: %w", err)
	}
	defer resp.Body.Close()
	var out jcpResponse
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return 0, fmt.Errorf("decision jcp: %w", err)
	}
	if out.Error != nil {
		return 0, fmt.Errorf("decision jcp: %s", out.Error.Message)
	}
	if len(out.Choices) == 0 {
		return 0, fmt.Errorf("decision jcp: no choices")
	}
	content := strings.TrimSpace(out.Choices[0].Message.Content)
	if content == "" {
		return 0, fmt.Errorf("decision jcp: empty content (reasoning ate the budget?)")
	}
	// The answer is the first letter of the content, whatever noise
	// follows it ("B." / "B\n" / "B — exceeds").
	first := content[0]
	if first >= 'a' && first <= 'z' {
		first = first - 'a' + 'A'
	}
	if first < 'A' || first > 'Z' {
		return 0, fmt.Errorf("decision jcp: content does not start with a letter: %q", content[:min(20, len(content))])
	}
	return first, nil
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
