# 模拟器内部原理与兼容范围

本文档说明 TwinCore 本地模拟器的内部工作机制、信号/设备模型、状态持久化边界，以及它与**真实酷原服务**之间的差异。业务接口调用请优先阅读 [API 开发指南](api/README.md)。

---

## 1. 模块架构与共享状态

模拟器在单个 FastAPI 进程内运行，由五个核心组件协作：

```mermaid
flowchart LR
    Client["合作方 / 控制台客户端"] --> Policy["partner_policy.py<br/>v2.1 鉴权与限流中间件"]
    Policy --> V2["v2.py<br/>目录 / 信号 / 波形门面"]
    Policy --> Tasks["tasks.py<br/>840 启停异步任务执行器"]
    Client --> App["app.py<br/>控制台 / v1 兼容 / WebSocket"]
    V2 --> Service["service.py<br/>通道配置 / 确定性采样 / 历史段"]
    App --> Service
    Tasks --> Devices["devices.py<br/>SimulatedDevices 共享设备模型"]
    V2 --> Devices
    Devices --> Service
```

- **单一共享模型**：遥测接口（`/api/v2/signals*`）和任务执行器（`/api/v2/operations*`、`/api/v2/runs*`）共用同一个 `SimulatedDevices` 与 `SimulatorService` 实例。任务中执行升流、锁频或控制台注入故障后，遥测读数与任务回读会立即同步变化。
- **并发控制**：`SimulatorService.lock` 与 `TaskSimulator.lock` 均为可重入锁（`RLock`），保证状态更新、采样与 JSON 原子落盘（先写 `.tmp` 再 `replace`）的线程安全。

---

## 2. 通道模型与确定性采样

### 2.1 通道类型与生成模式

每个测点在 `SimulatorService` 中对应一个 `Channel` 对象，支持三种数据类型及对应的合法生成模式（校验逻辑见 `tools/kuyuan_simulator/service.py:validate_config`）：

| `dataType` | 合法 `mode` | 关键参数与约束 |
| --- | --- | --- |
| `number` | `constant`、`random`、`sine` | `amplitude >= 0`、`periodSec > 0`；数值参数必须为有限浮点数 |
| `boolean` | `constant`、`toggle`、`random` | `periodSec > 0`、`0 <= trueProbability <= 1` |
| `waveform` | `flat`、`noise`、`sine`、`pulse` | `2 <= periodSamples <= 32768`、`16 <= sampleCount <= 32768` |

### 2.2 按秒分桶的确定性伪随机与历史重建

模拟器不依赖时序数据库，而是通过**采样段（`Segment`）+ 确定性算法**实时计算任意时刻的值：

