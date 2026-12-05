const SNAPSHOT_URL = "http://127.0.0.1:18767/api/daozai/lighthouse/snapshot";
const PINNED_HEIGHT = 22;
const MAX_CANVAS_HEIGHT = 360;
const MAX_TOP = 5;
const ROW_HEIGHT = 26;
const ROW_GAP = 3;
const ROWS_TOP = 176;

const COLOR_RED = "#F87171";
const COLOR_GREEN = "#34D399";
const COLOR_GRAY = "#9CA3AF";
const COLOR_DOT = "#6B7280";

const GB = 1024 * 1024 * 1024;
const MB = 1024 * 1024;

function parseSnapshot(source) {
  if (!source || source.status !== "ready" || !source.text) {
    return null;
  }
  try {
    const parsed = JSON.parse(source.text);
    return parsed && parsed.schema === 1 ? parsed : null;
  } catch {
    return null;
  }
}

// 与守护进程 format_bytes 口径一致：不足 1G 用 M，否则用 G（仅在缺少文本字段时兜底）。
function fmtBytes(n) {
  if (typeof n !== "number" || !Number.isFinite(n)) return "--";
  if (n >= GB) return `${(n / GB).toFixed(1)}G`;
  return `${Math.round(n / MB)}M`;
}

function textOr(value, fallback) {
  return typeof value === "string" && value.trim() ? value : fallback;
}

function isCollectorRunning(snapshot) {
  return snapshot?.collector?.state === "running";
}

function isModeUnsupported(snapshot) {
  return snapshot?.mode?.supported === false && snapshot?.mode?.value !== "unknown";
}

// 灵动岛状态点：采集器离线或代理模式不兼容为灰，4h 超阈值红，其余绿。
function dotColor(snapshot) {
  if (!isCollectorRunning(snapshot) || isModeUnsupported(snapshot)) return COLOR_GRAY;
  return snapshot?.rolling_4h?.over ? COLOR_RED : COLOR_GREEN;
}

function textNode(value, x, y, size, options = {}) {
  return Object.assign({ text: String(value), at: [x, y], size }, options);
}

function rectNode(x, y, w, h, fill, options = {}) {
  return Object.assign({ rect: [x, y, w, h], r: options.r === undefined ? 12 : options.r, fill }, options);
}

// 灵动岛：红已用 / 绿剩余 + 4h 状态点；零汉字，宽度随文字长度估算。
function buildPinned(snapshot) {
  const beacon = snapshot?.beacon || {};
  const offline = !snapshot || !beacon.ready;
  const used = offline ? "--" : textOr(beacon.used_text, fmtBytes(beacon.used_bytes));
  const left = beacon.unlimited ? "∞" : textOr(beacon.remaining_text, "--");
  const usedFill = offline ? COLOR_GRAY : COLOR_RED;
  const leftFill = offline ? COLOR_GRAY : COLOR_GREEN;
  const fontSize = 12;
  const y = 15;
  const nodes = [];
  let x = 2;
  nodes.push(textNode(used, x, y, fontSize, { weight: 700, fill: usedFill }));
  x += Math.max(10, used.length * 7.5) + 2;
  nodes.push(textNode("/", x, y, fontSize, { weight: 700, fill: COLOR_DOT }));
  x += 9;
  nodes.push(textNode(left, x, y, fontSize, { weight: 700, fill: leftFill }));
  x += Math.max(10, left.length * 7.5) + 5;
  nodes.push(rectNode(x, 8, 8, 8, dotColor(snapshot), { r: 4 }));
  x += 12;
  return { canvas: { width: Math.max(24, Math.ceil(x + 2)), height: PINNED_HEIGHT, fit_width: true, nodes } };
}

