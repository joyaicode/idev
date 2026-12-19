package decision

// TypeSafe is the real wire protocol: POST /v1/systemone with
// {model, state, questions} and answers keyed by question id. The shape
// was verified against docs.typesafe.ai/api-reference (2026-12-19); no
// key exists yet, so everything here is pinned by httptest until live
// traffic can confirm — the same posture provider.go held for gateways
// before their first real request.
import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

// TypeSafeConfig is the three-line decision access for the hosted model.
type TypeSafeConfig struct {
	BaseURL string // default https://api.typesafe.ai
	APIKey  string
	Model   string // default jev-latest
	Timeout time.Duration
}

// NewTypeSafe builds the hosted provider. An empty key is allowed at
// construction — the first Ask then fails, the gate fails open, and the
// WARN says why. Building must never be the failure point.
func NewTypeSafe(cfg TypeSafeConfig) *TypeSafe {
	if cfg.BaseURL == "" {
		cfg.BaseURL = "https://api.typesafe.ai"
	}
	if cfg.Model == "" {
		cfg.Model = "jev-latest"
	}
	if cfg.Timeout <= 0 {
		cfg.Timeout = 5 * time.Second
	}
	return &TypeSafe{cfg: cfg, http: &http.Client{Timeout: cfg.Timeout}}
}

// TypeSafe is the hosted DecisionProvider.
type TypeSafe struct {
	cfg  TypeSafeConfig
	http *http.Client
}

func (t *TypeSafe) Describe() string { return "typesafe " + t.cfg.Model }

// tsWire mirrors the documented wire shape. Field names are the API's,
// not Go style — keep them byte-faithful.
type tsWire struct {
	Model     string                `json:"model"`
	State     string                `json:"state"`
	Questions map[string]tsQuestion `json:"questions"`
}

type tsQuestion struct {
	Type         string            `json:"type"`
	Instructions string            `json:"instructions"`
	Criteria     map[string]string `json:"criteria,omitempty"`
}

type tsResponse struct {
	Answers map[string]tsAnswer `json:"answers"`
}

type tsAnswer struct {
	Type          string             `json:"type"`
	Choice        string             `json:"choice"`
	Score         float64            `json:"score"`
	Noul          float64            `json:"noul"`
	Confidence    float64            `json:"confidence"`
	Probabilities map[string]float64 `json:"probabilities"`
}

func (t *TypeSafe) Ask(ctx context.Context, state string, questions []Question) (map[string]Answer, error) {
	w := tsWire{Model: t.cfg.Model, State: state, Questions: map[string]tsQuestion{}}
	for _, q := range questions {
		tsq := tsQuestion{Type: q.Type, Instructions: q.Instructions}
		switch q.Type {
		case TypeChoice:
			tsq.Criteria = q.Criteria
		case TypeScore:
			// Score levels are a positional array on the wire; the
			// question carries them as id→text so both providers share
			// the Answer shape (ollama needs ids to read logprobs).
			for i, lv := range q.Levels {
				tsq.Criteria[fmt.Sprintf("%d", i)] = lv
			}
		}
		w.Questions[q.ID] = tsq
	}
	body, err := json.Marshal(w)
	if err != nil {
		return nil, fmt.Errorf("decision typesafe: %w", err)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, t.cfg.BaseURL+"/v1/systemone", bytes.NewReader(body))
	if err != nil {
		return nil, fmt.Errorf("decision typesafe: %w", err)
	}
	req.Header.Set("Authorization", "Bearer "+t.cfg.APIKey)
	req.Header.Set("Content-Type", "application/json")
	resp, err := t.http.Do(req)
	if err != nil {
		return nil, fmt.Errorf("decision typesafe: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		detail, _ := io.ReadAll(io.LimitReader(resp.Body, 512))
		return nil, fmt.Errorf("decision typesafe: %s: %s", resp.Status, detail)
	}
	var out tsResponse
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return nil, fmt.Errorf("decision typesafe: %w", err)
	}
	answers := map[string]Answer{}
	for id, a := range out.Answers {
		answers[id] = Answer{
			Type:          a.Type,
			Choice:        a.Choice,
			Score:         a.Score,
			Noul:          a.Noul,
			Confidence:    a.Confidence,
			Probabilities: a.Probabilities,
		}
	}
	return answers, nil
}
