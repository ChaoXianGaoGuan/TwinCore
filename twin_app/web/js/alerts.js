import { operators } from "./rules.js";
import { el, panel, button, request } from "./api.js";

// 列出最近的告警及触发条件，用户确认后刷新记录。
export async function alerts(refresh) {
  const box = panel("最近 100 条告警", true);
  const rows = await request("alerts");
  if (!rows.length) {
    box.append(el("p", "暂无告警", "empty"));
    return;
  }
  const table = el("table");
  for (const item of rows) {
    const row = el("tr"),
      op = el("td");
    if (!item.acknowledged)
      op.append(
        button("确认", async () => {
          await request("alerts/" + item.id + "/ack", "POST");
          await refresh();
        }),
      );
    else op.textContent = "已确认";
    const detail = el("td", item.rule
      ? item.message + " · " + operators[item.rule.operator] + " " + item.rule.threshold
      : item.message);
    const sample = item.sample;
    if (sample) {
      detail.append(el("br"), el("small", "触发值 " + (sample.value ?? "—") + " · " + sample.quality
        + " · 采集于 " + new Date(sample.collected_at * 1000).toLocaleString()
        + (sample.source_at ? " · 源时间 " + sample.source_at : "")));
    }
    row.append(
      el("td", new Date(item.created * 1000).toLocaleString()),
      detail,
      el(
        "td",
        item.active ? "活动" : "已恢复",
        item.active ? "danger" : "muted",
      ),
      op,
    );
    table.append(row);
  }
  box.append(table);
}
