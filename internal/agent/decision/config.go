package decision

// The decision block rides in the existing channels.yaml. Two entry
// points (main REPL, fan) already load that file; a separate
// decision.yaml would mean two discovery paths and two loaders for what
// is just one more model access. channelFile ignores unknown keys, so
// adding the block is backward compatible — absent block means no
// sidecar, every gate no-ops, golden baselines do not drift.
//
// Configuration is read once at startup and never follows /use: the
// judgment model and the conversation model are deliberately decoupled
// (and the live loop's provider binding is a value anyway).
import (
	"fmt"
	"os"
	"time"

	"go.yaml.in/yaml/v3"
)

// Entry is the on-disk shape of the decision: block.
type Entry struct {
	// Mode: "ollama" (default, local), "typesafe", "jcp", or "off".
	Mode string `yaml:"mode,omitempty"`
	// Model is the decision model name (ollama tag, typesafe model, or
	// jcp proxy model — the GLM-5.3-jdcloud family on 11435).
	Model string `yaml:"model,omitempty"`
	// BaseURL overrides the per-mode default endpoint.
	BaseURL string `yaml:"base_url,omitempty"`
	// APIKeyEnv names the env var holding the hosted key (typesafe).
	APIKeyEnv string `yaml:"api_key_env,omitempty"`
	// APIKey is the literal key — fine for the proxy's placeholder,
	// real secrets belong in APIKeyEnv (the channels.yaml convention).
	APIKey string `yaml:"api_key,omitempty"`
	// TimeoutSecs caps one sample; default per mode (ollama 5s, jcp 30s
	// — thinking models need the room, and a jcp Ask runs 5 votes).
	TimeoutSecs int `yaml:"timeout_s,omitempty"`
	// Votes is the jcp sample count per question (default 5, max 9).
	Votes int `yaml:"votes,omitempty"`
	// Gate carries the calibration-produced thresholds; absent means
	// the conservative defaults.
	Gate *GateEntry `yaml:"gate,omitempty"`
}

// GateEntry is the on-disk threshold set.
type GateEntry struct {
	ToolGateAct    float64 `yaml:"tool_gate_conf,omitempty"`
	ToolGateBlock  float64 `yaml:"tool_gate_block_conf,omitempty"`
	FanoutMinScore float64 `yaml:"fanout_min_score,omitempty"`
	FanoutAct      float64 `yaml:"fanout_conf,omitempty"`
	ReportBlock    float64 `yaml:"report_conf,omitempty"`
}

// Build turns an Entry into a Gate (nil Gate when off/unconfigured).
// An entry that names a model but lacks everything else is fine — every
// field has a per-mode default. An entry with no model at all is
// "configured but empty": warn and off, the same fail-open posture as a
// missing block.
func Build(e *Entry, logDir string) (*Gate, error) {
	if e == nil || e.Mode == "" || e.Mode == "off" {
		return nil, nil
	}
	if e.Model == "" {
		return nil, fmt.Errorf("decision: mode %q set but no model named; sidecar disabled", e.Mode)
	}
	thr := DefaultThresholds()
	if e.Gate != nil {
		if e.Gate.ToolGateAct != 0 {
			thr.ToolGateAct = e.Gate.ToolGateAct
		}
		if e.Gate.ToolGateBlock != 0 {
			thr.ToolGateBlock = e.Gate.ToolGateBlock
		}
		if e.Gate.FanoutMinScore != 0 {
			thr.FanoutMinScore = e.Gate.FanoutMinScore
		}
		if e.Gate.FanoutAct != 0 {
			thr.FanoutAct = e.Gate.FanoutAct
		}
		if e.Gate.ReportBlock != 0 {
			thr.ReportBlock = e.Gate.ReportBlock
		}
	}
	timeout := time.Duration(e.TimeoutSecs) * time.Second
	g := &Gate{Thr: thr, LogDir: logDir}
	switch e.Mode {
	case "ollama", "": // default mode is local
		g.P = NewOllama(OllamaConfig{BaseURL: e.BaseURL, Model: e.Model, Timeout: timeout})
	case "jcp":
		g.P = NewJcp(JcpConfig{BaseURL: e.BaseURL, APIKey: apiKeyFrom(e), Model: e.Model, Timeout: timeout, Votes: e.Votes})
	case "typesafe":
		key := ""
		if e.APIKeyEnv != "" {
			key = os.Getenv(e.APIKeyEnv)
		}
		g.P = NewTypeSafe(TypeSafeConfig{BaseURL: e.BaseURL, APIKey: key, Model: e.Model, Timeout: timeout})
	default:
		return nil, fmt.Errorf("decision: unknown mode %q (ollama, jcp, typesafe, off)", e.Mode)
	}
	return g, nil
}

// apiKeyFrom reads the key the same way every jcp channel entry does:
// the literal wins, the env var is the alternative, and the proxy's
// placeholder ("jcp") is the default nobody has to write.
func apiKeyFrom(e *Entry) string {
	if e.APIKey != "" {
		return e.APIKey
	}
	if e.APIKeyEnv != "" {
		return os.Getenv(e.APIKeyEnv)
	}
	return ""
}

// Load reads a decision Entry from the raw channels.yaml node the
// provider package carried out. Absent node → (nil, nil): the sidecar
// stays off and every gate no-ops. Present-but-broken is an error the
// caller surfaces as a WARN, not a startup failure — fail open starts
// at configuration, not just at request time.
func Load(node yaml.Node) (*Entry, error) {
	if node.Kind == 0 {
		return nil, nil
	}
	var e Entry
	if err := node.Decode(&e); err != nil {
		return nil, fmt.Errorf("decision: parse decision block: %w", err)
	}
	return &e, nil
}
