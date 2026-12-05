// 岛仔插件契约测试：node tests/test_plugin.js（仅依赖 node:assert，无第三方包）。
"use strict";

const assert = require("node:assert/strict");
const plugin = require("../plugin/main.js");

const GB = 1024 * 1024 * 1024;
const MB = 1024 * 1024;

// 与 src/lighthouse_traffic/snapshot.py 输出结构一致的最小快照。
function makeSnapshot(overrides = {}) {
  const top = [
    { exe: "chrome.exe", rolling_up_bytes: 10 * MB, rolling_down_bytes: 190 * MB, rolling_text: "200M", up_text: "10M", down_text: "190M", today_text: "300M" },
    { exe: "gemini.exe", rolling_up_bytes: 1 * MB, rolling_down_bytes: 2 * MB, rolling_text: "3M", up_text: "1M", down_text: "2M", today_text: "3M" },
  ];
  return {
    schema: 1,
    synced_at: "09:30",
    last_tick_at: "09:30",
    observed_at: 1796000000,
    level: "over",
    collector: { state: "running", detail: null },
    beacon: {
      ready: true,
      quota_bytes: 64 * GB,
      used_bytes: 35 * GB,
      remaining_bytes: 29 * GB,
      used_text: "35G",
      remaining_text: "29G",
      unlimited: false,
      exceeded: false,
      quota_reset_at: "2026-12-24T01:02:59.77+08:00",
      expire_at: "2027-11-24T01:02:59.77+08:00",
      read_at: "09:29",
      error: null,
    },
    mode: { value: "include", supported: true },
    rolling_4h: {
      total_bytes: 203 * MB,
      total_text: "203M",
      up_bytes: 11 * MB,
      down_bytes: 192 * MB,
      up_text: "11M",
      down_text: "192M",
      threshold_bytes: 200 * MB,
      over: true,
    },
    today: {
      total_bytes: 1.05 * GB,
      total_text: "1.05G",
      up_bytes: 50 * MB,
      down_bytes: 1025 * MB,
      up_text: "50M",
      down_text: "1.00G",
      threshold_bytes: 1 * GB,
      over: true,
    },
    top,
    warnings: [],
    drill: { active: false },
    ...overrides,
  };
}

function wrap(snapshot) {
  return { source: { status: "ready", text: JSON.stringify(snapshot) } };
}

let passed = 0;
function test(name, fn) {
  fn();
  passed += 1;
  console.log(`ok - ${name}`);
}

test("未注入数据源时进入离线态并给出接口地址", () => {
  const out = plugin.refresh({});
  assert.equal(out.status.state, "offline");
  assert.equal(out.status.label, "未连接");
  assert.equal(out.status.actions[0].copy, plugin.SNAPSHOT_URL);
  assert.equal(out.pinned.canvas.height, 22);
});

test("source 非 ready 或 schema 不符时视为离线", () => {
  assert.equal(plugin.parseSnapshot({ status: "error", text: "{}" }), null);
  assert.equal(plugin.parseSnapshot({ status: "ready", text: "not-json" }), null);
  assert.equal(plugin.parseSnapshot({ status: "ready", text: '{"schema":2}' }), null);
});

test("ready 快照：灵动岛为 22 高且 fit_width，状态页 canvas 不携带 width 且总览含上下行拆分", () => {
  const out = plugin.refresh(wrap(makeSnapshot()));
  assert.equal(out.pinned.canvas.height, 22);
  assert.equal(out.pinned.canvas.fit_width, true);
  assert.equal(out.status.observed_at, 1796000000);
  const pinnedText = out.pinned.canvas.nodes.map((n) => n.text).join("|");
  assert.ok(pinnedText.includes("35G"), "灵动岛应含已用量");
  assert.ok(pinnedText.includes("29G"), "灵动岛应含剩余量");
  assert.ok(!("width" in out.canvas), "顶层 canvas 不应返回 width，宽度交由宿主决定");
  assert.ok(out.canvas.height <= 360, "状态页 canvas 高度不得超过 360");
  const canvasText = out.canvas.nodes.map((n) => n.text || "").join("\n");
  assert.ok(canvasText.includes("↑11M") && canvasText.includes("↓192M"), "近 4 小时总览应含上下行拆分");
  assert.ok(canvasText.includes("↑50M") && canvasText.includes("↓1.00G"), "今日总览应含上下行拆分");
});

test("4h 超阈值红点、正常绿点、采集器离线或非 include 模式灰点", () => {
  assert.equal(plugin.dotColor(makeSnapshot()), "#F87171");
  assert.equal(plugin.dotColor(makeSnapshot({ rolling_4h: { over: false } })), "#34D399");
  assert.equal(plugin.dotColor(makeSnapshot({ collector: { state: "offline" } })), "#9CA3AF");
  assert.equal(plugin.dotColor(makeSnapshot({ mode: { value: "exclude", supported: false } })), "#9CA3AF");
});

test("Top 行最多 5 条、高度自适应且结果可 JSON 序列化", () => {
  const emptyOut = plugin.refresh(wrap(makeSnapshot({ top: [] })));
  const rows = Array.from({ length: 8 }, (_, i) => ({ exe: `p${i}.exe`, rolling_text: "1M", up_text: "0B", down_text: "1M", today_text: "1M" }));
  const fullOut = plugin.refresh(wrap(makeSnapshot({ top: rows })));
  assert.doesNotThrow(() => JSON.stringify(fullOut));
  assert.ok(emptyOut.canvas.height < fullOut.canvas.height, "空榜画布高度应小于满 5 条高度");
  assert.ok(fullOut.canvas.height <= 360, "满 5 条高度不得超过 360");
});

test("fmtBytes：G 与 M 口径，非法值显示占位符", () => {
  assert.equal(plugin.fmtBytes(2 * GB), "2.0G");
  assert.equal(plugin.fmtBytes(210 * MB), "210M");
  assert.equal(plugin.fmtBytes(undefined), "--");
});

test("灵动岛零汉字，仅含数字与单位", () => {
  const out = plugin.refresh(wrap(makeSnapshot()));
  for (const n of out.pinned.canvas.nodes) {
    if (n.text !== undefined) assert.doesNotMatch(n.text, /[\u4e00-\u9fff]/);
  }
});

test("非 include 模式时告警文案透出到 alert 且状态为 paused", () => {
  const snap = makeSnapshot({ warnings: ["暂不支持当前代理模式（仅 include 白名单模式）"], mode: { value: "exclude", supported: false } });
  const out = plugin.refresh(wrap(snap));
  assert.match(out.status.alert, /暂不支持当前代理模式/);
  assert.equal(out.status.state, "paused");
});

test("输出 < 64 KiB 且单次刷新 < 30 ms", () => {
  const snap = makeSnapshot({ top: Array.from({ length: 5 }, (_, i) => ({ exe: `p${i}.exe`, rolling_text: "1M", up_text: "0B", down_text: "1M", today_text: "1M" })) });
  const t0 = Date.now();
  const out = plugin.refresh(wrap(snap));
  const elapsed = Date.now() - t0;
  assert.ok(JSON.stringify(out).length < 64 * 1024, "输出超过 64 KiB");
  assert.ok(elapsed < 30, `耗时 ${elapsed} ms 超过 30 ms`);
});

test("离线画布高度不超过 360", () => {
  assert.ok(plugin.buildOfflineCanvas().height <= 360);
});

console.log(`全部通过：${passed} 项`);
