# TwinCore 酷原模拟器 API 开发手册

> 本文档面向需要对接酷原（Kuyuan）协议的后端与客户端开发者，基于 `tools/kuyuan_simulator/` 当前源码编写。
> 本文描述的是**本机模拟器**的实际行为；如需核对真实酷原服务的上游原始规范，请参阅 [上游酷原 API 接入资料](../integrations/kuyuan-api/README.md)。

## 配套文档

| 文件 | 用途 |
| --- | --- |
| 本文档 | 核心概念、数据模型、认证权限、任务状态机、错误处理与兼容边界 |
| [逐接口参考](REFERENCE.md) | 全部 51 个 HTTP 路由的方法、参数、请求体与状态码速查 |
| [openapi.json](openapi.json) | OpenAPI 3.1 规范文件（可直接导入 Apifox、Postman 等接口工具） |
| [examples.json](examples.json) | 隔离实测捕获的完整 JSON 响应与 SSE 帧示例 |
| [模拟器原理与控制台指南](../simulator-guide.md) | 通道配置、设备故障注入、任务场景模拟与默认信号基线 |

---

## 1. 基础约定与版本说明

| 项目 | 说明 |
| --- | --- |
| 默认监听地址 | `http://127.0.0.1:8790` |
| Web 控制台 | `GET /` |
| 主要业务 API 前缀 | `/api/v2` |
| 鉴权策略版本 | `2.1` |
| FastAPI 应用版本 | `2.1.0` |
| 在线文档页 | 未启用（`/docs` 与 `/redoc` 不开放）；服务原生 Schema 位于 `/openapi.json` |

**版本标识说明**：`/api/v2` 是接口路径，`2.1` 是鉴权策略版本，`2.1.0` 是应用版本——**不存在 `/api/v2.1` 路径**。此外，本目录下的 `docs/api/openapi.json` 在原生 Schema 基础上补充了认证、动态请求体、幂等头和响应说明，不会改变运行服务的原生 `/openapi.json`。

**通用编码约定**：
- HTTP 请求与响应统一使用 UTF-8 编码的 JSON；SSE 推送使用 `text/event-stream`。
- 路径参数（尤其是包含 `:` 的 `signalId`）需按 URL 路径编码，查询参数由客户端做标准转义。
- 时间戳统一采用带时区的 ISO 8601 UTC 格式（例如 `2026-11-27T02:00:00Z`）。

---

## 2. 快速上手：目录发现与测点读取

按根目录 [README.md](../../README.md) 启动模拟器后，可在 PowerShell 中运行以下最小闭环（使用内置公开模拟令牌）：

```powershell
$base = 'http://127.0.0.1:8790'
$headers = @{ Authorization = 'Bearer simulator-read-token' }

# 1. 访问入口，并跟随 links.twin 获取完整四级目录
$entry = Invoke-RestMethod "$base/api/v2" -Headers $headers
$twin  = Invoke-RestMethod ($base + $entry.links.twin) -Headers $headers

# 2. 启动模拟器采集通道（仅限本机模拟器控制台）
Invoke-RestMethod "$base/api/console/start-all" -Method Post | Out-Null

# 3. 从目录中动态选取第一个数值型测点，进行批量读取
$signals = @(
    $twin.data.systems |
        ForEach-Object { $_.modules } |
        ForEach-Object { $_.devices } |
        ForEach-Object { $_.signals }
)
$point = $signals | Where-Object { $_.valueType -eq 'number' } | Select-Object -First 1
$ids   = [uri]::EscapeDataString($point.signalId)

$result = Invoke-RestMethod "$base/api/v2/signals?ids=$ids" -Headers $headers
$result.data.items | ConvertTo-Json -Depth 10
```

