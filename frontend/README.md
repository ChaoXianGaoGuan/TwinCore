# TwinCore 模型工作台

Vue 3、Vite 和 TypeScript 独立工程，以 [V2.1](../docs/twin/prototypes/TwinCore-V2.1.html) 为设计基线。当前范围为实体浏览与直接关系管理。模型、类型、实例创建及其他监控功能保留在[原工作台](http://127.0.0.1:8000/)。

## 首次使用

从仓库根目录执行。使用项目 Python 虚拟环境和 Node.js 24。

```powershell
npm.cmd --prefix frontend ci --registry=https://registry.npmmirror.com
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m scripts.studio_demo
```

打开 [反射镜 M1](http://127.0.0.1:8011/studio/#m1) 和[同库原工作台](http://127.0.0.1:8011/)。示例通过 TwinService 建立一份独立临时 SQLite 库，再用正常的 FastAPI 应用打开。数据能跨标签页和页面刷新保留，停止示例服务后丢弃。端口占用时使用 `--port 8012` 并相应调整地址。

## 使用自己的模型

构建输出为 `twin_app/web/studio/`，此目录仅存放生成文件，构建会清空该目录。应用原有静态挂载直接提供新页面，无需额外 Node 服务。使用 `.\scripts\start-twin.ps1` 启动后访问 [本地模型](http://127.0.0.1:8000/studio/)。已在运行的服务直接访问其 `/studio/` 即可，同一个数据库只能有一个服务进程。空库可在原工作台创建类型、实例和关系类型。

开发时保持后端运行，另开终端执行 `npm.cmd --prefix frontend run dev`。打开终端输出的 `/studio/` 地址。开发代理把 `/api` 和 `/ws` 转发给同一个后端，默认是 127.0.0.1 的 8000 端口。用示例库开发时先在该终端设置 `$env:TWIN_API = "http://127.0.0.1:8011"`。构建版本始终使用同源 API。

## 同步与边界

- `src/useTwin.ts` 读取 `GET /api/tree` 并监听 `/ws/live`。重连、版本缺口和结构事件触发快照刷新，采样事件只更新读数。树和图共用 `src/model.ts` 中的索引，显示名称不参与身份判断。
- `RelationEditor.vue` 根据关系类型限制列出端点，提交 `PUT /api/relations/{rid}` 或 `DELETE /api/relations/{rid}`。编辑保留 ID、evidence 和 verification。解除不改变实体归属。
- 编辑期间若远端变更同一关系，保留草稿并阻止覆盖。提交前再次读取快照核对。现有接口没有关系版本条件写入，核对和写入之间极短时间内的并发仍可能覆盖。多人强一致编辑需要后端在写锁内校验版本。
- 只在可信本机环境中使用。工作台显示实际连接到的模型，示例数据只由独立启动脚本生成。

## 手工复测

1. 两个标签页打开 M1。一个停在关系图，另一个编辑「安装于」，将 H1 改为 H2。观察图中的端点、行数和结构版本。点击图中关系名称改回 H1。
2. 先在两页同时打开上述编辑抽屉，再由一页保存不同端点。另一页应提示关系变更，禁止直接保存旧草稿。
3. 在 M1 与 M2 间增加无向「配对」。两条业务边指向同一邻居，仍只显示一个 M2 节点。从 M2 反向重复添加应被阻止。解除配对后光路传输和实体归属保持。
4. 在原工作台改名或录入手工测点，检查新页面同步。切断后端再重连，核对选中项和最新快照。使用临时库执行写入测试。
