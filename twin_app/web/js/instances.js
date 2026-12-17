import { $, el, button, request } from "./api.js";

const verification = {unverified:"待验证", observed:"已观测", confirmed:"已确认"};
const signalTypes = {number:"数值", boolean:"布尔", string:"文本"};
const modes = {all:"全部保存", disabled:"不保存历史（仍留存告警快照）",
  interval:"按最小间隔保存", on_change:"值或质量变化时保存"};

// 详情和监控使用同一份保存策略说明。
export function historyLabel(policy) {
  return policy.mode === "interval" ? "最小间隔 " + policy.interval_seconds + " 秒" : modes[policy.mode];
}

const toggle = {no:"不启用", yes:"启用"};
const options = items => Object.fromEntries(items.map(n => [n.node_id, n.name + " · " + n.node_id]));

// 仅显示当前父节点允许的类型。
export function available(entityTypes, parent) {
  return entityTypes.filter(t => (!parent?.allowed_children || parent.allowed_children.includes(t.type_id)));
}

// 从模板生成输入框，空值用缺少键表示，保留 false 和 0。
function propertyFields(type, values) {
  return type.properties.map(p => {
    let choices;
    if (p.value_type === "boolean") choices = { "":"未填写", true:"是", false:"否" };
    if (p.value_type === "enum") choices = Object.fromEntries([["","未填写"], ...p.choices.map(v => [v,v])]);
    return ["prop_" + p.property_id, p.name + (p.unit ? " (" + p.unit + ")" : "") + (p.required ? " *" : ""),
      choices, values[p.property_id] ?? "", !p.required, p.value_type];
  });
}

// 仅序列化已填写字段，避免把空数值转为 0。
function readProperties(type, fields) {
  const values = {};
  for (const p of type.properties) {
    const raw = fields["prop_" + p.property_id];
    if (raw === "") continue;
    values[p.property_id] = p.value_type === "number" ? Number(raw) :
      p.value_type === "boolean" ? raw === "true" : raw;
  }
  return values;
}

// 创建或编辑节点。切换新节点类型时重建属性与可选能力输入框。
export function editInstance(data, parent, node, dialog, done) {
  const entityTypes = data.template.entity_types;
  const byType = new Map(entityTypes.map(t => [t.type_id,t]));
  const key = node?.node_id;
  const parentNode = data.nodes.find(n => n.node_id === parent);
  const allowed = available(entityTypes, byType.get(parentNode?.type_id));
  let type = node ? byType.get(node.type_id) : allowed[0];
  const fields = [];
  if (!node) fields.push(["type_id","实体类型",Object.fromEntries(allowed.map(t => [t.type_id,t.name]))]);
  fields.push(["name","名称",null,node?.name ?? ""]);
  if (!node) fields.push(["node_id","标识（可选，留空自动生成）"]);
  if (node) {
    const targets = data.nodes.filter(n => {
      const children = byType.get(n.type_id).allowed_children;
      return n.node_id !== key && (!children || children.includes(type.type_id));
    });
    fields.push(["parent_id","所属节点",{"":"根节点", ...options(targets)},parent ?? "",true]);
  }
  const hadSignal = !!node && Object.hasOwn(data.signals,key);
  const hadConnection = !!node && Object.hasOwn(data.connections,key);
  dialog(node ? "编辑 " + node.name : "添加实例", fields, async form => {
    const body = {properties:readProperties(type, form)};
    body.name = form.name;
    body.parent_id = node ? form.parent_id || null : parent;
    if (form.connection) body.connection = form.connection === "yes";
    if (!hadSignal && form.value_type) {
      const config = {value_type:form.value_type, unit:form.unit};
      if (node) body.signal = config;
      else Object.assign(body, config);
    } else if (hadSignal && form.value_type === "") body.signal = false;
    if (form.source_id && form.value_type !== "") body.source_id = form.source_id;
    if (form.history_mode) {
      body.history = {mode:form.history_mode};
      if (form.history_mode === "interval") {
        const seconds = Number(form.interval_seconds);
        if (!(seconds > 0)) throw Error("最小保存间隔必须大于 0 秒");
        body.history.interval_seconds = seconds;
      }
    }
    if (!node) Object.assign(body, {node_id:form.node_id || null, type_id:type.type_id});
    const result = await request(node ? "nodes/" + encodeURIComponent(key) : "nodes",
      node ? "PATCH" : "POST", body);
    await done(result);
  });
  const extra = el("div");
  $("fields").append(extra);
  // 仅重绘变化部分，保留已输入的名称和自定义标识。
  function draw() {
    const config = type.capabilities;
    const rows = propertyFields(type, data.property_values[key] ?? {});
    if (config.connection_status === "optional")
      rows.push(["connection","连接状态能力",toggle,hadConnection ? "yes" : "no"]);
    if (config.timeseries_signal !== "disabled") {
      rows.push(["source_id","采样来源 ID（手工录入填 manual）",null,hadSignal ? data.signals[key].source_id : "manual"]);
      const optional = config.timeseries_signal === "optional";
      if (!hadSignal || optional) {
        const formats = hadSignal ? {keep:"保留现有测点"} : signalTypes;
        rows.push(["value_type","时序数据",optional ? {"":"不启用", ...formats} : formats,
          hadSignal ? "keep" : optional ? "" : "number",optional]);
        if (!hadSignal) rows.push(["unit","测点单位（可选）", null, "",true]);
      }
      const history = hadSignal ? data.signals[key].history : {mode:"all"};
      rows.push(["history_mode","历史数据保存",modes,history.mode],
        ["interval_seconds","最小保存间隔（秒）",null,history.interval_seconds ?? 10,false,"number"]);
    }
    extra.replaceChildren();
    appendFields(extra, rows);
    const form = $("editor").elements;
    if (form.history_mode) {
      // 未启用的控件同时退出表单校验与提交，避免残留间隔误传。
      const update = () => {
        const enabled = form.value_type?.value !== "";
        for (const field of [form.unit, form.source_id, form.history_mode, form.interval_seconds]) {
          if (!field) continue;
          field.disabled = !enabled || (field === form.interval_seconds && form.history_mode.value !== "interval");
          field.parentElement.hidden = field.disabled;
        }
      };
      if (form.value_type) form.value_type.onchange = update;
      form.history_mode.onchange = update;
      update();
    }
  }
  if (!node) $("editor").elements.type_id.onchange = event => {
    type = byType.get(event.target.value);
    draw();
  };
  draw();
}

