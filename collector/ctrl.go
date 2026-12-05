package main

import (
	"runtime"
	"sync"
	"syscall"
	"unsafe"
)

// ctrlHandler 处理命令行调试模式下的 Ctrl+C / 关机 / 注销控制事件。
// 注意：以 -ldflags "-H=windowsgui" 无窗编译时无控制台，需要配合隐藏窗口消息循环捕获系统关机/注销。
var ctrlHandler = syscall.NewCallback(func(ctrlType uintptr) uintptr {
	if ctrlStop != nil {
		ctrlStop()
	}
	return 1
})

var wndProc = syscall.NewCallback(func(hwnd, msg, wParam, lParam uintptr) uintptr {
	switch msg {
	case wmQueryEndSession:
		return 1 // 允许关机/注销，随后系统发送 WM_ENDSESSION
	case wmEndSession:
		if wParam != 0 && ctrlStop != nil {
			ctrlStop()
		}
		return 0
	case wmClose:
		if ctrlStop != nil {
			ctrlStop()
		}
		procDestroyWindow.Call(hwnd)
		return 0
	case wmDestroy:
		procPostQuitMessage.Call(0)
		return 0
	}
	r, _, _ := procDefWindowProcW.Call(hwnd, msg, wParam, lParam)
	return r
})

var ctrlStop func()

func installCtrlHandler(stop func()) {
	ctrlStop = stop
	procSetConsoleCtrlHandler.Call(ctrlHandler, 1)
}

// startShutdownWindow 启动一个不可见的顶层 Win32 窗口消息循环，用于 -H=windowsgui 下捕获关机/注销/WM_CLOSE。
// 返回的 cleanup 函数可幂等关闭该隐藏窗口。
func startShutdownWindow(stop func()) func() {
	ctrlStop = stop
	var (
		mu     sync.Mutex
		hwnd   uintptr
		closed bool
	)
	ready := make(chan struct{})
	go func() {
		runtime.LockOSThread()
		defer runtime.UnlockOSThread()

		hInst, _, _ := procGetModuleHandleW.Call(0)
		clsName := utf16Name("DaozaiLighthouseETWMsgWnd")
		wc := wndClassExW{
			cbSize:        uint32(unsafe.Sizeof(wndClassExW{})),
			lpfnWndProc:   wndProc,
			hInstance:     hInst,
			lpszClassName: clsName,
		}
		procRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))

		// 不传 WS_VISIBLE 且不调用 ShowWindow：完全不可见，但可接收系统关机/注销广播。
		h, _, _ := procCreateWindowExW.Call(
			0,
			uintptr(unsafe.Pointer(clsName)),
			uintptr(unsafe.Pointer(clsName)),
			0, 0, 0, 0, 0, 0, 0, hInst, 0,
		)
		mu.Lock()
		hwnd = h
		alreadyClosed := closed
		mu.Unlock()
		close(ready)
		if h == 0 {
			return
		}
		if alreadyClosed {
			procPostMessageW.Call(h, wmClose, 0, 0)
		}
		var m winMsg
		for {
			r, _, _ := procGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
			if int32(r) <= 0 {
				break
			}
			procTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
			procDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
		}
	}()

	return func() {
		<-ready
		mu.Lock()
		closed = true
		h := hwnd
		mu.Unlock()
		if h != 0 {
			procPostMessageW.Call(h, wmClose, 0, 0)
		}
	}
}
