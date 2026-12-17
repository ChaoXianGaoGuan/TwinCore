import { historyLabel } from "./instances.js";
import { el, panel, request, button, notify } from "./api.js";
let key,
  historyScroll = 0;

// 按时序能力筛选测点，显示列表并恢复上次选中的测点。
export function monitor(data) {
  const signals = data.nodes.filter(n => Object.hasOwn(data.signals, n.node_id));
  const list = el("div", undefined, "tree");
  panel("测点 · " + signals.length).append(list);
  const body = el("div", undefined, "body");
  panel("最近 100 条历史记录").append(body);
  if (!signals.length) {
    body.append(
      el("p", "给类型启用时序数据能力，再在实例管理中创建测点。", "empty"),
    );
    return;
  }
  if (!signals.some((n) => n.node_id === key)) key = signals[0].node_id;
  const byId = new Map(data.nodes.map((n) => [n.node_id, n]));
  const valuesById = new Map();
  let generation = 0;
  // 加载选中测点的最新值和历史，忽略切换测点前发出的旧请求结果。
  async function draw(refreshList = true) {
    const current = ++generation;
    if (refreshList) list.replaceChildren();
    for (const n of refreshList ? signals : []) {
      const row = el(
        "div",
        undefined,
        "branch" + (key === n.node_id ? " chosen" : ""),
      );
      const label = byId.get(n.parent_id)?.name;
      row.append(
        button(
          (label ? label + " / " : "") + n.name,
          () => {
            key = n.node_id;
            historyScroll = 0;
            return draw();
          },
          "select",
        ),
        el("small", data.latest[n.node_id]?.value ?? "—"),
      );
      valuesById.set(n.node_id, row.lastElementChild);
      list.append(row);
    }
    const n = byId.get(key),
      p = data.latest[key];
    body.replaceChildren(
      el("h2", n.name),
      el("small", n.node_id + " · " + historyLabel(data.signals[key].history)),
      el("div", (p?.value ?? "—") + " " + data.signals[key].unit, "value"),
    );
    if (p) body.append(el("small", "采集于 " + new Date(p.collected_at * 1000).toLocaleString()));
    if (data.source_errors[data.signals[key].source_id])
      body.append(el("p", "上游不可用，以上为最后一次记录", "danger"));
    if (data.signals[key].value_type === "waveform") {
      body.append(el("p", "当前仅同步波形目录"));
      return;
    }
    const rows = await request(
      "signals/" + encodeURIComponent(key) + "/history",
    );
    if (current !== generation || !body.isConnected) return;
    if (!rows.length) {
      body.append(el("p", "暂无历史记录"));
      return;
    }
    const values = rows
      .map((r) => r.value)
      .filter((v) => typeof v === "number");
    if (values.length > 1) {
      const min = Math.min(...values),
        max = Math.max(...values);
      const canvas = el("canvas", undefined, "chart");
      canvas.width = 900;
      canvas.height = 220;
      const ctx = canvas.getContext("2d");
      ctx.strokeStyle = "#06796e";
      ctx.lineWidth = 4;
      rows.forEach((r, i) => {
        if (typeof r.value !== "number") {
          ctx.stroke();
          ctx.beginPath();
          return;
        }
        ctx.lineTo(
          5 + (i * 890) / (rows.length - 1),
          max === min ? 110 : 206 - (192 * (r.value - min)) / (max - min),
        );
      });
      ctx.stroke();
      body.append(
        canvas,
        el("small", "最低 " + min + " · 最高 " + max + " · 按写入顺序"),
      );
    }
    const scroll = el("div", undefined, "scroll"),
      table = el("table");
    for (const row of rows.reverse()) {
      const tr = el("tr");
      tr.append(
        el("td", new Date(row.collected_at * 1000).toLocaleString()),
        el("td", row.value ?? "—"),
        el("td", row.quality + (row.late ? " · 迟到" : "")),
      );
      table.append(tr);
    }
    scroll.append(table);
    body.append(scroll);
    scroll.scrollTop = historyScroll;
    scroll.onscroll = () => {
      historyScroll = scroll.scrollTop;
    };
  }
  draw().catch((e) => notify(e.message));
  // 只刷新变化的列表数字和当前测点的历史，迟到样本也可能新增历史行。
  return (event) => {
    for (const [id, sample] of Object.entries(event.samples)) {
      const cell = valuesById.get(id);
      if (cell) cell.textContent = sample.value ?? "—";
    }
    if (Object.hasOwn(event.samples, key) || event.late.includes(key))
      draw(false).catch((error) => notify(error.message));
  };
}
