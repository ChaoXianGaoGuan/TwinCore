# 模拟器 API 逐接口参考

> 本文件由 `scripts/build-api-docs.py` 直接从 FastAPI 路由与源码契约自动生成，覆盖全部 51 个 HTTP 接口与 31 项 840 启动参数。概念指南、认证流水线、状态机与 WebSocket 协议请先阅读 [API 开发指南](README.md)。
>
> 完整 JSON Schema 见 [openapi.json](openapi.json)，实测捕获响应与 SSE 帧见 [examples.json](examples.json)。

## 通用约定

- **媒体类型**：除 `GET /api/v2/runs/{run_id}/stream` 返回 `text/event-stream` 外，所有接口均使用 `application/json`。
- **通用请求头（`/api/v2/*`）**：可选携带 `X-Request-ID`（最长 128 字符，仅允许字母、数字及 `._:-`），用于日志追踪。
- **通用错误响应（`/api/v2/*`）**：`401` 缺少或无效凭据；`403` 权限或模块拒绝；`429` 限流（按 `Retry-After` 退避）；`503` 凭据未配置（观测接口亦可能表示观测暂时不可用）。下文各接口仅列出特定状态码。

## 接口速查表

| 分组 | 方法与路径 | 说明 | 认证 |
| --- | --- | --- | --- |
| 目录与采样 | `GET /api/v2` | 读取入口 | 可选 / Bearer |
| 目录与采样 | `GET /api/v2/twin` | 读取完整目录 | 可选 / Bearer |
| 目录与采样 | `GET /api/v2/signals` | 批量读取测点 | 可选 / Bearer |
| 目录与采样 | `GET /api/v2/signals/{signal_id}/waveform` | 读取完整波形 | 可选 / Bearer |
| 目录与采样 | `GET /api/v2/signals/{signal_id}` | 读取单个测点 | 可选 / Bearer |
| 目录与采样 | `GET /api/v2/health` | 读取健康状态 | 可选 / Bearer |
| 操作与任务 | `GET /api/v2/operations` | 列出可用操作 | 可选 / Bearer |
| 操作与任务 | `GET /api/v2/operations/{operation_id}/plan` | 读取执行计划 | 可选 / Bearer |
| 操作与任务 | `GET /api/v2/operations/{operation_id}` | 读取操作定义 | 可选 / Bearer |
| 操作与任务 | `POST /api/v2/operations/{operation_id}/runs` | 创建模拟任务 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs` | 分页查询任务 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}` | 读取任务详情 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/next` | 读取或执行下一动作 | 必须 Bearer |
| 操作与任务 | `POST /api/v2/runs/{run_id}/next` | 读取或执行下一动作 | 必须 Bearer |
| 操作与任务 | `POST /api/v2/runs/{run_id}/cancel` | 请求取消任务 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/observation` | 读取任务观测 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/steps` | 读取阶段和动作回执 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/events` | 轮询任务事件 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/report` | 读取任务报告 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/result` | 读取任务报告 | 必须 Bearer |
| 操作与任务 | `GET /api/v2/runs/{run_id}/stream` | 订阅观测 SSE | 必须 Bearer |
| 受控模拟调试 | `GET /api/v2/test` | 列出可调试模拟设备 | 必须 Bearer |
| 受控模拟调试 | `GET /api/v2/test/{device_id}` | 读取模拟调试能力 | 必须 Bearer |
| 受控模拟调试 | `POST /api/v2/test/{device_id}/commands` | 执行模拟调试命令 | 必须 Bearer |
| 本机控制台 | `GET /api/console/tasks/config` | 读取或修改任务模拟配置 | 无（本机） |
| 本机控制台 | `PATCH /api/console/tasks/config` | 读取或修改任务模拟配置 | 无（本机） |
| 本机控制台 | `GET /api/console/devices` | 列出模拟设备 | 无（本机） |
| 本机控制台 | `POST /api/console/demo/840/prepare` | 准备840演示场景 | 无（本机） |
| 本机控制台 | `PATCH /api/console/devices/{device_id}` | 配置设备与故障 | 无（本机） |
| 本机控制台 | `GET /api/console/tasks` | 列出本机最近任务 | 无（本机） |
| 本机控制台 | `GET /api/console/auth` | 读取或配置认证模拟 | 无（本机） |
| 本机控制台 | `PATCH /api/console/auth` | 读取或配置认证模拟 | 无（本机） |
| 本机控制台 | `POST /api/console/auth/tokens` | 签发本机模拟令牌 | 无（本机） |
| 本机控制台 | `DELETE /api/console/auth/tokens/{token_id}` | 吊销本机模拟令牌 | 无（本机） |
| 本机控制台 | `GET /api/console/status` | 读取模拟器状态 | 无（本机） |
| 本机控制台 | `GET /api/console/channels` | 列出通道 | 无（本机） |
| 本机控制台 | `PATCH /api/console/channels/{point_id}` | 修改通道配置 | 无（本机） |
| 本机控制台 | `POST /api/console/channels/{point_id}/start` | 启动单个通道 | 无（本机） |
| 本机控制台 | `POST /api/console/channels/{point_id}/stop` | 停止单个通道 | 无（本机） |
| 本机控制台 | `POST /api/console/start-all` | 启动参与全部运行的通道 | 无（本机） |
| 本机控制台 | `POST /api/console/stop-all` | 停止全部运行通道 | 无（本机） |
| 本机控制台 | `POST /api/console/catalog/sync` | 从外部同步目录 | 无（本机） |
| 本机控制台 | `POST /api/console/catalog/reset` | 恢复默认归档目录 | 无（本机） |
| 旧版兼容 | `GET /api/v1/bootstrap` | 读取旧版目录 | 无（本机） |
| 旧版兼容 | `GET /api/v1/health` | 读取旧版健康 | 无（本机） |
| 旧版兼容 | `GET /api/v1/discovery` | 读取旧版能力 | 无（本机） |
| 旧版兼容 | `GET /api/v1/modules/{module_id}/latest` | 读取旧版模块数据 | 无（本机） |
| 旧版兼容 | `GET /api/v1/points/{point_id}/latest` | 读取旧版测点 | 无（本机） |
| 旧版兼容 | `GET /api/v1/points/{point_id}/history` | 读取旧版模拟历史 | 无（本机） |
| 旧版兼容 | `GET /api/v1/points/{point_id}/waveform` | 读取旧版波形 | 无（本机） |
| 旧版兼容 | `POST /api/v1/realtime-tickets` | 获取旧版实时票据 | 无（本机） |

