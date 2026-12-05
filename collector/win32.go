package main

import (
	"syscall"
	"unsafe"
)

// 仅使用标准库 syscall 绑定系统 DLL：零 CGO、零第三方依赖。
var (
	advapi32 = syscall.NewLazyDLL("advapi32.dll")
	kernel32 = syscall.NewLazyDLL("kernel32.dll")
	user32   = syscall.NewLazyDLL("user32.dll")

	procStartTraceW        = advapi32.NewProc("StartTraceW")
	procControlTraceW      = advapi32.NewProc("ControlTraceW")
	procEnableTraceEx2     = advapi32.NewProc("EnableTraceEx2")
	procOpenTraceW         = advapi32.NewProc("OpenTraceW")
	procProcessTrace       = advapi32.NewProc("ProcessTrace")
	procCloseTrace         = advapi32.NewProc("CloseTrace")
	procEventRegister      = advapi32.NewProc("EventRegister")
	procEventWriteTransfer = advapi32.NewProc("EventWriteTransfer")
	procEventUnregister    = advapi32.NewProc("EventUnregister")

	procOpenProcess                = kernel32.NewProc("OpenProcess")
	procCloseHandle                = kernel32.NewProc("CloseHandle")
	procQueryFullProcessImageNameW = kernel32.NewProc("QueryFullProcessImageNameW")
	procSetConsoleCtrlHandler      = kernel32.NewProc("SetConsoleCtrlHandler")
	procGetModuleHandleW           = kernel32.NewProc("GetModuleHandleW")

	procRegisterClassExW = user32.NewProc("RegisterClassExW")
	procCreateWindowExW  = user32.NewProc("CreateWindowExW")
	procDefWindowProcW   = user32.NewProc("DefWindowProcW")
	procGetMessageW      = user32.NewProc("GetMessageW")
	procTranslateMessage = user32.NewProc("TranslateMessage")
	procDispatchMessageW = user32.NewProc("DispatchMessageW")
	procPostQuitMessage  = user32.NewProc("PostQuitMessage")
	procPostMessageW     = user32.NewProc("PostMessageW")
	procDestroyWindow    = user32.NewProc("DestroyWindow")
)

// Win32 错误码（只列用到的）。
const (
	errSuccess             = 0
	errAccessDenied        = 5
	errAlreadyExists       = 183
	errWMIInstanceNotFound = 4201
)

// ETW 常量。
const (
	eventTraceRealTimeMode         = 0x00000100
	eventTraceControlStop          = 1
	eventControlCodeEnableProvider = 1
	traceLevelInformation          = 4
	processTraceModeRealTime       = 0x00000100
	processTraceModeEventRecord    = 0x10000000
	invalidProcessTraceHandle      = ^uintptr(0)
	wnodeFlagTracedGUID            = 0x00020000
)

// Win32 窗口消息常量（供 -H=windowsgui 无窗模式下捕获关机/注销/关闭事件）。
const (
	wmDestroy         = 0x0002
	wmClose           = 0x0010
	wmQueryEndSession = 0x0011
	wmEndSession      = 0x0016
)

// wndClassExW 即 WNDCLASSEXW（x64 共 80 字节）。
type wndClassExW struct {
	cbSize        uint32
	style         uint32
	lpfnWndProc   uintptr
	cbClsExtra    int32
	cbWndExtra    int32
	hInstance     uintptr
	hIcon         uintptr
	hCursor       uintptr
	hbrBackground uintptr
	lpszMenuName  *uint16
	lpszClassName *uint16
	hIconSm       uintptr
}

type point struct {
	x, y int32
}

// winMsg 即 MSG（x64 共 48 字节）。
type winMsg struct {
	hwnd    uintptr
	message uint32
	_pad0   uint32
	wParam  uintptr
	lParam  uintptr
	time    uint32
	pt      point
	_pad1   uint32
}

// guid 与 Windows GUID 内存布局一致（16 字节）。
type guid struct {
	d1 uint32
	d2 uint16
	d3 uint16
	d4 [8]byte
}

type eventDescriptor struct {
	id      uint16
	version uint8
	channel uint8
	level   uint8
	opcode  uint8
	task    uint16
	keyword uint64
}

type eventHeader struct {
	size          uint16
	headerType    uint16
	flags         uint16
	eventProperty uint16
	threadID      uint32
	processID     uint32
	timeStamp     int64
	providerID    guid
	descriptor    eventDescriptor
	processorTime uint64
	activityID    guid
}

// eventRecord 即 EVENT_RECORD（x64 共 112 字节）。
type eventRecord struct {
	header eventHeader
	// ETW_BUFFER_CONTEXT 共 4 字节：处理器号(u8)、对齐(u8)、LoggerId(u16)。
	processorNumber   uint8
	alignment         uint8
	loggerID          uint16
	extendedDataCount uint16
	userDataLength    uint16
	extendedData      uintptr
	userData          unsafe.Pointer
	userContext       uintptr
}

// wnodeHeader 即 WNODE_HEADER（48 字节）。
type wnodeHeader struct {
	bufferSize        uint32
	providerID        uint32
	historicalContext uint64
	timeStamp         uint64
	guid              guid
	clientContext     uint32
	flags             uint32
}

