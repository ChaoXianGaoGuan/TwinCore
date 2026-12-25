# TwinCore 酷原模拟器 API 开发指南

本文档面向接入 TwinCore 本地模拟器的后端与测试开发者，直接提炼自 `tools/kuyuan_simulator/` 源码与回归测试契约。

[openapi.json](openapi.json) 以 `x-source-sha256` 记录模拟器源码摘要。复核时只把各个 Python 文件的 CRLF 转成 LF，保留其余字节，避免不同系统的检出换行造成误差。

- **逐接口速查与 31 项启动参数字典**：见自动生成的 [逐接口参考](REFERENCE.md)。
- **机器可读契约与实跑样本**：见 [openapi.json](openapi.json) 与 [examples.json](examples.json)。
- **设备模型、默认工况与真实线上差异**：见 [模拟器内部原理与兼容范围](../simulator-internals.md)。

---

## 1. 服务约定与地址

| 项目 | 值 |
| --- | --- |
| 默认监听地址 | `http://127.0.0.1:8790`（仅允许回环地址） |
| 业务 API 根路径 | `/api/v2`（应用版本 `2.1.0`，鉴权策略 `2.1`；**不存在 `/api/v2.1` 路径**） |
| 本地控制台与 Web UI | `/` 与 `/api/console/*`（不受 v2 鉴权中间件拦截） |
| 原生 OpenAPI Schema | `/openapi.json`（服务默认关闭 `/docs` 与 `/redoc` 交互页） |
| 编码与时间格式 | 请求/响应均为 UTF-8 JSON；SSE 为 `text/event-stream`；时间统一为 ISO-8601 UTC（`Z` 结尾） |

> 路径中的 `signalId` / `pointId` 若包含冒号等特殊字符，客户端应按标准 URL 路径编码传输；后端会自动 `unquote`。

### 统一响应信封（`/api/v2/*`）

- **成功响应**：`{ "data": ..., "links": { ... }, "meta": { "requestId": "...", "apiVersion": "2", "generatedAt": "..." } }`，并附带 `X-Request-ID` 响应头。
- **失败响应**：`{ "error": { "code": "...", "message": "...", "details": [], "retryable": false }, "requestId": "...", "meta": ... }`（部分由鉴权中间件直接拦截的响应不含 `meta`，但始终包含顶层 `error`、`requestId` 与 `X-Request-ID` 响应头）。
- **控制台与旧版 v1 接口**：返回裸 JSON 对象或数组，不套 v2 信封。

---

## 2. 最小可运行闭环（Quickstart）

以下以 `bearer` 模式（生产对齐）演示从**目录发现 → 遥测采集 → 840 光路启动任务 → 观测终态**的完整流程（PowerShell）：

```powershell
$Base = "http://127.0.0.1:8790"
$ReadHdr = @{ Authorization = "Bearer simulator-read-token" }
$ExecHdr = @{ Authorization = "Bearer simulator-execute-token" }

# 1. 预处理 840 演示工况（开启相关设备与通道，清空故障）
Invoke-RestMethod -Method Post "$Base/api/console/demo/840/prepare"

# 2. 发现入口与四级目录
$entry = Invoke-RestMethod "$Base/api/v2" -Headers $ReadHdr
$twin  = Invoke-RestMethod "$Base$($entry.links.twin)" -Headers $ReadHdr

# 3. 批量读取测点当前值
Invoke-RestMethod "$Base/api/v2/signals?ids=precilock-com5:is_lock,1-1844:amp_pd1" -Headers $ReadHdr

# 4. 获取 840 启动计划并记录 planRevision
$plan = (Invoke-RestMethod "$Base/api/v2/operations/laser.840.start.v1/plan?systemId=ultrastable-cavity" -Headers $ReadHdr).data

# 5. 提交异步任务（必须带 Idempotency-Key 与 expectedPlanRevision）
$body = @{
    systemId             = "ultrastable-cavity"
    expectedPlanRevision = $plan.planRevision
    reason               = "quickstart demo"
} | ConvertTo-Json
$run = (Invoke-RestMethod -Method Post "$Base/api/v2/operations/laser.840.start.v1/runs" `
    -Headers ($ExecHdr + @{ "Idempotency-Key" = "demo-start-001" }) `
    -ContentType "application/json" -Body $body).data

# 6. 轮询观测快照（或订阅 $run.runId 对应的 /stream SSE）
Invoke-RestMethod "$Base/api/v2/runs/$($run.runId)/observation" -Headers $ReadHdr
```