> **新后端推荐采集闭环**：
> `读取入口 /api/v2` → `跟随 links.twin 导入目录` → `持久化对象树与测点映射` → `定时批量轮询 /api/v2/signals?ids=...` → `按 signalId 匹配并校验 ok / quality / stale / at` → `落库样本与最新状态`。
>
> 注意：如果读取的测点是**波形派生统计量**，必须确保其源波形通道也处于运行状态；批量接口返回 HTTP 200 并不代表所有测点都成功，需逐项检查 `ok` 字段。

---

## 3. 认证与权限

### 3.1 两种目录认证模式

模拟器通过环境变量 `KUYUAN_SIMULATOR_DIRECTORY_AUTH` 控制 `/api/v2` 的只读接口认证策略：

- **`none`（默认）**：允许匿名 `GET` 读取入口、目录、健康、信号、操作及计划。但 `/api/v2/runs*`、`/api/v2/test*` 以及所有 v2 写请求仍强制要求 Bearer 认证。
  - **注意**：即使在 `none` 模式下，只要请求携带了 `Authorization` 头，中间件就会严格校验，无效令牌将直接返回 `401`，不会回退为匿名访问。
- **`bearer`（推荐联调模式）**：所有 `/api/v2` 接口均强制要求有效 Bearer 令牌，贴近生产环境的 v2.1 鉴权策略。

开启严格模式：

```powershell
$env:KUYUAN_SIMULATOR_DIRECTORY_AUTH = 'bearer'
.\scripts\start-simulator.ps1
```

### 3.2 权限（Scope）矩阵

| 请求场景 | 所需 Scope |
| --- | --- |
| v2 普通读取（目录、信号、健康、操作、计划）、任务查询 | `operations:read`（`none` 模式下普通匿名 GET 除外） |
| 创建、推进或取消任务 | `operations:execute` |
| 创建任务时携带非空 `parameters` 参数覆盖 | 额外需要 `operations:parameters` |
| 单动作执行（传 `actionId`）或推进下一动作（`POST /next`） | 额外需要 `operations:step` |
| 受控调试模式查询（`GET /api/v2/test*`） | `test:read` |
| 受控调试模式写命令（`POST /api/v2/test/*/commands`） | `test:execute` |

### 3.3 内置静态令牌与动态令牌

模拟器启动时默认注册三个公开测试令牌，可通过环境变量覆盖（三者值必须互不相同，且严禁填入真实生产密钥）：

| 环境变量 | 默认值 | 默认授予 Scope |
| --- | --- | --- |
| `KUYUAN_SIMULATOR_DIRECTORY_TOKEN` | `simulator-directory-token` | `operations:read` |
| `KUYUAN_SIMULATOR_READ_TOKEN` | `simulator-read-token` | `operations:read` |
| `KUYUAN_SIMULATOR_EXECUTE_TOKEN` | `simulator-execute-token` | 全部 6 个 Scope |

> **实现提示**：按当前代码实现，`simulator-directory-token` 与 `simulator-read-token` 均授予 `operations:read`，两者都可以读取任务记录；令牌名称中的“目录”字样不构成额外的任务隔离规则。

**动态令牌与模块隔离（`allowedModules`）**：
- 可通过 `POST /api/console/auth/tokens` 签发临时令牌，需指定 `actorId`、`scopes` 与 `allowedModules`（不允许为空或 `*`），有效期默认且最长 30 天（按模拟器时钟计算），仅保存在内存中，重启后失效。
- 任务取消（`cancel`）和单步推进（`next`）按 **`actorId`** 校验原调用方，而非比对令牌字符串，因此同一 `actorId` 轮换新令牌后可无缝继续操作。
- `allowedModules` 匹配目录中的 `moduleId` 或 `device.group`。当前对目录、信号和操作列表生效，但健康聚合与任务列表未做完整逐模块过滤，请勿将其视为生产级多租户隔离。

### 3.4 请求追踪与控制台安全边界