function buildOverviewCards(snapshot) {
  const beacon = snapshot.beacon || {};
  const nodes = [];
  const used = textOr(beacon.used_text, fmtBytes(beacon.used_bytes));
  const remaining = beacon.unlimited ? "不限" : textOr(beacon.remaining_text, "--");
  const quota = beacon.unlimited ? "不限量" : `总量 ${fmtBytes(beacon.quota_bytes)}`;
  nodes.push(rectNode(8, 8, 371, 76, "$card", { r: 14, shadow: "sm" }));
  nodes.push(textNode("已用", 22, 26, 11, { fill: "$muted" }));
  nodes.push(textNode(used, 22, 55, 23, { weight: 800, fill: COLOR_RED, max_width: 150 }));
  nodes.push(textNode("剩余", 212, 26, 11, { fill: "$muted" }));
  nodes.push(textNode(remaining, 212, 55, 23, { weight: 800, fill: COLOR_GREEN, max_width: 150 }));
  nodes.push(textNode(quota, 22, 75, 10, { fill: "$dim", max_width: 340 }));
  return nodes;
}

function buildWindowCard(x, label, win) {
  const total = textOr(win.total_text, fmtBytes(win.total_bytes));
  const threshold = fmtBytes(win.threshold_bytes);
  const up = textOr(win.up_text, fmtBytes(win.up_bytes));
  const down = textOr(win.down_text, fmtBytes(win.down_bytes));
  const fill = win.over ? COLOR_RED : COLOR_GREEN;
  return [
    rectNode(x, 90, 181, 64, "$card", { r: 12 }),
    textNode(label, x + 14, 107, 11, { fill: "$muted" }),
    textNode(`阈值 ${threshold}`, x + 167, 107, 10, { fill: "$dim", align: "right", max_width: 72 }),
    textNode(total, x + 14, 130, 17, { weight: 800, fill, max_width: 150 }),
    textNode(`↑${up}  ↓${down}`, x + 14, 146, 9.5, { fill: "$muted", max_width: 155 }),
  ];
}

function buildTopRow(row, index) {
  const y = ROWS_TOP + index * (ROW_HEIGHT + ROW_GAP);
  const nodes = [rectNode(8, y, 371, ROW_HEIGHT, "$card", { r: 10 })];
  nodes.push(textNode(`${index + 1}. ${String(row.exe).slice(0, 28)}`, 18, y + 11, 11, {
    weight: 600, fill: "$text", max_width: 240,
  }));
  nodes.push(textNode(row.rolling_text, 369, y + 11, 11, { weight: 700, fill: "$text", align: "right" }));
  nodes.push(textNode(`↑${row.up_text}  ↓${row.down_text}  · 今日 ${row.today_text}`, 18, y + 22, 9.5, {
    fill: "$muted", max_width: 355,
  }));
  return nodes;
}

function buildTopRows(snapshot) {
  const top = Array.isArray(snapshot.top) ? snapshot.top.slice(0, MAX_TOP) : [];
  if (top.length === 0) {
    return {
      nodes: [
        rectNode(8, ROWS_TOP, 371, ROW_HEIGHT, "$card", { r: 10 }),
        textNode("近 4 小时暂无白名单流量", 193.5, ROWS_TOP + 17, 11, { align: "center", fill: "$muted" }),
      ],
      bottomY: ROWS_TOP + ROW_HEIGHT,
    };
  }
  const nodes = top.reduce((acc, row, i) => acc.concat(buildTopRow(row, i)), []);
  const bottomY = ROWS_TOP + top.length * ROW_HEIGHT + (top.length - 1) * ROW_GAP;
  return { nodes, bottomY };
}

