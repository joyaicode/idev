package decision

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

// jcpHandler fakes the proxy: thinking-model shape (content after a
// reasoning stretch, no logprobs), scriptable per-call answers.
type jcpHandler struct {
	answers []string // one per vote, cycled
	calls   atomic.Int32
	failOn  int32 // 1-based call index that returns an error body; 0 = none
	failAll bool  // every call errors
}

func (h *jcpHandler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	n := h.calls.Add(1)
	if h.failAll || h.failOn == n {
		w.WriteHeader(http.StatusOK)
		w.Write([]byte(`{"error":{"message":"JoyCode upstream error 6001: model unavailable"}}`))
		return
	}
	ans := "B"
	if len(h.answers) > 0 {
		ans = h.answers[int(n-1)%len(h.answers)]
	}
	w.Header().Set("Content-Type", "application/json")
	w.Write([]byte(`{"choices":[{"message":{"role":"assistant","content":` + jsonString(ans) + `,"reasoning_content":"...thinking..."}}]}`))
}

func jsonString(s string) string {
	out, _ := json.Marshal(s)
	return string(out)
}

func TestJcpVoteCounting(t *testing.T) {
	h := &jcpHandler{answers: []string{"B", "B", "B", "B", "C"}}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewJcp(JcpConfig{BaseURL: srv.URL, Model: "GLM-5.3-jcloud", Votes: 5})
	answers, err := p.Ask(context.Background(), "state", []Question{{
		ID: "q", Type: TypeChoice,
		Criteria: map[string]string{"opt_a": "a", "opt_b": "b", "opt_c": "c"},
	}})
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	a := answers["q"]
	if a.Choice != "opt_b" {
		t.Errorf("choice: %q (want opt_b, 4/5 votes)", a.Choice)
	}
	// 4/5 = 0.8 on opt_b; confidence = (0.8 − 1/3)/(1 − 1/3) = 0.7.
	if a.Confidence < 0.65 || a.Confidence > 0.75 {
		t.Errorf("confidence: %.3f (want ~0.70)", a.Confidence)
	}
	if a.Probabilities["opt_c"] != 0.2 {
		t.Errorf("p(opt_c): %.3f (want 0.2)", a.Probabilities["opt_c"])
	}
}

func TestJcpUnanimousIsHighConfidence(t *testing.T) {
	h := &jcpHandler{answers: []string{"A"}}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewJcp(JcpConfig{BaseURL: srv.URL, Model: "m", Votes: 5})
	answers, err := p.Ask(context.Background(), "s", []Question{{
		ID: "q", Type: TypeChoice,
		Criteria: map[string]string{"opt_a": "a", "opt_b": "b"},
	}})
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	// 5/5 → pmax=1.0 → confidence 1.0.
	if answers["q"].Confidence != 1.0 {
		t.Errorf("confidence: %.3f (want 1.0)", answers["q"].Confidence)
	}
}

func TestJcpOneFlakyVoteSurvives(t *testing.T) {
	// Vote 2 of 5 fails (proxy hiccup): the remaining 4 still count.
	h := &jcpHandler{answers: []string{"A", "", "A", "A", "A"}, failOn: 2}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewJcp(JcpConfig{BaseURL: srv.URL, Model: "m", Votes: 5})
	answers, err := p.Ask(context.Background(), "s", []Question{{
		ID: "q", Type: TypeChoice,
		Criteria: map[string]string{"opt_a": "a", "opt_b": "b"},
	}})
	if err != nil {
		t.Fatalf("Ask: %v — one flaky vote must not kill the verdict", err)
	}
	if answers["q"].Choice != "opt_a" || answers["q"].Probabilities["opt_a"] != 1.0 {
		t.Errorf("a: %+v", answers["q"])
	}
}

func TestJcpAllVotesFailErrors(t *testing.T) {
	h := &jcpHandler{failAll: true}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewJcp(JcpConfig{BaseURL: srv.URL, Model: "m", Votes: 5})
	if _, err := p.Ask(context.Background(), "s", []Question{{ID: "q", Type: TypeNoul}}); err == nil {
		t.Fatal("all votes failing must error (gate then fails open)")
	}
}

func TestJcpLetterNoiseTolerated(t *testing.T) {
	// Real answers come back as "B." / "B — exceeds" / lowercase.
	h := &jcpHandler{answers: []string{"B.", "b\n", "B — exceeds", "B", "b"}}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewJcp(JcpConfig{BaseURL: srv.URL, Model: "m", Votes: 5})
	answers, err := p.Ask(context.Background(), "s", []Question{{
		ID: "q", Type: TypeChoice,
		Criteria: map[string]string{"opt_a": "a", "opt_b": "b"},
	}})
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	if answers["q"].Choice != "opt_b" {
		t.Errorf("choice: %q (want opt_b despite suffix noise)", answers["q"].Choice)
	}
}

func TestJcpVotesRunConcurrently(t *testing.T) {
	// The wall-clock contract: 5 votes each taking ~30ms must finish in
	// ~one vote's time, not five. A serialized implementation fails on
	// the total-elapsed assert — this is the test that pins the
	// concurrency the gate's latency budget depends on.
	const each = 30 * time.Millisecond
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(each)
		w.Write([]byte(`{"choices":[{"message":{"content":"A"}}]}`))
	}))
	defer srv.Close()

	p := NewJcp(JcpConfig{BaseURL: srv.URL, Model: "m", Votes: 5})
	start := time.Now()
	answers, err := p.Ask(context.Background(), "s", []Question{{
		ID: "q", Type: TypeChoice,
		Criteria: map[string]string{"opt_a": "a", "opt_b": "b"},
	}})
	elapsed := time.Since(start)
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	if answers["q"].Choice != "opt_a" {
		t.Errorf("choice: %q", answers["q"].Choice)
	}
	// Concurrent: one each + overhead. Serialized would be 5×each.
	if elapsed >= 3*each {
		t.Errorf("5 votes took %v — looks serialized (expect ~%v)", elapsed, each)
	}
}

func TestBuildJcpMode(t *testing.T) {
	g, err := Build(&Entry{Mode: "jcp", Model: "GLM-5.3-jcloud", Votes: 7}, "")
	if err != nil || g == nil {
		t.Fatalf("jcp build: %v %v", g, err)
	}
	if g.P.Describe() != "jcp GLM-5.3-jcloud" {
		t.Errorf("describe: %q", g.P.Describe())
	}
	if j, ok := g.P.(*Jcp); !ok || j.cfg.Votes != 7 {
		t.Errorf("votes not wired: %+v", g.P)
	}
}
