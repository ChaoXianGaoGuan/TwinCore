const state = { channels: [], status: null };
const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "Content-Type": "application/json", ...(options.headers || {}) } });
  let data;
  try { data = await response.json(); } catch { data = {}; }
  if (!response.ok) throw new Error(data.error?.message || data.detail || "请求失败");
  return data;
}
function notice(message = "", error = false) { $("notice").textContent = message; $("notice").className = error ? "error" : ""; }
function escapeHtml(value) { return String(value ?? "").replace(/[&<>'"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[c]); }
function option(value, label, selected) { return `<option value="${value}" ${String(value) === String(selected) ? "selected" : ""}>${label}</option>`; }
function field(label, name, value, extra = "") { return `<label class="param">${label}<input type="number" data-field="${name}" value="${value}" ${extra}></label>`; }

function modeCell(c) {
  const choices = c.dataType === "number"
    ? [["constant", "恒定"], ["random", "随机"], ["sine", "正弦"]]
    : c.dataType === "boolean"
      ? [["constant", "恒定"], ["toggle", "翻转"], ["random", "随机"]]
      : [["flat", "平线"], ["noise", "噪声"], ["sine", "正弦"], ["pulse", "脉冲"]];
  return `<select data-field="mode">${choices.map(([v, l]) => option(v, l, c.mode)).join("")}</select>`;
}
function params(c) {
  if (c.dataType === "number") return [field("中心", "center", c.center, 'step="any"'), field("幅度", "amplitude", c.amplitude, 'min="0" step="any"'), field("周期秒", "periodSec", c.periodSec, 'min="0.01" step="any"')];
  if (c.dataType === "boolean") return [
    `<label class="param">值<select data-field="booleanValue">${option("true", "真", c.booleanValue)}${option("false", "假", c.booleanValue)}</select></label>`,
    field("真概率", "trueProbability", c.trueProbability, 'min="0" max="1" step="0.05"'), field("翻转秒", "periodSec", c.periodSec, 'min="0.01" step="any"')];
  return [field("中心", "center", c.center, 'step="any"') + field("幅度", "amplitude", c.amplitude, 'min="0" step="any"'), field("周期点", "periodSamples", c.periodSamples, 'min="2" max="32768" step="1"'), field("采样点", "sampleCount", c.sampleCount, 'min="16" max="32768" step="1"')];
}
function filtered() {
  const moduleId = $("module-filter").value, deviceId = $("device-filter").value, type = $("type-filter").value, text = $("search").value.trim().toLowerCase();
  return state.channels.filter((c) => (!moduleId || c.moduleId === moduleId) && (!deviceId || c.deviceId === deviceId) && (!type || c.dataType === type) && (!text || `${c.name} ${c.pointId} ${c.deviceName}`.toLowerCase().includes(text)));
}
function render() {
  const rows = filtered();
  $("visible-count").textContent = `显示 ${rows.length} / ${state.channels.length}`;
  $("channels").innerHTML = rows.map((c) => {
    const p = params(c), latest = c.lastValue == null ? "—" : typeof c.lastValue === "number" ? c.lastValue.toFixed(4) : String(c.lastValue);
    return `<tr data-id="${escapeHtml(c.pointId)}"><td><span class="state ${c.running ? "running" : ""}"></span>${c.running ? "运行" : "停止"}</td>
      <td><input type="checkbox" data-field="participatesInAll" ${c.participatesInAll ? "checked" : ""} aria-label="参与全部启动"></td>
      <td class="point-name"><strong>${escapeHtml(c.name)} <span class="muted">${escapeHtml(c.unit)}</span></strong><small>${escapeHtml(c.moduleName)} · ${escapeHtml(c.deviceName)} · ${escapeHtml(c.pointId)}</small></td>
      <td>${modeCell(c)}</td><td>${p[0]}</td><td>${p[1]}</td><td>${p[2]}</td><td class="latest">${escapeHtml(latest)}<small>${c.emitCount} 次</small></td>
      <td><button class="run-button ${c.running ? "active" : ""}" data-action="toggle">${c.running ? "停止" : "启动"}</button></td></tr>`;
  }).join("");
}
function setFilters() {
  const modules = [...new Map(state.channels.map((c) => [c.moduleId, c.moduleName])).entries()], current = $("module-filter").value;
  $("module-filter").innerHTML = `<option value="">全部模块</option>${modules.map(([id, name]) => `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`).join("")}`;
  $("module-filter").value = modules.some(([id]) => id === current) ? current : "";
  updateDevices();
}
function updateDevices() {
  const moduleId = $("module-filter").value, current = $("device-filter").value;
  const devices = [...new Map(state.channels.filter((c) => !moduleId || c.moduleId === moduleId).map((c) => [c.deviceId, c.deviceName])).entries()];
  $("device-filter").innerHTML = `<option value="">全部设备</option>${devices.map(([id, name]) => `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`).join("")}`;
  $("device-filter").value = devices.some(([id]) => id === current) ? current : "";
  render();
}
function renderStatus() {
  const s = state.status, labels = { archive: "仓库归档", synced: "真实目录副本", "synced-cache": "目录副本缓存" };
  $("service-state").textContent = s?.ok ? "正常" : "异常"; $("channel-count").textContent = s?.channelCount ?? "—"; $("running-count").textContent = s?.runningCount ?? "—";
  $("catalog-source").textContent = labels[s?.catalog.source] || s?.catalog.source || "—";
  $("catalog-detail").textContent = s?.catalog.error || (s?.catalog.sourceUrl ? `来源：${s.catalog.sourceUrl}` : "默认使用仓库归档目录。");
}
async function reload(resetFilters = false) {
  const [status, channels] = await Promise.all([api("/api/console/status"), api("/api/console/channels")]);
  state.status = status; state.channels = channels; renderStatus(); resetFilters ? setFilters() : render();
}
async function mutate(path, options, message) {
  try { notice("处理中…"); await api(path, options); await reload(); notice(message); }
  catch (e) { notice(e.message, true); }
}

$("channels").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-action=toggle]"); if (!button) return;
  const id = button.closest("tr").dataset.id, channel = state.channels.find((c) => c.pointId === id);
  await mutate(`/api/console/channels/${encodeURIComponent(id)}/${channel.running ? "stop" : "start"}`, { method: "POST" }, channel.running ? "测点已停止" : "测点已启动");
});
$("channels").addEventListener("change", async (event) => {
  const input = event.target.closest("[data-field]"); if (!input) return;
  const id = input.closest("tr").dataset.id, fieldName = input.dataset.field;
  let value = input.type === "checkbox" ? input.checked : input.value;
  if (fieldName === "booleanValue") value = value === "true"; else if (input.type === "number") value = Number(value);
  await mutate(`/api/console/channels/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ [fieldName]: value }) }, "配置已保存");
});
$("start-all").addEventListener("click", () => mutate("/api/console/start-all", { method: "POST" }, "已启动参与全局控制的测点"));
$("stop-all").addEventListener("click", () => mutate("/api/console/stop-all", { method: "POST" }, "已停止全部测点"));
$("reset-catalog").addEventListener("click", async () => { await mutate("/api/console/catalog/reset", { method: "POST" }, "已恢复仓库归档目录"); await reload(true); });
$("sync-form").addEventListener("submit", async (event) => { event.preventDefault(); await mutate("/api/console/catalog/sync", { method: "POST", body: JSON.stringify({ baseUrl: $("sync-url").value }) }, "目录副本已更新（未控制真实设备）"); await reload(true); });
$("module-filter").addEventListener("change", updateDevices);
for (const id of ["device-filter", "type-filter", "search"]) $(id).addEventListener("input", render);
reload(true).catch((e) => notice(e.message, true));
setInterval(() => {
  if (document.activeElement?.matches("input:not([readonly]), select")) return;
  reload().catch(() => {});
}, 2000);