---

## 目录与采样

### `GET /api/v2` — 读取入口

内嵌四级目录和能力；跟随 links.twin。入口不提供 signalsBatch。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；以及通用 v2 错误（`401`/`403`/`429`/`503`）

### `GET /api/v2/twin` — 读取完整目录

返回 systems/modules/devices/signals；links 提供单点及批量模板。没有 includeLatest 参数，不能依赖额外查询字段生效。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；以及通用 v2 错误（`401`/`403`/`429`/`503`）

### `GET /api/v2/signals` — 批量读取测点

ids 为逗号分隔标识；去重保序后1至50项，字符串1至2000字符；不裁剪空格。HTTP 200也可能含ok=false项。任一测点模块越权会使整批403。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `ids` | query | 是 | `string`（长度 1～2000） | — |

### `GET /api/v2/signals/{signal_id}/waveform` — 读取完整波形

返回samples和analysis；sampleRate为null，frameId为模拟帧编号。有缓存时故障可返回旧帧；no_data不返回缓存。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `signal_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

### `GET /api/v2/signals/{signal_id}` — 读取单个测点

signal_id使用目录返回的signalId。未启动、未知、no_data且没有可返回数据时404。波形在此仅返回preview。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `signal_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

### `GET /api/v2/health` — 读取健康状态

硬件就绪标志为false；devices.stale当前固定为0，详细新鲜度见devices.freshness。不是硬件连通证明，也未按模块授权过滤聚合统计。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；以及通用 v2 错误（`401`/`403`/`429`/`503`）