- **请求编号（`X-Request-ID`）**：v2 接口支持客户端传入 `X-Request-ID`（最长 128 字符，仅允许字母、数字及 `._:-`，不合规则由服务端重新生成），并在响应头回传。响应体中该编号可能位于 `meta.requestId` 或顶层 `requestId`，客户端做日志关联时应优先读取响应头。
- **本机控制台边界**：`/api/console/*`、`/api/v1/*` 与 `/openapi.json` 不受 v2 Bearer 中间件保护。控制台可读取明文模拟令牌并修改设备状态，设计前提是**仅监听本机回环地址**。

---

## 4. 对象树与采样模型

### 4.1 四级目录结构

目录通过 `GET /api/v2` 或 `GET /api/v2/twin` 返回，呈四级树形结构：

```text
data.systems[]                 # 系统（systemId）
  └─ modules[]                 # 模块（moduleId）
       └─ devices[]            # 设备端点（deviceId）
            └─ signals[]       # 测点（signalId / signal）
```

> **为什么拿到入口后仍要访问 `links.twin`？**
> 入口 `/api/v2` 虽然也内嵌了对象树，但批量测点查询模板（`links.signalsBatch`）只出现在 `/api/v2/twin` 的顶层 `links` 中。客户端应遵循“入口发现 → 跟随 `links.twin`”的约定，且不要硬编码系统、设备或测点数量（默认归档为 2 系统、6 模块、11 端点、189 测点，但自定义 `catalog.json` 会覆盖该结构）。

关键字段说明：

| 字段 | 含义与注意事项 |
| --- | --- |
| `signalId` | 测点全局查询标识（通常为 `deviceId:signal`），后续查询必须原样使用 |
| `pointId` | 上游附加元数据，**不能替代 `signalId`** |
| `dataType` | 数据形态：`scalar`（标量）或 `waveform`（波形） |
| `valueType` | 值类型：`number`、`boolean` 或 `waveform`（注意：`scalar` 可能是布尔值） |
| `unit` / `label` | 单位与展示名称，不可作为唯一主键 |
| `enum` / `enumCode` | 可选的枚举值标签与编码映射 |
| `precision` / `range` / `role` | 可选的精度、量程与角色元数据 |
| `connectionState` | 设备连接状态：`running`、`disconnected` 或 `error` |
| `state` | 固定为 `registered`，**仅代表已登记，不代表设备在线** |

### 4.2 统一响应信封

`/api/v2` 的成功响应统一采用 `{data, links, meta}` 结构：

```json
{
  "data": {},
  "links": {},
  "meta": {
    "requestId": "example-request",
    "apiVersion": "2",
    "generatedAt": "2026-11-27T02:00:00Z"
  }
}
```

> 例外：受控调试接口（`/api/v2/test*`）的 `meta` 不包含 `generatedAt`；控制台（`/api/console/*`）与旧版（`/api/v1/*`）直接返回裸 JSON 对象或数组，不使用信封。

### 4.3 单点与批量测点读取

- **单点读取**：`GET /api/v2/signals/{signal_id}`
- **批量读取**：`GET /api/v2/signals?ids=id1,id2,...`
  - `ids` 字符串最长 2000 字符；服务端按逗号拆分、保序去重后最多允许 **50 项**，**不会裁剪首尾空格**。
  - 返回 `data.count` 与 `data.items[]`，成功项的采样字段平铺在 item 中，并带有 `signalId` 和 `ok`。
  - **按 `signalId` 关联结果**，不要依赖数组下标。部分测点失败时整体仍返回 HTTP 200（失败项 `ok: false` 并附带 `error`）；但只要任一测点超出当前令牌的 `allowedModules`，整批直接返回 `403`。

