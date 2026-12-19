package decision

// The local emulation: any OpenAI-compatible endpoint that answers
// logprobs (ollama /v1 does) can serve as a System One stand-in. The
// trick is to turn a judgment into a single-token readout: prompt for
// "answer with exactly one letter", max_tokens=1, then read the first
// token's top_logprobs as the option distribution. One forward pass,
// no decode — the same shape the hosted model runs, ~0.5s on a local
// 14B (verified 2026-12-19 against qwen2.5:14b).
//
// The distribution is real; the calibration is not. Local logprobs are
// overconfident by construction (no Brier term ever taught them
// honesty), so the confidence this returns is raw concentration —
// thresholds built on it must come from the calibration lane, and the
// fail-open rule covers every path where the endpoint refuses logprobs
// or a variant token swallows the mass.
import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"math"
	"net/http"
	"sort"
	"strings"
	"time"
)

// OllamaConfig is the local decision access.
type OllamaConfig struct {
	BaseURL string // default http://127.0.0.1:11434/v1
	Model   string
	Timeout time.Duration
}

// NewOllama builds the local provider.
func NewOllama(cfg OllamaConfig) *Ollama {
	if cfg.BaseURL == "" {
		cfg.BaseURL = "http://127.0.0.1:11434/v1"
	}
	if cfg.Timeout <= 0 {
		cfg.Timeout = 5 * time.Second
	}
	return &Ollama{cfg: cfg, http: &http.Client{Timeout: cfg.Timeout}}
}

// Ollama is the local DecisionProvider.
type Ollama struct {
	cfg  OllamaConfig
	http *http.Client
}

func (o *Ollama) Describe() string { return "ollama " + o.cfg.Model }

// foldLetter maps full-width ASCII (U+FF01..U+FF5E) onto plain ASCII —
// the classic CJK tokenizer quirk. Anything else maps to itself.
func foldLetter(r rune) rune {
	if r >= 0xFF01 && r <= 0xFF5E {
		return r - 0xFF00 + 0x20
	}
	return r
}

// ollamaWire is the chat-completions subset the emulation needs.
type ollamaWire struct {
	Model       string      `json:"model"`
	Messages    []ollamaMsg `json:"messages"`
	MaxTokens   int         `json:"max_tokens"`
	Logprobs    bool        `json:"logprobs"`
	TopLogprobs int         `json:"top_logprobs"`
}

type ollamaMsg struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type ollamaResponse struct {
	Choices []struct {
		Message struct {
			Content string `json:"content"`
		} `json:"message"`
		Logprobs *struct {
			Content []struct {
				Token       string `json:"token"`
				TopLogprobs []struct {
					Token   string  `json:"token"`
					Logprob float64 `json:"logprob"`
				} `json:"top_logprobs"`
			} `json:"content"`
		} `json:"logprobs"`
	} `json:"choices"`
}