## 操作与任务

### `GET /api/v2/operations` — 列出可用操作

仅实现laser.840.start.v1和laser.840.stop.v1。systemId不匹配返回空列表；localExecution参数被接收但未用于筛选。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `systemId` | query | 否 | `string`（可为 null） | — |
| `localExecution` | query | 否 | `boolean`（默认 `False`） | — |

### `GET /api/v2/operations/{operation_id}/plan` — 读取执行计划

parameters是JSON对象编码后的查询字符串；systemId若提供只能为ultrastable-cavity。before是读取时的状态；planRevision用于后续确认，不含实时before。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `operation_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |
| `systemId` | query | 否 | `string`（可为 null） | — |
| `parameters` | query | 否 | `string`（可为 null） | — |

### `GET /api/v2/operations/{operation_id}` — 读取操作定义

返回支持能力、阻断原因和plan链接；不是执行结果。

- **认证**：目录none模式匿名可读；bearer模式必须认证；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `operation_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `POST /api/v2/operations/{operation_id}/runs` — 创建模拟任务

202只表示受理。Idempotency-Key按actorId隔离；同键同请求返回原run，同键不同请求409。参数覆盖另需operations:parameters；actionId另需operations:step。fromActionId或skipCompleted=true仍不受支持。

- **认证**：必须Bearer；基础 Scope：`operations:execute`
- **状态码**：`202` 受理成功，需继续轮询或订阅任务状态；`422` Validation Error；`409` 状态、计划或幂等冲突（详见 docs/api/README.md）；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `operation_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |
| `Idempotency-Key` | header | 是 | `string`（长度 1～128） | 1至128字符；同actor同键只能绑定同一请求。 |

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `systemId` | 否 | `string`（最长 80）（可为 null） |
| `expectedPlanRevision` | 是 | `string` |
| `reason` | 否 | `string`（最长 200）（可为 null） |
| `parameters` | 否 | `object`（可为 null） |
| `actionId` | 否 | `string`（长度 1～256）（可为 null） |
| `fromActionId` | 否 | `string`（长度 1～256）（可为 null） |
| `skipCompleted` | 否 | `boolean`（默认 `False`） |

### `GET /api/v2/runs` — 分页查询任务

按创建顺序倒序。cursor是序号字符串，默认0；limit为1至100，默认50。nextCursor为null表示无后续页。当前列表未按allowedModules过滤，勿作生产租户隔离实现。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `status` | query | 否 | `string`（可为 null） | — |
| `operationId` | query | 否 | `string`（可为 null） | — |
| `systemId` | query | 否 | `string`（可为 null） | — |
| `cursor` | query | 否 | `string`（默认 `0`） | — |
| `limit` | query | 否 | `integer`（范围 ≥1，≤100；默认 `50`） | — |

### `GET /api/v2/runs/{run_id}` — 读取任务详情

未知run_id返回404；可用links继续读取观测、事件和报告。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v2/runs/{run_id}/next` — 读取或执行下一动作

GET返回stepComplete/nextAction等。POST仅原actor可推进成功的单动作任务，需operations:step及新的Idempotency-Key；返回新的run，继承已确认计划及参数。全流程任务不能当作单步链推进。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `POST /api/v2/runs/{run_id}/next` — 读取或执行下一动作

GET返回stepComplete/nextAction等。POST仅原actor可推进成功的单动作任务，需operations:step及新的Idempotency-Key；返回新的run，继承已确认计划及参数。全流程任务不能当作单步链推进。

- **认证**：必须Bearer；基础 Scope：`operations:execute`
- **状态码**：`202` 受理成功，需继续轮询或订阅任务状态；`422` Validation Error；`409` 状态、计划或幂等冲突（详见 docs/api/README.md）；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |
| `Idempotency-Key` | header | 是 | `string`（长度 1～128） | 1至128字符；同actor同键只能绑定同一请求。 |

### `POST /api/v2/runs/{run_id}/cancel` — 请求取消任务

