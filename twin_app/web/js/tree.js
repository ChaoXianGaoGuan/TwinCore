import { appendFields, available, editInstance, historyLabel, renderLinks } from "./instances.js";
import { renderRules } from "./rules.js";
import { $, el, button, panel, request } from "./api.js";

let selected;
const folded = new Set();
const types = {
  number: "数值",
  boolean: "布尔",
  string: "文本",
  waveform: "波形",
};
// 对节点标识编码，生成该节点的接口路径。
const url = (n) => "nodes/" + encodeURIComponent(n.node_id);

// 根据字段配置打开编辑对话框，提交失败时保留已填内容。
function dialog(title, fields, submit, action = "保存") {
  $("dialog-title").textContent = title;
  $("problem").textContent = "";
  $("fields").replaceChildren();
  appendFields($("fields"), fields);
  $("confirm").textContent = action;
  $("cancel").onclick = () => $("modal").close();
  $("editor").onsubmit = async (event) => {
    event.preventDefault();
    $("confirm").disabled = true;
    try {
      await submit(Object.fromEntries(new FormData($("editor"))));
      $("modal").close();
    } catch (error) {
      $("problem").textContent = error.message;
    } finally {
      $("confirm").disabled = false;
    }
  };
  $("modal").showModal();
}

// 建立父子索引并显示实例树，保留选中节点和折叠状态。
export function renderTree(data, refresh) {
  const entityTypes = data.template.entity_types;
  const nodes = new Map(data.nodes.map((n) => [n.node_id, n]));
  const children = new Map();
  for (const n of data.nodes) {
    if (!children.has(n.parent_id)) children.set(n.parent_id, []);
    children.get(n.parent_id).push(n);
  }
  const byType = new Map(entityTypes.map(t => [t.type_id,t]));
  // 创建或移动后展开祖先，选中刚编辑的实例。
  function edit(parent, node) {
    editInstance(data, parent, node, dialog, async result => {
      selected = result.node_id;
      for (let id = result.parent_id; id; id = nodes.get(id)?.parent_id) folded.delete(id);
      await refresh();
    });
  }
  const rootButton = button("＋ 添加根实例", () => edit(null), "primary");
  rootButton.disabled = !available(entityTypes).length;
  $("actions").append(rootButton);
  const tree = el("div", undefined, "tree");
  panel("实例树 · " + data.nodes.length).append(tree);
  let updateSample;
  const detail = el("div", undefined, "body");
  panel("节点详情").append(detail);
  if (!nodes.has(selected)) selected = data.nodes[0]?.node_id;
  // 重绘展开的树枝和当前节点详情，按来源决定可用操作。
  function draw() {
    tree.replaceChildren();
    detail.replaceChildren();
    updateSample = null;
    if (!selected) {
      tree.append(el("p", "暂无实例", "empty"));
      const empty = el("div", undefined, "empty");
      empty.append(
        el("strong", "创建第一个实例"),
        el("p", "在结构模板中管理类型、属性和能力，再添加根实例。"),
      );
      if (!rootButton.disabled) empty.append(button("＋ 添加根实例", () => edit(null), "primary"));
      detail.append(empty);
      return;
    }
    const stack = [...(children.get(null) || [])].reverse().map((n) => [n, 0]);
    while (stack.length) {
      const [n, depth] = stack.pop();
      const id = n.node_id,
        sub = children.get(id) || [];
      const row = el(
        "div",
        undefined,
        "branch" + (id === selected ? " chosen" : ""),
      );
      row.style.paddingLeft = depth * 16 + "px";
      const toggle = button(
        sub.length ? (folded.has(id) ? "▸" : "▾") : "·",
        () => {
          if (folded.has(id)) folded.delete(id);
          else folded.add(id);
          draw();
        },
        "toggle",
      );
      toggle.disabled = !sub.length;
      toggle.setAttribute("aria-label", "展开或折叠 " + n.name);
      row.append(
        toggle,
        button(
          n.name,
          () => {
            selected = id;
            draw();
          },
          "select",
        ),
        el("small", byType.get(n.type_id).name),
      );
      tree.append(row);
      if (!folded.has(id))
        for (let j = sub.length - 1; j >= 0; j--)
          stack.push([sub[j], depth + 1]);
    }
    const n = nodes.get(selected);
    const type = byType.get(n.type_id),
      signal = data.signals[selected];
    const meta = el("dl");
    // 为节点详情添加一对字段名和显示值。
    function line(k, v) {
      meta.append(el("dt", k), el("dd", v));
    }
    line("类型", type.name);
    line("标识", n.node_id);
    line("父节点", nodes.get(n.parent_id)?.name || "根节点");
    if (Object.hasOwn(data.connections, selected)) {
      const { online, source_id } = data.connections[selected];
      line("连接来源", source_id);
      line("连接状态", online === null ? "未知" : online ? "在线" : "离线");
    }
    const actions = el("div", undefined, "row");
    for (const p of type.properties) {
      const value = data.property_values[selected]?.[p.property_id];
      const text = typeof value === "boolean" ? (value ? "是" : "否") : value;
      line(p.name, text === undefined ? "未填写" : [text,p.unit].filter(v => v !== "").join(" "));
    }
    if (available(entityTypes,type).length)
      actions.append(button("＋ 添加子节点", () => edit(n.node_id), "primary"));
    actions.append(button("编辑实例", () => edit(n.parent_id,n)));
    if (Object.hasOwn(data.signals, selected)) {
      line("数据类型", types[signal.value_type]);
      line("采样来源", signal.source_id);
      line("历史保存", historyLabel(signal.history));
      if (data.latest[selected]?.source_id && data.latest[selected].source_id !== signal.source_id)
        line("读数来源", data.latest[selected].source_id);
      if (data.source_errors[signal.source_id])
        line("数据状态", "上游不可用，显示上次记录");
      line("最近观测", "");
      const reading = meta.lastElementChild;
      // 采样只更新当前读数，保留树的选择、滚动和打开的编辑框。
      updateSample = () => {
        const p = data.latest[selected];
        reading.textContent = p
          ? (p.value ?? "—") + " " + signal.unit + " · " + p.quality
          : "尚未采集";
      };
      updateSample();
      if (signal.source_id === "manual" && signal.value_type !== "waveform")
        actions.append(
          button(
            "录入数据",
            () => {
              dialog(
                "录入" + n.name,
                [
                  [
                    "value",
                    "观测值",
                    signal.value_type === "boolean"
                      ? { true: "真", false: "假" }
                      : null,
                  ],
                  [
                    "quality",
                    "质量",
                    { good: "正常", bad: "异常", stale: "过期" },
                  ],
                ],
                async (fields) => {
                  let value = fields.value;
                  if (signal.value_type === "number") {
                    if (!value.trim() || !Number.isFinite(Number(value)))
                      throw Error("请输入有效数值");
                    value = Number(value);
                  }
                  if (signal.value_type === "boolean") value = value === "true";
                  const sample = await request(url(n) + "/property", "POST", {
                    value,
                    quality: fields.quality,
                  });
                  // 断线时仍显示本次已接收的手工读数，避免用旧响应覆盖更新的推送。
                  if (!data.latest[n.node_id] || sample.collected_at >= data.latest[n.node_id].collected_at) {
                    data.latest[n.node_id] = sample;
                    updateSample?.();
                  }
                },
              );
            },
            "primary",
          ),
        );
    }
    actions.append(
        button(
          "删除",
          async () => {
            const preview = await request(url(n) + "/delete-preview");
            dialog(
              "删除 " + n.name + " 及其子树",
              [],
              async () => {
                await request(
                  url(n) + "?revision=" + preview.structure_revision,
                  "DELETE",
                );
                selected = n.parent_id;
                await refresh();
              },
              "确认删除",
            );
            $("fields").append(
              el(
                "p",
                "将删除 " + preview.ids.length + " 个节点，解除 " + preview.relations.length + " 条关系，保留历史数据。",
                "danger",
              ),
              el(
                "p",
                preview.ids
                  .slice(0, 10)
                  .map((id) => nodes.get(id)?.name || id)
                  .join("、") + (preview.ids.length > 10 ? "…" : ""),
              ),
            );
          },
          "danger",
        ),
      );
    detail.append(el("h2", n.name), meta, actions);
    renderLinks(detail,n,nodes,data,dialog,refresh,id => {
      selected = id;
      for (let k = id; k; k = nodes.get(k).parent_id) folded.delete(k);
      draw();
      tree.querySelector(".chosen")?.scrollIntoView({block:"nearest"});
    });
    if (Object.hasOwn(data.signals, selected) && signal.value_type !== "waveform")
      renderRules(detail, n, signal, Object.values(data.rules), refresh, dialog);
  }
  draw();
  const current = tree.querySelector(".chosen");
  if (current && current.offsetTop - tree.offsetTop > tree.clientHeight)
    tree.scrollTop = current.offsetTop - tree.offsetTop - 50;
  return (event) => {
    if (Object.hasOwn(event.samples, selected)) updateSample?.();
  };
}