核心采样字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `value` | `number \| boolean \| null` | 当前值；波形测点在普通接口中为 `null`（需看 `preview`） |
| `at` | `string` | 原始采样时间；返回旧缓存时保留原采样时间，不伪造当前时间 |
| `quality` | `string` | 数据质量：`good`、`stale` 或 `bad` |
| `stale` | `boolean` | 是否为过期缓存（注意：`bad` 质量缓存的 `stale` 可能为 `false`） |
| `preview` | `object` | 波形测点摘要（`count` / `min` / `max` / `mean`），不是完整曲线 |
| `simulated` | `boolean` | 标识该数据来自本机模拟器 |

**数据有效性判断与缓存规则**：
- `false` 和数值 `0` 均为有效读数；缺失值（`null` 或读取失败）绝不能转换成 `0`。
- 判断有效采样需综合检查 `ok`、`valueType`、`quality`、`stale` 和 `at`；即使 `quality == "good"`，客户端也应自行记录接收时间并做新鲜度校验。
- 通道停止或设备离线/注入 `stale_data` 时，若内存中存在历史采样，会返回 `quality: "stale"` 的旧缓存；注入 `bad_quality` 时返回 `quality: "bad"` 的旧值；注入 `no_data` 或从未采集过样本时，直接返回不可用，不借用缓存。
- 摘要缓存上限 5000 条、完整波形帧缓存上限 32 条，均仅存内存，重启清空。

### 4.4 完整波形读取

`GET /api/v2/signals/{signal_id}/waveform` 返回完整采样数组 `samples`、`at`、`unit`、`sampleRate`、`frameId` 以及统计对象 `analysis`（含 `peak`、`peakIndex`、`minimum`、`maximum`、`peakToPeak`、`mean`、`sampleCount`）。

- 当前模拟器中 `sampleRate` 恒为 `null`，`frameId` 为本地生成的帧编号。采样率未知时，前端应以采样点索引作为横轴绘图，**不要伪造时间轴（秒）**。
- 普通摘要读取与完整波形读取是两次独立请求，不保证对应同一帧；设备故障时可能返回缓存旧帧，同样需检查 `quality`、`stale` 与 `at`。

---

## 5. 异步操作与任务执行

模拟器内置两个 840 激光器示例操作（所属系统均为 `ultrastable-cavity`）：
- `laser.840.start.v1`：启动流程（4 个阶段、12 个动作、31 项可配参数）
- `laser.840.stop.v1`：关闭流程（4 个阶段、8 个动作、禁止参数覆盖）

> 客户端必须从服务端计划动态渲染阶段、动作与参数，**严禁硬编码动作顺序或数量**。

### 5.1 标准执行流程

```text
GET /api/v2/operations                         # 1. 查询可用操作
  └─► GET /api/v2/operations/{id}/plan         # 2. 获取计划并核对 planRevision
        └─► POST /api/v2/operations/{id}/runs  # 3. 携带 Idempotency-Key 与 expectedPlanRevision 创建任务 (202)
              ├─► GET /api/v2/runs/{runId}               # 4a. 轮询任务状态
              ├─► GET /api/v2/runs/{runId}/observation   # 4b. 获取详细观测快照
              ├─► GET /api/v2/runs/{runId}/stream        # 4c. 订阅 SSE 实时推送
              └─► GET /api/v2/runs/{runId}/report        # 5. 获取结构化执行报告 (run-report.v1)
```

以下 PowerShell 示例演示了在本机模拟器上完成一次**单动作任务**的完整过程（`prepare` 接口会复位模拟设备状态，仅用于本机演示）：

