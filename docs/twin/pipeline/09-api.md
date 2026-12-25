# 09 工作台流程 API

[总览](README.md) · [采集与资源接口](03-storage.md) · [普通工作台本机 OpenAPI](http://127.0.0.1:8000/docs)

本地单进程版本。时间均为 UTC Unix 秒，区间左闭右开。流程、步骤、算法 ID 和端口名为 Key，字母开头，可含数字、下划线、减号，最长 64。引用实体的 `node_id` 沿用原实体标识。流程与算法使用嵌入式 DataSpec，含 `dtype`、`shape`、`unit`、`semantic`、`dimensions`。默认空形状表示标量，未知单位为空串。

## 资源

- GET /api/pipelines 返回 {items:[流程详情]}，GET /api/pipelines/{id} 返回单个。流程详情为 {id,name,description,nodes,trigger,version,published_version,published_trigger,enabled,archived,updated_at}，节点 {id,op,name,params,inputs:{输入端口:{node:上游节点id,port:"value"}},x,y}。流程名必填。节点名称、流程说明可省略，inputs/params 默认 {}，x,y 默认 0。触发配置 trigger 为 {kind:"manual"}（默认）或 {kind:"interval",seconds:5} 或 {kind:"capture",source_id:"optics",capture_kind:"fast_loop"}。
- PUT /api/pipelines/{id} 保存草稿，body 为流程详情（新建 version:0，更新带当前 version，自动忽略 published_version、published_trigger、enabled、archived、updated_at），返回 version+1 的详情。允许草稿未连完，只有合法流程可发布。GET /api/pipelines/{id}/versions 返回 {items:[历史流程详情]}。已归档流程只能用此入口查历史版本。`trigger` 是当前查看版本的配置，`published_trigger` 是实际发布的配置，未发布时为 null。启停调度使用 `published_version`。
- POST /api/pipelines/validate body 同 PUT 含 id，返回 {valid:true,order:string[],ports:{节点id:{输出端口:DataSpec}},warnings:string[]}，失败 HTTP 422 detail 包含节点位置。POST /api/pipelines/{id}/publish body {version:int} 将当前草稿固定为发布版本并暂停调度。POST /api/pipelines/{id}/enabled body {enabled:bool,version:发布版本} 启停定时/采集触发。均返回详情。DELETE /api/pipelines/{id}?version=N 归档已停用的流程，返回 {ok:true}。
- GET /api/algorithms 返回 {items:[算法],allowed_ports:[int],simulation:bool,optical_demo:bool}。`simulation` 表示装有仿真回调，只有 `optical_demo` 为真才提供光镊专用入口。POST /api/algorithms 创建不可变版本 {id,version:"1.0",name,description,endpoint:"http://127.0.0.1:端口/predict",inputs:{参数名:DataSpec},outputs:{参数名:DataSpec},timeout_s:5} 返回算法。POST /api/algorithms/{id}/{version}/test body {inputs:{参数名:值}}，返回 {outputs:{参数名:值}}。端口由启动配置 TWIN_ALGORITHM_PORTS 允许，数组用 {dtype,shape,data_b64} 原始小端。模型收到 POST {model_id,version,inputs,context}，返回 {outputs}。

## 算子 op 与 params

默认单输出 port=value。固定单输入名称为 x。其他输入由 inputs 的键命名。每个节点含独立 id，引用关系决定执行顺序。标量与数组的基本语义见 02-data-model。

| op | params | 输入 |
|---|---|---|
| signal | node_id，aggregation 可选 last/mean/min/max，max_age_s 可选，role 可选 feature/label，capture_kind 可选，independent 和 same_capture 默认 false | 无，truth 仅可作标签。independent 需 max_age_s 且不能设 capture_kind。同批 same_capture 需 capture_kind 和 last 聚合，不能同时声明独立观测 |
| constant | value 数值或布尔或字符串，unit 可选。可用 data_spec 声明精确的标量类型与语义，单位须一致 | 无 |
| property | node_id, property_id | 无 |
| convert | unit 目标单位 | x |
| filter | min 和/或 max，区间外记为缺失 | x |
| formula | expression，例如 (a-b)/b*100，unit 可选 | 自定变量名，支持加减乘除、abs、min、max、sqrt |
| stats | method:mean/min/max/sum/std | x 数组 |
| index | indices:[0] | x 数组，按索引取单个元素 |
| window | size:整数,method:mean/min/max/sum/std/stack | x 数值，最近 N 行含本行 |
| model | model_id,version 字符串 | 按算法端口连接，输出名为算法定义的每个参数名 |
| write | node_id 目标测点，source_id 必须为 pipeline | x，禁止同一流程重复写目标 |
| dataset | name，columns 可选字符串数组指定顺序 | 输入端口名即 CSV 列名，时间列 timestamp 自动添加。数组列输出文件引用 |
| action | operation，mode 可选 review/automatic，默认 review | 参数名为输入端口，额外可选 allow 布尔门控。仅隔离演示回调可执行 |
| preview | {} | x |

## 运行

- POST /api/pipelines/preview body {pipeline:流程详情,options:运行参数} 同步返回运行详情，无保存、回写或设备操作，可能调用算法。POST /api/pipelines/{id}/runs body 为运行参数，执行发布版本，返回排队的 Run，请轮询详情。POST /api/runs/{id}/cancel body {} 取消未完成计算。
- 运行参数 `{mode:"live"|"history"|"replay",version?,session_id?,capture_id?,start?,end?,step_s?,anchor?,fill?:"none"|"forward",max_age_s?,missing?:"keep"|"drop"|"fail"}`。默认 live，history/replay 需 start+end 或 session_id。指定 step_s 按固定间隔对齐，anchor 按非标签测点的流程节点 ID 对齐，两者互斥。不指定则使用原始时刻并集。session_id 限定归档数据，capture_id 用于指定 live 输入批次。默认不填充、保留缺失，前向填充需指定最大年龄。只有 live 可写计算测点或发起仿真请求。history 可保存数据集，replay 仅对照。按 Capture 触发时自动限定采集来源、会话与时刻。
- `GET /api/runs?limit=50` 返回 `{items,older,newer}`。`pipeline_id` 可指定已归档流程，`unknown_only=true` 只查存在 `unknown` 仿真操作的运行。先筛选再取 1 至 500 条。列表额外返回布尔值 `has_unknown_action`。计算完成和仿真操作结果未知可以同时成立。
- 记录按创建时间倒序，同刻后入队的在前。将 `older` 作为下次的 `before_id` 查看更早记录，将 `newer` 作为 `after_id` 反向翻页。两个游标值均为运行 ID，`null` 表示没有可用的相邻页。每次至多使用一个游标，游标无效或不属于本次筛选返回 422。翻页不冻结列表，状态改变或时钟回拨时可返回最新页重查。
- `GET /api/runs/{id}` 返回详情及响应时刻 `server_time`，便于判断待确认建议是否过期。调度运行附带 `schedule_epoch` 区分同一版本的多次启用。摘要字段为 `id,pipeline_id,pipeline_name,version,mode,status,created_at,started_at,finished_at,row_count,dataset_id,error,trigger`。`status` 取 `queued/running/succeeded/failed/cancelled/interrupted`，`error` 是字符串。详情含 `options`、`trace`（输入依据、版本等）、`columns`（含 timestamp）、`rows`（按列排列，最多 50 条预览）、`quality`（每个节点的 total、missing、filled、invalid）、`outputs`（最后一行的输出端口值，数组仅摘要）、`actions` 和 `logs`。时间和 ID 可以为 null。
- `GET /api/datasets?limit=100&offset=0&q=` 返回 `{items:[数据集],total:总数}`。每页 1 至 500 条，先按名称、数据集 ID 和流程 ID 做不区分大小写的子串匹配，再从最新记录分页。关键字最长 256 字符。
- `GET /api/datasets/{id}` 返回含 rows、quality、manifest 的详情。摘要含 `id,name,run_id,pipeline_id,version,created_at,row_count,columns,has_arrays,size_bytes`。`size_bytes` 为 ZIP 长度，新包还记录 `csv_bytes`。使用 `GET /api/datasets/{id}/download?format=csv` 或 `format=zip` 下载，详见[文件契约](06-dataset.md#文件契约)。
- `GET /api/status/workload` 按需查询 `queue` 与 `files`。队列包括实时和历史任务数 `live/history`、总名额及实时预留 `limit/reserved_live`、等待数及最长等待秒数 `queued/oldest_s`，以及按流程统计的 `captures` 积压。文件字段为 `database_bytes/objects_bytes/datasets_bytes/staging_bytes/partial`。内存库的 `files` 为 null，详见[统计范围](08-architecture.md#单机规模与运维边界)。
- 操作 `{id,run_id,operation,parameters,status,mode,created_at,expires_at,context,result,error}`。状态为 simulated/pending/executing/applied/rejected/failed/unknown。POST /api/actions/{id}/confirm 或 /reject body {}。默认工作台无模拟回调，仅记录 simulated。自动模式仅在隔离仿真回调、合格输入和布尔许可下启用。重复确认或已有更新批次时返回 409。

## 从已交付的数据集复用特征

`POST /api/datasets/{id}/derive` 读取生成该数据集时的流程快照。请求中的 `mapping` 将算法输入名映射到特征列名，省略时按同名推断。`constants` 可补充标量参数。名称不能同时出现在两个字典中，至少需要一个特征。响应为 `{pipeline,warnings}`，草稿使用新的 ID、版本 0 和手动触发。该请求不保存、不推理。示例可用于光镊演示库。

```json
{
  "model_id": "optical_power",
  "version": "1.0",
  "mapping": {"power_pd": "power_pd", "power_scale": "power_scale"},
  "constants": {"target_pd": 1}
}
```

将响应中的 `pipeline` 与所选运行参数一起提交到 `POST /api/pipelines/preview` 可先试算。若满意，再 PUT 保存并显式发布。具体取值、历史匹配差异与标签限制见[复用训练特征](04-computation.md#复用训练特征)。

## 最小试运行

以下内容可直接作为 `POST /api/pipelines/preview` 的请求体，无需先建立测点或注册算法。预期 `outputs.watts.value` 为 1.5。

```json
{
  "pipeline": {
    "id": "power_test",
    "name": "单位核对",
    "nodes": [
      {"id": "reading", "op": "constant", "params": {"value": 1500, "unit": "mW"}},
      {"id": "watts", "op": "convert", "params": {"unit": "W"}, "inputs": {"x": {"node": "reading"}}}
    ]
  },
  "options": {"mode": "live"}
}
```

请求校验或端口不兼容返回 422，缺失资源返回 404，版本和状态冲突返回 409，数据库故障返回 503。正式运行的 202 仅表示已入队。运行时错误写入对应运行详情，须另行查询。
