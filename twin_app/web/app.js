/**
 * 中性原子量子计算机 · 轻量化数字孪生前端脚本（零外部依赖，纯原生 JS）
 *
 * 你可以把它拆成 5 段来读，每一段只干一件事：
 * 1. 全局状态 state       ：存设备树、最新测点字典、当前选中的设备/测点、历史曲线点、告警；
 * 2. HTTP 请求函数        ：按需调用 server.py 的 /api/status、/api/tree、/api/signals/.../history、/api/alerts；
 * 3. WebSocket 实时订阅   ：连上 /ws/live，每 2 秒自动收后端推送的最新快照，断线后自动重连；
 * 4. 界面渲染函数         ：把 state 里的数据画成左侧设备树、右侧测点卡片、告警列表；
 * 5. 原生 Canvas 折线图   ：把历史点数组直接画成带坐标轴和极值标注的折线图（完全离线可用）。
 */

// ==================== 1. 前端全局状态 ====================
const state = {
  schema: null,                // 当前生效的类型模板骨架（默认内置酷原四级模板）
  nodes: [],                   // 后端返回的统一递归 TwinNode 树
  deviceMap: new Map(),        // { nodeId -> 具备 connection_status 能力的节点 }，O(1) 快速查找
  latestSignals: {},           // { signalId -> 最新一帧测点数据 }
  selectedDeviceId: null,      // 当前在左侧选中的设备节点 ID
  selectedSignalId: null,      // 当前正在画历史曲线的测点 ID
  selectedSignalMeta: null,    // 当前画图测点的元数据（label、unit 等）
  historySeconds: 300,         // 历史曲线时间窗口（默认近 5 分钟）
  historyPoints: [],           // 当前折线图的采样点数组
  alerts: [],                  // 告警列表
};

// 通用递归遍历器（与 Python 里的 walk_nodes 完全对称，通吃任意层级）
function* walkNodes(nodes) {
  for (const node of nodes || []) {
    yield node;
    yield* walkNodes(node.children || []);
  }
}

// 快捷判断节点是否具备某项能力标签
function hasCap(node, cap) {
  return Array.isArray(node.capabilities) && node.capabilities.includes(cap);
}

// 快捷时间格式化：Unix 秒 -> HH:MM:SS
function fmtTime(unixSec) {
  if (!unixSec) return "--";
  const d = new Date(unixSec * 1000);
  return d.toTimeString().slice(0, 8);
}

// 格式化测点数值，防止小数位太长把卡片撑爆
function formatValue(meta, latest) {
  if (!latest || !latest.ok) return { text: "不可用", isDanger: true };
  const val = latest.value;
  if (typeof val === "boolean") {
    // 优先使用协议里自带的中文枚举标签（例如 true->"已锁定", false->"未锁定"）
    const enumList = meta.enum || [];
    const hit = enumList.find((e) => e.value === val);
    const label = hit ? hit.label : (val ? "ON / True" : "OFF / False");
    const isUnlock = meta.signal === "is_lock" && val === false;
    return { text: label, isDanger: isUnlock };
  }
  if (typeof val === "number") {
    const digits = typeof meta.precision === "number" ? meta.precision : 3;
    return { text: val.toFixed(digits), isDanger: false };
  }
  if (meta.dataType === "waveform") {
    return { text: "波形测点", isDanger: false };
  }
  return { text: String(val ?? "--"), isDanger: false };
}

// ==================== 2. HTTP 请求函数 ====================

async function fetchStatus() {
  const resp = await fetch("/api/status");
  const st = await resp.json();

  const dot = document.getElementById("conn-dot");
  dot.className = "brand-dot " + (st.ok ? "ok" : "err");
  document.getElementById("upstream-info").textContent =
    st.ok
      ? `底层数据源: ${st.upstreamUrl}（运行正常）`
      : `底层异常: ${st.lastError || "等待首次采集..."}`;

  document.getElementById("signal-count").textContent = st.trackedScalarSignals;
  document.getElementById("unacked-count").textContent = st.unackedAlertCount;
  document.getElementById("last-poll").textContent = fmtTime(st.lastPollAt);

  const alertPill = document.getElementById("alert-pill");
  alertPill.classList.toggle("has-alert", st.unackedAlertCount > 0);
}

