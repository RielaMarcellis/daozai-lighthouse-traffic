package main

import (
	"testing"
	"unsafe"
)

// 以下尺寸为 x64 Windows SDK 结构体的标准大小，任何偏差都会导致 ETW/Win32 调用读写错位。
func TestETWStructSizesMatchSDK(t *testing.T) {
	checks := []struct {
		name string
		got  uintptr
		want uintptr
	}{
		{"GUID", unsafe.Sizeof(guid{}), 16},
		{"EVENT_HEADER", unsafe.Sizeof(eventHeader{}), 80},
		{"EVENT_RECORD", unsafe.Sizeof(eventRecord{}), 112},
		{"WNODE_HEADER", unsafe.Sizeof(wnodeHeader{}), 48},
		{"EVENT_TRACE_PROPERTIES", unsafe.Sizeof(eventTraceProperties{}), 120},
		{"EVENT_TRACE", unsafe.Sizeof(eventTrace{}), 88},
		{"TIME_ZONE_INFORMATION", unsafe.Sizeof(timeZoneInformation{}), 172},
		{"TRACE_LOGFILE_HEADER", unsafe.Sizeof(traceLogfileHeader{}), 280},
		{"EVENT_TRACE_LOGFILEW", unsafe.Sizeof(eventTraceLogfile{}), 448},
		{"EVENT_DESCRIPTOR", unsafe.Sizeof(eventDescriptor{}), 16},
		{"EVENT_DATA_DESCRIPTOR", unsafe.Sizeof(eventDataDescriptor{}), 16},
		{"WNDCLASSEXW", unsafe.Sizeof(wndClassExW{}), 80},
		{"MSG", unsafe.Sizeof(winMsg{}), 48},
	}
	for _, c := range checks {
		if c.got != c.want {
			t.Errorf("%s size=%d want %d", c.name, c.got, c.want)
		}
	}
	// EVENT_RECORD 字段偏移：UserDataLength@86、UserData@96（x64 SDK）。
	var r eventRecord
	if off := unsafe.Offsetof(r.userDataLength); off != 86 {
		t.Errorf("EVENT_RECORD.UserDataLength offset=%d want 86", off)
	}
	if off := unsafe.Offsetof(r.userData); off != 96 {
		t.Errorf("EVENT_RECORD.UserData offset=%d want 96", off)
	}
}
