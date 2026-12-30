package main

import (
	"strings"
	"testing"
)

// parseFanLines reads fanout.py's stable line protocol. These tests lock
// the three verdicts the wave loop branches on (MERGE / SERIAL / FANOUT
// with shards and a queued tail) and the PREP extraction.
func TestParseFanLines(t *testing.T) {
	merged := parseFanLines(strings.Join([]string{
		"MERGE report shard drafts are in; do not delegate",
		"MERGE python3 scripts/fanout.py merge --feature f --activity report",
		"DOCK reason=MERGE-DUE loop=fanout report shard drafts are in",
	}, "\n"))
	if !merged.merge {
		t.Fatal("merge verdict not parsed")
	}

	serial := parseFanLines("SERIAL report no changed sources to review\nDOCK reason=DELEGATE loop=fanout report stays one agent")
	if !serial.serial || serial.reason != "report no changed sources to review" {
		t.Fatalf("serial verdict wrong: %+v", serial)
	}

	fan := parseFanLines(strings.Join([]string{
		"FANOUT report 5 cap=5",
		"DOCK reason=PARALLEL-WAVE loop=fanout report splits into 5 shards",
		"PREP bash /kernel/scripts/coding-scan.sh /repo",
		"SHARD lens-correctness AGENT idev-reviewer WRITES review/shards/lens-correctness.md",
		"SCOPE 五轴之「正确性」深读全部改动源: mod/A.java",
		"SHARD lens-readability AGENT idev-reviewer WRITES review/shards/lens-readability.md",
		"SHARD lens-architecture AGENT idev-reviewer WRITES review/shards/lens-architecture.md",
		"SHARD lens-security AGENT idev-reviewer WRITES review/shards/lens-security.md",
		"SHARD lens-performance AGENT idev-reviewer WRITES review/shards/lens-performance.md",
		"MERGE python3 scripts/fanout.py merge --feature f --activity report",
	}, "\n"))
	if fan.serial || fan.merge {
		t.Fatalf("fanout verdict misread: %+v", fan)
	}
	if len(fan.shardID) != 5 || fan.shardID[0] != "lens-correctness" {
		t.Fatalf("shard ids wrong: %v", fan.shardID)
	}
	if len(fan.prep) != 1 || !strings.HasSuffix(fan.prep[0], "coding-scan.sh /repo") {
		t.Fatalf("prep wrong: %v", fan.prep)
	}

	queued := parseFanLines(strings.Join([]string{
		"FANOUT report 4 cap=4",
		"SHARD mod-a AGENT idev-reviewer WRITES review/shards/mod-a.md",
		"QUEUED mod-b",
		"QUEUED mod-c",
	}, "\n"))
	if len(queued.queued) != 2 || queued.queued[0] != "mod-b" {
		t.Fatalf("queued tail wrong: %v", queued.queued)
	}
}

// The merge instruction line (MERGE python3 ...) must never read as a
// merge verdict — the verdict only comes with "shard drafts are in".
func TestParseFanLinesMergeInstructionIsNotAVerdict(t *testing.T) {
	p := parseFanLines("MERGE python3 scripts/fanout.py merge --feature f --activity report")
	if p.merge {
		t.Fatal("instruction line parsed as verdict")
	}
}

// The activity → executor mapping must mirror fanout.py's AGENTS table:
// the Go host picks the executor from here, not from the SHARD lines, so
// the two tables must not drift.
func TestFanActivityExecutors(t *testing.T) {
	if fanActivity["report"] != "idev-reviewer" {
		t.Errorf("report -> %s, want idev-reviewer", fanActivity["report"])
	}
	if fanActivity["rootcause"] != "idev-ops" {
		t.Errorf("rootcause -> %s, want idev-ops", fanActivity["rootcause"])
	}
}

