# 酷原模拟器原理、控制台与默认工况指南

> 本文档面向使用本机模拟器进行联调、故障演练和演示的开发者与测试人员。
> 业务接口协议与认证规则请先阅读 [模拟器 API 开发手册](api/API.md)。

---

## 1. 共享设备与信号模拟模型

模拟器的测点遥测与异步任务执行**共用同一套内存设备状态机**，不再靠任务进度百分比伪造读数：

- **电流与功率联动**：升降流动作按 `stepA` 阶梯逐档修改目标设备的总电流、三路分电流与模拟功率测点；任务观测直接回读这些测点。种子源电流按简化物理关系驱动 1844 放大器的 PD1 读数，PD1 检查直接使用当前实时值。
- **输出使能约束**：设备输出开关（`outputEnabled`）控制内部使能与实际电流输出；未开启输出时无法升流。目录中若无明确的输出使能测点，模拟器不会虚构额外测点。
- **PDH 与波形联动**：扫描范围、锁定状态、锁定阈值与透射/误差波形同步变化。动作完成时的波形证据取自当次实际模拟帧，任务报告保留动作身份、统计量与最多 512 点的独立快照（不随后续设备数值变化）。
- **预检与成功判定**：
  - 全流程任务预检全部依赖设备与回读测点；单动作任务只预检本动作依赖，并在推进下一步时重新检查。
  - 执行过程中若设备离线、停采或注入故障，任务会失败，但已完成动作的记录不会丢失。
  - 完成判定会核对电流容差并连续读取稳定样本，同时结合 PD1 范围、锁定状态及误差上限，不会“只等够时间就判成功”。
- **仿真边界**：`actionDurationSec` 为压缩后的模拟耗时（0.01～60 秒），不代表真实硬件耗时；控制器增益、滤波器等参数保留契约与范围校验，尚未实现完整电学/光学仿真；测点单位严格保留目录原始定义，目录未提供单位时不自行伪造。

---

## 2. Web 控制台与本机控制 API

启动模拟器后访问 <http://127.0.0.1:8790> 可操作 Web 控制台。控制台底层接口（`/api/console/*`）仅设计用于回环地址，不受 v2 Bearer 中间件保护。

### 2.1 认证面板与动态令牌

控制台首页的“模拟器认证与令牌”区域展示三个内置只读模拟令牌，支持一键复制，也可在本次运行期间动态切换目录认证模式（`none` / `bearer`）、模拟限流（`429`）或未配置凭据（`503`）：

- `GET /api/console/auth`：读取明文模拟令牌与当前认证模式（响应带 `Cache-Control: no-store`）。
- `PATCH /api/console/auth`：动态调整 `mode`、`retryAfterSec`（0～3600）或 `credentialsConfigured`。
- `POST /api/console/auth/tokens` / `DELETE /api/console/auth/tokens/{token_id}`：签发与吊销内存级临时令牌（`actorId`、`scopes`、`allowedModules` 必填，最长 30 天，重启失效）。

### 2.2 通道配置与启停

通过 `PATCH /api/console/channels/{point_id}` 对单个测点做部分更新（未知字段返回 `422`，`null` 字段忽略）：

| 字段 | 类型与约束 | 说明 |
| --- | --- | --- |
| `mode` | `number`: `constant` / `random` / `sine`<br>`boolean`: `constant` / `toggle` / `random`<br>`waveform`: `flat` / `noise` / `sine` / `pulse` | 信号生成模式 |
| `center` | 有限数值 | 中心值 |
| `amplitude` | 有限数值，$\ge 0$ | 波动幅度 |
| `periodSec` | 有限数值，$> 0$ | 周期（秒） |
| `booleanValue` | 布尔值 | 布尔恒定模式输出值 |
| `trueProbability` | 数值，$0 \sim 1$ | 布尔随机模式为 `true` 的概率 |
| `periodSamples` | 整数，$2 \sim 32768$ | 波形周期采样点数 |
| `sampleCount` | 整数，$16 \sim 32768$ | 波形每帧采样点数 |
| `participatesInAll` | 布尔值 | 是否参与“全部开始”（`start-all`）；不影响“全部停止”（`stop-all`） |
| `deriveFromWaveform` | 布尔值 | 是否从源波形自动派生（仅 `precilock-com5` 的 6 个 PDH 统计测点支持） |

