import { $, el } from "./api.js";

const labels = {
  history: "历史存储",
  alerts: "告警引擎",
  disk_alerts: "磁盘告警",
  upstream_alerts: "采集告警",
  websocket: "推送调度",
};
const levels = {
  normal: "正常", notice: "空间提醒", warning: "空间不足",
  critical: "空间严重不足", memory: "内存库", unknown: "无法读取",
};
// 将服务端的 Unix 秒转换为本地时间，尚无记录时显示占位符。
const time = (v) => v ? new Date(v * 1000).toLocaleString() : "—";
// 根据容量大小选择 GiB 或 MiB，保留两位小数。
function size(bytes) {
  const gib = bytes / 1024 ** 3;
  return gib >= 1 ? gib.toFixed(2) + " GiB" : (gib * 1024).toFixed(2) + " MiB";
}

// 更新磁盘用量、订阅者状态和故障提示，恢复后保留累计失败次数。
export function renderHealth({ storage, subscribers }, enabled, error) {
  const warnings = [];
  const disk = $("disk");
  const free = storage.free_bytes == null ? "" : "剩余 " + size(storage.free_bytes);
  if (storage.level === "unknown")
    warnings.push("无法检查数据库所在分区，请手动检查磁盘空间。");
  else if (["notice", "warning", "critical"].includes(storage.level))
    warnings.push("磁盘" + levels[storage.level] + "，" + free + "。请释放空间，写入失败可能造成历史或告警缺失。");
  disk.replaceChildren(el("strong", "数据库所在分区 · " + levels[storage.level]));
  if (free && storage.total_bytes) {
    const bar = el("meter");
    bar.max = storage.total_bytes;
    bar.value = storage.total_bytes - storage.free_bytes;
    bar.setAttribute("aria-label", "所在分区已用空间");
    disk.append(bar, el("span", free + " / 共 " + size(storage.total_bytes) +
      " · 数据库 " + size(storage.database_bytes)));
  }
  disk.append(el("small", "检查时间 " + time(storage.checked_at)));
  const rows = $("subscribers");
  rows.replaceChildren();
  let failed = 0, past = 0;
  for (const [key, s] of Object.entries(subscribers)) {
    const title = Object.hasOwn(labels, key) ? labels[key] : key;
    const row = el("tr");
    const text = s.healthy === null ? "待接收" : s.healthy ? "正常" : "故障";
    if (s.healthy === false) {
      failed++;
      const impact = key === "history" ? "部分实时值未保存到历史。" :
        key === "alerts" ? "部分采样未完成告警处理。" : "请检查订阅者状态。";
      warnings.push(title + "故障，" + impact);
    }
    past += s.failure_count;
    row.append(
      el("td", title),
      el("td", text, s.healthy === false ? "danger" : ""),
      el("td", time(s.last_success)),
      el("td", s.failure_count),
      el("td", s.failed_samples),
      el("td", s.last_failure ? time(s.last_failure) + " · " + s.last_error : "—"),
    );
    rows.append(row);
  }
  const attention = warnings.length > 0 || Boolean(error);
  $("status").classList.toggle("attention", attention);
  const mode = enabled ? "酷原采集" : "本地建模";
  $("status").textContent = mode + (attention ? " · 异常" : " · 正常");
  const summary = $("health-label");
  summary.textContent = [
    "系统健康", free || levels[storage.level],
    failed ? failed + " 个订阅者故障" : "订阅者 " + rows.children.length + " 个",
    past ? "本次运行累计失败 " + past + " 次" : "",
  ].filter(Boolean).join(" · ");
  $("health").classList.toggle("attention", warnings.length > 0);
  $("health-warning").textContent = warnings.join(" ");
  $("health-warning").hidden = !warnings.length;
}


// 诊断信息按需展开，异常提示在面板收起时仍可见。
$("status").onclick = () => {
  $("health").hidden = !$("health").hidden;
  $("status").setAttribute("aria-expanded", String(!$("health").hidden));
};
