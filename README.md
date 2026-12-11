# TwinCore

TwinCore 是独立运行的**酷原（Kuyuan）v2.1 兼容本地模拟器**，包含 Web 控制台、API 文档、必要脚本与自动化回归测试，用于在无真实硬件条件下完成协议对接、权限联调、异步任务与故障演练。

Elementary 重构项目已独立到 `C:/项目/elementary-refactor`。本目录只维护模拟器及其文档和测试。

---

## 快速开始

环境要求：**Python 3.12**（以下以 Windows PowerShell 为例）。

```powershell
# 1. 创建虚拟环境并安装依赖
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 启动本机模拟器（默认监听 http://127.0.0.1:8790）
.\scripts\start-simulator.ps1
```

启动后浏览器打开 <http://127.0.0.1:8790> 即可访问本地 Web 控制台，业务 API 根路径为 `http://127.0.0.1:8790/api/v2`。也可以直接通过模块入口自定义参数：

```powershell
.\.venv\Scripts\python.exe -m tools.kuyuan_simulator `
    --host 127.0.0.1 --port 8790 --data-dir runtime_data/kuyuan-simulator
```

> **安全边界**：`SimulatorSettings.validate()` 强制限制 `--host` 只能是回环地址（`127.0.0.1`、`localhost` 或 `::1`）。运行期数据保存在 `runtime_data/kuyuan-simulator/`，不连接真实硬件或外部数据库。

### 常用环境变量

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `KUYUAN_SIMULATOR_DIRECTORY_AUTH` | `none` | `/api/v2` 只读目录与测点鉴权模式：`none`（匿名可读）或 `bearer`（全量强制 Bearer，贴近正式 v2.1 策略） |
| `KUYUAN_SIMULATOR_DIRECTORY_TOKEN` | `simulator-directory-token` | 内置只读目录令牌（授予 `operations:read`） |
| `KUYUAN_SIMULATOR_READ_TOKEN` | `simulator-read-token` | 内置任务只读令牌（授予 `operations:read`） |
| `KUYUAN_SIMULATOR_EXECUTE_TOKEN` | `simulator-execute-token` | 内置全权限模拟令牌（授予全部 6 个 Scope） |
| `KUYUAN_SIMULATOR_TEST_MODE` | `0` | 设为 `1` 开启受控模拟调试路由（`/api/v2/test*`） |
| `KUYUAN_SIMULATOR_TEST_ALLOWED_CIDRS` | `127.0.0.1/32` | 允许访问 `/api/v2/test*` 的来源网段（逗号分隔 CIDR） |

> 三个内置静态令牌的值必须互不相同，且**仅限本机联调**，严禁填入生产凭据。如需贴近生产鉴权，启动前设置 `$env:KUYUAN_SIMULATOR_DIRECTORY_AUTH = 'bearer'`。

### 运行测试与重新生成离线文档

```powershell
# 运行全部回归测试
.\.venv\Scripts\python.exe -m pytest tests -q

# 代码路由或参数变更后，重新生成 OpenAPI 3.1、逐接口参考与实测响应示例
.\.venv\Scripts\python.exe scripts/build-api-docs.py
.\.venv\Scripts\python.exe scripts/capture-api-examples.py
```

---

## 文档导航

本项目采用**“手写概念指南 + 源码自动提取参考 + 实跑捕获示例”**的分层结构，避免多处重复维护：

| 文档 | 类型 | 内容与适用场景 |
| --- | --- | --- |
| [API 开发指南](docs/api/README.md) | 手写指南 | **接入首选**：系统边界、快速闭环、鉴权中间件流水线、遥测与波形语义、异步任务状态机、WebSocket 与错误契约 |
| [逐接口参考](docs/api/REFERENCE.md) | 自动生成 | 全部 HTTP 接口清单、参数/请求体表格，以及自动提取的 31 项 `laser.840.start.v1` 参数字典 |
| [OpenAPI 3.1 规范](docs/api/openapi.json) | 自动生成 | 离线 OpenAPI 3.1 定义（含中间件安全方案与状态码），可导入 Apifox / Postman / Swagger |
| [实测响应示例](docs/api/examples.json) | 实跑捕获 | 由隔离 `TestClient` 实际捕获的成功、错误、异步任务与 SSE 响应帧 |
| [模拟器内部原理与兼容范围](docs/simulator-internals.md) | 手写参考 | 共享设备状态模型、信号与波形生成算法、默认稳态基线、持久化边界，以及与真实酷原服务的差异对照 |
| [上游酷原规范与归档](docs/integrations/kuyuan-api/README.md) | 上游归档 | 真实酷原服务的原始约束文档（v2.1）、PDF 规范及历史接口快照 |

---

## 仓库目录结构

- `tools/kuyuan_simulator/`：模拟器核心源码（FastAPI 路由、v2 门面、v2.1 鉴权中间件、共享设备模型、异步任务执行器、Web 控制台静态资源与[计划夹具](tools/kuyuan_simulator/fixtures/README.md)）。
- `elementary/services/kuyuan_catalog.py`：独立的四级目录解析与归一化模块（保留原包路径以保持兼容）。
- `scripts/`：本机启动脚本（`start-simulator.ps1`）、离线文档生成器（`build-api-docs.py`）与响应捕获脚本（`capture-api-examples.py`）。
- `tests/`：模拟器回归测试套件（覆盖目录、遥测、波形、v2.1 鉴权、模块隔离、异步任务与控制台）。
- `docs/`：API 手册、自动生成参考文档、模拟器内部原理及上游酷原归档。
