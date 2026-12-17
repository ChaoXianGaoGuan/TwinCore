import { $, el, button, panel, notify, request } from "./api.js";

const policies = {disabled:"禁用", optional:"可选", required:"必须"};
const caps = {timeseries_signal:"时序数据", connection_status:"连接状态"};
const formats = {text:"文本", number:"数值", boolean:"布尔", date:"日期", enum:"枚举"};
const uid = () => "t" + crypto.randomUUID();
let hasChanges = () => false;

// 保留未保存的模板草稿，直到用户明确离开。
export function leaveSchema() {
  return !hasChanges() || window.confirm("放弃尚未保存的模板修改？");
}

// 为输入和下拉框添加始终可见的标签。
function field(title, input) {
  const label = el("label", title);
  label.append(input);
  return label;
}

// 文本变更即时写回草稿，不触发网络保存。
function input(obj, key, title, changed) {
  const control = el("input");
  control.value = obj[key] ?? "";
  control.oninput = () => {
    obj[key] = control.value;
    changed?.(control.value);
  };
  return field(title, control);
}

// 切换格式时可按需重画相关字段。
function select(obj, key, title, options, changed) {
  const control = el("select");
  for (const [value, text] of Object.entries(options)) control.add(new Option(text, value));
  control.value = obj[key];
  control.onchange = () => {
    obj[key] = control.value;
    changed?.();
  };
  return field(title, control);
}

// 用复选框编辑布尔策略。
function check(title, value, changed) {
  const control = el("input");
  control.type = "checkbox";
  control.checked = value;
  control.onchange = () => changed(control.checked);
  const label = el("label");
  label.append(control, " " + title);
  return label;
}

