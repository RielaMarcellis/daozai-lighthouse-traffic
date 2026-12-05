package main

import (
	"encoding/binary"
	"os"
	"testing"
	"time"
	"unsafe"
)

// 合成 provider 端到端测试：注册自定义 provider 写入模拟的 TCP 事件，
// 经真实 ETW 实时会话、回调、解析、PID 解析与聚合，验证整条链路。
// 非提权即可运行（内核 provider 才需要提权）。
var testProvider = guid{0x5A1C0DE0, 0x1234, 0x5678, [8]byte{1, 2, 3, 4, 5, 6, 7, 8}}

func TestLiveSyntheticProviderPipeline(t *testing.T) {
	var reg uint64
	gp := testProvider
	if r, _, _ := procEventRegister.Call(uintptr(unsafe.Pointer(&gp)), 0, 0, uintptr(unsafe.Pointer(&reg))); r != 0 {
		t.Skipf("EventRegister unavailable: %d", r)
	}
	defer procEventUnregister.Call(uintptr(reg))

	a := &app{
		agg:      NewAggregator(nil),
		resolver: NewExeResolver(time.Minute, time.Now, queryExePath),
	}
	sess, err := StartSession("DaozaiLighthouseTestSession", testProvider, 0x10, a.handleRecord)
	if err != nil {
		t.Skipf("StartSession not permitted here: %v", err)
	}
	defer sess.Stop()

	pid := uint32(os.Getpid())
	emit := func(id uint16, size uint32, n int) {
		for i := 0; i < n; i++ {
			payload := make([]byte, 36)
			binary.LittleEndian.PutUint32(payload[0:], pid)
			binary.LittleEndian.PutUint32(payload[4:], size)
			copy(payload[8:12], []byte{93, 184, 216, 34})
			copy(payload[12:16], []byte{192, 168, 1, 2})
			desc := eventDescriptor{id: id, level: traceLevelInformation, keyword: 0x10}
			data := eventDataDescriptor{ptr: uint64(uintptr(unsafe.Pointer(&payload[0]))), size: uint32(len(payload))}
			procEventWriteTransfer.Call(uintptr(reg), uintptr(unsafe.Pointer(&desc)), 0, 0,
				1, uintptr(unsafe.Pointer(&data)))
		}
	}
	emit(10, 1000, 3) // 上传 3000
	emit(11, 500, 2)  // 下载 1000

	self, ok := queryExePath(pid)
	if !ok {
		t.Fatal("cannot query own exe")
	}
	want := baseNameLower(self)
	deadline := time.Now().Add(20 * time.Second)
	for time.Now().Before(deadline) {
		procs, _ := a.agg.Snapshot()
		for _, p := range procs {
			if p.Exe == want && p.Up == 3000 && p.Down == 1000 {
				return
			}
		}
		time.Sleep(200 * time.Millisecond)
	}
	procs, st := a.agg.Snapshot()
	t.Fatalf("pipeline did not aggregate expected bytes; procs=%+v stats=%+v want exe=%s", procs, st, want)
}
