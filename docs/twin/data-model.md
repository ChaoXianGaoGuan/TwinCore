# 数据模型与接口

每个数据库使用一套活动模型，新库仅预置一个可编辑、删除的有向监测关系类型，删除后重启不会重建。实体类型数组 entity_types 的顺序只用于展示。node_id 全局唯一且稳定，type_id、property_id 和 relation_type_id 使用字母开头的 ASCII 标识，最长 64 字符。属性 ID 和属性名只需在本类型内唯一。界面复制类型时分配新类型和属性 ID，独立复制能力和属性，不复制实例。

```json
{"name":"光学平台","entity_types":[
  {"type_id":"optic","name":"反射镜","properties":[
    {"property_id":"diameter","name":"直径","value_type":"number","unit":"mm"}]},
  {"type_id":"stand","name":"支架"},
  {"type_id":"point","name":"测点","capabilities":{"timeseries_signal":"required"}}
],"relation_types":[
  {"relation_type_id":"mount","name":"安装于","inverse_name":"承载",
   "source_types":["optic"],"target_types":["stand"]}
]}
```

- GET 和 PUT /api/schema 读取和提交整份模板。已有实例的类型不能删除或换 ID。组合不使用实体模板。
- 静态属性支持 text、number、boolean、date（YYYY-MM-DD）和 enum（choices 非空且不重复）。只有数值可指定 unit。required 默认 false。改名保留原 ID。新增必填属性时已有实例不能缺值，建议先设为可选、补齐再切换。已有值时拒绝直接改单位或数据类型。
- POST /api/schema/validate 接收完整草稿，返回 conflicts、removed 和无冲突时的 confirmation。removed 逐属性列出实例总数 instances 及已填写值的节点 ids。涉及已有实例的属性删除须先向用户确认，再 PUT /api/schema?confirmation=令牌 提交相同草稿。过期或范围变化返回 409，采样刷新不影响确认。
- POST /api/nodes 创建人工节点，可传 properties 字典，如 {"diameter":25.4}。PATCH /api/nodes/{key} 支持 name、group_id（null 移至根）和 properties（整体替换，缺省保持原值）。所有节点均可编辑、移动和删除。POST /api/nodes/{key}/property 仍专用于实时观测。
- PUT /api/relations/{rid} 新增或编辑关系，正文包含 relation_id、relation_type_id、source_id、target_id。可选 evidence 记录来源，verification 取 unverified（默认）、observed 或 confirmed。DELETE 同路径只解除关系。GET /api/nodes/{key}/relations?direction=both 查询直接关联，可选 in、out。关系类型的 source_types 和 target_types 各自默认不限，directed 默认 true。无向关系两端可互换，反向不重复建边。
- 观测值保存 source_id、origin、value、quality、source_at、collected_at 及可选 observation_id、capture_id。质量可为 good、bad、stale、unavailable。两个时间字段均为 UTC Unix 秒，允许小数。未采集和数值零含义不同。图像和数组的 value 是资源引用，详见[实验归档与数组格式](pipeline/03-storage.md)。
- 删除实例前调用 `GET /api/nodes/{key}/delete-preview`。提交 DELETE 时用同一组 `points`，将预览返回的 `model_id` 和 `structure_revision` 作为 `model_id` 和 `revision` 查询参数。模型或结构版本不同会返回 409。旧调用可以只带 `revision`，这种用法无法识别切换到结构版本恰好相同的另一数据库。历史保留，旧标识封存。
- 告警确认不代表恢复。设备离线、异常质量、失锁和上游失败可产生告警，持续异常去重。

## 结构版本和实例标识

`GET /api/tree` 中的 `model_id` 标识数据库，`structure_revision` 是随模型持久化的结构版本，`revision` 是本进程的推送序号。提交模板、实例、组合、关系或规则时，结构版本随同事务递增。采样、告警确认和连接在线状态变化不影响结构版本。旧库首次补充结构版本后，请重新预览，沿用原模型 ID。属性删除的确认令牌也绑定模型 ID。