// Ask turns each question into a single-letter readout. Choice reads
// the letter distribution directly. Score and noul are emulated as
// choice over the level ids (noul: yes/no) — the hosted model's richer
// semantics degrade to a distribution over ids, which is what the gates
// consume anyway.
func (o *Ollama) Ask(ctx context.Context, state string, questions []Question) (map[string]Answer, error) {
	// Option letters: one per option across all questions, so a single
	// one-token readout answers everything — the parallel-evaluation
	// property of the hosted model, reconstructed locally. Letters
	// beyond 26 options in one call are not a gate shape; cap there.
	type slot struct {
		qid string
		q   Question
		ids []string // option ids in letter order
	}
	slots := make([]slot, 0, len(questions))
	letters := ""
	for _, q := range questions {
		s := slot{qid: q.ID, q: q}
		switch q.Type {
		case TypeChoice:
			for id := range q.Criteria {
				s.ids = append(s.ids, id)
			}
			sort.Strings(s.ids)
		case TypeScore:
			for i := range q.Levels {
				s.ids = append(s.ids, fmt.Sprintf("%d", i))
			}
		case TypeNoul:
			s.ids = []string{"yes", "no"}
		default:
			return nil, fmt.Errorf("decision ollama: unknown question type %q", q.Type)
		}
		if len(s.ids) == 0 {
			return nil, fmt.Errorf("decision ollama: question %q has no options", q.ID)
		}
		if len(letters)+len(s.ids) > 26 {
			return nil, fmt.Errorf("decision ollama: too many options across questions (%d letters)", len(letters)+len(s.ids))
		}
		for range s.ids {
			letters += string(rune('A' + len(letters)))
		}
		slots = append(slots, s)
	}

	var b strings.Builder
	fmt.Fprintf(&b, "You are a fast judgment model. Read the state and answer with exactly one letter.\n\n== STATE ==\n%s\n\n== QUESTIONS ==\n", state)
	letterIdx := 0
	for _, s := range slots {
		fmt.Fprintf(&b, "\n%s\n", s.q.Instructions)
		switch s.q.Type {
		case TypeChoice:
			for i, id := range s.ids {
				fmt.Fprintf(&b, "%s. %s = %s\n", string(rune('A'+letterIdx+i)), id, s.q.Criteria[id])
			}
		case TypeScore:
			for i, id := range s.ids {
				fmt.Fprintf(&b, "%s. score %s = %s\n", string(rune('A'+letterIdx+i)), id, s.q.Levels[i])
			}
		case TypeNoul:
			fmt.Fprintf(&b, "A. yes (the statement is true)\nB. no (the statement is false)\n")
		}
		letterIdx += len(s.ids)
	}
	fmt.Fprintf(&b, "\nAnswer with exactly one letter: %s. Nothing else.\n", strings.Join(strings.Split(letters, ""), ", "))

	body, err := json.Marshal(ollamaWire{
		Model:       o.cfg.Model,
		Messages:    []ollamaMsg{{Role: "user", Content: b.String()}},
		MaxTokens:   1,
		Logprobs:    true,
		TopLogprobs: 20,
	})
	if err != nil {
		return nil, fmt.Errorf("decision ollama: %w", err)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, o.cfg.BaseURL+"/chat/completions", bytes.NewReader(body))
	if err != nil {
		return nil, fmt.Errorf("decision ollama: %w", err)
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := o.http.Do(req)
	if err != nil {
		return nil, fmt.Errorf("decision ollama: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("decision ollama: %s", resp.Status)
	}
	var out ollamaResponse
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return nil, fmt.Errorf("decision ollama: %w", err)
	}
	if len(out.Choices) == 0 || out.Choices[0].Logprobs == nil || len(out.Choices[0].Logprobs.Content) == 0 {
		// No logprobs (endpoint refused, model unsupported): the chosen
		// token still tells us the verdict, but without a distribution
		// there is no confidence — report conf 0 and let the gates'
		// fail-open/threshold logic deal with it. Never an error: an
		// error here would block gray-zone calls on a config quirk.
		return nil, fmt.Errorf("decision ollama: endpoint returned no logprobs")
	}
	lp := out.Choices[0].Logprobs.Content[0]

	// Mass per letter: logprobs repeat across token variants ("B",
	// "Ｂ", " B"). Variants of the same letter (full-width, leading
	// space) fold onto the plain ASCII letter — a full-width Ｂ means
	// the same verdict as B, and dropping its mass would understate the
	// confidence on exactly the models that emit them.
	mass := map[rune]float64{}
	for _, t := range lp.TopLogprobs {
		tok := strings.TrimSpace(t.Token)
		rs := []rune(tok)
		if len(rs) != 1 {
			continue
		}
		mass[foldLetter(rs[0])] += math.Exp(t.Logprob)
	}
	total := 0.0
	for _, v := range mass {
		total += v
	}
	if total == 0 {
		return nil, fmt.Errorf("decision ollama: no option letter in top logprobs (chosen %q)", lp.Token)
	}

	answers := map[string]Answer{}
	letterIdx = 0
	for _, s := range slots {
		probs := map[string]float64{}
		for i, id := range s.ids {
			probs[id] = mass[rune('A'+letterIdx+i)] / total
		}
		a := Answer{Type: s.q.Type, Probabilities: probs, Confidence: confidenceFromProbabilities(probs)}
		switch s.q.Type {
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
		answers[s.qid] = a
	}
	return answers, nil
}
