# 光镊阵列联调

本例把 [v1 交付包](../../docs/integrations/optical-tweezers/README.md) 的 8×8 光镊阵列接进 [TwinCore 流程工作台](../../docs/twin/pipeline/09-api.md)。演示覆盖一条历史数据集流程和两条在线流程。它只改变本次启动的内存仿真机，普通工作台和既有仿真服务没有控制入口。

## 运行独立演示

先按 [环境准备](../../docs/integrations/optical-tweezers/README.md#当前可运行的独立演示) 配好 Python 3.12、项目虚拟环境和 Node.js。在仓库根目录打开 PowerShell 7。

```powershell
.\scripts\start-optical-demo.ps1 -OpenBrowser
```

脚本首次安装前端依赖并构建界面。省略 `-OpenBrowser` 即可手动打开[功率稳控画布](http://127.0.0.1:8012/#/pipelines?id=optical_control)。已经完成构建时可直接运行 `.\.venv\Scripts\python.exe -m scripts.optical_demo --open-browser`。端口冲突时用 `-Port 8013` 或 `--port 8013`。

仿真 SDK 需要 NumPy ≥ 1.24 和 SciPy ≥ 1.10。启动器依次检查项目 Python 和创建该虚拟环境的 Python，不会自动安装科学计算包。也可显式指定已装好依赖的解释器。

```powershell
.\scripts\start-optical-demo.ps1 -SdkPython C:\path\to\python.exe
.\.venv\Scripts\python.exe -m scripts.optical_demo --sdk-python C:\path\to\python.exe
```

每次启动都创建临时数据库、独立 SDK 进程及独立算法进程。算法只监听 `127.0.0.1` 的随机端口，工作台默认只允许调用这个端口。可按[外部训练示例](../../examples/optical_training/README.md)用 `-AlgorithmPort 9022` 额外允许一个本机推理端口。SDK 进程只接收父进程的管道消息，仿真对象由 SDK 在内存中新建。**退出后清除演示数据，需要保留的训练包请先下载。**

## 建议按此顺序验收

1. 打开[运行记录](http://127.0.0.1:8012/#/runs)，选择「光镊 · PD 功率稳控」。检查输入和倍率建议，点「核对仿真参数」，确认后查看回执。初始热漂快环的归一化 PD 约为 0.9382，建议倍率约为 1.0659，复测约为 0.9991。超过 5 分钟可在[实验归档](http://127.0.0.1:8012/#/experiments)重新采一帧快环，然后查看新运行。
2. 同一会话的 `verification` 批次保存调节后的完整 CCD、PD 和倍率回读。回执中的 `verification.capture_id` 与其对应，`readback_matches` 只表示参数一致。应另看 `pd_before` 和 `pd_after` 判断归一化功率是否接近目标。复测不再触发这两条在线流程。
3. 打开[逐光斑分析](http://127.0.0.1:8012/#/pipelines?id=optical_analysis)，查看图像和参考坐标如何连到模型，模型输出如何写入 `ot_brightness` 和 `ot_centers`。测点归属「8×8 光镊阵列」，可在监控中查看。`site` 从左上角逐行，编号 0 至 63。坐标是 `(列, 行)`，取像素用 `image[行, 列]`。
4. 打开[数据集](http://127.0.0.1:8012/#/datasets)，下载「光镊阵列 · 图像与相对阱深」ZIP。默认 5 行，每个快环批次一行。再采集后可从[训练数据集画布](http://127.0.0.1:8012/#/pipelines?id=optical_dataset)选本次会话、历史模式和丢弃缺失行，重新生成独立版本。CSV 的 `ccd` 列是相对路径，像素保存在 ZIP 的 `arrays/*.npy` 中。
5. 在「实验归档」切换场景会结束旧会话，并在新的虚拟时钟上采首帧。同一会话还可采 16 发荧光和 20 发 Ramsey。手动指定的推进秒数在测量前加入，测量本身也会推进仿真时钟。只有 `fast_loop` 会触发默认在线流程，算法建议默认等人工确认。

### 为什么有四个会话

预置 15 个采集批次，种子为 42。前三种场景都在虚拟时间 80 秒处结束曝光，关闭相机噪声，适合比较相同标定下的仿真现象。数字仅供复现实验，非实机性能指标。

| 预设 | 后置 CCD 与参考图的关系 | 仿真平均相对阱深 |
|---|---|---|
| 理想标定态 `ideal_clean` | 参考图 | 约 1.0002 |
| 后收集镜假漂 `rear_lens_false_fault` | 图像改变 | 约 1.0002 |
| 4f 对称彗差抵消 `coma_4f_cancel_trap` | 图像与参考图逐像素相同 | 约 0.7832 |
| 主物镜热慢漂 `thermal_slow_drift` | 5 张含噪图，结束于 16、32、48、64、80 秒 | 最后一帧约 0.9012 |

这两类反例说明，单独看后置 CCD，图像变了仍可能保持相同阱深，图像相同也可能对应不同阱深。因此功率示例只调归一化 PD。图像算法在参考坐标周围取 15×15 窗口，扣除模拟暗背景 50，计算积分亮度和质心。两者都是联调用的确定性算法，外部训练、真实设备控制策略和实机标定仍需单独完成。

### 离线复算两组对照

在仓库根目录使用装有 NumPy、SciPy 的 Python 3.12。下面的命令直接载入随附的 v1 仿真包，仅向终端输出 JSON。它不连接演示服务，也不读写工作台数据库。

```powershell
python -B -m tests.connectors.optical_tweezers.comparison
```

- `static` 在种子 42、虚拟时刻 80 秒下分别获取四种预设的无噪声图像，报告与理想图不同的像素数、三个标量输入和仿真评分。与预置会话的含噪热漂采样条件不同。
- `paired` 对热漂与 4f 对称彗差抵消各跑 16 对。每个种子从同一状态分支，`keep` 写入原倍率，`adjust` 采用 PD 建议，两路在 80.08 秒核对回读和复测。`pairs` 为逐组原始读数，`improved` 仅统计复测 PD 离目标 1 更近的次数。横向位置误差与相对阱深须单独判断。

详细条件和结果见[光镊专项评审](../../docs/twin/reviews/2026-12-25/04-optics.md)。该实验不验证工作台的执行许可或实机控制效果。

### 交付给算法团队

若要完整走通训练、交付、注册和按测点试算，请使用[外部小型神经网络示例](../../examples/optical_training/README.md)。启动时可加 `-WithTrainingExample` 或 `--with-training-example`，让一个独立进程接收本次 ZIP、拟合权重并在随机回环端口提供推理。工作台通过标准接口完成注册、复用特征、发布和执行第四条只读流程 `optical_estimate`。`GET /api/optical-demo/status` 的 `training_example` 提供初始数据集、留出帧、模型版本、推理记录和核对数值，未启用时为 `null`。后续采集不会改写这次核对。

自行启动和注册算法时，改用 `-AlgorithmPort 9022` 或 `--algorithm-port 9022` 显式允许对应的本机端口。默认启动只允许本次自建的算法服务。

使用 `data.csv`、`manifest.json`、`lineage.jsonl` 与 NPY 原图。时间戳采用本机 UTC Unix 秒。按每行引用的 `capture_id` 在 `captures.jsonl` 中查 `timing`，可核对仿真秒、曝光、稳定时刻、SDK 序号和标定版本。热漂五帧的 `end_s` 依次为 16、32、48、64、80，不能从本机运行间隔推算。主物镜温度从摄氏度转为 K，功率和倍率为无量纲比值。把下载的 ZIP 另存为当前目录下的 `dataset.zip`，在已安装 NumPy 的环境中运行下例。示例只检查读取方式，5 行数据无法验证模型泛化。

```python
import csv
import io
import zipfile
import numpy as np

with zipfile.ZipFile("dataset.zip") as bundle:
    rows = list(csv.DictReader(io.StringIO(bundle.read("data.csv").decode("utf-8-sig"))))
    images = np.stack([np.load(io.BytesIO(bundle.read(r["ccd"])), allow_pickle=False) for r in rows])
    features = np.array([[float(r[k]) for k in ("power_pd", "temperature_K", "power_scale")] for r in rows])
    labels = np.array([float(r["mean_depth_label"]) for r in rows])
    assert images.shape == (len(rows), 512, 512) and images.dtype == np.uint16
```

`mean_depth_label` 来自仿真内部，只能用于标签或事后对照。逐阱阱深、有效光阱占比和基于内部占据状态的装载率同样标记为 `truth`。荧光图块、逐发计数与 Ramsey 抽样结果分别保存，不以装载率代替存活率。仿真场景名、扰动参数、真值和标签不传给在线算法。

## 接口和执行限制

`GET /api/optical-demo/status` 返回当前场景、会话、虚拟时间和操作计数。`POST /api/optical-demo/session` 接收 `{"preset":"thermal_slow_drift"}` 并返回首个批次。`POST /api/optical-demo/capture` 接收 `{"kind":"fast_loop","advance_s":5}`，支持 `fast_loop`、`fluorescence`、`ramsey`，可推进 0 至 20 秒。三个接口只在演示入口注册。

| 操作 | 参数 | 本例额外限制 |
|---|---|---|
| `set_power` | `power_scale` 为 `float64` 标量，单位 `1` | 0.7 至 1.3，单步变化不超过 0.08 |
| `apply_slm` | `weights` 为 `float32[64]`，`zernike_coeffs` 为 `float32[8]`，至少一项 | 权重 0.5 至 2，单步至多 0.1。系数 −1.5 至 1.5 rad，单步至多 0.05 rad |

只有当前活动会话中最新且有效的快环帧可执行一次操作。任何后续采集都会使旧建议失效。手动审核限 5 分钟，自动模式要求显式布尔许可并限 30 秒。SDK 必须处于 `idle_no_atom`，每个会话最多 32 次操作。不接受任意相位图、未知参数、命令地址或外部设备。这里的限值只用于隔离演示，实机仍需主控许可和联锁。

工作台和适配器使用同一份[操作参数定义](catalog.py)，核对 `parameter_specs` 的类型、形状、轴、单位和语义。倍率、权重、泽尼克系数命令依次要求 `power_scale_command`、`slm_weights_command` 和 `slm_zernike_command`。估计值和回读不能充当命令。若倍率回读匹配但复测无效，回执同时保留 `applied=true` 和 `verification.valid=false`，操作状态记为 `unknown`，不能再次发送。

若热漂继续增大，比例算法给出的倍率可能超出单步限制。适配器会拒绝执行，保留原建议和原因，不自动裁剪或拆分。可切换至「理想标定态」重新开始演示。回读不符、超时或复测归档失败时请核对状态，禁止直接重发。

算法服务单独调试可运行 `.\.venv\Scripts\python.exe -m connectors.optical_tweezers.algorithms --port 9021`。接口为 `POST /predict`，声明见 [algorithms.py](algorithms.py) 的 `definitions`，通信和数组格式见 [API 文档](../../docs/twin/pipeline/09-api.md)。服务没有设备操作接口。单独调试不需要 SDK。

在另一个 PowerShell 终端发送下例，预期返回 `outputs.suggested_power = 1.052632`。

```powershell
$body = '{"model_id":"optical_power","version":"1.0","inputs":{"power_pd":0.95,"power_scale":1.0,"target_pd":1.0},"context":{}}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:9021/predict -Body $body -ContentType 'application/json'
```

## 可选的只读旁听

此模式用于已经由操作人员运行的 [v1 HTTP 仿真机](../../docs/integrations/optical-tweezers/integration.md)。不需要启动上述私有演示。每次只从本机回环地址取一次 `GET /api/info` 和 `GET /api/state`。只接受 `wide_64`，不使用凭据、代理或重定向。上游状态包夹带的仿真真值、预设和扰动字段全部丢弃。旁听不拍帧，不下发参数，不调用快照导出，也不主动推进时间。

```powershell
.\.venv\Scripts\python.exe -m connectors.optical_tweezers.observe --port 8765
```

默认仅打印预览。若要归档，先准备单独的空白工作台，再显式给出不同的工作台端口。下例需要工作台已经监听 8013。

```powershell
.\.venv\Scripts\python.exe -m connectors.optical_tweezers.observe --port 8765 --apply --workbench-port 8013
```

首次归档创建专用目录，后续逐次核对目标测点。来源 `optical_monitor` 的独立 `telemetry` 批次包含 PD 遥测、倍率回读、实验阶段、四路温度和振动 RMS。没有随帧同步保证，不与隔离演示的快环批次混用。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/connectors/optical_tweezers -q -p no:cacheprovider
```

旁听采用离线 HTTP 样例。完整链路测试自动创建临时库、独立 SDK 和模型子进程。缺少 NumPy 或 SciPy 时，仅跳过需要 SDK 的测试。