```powershell
$base    = 'http://127.0.0.1:8790'
$headers = @{ Authorization = 'Bearer simulator-execute-token' }

# 1. 准备 840 演示环境（将相关模拟设备置为待启动状态并开启 27 个必需测点）
Invoke-RestMethod "$base/api/console/demo/840/prepare" -Method Post | Out-Null

# 2. 获取启动计划与 planRevision
$op   = "$base/api/v2/operations/laser.840.start.v1"
$plan = (Invoke-RestMethod "$op/plan" -Headers $headers).data

# 3. 构造单动作执行请求（省略 actionId 则执行全流程）
$body = @{
    systemId             = 'ultrastable-cavity'
    expectedPlanRevision = $plan.planRevision
    actionId             = $plan.actions[0].actionId
    reason               = '本机单动作联调'
} | ConvertTo-Json -Depth 10

$writeHeaders = $headers.Clone()
$writeHeaders['Idempotency-Key'] = [guid]::NewGuid().ToString()

# 4. 提交任务（HTTP 202 仅代表受理，需随后查询任务状态）
$accepted = Invoke-RestMethod "$op/runs" -Method Post -Headers $writeHeaders `
    -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body))

Invoke-RestMethod ($base + $accepted.links.self) -Headers $headers
```

### 5.2 参数覆盖、幂等与并发控制

- **参数覆盖**：使用点分隔的原始参数键（如 `doublingLock.sweepRangeVpp`），完整参数元数据见 `openapi.json` 的 `x-parameter-catalog` 或 `GET /plan` 响应。注意：`GET /plan` 的 `parameters` 是 JSON 编码后的查询字符串，而 `POST /runs` 的 `parameters` 是 JSON 对象，两者必须一致；关闭操作不接受非空参数覆盖。
- **计划版本校验（`planRevision`）**：`planRevision` 根据执行定义与有效参数稳定计算（不含实时 `before` 读数）。若提交时返回 `409 plan_revision_conflict`，必须重新拉取并人工/程序核对新计划，**不得自动替换版本重试**。
- **幂等键（`Idempotency-Key`）**：`POST /runs` 和 `POST /runs/{id}/next` 必须携带 1～128 字符的幂等键，按 `actorId` 隔离：
  - 同一 `actorId` + 同一键 + 相同请求体 → 返回原任务（适合网络超时后的安全重试）。
  - 同一 `actorId` + 同一键 + 不同请求体 → 返回 `409 idempotency_conflict`。
  - 提交返回 `202` 仅表示受理，超时后应用原键核对，切勿更换新键盲目重发。
- **互斥并发**：同一时刻只允许一个产生设备动作的活动任务，否则新任务返回 `409 device_busy`。

### 5.3 任务状态机、单步推进与取消

| 类别 | 状态值 |
| --- | --- |
| 活动态 | `queued`、`running`、`cancellation_requested` |
| 终态 | `succeeded`、`failed`、`blocked`、`cancelled`、`manual_recovery_required` |

- **进度语义**：`GET /runs/{id}` 返回 `progress`、`phases`、`nextAction` 等。全流程任务的 `progress.total` 按**阶段数**计数（非动作总数）；单动作任务 `total = 1`。
- **单步推进（`POST /runs/{id}/next`）**：仅在上一单动作任务处于 `succeeded` 状态时，由原 `actorId` 携带新 `Idempotency-Key` 发起，系统会创建一个新 `run` 并继承原 `systemId`、计划版本及参数（不会静默切到新计划）。全流程任务不支持此接口。
- **协作式取消（`POST /runs/{id}/cancel`）**：仅原 `actorId` 可调用，先将状态置为 `cancellation_requested`，后台执行器随后确认进入 `cancelled`。返回 HTTP 200 不代表已停止，且**不是硬件急停，也不会自动回滚已变更的设备状态**。
- **观测与报告**：
  - `GET /runs/{id}/observation` 返回 `run`、`steps`、`focus`、`lastCompleted` 与 `pollAfterMs`。若观测服务暂时返回 `503`，不代表后台任务已停止。
  - `GET /runs/{id}/result` 与 `GET /runs/{id}/report` 为同一实现，返回 `run-report.v1` 结构，任务未结束时也可读取当前阶段回执。
- **重启行为**：任务与幂等记录持久化在运行目录的 `tasks.json` 中（不含令牌）。模拟器重启时，所有未结束的活动任务会被标记为 `failed`（`backend_restarted`），不会自动重放设备动作。

### 5.4 SSE 实时观测流

`GET /api/v2/runs/{run_id}/stream` 需携带 Bearer 令牌，响应类型 `text/event-stream`，约每秒推送一帧完整观测快照，任务进入终态后服务端主动关闭流：

```text
retry: 2000
id: run-example:1
event: observation
data: {"data":{"run":{"status":"running"}},"links":{},"meta":{...}}
```

- 断线重连携带 `Last-Event-ID` 仅延续事件序号并在首帧标注 `resumed`，**不保证补发断线期间遗漏的帧**；如需补全历史事件，请调用 `GET /api/v2/runs/{run_id}/events?cursor=...`。
- 浏览器原生 `EventSource` 无法自定义 `Authorization` 请求头，前端需改用 `fetch` 流式读取或支持自定义请求头的 SSE 客户端库。

---

## 6. 错误处理与重试策略

### 6.1 错误响应格式

由于涵盖自定义中间件、任务引擎和 FastAPI 参数校验，客户端应兼容以下错误信封结构：

1. **标准业务/中间件错误**：`{"error": {"code": "...", "message": "...", "details": [], "retryable": false}, "requestId": "..."}`（任务或采样接口可能额外附带 `meta`）。
2. **FastAPI 校验或简单异常**：`{"detail": [...]}` 或 `{"detail": "..."}`。
3. **批量测点单项失败**：整体 HTTP 200，`data.items[]` 中失败项为 `ok: false` 并带有局部 `error`。

### 6.2 常见状态码与处理建议

| HTTP | 常见 `error.code` | 建议处理方式 |
| --- | --- | --- |
| `401` | `authentication_required`、`invalid_credentials` | 检查或更新 Bearer 凭据，**不要自动重试** |
| `403` | `forbidden`、`module_forbidden`、`task_dispatch_disabled`、`test_ip_denied`、`test_device_denied` | 核对 Scope、模块白名单、下发开关或来源 IP，**不要自动重试** |
| `404` | `signal_unavailable`、`operation_not_found`、`run_not_found`、`device_not_found`、`test_mode_disabled` | 检查资源 ID、通道是否已启动或调试模式开关 |
| `409` | `plan_confirmation_required`、`plan_revision_conflict` | 重新获取计划并核对 `planRevision` 后再提交 |
| `409` | `idempotency_conflict`、`device_busy`、`step_not_complete`、`step_complete`、`plan_revision_missing` | 按具体冲突原因调整状态或幂等键，勿盲目重试 |
| `422` | `invalid_parameters`、`invalid_request`、`invalid_scope`、`invalid_status`、`invalid_cursor`、`unsupported_execution_mode`、`demo_points_missing`（或 `detail`） | 修正请求参数或 JSON 结构 |
| `429` | `rate_limited` | 严格按响应头 `Retry-After`（秒）退避后重试 |
| `502` | `detail` | 仅见于控制台目录同步时请求上游失败 |
| `503` | `credentials_not_configured`、`observation_unavailable` | 区分“服务端未配置凭据”与“观测暂时不可用”（后者不代表任务停止） |

> **模式差异提示**：提交任务时若缺失 `expectedPlanRevision`，在 `none` 模式下通常由请求模型校验返回 `422`，而在 `bearer` 模式下可能先被中间件拦截并返回 `409 plan_confirmation_required`。客户端不应强依赖单一错误顺序。

---

## 7. 模拟器与真实酷原 API 的差异

在本地基于模拟器开发完成后，切换到真实酷原服务（`http://<host>:8871/api/v2`）前请务必核对以下差异：

