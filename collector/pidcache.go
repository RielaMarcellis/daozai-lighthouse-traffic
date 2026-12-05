package main

import (
	"strings"
	"sync"
	"time"
)

const maxCacheEntries = 4096

type exeEntry struct {
	name    string
	ok      bool
	expires time.Time
}

// ExeResolver 缓存 PID -> exe 小写基名。事件回调里即时解析，应对短命进程；
// 正负结果都缓存，避免对 System 等无法查询的 PID 反复系统调用。
type ExeResolver struct {
	mu      sync.Mutex
	ttl     time.Duration
	now     func() time.Time
	query   func(pid uint32) (string, bool)
	entries map[uint32]exeEntry
}

// NewExeResolver query 返回完整镜像路径；now 可注入以便测试。
func NewExeResolver(ttl time.Duration, now func() time.Time, query func(uint32) (string, bool)) *ExeResolver {
	return &ExeResolver{ttl: ttl, now: now, query: query, entries: map[uint32]exeEntry{}}
}

// Resolve 返回 exe 小写基名（如 chrome.exe）。
func (r *ExeResolver) Resolve(pid uint32) (string, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	t := r.now()
	if e, ok := r.entries[pid]; ok && t.Before(e.expires) {
		return e.name, e.ok
	}
	full, ok := r.query(pid)
	name := ""
	if ok {
		name = baseNameLower(full)
		ok = name != ""
	}
	if len(r.entries) >= maxCacheEntries {
		r.prune(t)
	}
	r.entries[pid] = exeEntry{name: name, ok: ok, expires: t.Add(r.ttl)}
	return name, ok
}

// prune 删除过期项；仍超限则整体清空（简单且有界）。
func (r *ExeResolver) prune(t time.Time) {
	for k, e := range r.entries {
		if !t.Before(e.expires) {
			delete(r.entries, k)
		}
	}
	if len(r.entries) >= maxCacheEntries {
		r.entries = map[uint32]exeEntry{}
	}
}

// baseNameLower 取路径末段并转小写，兼容 \ 与 /。
func baseNameLower(path string) string {
	if i := strings.LastIndexAny(path, `\/`); i >= 0 {
		path = path[i+1:]
	}
	return strings.ToLower(strings.TrimSpace(path))
}