编辑实例时，建议将打开表单时的 `model_id` 和 `structure_revision` 分别作为 PATCH 正文的 `model_id` 和 `revision`。例如 `{"model_id":"原快照中的模型标识","revision":7,"name":"新名称"}` 只修改名称。属性字典如需改动仍应整体发送。服务在写锁内检查两项条件，过期或错库返回 409，调用方应保留草稿并核对最新结构。只传一项或传 null 返回 422，旧客户端两项均省略时仍按原方式编辑。节点 ID 和所属实体类型不能通过编辑替换。

单条创建和批量追加的 `node_id` 去掉首尾空白后为 1 至 120 个可打印字符，不能单独为 `.` 或 `..`，不能包含 `/`、`\`、`?`、`#` 或 `%`。显示名不受此路径限制。既有标识及历史外键保持原值。对路径中难以表达的旧标识，可去掉接口路径的 `/{key}`，改用 URL 编码的查询参数 `key`，其他参数、正文和返回值保持不变。例如给 `demo/device` 录入观测可用 `POST /api/nodes/property?key=demo%2Fdevice`。以下入口均支持这种写法。

| 方法 | 带查询参数 key 的路径 |
|---|---|
| PATCH、DELETE | `/api/nodes` |
| POST | `/api/nodes/property` |
| GET | `/api/nodes/relations`、`/api/nodes/delete-preview`、`/api/signals/history`、`/api/signals/history/range` |

## 组合和监测关系

GET /api/tree 的 groups 是平铺数组，每项包含 group_id、name、description、parent_group_id。组合与实例共用唯一标识空间，名称可以重复。实例的 group_id 为 null 时位于根目录。组合可为空、嵌套、多根，禁止成环，不拥有属性、能力、告警规则或业务边。

POST /api/groups 的所有请求都传当前 structure_revision 作为 revision。候选拓扑整批校验并提交，成功后返回 group_id 和 structure_revision。创建示例为 `{"action":"create","revision":2,"name":"光路","members":["m1","m2"]}`。

| action | 其他参数 | 结果 |
|---|---|---|
| create | name、可选 description、parent_group_id、members | 新建并移动所选成员 |
| edit | group_id、name、description | 替换名称与说明 |
| move | members、parent_group_id | 批量移动指定组合或实例，目标 null 表示根目录 |
| dissolve | group_id | 直接成员和子组合提升一级，保留所有实例 |

关系类型的 semantic 默认为 generic。measurement 必须有向，起点实际启用了时序能力，终点是另一实例。仍检查两端类型限制。允许多对多，同一对端点的不同监测类型在测点列表里去重。已关联时禁止关闭起点时序能力。POST /api/nodes 加 target_id 可原子创建测点及监测边，多个适用类型时还要传 measurement_type。POST /api/model/batch 支持在同一事务中追加 entity_types、relation_types、groups、entries、relations、rules，需携带 model_id 和 revision。

组合范围只汇总本组与子组合里的测点。实例范围包括自身和直接监测它的测点，跨组关联不扩大组合范围。告警回溯仍只选触发测点。

删除预览的 points 是可选关联测点，shared 标识同时监测其他实例的测点。默认仅删实例。若勾选测点，预览和 DELETE 都使用相同的重复查询参数，例如 `?points=p1&points=p2`。以返回的 ids 和 relations 核对删除范围，并在 DELETE 加 revision。保留历史和告警快照。

## 观测时间、去重和质量变化