仅原actor可取消。协作式取消，返回200不保证已到cancelled，也不是急停。终态任务原样返回；不要求幂等键。

- **认证**：必须Bearer；基础 Scope：`operations:execute`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v2/runs/{run_id}/observation` — 读取任务观测

返回run、steps、focus、lastCompleted、pollAfterMs。关闭观测时503，但执行可能继续。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v2/runs/{run_id}/steps` — 读取阶段和动作回执

data.steps[]为阶段列表，内含actions、状态、读数及证据。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v2/runs/{run_id}/events` — 轮询任务事件

cursor为非负十进制偏移字符串，默认0；limit为1至500，默认100。按偏移切片，nextCursor为本次读取后的偏移。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |
| `cursor` | query | 否 | `string`（默认 `0`） | — |
| `limit` | query | 否 | `integer`（范围 ≥1，≤500；默认 `100`） | — |

### `GET /api/v2/runs/{run_id}/report` — 读取任务报告

与result相同实现；任务未结束时也可返回当前报告。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v2/runs/{run_id}/result` — 读取任务报告

与report相同实现；schemaVersion=run-report.v1，包含阶段回执及summary。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v2/runs/{run_id}/stream` — 订阅观测 SSE

event为observation，约每秒一帧，终态后关闭。Last-Event-ID仅影响帧序号和resumed标志，不重放历史帧；断线后用GET重新核对状态。

- **认证**：必须Bearer；基础 Scope：`operations:read`
- **响应类型**：`text/event-stream`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `run_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |
| `Last-Event-ID` | header | 否 | `string` | 格式runId:整数；仅延续编号，不重放历史。 |

## 受控模拟调试

### `GET /api/v2/test` — 列出可调试模拟设备

需要启动时启用测试模式、允许的来源地址和test:read。仅列出授权的precilock-*设备。

- **认证**：必须Bearer；基础 Scope：`test:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

### `GET /api/v2/test/{device_id}` — 读取模拟调试能力

仅启用测试模式时可用；目前commands只有set_sweeping_range。

- **认证**：必须Bearer；基础 Scope：`test:read`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `device_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `POST /api/v2/test/{device_id}/commands` — 执行模拟调试命令

需要test:execute。仅set_sweeping_range；value为0至6的有限数值，confirm必须等于路径device_id，reason去空白后非空且原长度不超过200。

- **认证**：必须Bearer；基础 Scope：`test:execute`
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用；以及通用 v2 错误（`401`/`403`/`429`/`503`）

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `device_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `command` | 是 | 常量 `set_sweeping_range` |
| `value` | 是 | `number`（范围 ≥0，≤6） |
| `confirm` | 是 | `string` |
| `reason` | 是 | `string`（长度 1～200） |

## 本机控制台

### `GET /api/console/tasks/config` — 读取或修改任务模拟配置

scenario为success/failed/blocked/manual_recovery_required；actionDurationSec为0.01至60；另可配置failActionId、dispatchEnabled、observationAvailable。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `PATCH /api/console/tasks/config` — 读取或修改任务模拟配置

scenario为success/failed/blocked/manual_recovery_required；actionDurationSec为0.01至60；另可配置failActionId、dispatchEnabled、observationAvailable。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` 请求校验失败；可能为error对象或FastAPI detail对象

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `scenario` | 否 | `string`（可选: `success` / `failed` / `blocked` / `manual_recovery_required`） |
| `actionDurationSec` | 否 | `number`（范围 ≥0.01，≤60） |
| `failActionId` | 否 | `string` |
| `dispatchEnabled` | 否 | `boolean` |
| `observationAvailable` | 否 | `boolean` |

### `GET /api/console/devices` — 列出模拟设备

返回items，含deviceId、online、fault、connectionState、outputEnabled。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `POST /api/console/demo/840/prepare` — 准备840演示场景

