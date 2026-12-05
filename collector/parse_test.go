package main

import (
	"encoding/binary"
	"testing"
)

func v4Payload(pid, size uint32, dst, src [4]byte) []byte {
	b := make([]byte, 36)
	binary.LittleEndian.PutUint32(b[0:], pid)
	binary.LittleEndian.PutUint32(b[4:], size)
	copy(b[8:12], dst[:])
	copy(b[12:16], src[:])
	return b
}

func v6Payload(pid, size uint32, dst, src [16]byte) []byte {
	b := make([]byte, 68)
	binary.LittleEndian.PutUint32(b[0:], pid)
	binary.LittleEndian.PutUint32(b[4:], size)
	copy(b[8:24], dst[:])
	copy(b[24:40], src[:])
	return b
}

func TestParseV4SendAndRecv(t *testing.T) {
	pub := [4]byte{93, 184, 216, 34}
	lan := [4]byte{192, 168, 1, 2}
	ev := parseNetEvent(10, v4Payload(4242, 1500, pub, lan))
	if !ev.Known || ev.Loopback || ev.Dir != dirUp || ev.PID != 4242 || ev.Bytes != 1500 {
		t.Fatalf("send v4 parsed wrong: %+v", ev)
	}
	ev = parseNetEvent(11, v4Payload(7, 900, lan, pub))
	if !ev.Known || ev.Dir != dirDown || ev.PID != 7 || ev.Bytes != 900 {
		t.Fatalf("recv v4 parsed wrong: %+v", ev)
	}
}

func TestParseUDPv4Ids(t *testing.T) {
	p := v4Payload(1, 10, [4]byte{1, 1, 1, 1}, [4]byte{10, 0, 0, 2})
	if ev := parseNetEvent(42, p); ev.Dir != dirUp || !ev.Known {
		t.Fatalf("udp send: %+v", ev)
	}
	if ev := parseNetEvent(43, p); ev.Dir != dirDown || !ev.Known {
		t.Fatalf("udp recv: %+v", ev)
	}
}

func TestParseV6(t *testing.T) {
	var pub, lan [16]byte
	pub[0], lan[0] = 0x26, 0xfe
	pub[15], lan[15] = 1, 2
	ev := parseNetEvent(26, v6Payload(99, 4096, pub, lan))
	if !ev.Known || ev.Loopback || ev.Dir != dirUp || ev.Bytes != 4096 || ev.PID != 99 {
		t.Fatalf("v6 send: %+v", ev)
	}
	if ev := parseNetEvent(59, v6Payload(99, 1, pub, lan)); ev.Dir != dirDown {
		t.Fatalf("v6 recv id 59 direction: %+v", ev)
	}
}

func TestLoopbackIsFlagged(t *testing.T) {
	lo := [4]byte{127, 0, 0, 1}
	pub := [4]byte{8, 8, 8, 8}
	if ev := parseNetEvent(10, v4Payload(1, 5, lo, pub)); !ev.Loopback {
		t.Fatal("v4 dst 127.x must be loopback")
	}
	if ev := parseNetEvent(11, v4Payload(1, 5, pub, lo)); !ev.Loopback {
		t.Fatal("v4 src 127.x must be loopback")
	}
	var v6lo, pub6 [16]byte
	v6lo[15] = 1
	pub6[0] = 0x20
	if ev := parseNetEvent(58, v6Payload(1, 5, pub6, v6lo)); !ev.Loopback {
		t.Fatal("::1 must be loopback")
	}
	// IPv4-mapped IPv6 loopback: ::ffff:127.0.0.1
	var mappedLo [16]byte
	mappedLo[10], mappedLo[11] = 0xff, 0xff
	mappedLo[12], mappedLo[15] = 127, 1
	if ev := parseNetEvent(26, v6Payload(1, 5, mappedLo, pub6)); !ev.Loopback {
		t.Fatal("::ffff:127.0.0.1 dst must be loopback")
	}
	if ev := parseNetEvent(27, v6Payload(1, 5, pub6, mappedLo)); !ev.Loopback {
		t.Fatal("::ffff:127.0.0.1 src must be loopback")
	}
	// 非回环 IPv4-mapped 地址 ::ffff:8.8.8.8 不应被误判
	var mappedPub [16]byte
	mappedPub[10], mappedPub[11] = 0xff, 0xff
	mappedPub[12], mappedPub[13], mappedPub[14], mappedPub[15] = 8, 8, 8, 8
	if ev := parseNetEvent(26, v6Payload(1, 5, mappedPub, pub6)); ev.Loopback {
		t.Fatal("::ffff:8.8.8.8 must not be loopback")
	}
}

func TestUnknownAndShortPayloads(t *testing.T) {
	if ev := parseNetEvent(14, v4Payload(1, 5, [4]byte{}, [4]byte{})); ev.Known {
		t.Fatal("retransmit event id 14 must be ignored")
	}
	if ev := parseNetEvent(10, make([]byte, 8)); ev.Known {
		t.Fatal("short v4 payload must be rejected")
	}
	if ev := parseNetEvent(26, make([]byte, 30)); ev.Known {
		t.Fatal("short v6 payload must be rejected")
	}
}
