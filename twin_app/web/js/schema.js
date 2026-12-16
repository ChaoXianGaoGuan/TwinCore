import { $, el, button, panel, notify, request } from "./api.js";

const caps = {
  connection_status: "连接状态",
  timeseries_signal: "时序数据",
  run_operation: "操作任务",
};
// 只在离开未保存草稿时提示，普通采集推送不打断编辑。
let hasChanges = () => false;
// 有未保存的修改时询问用户是否放弃，返回能否离开编辑页。
export function leaveSchema() {
  return !hasChanges() || window.confirm("放弃尚未保存的模板修改？");
}
// 创建模板草稿并绑定校验、保存和重新加载操作。
export function editSchema(template, refresh) {
  // 草稿只存在于当前视图中，后台采样刷新不能覆盖输入。
  const draft = structuredClone(template);
  hasChanges = () => JSON.stringify(template) !== JSON.stringify(draft);
  const body = el("div", undefined, "body");
  panel("层级顺序与能力", true).append(body);
  // 将文本框绑定到草稿的指定字段，输入时同步更新草稿。
  function input(obj, key, label) {
    const field = el("input");
    field.placeholder = label;
    field.setAttribute("aria-label", label);
    field.value = obj[key];
    field.oninput = () => (obj[key] = field.value);
    return field;
  }
  // 按草稿顺序重建层级编辑行和能力选项。
  function draw() {
    body.replaceChildren(
      el("label", "模板名称"),
      input(draft, "name", "模板名称"),
      el(
        "p",
        "从根层级向下排列。左侧为显示名称，右侧为唯一标识（英文字母开头，可含数字、横线和下划线）。",
        "muted",
      ),
    );
    draft.levels.forEach((level, i) => {
      const row = el("div", undefined, "rule");
      const ops = el("div", undefined, "row");
      for (const [label, target] of [
        ["↑", i - 1],
        ["↓", i + 1],
      ]) {
        const move = button(label, () => {
          draft.levels.splice(i, 1);
          draft.levels.splice(target, 0, level);
          draw();
        });
        move.disabled = !draft.levels[target];
        ops.append(move);
      }
      const remove = button(
        "移除",
        () => {
          draft.levels.splice(i, 1);
          draw();
        },
        "danger",
      );
      remove.disabled = draft.levels.length === 1;
      ops.append(remove);
      const options = el("div", undefined, "row");
      for (const [cap, text] of Object.entries(caps)) {
        const check = el("input");
        check.type = "checkbox";
        check.checked = level.capabilities.includes(cap);
        check.onchange = () =>
          (level.capabilities = check.checked
            ? [...level.capabilities, cap]
            : level.capabilities.filter((v) => v !== cap));
        const label = el("label");
        label.append(check, text);
        options.append(label);
      }
      row.append(
        el("b", String(i + 1).padStart(2, "0")),
        input(level, "name", "层级名称"),
        input(level, "type_id", "层级标识"),
        ops,
        options,
      );
      body.append(row);
    });
    body.append(
      button("＋ 添加层级", () => {
        draft.levels.push({ name: "", type_id: "", capabilities: [] });
        draw();
      }),
    );
  }
  // 在保存前向后端检查模板冲突，有冲突时中止操作并显示原因。
  async function validate() {
    const { conflicts } = await request("schema/validate", "POST", draft);
    if (conflicts.length) throw Error(conflicts.join("；"));
  }
  $("actions").append(
    button("重新加载", () => leaveSchema() && refresh(true)),
    button("校验", async () => {
      await validate();
      notify("结构校验通过");
    }),
    button(
      "保存模板",
      async () => {
        await validate();
        await request("schema", "PUT", draft);
        await refresh(true);
        notify("已保存层级模板");
      },
      "primary",
    ),
  );
  draw();
}