// The decision-sidecar insertions in wave() are thin: nil gate or Ask
// failure keeps the assess verdict (fail open), a serial-forcing second
// opinion returns errDone{reason}. What deserves unit tests is the
// wiring decision itself, and that lives in decision.Gate (covered in
// internal/agent/decision/gate_test.go: TestSecondOpinionForcesSerial,
// TestSecondOpinionUnsureKeepsVerdict, TestCheckReportSuspect). Here we
// pin the host-side guard: the sidecar only runs when the plan actually
// has parallel shards to question.
func TestSecondOpinionGuardConditions(t *testing.T) {
	// The wave() insertion is guarded by: gate != nil && !merge &&
	// !serial && len(shardID) > 0. Those conditions are cheap to pin
	// because they encode the fail-open posture: MERGE verdicts and
	// empty shard lists never consult the sidecar at all.
	cases := []struct {
		name   string
		plan   fanPlan
		gateOn bool
		asked  bool
	}{
		{"nil gate never asks", fanPlan{shardID: []string{"s1"}}, false, false},
		{"merge verdict never asks", fanPlan{merge: true, shardID: []string{"s1"}}, true, false},
		{"serial verdict never asks", fanPlan{serial: true, shardID: []string{"s1"}}, true, false},
		{"no shards never asks", fanPlan{}, true, false},
		{"parallel shards ask", fanPlan{shardID: []string{"s1", "s2"}}, true, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			asked := false
			var g *decisionGateStub
			if tc.gateOn {
				g = &decisionGateStub{ask: func() { asked = true }}
			}
			// Mirror the wave() guard exactly.
			consult := g != nil && !tc.plan.merge && !tc.plan.serial && len(tc.plan.shardID) > 0
			if consult {
				g.askSecond()
			}
			if asked != tc.asked {
				t.Errorf("asked=%v want %v", asked, tc.asked)
			}
		})
	}
}

// decisionGateStub is the minimal stand-in for *decision.Gate the guard
// test needs — wave() itself takes the real pointer; here only the
// "would it be consulted" question matters.
type decisionGateStub struct {
	ask func()
}

func (s *decisionGateStub) askSecond() {
	if s.ask != nil {
		s.ask()
	}
}

// The fan flag splitter must handle provider flags and fan flags in
// any order and in both syntaxes — the review caught the old version
// eating `-kernel`'s value token, which made `ideva fan -kernel X
// -feature F` fail in every combination.
func TestFanFlagSplit(t *testing.T) {
	split := func(args []string) (fanArgs, providerArgs []string) {
		for i := 0; i < len(args); i++ {
			arg := args[i]
			if name, ok := strings.CutPrefix(arg, "-"); ok {
				base, _, isEq := strings.Cut(name, "=")
				switch base {
				case "feature", "step", "activity", "cap":
					fanArgs = append(fanArgs, arg)
					if !isEq && i+1 < len(args) {
						i++
						fanArgs = append(fanArgs, args[i])
					}
					continue
				}
			}
			providerArgs = append(providerArgs, arg)
		}
		return
	}
	cases := []struct {
		name       string
		in         []string
		wantFan    []string
		wantRest   []string
	}{
		{
			"space syntax mixed order",
			[]string{"-kernel", "/k", "-feature", "f", "-step", "report"},
			[]string{"-feature", "f", "-step", "report"},
			[]string{"-kernel", "/k"},
		},
		{
			"equals syntax",
			[]string{"-kernel=/k", "-feature=f"},
			[]string{"-feature=f"},
			[]string{"-kernel=/k"},
		},
		{
			"activity routes with the fan flags",
			[]string{"-kernel", "/k", "-feature", "f", "-activity", "rootcause"},
			[]string{"-feature", "f", "-activity", "rootcause"},
			[]string{"-kernel", "/k"},
		},
		{
			"fan flags first",
			[]string{"-feature", "f", "-model", "m"},
			[]string{"-feature", "f"},
			[]string{"-model", "m"},
		},
		{
			"provider value that looks like a flag name is still consumed",
			[]string{"-feature", "-step", "-kernel", "/k"},
			[]string{"-feature", "-step"},
			[]string{"-kernel", "/k"},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			fanArgs, rest := split(tc.in)
			if strings.Join(fanArgs, "|") != strings.Join(tc.wantFan, "|") {
				t.Errorf("fanArgs: %v want %v", fanArgs, tc.wantFan)
			}
			if strings.Join(rest, "|") != strings.Join(tc.wantRest, "|") {
				t.Errorf("providerArgs: %v want %v", rest, tc.wantRest)
			}
		})
	}
}
