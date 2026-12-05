package main

import (
	"fmt"
	"sync"
	"syscall"
	"unsafe"
)

// recordHandler 在 ETW 消费线程上对每条 EVENT_RECORD 同步调用。
type recordHandler func(rec *eventRecord)

// activeHandler 与 recordCallback 为进程级单例：syscall.NewCallback 只能注册一次。
var (
	handlerMu     sync.Mutex
	activeHandler recordHandler
	recordCbProc  = syscall.NewCallback(onEventRecord)
)

func onEventRecord(p uintptr) uintptr {
	handlerMu.Lock()
	h := activeHandler
	handlerMu.Unlock()
	if h != nil && p != 0 {
		// ETW 回调传入的是系统分配的 EVENT_RECORD 地址；经 *uintptr 中转以满足 go vet。
		h(*(**eventRecord)(unsafe.Pointer(&p)))
	}
	return 0
}

// etwError 携带失败的 API 名与 Win32 错误码。
type etwError struct {
	op   string
	code uintptr
}

func (e *etwError) Error() string { return fmt.Sprintf("%s failed: win32=%d", e.op, e.code) }

// isUnprivileged 判断是否为权限不足（内核 provider 需要提权）。
func isUnprivileged(err error) bool {
	e, ok := err.(*etwError)
	return ok && e.code == errAccessDenied
}

// Session 表示一个已启动并正在消费的实时 ETW 会话。
type Session struct {
	name     string
	sessionH uintptr
	traceH   uintptr
	props    *propertiesBuffer
	logfile  *eventTraceLogfile
	// loggerNameW 持有 LoggerName 的 UTF-16 缓冲区：logfile.loggerName 仅存 uintptr，
	// 不足以让 GC 保活，需由结构体字段显式引用，直到 OpenTraceW 调用完成前不被回收。
	loggerNameW *uint16
	done        chan struct{}
	stopOnce    sync.Once
}

// StartSession 启动实时会话、启用 provider 并开始异步消费。
// 任何失败都会回滚已创建的会话，避免残留。
func StartSession(name string, prov guid, keyword uint64, h recordHandler) (*Session, error) {
	s := &Session{name: name, done: make(chan struct{})}
	s.props = newPropertiesBuffer(name)
	s.setupProps()
	// 旧的同名会话若残留则先停止（4201 = 不存在，忽略）。
	stopByName(name)
	if err := s.start(); err != nil {
		return nil, err
	}
	if err := s.enable(prov, keyword); err != nil {
		s.Stop()
		return nil, err
	}
	if err := s.open(); err != nil {
		s.Stop()
		return nil, err
	}
	handlerMu.Lock()
	activeHandler = h
	handlerMu.Unlock()
	go s.consume()
	return s, nil
}

func (s *Session) setupProps() {
	p := s.props.props()
	p.wnode.bufferSize = uint32(unsafe.Sizeof(eventTraceProperties{}) + uintptr((len(s.name)+1)*2))
	p.wnode.flags = wnodeFlagTracedGUID
	p.logFileMode = eventTraceRealTimeMode
	p.bufferSize = 64 // KB
	p.minimumBuffers = 16
	p.maximumBuffers = 64
	p.flushTimer = 1
	s.props.setName(s.name)
}

func (s *Session) start() error {
	r := callStatus(procStartTraceW, uintptr(unsafe.Pointer(&s.sessionH)),
		uintptr(unsafe.Pointer(utf16Name(s.name))), uintptr(unsafe.Pointer(s.props.props())))
	if r != errSuccess {
		return &etwError{"StartTraceW", r}
	}
	return nil
}

func (s *Session) enable(prov guid, keyword uint64) error {
	r := callStatus(procEnableTraceEx2, s.sessionH, uintptr(unsafe.Pointer(&prov)),
		eventControlCodeEnableProvider, traceLevelInformation,
		uintptr(keyword), 0, 0, 0)
	if r != errSuccess {
		return &etwError{"EnableTraceEx2", r}
	}
	return nil
}

func (s *Session) open() error {
	s.logfile = &eventTraceLogfile{}
	s.loggerNameW = utf16Name(s.name)
	s.logfile.loggerName = uintptr(unsafe.Pointer(s.loggerNameW))
	s.logfile.processTraceMode = processTraceModeRealTime | processTraceModeEventRecord
	s.logfile.eventRecordCallback = recordCbProc
	h, _, err := procOpenTraceW.Call(uintptr(unsafe.Pointer(s.logfile)))
	if h == invalidProcessTraceHandle {
		return &etwError{"OpenTraceW", errnoOf(err)}
	}
	s.traceH = h
	return nil
}

// consume 阻塞在 ProcessTrace 直到会话被 ControlTrace(STOP) 停止。
func (s *Session) consume() {
	defer close(s.done)
	handles := [1]uintptr{s.traceH}
	procProcessTrace.Call(uintptr(unsafe.Pointer(&handles[0])), 1, 0, 0)
}

// Done 在消费循环结束（会话被停止或异常）时关闭。
func (s *Session) Done() <-chan struct{} { return s.done }

// Stop 幂等地停止会话并关闭 trace 句柄。
func (s *Session) Stop() {
	s.stopOnce.Do(func() {
		if s.sessionH != 0 {
			stopHandle(s.sessionH, s.name)
		}
		if s.traceH != 0 && s.traceH != invalidProcessTraceHandle {
			procCloseTrace.Call(s.traceH)
		}
		handlerMu.Lock()
		activeHandler = nil
		handlerMu.Unlock()
	})
}

// stopByName 停止同名残留会话；结果不关心（4201 表示不存在）。
func stopByName(name string) {
	pb := newPropertiesBuffer(name)
	pb.props().wnode.bufferSize = uint32(len(pb.raw))
	pb.setName(name)
	callStatus(procControlTraceW, 0, uintptr(unsafe.Pointer(utf16Name(name))),
		uintptr(unsafe.Pointer(pb.props())), eventTraceControlStop)
}

// stopHandle 使用全新的 propertiesBuffer 停止会话，避免复用被 StartTraceW 改写过的缓冲区。
func stopHandle(h uintptr, name string) {
	pb := newPropertiesBuffer(name)
	pb.props().wnode.bufferSize = uint32(len(pb.raw))
	pb.setName(name)
	callStatus(procControlTraceW, h, 0, uintptr(unsafe.Pointer(pb.props())), eventTraceControlStop)
}

// recordPayload 返回 EVENT_RECORD 的 UserData 切片；仅在回调期间有效，立即解析。
func recordPayload(rec *eventRecord) []byte {
	n := int(rec.userDataLength)
	if rec.userData == nil || n <= 0 {
		return nil
	}
	return unsafe.Slice((*byte)(rec.userData), n)
}