- 每次启动通道或修改配置时，若通道正在运行，模拟器会关闭当前 `Segment`（写入 `end`）并追加新的 `Segment`。
- `random` / `noise` 模式以 `SHA-256(pointId | floor(timestamp) | salt)` 作为随机种子，因此**同一秒内多次查询或历史回放会得到完全一致的读数**。
- 旧版 `/api/v1/points/{pointId}/history` 仅向 `access.history=true` 的非波形测点开放，按秒重放 `Channel.segments`，单次最多返回 `5000` 点。默认 v2 目录未开启旧版历史和实时订阅。切换目录后重新查看[兼容能力](api/README.md#8-旧版-v1-与-websocket-实时推送)。

### 2.3 PDH 统计测点波形派生

对于 `precilock-com5` 上的 6 个 PDH 统计测点，默认开启 `deriveFromWaveform = true`，读取时直接对同一时刻对应的波形帧计算统计量（保证标量统计值与波形帧严格一致）：

| 测点后缀 | 来源波形 | 计算方式 | 单位 |
| --- | --- | --- | --- |
| `transmission_mean_v` | `transmission` | 平均值 | `V` |
| `transmission_pp_v` | `transmission` | 峰峰值（`max - min`） | `V` |
| `transmission_peak_v` | `transmission` | 峰值（`max`） | `V` |
| `transmission_peak_index` | `transmission` | 峰值索引 | — |
| `error_mean_v` | `error` | 平均值 | `V` |
| `error_pp_v` | `error` | 峰峰值（`max - min`） | `V` |

> 若通过 `PATCH /api/console/channels/{point_id}` 修改了 `mode`、`center`、`amplitude` 或 `periodSec` 且未显式传 `deriveFromWaveform`，模拟器会自动关闭该通道的波形派生。仅上述 6 个已知 PDH 统计测点允许启用 `deriveFromWaveform = true`。

---

## 3. 共享设备状态模型（`SimulatedDevices`）

`tools/kuyuan_simulator/devices.py` 为 840 nm 光路启停任务提供确定性的本地设备动力学模拟（**仅用于演示与联调，并非真实硬件标定物理模型**）：

- **输出与电流联动**：
  - `enable_output` / `disable_output` 控制设备输出开关；关闭输出时自动将总电流归零。
  - `ramp_to` 要求设备输出已开启（否则返回 `output_disabled`），按 `stepA` 步进更新 `amp_total_current`、均分更新 `amp_current1`～`amp_current3` 并按 `0.1 * total_current` 更新 `amp_current_power`。
  - 当设备为 `precilasers-amp-com6`（种子源）时，电流变化会按演示传递函数 `min(1000, max(0, current / 6.5 * 500))` 同步更新 `1-1844:amp_pd1`，供后续 `gate` 动作检查。
- **锁频器（`precilock-com5`）状态联动**：
  - `set_sweep_mode` 或进入扫描时，将 `is_lock` 置为 `0`，并将 `transmission`、`error` 切换为 `pulse` 波形（模拟扫描峰）。
  - `set_lock_mode` 在非 `scan` 模式且未注入 `lock_failure` 故障时，动作结束将 `is_lock` 置为 `1`，波形切回 `sine` 小幅稳定波动。
  - `set_lock_threshold` 若未指定 `doublingLock.lockThresholdMv`（单位 `mV`），则按当前 `transmission` 波形峰值乘以 `fraction` 上下限均值计算并写入 `lock_threshold`（单位 `V`）。
- **前置阻塞与读回检查**：任务启动前及动作执行过程中，会检查目标设备是否在线以及 `readbackSignals` 是否可读；`measure_peak` / `verify_lock` / `set_lock_threshold` 还会额外检查 `transmission` 与 `error` 波形。

---

## 4. 默认稳态工况基线

新实例默认加载 `docs/integrations/kuyuan-api/接口实测样例/2026-10-30/twin.json`（2 系统、6 模块、11 设备端点、189 测点），按以下规则赋予“平稳运行”调试基线（详见 `service.py:default_config` / `v3_default_config`）：

| 设备 / 测点类别 | 默认工况说明 |
| --- | --- |
| 布尔健康类（`is_lock`、`dfb_is_current_on`、`amp_stab1_open`、`amp_stab2_open`） | 恒定为 `true`（数值型旧标识为 `1.0`）；其余告警类默认 `false` / `0.0` |
| `precilock-com5` 波形（`transmission` / `error`） | 512 点 `noise` 帧：透射中心 `0.80 V`（幅度 `0.015 V`），误差中心 `0.0 V`（幅度 `0.008 V`） |
| `precilock-com5` 控制与统计 | `lock_threshold = 0.40 V`，`fast_output` 中心 `0 V`、`slow_output` 中心 `0 V` 正弦；6 项 PDH 统计默认开启波形派生 |
| 纤维放大器组（`1-1844`、`2-1544.amp`、`precilasers-amp-com6`） | 功率/三路电流/总电流/四路温度（`28.2～31.0 °C`）/湿度（`38%`）/归一化 PD（`0.76～0.86`）采用带小幅确定性抖动的 `random` 模式 |
| DFB 激光器（`2-1544.dfb` 等） | 波长 `1544.0 nm`（±`0.0005 nm`）、电流 `120.0 mA`（±`0.2 mA`）、PD 功率 `0.80` |
| 通用回退规则 | 未显式匹配的测点按名称/单位回退：温度 `25.0 °C`、湿度 `40.0%`、波长 `1000.0 nm`，其余 `1.0` |

> 上述数值仅为公开资料约束下的工程联调基线，**不是任何真实硬件的标定值或安全阈值**。已经由用户在控制台修改并保存的通道配置，在后续目录刷新时不会被默认基线覆盖。

---

## 5. 状态持久化与重启语义

模拟器运行数据位于 `--data-dir`（默认 `runtime_data/kuyuan-simulator/`）：

| 数据项 | 存储位置 | 重启后行为 |
| --- | --- | --- |
| 通道配置（`ChannelConfig`）与默认配置版本 | `state.json` | 保留；通道的 `running` 运行开关**不会**自动恢复（重启后默认停止） |
| 自定义同步目录 | `catalog.json` | 若存在则启动时优先于内置归档加载；调用 `/api/console/catalog/reset` 会删除该文件并恢复内置归档 |
| 任务记录与幂等映射 | `tasks.json` | 保留；重启时所有处于活动态（`queued` / `running` / `cancellation_requested`）的任务会被标记为 `failed`（错误码 `backend_restarted`），**不会自动重放** |
| 动态签发令牌、限流开关、凭据开关、设备在线覆盖与故障注入、内存采样/波形缓存 | 仅内存 | 重启后全部清空并恢复初始状态 |

---

## 6. 与真实酷原服务的兼容范围与差异

本机模拟器用于加速开发与自动化回归，**不替代真实酷原服务的线上契约验证**。主要差异如下：

| 维度 | 本机模拟器 | 真实酷原服务（上游 v2.1 规范） |
| --- | --- | --- |
| 服务地址与端口 | 默认 `http://127.0.0.1:8790`（仅回环） | 正式合作方入口 `http://<host>:8871/api/v2`（内部 `8770`、管理 `8768` 不对外） |
| 目录认证默认模式 | 默认 `none`（需显式设 `KUYUAN_SIMULATOR_DIRECTORY_AUTH=bearer` 才贴近线上） | 强制 Bearer 认证，无匿名目录模式 |
| 令牌管理 | 本地内置 3 枚测试令牌 + `/api/console/auth/tokens` 内存签发 | 由上游管理面（`8768`）统一签发、轮换与吊销 |
| `allowedModules` 匹配 | 匹配 `moduleId` 或 `device.group` | 真实 `cavity` / `laser` 分类映射需与上游最终确认 |
| 设备与硬件状态 | 本地 `SimulatedDevices` 生成，`hardwareReady` 恒为 `false` | 连接真实物理硬件与串口设备 |
| 异步操作与执行模式 | 仅支持 `laser.840.start.v1` 与 `laser.840.stop.v1`；不支持 `statePreview`、`skipCompleted`、`fromActionId` | 支持完整上游操作集与更多执行能力 |
| 受控测试模式（`/api/v2/test*`） | 仅支持 `precilock-*` 设备的 `set_sweeping_range`（`0～6`） | 依上游真实测试模式白名单与硬件权限 |
| 批量信号限制 | 单次最多 `50` 个 `signalId`，`ids` 参数总长不超过 `2000` 字符 | 以上游实时限额为准 |
