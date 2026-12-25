# 03　从同一个任务比较六个平台

[总报告](README.md) · [光镊实验依据](04-optics.md)

以下是对照官方资料后的工程设计。示意图表达概念，未经厂商软件现场搭建或性能验证。测试题保持相同。实验员要用 A、B、C 和可选的标签 D 导出训练集。外部算法交付后，操作员要看懂模型输出，必要时经验证向设备申请一次操作，并通过后续读数核对。

## Palantir 的关键做法

| 问题 | 官方产品分工与一手资料 | 在 TwinCore 的选择 |
|---|---|---|
| 什么是设备，什么是操作 | [Ontology](https://www.palantir.com/docs/foundry/ontologies)管理对象类型、关系类型、动作类型等。[Action types](https://www.palantir.com/docs/foundry/action-types/overview)定义一组可提交的对象、属性、关系变化和副作用 | 设备、阵列和实验有自己的身份。测点有来源和规格。操作具有独立名称、参数、授权条件、执行器和回执。测量值不能被当作命令地址。 |
| 如何准备训练表 | [Pipeline Builder](https://www.palantir.com/docs/foundry/pipeline-builder)组织输入、转换和输出，支持预览与复用。[分支管理](https://www.palantir.com/docs/foundry/pipeline-builder/branches-overview)隔离在制修改 | 画布显示时间对齐与质量，节点侧边栏有少量样本、缺失原因和单位。单机先把草稿、发布版、执行版本分开，暂缓多人分支合并。 |
| 如何接算法 | [Modeling Objectives](https://www.palantir.com/docs/foundry/model-integration/objectives)围绕应用目标组织模型及相关资源。[线上部署](https://www.palantir.com/docs/foundry/manage-models/set-up-live)可暴露有输入输出契约的函数 | 用明确端口关联固定版本外部算法。保存端口语义、特征图、工件摘要、输入样例与验收基准。训练环境归算法方。 |
| 谁来使用成果 | [Workshop 与工作流](https://www.palantir.com/docs/foundry/app-building/overview)围绕对象、关系、操作组织应用。[Automate](https://www.palantir.com/docs/foundry/automate)表达条件检查和后续效果 | 工程师维护流程，值班人员只在操作卡核对建议、条件、有效期与复测。定时与批次触发必须有独立开关和失效代次。 |
| 如何追溯 | [Data Lineage](https://www.palantir.com/docs/foundry/data-lineage/navigation)支持在依赖图中导航。[Workflow Lineage](https://www.palantir.com/docs/foundry/app-building/overview)侧重应用、操作、函数等流程依赖 | 两个入口。训练表的一行向上展开至窗口成员、批次、校准版本。一次操作向上展开至许可、模型、流程版本，向下定位回读和复测。 |
| 是否需要大语言模型 | [AIP Logic](https://www.palantir.com/docs/foundry/logic/overview)用于构建、测试和发布大语言模型驱动的函数 | 当前合作方交付数值模型即可。以后可用于解释日志或生成待审草稿，不赋予设备执行权。 |

### 一次操作为什么需要独立回执

Palantir 的 [Webhook 官方说明](https://www.palantir.com/docs/foundry/action-types/webhooks)给出了两种不同的外部调用次序。Writeback 在对象变更前请求外部系统。若外部失败，可以阻止内部变更。但外部已成功后，内部仍可能失败。Side effect 在对象变更之后触发，多个副作用没有顺序保证。由此不能推出“本体属性更新成功就能证明设备到位”。这份资料说明平台与外部系统的集成机制，没有证明任何具体仪器、时延或物理联锁能力。

TwinCore 的仿真操作应保留已有的先登记、锁外调用、再记回执路径。后续实机研究应设定幂等请求 ID、设备侧生效截止、状态查询和核对流程。超时或断电后先查原 ID，再依据回读与操作日志决定后续处理。结果未知时阻止同一资源的冲突操作，不直接重发。

```text
训练视图       观测 A、B、C ── 对齐与质量 ── 特征定义 ─┐
              经确认的 D 标签 ── 目标时刻或试次 ────┴─ 数据集版本 → 外部训练

操作视图       批次 → 同版本特征 → 估计模型 → D_hat → 监控 / 残差
              目标 + 当前反馈 + 估计 → 策略 → 操作建议
              建议 → 授权、时效、联锁 → 主控请求 → 回读 → 独立复测
```

## 三种画布各自让用户看到什么

以下用同一台光镊装置举例，省略认证和具体传输。示意中的人工与执行器边界是本项目的设计。

### 数据产品视角，参考 Foundry

```text
[批次表] ──按采集 ID 关联─┬─[训练列预览]──[发布训练集 v7]
[图像资源]────────────────┤
[校准表] ──按生效区间─────┘
[已批准模型 v3]──[函数]──[设备详情页里的建议]──[操作表单]──[外部主控]
```

优先回答“这次训练用了哪些数据，改一列会影响哪些模型，谁批准了建议”。适合训练包和运行追溯。单机用户无需先理解对象本体管理、分支和部署服务，先用“复用特征”“查看当时版本”“检查受影响流程”满足需求。

### 事件视角，参考 Node-RED

[节点、连线、消息和子流程](https://nodered.org/docs/user-guide/concepts)便于表达事件进入后的路由。[Context](https://nodered.org/docs/user-guide/context)可以有不同作用域与持久化配置。[异常处理](https://nodered.org/docs/user-guide/handling-errors)区分节点上报的错误如何被捕获。

```text
[开始导出] → [历史查询] → [对齐与换算] → [打包] ──→ [下载完成]
[快帧到达] → [读取对应慢帧] → [HTTP 推理] → [条件分支] ─┬→ [待确认]
                            └→ [错误与诊断]           └→ [仅记录]
```

适合展示触发源、最近一次消息、通过与拒绝分支。图上显示一条事件的批次 ID、时间、时效和质量，比显示自由格式的大 JSON 更适合实验人员。核心测点、动作状态和队列游标仍持久化。图像在线路间传引用与规格，避免每一跳复制整幅图。调试视图按需读小块。

### 多速率信号视角，参考 Simulink

[Rate Transition](https://www.mathworks.com/help/simulink/slref/ratetransition.html)把不同采样率间的传递、数据完整性与确定性要求显式化。[跨速率诊断](https://www.mathworks.com/help/simulink/ug/resolving-rate-transitions.html)提示何时需要处理速率变化。

```text
[PD 快采] ──────┬→ [统一时间基准] → [记录训练数据]
[温度慢采] → [保持及失效条件] ┘

[目标] → [误差] → [策略] → [限制与许可] → [受控对象]
            ↑                              │
            └── [下一次测量，含延迟] ───────┘
```

这里的反馈箭头跨越真实时间。TwinCore 的单次计算图继续保持无环，每次采集生成新运行，显式记录两次运行之间的延迟。图上的“过去 2 秒内最后一条有效慢帧”必须说明按何种时钟、哪个会话、何时变为缺失。编辑器本身不提供确定性调度。

## 三个补充参照

| 参照 | 值得沿用的做法 | 本项目的具体验收 |
|---|---|---|
| ThingsBoard [Rule Engine](https://thingsboard.io/docs/user-guide/rule-engine/) 与 [RPC](https://thingsboard.io/docs/user-guide/command-and-control/) | 通过关系标识成功、失败和条件分支。命令有不同交付模式，部分超时无法直接区分未发送与未收到响应 | 显示未授权、未发出、执行中、结果未知、回读匹配、复测有效。过期的控制建议不得在重连后自动补发。 |
| Ignition [Tag History](https://docs.inductiveautomation.com/docs/8.3/ignition-modules/tag-historian/configuring-tag-history) | 质量、时间、原值与采样、死区配置共同决定历史含义 | 导出时说明历史策略。变化记录的条数不能充当曝光次数，缺测不按零训练。实验批次独立保全。 |
| LabVIEW [生产者与消费者](https://www.ni.com/en/support/documentation/supplemental/21/producer-consumer-architecture-in-labview0.html) 和 [设计考虑](https://www.ni.com/en/support/documentation/supplemental/22/design-considerations-in-labview-.html) | 用队列解耦不同速率的采集与处理 | 分别显示采集进度、积压长度、最老等待时间与已跳过数。训练归档逐条可追溯，在线显示允许合并，许可撤销优先处理。 |

## 推荐的界面与实现分工

保留一个画布和端口系统，提供“制作训练集”“实时计算”“带审批的仿真操作”三个起点。训练路径默认突出表格、列名、标签、对齐、缺失与数据出处。实时路径默认突出触发器、发布版、样例输入和时延。操作路径有专用核对卡，初始只读，显示授权范围与独立回读。执行路径不能靠切换一个下拉框获得设备权限。

前端负责拖拽、布局、连线反馈、草稿、预览与冲突恢复。领域层负责图的合法性、单位、形状、语义、跨图依赖和标签用途。应用层决定运行时快照、调度授权、数据可见性、提交与故障恢复。适配器解释设备协议与回读，现场主控负责实际时序、联锁和停止。四层各有自己的测试。这样的分工允许替换画布交互，不改变训练包或执行授权。
