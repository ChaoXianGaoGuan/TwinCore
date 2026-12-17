import { renderHealth } from "./health.js";
import { $, el, request, notify, connect } from "./api.js";
import { editSchema, leaveSchema } from "./schema.js";
import { renderTree } from "./tree.js";
import { monitor } from "./monitor.js";
import { alerts } from "./alerts.js";

let page = "tree",
  sequence = 0,
  rendered = "";
const tabs = document.querySelectorAll("nav button");

let data, updateSamples, loading = false, queued = [], offline = false;

// 异常提示独立于当前业务页，编辑模板时也可收到。
function health() {
  const errors = Object.entries(data.source_errors).filter(([,error]) => error)
    .map(([id,error]) => id + " · " + error).join("；");
  renderHealth(data.health, errors);
  if (offline) showOffline();
  $("warning").hidden = !errors;
  $("warning").textContent = errors;
}

// 连接、重连、版本跳跃和结构变更时重新取快照。等待期间保留增量。
async function refresh(force = false) {
  const token = ++sequence;
  loading = true;
  try {
    const snapshot = await request("tree");
    if (token !== sequence) return;
    data = snapshot;
    health();
    draw(force);
  } finally {
    if (token === sequence) {
      loading = false;
      const pending = queued;
      queued = [];
      for (const frame of pending) receive(frame);
    }
  }
}

// 结构刷新时保护未提交的模板草稿。
function draw(force = false) {
  if (!force && rendered === "schema" && page === "schema") return;
  updateSamples = null;
  const previous = document.querySelector(".tree")?.scrollTop || 0;

  for (const tab of tabs) {
    tab.classList.toggle("active", page === tab.dataset.page);
    if (page === tab.dataset.page) $("title").textContent = tab.textContent;
  }
  $("context").textContent =
    data.template.name + "  /  " + data.template.entity_types.length + " 种实体类型";
  $("actions").replaceChildren();
  $("workspace").replaceChildren();
  $("summary").replaceChildren();
  if (page === "schema") editSchema(data.template, refresh);
  else {
    for (const l of data.template.entity_types) {
      const pill = el("span", l.name, "level");
      pill.append(
        el("b", data.nodes.filter((n) => n.type_id === l.type_id).length),
      );
      $("summary").append(pill);
    }
    if (page === "tree") updateSamples = renderTree(data, refresh);
    if (page === "monitor") updateSamples = monitor(data);
    if (page === "alerts") alerts(() => draw()).catch((error) => notify(error.message));
  }
  if (page === rendered && previous)
    document.querySelector(".tree")?.scrollTo(0, previous);
  rendered = page;
}
// 发起页面刷新，将请求或渲染错误显示为提示。
function update(force = false) {
  refresh(force).catch((e) => notify(e.message));
}
for (const tab of tabs)
  tab.onclick = () => {
    if (page === tab.dataset.page) return;
    if (page === "schema" && !leaveSchema()) return;
    page = tab.dataset.page;
    update(true);
  };
// 只在服务端真正产生告警时提醒。即使并发请求先取回了新版快照，也保留提醒。
function receive(frame) {
  if (frame.kind === "resync") {
    offline = false;
    queued = [];
    update();
    return;
  }
  if (loading) {
    if (queued.length >= 32) queued = [{ kind: "resync" }];
    else queued.push(frame);
    return;
  }
  const messages = frame.events || [];
  const raised = messages.filter((e) => e.type === "alarm_raised");
  if (raised.length) notify(raised[0].message +
    (raised.length > 1 ? " 等 " + raised.length + " 条新告警" : ""));
  if (data && frame.revision <= data.revision) return;
  if (!data || frame.revision !== data.revision + 1 ||
      ["nodes", "schema", "rules", "relations", "connections"].includes(frame.kind)) {
    update();
    return;
  }
  data.revision = frame.revision;
  data.health.subscribers = frame.subscribers;
  let redraw = false;
  for (const event of messages) {
    if (event.type === "samples_updated") {
      Object.assign(data.latest, event.samples);
      updateSamples?.(event);
    } else if (event.type === "storage_status") {
      data.health.storage = event.storage;
    } else if (event.type === "upstream_status") {
      data.source_errors[event.source_id] = event.error;
      redraw = true;
    } else if (event.type.startsWith("alarm_") && page === "alerts") {
      redraw = true;
    }
  }
  health();
  if (redraw) draw();
}

// 离线时 REST 查询仍可用，顶部保持断线提示直到收到新连接的同步请求。
function showOffline() {
  offline = true;
  $("status").classList.add("attention");
  $("status").textContent = "连接断开 · 重试中";
}
connect(receive, showOffline);
update(true);
