import { el, button, request } from "./api.js";

const equality = { eq: "等于", ne: "不等于" };
export const operators = {
  gt: "大于", gte: "大于等于", lt: "小于", lte: "小于等于", ...equality,
};

// 在测点详情中列出关联规则，提供新增、编辑和删除入口。
export function renderRules(detail, node, signal, rules, refresh, dialog) {
  const number = signal.value_type === "number";
  const boolean = signal.value_type === "boolean";
  // 根据测点类型设置可选条件，将输入的阈值转换为对应类型后保存。
  function edit(rule) {
    dialog(
      rule ? "编辑告警规则" : "新增告警规则",
      [
        ["name", "名称", null, rule?.name],
        ["operator", "条件", number ? operators : equality, rule?.operator],
        ["threshold", "阈值", boolean ? { true: "真", false: "假" } : null,
          rule?.threshold],
        ["enabled", "状态", { true: "启用", false: "停用" }, rule?.enabled],
      ],
      async (fields) => {
        let threshold = fields.threshold;
        if (number) {
          if (!threshold.trim() || !Number.isFinite(Number(threshold)))
            throw Error("请输入有效数值");
          threshold = Number(threshold);
        }
        if (boolean) threshold = threshold === "true";
        const id = rule?.rule_id ?? "r" + crypto.randomUUID().replaceAll("-", "");
        await request("rules/" + id, "PUT", {
          ...fields, rule_id: id, node_id: node.node_id,
          threshold, enabled: fields.enabled === "true",
        });
        await refresh();
      },
    );
  }

  const header = el("div", undefined, "row");
  header.append(el("h3", "告警规则"), button("＋ 新增规则", () => edit()));
  detail.append(header);
  for (const rule of rules) {
    if (rule.node_id !== node.node_id) continue;
    const row = el("div", undefined, "row");
    row.append(
      el("span", (rule.enabled ? "" : "已停用 · ") + rule.name + " · " +
        operators[rule.operator] + " " + rule.threshold),
      button("编辑", () => edit(rule)),
      button("删除", () => dialog(
        "删除规则「" + rule.name + "」？", [], async () => {
          await request("rules/" + rule.rule_id, "DELETE");
          await refresh();
        }, "确认删除",
      ), "danger"),
    );
    detail.append(row);
  }
}
