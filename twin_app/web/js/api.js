// 请求错误统一显示。所有用户输入和上游名称均以文本节点显示。
// 请求工作台接口，成功时返回 JSON，失败时提取可读的错误详情。
export async function request(path, method = "GET", body) {
  const result = await fetch("/api/" + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await result.json();
  if (!result.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((e) => e.msg).join("；")
      : data.detail;
    throw Error(detail || "请求失败");
  }
  return data;
}

// 按元素标识查找页面中已有的控件。
export const $ = (id) => document.getElementById(id);
// 创建元素并用纯文本填入内容，避免把外部名称解析成 HTML。
export function el(tag, text, cls = "") {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  node.className = cls;
  return node;
}
// 创建操作按钮，将同步和异步处理中的错误统一显示给用户。
export function button(text, fn, cls = "") {
  const b = el("button", text, cls);
  b.type = "button";
  b.onclick = async () => {
    try {
      await fn();
    } catch (e) {
      notify(e.message);
    }
  };
  return b;
}
// 在工作区添加带标题的面板，按需占满两列。
export function panel(title, full = false) {
  const box = el("article", undefined, "panel" + (full ? " full" : ""));
  box.append(el("h2", title));
  $("workspace").append(box);
  return box;
}
let timer;
// 短暂显示提示消息，新提示会重置隐藏计时器。
export function notify(message) {
  clearTimeout(timer);
  $("toast").textContent = message;
  $("toast").hidden = false;
  timer = setTimeout(() => ($("toast").hidden = true), 4500);
}
// 监听服务端版本变化，连接中断时通知页面并安排重连。
export function connect(changed, offline) {
  const socket = new WebSocket(
    (location.protocol === "https:" ? "wss://" : "ws://") +
      location.host +
      "/ws/live",
  );
  socket.onmessage = (event) => changed(JSON.parse(event.data));
  socket.onclose = () => {
    offline();
    setTimeout(() => connect(changed, offline), 2500);
  };
}