> 采样数据按读取时刻及已启动的采样段即时生成，不是后台持续写入时序数据库。

### 2.3 设备状态与故障注入

通过 `GET /api/console/devices` 查看设备，通过 `PATCH /api/console/devices/{device_id}` 注入在线状态、输出使能或故障（可实时变更，用于测试任务执行中断连）：

```json
{ "online": false }
{ "outputEnabled": false }
{ "fault": "stale_data" }
```

| `fault` 取值 | 模拟行为 |
| --- | --- |
| `none` | 清除故障（若此前手动设过 `online: false`，需单独恢复 `online: true`） |
| `connection_error` | 设备连接置为 `error`，无法正常执行任务 |
| `stale_data` | 停止产出新鲜样本，若有历史缓存则返回 `quality: "stale"` 的旧数据（保留原采样时间） |
| `bad_quality` | 返回 `quality: "bad"` 的旧缓存（若有） |
| `no_data` | 直接返回不可用，不借用任何缓存 |
| `current_stuck` | 模拟升降流期间电流卡住无法到达目标值 |
| `lock_failure` | 模拟 PDH 锁定失败 |

> **在线判定规则**：未显式覆盖 `online` 时，设备只要至少有一个测点正在采集即视为在线。显式设置 `online: true` 不会自动启动测点，借此可单独测试“设备在线但未采集”的场景；显式设置 `online: false` 会使目录状态、最新值与波形均不可用，但保留已有历史段。

### 2.4 任务场景模拟配置

通过 `PATCH /api/console/tasks/config` 控制任务执行器的模拟行为（配置在任务创建时冻结，不影响已创建任务）：

- `scenario`：`success`（正常完成）、`failed`（指定动作失败）、`blocked`（预检阻断）、`manual_recovery_required`（指定动作需人工恢复）。
- `actionDurationSec`：每动作模拟耗时（`0.01`～`60` 秒）。
- `failActionId`：指定失败动作 ID（必须属于即将执行的启动或关闭计划）。
- `dispatchEnabled`：是否允许下发任务（关闭时返回 `403 task_dispatch_disabled`）。
- `observationAvailable`：观测接口开关。关闭后仅中断 `/observation` 与 `/stream`（返回 `503`），后台任务照常推进，恢复后可读取最新快照。

### 2.5 840 演示一键预处理

控制台的“840 演示预处理”按钮调用 `POST /api/console/demo/840/prepare`，用于将模拟环境快速复位到“待启动”状态：

1. **前置校验**：若存在活动任务返回 `409`；若目录缺少必需测点返回 `422`（均不执行复位）。
2. **复位内容**：
   - 关闭三台电流设备的输出，将总电流、分电流、模拟功率及关联 PD1 归零。
   - 将 `precilock-com5` 恢复为未锁定波形、扫描范围 `2.0`、锁定阈值 `0 V`，并将 6 个统计量恢复为波形自动派生。
   - 将 4 台相关设备恢复在线、清除所有故障，并启动全部 27 个必需测点的采集。
3. **保留内容**：历史记录、无关测点，以及当前的任务场景/耗时/开关配置均保持不变。
4. **默认启动后预期结果**：完成标准 `laser.840.start.v1` 后，三台设备电流约 `6.5 / 10.5 / 13 A`，PD1 约 `500`，锁定为真，误差峰峰值约 `0.03 V`。

### 2.6 目录同步与重置

- `POST /api/console/catalog/sync`：请求体 `{"baseUrl": "http://host:port"}`（仅允许无凭据、无路径/查询/片段的 HTTP(S) 基地址），请求目标的 `/api/v2/twin`。**注意：该接口不发送 Bearer、不走环境代理且不跟随重定向，因此无法直接同步需要认证的真实酷原服务。** 同步后会保留已有的通道参数配置。
- `POST /api/console/catalog/reset`：删除本地 `catalog.json` 缓存并恢复内置的 2026-10-30 归档目录。重置会变更 `runtimeId`，已建立的旧版 WebSocket 实时连接需重新发现并订阅。

---

## 3. 可选受控调试模式（Test Mode）

受控调试模式默认关闭，普通目录与数据联调无需开启。如需测试 `/api/v2/test*` 路由，需在启动前设置环境变量：