- source_at 是可空的源测量时间。collected_at 是必填的采集时间。API 只接收数字秒，连接器负责解析上游时间。缺失、无法识别或不带时区的 ISO 字符串转换为 null。手动录入使用采集时间。
- observed_at 是派生概念，取 source_at，缺失时取 collected_at。实时卡片显示读数对应的时间。异常缓存仍显示原测量时间，同时标出采集时间。设备之间的时钟偏差无法依靠该转换消除。
- timeline_at 是历史查询返回的横坐标。good 记录取 observed_at，其他质量取发现异常时的 collected_at。异常仅用于断线、提示及状态统计，不参与有效曲线和极值。恢复后第一条正常观测按测量时间绘制。采集时间保留在明细中。
- 规则告警的 mark_at 和回溯中心取触发样本的 timeline_at。质量告警定位在异常发现时刻。无样本事件回退到 created。告警列表仍按后端判定时间 created 筛选和排序。
- observation_id 可省略。提供时必须在同一测点、同一来源下稳定且唯一。普通采样和采集归档对同一正常观测统一核对 value 和 source_at。读数不同、测量时间改变或在有无测量时间之间切换，整批返回 409，不更新实时值、历史、告警和归档。只改变 collected_at 的普通轮询可刷新实时状态，历史不会重复追加。异常报告可以沿用标识，质量变化仍按原规则处理。
- 检查范围为当前实时值、已保存的普通历史和完整采集归档。关闭历史、策略过滤或历史写入失败时，如果普通观测未归档且已从实时值中消失，平台不再有这条观测的比对依据。上游仍须保证身份稳定。普通观测可按相同身份和内容追加入档一次。普通历史保留首次写入信息，同一观测再次轮询和重启恢复实时值时保留已关联的批次。普通采样未提供标识时，不因时间或数值相同而合并正常观测。
- 连续相同异常只记录首次，质量变化和正常恢复优先于间隔和数值变化过滤。disabled 仍完全关闭历史写入。重启由已保存记录恢复，未落盘的重复轮询时间不持久化。
- 正常值的稳定身份还用于判断重传。相同来源已出现后续读数或质量异常时，重发较早的已知正常观测不会倒退当前值、触发或解除告警。恢复需报告一条新观测。连续轮询当前观测时，界面的采集时间可向前刷新。计算按原观测的测量时间判断时效，缺少测量时间时沿用首次留存的采集时间，重复轮询不能续期。
- 酷原连接器支持带时区的 ISO 时间、Unix 秒和十三位毫秒。优先使用上游 sampleId，只有确认源时间在单个测点内唯一时才使用 collect 的 --unique-source-time 选项。默认关闭。

## 每个实例的历史保存策略

POST /api/nodes 与 PATCH /api/nodes/{key} 可传顶层 history，例如 `{"history":{"mode":"interval","interval_seconds":0.5}}`。批量导入在 entries[].signal.history 中配置。GET /api/tree 返回 signals 下对应实例的 history。编辑时省略 history 保持原策略，传入对象整体替换策略。关闭时序能力时不能同时设置策略。

| mode | 行为 |
|---|---|
| all | 默认，保存独立观测，包括迟到观测 |
| disabled | 不追加历史，重启不从旧历史恢复最新值 |
| interval | 首条非迟到观测保存。后续按 observed_at 与最近成功保存的非迟到观测比较，达到最小间隔才保存。仅此模式必填 interval_seconds，支持正数小数秒 |
| on_change | 首条非迟到观测保存。后续 value 或 quality 与最近成功保存的非迟到观测不同才保存，不比较时间戳，不设数值死区 |

策略仅影响之后的普通历史写入，不清除旧记录。重启或编辑后仍使用已有历史作为比较基准。没有新采样时不会补点。实时更新、告警判断、完整采集归档和前端通知独立于历史筛选。数组变化按内容摘要、类型和形状比较。

## 存储与查询

template 保存模板，instances 保存结构，retired 封存已删除的 ID，samples 保存历史，incidents 保存告警。GET /api/tree 返回 template、nodes、latest、revision、structure_revision、model_id 和 source_errors。历史按插入顺序返回最近 1 至 1000 条。GET /api/alerts 返回最近 100 条。详细请求契约见运行中的 /docs。