// 类型列表和详情共用一份草稿，选中项以对象引用保持。
export function editSchema(template, refresh) {
  const draft = structuredClone(template);
  hasChanges = () => JSON.stringify(template) !== JSON.stringify(draft);
  const list = el("div", undefined, "body catalog");
  const body = el("div", undefined, "body model");
  panel("类型库").append(list);
  panel("模板编辑").append(body);
  let current = draft.entity_types[0] ?? draft.relation_types[0];

  // 新类型自动分配标识。复制时深拷贝并重新分配属性标识。
  function add(copy) {
    current = copy ? structuredClone(copy) : {
      name:"新实体类型", description:"", properties:[], allowed_children:null,
      capabilities:{timeseries_signal:"disabled", connection_status:"disabled"},
    };
    current.type_id = uid();
    if (copy) {
      current.name += " 副本";
      current.properties.forEach(p => p.property_id = uid());
      current.allowed_children = current.allowed_children?.map(id =>
        id === copy.type_id ? current.type_id : id) ?? null;
    }
    draft.entity_types.push(current);
    draw();
  }

  // 关系两端不勾选表示不限，子类型只有显式开启限制后才筛选。
  function restrictions(key, title, children = false) {
    const section = el("section");
    const ids = current[key];
    if (children) {
      section.append(check("限制子类型", ids !== null, enabled => {
        current[key] = enabled ? [] : null;
        draw();
      }));
      if (ids === null) return section;
    }
    section.append(el("small", title));
    const row = el("div", undefined, "row");
    for (const t of draft.entity_types) {
      row.append(check(t.name, ids.includes(t.type_id), on => {
        if (on) ids.push(t.type_id);
        else ids.splice(ids.indexOf(t.type_id), 1);
      }));
    }
    section.append(row);
    return section;
  }

  // 每项属性都归属当前模板，改名和排序均不替换标识。
  function properties(items) {
    body.append(el("h3", "静态属性"));
    items.forEach((p, i) => {
      const row = el("section", undefined, "property");
      row.append(input(p,"name","属性名称"), select(p,"value_type","格式",formats, () => {
        p.unit = "";
        p.choices = [];
        draw();
      }));
      if (p.value_type === "number") row.append(input(p,"unit","单位"));
      if (p.value_type === "enum") {
        row.append(input({options:p.choices.join("，")}, "options", "选项（逗号分隔）",
          raw => p.choices = raw.split(/[,，]/).map(v => v.trim())));
      }
      const ops = el("div", undefined, "row");
      ops.append(check("必填", p.required, v => p.required = v));
      if (i) ops.append(button("上移", () => {
        items.splice(i - 1, 0, ...items.splice(i, 1));
        draw();
      }));
      ops.append(button("移除属性", () => { items.splice(i, 1); draw(); }, "danger"));
      row.append(ops);
      body.append(row);
    });
    body.append(button("＋ 添加属性", () => {
      items.push({property_id:uid(), name:"", value_type:"text", unit:"", required:false, choices:[]});
      draw();
    }));
  }

  // 名称同步到左侧列表，关系两端使用稳定 ID。
  function draw() {
    list.replaceChildren(input(draft,"name","模型名称"));
    let active;
    for (const [title, items] of [["实体类型",draft.entity_types],["关系类型",draft.relation_types]]) {
      list.append(el("h3", title + " · " + items.length));
      for (const item of items) {
        const entry = button(item.name || "未命名", () => { current = item; draw(); });
        if (current === item) {
          entry.className = "primary";
          active = entry;
        }
        list.append(entry);
      }
      list.append(button("＋ 添加" + title, () => {
        if (items === draft.entity_types) return add();
        current = {relation_type_id:uid(), name:"新关系类型", inverse_name:"",
          directed:true, source_types:[], target_types:[]};
        items.push(current);
        draw();
      }));
    }
    if (!current) {
      body.replaceChildren(el("h2","空白模型"),el("p","从左侧创建第一个实体类型，或使用外部脚本导入模型。","muted"));
      return;
    }
    const entity = !!current.type_id;
    const group = entity ? draft.entity_types : draft.relation_types;
    const tools = el("div", undefined, "row");
    if (entity) tools.append(button("复制实体类型", () => add(current)));
    const remove = button("移除类型", () => {
      // 引用不能跟随删除自动清空，否则端点白名单会变为不限。
      if (entity) {
        const refs = [...draft.entity_types.filter(t => t !== current && t.allowed_children?.includes(current.type_id)),
          ...draft.relation_types.filter(t => [...t.source_types,...t.target_types].includes(current.type_id))];
        if (refs.length) throw Error("请先移除以下类型中的引用 · " + refs.map(t => t.name).join("、"));
      }
      group.splice(group.indexOf(current), 1);
      current = draft.entity_types[0] ?? draft.relation_types[0];
      draw();
    }, "danger");
    tools.append(remove);
    body.replaceChildren(tools, input(current,"name","类型名称", v => active.textContent = v || "未命名"),
      el("small", "标识 · " + (current.type_id || current.relation_type_id)));
    if (entity) {
      body.append(input(current,"description","描述"), restrictions("allowed_children","不勾选则禁止添加子节点",true),
        el("h3","能力策略"));
      const row = el("div", undefined, "columns");
      for (const [key, title] of Object.entries(caps))
        row.append(select(current.capabilities, key, title, policies));
      body.append(row);
      properties(current.properties);
    } else {
      body.append(check("有方向",current.directed,v => { current.directed = v; draw(); }));
      if (current.directed) body.append(input(current,"inverse_name","反向名称（可选）"));
      body.append(restrictions("source_types","起点类型 · 空选不限"),
        restrictions("target_types","终点类型 · 空选不限"));
    }
  }

  // 只提交校验过的草稿快照，删除确认绑定服务端重新计算的影响范围。
  async function validate(save) {
    const proposal = structuredClone(draft);
    const {conflicts, removed, confirmation} = await request("schema/validate","POST",proposal);
    if (conflicts.length) throw Error(conflicts.join("；"));
    if (JSON.stringify(proposal) !== JSON.stringify(draft)) throw Error("草稿已变化，请重新保存");
    if (removed.length && !(await previewRemoval(removed,save))) return;
    if (!save) return notify("模板校验通过");
    await request("schema?confirmation=" + confirmation, "PUT", proposal);
    await refresh(true);
    notify("已保存模板");
  }
  $("actions").append(button("重新加载", () => leaveSchema() && refresh(true)),
    button("校验", () => validate(false)), button("保存模板", () => validate(true), "primary"));
  draw();
}

// 展开全部受影响的实例 ID。关闭、取消或按 Esc 都不会提交草稿。
function previewRemoval(items, save) {
  const modal = el("dialog");
  modal.append(el("h2","属性删除预览"),el("p","保存后将清除下列属性及对应的实例值，无法撤销。","danger"));
  for (const item of items) {
    const section = el("details");
    section.append(el("summary",item.type_name + " / " + item.name + " · " +
      item.instances + " 个实例，删除 " + item.ids.length + " 个值"));
    if (item.ids.length) section.append(el("p",item.ids.join("、")));
    modal.append(section);
  }
  return new Promise(resolve => {
    // 按钮和键盘取消共用即时清理路径，不等待下一次浏览器重绘。
    function finish(approved) {
      modal.close();
      modal.remove();
      resolve(approved);
    }
    const footer = el("footer");
    footer.append(button(save ? "取消" : "关闭", () => finish(false)));
    if (save) footer.append(button("确认删除并保存", () => finish(true), "danger"));
    modal.oncancel = event => {
      event.preventDefault();
      finish(false);
    };
    modal.append(footer);
    document.body.append(modal);
    modal.showModal();
  });
}