---

## 3. 认证与中间件拦截流水线（v2.1）

所有 `/api/v2` 及 `/api/v2/*` 请求都会经过 `partner_policy.py` 中间件处理。

### 3.1 两种认证模式

- **`none`（默认）**：`GET`/`HEAD` 目录、健康、信号、波形、操作定义与计划接口允许匿名访问；**但**只要请求访问 `/api/v2/runs*`、`/api/v2/test*`、使用非 `GET`/`HEAD` 方法，或者主动携带了 `Authorization` 头，就会进入完整鉴权流水线。
- **`bearer`（推荐联调）**：启动前设 `KUYUAN_SIMULATOR_DIRECTORY_AUTH=bearer`（或调用 `PATCH /api/console/auth` 实时切换），所有 `/api/v2*` 接口均强制校验 Bearer 令牌。

### 3.2 内置令牌与 Scope 矩阵

系统内置 3 枚本地测试令牌（支持环境变量覆盖，三者值不得重复），也支持通过 `POST /api/console/auth/tokens` 动态签发受限令牌（仅存内存、重启失效，禁止通配 `*` 模块授权，有效期 `0 < expiresInDays <= 30`）：

| Scope | 覆盖能力 |
| --- | --- |
| `operations:read` | 读取目录、信号、波形、操作定义/计划、任务列表/详情/观测/事件/报告/SSE |
| `operations:execute` | 提交任务（`POST /operations/{id}/runs`）、取消任务（`POST /runs/{id}/cancel`） |
| `operations:parameters` | 提交任务时携带非空 `parameters` 参数覆盖 |
| `operations:step` | 提交任务时携带 `actionId`（及预留单步字段）或调用 `POST /runs/{id}/next` |
| `test:read` | 读取 `/api/v2/test` 与 `/api/v2/test/{deviceId}` |
| `test:execute` | 执行 `POST /api/v2/test/{deviceId}/commands` |

> 默认内置令牌权限：`simulator-directory-token` 与 `simulator-read-token` 仅含 `operations:read`；`simulator-execute-token` 含全部 6 个 Scope 且不限制模块。

### 3.3 中间件执行顺序（排障关键）

当请求进入鉴权分支时，中间件严格按以下先后顺序校验并短路返回：

1. **`X-Request-ID` 透传/生成**：若请求头合法（长度 `<= 128`，仅含字母、数字及 `._:-`）则沿用，否则生成 32 位 hex UUID，并写入响应头 `X-Request-ID`。
2. **凭据配置开关**：若控制台关闭了 `credentialsConfigured` → `503 credentials_not_configured`。
3. **Bearer 格式与有效性**：缺少 `Bearer <token>` → `401 authentication_required`；令牌不存在、已吊销或已过期 → `401 invalid_credentials`（均带 `WWW-Authenticate: Bearer`）。
4. **基础 Scope 校验**：
   - `/api/v2/test*`：`GET`/`HEAD` 需 `test:read`，其余需 `test:execute`；
   - `/api/v2/runs*` 或非 `GET`/`HEAD`：写操作需 `operations:execute`，读操作需 `operations:read`；
   - 缺失返回 `403 forbidden`。
5. **测试模式来源 IP 校验**：仅 `/api/v2/test*` 检查客户端 IP 是否命中 `KUYUAN_SIMULATOR_TEST_ALLOWED_CIDRS`，不命中 → `403 test_ip_denied`。
6. **全局模拟限流**：若处于限流窗口 → `429 rate_limited`（`retryable: true`，带 `Retry-After` 秒数响应头）。
7. **模块级权限校验（`allowedModules`）**：对 `/signals*`、`/operations/{id}*`、`/runs/{runId}*` 检查涉及设备是否属于令牌允许的 `moduleId` 或 `device.group`；无权 → `403 module_forbidden`。目录接口（`/api/v2`、`/api/v2/twin`、`/api/v2/operations`）则自动过滤掉未授权模块/设备。
8. **细粒度写操作校验**：
   - `POST /api/v2/operations/{id}/runs`：解析 JSON 对象（非 JSON 对象 → `422 invalid_request`）；含非空 `parameters` 校验 `operations:parameters`；含单步字段校验 `operations:step`；在 **`bearer` 模式**下缺失 `expectedPlanRevision` 会在此直接拦为 `409 plan_confirmation_required`（而在 `none` 模式下会进入路由 Pydantic 校验返回 `422`）。
   - `POST /api/v2/runs/{id}/next`：校验 `operations:step`。

