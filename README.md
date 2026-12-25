# TwinCore

TwinCore 包含可离线运行的数字孪生工作台、酷原 v2.1 本地模拟器和光镊阵列隔离演示。工作台支持独立实体类型、嵌套组合、跨节点关系、测点采集、监控与告警。通过流程画布可以把历史数据制成训练集、接入外部算法，并把结果交给后续计算或隔离仿真。

正式前端设计基线为 [V2.1](docs/twin/prototypes/TwinCore-V2.1.html)。根路径使用 [Vue 工作台](frontend/README.md) 通过同一后端提供实例管理、实体类型、关系类型、关系建模、实时监控、历史分析、告警记录和告警规则。离线原型见[版本记录与复测方法](docs/twin/prototypes/README.md)。

[后端架构演进设计文档](docs/twin/backend-evolution.md) · [V2.1 后端开发需求](docs/twin/v2.1-backend-requirements.md) · [后端冗余字段与过度设计专项审查](docs/twin/backend-field-review.md)

## 先看一轮光镊阵列演示

在已配好项目虚拟环境和 NumPy、SciPy 的机器上，从仓库根目录运行下方命令。首次使用见[环境准备](docs/integrations/optical-tweezers/README.md#当前可运行的独立演示)。

```powershell
.\scripts\start-optical-demo.ps1 -WithTrainingExample -OpenBrowser
```

1. 在[流程编排](http://127.0.0.1:8012/#/pipelines)查看留出帧和外部网络的离线、在线推理结果。点「推理画布」检查三项特征。打开[功率稳控画布](http://127.0.0.1:8012/#/pipelines?id=optical_control)另看功率建议如何分别连接计算测点和仿真操作。
2. 在[运行记录](http://127.0.0.1:8012/#/runs)核对最新建议，确认仿真后对照实际回读和复测 PD。若已过期，到[实验归档](http://127.0.0.1:8012/#/experiments)再采一帧快环 CCD。
3. 在[数据集](http://127.0.0.1:8012/#/datasets)下载 5 行训练样本和原图，或从数据集复用特征生成推理草稿。另有[工作台外训练小网络并接回推理的示例](examples/optical_training/README.md)。

省略 `-WithTrainingExample` 时跳过外部网络示例，直接打开功率画布。**演示仅操作本次创建的虚拟台。** 它使用新建临时库，退出后清理。要保留训练包请在退出前下载。真实设备控制尚未接入。普通工作台不会向仿真台或真实设备下发动作。

[流程工作台指南](docs/twin/pipeline/README.md) · [光镊案例验收](connectors/optical_tweezers/README.md) · [原始交付与协议差异](docs/integrations/optical-tweezers/README.md)

[平台与光镊 Pipeline 六阶段评审](docs/twin/reviews/2026-12-25/README.md)记录修复前的反例、同类平台对照、光镊配对实验与架构建议。[逐项复验与交付边界](docs/twin/reviews/2026-12-25/07-verification.md)记录修复、恢复演练、混合负载和剩余限制。**首次用新版打开旧库前，请先[停机备份数据库、对象和数据集](docs/twin/pipeline/03-storage.md#升级与回退)。**

## 启动孪生工作台

在 PowerShell 7 中使用 Python 3.12 和 Node.js 24。启动脚本在首次执行时安装前端依赖，每次启动前构建 Vue 工作台。已有项目虚拟环境时可直接运行最后一行。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -i https://mirrors.aliyun.com/pypi/simple/ -r requirements.txt
.\scripts\start-twin.ps1
```

### 单独构建 Vue 模型工作台

在仓库根目录使用 Node.js 24 安装并构建。已启动的工作台无需切换数据库。构建后打开 [Vue 模型工作台](http://127.0.0.1:8000/)，类型、实例、关系和采样写入均作用于当前工作台的数据库。

```powershell
npm.cmd --prefix frontend ci --registry=https://registry.npmmirror.com
npm.cmd --prefix frontend run build
```

如需安全试用，在构建后运行 `.\.venv\Scripts\python.exe -m scripts.studio_demo`，打开 [独立示例库](http://127.0.0.1:8011/#m1)。关闭示例服务后临时库随之清理。

### 使用工作台

打开 [工作台](http://127.0.0.1:8000/) 或 [应用 API](http://127.0.0.1:8000/docs)。新库仅预置可编辑、可删除的「监测」关系类型。在「实体类型」定义属性和能力，在「实例管理」创建实例。把一个实例拖到另一个实例上即可命名组合，也可多选后批量移动。选中有时序能力的手工节点后可录入数据，在「运行监控」查看曲线。

- 本地库默认为 `runtime_data/twin_app/phase1.sqlite3`。可用 `-Database` 或 TWIN_DB_PATH 选择独立文件。开发期只维护[当前数据格式](docs/twin/data-model.md)。格式变化后，用新文件启动以创建空库。
- 在「告警规则」中按组合或测点管理规则，在「告警记录」查看事件、触发条件与首次触发观测。
- 在「实例管理」创建或编辑测点时，可选择全部保存（默认）、不保存历史、按最小间隔保存或仅在值或质量变化时保存。策略不影响实时显示和告警快照，也不删除旧历史。
- 删除已有类型的属性时会先显示受影响实例及待删除值数量。
- 仅供可信本机单进程运行。实时值接收成功后，历史存储和告警引擎各自提交。失败批次不会自动重放。点击顶部状态按钮查看数据库所在分区、订阅者失败次数和受影响样本数。磁盘不足时会显示提示，告警引擎也会记录系统告警。
- 磁盘剩余空间低于 20、5、1 GiB 时依次提醒、警告、严重警告。可用环境变量 TWIN_DISK_THRESHOLDS_GIB 按从小到大设置，例如 `1,5,20`。提醒不会停止采集或清理数据。
- 在顶部「平台状态」点击「查看队列与文件用量」，按需核对待处理批次、排队时长、数据库、图像和训练文件占用。扫描结果为估算，详见[单机运维边界](docs/twin/pipeline/08-architecture.md#单机规模与运维边界)。
- 普通测点无需会话即可制作训练表。带图像、数组和随帧读数的实验可按[采集批次](docs/twin/pipeline/03-storage.md)完整归档。已有数据库升级前请停机备份。备份须同时保留数据库、同名 `.objects` 与 `.datasets` 目录。
- 外部推理服务的本机端口由 `TWIN_ALGORITHM_PORTS` 显式允许，默认关闭。标准启动脚本使用 `scripts.workbench:app` 注入推理客户端。详见[算法端口与试算](docs/twin/pipeline/04-computation.md)。

[架构](docs/twin/architecture.md) · [模型](docs/twin/data-model.md) · [开发](docs/twin/development.md) · [测试](docs/twin/testing.md)

浏览器首次加载和重连时读取快照，之后通过 WebSocket 接收测点、告警和健康变化。全部保存模式下，迟到观测只进入历史，列表中标为「迟到」。单机版本无需消息中间件。

## 可选的酷原连接器

导入和采集前请核对[协议范围与中断恢复](connectors/kuyuan/README.md)，尤其是设备目录、测点类型与单位。

在项目根目录分别打开三个 PowerShell 终端。工作台独立运行，切换数据库时使用新文件。启动模拟器后可在控制台启动模拟设备。

```powershell
# 终端 1
.\scripts\start-twin.ps1 -Database runtime_data/twin_app/workbench.sqlite3

# 终端 2
.\scripts\start-simulator.ps1 -Port 8790

# 终端 3，先查看预览
.\.venv\Scripts\python.exe -m connectors.kuyuan.import_model --rules

# 确认后重新检查并追加，省略 --rules 可跳过新测点的失锁规则
.\.venv\Scripts\python.exe -m connectors.kuyuan.import_model --rules --apply
.\.venv\Scripts\python.exe -m connectors.kuyuan.collect
```

- 系统、模块映射为组合。每台设备对应一个组合，含设备本体和独立测点。测点通过监测关系连接本体。多个监测类型适用时，用 `--measurement-type 类型ID` 指定导入类型。
- 历史曲线优先采用源测量时间，缺失时采用采集时间。异常按发现时刻断线，重复异常不重复保存。上游提供稳定 sampleId 时自动对历史去重。只有明确保证同一测点时间戳唯一时才给 collect 添加 `--unique-source-time`。
- 采集默认每 2 秒一轮，每 30 秒重新发现目录。用 `--once` 采集一次，或用 `--interval`、`--refresh` 调整周期。Ctrl+C 仅停止该脚本。停止持续采集后，工作台会在心跳超时后报告来源异常。新设备需要再次手动导入。
- 两个脚本共用 `--workbench`、`--upstream`、`--source` 和 `--directory`，分别指定工作台地址、上游地址、来源标识和映射目录。默认访问本机 8000 和 8790，来源为 kuyuan。上游地址和令牌也可通过 TWIN_UPSTREAM_URL、TWIN_UPSTREAM_TOKEN 设置，令牌只发往上游。连接不同环境请使用不同来源 ID。
- 映射存放在 `runtime_data/connectors/kuyuan/<model_id>/<source>.json`，请和对应数据库一起保留。工作台不保存厂商地址或凭据。重复导入只追加，保留本地改名、移动、删除和规则编辑。导入过程和故障恢复见[架构说明](docs/twin/architecture.md)。

## 酷原模拟器

以下启动命令、接口文档和环境变量对应模拟器。

---

### 模拟器快速开始

环境要求：**Python 3.12**（以下以 Windows PowerShell 为例）。

```powershell
# 1. 创建虚拟环境并安装依赖
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -i https://mirrors.aliyun.com/pypi/simple/ -r requirements.txt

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

## 模拟器文档导航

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
- `twin_app/` 和 `tests/twin_app/` 目录分别保存孪生应用和对应测试。
- `tests/` 根目录包含模拟器回归测试套件（覆盖目录、遥测、波形、v2.1 鉴权、模块隔离、异步任务与控制台）。
- `docs/`：API 手册、自动生成参考文档、模拟器内部原理及上游酷原归档。


## Vue 工作台运行状态

在工作台顶部打开平台状态，查看来源最近报告、订阅者处理结果和磁盘容量。浏览器实时同步只表示与后端的通信状态。采集异常时保留原读数，告警处理失败时显示告警未知，历史存储失败时提示可能缺失。恢复不补写失败批次。

持续采集每轮报告一次，默认超时为 120 秒和采集间隔三倍中的较大值，可用 --heartbeat-timeout 指定正秒数。应覆盖最慢一轮网络请求与轮询等待时间。--once 不启用超时。每个持续采集进程使用独立来源 ID，避免同来源的单次报告替换持续采集约定。

订阅失败与恢复记录在数据库同目录的同名 .platform.log 中，每份最大 1 MiB，保留 3 份轮转备份。内存库不创建日志文件。磁盘不可写时请以实时状态为准，日志可能缺失。