```powershell
$env:KUYUAN_SIMULATOR_TEST_MODE = '1'
$env:KUYUAN_SIMULATOR_TEST_ALLOWED_CIDRS = '127.0.0.1/32'   # 默认值，可按需追加 CIDR
```

> 中间件对 Bearer 认证、Scope（`test:read` / `test:execute`）和来源 IP 的校验可能早于“未开启调试模式”的 `404` 检查。

开启后仅支持已授权的 `precilock-*` 设备执行 `set_sweeping_range` 命令（仅修改本地模拟模型，不操作真实硬件）：

```json
{
  "command": "set_sweeping_range",
  "value": 1.0,
  "confirm": "precilock-com5",
  "reason": "本机模拟调试"
}
```

校验约束：`confirm` 必须与路径 `device_id` 完全一致；`value` 必须在 `0`～`6` 之间；`reason` 去除首尾空白后非空且原长度不超过 200；不允许额外未知字段。

---

## 4. 默认信号基线与波形派生规则

模拟器内置的默认信号工况用于呈现“超稳腔已锁定、设备平稳运行”的合理联调数据，**属于公开物理资料约束下的工程调试基线，绝非真实硬件的实测标定值或安全阈值**。接入真机前必须以实际标定参数为准。

### 4.1 通用超稳腔语义基线（按测点名称自动匹配）

当新测点首次进入目录且名称匹配以下六类语义时，自动赋予对应基线：

| 测点语义 | 默认模式 | 中心值 | 幅度 | 周期 | 工程含义 |
| --- | --- | ---: | ---: | ---: | --- |
| 真空内温度 | 正弦 | `25.0 ℃` | `0.005 ℃` | `14400 s` | 室温控温、4 小时级热时间尺度 |
| 真空外温度 | 正弦 | `23.0 ℃` | `0.3 ℃` | `3600 s` | 实验室环境的缓慢温漂 |
| 锁定判断 | 恒定 | `1` | `0` | — | 默认模拟已锁定 |
| PDH 误差信号 | 随机 | `0 V` | `0.005 V` | — | 锁点接近零，峰峰值约 10 mVpp |
| PDH 透射信号 | 随机 | `0.5 V` | `0.01 V` | — | 稳定透射叠加小幅探测噪声 |
| PDH 反射信号 | 随机 | `0.1 V` | `0.005 V` | — | 共振附近较低反射叠加小幅噪声 |

### 4.2 当前目录（v2 标识）专用基线

以下测点在匹配时会同时检查数据类型与单位（单位变化时自动回退通用值，不做暗中换算）：

**激光放大器与 DFB 种子源：**

| 设备 / 信号 | 默认工况 | 说明 |
| --- | --- | --- |
| `1-1844:amp_*` | 功率 `2 W`，三路电流 `2.35 / 2.40 / 2.30 A` | 沿用机箱 1-1844 演示工况 |
| `2-1544.amp:amp_*` | 功率 `5 W`，三路电流 `3.15 / 3.20 / 3.10 A` | 沿用机箱 2-1544 演示工况 |
| `precilasers-amp-com6:amp_*` | 功率 `10 W`，三路电流 `5.20 / 5.35 / 5.10 A` | 1844 种子源演示工况（非硬件额定功率认证） |
| 放大器通用辅参 | 温度 `28.2 / 29.1 / 30.0 / 31.0 ℃`、湿度 `38%`、归一化 PD 读数；总电流为三路之和 | `amp_stab1_open` / `amp_stab2_open` 恒为 `1`，`amp_temp_alarm` / `amp_pd_alarm` 恒为 `0` |
| `2-1544.dfb:dfb_wavelength` | `1544 nm`，幅度 `0.0005 nm` | 名义中心波长 + 轻微抖动 |
| `2-1544.dfb:dfb_current_act` | `120 mA`，幅度 `0.2 mA` | 演示工作电流（`dfb_is_current_on` 恒为 `1`） |
| `2-1544.dfb:dfb_power_pd` | `0.80`，幅度 `0.005` | 上游无单位，不解释为瓦 |

**PDH 锁频仪（`precilock-com5`）：**

