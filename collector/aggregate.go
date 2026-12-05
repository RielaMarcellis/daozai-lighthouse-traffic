package main

import (
	"sort"
	"strings"
	"sync"
)

// usage 是某进程自采集器启动以来的累计字节数。
type usage struct {
	Up   uint64 `json:"up_bytes"`
	Down uint64 `json:"down_bytes"`
}

// procUsage 是对外 JSON 中的一条进程累计记录。
type procUsage struct {
	Exe string `json:"exe"`
	usage
}

// stats 记录采集健康度计数，用于诊断"为什么没数据"。
type stats struct {
	Events           uint64 `json:"events"`
	UnknownEvents    uint64 `json:"unknown_events"`
	LoopbackSkipped  uint64 `json:"loopback_skipped"`
	ExcludedSkipped  uint64 `json:"excluded_skipped"`
	UnresolvedEvents uint64 `json:"unresolved_events"`
	UnresolvedBytes  uint64 `json:"unresolved_bytes"`
}

// Aggregator 线程安全地按进程 exe 名累计上下行字节。
type Aggregator struct {
	mu       sync.Mutex
	excluded map[string]bool
	perExe   map[string]*usage
	st       stats
}

// NewAggregator 创建聚合器；excluded 为小写 exe 名（如 dengta.exe），命中则不计入。
func NewAggregator(excluded []string) *Aggregator {
	ex := make(map[string]bool, len(excluded))
	for _, e := range excluded {
		ex[strings.ToLower(e)] = true
	}
	return &Aggregator{excluded: ex, perExe: map[string]*usage{}}
}

// Record 处理一条解析后的事件。resolve 在锁外调用，避免 Win32 进程查询阻塞 /usage 快照读取。
func (a *Aggregator) Record(ev netEvent, resolve func(pid uint32) (string, bool)) {
	if !ev.Known {
		a.mu.Lock()
		a.st.Events++
		a.st.UnknownEvents++
		a.mu.Unlock()
		return
	}
	if ev.Loopback {
		a.mu.Lock()
		a.st.Events++
		a.st.LoopbackSkipped++
		a.mu.Unlock()
		return
	}
	exe, ok := resolve(ev.PID)

	a.mu.Lock()
	defer a.mu.Unlock()
	a.st.Events++
	if !ok {
		a.st.UnresolvedEvents++
		a.st.UnresolvedBytes += ev.Bytes
		return
	}
	if a.excluded[exe] {
		a.st.ExcludedSkipped++
		return
	}
	u := a.perExe[exe]
	if u == nil {
		u = &usage{}
		a.perExe[exe] = u
	}
	if ev.Dir == dirUp {
		u.Up += ev.Bytes
	} else {
		u.Down += ev.Bytes
	}
}

// Snapshot 返回按 exe 名排序的累计快照与健康计数。
func (a *Aggregator) Snapshot() ([]procUsage, stats) {
	a.mu.Lock()
	defer a.mu.Unlock()
	out := make([]procUsage, 0, len(a.perExe))
	for exe, u := range a.perExe {
		out = append(out, procUsage{Exe: exe, usage: *u})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Exe < out[j].Exe })
	return out, a.st
}
