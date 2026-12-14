// 请求错误统一显示。所有用户输入和上游名称均以文本节点显示。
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

export const $ = (id) => document.getElementById(id);
export function el(tag, text, cls = "") {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  node.className = cls;
  return node;
}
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
export function panel(title, full = false) {
  const box = el("article", undefined, "panel" + (full ? " full" : ""));
  box.append(el("h2", title));
  $("workspace").append(box);
  return box;
}
let timer;
export function notify(message) {
  clearTimeout(timer);
  $("toast").textContent = message;
  $("toast").hidden = false;
  timer = setTimeout(() => ($("toast").hidden = true), 4500);
}
export function connect(changed, offline) {
  const socket = new WebSocket(
    (location.protocol === "https:" ? "wss://" : "ws://") +
      location.host +
      "/ws/live",
  );
  socket.onmessage = () => changed();
  socket.onclose = () => {
    offline();
    setTimeout(() => connect(changed, offline), 2500);
  };
}
