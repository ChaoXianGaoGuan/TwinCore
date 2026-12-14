import { $, el, request, notify, connect } from "./api.js";
import { editSchema, leaveSchema } from "./schema.js";
import { renderTree } from "./tree.js";
import { monitor } from "./monitor.js";
import { alerts } from "./alerts.js";

let page = "tree",
  sequence = 0,
  rendered = "";
const tabs = document.querySelectorAll("nav button");

// WebSocket 仅做失效通知。较晚完成的旧请求不得覆盖较新的视图。
async function refresh(force = false) {
  const token = ++sequence;
  const [status, data] = await Promise.all([
    request("status"),
    request("tree"),
  ]);
  if (token !== sequence) return;
  data.enabled = status.enabled;
  $("status").textContent = status.enabled ? "酷原采集已启用" : "本地建模";
  $("warning").hidden = !data.error;
  $("warning").textContent = data.error || "";
  if (!force && rendered === "schema" && page === "schema") return;
  const previous = document.querySelector(".tree")?.scrollTop || 0;

  for (const tab of tabs) {
    tab.classList.toggle("active", page === tab.dataset.page);
    if (page === tab.dataset.page) $("title").textContent = tab.textContent;
  }
  $("context").textContent =
    data.template.name + "  /  " + data.template.levels.length + " 级结构";
  $("actions").replaceChildren();
  $("workspace").replaceChildren();
  $("summary").replaceChildren();
  if (page === "schema") editSchema(data.template, refresh);
  else {
    for (const l of data.template.levels) {
      const pill = el("span", l.name, "level");
      pill.append(
        el("b", data.nodes.filter((n) => n.type_id === l.type_id).length),
      );
      $("summary").append(pill);
    }
    if (page === "tree") renderTree(data, refresh);
    if (page === "monitor") monitor(data);
    if (page === "alerts") await alerts(refresh);
  }
  if (page === rendered && previous)
    document.querySelector(".tree")?.scrollTo(0, previous);
  rendered = page;
}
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
connect(
  () => update(),
  () => {
    $("status").textContent = "连接断开 · 重试中";
  },
);
update(true);