// 共用表单控件，所有外部名称均写入文本或 option。
export function appendFields(box, fields) {
  for (const [name, label, choices, initial, optional, format] of fields) {
    const wrapper = el("label", label);
    const input = el(choices ? "select" : "input");
    input.name = name;
    input.required = !optional && !["unit","node_id"].includes(name);
    if (choices) {
      for (const [value,text] of Object.entries(choices)) input.add(new Option(text, value));
    } else if (["date","number"].includes(format)) {
      input.type = format;
      if (format === "number") input.step = "any";
    }
    if (initial !== undefined) input.value = initial;
    wrapper.append(input);
    box.append(wrapper);
  }
}

// 在关系编辑器过滤两端类型，服务端仍会重新校验。
function accepts(r, a, b) {
  const match = (x,y) => (!r.source_types.length || r.source_types.includes(x)) &&
    (!r.target_types.length || r.target_types.includes(y));
  return match(a,b) || (!r.directed && match(b,a));
}

// 查看、创建与修改关系。反向入口编辑时保留原有方向。
export function renderLinks(detail, node, nodes, data, dialog, refresh, jump) {
  const types = data.template.relation_types;
  const key = node.node_id;
  function edit(edge) {
    const source = edge?.source_id ?? key;
    const start = nodes.get(source);
    const targets = r => data.nodes.filter(n => accepts(r,start.type_id,n.type_id));
    const allowed = types.filter(r => targets(r).length);
    if (!allowed.length) throw Error("暂无可用关系，请先配置关系类型和匹配的端点");
    const kind = allowed.find(r => r.relation_type_id === edge?.relation_type_id) ?? allowed[0];
    dialog("关系起点 · " + start.name, [
      ["relation_type_id","关系类型",Object.fromEntries(allowed.map(t => [t.relation_type_id,t.name])),kind.relation_type_id],
      ["target_id","关联节点",options(targets(kind)),edge?.target_id],
      ["verification","确认状态",verification,edge?.verification ?? "unverified"],
      ["evidence","来源或依据（可选）",null,edge?.evidence ?? "",true],
    ], async values => {
      const relation_id = edge?.relation_id ?? "r" + crypto.randomUUID();
      await request("relations/" + relation_id,"PUT",{...values, source_id:source, relation_id});
      await refresh();
    });
    const form = $("editor").elements;
    form.relation_type_id.onchange = () => {
      const selected = allowed.find(r => r.relation_type_id === form.relation_type_id.value);
      form.target_id.replaceChildren(...Object.entries(options(targets(selected))).map(([k,v]) => new Option(v,k)));
    };
  }
  const head = el("div",undefined,"row link-head");
  head.append(el("h2","器件与测点关系"),button("＋ 添加关系", () => edit()));
  detail.append(head);
  if (!types.length) detail.append(el("small","先在结构模板中添加关系类型。"));
  for (const edge of Object.values(data.relations)) {
    if (![edge.source_id,edge.target_id].includes(key)) continue;
    const forward = edge.source_id === key;
    const t = types.find(r => r.relation_type_id === edge.relation_type_id);
    const other = nodes.get(forward ? edge.target_id : edge.source_id);
    const row = el("div",undefined,"row edge");
    const label = !t.directed ? "↔ " + t.name : forward ? "→ " + t.name : "← " + (t.inverse_name || t.name);
    row.append(el("strong",label),button(other.name,() => jump(other.node_id)),
      el("small",[verification[edge.verification],edge.evidence].filter(Boolean).join(" · ")),
      button("编辑",() => edit(edge)),button("解除",async () => {
        if (!confirm("解除与「" + other.name + "」的关系？两个节点都会保留。")) return;
        await request("relations/" + edge.relation_id,"DELETE");
        await refresh();
      },"danger"));
    detail.append(row);
  }
}
