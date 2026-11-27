/* Console-only fault injection. No real device server is contacted. */
(() => {
  const $ = id => document.getElementById(id);
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const labels = {queued:'排队中',running:'运行中',succeeded:'成功',failed:'失败',blocked:'预检阻断',cancellation_requested:'等待取消确认',cancelled:'已取消',manual_recovery_required:'需要人工恢复'};
  let timer = null, loaded = false, inflight = false;
  $('prepare-840-demo').addEventListener('click', async event => {
    const button = event.currentTarget;
    button.disabled = true;
    $('prepare-840-notice').textContent = '正在准备840演示初始状态…';
    try {
      const result = await api('/api/console/demo/840/prepare', {method:'POST'});
      const config = result.taskConfig;
      $('prepare-840-notice').textContent = `已预处理${result.pointCount}个测点：三台设备电流归零，PreciLock未锁定。请等待Elementary采集初始数据，再执行840启动任务。` +
        (config.scenario !== 'success' || !config.dispatchEnabled || !config.observationAvailable ? ' 当前任务情形或开关不是正常演示配置，请检查下方设置。' : '');
      await reload();
    } catch(error) { $('prepare-840-notice').textContent = '预处理失败：' + error.message; }
    finally { button.disabled = false; }
  });
  async function refreshRows() {
    if (!$('task-console').open || inflight || document.hidden) return;
    inflight = true;
    try {
      const result = await api('/api/console/tasks');
      $('task-runs').innerHTML = result.items.slice(0,10).map(run => `<tr><td>${escape(run.displayName)}<small class="muted">${run.singleAction ? '单动作独立任务' : '一键计划'}</small></td><td>${escape(labels[run.status] || run.status)}</td><td>${run.progress.completed} / ${run.progress.total}</td><td>${escape(new Date(run.createdAt).toLocaleString())}</td></tr>`).join('') || '<tr><td colspan="4">暂无模拟任务。请从 Elementary 设备操作页发起。</td></tr>';
    } catch (error) { $('task-notice').textContent = error.message; }
    finally { inflight = false; }
  }
  async function load() {
    if (loaded) return;
    const auth = await api('/api/console/auth');
    const headers = {Authorization:'Bearer '+auth.taskReadToken};
    const [config, start, stop] = await Promise.all([api('/api/console/tasks/config'),api('/api/v2/operations/laser.840.start.v1/plan',{headers}),api('/api/v2/operations/laser.840.stop.v1/plan',{headers})]);
    $('task-scenario').value = config.scenario; $('task-duration').value = config.actionDurationSec;
    $('task-dispatch').checked = config.dispatchEnabled; $('task-observation').checked = config.observationAvailable;
    $('task-fail-action').innerHTML = [...start.data.actions,...stop.data.actions].map(action => `<option value="${escape(action.actionId)}">${escape(action.phaseName)} · ${escape(action.displayName)}</option>`).join('');
    $('task-fail-action').value = config.failActionId;
    $('task-notice').textContent = '更改后点击“应用任务情形”。配置仅用于模拟器本地测试。';
    loaded = true;
  }
  $('task-console').addEventListener('toggle', async () => {
    clearInterval(timer); timer = null;
    if (!$('task-console').open) return;
    try { await load(); await refreshRows(); if ($('task-console').open) timer = setInterval(refreshRows,2000); }
    catch(error) { $('task-notice').textContent = error.message; }
  });
  $('task-config-form').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button'); button.disabled = true;
    try {
      await api('/api/console/tasks/config',{method:'PATCH',body:JSON.stringify({scenario:$('task-scenario').value,actionDurationSec:Number($('task-duration').value),failActionId:$('task-fail-action').value,dispatchEnabled:$('task-dispatch').checked,observationAvailable:$('task-observation').checked})});
      $('task-notice').textContent = '已应用。新任务使用此情形；正在运行的任务只受观测在线开关影响。';
      await refreshRows();
    } catch(error) { $('task-notice').textContent = error.message; }
    finally { button.disabled = false; }
  });
  window.addEventListener('pagehide',()=>clearInterval(timer));
})();