本地复位指定模拟设备并启动必需通道，保留历史及无关通道；有活动任务409，缺少必需测点422。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` 请求校验失败；可能为error对象或FastAPI detail对象；`409` 存在活动设备任务

### `PATCH /api/console/devices/{device_id}` — 配置设备与故障

只允许online、fault、outputEnabled，非空对象；设备未知404。fault支持none/current_stuck/lock_failure/connection_error/stale_data/bad_quality/no_data。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `device_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `online` | 否 | `boolean` |
| `outputEnabled` | 否 | `boolean` |
| `fault` | 否 | `string`（可选: `none` / `current_stuck` / `lock_failure` / `connection_error` / `stale_data` / `bad_quality` / `no_data`） |

### `GET /api/console/tasks` — 列出本机最近任务

返回items，最多最近50项，不要求Bearer。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `GET /api/console/auth` — 读取或配置认证模拟

GET返回本机模拟明文令牌，Cache-Control:no-store。PATCH配置目录认证、限流或未配置凭据情形；设置只作用于本次进程。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `PATCH /api/console/auth` — 读取或配置认证模拟

GET返回本机模拟明文令牌，Cache-Control:no-store。PATCH配置目录认证、限流或未配置凭据情形；设置只作用于本次进程。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` 请求校验失败；可能为error对象或FastAPI detail对象

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `mode` | 否 | `string`（可选: `none` / `bearer`） |
| `retryAfterSec` | 否 | `number`（范围 ≥0，≤3600） |
| `credentialsConfigured` | 否 | `boolean` |

### `POST /api/console/auth/tokens` — 签发本机模拟令牌

只在响应返回明文token；摘要和授权保留内存，重启失效。name字段可传入但未被保存。allowedModules不可为空或含*。不是酷原管理API。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` 请求校验失败；可能为error对象或FastAPI detail对象

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `name` | 否 | `any` |
| `actorId` | 是 | `string`（长度 1～80） |
| `scopes` | 是 | `array<`string`（可选: `operations:read` / `operations:execute` / `operations:parameters` / `operations:step` / `test:read` / `test:execute`）>`（至少 1 项） |
| `allowedModules` | 是 | `array<`string`（长度 1～128）>`（至少 1 项） |
| `expiresInDays` | 否 | `number`（范围 >0，≤30；默认 `30`） |

### `DELETE /api/console/auth/tokens/{token_id}` — 吊销本机模拟令牌

立即删除匹配令牌；不存在也返回200及revoked。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `token_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/console/status` — 读取模拟器状态

裸JSON对象，含runtimeId、channelCount、runningCount、counts、catalog和refreshHz。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `GET /api/console/channels` — 列出通道

裸JSON数组；包含pointId、设备信息、配置、running、lastValue、lastEmittedAt和emitCount。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `PATCH /api/console/channels/{point_id}` — 修改通道配置

部分更新，未知字段422；null字段忽略。配置会保存，运行开关不会在重启后自动恢复。模式限制及数值约束见 docs/api/README.md。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `point_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `mode` | 否 | `string`（可为 null） |
| `center` | 否 | `number`（可为 null） |
| `amplitude` | 否 | `number`（可为 null） |
| `periodSec` | 否 | `number`（可为 null） |
| `booleanValue` | 否 | `boolean`（可为 null） |
| `trueProbability` | 否 | `number`（可为 null） |
| `periodSamples` | 否 | `integer`（可为 null） |
| `sampleCount` | 否 | `integer`（可为 null） |
| `participatesInAll` | 否 | `boolean`（可为 null） |
| `deriveFromWaveform` | 否 | `boolean`（可为 null） |

### `POST /api/console/channels/{point_id}/start` — 启动单个通道

返回通道对象；重复启动不另建采样段。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `point_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

### `POST /api/console/channels/{point_id}/stop` — 停止单个通道

