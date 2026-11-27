# TwinCore

TwinCore 是用于重构数字孪生后端的新项目。目前仓库已迁入**酷原（Kuyuan）API 本地模拟器**、回归测试集及上游接口参考资料；新的数字孪生后端尚未开始实现，现阶段可基于本模拟器完成接口联调与端到端测试。

---

## 快速开始

环境要求：**Windows PowerShell**、**Python 3.12**。

### 1. 安装依赖并启动模拟器

在项目根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\scripts\start-simulator.ps1
```

启动后，浏览器访问 <http://127.0.0.1:8790> 即可打开本地 Web 控制台。也可以使用 Python 模块直接启动：

```powershell
.\.venv\Scripts\python.exe -m tools.kuyuan_simulator --host 127.0.0.1 --port 8790
```

> **提示**
> - 模拟器默认仅监听回环地址 `127.0.0.1`。如遇端口冲突，可通过 `-Port 8791`（或 `--port 8791`）更换端口。
> - 运行时状态保存在 `runtime_data/kuyuan-simulator/`，不依赖任何外部数据库或真实硬件。

### 2. 开启正式鉴权联调（可选）

模拟器默认处于**目录免认证模式**（`KUYUAN_SIMULATOR_DIRECTORY_AUTH=none`），方便快速查看目录和测点。若要模拟生产环境（鉴权策略 v2.1）的强制 Bearer 认证，请在启动前设置环境变量：

```powershell
$env:KUYUAN_SIMULATOR_DIRECTORY_AUTH = 'bearer'
.\scripts\start-simulator.ps1
```

> 内置模拟令牌（如 `simulator-read-token`、`simulator-execute-token`）仅供本机联调，切勿用作真实环境凭据。详细权限说明见 [模拟器 API 开发手册](docs/api/API.md#3-认证与权限)。

### 3. 运行回归测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

---

## 文档导航

| 文档 | 适用对象与内容 |
| --- | --- |
| [模拟器 API 开发手册](docs/api/API.md) | **后端/客户端接入必读**：快速调用示例、对象树与采样模型、v2.1 认证权限、异步任务流程、错误处理，以及模拟器与真实接口的差异 |
| [模拟器 API 逐接口参考](docs/api/REFERENCE.md) | 全部 51 个 HTTP 路由的参数、请求体与响应速查（由脚本从源码自动生成） |
| [OpenAPI 3.1 规范](docs/api/openapi.json) / [响应示例](docs/api/examples.json) | 可直接导入 Apifox / Postman 的接口定义，以及隔离实测捕获的完整响应与 SSE 帧 |
| [模拟器原理、控制台与默认工况](docs/simulator-guide.md) | **联调与测试指南**：共享设备状态机、Web 控制台与故障注入、840 演示预处理、受控调试模式、默认信号基线与波形派生规则 |
| [上游酷原 API 接入资料](docs/integrations/kuyuan-api/README.md) | 真实酷原服务（`8871` 端口）的接入要点、上游原始规范文档及历史实测 JSON 快照索引 |
| [任务计划夹具说明](tools/kuyuan_simulator/fixtures/README.md) | `laser.840.start.v1` / `stop.v1` 本地操作计划 JSON 夹具的用途与更新方式 |

---

## 目录结构

```text
TwinCore/
├── tools/kuyuan_simulator/      # 酷原兼容模拟器源码、Web 控制台静态资源与任务计划夹具
├── elementary/services/         # 模拟器依赖的目录解析模块（kuyuan_catalog.py，保留原包路径）
├── scripts/                     # 本机启动脚本、OpenAPI/文档生成与示例捕获脚本
├── tests/                       # 模拟器 Python 回归测试（pytest）
└── docs/
    ├── api/                     # 模拟器 API 手册、逐接口参考、OpenAPI 3.1 与实测响应示例
    ├── simulator-guide.md       # 模拟器内部机制、故障注入与默认信号基线
    └── integrations/kuyuan-api/ # 上游酷原原始规范、实测 JSON 快照与真实服务接入要点
```

---

## 契约版本与项目范围说明

- **版本标识区分**：业务接口路径统一为 `/api/v2`（无 `/api/v2.1` 路径）；`v2.1` 指上游约束文档中的**鉴权策略版本**；FastAPI 应用版本为 `2.1.0`。
- **默认模拟目录**：新实例自动加载 2026-10-30 的上游归档目录（2 个系统、6 个模块、11 个设备端点、189 个测点）。
- **模拟器定位**：支持目录发现、单点/批量测点读取、完整波形、故障注入及 840 激光器启停任务模拟，但**不连接真实硬件**，也未完整复刻真实服务的全部高级执行模式与管理接口。完整差异请参见 [模拟器与真实酷原 API 的差异](docs/api/API.md#7-模拟器与真实酷原-api-的差异)。
- **项目来源**：本仓库于 2026-11-27 从原 `Elementary` 项目迁入模拟器代码、测试及上游参考资料，不包含原项目的业务数据库、虚拟环境或生产凭据。
