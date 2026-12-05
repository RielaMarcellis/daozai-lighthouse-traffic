package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestShutdownEndpointTriggersStop(t *testing.T) {
	a := newApp()
	stopped := make(chan struct{})
	mux := a.newMux(func() { close(stopped) })

	// GET /shutdown 必须被拒绝
	recGet := httptest.NewRecorder()
	mux.ServeHTTP(recGet, httptest.NewRequest(http.MethodGet, "/shutdown", nil))
	if recGet.Code != http.StatusMethodNotAllowed {
		t.Fatalf("GET /shutdown status=%d want 405", recGet.Code)
	}

	// POST /shutdown 返回 200 并触发关闭回调
	recPost := httptest.NewRecorder()
	mux.ServeHTTP(recPost, httptest.NewRequest(http.MethodPost, "/shutdown", nil))
	if recPost.Code != http.StatusOK {
		t.Fatalf("POST /shutdown status=%d want 200", recPost.Code)
	}
	select {
	case <-stopped:
	case <-time.After(time.Second):
		t.Fatal("POST /shutdown did not trigger stop callback")
	}
}

func TestAggregatorSnapshotNotBlockedBySlowResolve(t *testing.T) {
	agg := NewAggregator(nil)
	entered := make(chan struct{})
	release := make(chan struct{})
	done := make(chan struct{})

	go func() {
		agg.Record(netEvent{Known: true, PID: 123, Bytes: 100, Dir: dirUp}, func(uint32) (string, bool) {
			close(entered)
			<-release
			return "chrome.exe", true
		})
		close(done)
	}()

	<-entered
	snapDone := make(chan struct{})
	go func() {
		_, _ = agg.Snapshot()
		close(snapDone)
	}()

	select {
	case <-snapDone:
	case <-time.After(300 * time.Millisecond):
		close(release)
		t.Fatal("Snapshot blocked while Record was running resolve()")
	}
	close(release)
	<-done
}
