package decision

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// tsHandler fakes the /v1/systemone wire: one canned answer map, and a
// record of the request body for assertions.
type tsHandler struct {
	status int
	body   map[string]map[string]any
	gotReq tsWire
}

func (h *tsHandler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/v1/systemone" {
		http.NotFound(w, r)
		return
	}
	if got := r.Header.Get("Authorization"); !strings.HasPrefix(got, "Bearer ") {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	if err := json.NewDecoder(r.Body).Decode(&h.gotReq); err != nil {
		w.WriteHeader(http.StatusBadRequest)
		return
	}
	if h.status != http.StatusOK {
		w.WriteHeader(h.status)
		w.Write([]byte(`{"detail":[{"loc":["body","state"],"msg":"Field required","type":"missing"}]}`))
		return
	}
	answers := map[string]any{}
	for id := range h.gotReq.Questions {
		if canned, ok := h.body[id]; ok {
			answers[id] = canned
		}
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"answers": answers})
}

func TestTypeSafeAskMixedQuestions(t *testing.T) {
	h := &tsHandler{status: http.StatusOK, body: map[string]map[string]any{
		"q1": {"type": "choice", "choice": "calm", "confidence": 0.7, "probabilities": map[string]float64{"angry": 0.15, "calm": 0.8, "excited": 0.05}},
		"q2": {"type": "noul", "noul": 0.98},
	}}
	srv := httptest.NewServer(h)
	defer srv.Close()

	p := NewTypeSafe(TypeSafeConfig{BaseURL: srv.URL, APIKey: "k", Model: "jev-test"})
	answers, err := p.Ask(context.Background(), "state text", []Question{
		{ID: "q1", Type: TypeChoice, Criteria: map[string]string{"calm": "x"}},
		{ID: "q2", Type: TypeNoul, Instructions: "Is this billing?"},
	})
	if err != nil {
		t.Fatalf("Ask: %v", err)
	}
	if answers["q1"].Choice != "calm" || answers["q1"].Confidence != 0.7 {
		t.Errorf("q1: %+v", answers["q1"])
	}
	if answers["q2"].Noul != 0.98 {
		t.Errorf("q2: %+v", answers["q2"])
	}
	// The wire carried the question types and criteria faithfully.
	if h.gotReq.Questions["q1"].Type != "choice" || h.gotReq.Questions["q1"].Criteria["calm"] != "x" {
		t.Errorf("wire q1: %+v", h.gotReq.Questions["q1"])
	}
	if h.gotReq.Model != "jev-test" || h.gotReq.State != "state text" {
		t.Errorf("wire envelope: %+v", h.gotReq)
	}
}

func TestTypeSafeValidationError(t *testing.T) {
	h := &tsHandler{status: http.StatusUnprocessableEntity}
	srv := httptest.NewServer(h)
	defer srv.Close()
	p := NewTypeSafe(TypeSafeConfig{BaseURL: srv.URL, APIKey: "k"})
	if _, err := p.Ask(context.Background(), "s", []Question{{ID: "q", Type: TypeNoul}}); err == nil {
		t.Fatal("expected 422 to be an error")
	}
}