| 维度 | 本机模拟器 | 真实酷原服务（参考上游 v2.1 约束） |
| --- | --- | --- |
| 目录默认认证 | 默认免认证（`none`），需设环境变量才启用 `bearer` | `8871` 端口始终强制 Bearer 认证 |
| 数据与设备状态 | 本地数学模型生成，`hardwareReady` 恒为 `false` | 真实硬件采集与执行状态 |
| 支持的操作与执行模式 | 仅 `laser.840.start.v1` / `stop.v1`；不支持 `statePreview`、`skipCompleted`、`fromActionId` | 以上游实际下发的操作列表和能力声明为准 |
| 受控调试（Test Mode） | 默认关闭；开启后仅支持模拟 `precilock-*` 的 `set_sweeping_range` | 需严格遵循上游隔离环境与调试命令约束 |
| 令牌管理接口 | 控制台 `/api/console/auth/tokens` 仅内存存储，重启失效 | 上游管理端口 `127.0.0.1:8768` 持久化签发与吊销 |
| `allowedModules` 映射 | 按 `moduleId` 或 `device.group` 匹配 | 上游真实的 `cavity` / `laser` 分类映射需联调确认 |
| 控制台目录同步 | `POST /api/console/catalog/sync` 不发送 Bearer、不走代理、不跟随重定向，**无法直接同步需要 Bearer 的真实酷原服务** | 生产后端需自行实现带 Bearer 认证的目录导入 |

