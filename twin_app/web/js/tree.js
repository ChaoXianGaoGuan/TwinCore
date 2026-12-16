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
  for (const [name, label, options, initial] of fields) {
    const box = el("label", label);
    const input = el(options ? "select" : "input");
    input.name = name;
    input.required = !["unit", "node_id"].includes(name);
    if (options)
      for (const [value, text] of Object.entries(options))
        input.add(new Option(text, value));
    if (initial !== undefined) input.value = initial;
    box.append(input);
    $("fields").append(box);
  }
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
  const levels = data.template.levels;
  const nodes = new Map(data.nodes.map((n) => [n.node_id, n]));
  const children = new Map();
  for (const n of data.nodes) {
    if (!children.has(n.parent_id)) children.set(n.parent_id, []);
    children.get(n.parent_id).push(n);
  }
  // 按目标层级的能力准备创建表单，保存后选中新节点。
  function add(parent, level) {
    const fields = [
      ["name", "名称"],
      ["node_id", "标识（可选，留空自动生成）"],
    ];
    if (level.capabilities.includes("timeseries_signal"))
      fields.push(
        [
          "value_type",
          "数据类型",
          { number: "数值", boolean: "布尔", string: "文本" },
        ],
        ["unit", "单位（可选）"],
      );
    dialog("添加" + level.name, fields, async (values) => {
      const node = await request("nodes", "POST", {
        ...values,
        node_id: values.node_id || null,
        type_id: level.type_id,
        parent_id: parent,
      });
      selected = node.node_id;
      folded.delete(parent);
      await refresh();
    });
  }
  $("actions").append(
    button("＋ 添加" + levels[0].name, () => add(null, levels[0]), "primary"),
  );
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
        el("strong", "从第一个" + levels[0].name + "开始"),
        el("p", "先检查结构模板，再按层级添加子节点。"),
        button(
          "＋ 添加" + levels[0].name,
          () => add(null, levels[0]),
          "primary",
        ),
      );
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
        el("small", levels[depth].name),
      );
      tree.append(row);
      if (!folded.has(id))
        for (let j = sub.length - 1; j >= 0; j--)
          stack.push([sub[j], depth + 1]);
    }
    const n = nodes.get(selected);
    const index = levels.findIndex((l) => l.type_id === n.type_id);
    const next = levels[index + 1],
      manual = !Object.hasOwn(data.bindings, selected),
      missing = data.missing.includes(selected),
      signal = data.signals[selected];
    const meta = el("dl");
    // 为节点详情添加一对字段名和显示值。
    function line(k, v) {
      meta.append(el("dt", k), el("dd", v));
    }
    line("层级", levels[index].name);
    line("标识", n.node_id);
    line("父节点", nodes.get(n.parent_id)?.name || "根节点");
    line("来源", manual ? "手工创建" : "酷原同步");
    if (missing) line("目录状态", "目录缺失");
    if (Object.hasOwn(data.connections, selected)) {
      const { online } = data.connections[selected];
      line("连接状态", online === null ? "未知" : online ? "在线" : "离线");
    }
    const actions = el("div", undefined, "row");
    if (next)
      actions.append(
        button("＋ 添加" + next.name, () => add(selected, next), "primary"),
      );
    if (levels[index].capabilities.includes("timeseries_signal")) {

      line("数据类型", types[signal.value_type]);
      if (missing || (!manual && (data.error || !data.enabled)))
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
      if (manual)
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
    if (manual)
      actions.append(
        button("重命名", () =>
          dialog("重命名", [["name", "名称", null, n.name]], async (fields) => {
            await request(url(n), "PATCH", fields);
            await refresh();
          }),
        ),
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
                "将删除 " + preview.ids.length + " 个节点，保留历史数据。",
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