返回通道对象；v2随后可能读到标记过期的缓存。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `point_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

### `POST /api/console/start-all` — 启动参与全部运行的通道

仅启动participatesInAll=true的通道，返回状态对象。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `POST /api/console/stop-all` — 停止全部运行通道

停止所有运行通道，不受participatesInAll限制，返回状态对象。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `POST /api/console/catalog/sync` — 从外部同步目录

baseUrl只允许无凭据、路径、查询和片段的HTTP(S)基地址；请求其/api/v2/twin。不携带Bearer、不使用环境代理、不跟随重定向。因此不能直接同步需要Bearer的正式来源；失败可能422或502。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`502` 外部目录请求失败

**JSON 请求体**

| 字段 | 必填 | 类型与约束 |
| --- | --- | --- |
| `baseUrl` | 是 | `string`（长度 1～300） |

### `POST /api/console/catalog/reset` — 恢复默认归档目录

替换当前目录并删除catalog.json缓存；会改变runtimeId。修改前自行保存需要的自定义目录。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

## 旧版兼容

### `GET /api/v1/bootstrap` — 读取旧版目录

兼容层裸JSON；含runtimeId及各测点能力链接，不等同v2四级目录。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `GET /api/v1/health` — 读取旧版健康

兼容层裸JSON；固定ok/healthy=true，不代表硬件就绪。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `GET /api/v1/discovery` — 读取旧版能力

按当前目录汇总能力。至少一个测点支持时为 true，逐点查看 bootstrap 的 access。默认 v2 目录的 history 和 realtime 均为 false。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

### `GET /api/v1/modules/{module_id}/latest` — 读取旧版模块数据

返回timestamp/values/source；未启动的通道不在values中。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `module_id` | path | 是 | `string` | 资源标识；从对应列表或创建响应获取。 |

### `GET /api/v1/points/{point_id}/latest` — 读取旧版测点

时间字段为timestamp，未知或没有当前数据404。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `point_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

### `GET /api/v1/points/{point_id}/history` — 读取旧版模拟历史

