"""连接器私有映射。每个工作台数据库和数据来源独立保存一份。"""

import argparse
import json
import os
import re
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .protocol import IncompleteResponse, check_count, check_endpoints

BRANCHES = (("systems", "system", "name"), ("modules", "module", "name"),
            ("devices", "device", "displayName"), ("signals", "signal", "label"))


def parser(description):
    """两个命令共享网络、来源和映射目录选项，令牌不通过命令行传入。"""
    cli = argparse.ArgumentParser(description=description)
    cli.add_argument("--workbench", default="http://127.0.0.1:8000")
    cli.add_argument("--upstream", default=os.getenv("TWIN_UPSTREAM_URL", "http://127.0.0.1:8790"))
    cli.add_argument("--source", default="kuyuan", help="独立来源 ID，同一库中各采集端须不同")
    cli.add_argument("--directory", type=Path, default=Path("runtime_data/connectors/kuyuan"))
    return cli


def token():
    """只供上游客户端使用，严禁传给工作台或写入映射。"""
    return os.getenv("TWIN_UPSTREAM_TOKEN", "simulator-read-token")


def request(http, method, path, body=None):
    """检查工作台响应，展示校验错误但不回显大批量数据。"""
    response = http.request(method, "/api/" + path, json=body)
    if response.is_error:
        raise ValueError(f"{path} HTTP {response.status_code} {response.text[:400]}")
    return response.json()


def directory(tree):
    """先核实各层列表、身份与声明数量，完整空目录才可用于判断实体消失。"""
    if not isinstance(tree, dict) or tree.get("schemaVersion", "twin.v1") != "twin.v1":
        raise IncompleteResponse("目录格式或版本无效")
    rows = {}

    def visit(parent, parent_key, depth):
        children, kind, label = BRANCHES[depth]
        if not isinstance(parent.get(children), list):
            raise IncompleteResponse(f"目录缺少完整的 {children} 列表")
        counts = Counter()
        devices = []
        for raw in parent[children]:
            external = raw.get(kind + "Id") if isinstance(raw, dict) else None
            key = f"{kind}:{external}"
            if (not isinstance(external, str) or not external or external != external.strip()
                    or key in rows or (kind == "signal" and "," in external)):
                raise IncompleteResponse(f"外部标识重复或无效 {key}")
            if kind == "device":
                if raw.get("connectionState") not in ("running", "disconnected", "error"):
                    raise IncompleteResponse(f"{key} 缺少有效的 connectionState")
                devices.append(raw)
            rows[key] = dict(kind=kind, external=external, parent=parent_key,
                             name=raw.get(label) or external, raw=raw)
            counts[kind] += 1
            if depth + 1 < len(BRANCHES):
                subcounts, endpoints = visit(raw, key, depth + 1)
                counts.update(subcounts)
                devices.extend(endpoints)
        for _, descendant, _ in BRANCHES[depth:]:
            check_count(parent, descendant + "Count", counts[descendant])
        if kind != "signal":
            check_endpoints(parent, devices)
        return counts, devices

    visit(tree, None, 0)
    return rows


class Mapping:
    def __init__(self, options, model_id):
        """一个来源绑定一个上游地址，禁止换库、换服务器后复用旧映射。"""
        source = options.source
        if source == "pipeline":
            raise ValueError("pipeline 为计算测点保留，请指定独立的 --source")
        if source == "manual" or not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", source):
            raise ValueError("使用字母开头的来源 ID，manual 为手工录入保留")
        if not re.fullmatch("[0-9a-f]{32}", model_id):
            raise ValueError("无效的工作台模型标识")
        self.source = source
        self.model_id = model_id
        self.path = options.directory / model_id / (source + ".json")
        self.upstream = options.upstream.rstrip("/")
        url = urlsplit(self.upstream)
        if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or url.query or url.fragment:
            raise ValueError("上游只接受不含凭据或查询参数的 HTTP 地址")
        self.ids = {}
        self.pending = {}
        self._single_batch = False
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf8"))
            if (data["model_id"], data["source"], data["upstream"]) != (model_id, source, self.upstream):
                raise ValueError("映射来源不匹配，请使用独立的 --source")
            self.ids = data["ids"]
            self.pending = data["pending"]
            self._single_batch = data.get("pending_is_single_batch") is True
            if len(set(self.ids.values())) != len(self.ids):
                raise ValueError("映射中存在重复的内部 ID")

    def confirm_pending(self, existing):
        """仅在内存中确认上批。预览不落盘，正式提交前再将它与新批分开保存。"""
        if not existing.intersection(self.pending.values()):
            return
        # 旧版连续中断可能把未提交的新成员并入上批，快照无法区分未提交和人工删除。
        if not self._single_batch:
            missing = [key for key, uid in self.pending.items() if uid not in existing]
            if missing:
                raise ValueError(
                    f"旧映射 pending 仅部分可见，未确认 {len(missing)} 项（{'、'.join(missing[:5])}）。"
                    f"请先备份工作台和映射 {self.path}，按 connectors/kuyuan/README.md 核对提交与删除记录。"
                )
        self.ids.update(self.pending)

    def directory_keys(self):
        """附加的设备组合和监测边不参与上游增删比对。"""
        return {key for key in self.ids if not key.startswith(("group:", "edge:"))}

    def save(self, ids, pending=None):
        """完整写完再替换，保留已删除实体的映射以识别用户删除。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        document = dict(model_id=self.model_id, source=self.source, upstream=self.upstream,
                        ids=ids, pending=pending or {})
        if pending:
            document["pending_is_single_batch"] = True
        with NamedTemporaryFile(mode="w", encoding="utf8", dir=self.path.parent, delete=False) as f:
            json.dump(document, f, ensure_ascii=False, indent=2)
        Path(f.name).replace(self.path)
        self.ids = ids
        self.pending = pending or {}
        self._single_batch = bool(pending)