---

## 4. 目录、遥测与波形契约

### 4.1 四级对象树与身份标识

通过 `GET /api/v2` → 跟随 `links.twin` 调用 `GET /api/v2/twin` 获取目录，层级为 `systems[] → modules[] → devices[] → signals[]`：

- **查询身份**：所有信号与波形接口都必须使用 `signalId`（格式 `deviceId:signal`），不要使用元数据字段 `pointId` 替代。
- **在线状态**：设备 `state` 恒为 `registered`（仅表示已登记），真实连接状态看 `connectionState`（`running` / `disconnected` / `error`）。
- **数据类型**：`dataType` 为 `scalar` 或 `waveform`；注意 `scalar` 对应的 `valueType` 可能是 `number` 或 `boolean`。`0` 与 `false` 均是有效读数。

### 4.2 单点、批量与波形语义

- **批量查询（`GET /api/v2/signals?ids=a,b`）**：
  - 自动去重；每批最多 `50` 个 `signalId`，`ids` 总长度不超过 `2000` 字符（超限或空项返回 `422 invalid_parameters`）。
  - **部分失败仍返回 HTTP `200`**：在 `data.items[]` 中按项标记 `ok: true`（成功字段平铺）或 `ok: false`（附带 `error.code = signal_unavailable`）。客户端**必须按 `signalId` 关联结果**。
- **波形摘要 vs 完整波形**：
  - `GET /api/v2/signals/{signalId}` 对波形信号返回 `value: null` 与 `preview`（`count`、`min`、`max`、`mean`）。
  - `GET /api/v2/signals/{signalId}/waveform` 返回完整 `samples[]` 与 `analysis`（`peak`、`peakIndex`、`minimum`、`maximum`、`peakToPeak`、`mean`、`sampleCount`）；`sampleRate` 当前为 `null`。
- **缓存降级与故障语义**：
  - 模拟器为已成功读取过的信号维护 LRU 内存缓存（标量上限 `5000`、波形上限 `32`；目录更换时清空）。
  - 通道停止或设备离线/注入 `stale_data` 时，若命中缓存则返回旧样本（**保留原 `at` 时间戳**，置 `quality: "stale"`, `stale: true`）；注入 `bad_quality` 返回旧样本并置 `quality: "bad"`, `stale: false`；注入 `no_data` 或从未有缓存时返回 `404 signal_unavailable`（批量中 `ok: false`）。

---

## 5. 异步任务执行（840 nm 光路启停）

模拟器内置两项操作：`laser.840.start.v1`（12 动作）与 `laser.840.stop.v1`（8 动作），仅适用于 `systemId = "ultrastable-cavity"`。

### 5.1 计划确认与参数覆盖