---

## 8. 旧版 v1 兼容接口与 WebSocket

新后端开发请统一使用 `/api/v2`。本模拟器保留 `/api/v1/*` 仅用于兼容历史接口：

- `/api/v1/*` 不使用 `{data, links, meta}` 信封，直接返回裸 JSON，且使用 `pointId` 和 `timestamp`。
- 默认 v2 目录转换到 v1 后，测点的 `access.history` 和 `access.realtime` 默认关闭（`v1/discovery` 的静态能力声明不代表单个测点已开启）。
- `GET /api/v1/points/{point_id}/history` 仅对允许历史的非波形测点有效，按本进程内的采样段按秒重建（带时区正区间最长 24 小时，`limit` 最大 5000），不是真正的历史数据库；`/api/v2` 不提供历史查询接口。

**WebSocket 实时订阅协议**（不包含在 OpenAPI HTTP 路由中）：

1. 调用 `POST /api/v1/realtime-tickets` 获取一次性票据：`{"ticket": "...", "expiresInS": 30}`。
2. 30 秒内连接 `ws://127.0.0.1:8790/api/v1/realtime?ticket=<ticket>`（票据仅可消费一次）。
3. 建连后 10 秒内发送订阅 JSON：`{"type": "subscribe", "pointIds": ["..."], "moduleIds": []}`（`pointIds` 最多 5000 项）。
4. 服务端仅接受已存在且 `access.realtime = true` 的测点，返回 `subscribed`（含 `acceptedPoints`），随后约按 `1 / refreshHz` 秒推送 `update` 或 `heartbeat`。
5. `update` 携带 `runtimeId`、`sequence`、`values`、`source`。若目录重置导致 `runtimeId` 变化，服务端会推送 `resync.required` 并关闭连接，客户端需重新获取目录与票据。
6. 票据无效/过期或订阅非法时以状态码 `1008` 关闭；该通道不保证历史消息补发。

---

## 9. 离线文档生成与验证

当 `tools/kuyuan_simulator/` 路由或模型发生变更时，请在项目根目录重新生成离线 OpenAPI、逐接口参考与实测示例，并运行回归测试：

```powershell
.\.venv\Scripts\python.exe scripts/build-api-docs.py
.\.venv\Scripts\python.exe scripts/capture-api-examples.py
.\.venv\Scripts\python.exe -m pytest tests -q
```

- 上述脚本均在临时目录中使用隔离实例执行，不会启动监听端口，也不会访问外部服务。
- `build-api-docs.py` 会校验路由完整性、`operationId` 唯一性与本地 Schema 引用，并在 `openapi.json` 的 `x-source-sha256` 中记录源码指纹；新增路由若未补充文档注释将自动报错。
