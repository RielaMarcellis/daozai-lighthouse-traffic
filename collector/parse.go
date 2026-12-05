package main

import "encoding/binary"

// 方向：local 进程视角。transmitted = 上传(up)，received = 下载(down)。
type direction int

const (
	dirNone direction = iota
	dirUp
	dirDown
)

// netEvent 是一条 Microsoft-Windows-Kernel-Network 事件解析后的结果。
type netEvent struct {
	Known    bool // 事件 ID 属于本采集器关心的 TCP/UDP Send/Recv
	PID      uint32
	Bytes    uint64
	Dir      direction
	Loopback bool // 任一端为回环地址（127.0.0.0/8、::1 或 ::ffff:127.0.0.0/104），必须跳过以防双计
}

type eventSpec struct {
	dir direction
	v6  bool
}

// 事件 ID 已用 wevtutil/Get-WinEvent 对本机 Microsoft-Windows-Kernel-Network 清单核对：
// 10/26/42/58 = transmitted(上传)，11/27/43/59 = received(下载)。
var netEventSpecs = map[uint16]eventSpec{
	10: {dirUp, false},
	11: {dirDown, false},
	42: {dirUp, false},
	43: {dirDown, false},
	26: {dirUp, true},
	27: {dirDown, true},
	58: {dirUp, true},
	59: {dirDown, true},
}

// 载荷布局（小端）：PID(u32)@0、size(u32)@4、daddr、saddr 紧随其后。
// IPv4 地址 4 字节 @8/@12；IPv6 地址 16 字节 @8/@24。
const (
	offPID   = 0
	offSize  = 4
	offV4Dst = 8
	offV4Src = 12
	offV6Dst = 8
	offV6Src = 24
	minV4Len = 16
	minV6Len = 40
)

// parseNetEvent 纯函数，便于单元测试；不做任何系统调用。
func parseNetEvent(eventID uint16, data []byte) netEvent {
	spec, ok := netEventSpecs[eventID]
	if !ok {
		return netEvent{}
	}
	ev := netEvent{Known: true, Dir: spec.dir}
	if spec.v6 {
		if len(data) < minV6Len {
			return netEvent{}
		}
		ev.Loopback = isLoopbackV6(data[offV6Dst:offV6Dst+16]) || isLoopbackV6(data[offV6Src:offV6Src+16])
	} else {
		if len(data) < minV4Len {
			return netEvent{}
		}
		ev.Loopback = data[offV4Dst] == 127 || data[offV4Src] == 127
	}
	ev.PID = binary.LittleEndian.Uint32(data[offPID:])
	ev.Bytes = uint64(binary.LittleEndian.Uint32(data[offSize:]))
	return ev
}

// isLoopbackV6 判断 ::1 以及双栈 IPv4-mapped 回环 ::ffff:127.0.0.0/104。
func isLoopbackV6(addr []byte) bool {
	zeroPrefix := true
	for i := 0; i < 10; i++ {
		if addr[i] != 0 {
			zeroPrefix = false
			break
		}
	}
	if !zeroPrefix {
		return false
	}
	// ::ffff:127.x.x.x
	if addr[10] == 0xff && addr[11] == 0xff && addr[12] == 127 {
		return true
	}
	// ::1
	return addr[10] == 0 && addr[11] == 0 && addr[12] == 0 && addr[13] == 0 && addr[14] == 0 && addr[15] == 1
}
