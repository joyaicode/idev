package decision

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// ollamaHandler fakes /chat/completions with a scripted first-token
// logprob distribution.
type ollamaHandler struct {
	tokens map[string]float64 // token → logprob
}

func (h *ollamaHandler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	var req struct {
		Model    string `json:"model"`
		Messages []struct {
			Role    string `json:"role"`
			Content string `json:"content"`
		} `json:"messages"`
		MaxTokens   int  `json:"max_tokens"`
		Logprobs    bool `json:"logprobs"`
		TopLogprobs int  `json:"top_logprobs"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	if !req.Logprobs || req.MaxTokens != 1 || req.TopLogprobs < 2 {
		w.WriteHeader(http.StatusBadRequest)
		w.Write([]byte("emulation requires logprobs, max_tokens=1"))
		return
	}
	// Build the response: chosen token = highest mass, plus variant
	// tokens ("Ｂ", " B") to exercise the mass-merging path.
	chosen, best := "", math.Inf(-1)
	for tok, lp := range h.tokens {
		if lp > best {
			chosen, best = tok, lp
		}
	}
	tops := []map[string]any{}
	for tok, lp := range h.tokens {
		tops = append(tops, map[string]any{"token": tok, "logprob": lp})
	}
	resp := map[string]any{
		"choices": []map[string]any{{
			"message":  map[string]any{"content": chosen},
			"logprobs": map[string]any{"content": []map[string]any{{"token": chosen, "top_logprobs": tops}}},
		}},
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(resp)
}

func TestOllamaChoiceDistribution(t *testing.T) {
	// A/B/C with variants: B wins, mass split across "B" and "Ｂ".
	h := &ollamaHandler{tokens: map[string]float64{
		"A": math.Log(0.0000000000001),
		"B": math.Log(0.9),
		"Ｂ": math.Log(0.07),
		"C": math.Log(0.03),
	}}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewOllama(OllamaConfig{BaseURL: srv.URL, Model: "test"})
	answers, err := p.Ask(context.Background(), "state", []Question{{
		ID: "q", Type: TypeChoice,
		Criteria: map[string]string{"opt_a": "a", "opt_b": "b", "opt_c": "c"},
	}})
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	a := answers["q"]
	if a.Choice != "opt_b" {
		t.Errorf("choice: %q (want opt_b)", a.Choice)
	}
	// exp sums: A≈1e-13, B=0.9+0.07=0.97, C=0.03 → total 1.0 → B=0.97…
	// but the 1e-13 is negligible, so B ≈ 0.97 exactly here (0.9+0.07
	// over 0.9+0.07+0.03 = 0.97).
	if math.Abs(a.Probabilities["opt_b"]-0.97) > 0.001 {
		t.Errorf("p(opt_b): %.3f", a.Probabilities["opt_b"])
	}
	// Confidence = (pmax−1/3)/(1−1/3) = (0.97−0.333)/0.667 ≈ 0.955.
	if a.Confidence < 0.94 || a.Confidence > 0.97 {
		t.Errorf("confidence: %.3f", a.Confidence)
	}
}

func TestOllamaScoreExpectation(t *testing.T) {
	h := &ollamaHandler{tokens: map[string]float64{
		"A": math.Log(0.1), "B": math.Log(0.8), "C": math.Log(0.1),
	}}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewOllama(OllamaConfig{BaseURL: srv.URL, Model: "test"})
	answers, err := p.Ask(context.Background(), "state", []Question{{
		ID: "q", Type: TypeScore, Levels: []string{"serial", "parallel", "unsure"},
	}})
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	// Expectation over levels 0/1/2 with p = .1/.8/.1 → 1.0.
	if math.Abs(answers["q"].Score-1.0) > 0.01 {
		t.Errorf("score: %.3f", answers["q"].Score)
	}
}

func TestOllamaNoLogprobsIsError(t *testing.T) {
	// Endpoint answers without logprobs: the emulation cannot read a
	// distribution. An error here is right — the gate turns it into
	// allow-with-WARN (fail open), which is the gate's test to prove.
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		json.NewEncoder(w).Encode(map[string]any{
			"choices": []map[string]any{{"message": map[string]any{"content": "B"}}},
		})
	}))
	defer srv.Close()
	p := NewOllama(OllamaConfig{BaseURL: srv.URL, Model: "test"})
	if _, err := p.Ask(context.Background(), "s", []Question{{ID: "q", Type: TypeNoul}}); err == nil {
		t.Fatal("expected error when endpoint returns no logprobs")
	}
}

func TestOllamaPromptAsksForOneLetter(t *testing.T) {
	var gotPrompt string
	h := &ollamaHandler{tokens: map[string]float64{"A": math.Log(0.9), "B": math.Log(0.1)}}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// The wrapper must consume the body once and hand the handler a
		// re-readable copy — two decodes on one body stream lose the
		// second reader (the 400 the test used to fail on).
		body, _ := io.ReadAll(r.Body)
		r.Body = io.NopCloser(bytes.NewReader(body))
		var req struct {
			Messages []struct {
				Content string `json:"content"`
			} `json:"messages"`
		}
		json.Unmarshal(body, &req)
		gotPrompt = req.Messages[0].Content
		h.ServeHTTP(w, r)
	}))
	defer srv.Close()
	p := NewOllama(OllamaConfig{BaseURL: srv.URL, Model: "test"})
	if _, err := p.Ask(context.Background(), "s", []Question{{ID: "q", Type: TypeNoul}}); err != nil {
		t.Fatalf("Ask: %v", err)
	}
	if !strings.Contains(gotPrompt, "exactly one letter") {
		t.Errorf("prompt must constrain to one letter: %q", gotPrompt)
	}
}
