# 从光镊 ZIP 到外部模型

这个示例验证实验人员和外部算法人员能否交接同一份数据。训练在工作台之外完成，只用 NumPy。推理只用 Python 标准库。脚本没有仿真 SDK、设备指令、自动注册或工作台数据库访问逻辑。

**输出只供查看。** 样例网络用归一化功率、主物镜温度和功率倍率回读估计仿真平均相对阱深。仅有 5 行热漂数据，不能据此判断泛化性能、确定调节方向或控制设备。原有 PD 功率稳控演示使用独立的比例算法。

## 直接体验交接

从仓库根目录运行 `.\scripts\start-optical-demo.ps1 -WithTrainingExample -OpenBrowser`。启动器把本次导出的 ZIP 交给单独的 Python 进程。该进程在随机本机端口提供示例推理，工作台经公开接口注册算法并从数据集生成手动推理图。启动时核对数据集 ID、留出时刻和预测值，启动后可在[流程列表](http://127.0.0.1:8012/#/pipelines)查看核对记录。图中无写入或操作节点。后续采集和切换场景不改变原留出结果。

这种方式不会保留训练产物。需要保存模型、固定服务端口、独立交付或测试手工注册时，按下方步骤分开运行。不要同时开启同一版本的自动和手工注册。

## 1. 交出数据

按[光镊演示说明](../../connectors/optical_tweezers/README.md)启动临时工作台。在「数据集」中下载「光镊阵列 · 图像与相对阱深」的 **ZIP**。以下假设已将文件另存为 `Downloads\optical.zip`。导出完成后可以停止临时演示。

这个小网络读取 `manifest.json`、`data.csv` 与 `lineage.jsonl`，校验文件摘要、列名、单位、特征连线和标签声明。示例至少需 3 行，清单和数据表各限 4 MiB，逐行依据限 16 MiB。算法端可独立选择是否读取原图，见 [NumPy 原图读取示例](../../connectors/optical_tweezers/README.md#交付给算法团队)。

示例按原始快帧时刻建表，不使用前向填充和重采样。三项特征及阱深标签必须有同一 `fast_loop` 批次的良好观测依据。主镜温度经摄氏度转 K，PD 与倍率回读即使量纲相同也不可交换。新版图应对四个源均设置 `same_capture=true`。旧版图没有该选项时，仍逐行比对批次。通过这些检查只说明训练输入符合本示例的预览过程。

## 2. 在外部环境拟合并离线核对

在仓库根目录使用 PowerShell 7 和安装了 NumPy 的 Python 3.12。若科学计算环境安装在其他位置，将下列命令中的 `.\.venv\Scripts\python.exe` 改为该解释器的完整路径。例如，安装在系统 Python 3.12 时可以使用 `py -3.12`。

```powershell
$zip = Join-Path $HOME 'Downloads\optical.zip'
$out = 'runtime_data\optical-model'
.\.venv\Scripts\python.exe -m examples.optical_training train $zip --out $out --port 9022
.\.venv\Scripts\python.exe -m examples.optical_training predict $out
```

输出目录需要使用新路径，避免覆盖上一版。训练脚本只在新目录中写入下列 JSON，不监听端口。

| 文件 | 用法 |
|---|---|
| `model.json` | 版本、归一化统计量、网络权重和显式启动服务时使用的本机端口 |
| `check.json` | 数据集 ID、CSV 摘要、训练行数、留出行时间、标签和估计值 |
| `request.json`、`response.json` | 可直接测试模型 `POST /predict` 的请求和预期响应 |
| `registration.json` | 可直接提交给工作台 `POST /api/algorithms` 的算法注册定义 |
| `preview.json` | `POST /api/pipelines/preview` 的试算图，运行前绑定本次会话和快环批次 |

训练代码见 [training.py](training.py)。按采集时间保留最后一行，仅用其余行计算归一化统计量并训练 3 输入、4 个 tanh 隐单元和 1 输出的网络。初始样本中倍率一直为 1，这一列对应的权重固定为零。版本号由拟合参数的摘要生成。示例使用最后一行检查交接能否复现，不能用单条样本给模型打分。

| 输入端口 | 对应测点 | 单位 |
|---|---|---|
| `power_pd` | `ot_power_pd` 随帧 PD 读数 | `1` |
| `temperature_K` | `ot_main_temp` 主物镜温度经转换节点从 ℃ 转为 K | `K` |
| `power_scale` | `ot_power_scale` 功率倍率回读 | `1` |

`mean_depth_label` 是仿真真值标签，只在离线训练和核对时读取。推理函数 [predict](__init__.py) 拒绝带标签或其他额外输入端口的请求。响应形如 `{"outputs":{"estimated_mean_depth":0.91149}}`。本地初始样例留出行的仿真标签约为 0.90122，结果随数据和数值环境变化。

## 3. 显式启动服务和新的临时工作台

在训练终端运行下列命令才会监听 `127.0.0.1:9022`。端口占用时可在训练命令中另选端口，相应更改工作台启动参数和下方检查。模型服务只提供 `POST /predict`。

```powershell
.\.venv\Scripts\python.exe -m examples.optical_training serve $out
```

在第二个终端回到仓库根目录。原演示未开放外部算法端口时，先停止原演示再执行下列命令。新工作台另建临时库，保留三条原始演示流程，额外允许调用一个显式指定的回环端口。

```powershell
.\scripts\start-optical-demo.ps1 -AlgorithmPort 9022 -OpenBrowser
```

## 4. 注册，然后按新会话试算

**通过浏览器完成。** 保持上一步的推理服务运行，打开[算法管理](http://127.0.0.1:8012/#/algorithms)，点「注册算法 → 导入注册文件」，选择 `runtime_data\optical-model\registration.json`，核对后注册版本。进入[数据集](http://127.0.0.1:8012/#/datasets)，选「复用特征接入算法」，选择刚注册的平均相对阱深估计。检查三项同名映射，点「生成并打开草稿」。画布保留三个测点和摄氏度转 K，不会引入阱深标签。试运行并比较 `response.json` 的 `estimated_mean_depth`。这条草稿没有操作节点。

如果训练包来自尚无同批选项的旧流程，离线逐行核对只证明那几行确实来自同一帧。由它派生的草稿仍会保留旧图的选样方式。请明确指定快环批次，或把三个输入都设为 `fast_loop` 并勾选「要求同批采集」。三个算法端口都使用同名特征。同单位的手工改接会有提醒，平台仍允许操作者明确改选。

**也可以通过接口完成。** 若已在本次工作台注册该版本，请跳过下方注册请求，避免重复注册。

第三个 PowerShell 终端在仓库根目录运行以下命令。每个新演示库只需注册一次，重启后需要重新注册。命令会核对本次隔离工作台和允许端口。先用 `request.json` 中的三个输入测试网络，再把同名端口连到新会话当前的三个测点。

```powershell
$api = 'http://127.0.0.1:8012/api'
$out = 'runtime_data\optical-model'
$json = 'application/json; charset=utf-8'
$desk = Invoke-RestMethod "$api/algorithms" -NoProxy
if (-not $desk.simulation -or -not $desk.optical_demo -or 9022 -notin $desk.allowed_ports) { throw '请先用指定算法端口启动光镊隔离演示' }
$model = Invoke-RestMethod "$api/algorithms" -NoProxy -Method Post -ContentType $json -InFile "$out\registration.json"
$request = Get-Content "$out\request.json" -Raw -Encoding utf8 | ConvertFrom-Json
$body = @{inputs=$request.inputs} | ConvertTo-Json -Depth 8
$test = Invoke-RestMethod "$api/algorithms/$($model.id)/$($model.version)/test" -NoProxy -Method Post -ContentType $json -Body $body
$test.outputs | ConvertTo-Json
```

下列命令只试算，不保存流程、不写测点、不执行设备操作。每次试算前重读活动会话和最新快环帧。若已切换场景、采了荧光或完成仿真操作，请先在「实验归档」重新采一帧快环。

```powershell
$current = Invoke-RestMethod "$api/optical-demo/status" -NoProxy
if (-not $current.active -or -not $current.latest_fast_id) { throw '请先采集有效快环帧' }
$preview = Get-Content "$out\preview.json" -Raw -Encoding utf8 | ConvertFrom-Json
$preview.options.session_id = $current.session_id
$preview.options.capture_id = $current.latest_fast_id
$body = $preview | ConvertTo-Json -Depth 16
$result = Invoke-RestMethod "$api/pipelines/preview" -NoProxy -Method Post -ContentType $json -Body $body
$result.outputs.estimate | ConvertTo-Json
```

预置热漂场景采用相同种子和相同虚拟时刻，尚未进行新采集时，两次输出应一致。切换场景后应核对新的输入依据。按 Ctrl+C 分别结束服务和工作台，外部训练目录保留。