async function fetchTree() {
  const resp = await fetch("/api/tree");
  const payload = await resp.json();
  state.schema = payload.schema || null;
  state.nodes = payload.nodes || [];
  state.deviceMap.clear();

  // 用统一递归遍历器扫描所有节点：
  // 1) 把具备 connection_status 能力的节点放进 deviceMap；
  // 2) 把具备 timeseries_signal 能力的节点上自带的 latest 读数初始化进缓存。
  let firstDeviceId = null;
  for (const node of walkNodes(state.nodes)) {
    if (hasCap(node, "connection_status")) {
      state.deviceMap.set(node.nodeId, node);
      if (!firstDeviceId) firstDeviceId = node.nodeId;
    }
    if (hasCap(node, "timeseries_signal") && node.latest && !state.latestSignals[node.nodeId]) {
      state.latestSignals[node.nodeId] = { signalId: node.nodeId, ...node.latest };
    }
  }

  // 首次打开页面或原选中设备已被移除时，自动选中第一台设备，避免右侧空白
  if ((!state.selectedDeviceId || !state.deviceMap.has(state.selectedDeviceId)) && firstDeviceId) {
    state.selectedDeviceId = firstDeviceId;
  } else if (!firstDeviceId) {
    state.selectedDeviceId = null;
  }
  renderDeviceTree();
  renderSelectedDeviceSignals();
}

async function fetchAlerts() {
  const onlyUnacked = document.getElementById("chk-only-unacked").checked;
  const resp = await fetch(`/api/alerts?only_unacked=${onlyUnacked}&limit=30`);
  const data = await resp.json();
  state.alerts = data.alerts || [];
  renderAlerts();
}

async function ackAlert(alertId) {
  await fetch(`/api/alerts/${alertId}/ack`, { method: "POST" });
  await Promise.all([fetchAlerts(), fetchStatus()]);
}

async function fetchHistory(signalId) {
  if (!signalId) return;
  // 注意用 encodeURIComponent 处理 signalId 中的冒号
  const url = `/api/signals/${encodeURIComponent(signalId)}/history?since_seconds=${state.historySeconds}&limit=300`;
  const resp = await fetch(url);
  const data = await resp.json();
  state.historyPoints = data.points || [];
  renderHistoryChart();
}