1. 调用 `GET /api/v2/operations/{operationId}/plan?systemId=ultrastable-cavity&parameters={...}` 预览计划并获取 `planRevision`（64 位 SHA-256 哈希，由动作定义、阶段、策略与生效参数计算，不含 `before` 实时快照）。
2. `laser.840.start.v1` 支持 31 项可覆盖参数（完整类型、默认值与步长见 [REFERENCE.md 附录](REFERENCE.md#附录laser840startv1-可覆盖参数表自动提取)），提交非空 `parameters` 需 `operations:parameters` 权限，且满足 `doublingLock.lockThresholdPeakFraction.0 < doublingLock.lockThresholdPeakFraction.1`。`laser.840.stop.v1` 不接受参数覆盖。
3. 提交 `POST /api/v2/operations/{operationId}/runs` 时必须传入匹配的 `expectedPlanRevision`（不匹配返回 `409 plan_revision_conflict`）。

### 5.2 幂等性与并发互斥

- **幂等键（`Idempotency-Key`）**：`POST /runs` 与 `POST /runs/{runId}/next` 必填（长度 `1～128`）。去重维度为 `caller + ":" + Idempotency-Key`，请求指纹覆盖 `[operationId, payload, parentRunId]`：
  - 相同键 + 相同指纹 → 返回原任务（HTTP `202`）；
  - 相同键 + 不同指纹 → `409 idempotency_conflict`。
- **单活动任务互斥**：除全局配置 `scenario = "blocked"` 外，任意时刻只允许存在一个活动任务（`queued` / `running` / `cancellation_requested`），并发提交返回 `409 device_busy`。
- 新任务和幂等键首次保存成功后才启动执行器。首次保存失败时撤销两项内存记录，恢复存储后可用原键和原请求重试。

### 5.3 任务状态机与单步推进

```mermaid
stateDiagram-v2
    [*] --> queued: POST /runs (202)
    queued --> running: 前置检查通过
    queued --> blocked: 设备离线 / 读回缺失 / blocked 场景
    queued --> cancelled: 收到取消请求
    running --> succeeded: 全部动作(或单步动作)完成
    running --> failed: 动作失败 / 故障注入 / 服务重启
    running --> manual_recovery_required: 命中 manual_recovery_required 场景
    running --> cancellation_requested: POST /runs/{id}/cancel
    cancellation_requested --> cancelled: 执行器安全停下
```

- **单步执行链**：提交时传入 `actionId`（需 `operations:step`）即可只执行单个动作；该单步任务进入 `succeeded` 后，**原调用方**可通过 `GET /api/v2/runs/{runId}/next` 查看下一动作，并通过 `POST /api/v2/runs/{runId}/next` 创建子任务（自动继承原参数、原计划快照与 `parentRunId`）。
  - 非原调用方推进或取消 → `403 forbidden`；
  - 原任务未成功 → `409 step_not_complete`；已无后续动作 → `409 step_complete`。
  - 注意：`skipCompleted` 与 `fromActionId` 在本模拟器中暂不支持（返回 `422 unsupported_execution_mode`）。
- **协作式取消**：`POST /api/v2/runs/{runId}/cancel` 对活动任务置 `cancellation_requested`（非硬件急停）；对已终态任务幂等返回当前状态。
- **事件与观测**：
  - `GET /api/v2/runs/{runId}/events?cursor=0&limit=100`：按 0 基偏移分页返回事件，`limit` 范围 `1～500`。
  - `GET /api/v2/runs/{runId}/stream`：SSE 实时推送 `event: observation`（约每秒 1 帧，`retry: 2000`，`id: {runId}:{seq}`），任务进入终态后自动关闭流。断线重连携带 `Last-Event-ID: {runId}:{seq}` 时，首帧 `data.resumed = true` 并延续序号。
  - 若控制台将 `observationAvailable` 设为 `false`，`/observation` 与 `/stream` 返回 `503 observation_unavailable`，但**后台任务仍继续执行**。

---

## 6. 受控模拟测试模式（`/api/v2/test*`）

默认关闭（调用返回 `404 test_mode_disabled`）。启动前设置 `KUYUAN_SIMULATOR_TEST_MODE=1` 后开启：

- 仅允许白名单设备（`precilock-*`）与白名单来源 IP（`KUYUAN_SIMULATOR_TEST_ALLOWED_CIDRS`，默认 `127.0.0.1/32`），且需 `test:read` / `test:execute` 权限及对应模块权限。
- `POST /api/v2/test/{deviceId}/commands` 仅支持唯一命令 `set_sweeping_range`，请求体必须严格包含 4 个字段：
  `{ "command": "set_sweeping_range", "value": 0..6, "confirm": "<deviceId>", "reason": "<非空, <=200字>" }`。

---

## 7. 本机控制台与故障注入（`/api/console/*`）

控制台接口供本地 Web UI 与自动化测试编排使用，不经过 v2 鉴权中间件：

- **通道控制**：`PATCH /api/console/channels/{pointId}`（部分更新，`null` 忽略，未知字段 `422`；合法模式与范围见 [内部原理 §2.1](../simulator-internals.md#21-通道类型与生成模式)）、单通道启停与 `start-all` / `stop-all`。
- **840 演示一键预处理**：`POST /api/console/demo/840/prepare` 会将 840 相关 4 台设备置在线、清故障、关输出并归零电流、解除锁定、开启 PDH 波形派生并启动全部必需测点（有活动任务时返回 `409 device_busy`）。
- **设备故障注入**：`PATCH /api/console/devices/{deviceId}` 支持 `online`、`outputEnabled` 与 `fault`（`none` / `current_stuck` / `lock_failure` / `connection_error` / `stale_data` / `bad_quality` / `no_data`）。
- **任务与鉴权演练**：`PATCH /api/console/tasks/config` 可调 `scenario`（`success` / `failed` / `blocked` / `manual_recovery_required`）、`actionDurationSec`（`0.01～60`）、`failActionId`、`dispatchEnabled`、`observationAvailable`；`PATCH /api/console/auth` 可实时切换 `mode`、注入限流 `retryAfterSec`（`0～3600`）与 `credentialsConfigured`。

---

## 8. 旧版 v1 与 WebSocket 实时推送

模拟器保留 [旧版兼容路由](REFERENCE.md)。先读 `GET /api/v1/discovery`。能力为真表示当前目录至少一个测点支持该功能，通道是否正在运行另查。具体测点以 `GET /api/v1/bootstrap` 的 `access` 为准。

| 模拟器加载的目录 | 测点数 | v1 实时订阅 | v1 历史查询 |
| --- | ---: | ---: | ---: |
| 默认 v2 归档（2026-10-30） | 189 | 0 | 0 |
| 旧版 v1 归档（2026-10-14） | 148 | 148 | 142 |

默认目录下 `history` 和 `realtime` 均为 `false`，启动通道后可轮询最新值。旧版历史请求会返回 `422`，直接订阅只收到 `acceptedPoints=0` 和心跳。工作台的[酷原连接器](../../connectors/kuyuan/README.md)使用 v2 批量轮询，独立保存历史。

仅当 `realtime=true` 时，按以下步骤订阅支持实时推送的测点。

1. 调用 `POST /api/v1/realtime-tickets` 获取一次性短时票据 `ticket`（有效期 30 秒，仅可消费一次）。
2. 连接 `ws://127.0.0.1:8790/api/v1/realtime?ticket=<ticket>`（无效或过期票据直接以 WebSocket 关闭码 `1008` 断开）。
3. 连接建立后 **10 秒内** 发送订阅 JSON：`{ "pointIds": ["..."], "moduleIds": ["..."] }`（`pointIds` 最多 `5000` 项，超限关闭 `1008`）。
4. 服务端先回 `{"type": "subscribed", "acceptedPoints": N, "runtimeId": "..."}`，随后按 `refresh_hz`（默认 `1 Hz`）推送增量采样包或 `{"type": "heartbeat", "runtimeId": "..."}`。
5. 若期间发生目录同步/重置导致 `runtimeId` 变化，服务端推送 `{"type": "resync.required", "runtimeId": "..."}` 并关闭连接，客户端需重新拉取目录并重连。

---

## 9. 常见错误码速查

| HTTP | 典型 `error.code` | 客户端建议处理 |
| --- | --- | --- |
| `401` | `authentication_required` / `invalid_credentials` | 停止自动重试，检查令牌配置或轮换凭据 |
| `403` | `forbidden` / `module_forbidden` / `test_ip_denied` / `test_device_denied` / `task_dispatch_disabled` | 停止自动重试，核对 Scope、模块授权、白名单或下发开关 |
| `404` | `signal_unavailable` / `operation_not_found` / `run_not_found` / `device_not_found` / `test_mode_disabled` / `not_found` | 检查资源标识、通道是否运行及测试模式开关 |
| `409` | `plan_confirmation_required` / `plan_revision_conflict` / `plan_revision_missing` | 重新拉取 `/plan` 并确认最新 `planRevision` |
| `409` | `idempotency_conflict` / `device_busy` / `step_not_complete` / `step_complete` | 按具体冲突原因处理，切勿沿用旧幂等键盲目重试 |
| `422` | `invalid_parameters` / `invalid_request` / `invalid_scope` / `invalid_status` / `invalid_cursor` / `unsupported_execution_mode` / `demo_points_missing` | 修正请求体、查询参数或执行模式 |
| `429` | `rate_limited` | 严格按响应头 `Retry-After` 秒数退避后重试 |
| `502` | FastAPI `detail` | 控制台 `/api/console/catalog/sync` 请求上游失败 |
| `503` | `credentials_not_configured` / `observation_unavailable` | 区分凭据未配置与观测暂不可用（后者不代表任务中断） |