// eventTraceProperties 即 EVENT_TRACE_PROPERTIES（x64 共 120 字节），末尾追加名称缓冲区。
type eventTraceProperties struct {
	wnode               wnodeHeader
	bufferSize          uint32
	minimumBuffers      uint32
	maximumBuffers      uint32
	maximumFileSize     uint32
	logFileMode         uint32
	flushTimer          uint32
	enableFlags         uint32
	ageLimit            uint32
	numberOfBuffers     uint32
	freeBuffers         uint32
	eventsLost          uint32
	buffersWritten      uint32
	logBuffersLost      uint32
	realTimeBuffersLost uint32
	loggerThreadID      uintptr
	logFileNameOffset   uint32
	loggerNameOffset    uint32
}

// eventTrace 即 EVENT_TRACE（x64 共 88 字节）。
type eventTrace struct {
	size             uint16
	fieldTypeFlags   uint16
	version          uint32
	threadID         uint32
	processID        uint32
	timeStamp        int64
	guid             guid
	clientContext    uint32
	flags            uint32
	instanceID       uint32
	parentInstanceID uint32
	parentGUID       guid
	mofData          uintptr
	mofLength        uint32
	clientContext2   uint32
}

// timeZoneInformation 即 TIME_ZONE_INFORMATION（172 字节）。
type timeZoneInformation struct {
	bias         int32
	standardName [32]uint16
	standardDate [8]uint16
	standardBias int32
	daylightName [32]uint16
	daylightDate [8]uint16
	daylightBias int32
}

// traceLogfileHeader 即 TRACE_LOGFILE_HEADER（x64 共 280 字节）。
type traceLogfileHeader struct {
	bufferSize         uint32
	version            uint32
	providerVersion    uint32
	numberOfProcessors uint32
	endTime            int64
	timerResolution    uint32
	maximumFileSize    uint32
	logFileMode        uint32
	buffersWritten     uint32
	logInstanceGUID    guid
	loggerName         uintptr
	logFileName        uintptr
	timeZone           timeZoneInformation
	bootTime           int64
	perfFreq           int64
	startTime          int64
	reservedFlags      uint32
	buffersLost        uint32
}

// eventTraceLogfile 即 EVENT_TRACE_LOGFILEW（x64 共 448 字节）。
type eventTraceLogfile struct {
	logFileName         uintptr
	loggerName          uintptr
	currentTime         int64
	buffersRead         uint32
	processTraceMode    uint32
	currentEvent        eventTrace
	logfileHeader       traceLogfileHeader
	bufferCallback      uintptr
	bufferSize          uint32
	filled              uint32
	eventsLost          uint32
	eventRecordCallback uintptr
	isKernelTrace       uint32
	context             uintptr
}

// eventDataDescriptor 即 EVENT_DATA_DESCRIPTOR（16 字节），仅测试用。
type eventDataDescriptor struct {
	ptr      uint64
	size     uint32
	reserved uint32
}

// utf16Name 把会话名转换为以 NUL 结尾的 UTF-16 指针。
func utf16Name(s string) *uint16 {
	p, _ := syscall.UTF16PtrFromString(s)
	return p
}

// 所有 Win32 调用返回 (r1, lastErr)；成功时 r1 != 0（BOOL 风格）或 errcode==0（ULONG 风格）。
func callStatus(p *syscall.LazyProc, args ...uintptr) uintptr {
	r, _, _ := p.Call(args...)
	return r
}

// propertiesBuffer 为 EVENT_TRACE_PROPERTIES 分配足够的内存（结构体 + 会话名）。
type propertiesBuffer struct {
	raw []byte
}

func newPropertiesBuffer(sessionName string) *propertiesBuffer {
	nameBytes := (len(sessionName) + 1) * 2
	total := int(unsafe.Sizeof(eventTraceProperties{})) + nameBytes
	return &propertiesBuffer{raw: make([]byte, total)}
}

func (b *propertiesBuffer) props() *eventTraceProperties {
	return (*eventTraceProperties)(unsafe.Pointer(&b.raw[0]))
}

// setName 将会话名写入结构体末尾，并设置 LoggerNameOffset。
func (b *propertiesBuffer) setName(sessionName string) {
	off := unsafe.Sizeof(eventTraceProperties{})
	u := syscall.StringToUTF16(sessionName)
	dst := b.raw[off:]
	for i, c := range u {
		dst[i*2] = byte(c)
		dst[i*2+1] = byte(c >> 8)
	}
	b.props().loggerNameOffset = uint32(off)
}

// errnoOf 把 syscall 返回的 Errno 转为 uintptr 错误码。
func errnoOf(err error) uintptr {
	if en, ok := err.(syscall.Errno); ok {
		return uintptr(en)
	}
	return 0
}

const processQueryLimitedInformation = 0x1000

// queryExePath 返回进程完整镜像路径；失败（如 System、已退出进程）返回 false。
func queryExePath(pid uint32) (string, bool) {
	h, _, _ := procOpenProcess.Call(processQueryLimitedInformation, 0, uintptr(pid))
	if h == 0 {
		return "", false
	}
	defer procCloseHandle.Call(h)
	buf := make([]uint16, 1024)
	size := uint32(len(buf))
	r, _, _ := procQueryFullProcessImageNameW.Call(h, 0,
		uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&size)))
	if r == 0 {
		return "", false
	}
	return syscall.UTF16ToString(buf[:size]), true
}
