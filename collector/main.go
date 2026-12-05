package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	defaultPort   = 18768
	sessionName   = "DaozaiLighthouseTrafficNet"
	retryInterval = 60 * time.Second
	exeCacheTTL   = 30 * time.Second
	schemaVersion = 1
	logMaxBytes   = 512 * 1024
)

// 灯塔 / 采集器自身流量必须排除，否则代理转发会双计。
var excludedExeNames = []string{"dengta.exe", "nekohelper.exe", "lighthouse-etw-collector.exe"}

// 上报状态机：starting -> running | unprivileged | error。
const (
	stateStarting     = "starting"
	stateRunning      = "running"
	stateUnprivileged = "unprivileged"
	stateError        = "error"
)

// 任务书给出的 GUID 与本机探测到的不一致，代码采用本机系统报告的 GUID（见 LOG.md）。
var kernelNetworkProvider = guid{0x7DD42A49, 0x5329, 0x4832, [8]byte{0x8D, 0xFD, 0x43, 0xD9, 0x79, 0x15, 0x3A, 0x88}}

const kernelNetworkKeyword = 0x10 | 0x20 // IPv4 | IPv6

type app struct {
	agg        *Aggregator
	resolver   *ExeResolver
	instanceID string
	startedAt  time.Time
	logPath    string
	logMu      sync.Mutex

	mu     sync.Mutex
	state  string
	detail string
}

type usageDoc struct {
	Schema     int         `json:"schema"`
	InstanceID string      `json:"instance_id"`
	PID        int         `json:"pid"`
	StartedAt  int64       `json:"started_at"`
	Now        int64       `json:"now"`
	State      string      `json:"state"`
	Detail     string      `json:"state_detail"`
	Stats      stats       `json:"stats"`
	Processes  []procUsage `json:"processes"`
}

func (a *app) setState(state, detail string) {
	a.mu.Lock()
	changed := a.state != state
	a.state, a.detail = state, detail
	a.mu.Unlock()
	if changed {
		a.logf("state=%s detail=%s", state, detail)
	}
}

// handleRecord 解析并累计一条 ETW 记录（ETW 回调线程调用）。
func (a *app) handleRecord(rec *eventRecord) {
	data := recordPayload(rec)
	a.agg.Record(parseNetEvent(rec.header.descriptor.id, data), a.resolver.Resolve)
}

// superviseSession 启动-消费-失败重试；stop 关闭时停止会话并返回。
func (a *app) superviseSession(stop <-chan struct{}) {
	for {
		sess, err := StartSession(sessionName, kernelNetworkProvider, kernelNetworkKeyword, a.handleRecord)
		if err != nil {
			st := stateError
			if isUnprivileged(err) {
				st = stateUnprivileged
			}
			a.setState(st, err.Error())
			if !sleepOrStop(stop, retryInterval) {
				return
			}
			continue
		}
		a.setState(stateRunning, "")
		select {
		case <-stop:
			sess.Stop()
			return
		case <-sess.Done():
			sess.Stop()
			a.setState(stateError, "ETW 消费循环意外结束，60 秒后重试")
			if !sleepOrStop(stop, retryInterval) {
				return
			}
		}
	}
}

func sleepOrStop(stop <-chan struct{}, d time.Duration) bool {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-stop:
		return false
	case <-t.C:
		return true
	}
}

func (a *app) snapshot() usageDoc {
	procs, st := a.agg.Snapshot()
	a.mu.Lock()
	state, detail := a.state, a.detail
	a.mu.Unlock()
	return usageDoc{
		Schema: schemaVersion, InstanceID: a.instanceID, PID: os.Getpid(),
		StartedAt: a.startedAt.Unix(), Now: time.Now().Unix(),
		State: state, Detail: detail, Stats: st, Processes: procs,
	}
}

func (a *app) newMux(onShutdown func()) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("/usage", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
			return
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		_ = json.NewEncoder(w).Encode(a.snapshot())
	})
	// 仅绑定 127.0.0.1，供无窗模式下的卸载/重启脚本触发优雅退出并释放 ETW 会话。
	mux.HandleFunc("/shutdown", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
			return
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		_, _ = w.Write([]byte(`{"ok":true}` + "\n"))
		if fl, ok := w.(http.Flusher); ok {
			fl.Flush()
		}
		if onShutdown != nil {
			go onShutdown()
		}
	})
	return mux
}

func (a *app) serveHTTP(ln net.Listener, onShutdown func()) *http.Server {
	srv := &http.Server{
		Handler:           a.newMux(onShutdown),
		ReadHeaderTimeout: 5 * time.Second,
		WriteTimeout:      5 * time.Second,
		IdleTimeout:       30 * time.Second,
	}
	go func() { _ = srv.Serve(ln) }()
	return srv
}

// logf 追加写入日志文件；超过上限时截断重建，避免无界增长。
func (a *app) logf(format string, args ...any) {
	line := fmt.Sprintf("%s %s\n", time.Now().Format("2006-01-02 15:04:05"), fmt.Sprintf(format, args...))
	a.logMu.Lock()
	defer a.logMu.Unlock()
	if fi, err := os.Stat(a.logPath); err == nil && fi.Size() > logMaxBytes {
		_ = os.Remove(a.logPath)
	}
	if f, err := os.OpenFile(a.logPath, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o644); err == nil {
		_, _ = f.WriteString(line)
		_ = f.Close()
	}
}

func allExcludedExes() []string {
	out := append([]string{}, excludedExeNames...)
	if self := strings.ToLower(strings.TrimSpace(filepath.Base(os.Args[0]))); self != "" {
		out = append(out, self)
	}
	return out
}

func newApp() *app {
	dataDir := filepath.Join(os.Getenv("LOCALAPPDATA"), "daozai-lighthouse-traffic")
	_ = os.MkdirAll(dataDir, 0o755)
	now := time.Now()
	a := &app{
		agg:        NewAggregator(allExcludedExes()),
		resolver:   NewExeResolver(exeCacheTTL, time.Now, queryExePath),
		instanceID: strconv.FormatInt(now.UnixNano(), 16) + "-" + strconv.Itoa(os.Getpid()),
		startedAt:  now,
		logPath:    filepath.Join(dataDir, "collector.log"),
		state:      stateStarting,
	}
	return a
}

func main() {
	port := flag.Int("port", defaultPort, "127.0.0.1 上的 HTTP 端口")
	flag.Parse()

	a := newApp()
	ln, err := net.Listen("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(*port)))
	if err != nil {
		a.logf("listen failed port=%d err=%v", *port, err)
		fmt.Fprintln(os.Stderr, "listen failed:", err)
		os.Exit(2)
	}
	a.logf("collector start pid=%d port=%d", os.Getpid(), *port)

	stop := make(chan struct{})
	var stopOnce sync.Once
	closeStop := func() { stopOnce.Do(func() { close(stop) }) }
	installCtrlHandler(closeStop)
	closeWin := startShutdownWindow(closeStop)
	defer closeWin()

	srv := a.serveHTTP(ln, closeStop)
	done := make(chan struct{})
	go func() { a.superviseSession(stop); close(done) }()

	<-stop
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
	<-done
	a.logf("collector stop")
}