function buildFooter(snapshot, y) {
  const running = isCollectorRunning(snapshot);
  const unsupported = isModeUnsupported(snapshot);
  const detail = textOr(snapshot.collector?.detail, "未运行");
  let status = "采集器运行中";
  let fill = "$muted";
  if (!running) {
    status = `采集器离线：${detail}`.slice(0, 40);
    fill = COLOR_RED;
  } else if (unsupported) {
    status = "暂不支持当前代理模式";
    fill = COLOR_RED;
  }
  const syncClock = textOr(snapshot.last_tick_at, textOr(snapshot.synced_at, "--:--"));
  return [
    rectNode(8, y, 371, 28, "$card", { r: 10 }),
    textNode(`同步 ${syncClock}`, 22, y + 18, 10.5, { fill: "$muted" }),
    textNode(status, 365, y + 18, 10.5, { align: "right", fill, max_width: 230 }),
  ];
}

function buildCanvas(snapshot) {
  const r4 = snapshot.rolling_4h || {};
  const today = snapshot.today || {};
  const nodes = buildOverviewCards(snapshot);
  nodes.push(...buildWindowCard(8, "近 4 小时", r4));
  nodes.push(...buildWindowCard(198, "今日", today));
  nodes.push(textNode("流量刺客 Top 5（近 4h 双向）", 8, 169, 11, { weight: 700, fill: "$muted" }));
  const topBlock = buildTopRows(snapshot);
  nodes.push(...topBlock.nodes);
  const footerY = Math.min(MAX_CANVAS_HEIGHT - 34, topBlock.bottomY + 6);
  nodes.push(...buildFooter(snapshot, footerY));
  const height = Math.min(MAX_CANVAS_HEIGHT, footerY + 34);
  return { height, nodes };
}

function buildOfflineCanvas() {
  return {
    height: 320,
    nodes: [
      rectNode(8, 8, 371, 300, "$card", { r: 16, shadow: "md" }),
      textNode("灯塔守护未连接", 193.5, 150, 18, { align: "center", weight: 800, fill: "$text" }),
      textNode("请先启动本机守护进程（run_daemon）", 193.5, 176, 12, { align: "center", fill: "$muted" }),
      textNode("127.0.0.1:18767", 193.5, 198, 10, { align: "center", fill: "$dim" }),
    ],
  };
}

function buildStatus(snapshot) {
  const running = isCollectorRunning(snapshot);
  const unsupported = isModeUnsupported(snapshot);
  const over = snapshot.rolling_4h?.over || snapshot.today?.over;
  let state = "succeeded";
  let label = "正常";
  if (!running) {
    state = "offline";
    label = "采集离线";
  } else if (unsupported) {
    state = "paused";
    label = "模式不兼容";
  } else if (over) {
    state = "error";
    label = "流量超标";
  }
  const status = {
    state,
    label,
    actions: [
      { id: "copy-url", label: "接口", copy: SNAPSHOT_URL },
      { id: "refresh-now", label: "刷新" },
    ],
  };
  if (Number.isInteger(snapshot.observed_at) && snapshot.observed_at > 0) {
    status.observed_at = snapshot.observed_at;
  }
  const warning = Array.isArray(snapshot.warnings) && snapshot.warnings.length > 0 ? snapshot.warnings[0] : null;
  if (warning) status.alert = String(warning).slice(0, 120);
  return status;
}

function refresh(input) {
  const snapshot = parseSnapshot(input?.source);
  if (!snapshot) {
    return {
      status: {
        state: "offline",
        label: "未连接",
        actions: [{ id: "copy-url", label: "接口", copy: SNAPSHOT_URL }],
        alert: `未连接 ${SNAPSHOT_URL}`,
      },
      pinned: buildPinned(null),
      canvas: buildOfflineCanvas(),
      storage: input?.storage || {},
    };
  }
  return {
    status: buildStatus(snapshot),
    pinned: buildPinned(snapshot),
    canvas: buildCanvas(snapshot),
    storage: { last_synced: String(snapshot.last_tick_at || snapshot.synced_at || "") },
  };
}

function action(input) {
  return refresh(input);
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    refresh,
    action,
    parseSnapshot,
    buildPinned,
    buildCanvas,
    buildOfflineCanvas,
    buildStatus,
    dotColor,
    fmtBytes,
    SNAPSHOT_URL,
  };
}