// ==================== 3. WebSocket 实时订阅 ====================

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws/live`);
  const wsLabel = document.getElementById("ws-status");

  ws.onopen = () => {
    wsLabel.textContent = "已连接";
    wsLabel.style.color = "#86efac";
  };

  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "tree_changed") {
      fetchTree();
      fetchStatus();
      return;
    }
    if (msg.type !== "snapshot") return;

    // 1) 更新最新测点字典与顶部时间
    state.latestSignals = msg.signals || {};
    document.getElementById("last-poll").textContent = fmtTime(msg.ts);
    document.getElementById("signal-count").textContent = msg.signalCount || 0;

    // 2) 刷新设备树上的失锁徽章 + 当前设备的测点卡片
    renderDeviceTree();
    renderSelectedDeviceSignals();

    // 3) 如果当前正开着某个测点的历史曲线，把刚采到的新点直接追加进折线图
    if (state.selectedSignalId && state.latestSignals[state.selectedSignalId]) {
      const latest = state.latestSignals[state.selectedSignalId];
      if (latest.ok && (typeof latest.value === "number" || typeof latest.value === "boolean")) {
        state.historyPoints.push({
          ts: msg.ts,
          value: latest.value,
          valueType: typeof latest.value === "boolean" ? "boolean" : "number",
          quality: latest.quality,
        });
        // 裁掉超出当前时间窗口的旧点
        const cutoff = msg.ts - state.historySeconds;
        state.historyPoints = state.historyPoints.filter((p) => p.ts >= cutoff);
        renderHistoryChart();
      }
    }

    // 4) 如果这一轮触发了新告警，立刻拉取最新告警列表和状态计数
    if (msg.newAlerts && msg.newAlerts.length > 0) {
      fetchAlerts();
      fetchStatus();
    }
  };

  ws.onclose = () => {
    wsLabel.textContent = "断开，3秒后重连";
    wsLabel.style.color = "#fcd34d";
    setTimeout(connectWebSocket, 3000);
  };

  ws.onerror = () => ws.close();
}

// ==================== 4. 界面渲染函数 ====================

/** 判断某台设备节点下是否存在失锁（任一子测点的 signal === "is_lock" 且 value === false） */
function isDeviceUnlocked(devNode) {
  for (const child of walkNodes(devNode.children || [])) {
    if (hasCap(child, "timeseries_signal") && child.attributes?.signal === "is_lock") {
      const latest = state.latestSignals[child.nodeId];
      if (latest && latest.ok && latest.value === false) return true;
    }
  }
  return false;
}

/**
 * 递归渲染左侧任意层级的 TwinNode 树：
 * - 带 connection_status 能力的节点：渲染为可点击的设备条目（显示在线红绿点、失锁徽章、子测点数）；
 * - 带 timeseries_signal 能力的叶子节点：不塞在左侧树里，点开所属设备后在右侧网格展示；
 * - 其余上层分组节点（如系统/模块，或用户自定义的 A/B 层）：按缩进深度自动递归展开！
 */
function renderTreeBranch(node, depth) {
  // 可点击的设备层节点
  if (hasCap(node, "connection_status")) {
    const online = node.attributes?.connectionState === "running";
    const unlocked = isDeviceUnlocked(node);
    const sigCount = (node.children || []).filter((c) => hasCap(c, "timeseries_signal")).length;

    const item = document.createElement("div");
    item.className = "dev-item" + (node.nodeId === state.selectedDeviceId ? " active" : "");

    let badgeHtml = `<span class="badge badge-muted">${sigCount}点</span>`;
    if (!online) badgeHtml = `<span class="badge badge-danger">离线</span>`;
    else if (unlocked) badgeHtml = `<span class="badge badge-danger">失锁</span>`;

    item.innerHTML = `
      <div class="dev-left">
        <span class="dot ${online ? "" : "offline"}"></span>
        <span class="dev-name" title="${node.nodeId} (${node.typeName})">${node.name}</span>
      </div>
      ${badgeHtml}
    `;
    item.onclick = () => {
      state.selectedDeviceId = node.nodeId;
      renderDeviceTree();
      renderSelectedDeviceSignals();
    };
    return item;
  }

  // 叶子测点不在左侧树展开
  if (hasCap(node, "timeseries_signal")) return null;

  // 普通上层容器节点（第 0 层用顶层高亮样式，其余层用分组缩进样式）
  const group = document.createElement("div");
  group.className = depth === 0 ? "sys-group" : "mod-group";

  const title = document.createElement("div");
  title.className = depth === 0 ? "sys-title" : "mod-title";
  title.textContent = `${node.name}`;
  title.title = `${node.typeName} (${node.typeId})`;
  group.appendChild(title);

  for (const child of node.children || []) {
    const childEl = renderTreeBranch(child, depth + 1);
    if (childEl) group.appendChild(childEl);
  }
  return group;
}

function renderDeviceTree() {
  const container = document.getElementById("device-tree");
  if (!state.nodes.length) {
    container.innerHTML = `<div class="empty-tip">暂无设备数据，请确认 8790 模拟器已启动</div>`;
    return;
  }

  container.innerHTML = "";
  for (const rootNode of state.nodes) {
    const el = renderTreeBranch(rootNode, 0);
    if (el) container.appendChild(el);
  }
}

function renderSelectedDeviceSignals() {
  const grid = document.getElementById("signals-grid");
  const devNode = state.deviceMap.get(state.selectedDeviceId);
  if (!devNode) {
    grid.innerHTML = `<div class="empty-tip">请在左侧选择一台设备</div>`;
    return;
  }

  const attrs = devNode.attributes || {};
  document.getElementById("selected-device-title").textContent =
    `${devNode.name} (${devNode.nodeId}) · [${devNode.typeName}]`;
  document.getElementById("selected-device-meta").textContent =
    `${attrs.pathLabel || ""} · 连接状态: ${attrs.connectionState || "unknown"} · 点击任意标量卡片查看历史曲线`;

  grid.innerHTML = "";
  const signalNodes = (devNode.children || []).filter((c) => hasCap(c, "timeseries_signal"));
  for (const sigNode of signalNodes) {
    const sigAttrs = sigNode.attributes || {};
    // 组装兼容 formatValue / renderHistoryChart 的测点元信息
    const sigMeta = { signalId: sigNode.nodeId, label: sigNode.name, ...sigAttrs };
    const latest = state.latestSignals[sigNode.nodeId];
    const { text, isDanger } = formatValue(sigMeta, latest);
    const quality = latest ? (latest.ok ? latest.quality : "unavailable") : "waiting";

    const card = document.createElement("div");
    card.className =
      "sig-card" +
      (sigNode.nodeId === state.selectedSignalId ? " selected" : "") +
      (isDanger || quality === "bad" ? " danger" : "");

    const qBadgeClass =
      quality === "good" ? "badge-ok" : quality === "stale" ? "badge-warn" : "badge-danger";

    card.innerHTML = `
      <div class="sig-top">
        <span class="sig-label" title="${sigMeta.label}">${sigMeta.label || sigMeta.signal}</span>
        <span class="badge ${qBadgeClass}">${quality}</span>
      </div>
      <div class="sig-value">${text}<span class="sig-unit">${sigMeta.unit || ""}</span></div>
      <div class="sig-id" title="${sigNode.nodeId}">${sigNode.nodeId}</div>
    `;

    // 点击标量测点卡片，加载并绘制历史折线图
    if (sigMeta.dataType === "scalar") {
      card.onclick = () => {
        state.selectedSignalId = sigNode.nodeId;
        state.selectedSignalMeta = sigMeta;
        renderSelectedDeviceSignals();
        fetchHistory(sigNode.nodeId);
      };
    }
    grid.appendChild(card);
  }
}

function renderAlerts() {
  const list = document.getElementById("alerts-list");
  if (!state.alerts.length) {
    list.innerHTML = `<div class="empty-tip">暂无告警，系统运行正常</div>`;
    return;
  }

  list.innerHTML = "";
  for (const a of state.alerts) {
    const row = document.createElement("div");
    row.className = `alert-row ${a.level} ${a.acknowledged ? "acked" : ""}`;
    row.innerHTML = `
      <div>
        <span class="alert-time">${fmtTime(a.ts)}</span>
        <strong>[${a.level.toUpperCase()}]</strong> ${a.message}
      </div>
      ${a.acknowledged ? `<span class="badge badge-muted">已确认</span>` : `<button class="btn-small">确认</button>`}
    `;
    if (!a.acknowledged) {
      row.querySelector("button").onclick = () => ackAlert(a.id);
    }
    list.appendChild(row);
  }
}

// ==================== 5. 原生 Canvas 历史折线图 ====================

function renderHistoryChart() {
  const canvas = document.getElementById("history-canvas");
  const titleEl = document.getElementById("chart-title");
  const statsEl = document.getElementById("chart-stats");

  if (!state.selectedSignalId || !state.selectedSignalMeta) return;
  const meta = state.selectedSignalMeta;
  titleEl.textContent = `历史曲线 · ${meta.label || meta.signal} (${state.selectedSignalId})`;

  // 适配高分辨率屏幕（Retina / Windows 缩放），保证线条清晰不发虚
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = Math.max(300, Math.floor(rect.width * dpr));
  canvas.height = Math.max(120, Math.floor(rect.height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);

  const W = rect.width;
  const H = rect.height;
  ctx.clearRect(0, 0, W, H);

  // 过滤出有数值的有效点（布尔值转成 1 / 0 方便画图）
  const pts = state.historyPoints
    .filter((p) => p.value !== null && p.value !== undefined)
    .map((p) => ({
      ts: p.ts,
      y: typeof p.value === "boolean" ? (p.value ? 1 : 0) : Number(p.value),
    }));

  if (pts.length < 2) {
    statsEl.textContent = `当前仅采集到 ${pts.length} 个点，等待几秒积累数据后自动连线...`;
    ctx.fillStyle = "#94a3b8";
    ctx.font = "13px sans-serif";
    ctx.fillText("等待更多采样点（每 2 秒自动更新）...", 20, H / 2);
    return;
  }

  const ys = pts.map((p) => p.y);
  let minY = Math.min(...ys);
  let maxY = Math.max(...ys);
  const lastY = ys[ys.length - 1];
  const unit = meta.unit || "";
  statsEl.textContent =
    `点数: ${pts.length} | 当前: ${lastY.toFixed(3)} ${unit} | 最小: ${minY.toFixed(3)} | 最大: ${maxY.toFixed(3)}`;

  // 如果数值是一条水平直线，上下留一点边距避免贴边
  if (maxY - minY < 1e-9) {
    minY -= 0.5;
    maxY += 0.5;
  } else {
    const pad = (maxY - minY) * 0.1;
    minY -= pad;
    maxY += pad;
  }

  const minT = pts[0].ts;
  const maxT = Math.max(pts[pts.length - 1].ts, minT + 1);
  const padL = 62, padR = 16, padT = 14, padB = 24;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const toX = (t) => padL + ((t - minT) / (maxT - minT)) * plotW;
  const toY = (v) => padT + plotH - ((v - minY) / (maxY - minY)) * plotH;

  // 画水平网格线与 Y 轴刻度
  ctx.strokeStyle = "#1e293b";
  ctx.fillStyle = "#94a3b8";
  ctx.font = "11px ui-monospace, Consolas, monospace";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const frac = i / 4;
    const y = padT + plotH * frac;
    const val = maxY - (maxY - minY) * frac;
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(W - padR, y);
    ctx.stroke();
    ctx.fillText(val.toFixed(3), 6, y + 4);
  }

  // 画 X 轴起止时间
  ctx.fillText(fmtTime(minT), padL, H - 6);
  ctx.fillText(fmtTime(maxT), W - padR - 52, H - 6);

  // 画主折线
  ctx.strokeStyle = "#38bdf8";
  ctx.lineWidth = 2;
  ctx.beginPath();
  pts.forEach((p, idx) => {
    const x = toX(p.ts);
    const y = toY(p.y);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

// ==================== 6. 启动入口与事件绑定 ====================

async function init() {
  document.getElementById("btn-refresh-tree").onclick = fetchTree;
  document.getElementById("chk-only-unacked").onchange = fetchAlerts;

  // 时间范围按钮（5分钟 / 30分钟 / 1小时）
  document.querySelectorAll("#range-buttons button").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll("#range-buttons button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.historySeconds = Number(btn.dataset.seconds);
      fetchHistory(state.selectedSignalId);
    };
  });

  window.addEventListener("resize", renderHistoryChart);

  // 首次加载状态、设备树、告警，然后建立 WebSocket 实时通道
  await Promise.all([fetchStatus(), fetchTree(), fetchAlerts()]);
  connectWebSocket();
  // 每 10 秒同步一次顶部状态与告警计数，作为兜底
  setInterval(fetchStatus, 10000);
}

init();