| 信号 | 默认模拟行为 |
| --- | --- |
| `transmission` | 中心 `0.80 V`，幅度 `0.015 V`，512 点噪声波形帧 |
| `error` | 中心 `0 V`，幅度 `0.008 V`，512 点噪声波形帧 |
| `is_lock` | 恒定数值 `1`（标量，模拟已锁定） |
| `lock_threshold` | 恒定 `0.40 V`（与 0.80 V 透射工况配套的演示阈值） |
| `fast_output` | `0 ± 0.01 V` 有界随机波动 |
| `slow_output` | `0 ± 0.02 V`，120 秒周期正弦 |
| `sweeping_range` | 通用原始占位值（缺少 SDK 编码与实际电压换算关系，不强套电压规格） |
| `transmission_mean_v` / `transmission_pp_v` / `transmission_peak_v` | 从同帧透射波形自动派生：均值、峰峰值（max − min）、峰值（max） |
| `transmission_peak_index` | 透射波形最大值首次出现的 0 起始采样索引（`0`～`N−1`，平线为 `0`） |
| `error_mean_v` / `error_pp_v` | 从同帧误差波形自动派生：均值、峰峰值 |

### 4.3 波形派生规则

上述 6 个 PDH 统计量默认开启 `deriveFromWaveform = true`：
- **依赖关系**：统计通道与其源波形通道（`transmission` 或 `error`）必须同时运行；任一停止、源缺失或单位不兼容时直接返回不可用，不输出假零值。
- **同帧一致性**：同一次批量请求固定采样时刻，每个源只生成一帧，因此同一批次内的各统计量严格自洽；独立请求可能落在不同时刻，不保证跨请求同帧。
- **手动覆盖与恢复**：通过控制台或 `PATCH /api/console/channels/{point_id}` 修改 `mode`、`center`、`amplitude` 或 `periodSec` 且未显式指定 `deriveFromWaveform` 时，会自动切回独立模拟（`deriveFromWaveform = false`）；仅修改 `participatesInAll` 不影响派生模式。若要恢复自动派生，发送 `{"deriveFromWaveform": true}` 即可。

### 4.4 参考物理与厂商资料

上述基线参考以下公开资料确定合理量级（仅用于形成未饱和、符合直觉的联调信号）：
- **真空腔热时间尺度**：[Stable Laser Systems Vacuum Housing 6030](https://stablelasers.com/wp-content/uploads/2017/06/6030_R1.pdf)（控温 17–30 ℃，铝/Zerodur 热时间常数 > 4–7 小时）；[NIST Fabry-Perot Optical Cavities](https://www.nist.gov/publications/fabry-perot-temperature-dependence-and-surface-mounted-optical-cavities)（ULE 零膨胀温度需按具体腔体标定）。
- **PDH 锁频与反馈**：[MOGLabs AN002: PDH Locking](https://www.moglabs.com/support/appnotes/AN002-PDH-R2b.pdf)（误差信号 ~10 mVpp、锁点归零）；[PreciLock-PDH 规格](https://www.precilasers.com/page-16-33.html)（输入 < 1 Vpp，快环 −4～4 V，慢环 −5～5 V）；[Eric D. Black, AJP 69, 79–87 (2001)](https://www.agpohl.physik.uni-mainz.de/files/2023/06/AmJPhys69_79_2001_Black_Intro_PDH.pdf)。

---

## 5. 状态持久化与重启行为

模拟器的运行时文件保存在 `runtime_data/kuyuan-simulator/`（可通过 `--data-dir` 指定）：

| 数据类型 | 是否持久化 | 重启后的行为 |
| --- | --- | --- |
| 通道配置参数（`state.json`，格式 v4） | 是 | 保留用户手工修改的配置；目录重新同步时不会覆盖已保存配置 |
| 通道运行开关（`running`） | 否 | 重启后全部停止，需重新启动采集 |
| 活动任务与幂等记录（`tasks.json`，不含令牌） | 是 | 历史任务保留；重启时所有未结束的活动任务自动标为 `failed`（`backend_restarted`），不重放设备动作 |
| 自定义目录缓存（`catalog.json`） | 是 | 若存在则优先于内置归档加载；调用 `catalog/reset` 时删除 |
| 设备 `online` 覆盖、故障注入、任务模拟场景 | 否 | 重启后恢复安全默认值（无故障、正常完成） |
| 内存采样缓存、目录认证切换、动态签发令牌 | 否 | 重启后清空，目录认证模式回到环境变量或默认 `none` |