start/end需带时区，区间为正且不超过24小时；limit为1至5000。仅access.history=true的非波形测点支持；根据本进程采样段按秒重建，不是历史数据库。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `point_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |
| `start` | query | 是 | `string` | — |
| `end` | query | 是 | `string` | — |
| `limit` | query | 否 | `integer`（范围 ≥1，≤5000；默认 `5000`） | — |

### `GET /api/v1/points/{point_id}/waveform` — 读取旧版波形

返回pointId/samples/frameId/timestamp/source；无帧404，不支持波形422。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）；`422` Validation Error；`404` 资源不可用

**请求参数**

| 参数 | 位置 | 必填 | 类型与约束 | 说明 |
| --- | --- | --- | --- | --- |
| `point_id` | path | 是 | `string` | 使用目录返回的标识并按URL路径编码；不要以label或pointId元数据替代signalId。 |

### `POST /api/v1/realtime-tickets` — 获取旧版实时票据

返回ticket/expiresInS=30；一次性，仅用于WebSocket，不能代替v2 Bearer。

- **认证**：本机控制台/旧兼容接口不受v2认证中间件保护
- **状态码**：`200` 成功（完整字段见 openapi.json / examples.json）

---

## 附录：`laser.840.start.v1` 可覆盖参数表（自动提取）

> 以下 31 项参数直接从 `tools/kuyuan_simulator/tasks.py:parameter_schema()` 提取。`laser.840.stop.v1` 不接受任何非空参数覆盖。
> 额外跨字段约束：`doublingLock.lockThresholdPeakFraction.0 < doublingLock.lockThresholdPeakFraction.1`。

| 参数键 (`key`) | 名称 | 类型 | 默认值 | 约束 / 可选值 | 单位 |
| --- | --- | --- | --- | --- | --- |
| `roles.1844-seed.targetA` | 种子源目标电流 | `number` | `6.5` | `0.1`～`60`（步长 `0.1`） | A |
| `roles.1844-amp.targetA` | 1844放大器目标电流 | `number` | `10.5` | `0.1`～`60`（步长 `0.1`） | A |
| `roles.1544-amp.targetA` | 1544放大器目标电流 | `number` | `13` | `0.1`～`60`（步长 `0.1`） | A |
| `doublingLock.mode` | 锁定模式 | `enum` | `relock` | `relock` / `lock` / `scan` | — |
| `doublingLock.sweepRangeVpp` | 扫描范围 | `number` | `0.5` | `0`～`6`（步长 `0.001`） | Vpp |
| `doublingLock.lockThresholdPeakFraction.0` | 峰顶比例下限 | `number` | `0.2` | `0.01`～`0.99`（步长 `0.01`） | — |
| `doublingLock.lockThresholdPeakFraction.1` | 峰顶比例上限 | `number` | `0.5` | `0.01`～`0.99`（步长 `0.01`） | — |
| `autoLock.enabled` | 自动锁定 | `boolean` | `True` | `true` / `false` | — |
| `autoLock.sweepTimeoutS` | 扫描超时 | `number` | `30` | `1`～`120`（步长 `1`） | s |
| `autoLock.lockTimeoutS` | 锁定超时 | `number` | `30` | `1`～`120`（步长 `1`） | s |
| `autoLock.confirmSeconds` | 确认时间 | `number` | `2` | `0`～`30`（步长 `0.5`） | s |
| `lockCheck.requireIsLock` | 要求锁定读回 | `boolean` | `True` | `true` / `false` | — |
| `lockCheck.errorPpMaxV` | 误差峰峰值上限 | `number` | `null` | `0`～`10`（步长 `0.01`）；可为 `null` | V |
| `doublingLock.lockThresholdMv` | 固定锁定阈值 | `number` | `null` | `0`～`10000`（步长 `1`）；可为 `null` | mV |
| `precilock.enterSweepMode` | 锁定前进入扫描 | `boolean` | `True` | `true` / `false` | — |
| `precilock.fastGain` | 快反馈增益 | `number` | `1000` | `0`～`16000`（步长 `1`） | — |
| `precilock.slowGain` | 慢反馈增益 | `number` | `1000` | `0`～`60000`（步长 `1`） | — |
| `precilock.pip` | PIP档位 | `enum` | `Shorted` | `Shorted` / `10kHz-100kHz` / `3.3kHz-33kHz` / `1kHz-10kHz` / `330Hz-3.3kHz` / `100Hz-1kHz` / `33Hz-330Hz` / `10Hz-100Hz` / `3.3Hz-33Hz` | — |
| `precilock.diff` | 微分档位 | `enum` | `Shorted` | `Shorted` / `1MHz` / `330kHz` / `100kHz` / `33kHz` / `10kHz` / `3.3kHz` / `1kHz` | — |
| `precilock.int` | 积分档位 | `enum` | `Shorted` | `Shorted` / `10kHz` / `3.3kHz` / `1kHz` / `330Hz` / `100Hz` / `33Hz` | — |
| `precilock.intPure` | 纯积分 | `boolean` | `False` | `true` / `false` | — |
| `precilock.arb` | 超慢PIP | `enum` | `Shorted` | `Shorted` / `0.3-15Hz` / `1-50Hz` / `3-150Hz` | — |
| `precilock.fastReverse` | 快反馈极性 | `enum` | `x1` | `x1` / `x-1` | — |
| `precilock.slowReverse` | 慢反馈极性 | `enum` | `x1` | `x1` / `x-1` | — |
| `precilock.modFreq` | 调制频率 | `number` | `100` | `0`～`20000`（步长 `1`） | kHz |
| `precilock.modPhase` | 调制相位 | `number` | `0` | `0`～`360`（步长 `1`） | ° |
| `precilock.modIntensity` | 调制幅度 | `number` | `0` | `0`～`1023`（步长 `1`） | — |
| `precilock.errorOffset` | 误差偏置（8000为0V） | `number` | `8000` | `0`～`16000`（步长 `1`） | raw |
| `precilock.fastOutput` | 快反馈输出上限 | `number` | `0` | `0`～`5`（步长 `0.001`） | V |
| `precilock.slowOutput` | 慢反馈输出上限 | `number` | `0` | `-1`～`5`（步长 `0.001`） | V |
| `sequencePolicy.stepIntervalS` | 动作最小写入间隔 | `number` | `1` | `0.1`～`10`（步长 `0.1`） | s |
