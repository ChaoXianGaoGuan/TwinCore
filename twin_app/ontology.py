"""
第 1 层：模型定义层（Ontology / 元模型）。

这一层是 100% 通用的“图纸规则库”，【完全不包含任何具体厂商（如酷原、真空）的代码】。
它只负责 4 件纯粹的抽象工作：
1. 定义单层类型模板（EntityType）：长什么样、上级是谁、具备哪些能力标签；
2. 定义整套层级骨架（TwinSchema）：把若干个 EntityType 打包成一张图纸；
3. 通用合法性与无环校验（validate_schema）：防止用户画出 A -> B -> A 这种死循环；
4. 通用链式同构校验（validate_chain_isomorphism）：给定任意外部数据源的 N 层链条
   （例如酷原 4 层、或未来真空系统 3 层），校验它能否同构映射到用户定义的骨架上；
5. 提供 4 行递归遍历器（walk_nodes），供中枢和下游遍历任意深度的节点树。

运行自检（在 C:/项目/twincore 目录下）：
    .venv\\Scripts\\python.exe -m twin_app.ontology
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping, Sequence


# 约定好的标准能力标签常量（相当于“接口协议”，中枢和下游只认这些标签，不认死板的层名）
CAP_RUN_OPERATION = "run_operation"          # 可下发异步操作任务（如 840 光路一键启停）
CAP_CONNECTION_STATUS = "connection_status"  # 具有在线/离线连接状态（前端可点击查看的物理设备）
CAP_TIMESERIES_SIGNAL = "timeseries_signal"  # 可采集时序读数、写入历史库、画折线图


@dataclass(frozen=True)
class EntityType:
    """
    单个“类型模板”（相当于面向对象里的一个“类图纸”）。

    为什么用 @dataclass(frozen=True)？
    - @dataclass 自动生成构造函数，不用手写一堆 self.xxx = xxx；
    - frozen=True 表示对象创建后只读不可修改，防止运行中途不小心把图纸改乱。
    """

    type_id: str                        # 类型唯一编号（如 "system" 或用户自定义的 "A"）
    name: str                           # 类型展示名称（如 "光学子系统"）
    parent_type_id: str | None = None   # 父类型 ID；None 表示这是顶层根节点（用父指针表达树结构）
    capabilities: tuple[str, ...] = ()  # 能力标签元组（决定系统会对该层实例启用哪些功能）

    def to_dict(self) -> dict[str, Any]:
        """转为纯字典，方便通过 FastAPI 输出 JSON 或存入 SQLite。"""
        return {
            "typeId": self.type_id,
            "name": self.name,
            "parentTypeId": self.parent_type_id,
            "capabilities": list(self.capabilities),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> EntityType:
        """类方法（备用构造函数）：把前端传来的字典还原成不可变的 EntityType 对象。"""
        parent = raw.get("parentTypeId")
        return cls(
            type_id=str(raw["typeId"]).strip(),
            name=str(raw.get("name") or raw["typeId"]).strip(),
            parent_type_id=(str(parent).strip() if parent else None),
            capabilities=tuple(str(c).strip() for c in raw.get("capabilities", []) if str(c).strip()),
        )


@dataclass(frozen=True)
class TwinSchema:
    """
    一整套“数字孪生层级骨架”（由多个 EntityType 组成的树或森林）。
    """

    schema_id: str
    name: str
    types: tuple[EntityType, ...] = field(default_factory=tuple)

    def type_map(self) -> dict[str, EntityType]:
        """构建 {type_id -> EntityType} 哈希字典，方便后续 O(1) 快速查找。"""
        return {t.type_id: t for t in self.types}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaId": self.schema_id,
            "name": self.name,
            "types": [t.to_dict() for t in self.types],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> TwinSchema:
        return cls(
            schema_id=str(raw.get("schemaId", "custom")).strip() or "custom",
            name=str(raw.get("name", "自定义数字孪生模板")).strip(),
            types=tuple(EntityType.from_dict(t) for t in raw.get("types", [])),
        )


def validate_schema(schema: TwinSchema) -> None:
    """
    校验一张类型骨架图纸本身是否合法（图论里的 DAG / 森林合法性检验）：
    1. 至少包含 1 个类型；
    2. 每个 type_id 非空且互不重复；
    3. 每个非空的 parent_type_id 都必须指向骨架里真实存在的类型；
    4. 严禁出现循环引用（例如 A -> B -> A），否则递归遍历会无限循环爆栈。
    """
    if not schema.types:
        raise ValueError("类型骨架不能为空，至少需要定义 1 个类型模板")

    by_id: dict[str, EntityType] = {}
    for t in schema.types:
        if not t.type_id:
            raise ValueError("存在空的 typeId")
        if t.type_id in by_id:
            raise ValueError(f"类型 typeId 重复: '{t.type_id}'")
        by_id[t.type_id] = t

    for t in schema.types:
        if t.parent_type_id is not None and t.parent_type_id not in by_id:
            raise ValueError(f"类型 '{t.type_id}' 指定的父类型 '{t.parent_type_id}' 不存在")

    # 环检测：从每个节点沿着 parent_type_id 一直往上爬，若碰到已经走过的节点就说明有环
    for t in schema.types:
        visited: set[str] = set()
        curr: str | None = t.type_id
        while curr is not None:
            if curr in visited:
                raise ValueError(f"类型骨架存在循环引用（环路经过 '{curr}'），请修正上下级关系")
            visited.add(curr)
            curr = by_id[curr].parent_type_id


def validate_chain_isomorphism(
    schema: TwinSchema,
    source_levels: Sequence[str],
    mapping: Mapping[str, str],
    required_capabilities: Mapping[str, Sequence[str]] | None = None,
    require_root_top: bool = True,
) -> None:
    """
    通用链式同构校验器（适用于任意 N 层外部数据源！）：
    检查外部数据源的层级链 source_levels = (L0, L1, ..., Lk-1)
    能否通过 mapping 一一对应到用户骨架 schema 中的一条合法父子链上。

    参数说明：
    - schema                : 用户当前定义的骨架图纸；
    - source_levels         : 外部数据源从顶到底的层级名元组（如酷原 4 层、真空 3 层）；
    - mapping               : 映射字典 {外部层级名 -> 用户模板 typeId}；
    - required_capabilities : 外部数据源要求某些层级必须具备的能力标签；
    - require_root_top      : True 表示映射到的顶层必须是骨架根节点；
                              False 允许把外部树挂载到用户骨架的某个子树下（如 5 层整机树下的某分支）。
    """
    validate_schema(schema)
    if not source_levels:
        raise ValueError("source_levels 不能为空")

    by_id = schema.type_map()

    # 1. 检查所有外部层级都给出了映射，且目标类型在骨架中存在
    mapped_types: list[EntityType] = []
    for lvl in source_levels:
        target_id = mapping.get(lvl, "").strip()
        if not target_id:
            raise ValueError(f"映射表缺少外部层级 '{lvl}'")
        if target_id not in by_id:
            raise ValueError(f"外部层级 '{lvl}' 映射到了骨架中不存在的类型 '{target_id}'")
        mapped_types.append(by_id[target_id])

    # 2. 单射检查：不同的外部层级不能映射到同一个用户类型
    if len({t.type_id for t in mapped_types}) != len(mapped_types):
        raise ValueError(f"外部 {len(source_levels)} 个层级必须映射到互不相同的类型模板")

    # 3. 严格父子同构检查：每一层的 parent 必须正好等于上一层映射的类型
    if require_root_top and mapped_types[0].parent_type_id is not None:
        raise ValueError(
            f"顶层映射类型 '{mapped_types[0].type_id}' 必须是根节点（parentTypeId 应为 null）"
        )
    for idx in range(1, len(mapped_types)):
        parent_t = mapped_types[idx - 1]
        child_t = mapped_types[idx]
        if child_t.parent_type_id != parent_t.type_id:
            raise ValueError(
                f"层级不同构：'{child_t.type_id}' 的父类型应为 '{parent_t.type_id}'，"
                f"当前却是 '{child_t.parent_type_id}'"
            )

    # 4. 能力标签检查：确保后端和前端知道哪一层要查在线状态、哪一层要采时序曲线
    if required_capabilities:
        for lvl, req_caps in required_capabilities.items():
            if lvl not in mapping:
                continue
            target_t = by_id[mapping[lvl]]
            for cap in req_caps:
                if cap not in target_t.capabilities:
                    raise ValueError(
                        f"映射层 '{lvl} -> {target_t.type_id}' 缺少必需的能力标签 '{cap}'"
                    )


def walk_nodes(nodes: Sequence[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """
    通用递归树遍历器（深度优先 DFS，时间复杂度 O(N)）：
    把任意深度的嵌套 TwinNode 树“拉平”成一个惰性生成器，供单层 for 循环消费。
    """
    for node in nodes:
        yield node
        yield from walk_nodes(node.get("children", []))


def _demo() -> None:
    """独立量纲检查：不依赖任何硬件，验证 4 层、3 层同构及各类非法骨架拦截。"""
    # 场景 1：4 层自定义骨架 A -> B -> C -> D
    schema_4 = TwinSchema(
        schema_id="demo-4",
        name="自定义四级骨架",
        types=(
            EntityType("A", "光学系统", None, (CAP_RUN_OPERATION,)),
            EntityType("B", "功能模块", "A", ()),
            EntityType("C", "物理设备", "B", (CAP_CONNECTION_STATUS,)),
            EntityType("D", "监测通道", "C", (CAP_TIMESERIES_SIGNAL,)),
        ),
    )
    validate_chain_isomorphism(
        schema_4,
        source_levels=("system", "module", "device", "signal"),
        mapping={"system": "A", "module": "B", "device": "C", "signal": "D"},
        required_capabilities={"device": (CAP_CONNECTION_STATUS,), "signal": (CAP_TIMESERIES_SIGNAL,)},
    )
    print("[通过] 4 层自定义骨架同构校验成功")

    # 场景 2：3 层真空骨架（证明 ontology.py 完全通用，不绑死 4 层！）
    schema_3 = TwinSchema(
        schema_id="demo-vacuum-3",
        name="三级真空骨架",
        types=(
            EntityType("chamber", "真空腔", None, ()),
            EntityType("pump", "离子泵", "chamber", (CAP_CONNECTION_STATUS,)),
            EntityType("gauge", "压强读数", "pump", (CAP_TIMESERIES_SIGNAL,)),
        ),
    )
    validate_chain_isomorphism(
        schema_3,
        source_levels=("chamber", "pump", "gauge"),
        mapping={"chamber": "chamber", "pump": "pump", "gauge": "gauge"},
        required_capabilities={"pump": (CAP_CONNECTION_STATUS,), "gauge": (CAP_TIMESERIES_SIGNAL,)},
    )
    print("[通过] 3 层真空骨架同构校验成功")

    # 场景 3：有环骨架拦截
    try:
        validate_schema(
            TwinSchema("cyc", "有环测试", (EntityType("X", "X", "Y"), EntityType("Y", "Y", "X")))
        )
        raise AssertionError("应当拦截环路！")
    except ValueError as exc:
        print(f"[通过] 成功拦截环路: {exc}")

    # 场景 4：缺少能力标签拦截
    try:
        bad_schema = TwinSchema(
            "missing-cap",
            "缺能力测试",
            (EntityType("P", "设备", None, ()), EntityType("S", "测点", "P", ())),
        )
        validate_chain_isomorphism(
            bad_schema,
            source_levels=("dev", "sig"),
            mapping={"dev": "P", "sig": "S"},
            required_capabilities={"sig": (CAP_TIMESERIES_SIGNAL,)},
        )
        raise AssertionError("应当拦截缺失能力！")
    except ValueError as exc:
        print(f"[通过] 成功拦截缺失能力: {exc}")


if __name__ == "__main__":
    _demo()
