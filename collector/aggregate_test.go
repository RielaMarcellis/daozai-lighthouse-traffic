package main

import "testing"

func resolverFor(m map[uint32]string) func(uint32) (string, bool) {
	return func(pid uint32) (string, bool) {
		n, ok := m[pid]
		return n, ok
	}
}

func TestAggregatorSumsDirections(t *testing.T) {
	a := NewAggregator(nil)
	res := resolverFor(map[uint32]string{1: "chrome.exe", 2: "code.exe"})
	a.Record(netEvent{Known: true, PID: 1, Bytes: 100, Dir: dirUp}, res)
	a.Record(netEvent{Known: true, PID: 1, Bytes: 300, Dir: dirDown}, res)
	a.Record(netEvent{Known: true, PID: 2, Bytes: 7, Dir: dirDown}, res)
	procs, st := a.Snapshot()
	if len(procs) != 2 || procs[0].Exe != "chrome.exe" || procs[0].Up != 100 || procs[0].Down != 300 {
		t.Fatalf("unexpected procs: %+v", procs)
	}
	if procs[1].Exe != "code.exe" || procs[1].Down != 7 {
		t.Fatalf("unexpected second proc: %+v", procs[1])
	}
	if st.Events != 3 {
		t.Fatalf("events=%d", st.Events)
	}
}

func TestAggregatorSkipsLoopbackUnknownAndExcluded(t *testing.T) {
	a := NewAggregator([]string{"Dengta.exe"})
	res := resolverFor(map[uint32]string{1: "chrome.exe", 2: "dengta.exe"})
	calls := 0
	counting := func(pid uint32) (string, bool) { calls++; return res(pid) }

	a.Record(netEvent{Known: true, PID: 1, Bytes: 50, Dir: dirUp, Loopback: true}, counting)
	a.Record(netEvent{Known: false}, counting)
	if calls != 0 {
		t.Fatalf("loopback/unknown events must not resolve PID, calls=%d", calls)
	}
	a.Record(netEvent{Known: true, PID: 2, Bytes: 999, Dir: dirDown}, counting)
	a.Record(netEvent{Known: true, PID: 9, Bytes: 40, Dir: dirDown}, counting)
	procs, st := a.Snapshot()
	if len(procs) != 0 {
		t.Fatalf("excluded/unresolved must not appear: %+v", procs)
	}
	if st.LoopbackSkipped != 1 || st.UnknownEvents != 1 || st.ExcludedSkipped != 1 ||
		st.UnresolvedEvents != 1 || st.UnresolvedBytes != 40 {
		t.Fatalf("stats wrong: %+v", st)
	}
}

func TestAggregatorSnapshotIsCopy(t *testing.T) {
	a := NewAggregator(nil)
	res := resolverFor(map[uint32]string{1: "a.exe"})
	a.Record(netEvent{Known: true, PID: 1, Bytes: 1, Dir: dirUp}, res)
	procs, _ := a.Snapshot()
	procs[0].Up = 999
	again, _ := a.Snapshot()
	if again[0].Up != 1 {
		t.Fatal("snapshot must not alias internal state")
	}
}