实验会话、采集批次、成员和资源索引分别保存在 model_sessions、captures、capture_samples、observation_resources。SQLite 记录平台写入时刻 recorded_at，旧历史该字段为空。文件库的数组内容位于同名 `.objects` 目录，导出数据集位于 `.datasets` 目录。备份和恢复时要同时处理数据库和这两个目录，步骤见[停机检查](pipeline/03-storage.md#停机检查与恢复)。

## 节点和能力索引

GET /api/tree 的 nodes 数组和创建、改名响应只包含 node_id、type_id、name、group_id。按 node_id 查询同一快照的索引。

| 快照字段 | 内容 |
|---|---|
| property_values | 按节点、属性 ID 查询静态值，未填省略，零与假保留 |
| relations | 按关系 ID 保存跨节点关系 |
| signals | 测点的 source_id、origin、data_spec、兼容字段 value_type、unit，以及 history 和 display |
| connections | 连接来源 source_id 和状态 online，null 表示未知 |
| source_errors | 按来源 ID 保存最近一次主动报告的故障，null 表示正常 |
| latest | 最新观测值，未采集时没有条目 |
| rules | 按 rule_id 查询的规则，node_id 关联测点 |

capabilities 中 timeseries_signal 和 connection_status 默认 disabled。两者均支持 disabled、optional、required。

必需时序或连接在创建、模板升级时自动补齐（默认 number、空单位、连接未知）。已配置的能力不能直接在模板禁用。修改模板为可选不会清除已有配置。

单条创建 `POST /api/nodes` 按实体类型的时序策略处理。

| 策略 | 未指定 value_type 或值为 null | 指定 number、boolean、string 或 array |
|---|---|---|
| optional | 不开启。若附带非空 unit、非 manual 来源、history、display、origin 或 data_spec 配置，返回 422，实例不创建 | 按指定类型开启 |
| required | 自动开启 number，可指定单位、来源和历史策略 | 按指定类型开启 |
| disabled | 不开启，拒绝额外时序配置 | 返回 422 |

旧客户端如果用单位、来源或历史策略隐式启用可选数值测点，请补传 `"value_type":"number"`。例如 `{"type_id":"device","name":"功率计","value_type":"number","unit":"mW"}`。空单位、默认来源 manual 和 history=null 不会触发开启。已存在实例无需迁移。

创建时 connection=true 启用可选连接。PATCH 时通过 signal 对象新增时序配置，signal=false 关闭，存在规则、最新值、历史、采集归档或未恢复的质量告警时拒绝关闭。关闭历史后重启仍会检查活动告警，确认告警不能代替恢复。connection 可传布尔值。批量建模仍用 entries 中的 signal 对象明确启用。

array 测点必须声明固定形状的 data_spec。标量沿用原请求，服务按 number、boolean、string 分别补全 float64、bool、string 定义。旧 waveform 继续仅用于目录发现。数组不接受直接阈值比较，可先通过流程产生数值测点。

## 标准写入接口

工作台创建节点、保存或删除关系和规则时，在 `POST /api/nodes`、`PUT/DELETE /api/relations/{rid}`、`PUT/DELETE /api/rules/{rule_id}` 的查询参数中同时提交 `model_id` 和 `revision`。前者为读到的模型标识，后者取 `/api/tree` 的 `structure_revision`。组合命令在原有请求体中增加可选的 `model_id`。服务在写锁内复核，过期返回 409。旧客户端完全不传可选条件时仍按原契约处理，不具备相同的并发保护。仅传一半查询条件会返回 422。

数值测点可设置可选的 `display`。POST /api/nodes 和 PATCH /api/nodes/{key} 使用顶层字段，与 history 并列。批量创建的配置位于 entries[].signal.display。GET /api/tree 从 signals[node_id].display 返回配置。旧记录没有此字段时按自动显示。PATCH 省略字段保留原配置，显式 null 清除配置。可选测点创建时仍须显式指定 value_type。布尔、文本、数组、波形不接受非空显示配置。

| 配置示例 | 含义 |
| --- | --- |
| `{"mode":"auto"}` | 自动保留至多 6 位有效数字，去掉末尾无效零。舍入后绝对值达到 10⁷ 或介于 0 与 10⁻⁴ 之间时显示科学计数法 |
| `{"mode":"fixed","digits":3}` | 固定小数位，允许 0 至 15 位 |
| `{"mode":"significant","digits":4}` | 保留有效数字，允许 1 至 15 位 |
| `{"mode":"scientific","digits":4}` | 科学计数法，含首位共 1 至 15 位有效数字 |

显示配置只影响读数文本。采集、变化判断、数据库原始值、告警判定、统计和曲线坐标都使用原始数值。告警触发快照保留原值。自定义显示精度可能使不同的相邻值看起来相同，必要时展开原始值。显示位数不代表仪器测量精度。

创建或编辑测点可指定 source_id，缺省创建为 manual，切换来源只影响后续写入。手工录入只写 manual。pipeline 保留给服务内部的计算结果，外部提交该来源的采样或采集批次会返回 409。来源标识使用与类型 ID 相同的格式。数据地址由外部脚本管理。

| 接口 | 约定 |
|---|---|
| POST /api/model/batch | 传 model_id、revision（来自 /api/tree 的 structure_revision）、entity_types、entries、rules。只追加，冲突时整批回滚。每个 entry 包含 node，可选 properties、signal 和 connection。初始规则只能指向本批新节点 |
| GET /api/sources/{source_id}/targets | 返回 model_id、非 waveform 的测点 ID 数组 signals 和连接节点 ID 数组 connections。带 `include_specs=true` 时追加 `specifications`，按测点 ID 提供 value_type、origin、unit 和 data_spec。规格列表也列出 waveform，不能将其当成普通采样目标 |
| POST /api/samples/batch | 传 source_id、samples，按节点 ID 提交独立标量或数组。跨来源拒绝，已删除的外部目标跳过，返回 accepted、skipped。传输批次不创建采集归档 |
| POST /api/sessions | 按稳定 session_id 创建实验会话。可通过 POST /api/sessions/{session_id}/close 结束 |
| POST /api/captures | 按稳定 capture_id 一次提交完整采集批次及成员，可关联活动会话。缺少成员、来源冲突或资源写入失败时整批拒绝 |
| GET /api/sessions、GET /api/captures | 分页查询，路径后附标识可获取详情。采集详情包含 samples 和采集时的 signals 定义 |
| GET /api/resources/{resource_id} | 校验并下载小端、C 顺序的原始数组字节 |
| POST /api/connections/batch | 传 source_id、states（节点 ID 到布尔值或 null 的映射），仅变化时提交 |
| PUT /api/sources/{source_id}/status | 传 error，非空文本表示异常，null 表示恢复，每个来源独立告警，可带正有限数 timeout_seconds |

采样来源只需在批次顶层声明。兼容旧客户端在单条读数中重复传相同的 source_id。显式传入不同值（包括 manual）会导致整批返回 422，不再静默覆盖。此检查在跳过已删除的外部目标之前进行。批次来源与测点配置不符仍返回 409。失败批次不更新实时值、不保存历史、不触发采样告警。不同来源的读数请分批提交。

普通上报和完整归档的 `samples`、连接批次的 `states` 都按节点标识去除首尾空白。如果不同键经处理指向同一个节点，例如 `"p"` 和 `" p "`，整批返回 422。属性和端口使用严格的 ASCII 标识，带空白的键本身即不合法。

例如下面的批次向配置为 lab 的测点 p 提交一条采样。

```json
{"source_id":"lab","samples":{"p":{"value":0,"quality":"good","source_at":1797469999.15,"collected_at":1797470000,"observation_id":"sample-7"}}}
```

## 监控只读查询

时间参数 start、end 使用 Unix 秒，可带小数，范围包含起点、不含终点。起止颠倒或相等返回 422。旧历史和告警列表接口保持原有行为。

| GET 路径 | 响应 |
|---|---|
| `/api/signals/{key}/history/range?start=...&end=...&limit=10000` | 按 timeline_at、写入序号升序返回 items，附带 late。limit 为 1 到 10000，超限保留最近 limit 条并标记 truncated。缺少历史时返回空数组 |
| `/api/alerts/active` | 所有活动告警的 items 与总数 total，包含已确认但尚未恢复的事件 |
| `/api/alerts/range?start=...&end=...` | 按 mark_at 查询区间内的曲线标记，最多返回最新 10000 条。total 为本次返回条数，超限标记 truncated |

告警摘要含 id、topic、message、created、acknowledged、可空的 node_id 与 rule_id。规则告警按触发快照关联测点，质量告警由 value/ 主题定位。系统告警不映射到测点。实时范围接口只返回有限条记录。历史分析另用以下只读接口。

- POST `/api/history/trends` 接收 node_ids（1 至 6 个）、start、end。结果按测点标识索引，每点含 items、over_limit、gaps 和 stats。按 timeline_at 和写入序号升序返回原始样本，超过 10000 条时 items、gaps 均为空且 over_limit 为真。stats 总是覆盖查询成功的完整区间，含 total、good、abnormal 和 min、max。极值只统计质量 good 的数值，包含已保存的迟到样本，排除布尔值。极值为 {value, at}，并列取最早时刻，无数值时为 null。
- gaps 含 start、end 和 kind。source 表示单一外部来源故障告警与区间的交集，起点是检测时间，实际断采可能更早。suspected 表示疑似缺采，仅对当前为全部或间隔保存的同源外部观测启用。至少五个正间隔，且至少四分之三落在中位数上下 25% 内时，标记超过中位数与保存间隔较大者三倍的空档。已知故障优先。当前保存策略不代表历史配置，推断只供参考。
- POST `/api/history/records` 接收 node_id、start、end、可选 limit（默认 50，最多 100）和 cursor。返回 items、next_cursor，按 timeline_at 和序号倒序。后续页须使用相同区间及测点，首屏固定最大写入序号。明细独立于趋势请求。
- GET `/api/alerts/{alert_id}` 返回与告警历史列表单项一致的持久化事件，保留原始规则与采样快照。不存在时返回 404。

## 告警规则

GET /api/rules 返回规则字典。PUT /api/rules/r1 创建或替换下列规则，路径和正文的 rule_id 必须一致，已有规则不能换节点。DELETE /api/rules/r1 删除规则。

```json
{"rule_id":"r1","node_id":"temp_001","name":"温度过高","operator":"gt","threshold":80,"enabled":true}
```

- 同一测点可配多条规则。数值支持 gt、gte、lt、lte、eq、ne，布尔与文本支持 eq、ne。阈值类型须与测点一致。波形不接受规则。
- 从下一次质量为 good 的采样开始判断。每条规则独立触发和恢复，主题为 rule/规则标识。质量异常单独告警，不能证明已有越限已经恢复。修改、停用或删除规则会关闭该规则的活动事件。历史事件的 rule 字段保留原始触发条件，非规则事件或无快照的旧记录为 null。
- 导入脚本可以为新节点附带初始规则，重复导入不覆盖或重建用户修改、删除的规则。

GET /api/alerts 的 sample 字段保存质量或规则告警首次触发时的完整观测，包括 value、quality、source_id、collected_at 和 source_at。无触发观测时为 null。关闭历史保存仍保留这份快照，确认、持续命中和恢复不覆盖快照。

## 告警生命周期与历史查询

`POST /api/alerts/{id}/ack` 在首次确认时保存 acknowledged_at。确认与恢复独立，已恢复的事件仍可确认。重复确认不改时间、不重复发事件。关闭时写入 recovered_at 和 close_reason。三列随旧库启动补齐，既有事件缺失的时间和原因保持 null，时间用 UTC Unix 秒。

| close_reason | 含义 |
| --- | --- |
| recovered | 告警条件恢复 |
| rule_changed / rule_disabled / rule_deleted | 规则修改、停用或删除 |
| node_deleted / connection_removed | 实例删除或移除连接能力 |

`GET /api/alerts/history` 返回 items 与 next_cursor，末页为 null。支持 start、end（按 created 左闭右开，可单独传）、active、acknowledged、node_id、rule_id 和 limit（1 至 100，默认 30）。所有条件取交集。下一页原样带回筛选条件和 cursor。事件按 created、id 倒序，首屏固定最大事件编号。确认和恢复状态按每次读取时的实际值过滤，不冻结状态。旧 `GET /api/alerts` 仍返回最近 100 条列表。

响应含事件 ID、主题、消息、发生和处理时间、活动和确认标志、关闭原因、node_id、rule_id、rule 与 sample。按历史规则快照或质量、连接主题定位节点。系统事件不强行关联测点。删除规则或节点不回写历史快照。回溯使用事件发生时间前后 300 秒的实存采样，首次触发快照单独展示。

## 采样与健康状态

POST /api/nodes/{key}/property 成功表示读数已被实时模型接收，历史和告警订阅者的执行结果需另查 GET /api/status。未通过校验的批次不会发布。订阅失败不撤销实时值，也不自动补写。

GET /api/status 返回 revision，并返回以下内容。

- sources 按 source_id 索引。last_report_at、last_success_at 是服务端接收的 Unix 秒，首次即失败时成功时间为 null。timeout_seconds 省略或为 null 表示本次报告取消该来源的持续超时检测，手工录入无需报告。timed_out 表示报告超时，error 为当前错误或 null。每次报告更新版本。上次成功、检测期限和订阅故障计数只在本次进程内有效。
- subscribers.alerts.pending 是判定曾失败且尚未收到成功处理的非迟到有效观测的测点 ID 数组。其他测点处理成功后服务可恢复，但这些测点仍待判定。upstream_alerts.pending 同理记录待复核来源。

- storage 每 15 秒更新。checked_at 为 Unix 秒，total_bytes 和 free_bytes 为数据库所在分区的总量和剩余量，database_bytes 仅统计主库文件。thresholds_gib 依次为严重、警告、提醒阈值。level 取 normal、notice、warning、critical、unknown 或 memory。探测失败和内存库不返回容量。
- subscribers 以订阅名称为键。history 表示历史批次，history_cache 表示模型变更后的历史基准缓存维护，alerts 表示采样告警处理，websocket 表示通知调度成功与否，不保证客户端收到。healthy 初始为 null，之后为最近一次实际处理成功与否。历史无待写样本和告警纯迟到批次不更新成功时间。last_success、last_failure 为 Unix 秒，last_error 为最近失败的错误类别。failure_count 统计失败次数，failed_samples 统计失败批次的总样本数。恢复后保留累计值，进程重启清零。各订阅者独立计数，同一批样本可能在多处受影响。


## 迟到观测

按同一测点、同一来源的时间轴比较，严格早于上一次独立观测或质量变化时视为迟到。同一时间允许多条独立记录，以写入序号排序。连续过期轮询更新实时采集时间，不推进首次发现异常的时间。只有测量时间不早于该异常的正常观测才能恢复实时状态。切换来源后重新建立比较基准。

仅 all 模式保存迟到读数，GET /api/signals/{key}/history 按写入顺序返回并附带 late 布尔值。重启恢复、最新值和实时告警均跳过迟到记录。

## WebSocket 增量协议

连接 /ws/live 后收到 kind 为 resync 的帧，浏览器读取 GET /api/tree。此快照包含 revision、source_errors 和 health，前端无需定时查询 /api/status。后续每个版本一帧。示例省略诊断详情。

```json
{"revision":8,"kind":"samples","subscribers":{},"events":[
  {"type":"samples_updated","source":"manual","samples":{"p1":{"value":85,"quality":"good","source_at":null,"collected_at":1000}},"late":[]},
  {"type":"alarm_raised","alarm_id":3,"topic":"rule/high","message":"温度 过高"}
]}
```

- samples_updated 中 samples 只含用于更新实时显示的读数。late 列出本轮迟到或被后续观测取代的测点标识，历史是否落盘取决于 history 订阅者。若迟到的归档恰好补齐当前读数的批次身份，该键也会出现在 samples 中，携带当前值和补齐的 capture_id，不倒退轮询时间或重复判警。
- alarm_raised、alarm_updated、alarm_recovered、alarm_acknowledged 分别表示产生、消息变化、恢复和确认。所有页面接收新告警提示，告警页按需查询记录。
- source_report 的 source 与 sources 中的单条状态一致，普通心跳不触发全树重载。storage_status 和 upstream_status 更新资源及上游状态。subscriber_failed、subscriber_recovered 表示订阅者故障和恢复。每帧附送订阅诊断信息，websocket 的调度状态反映上一次调用结果。
- schema_changed、nodes_changed、relations_changed、groups_changed、connections_changed、rules_changed 通知浏览器重取模型。版本跳跃、重连或队列溢出也需要重取快照。消息不持久化，重连不会补发历史提醒。
- 工作台加载快照时，临时保留至多 32 帧、累计 1,048,576 个文本字符的连续增量。超限或发现缺口时提示重新同步。若快照仍未追上最低要求的序号，最多再读 4 次。仍未追上时展示上次完整状态与重试入口。不同连接的序号不会合并。
