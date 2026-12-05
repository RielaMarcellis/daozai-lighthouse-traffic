package main

import (
	"fmt"
	"testing"
	"time"
)

type fakeClock struct{ t time.Time }

func (c *fakeClock) now() time.Time { return c.t }

func TestBaseNameLower(t *testing.T) {
	cases := map[string]string{
		`C:\Program Files\App\Chrome.EXE`: "chrome.exe",
		`/usr/bin/curl`:                   "curl",
		`plain.exe`:                       "plain.exe",
		``:                                "",
	}
	for in, want := range cases {
		if got := baseNameLower(in); got != want {
			t.Errorf("baseNameLower(%q)=%q want %q", in, got, want)
		}
	}
}

func TestResolverCachesPositiveAndNegative(t *testing.T) {
	clk := &fakeClock{t: time.Unix(1000, 0)}
	calls := map[uint32]int{}
	q := func(pid uint32) (string, bool) {
		calls[pid]++
		if pid == 5 {
			return "", false
		}
		return `C:\x\App.exe`, true
	}
	r := NewExeResolver(10*time.Second, clk.now, q)
	for i := 0; i < 3; i++ {
		if n, ok := r.Resolve(1); !ok || n != "app.exe" {
			t.Fatalf("resolve 1: %q %v", n, ok)
		}
		if _, ok := r.Resolve(5); ok {
			t.Fatal("pid 5 must fail")
		}
	}
	if calls[1] != 1 || calls[5] != 1 {
		t.Fatalf("expected single syscall per pid within TTL, calls=%v", calls)
	}
}

func TestResolverExpiresAfterTTL(t *testing.T) {
	clk := &fakeClock{t: time.Unix(1000, 0)}
	n := 0
	q := func(uint32) (string, bool) { n++; return "a.exe", true }
	r := NewExeResolver(10*time.Second, clk.now, q)
	r.Resolve(1)
	clk.t = clk.t.Add(11 * time.Second)
	r.Resolve(1)
	if n != 2 {
		t.Fatalf("expected re-query after TTL, got %d", n)
	}
}

func TestResolverStaysBounded(t *testing.T) {
	clk := &fakeClock{t: time.Unix(1000, 0)}
	r := NewExeResolver(time.Hour, clk.now, func(pid uint32) (string, bool) {
		return fmt.Sprintf("p%d.exe", pid), true
	})
	for pid := uint32(1); pid <= maxCacheEntries+100; pid++ {
		r.Resolve(pid)
	}
	if len(r.entries) > maxCacheEntries {
		t.Fatalf("cache unbounded: %d", len(r.entries))
	}
}
