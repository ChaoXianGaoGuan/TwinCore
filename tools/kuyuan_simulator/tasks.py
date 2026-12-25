"""Local-only v2.1 task executor. Never imports or calls a hardware driver."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import os
import secrets
import threading
import time
import uuid
from pathlib import Path

from fastapi import Request, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .service import utc_iso, parse_time

TERMINAL = {"succeeded", "failed", "blocked", "cancelled", "manual_recovery_required"}
ACTIVE = {"queued", "running", "cancellation_requested"}


class RunInput(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    systemId: str|None=Field(default=None,max_length=80)
    expectedPlanRevision: str=Field(pattern=r'^[a-f0-9]{64}$')
    reason: str|None=Field(default=None,max_length=200)
    parameters: dict|None=None
    actionId: str|None=Field(default=None,min_length=1,max_length=256)
    fromActionId: str|None=Field(default=None,min_length=1,max_length=256)
    skipCompleted: bool=False


class TaskError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def parameter_schema():
    def number(key, label, default, low, high, step, unit="", nullable=False):
        return {"key": key, "name": key, "label": label, "displayName": label, "type": "number", "default": default,
                "minimum": low, "maximum": high, "min": low, "max": high, "step": step,
                "unit": unit, "nullable": nullable}
    def boolean(key, label, default=True):
        return {"key": key, "name": key, "label": label, "displayName": label, "type": "boolean", "default": default}
    def enum(key, label, choices, default=None):
        return {"key": key, "name": key, "label": label, "displayName": label, "type": "enum", "enum": choices,
                "default": default if default is not None else choices[0]}
    return [
        number("roles.1844-seed.targetA", "种子源目标电流", 6.5, .1, 60, .1, "A"),
        number("roles.1844-amp.targetA", "1844放大器目标电流", 10.5, .1, 60, .1, "A"),
        number("roles.1544-amp.targetA", "1544放大器目标电流", 13, .1, 60, .1, "A"),
        enum("doublingLock.mode", "锁定模式", ["relock", "lock", "scan"]),
        number("doublingLock.sweepRangeVpp", "扫描范围", .5, 0, 6, .001, "Vpp"),
        number("doublingLock.lockThresholdPeakFraction.0", "峰顶比例下限", .2, .01, .99, .01),
        number("doublingLock.lockThresholdPeakFraction.1", "峰顶比例上限", .5, .01, .99, .01),
        boolean("autoLock.enabled", "自动锁定"),
        number("autoLock.sweepTimeoutS", "扫描超时", 30, 1, 120, 1, "s"),
        number("autoLock.lockTimeoutS", "锁定超时", 30, 1, 120, 1, "s"),
        number("autoLock.confirmSeconds", "确认时间", 2, 0, 30, .5, "s"),
        boolean("lockCheck.requireIsLock", "要求锁定读回"),
        number("lockCheck.errorPpMaxV", "误差峰峰值上限", None, 0, 10, .01, "V", True),
        number("doublingLock.lockThresholdMv", "固定锁定阈值", None, 0, 10000, 1, "mV", True),
        boolean("precilock.enterSweepMode", "锁定前进入扫描"),
        number("precilock.fastGain", "快反馈增益", 1000, 0, 16000, 1),
        number("precilock.slowGain", "慢反馈增益", 1000, 0, 60000, 1),
        enum("precilock.pip", "PIP档位", ["Shorted", "10kHz-100kHz", "3.3kHz-33kHz", "1kHz-10kHz", "330Hz-3.3kHz", "100Hz-1kHz", "33Hz-330Hz", "10Hz-100Hz", "3.3Hz-33Hz"]),
        enum("precilock.diff", "微分档位", ["Shorted", "1MHz", "330kHz", "100kHz", "33kHz", "10kHz", "3.3kHz", "1kHz"]),
        enum("precilock.int", "积分档位", ["Shorted", "10kHz", "3.3kHz", "1kHz", "330Hz", "100Hz", "33Hz"]),
        boolean("precilock.intPure", "纯积分", False),
        enum("precilock.arb", "超慢PIP", ["Shorted", "0.3-15Hz", "1-50Hz", "3-150Hz"]),
        enum("precilock.fastReverse", "快反馈极性", ["x1", "x-1"]),
        enum("precilock.slowReverse", "慢反馈极性", ["x1", "x-1"]),
        number("precilock.modFreq", "调制频率", 100, 0, 20000, 1, "kHz"),
        number("precilock.modPhase", "调制相位", 0, 0, 360, 1, "°"),
        number("precilock.modIntensity", "调制幅度", 0, 0, 1023, 1),
        number("precilock.errorOffset", "误差偏置（8000为0V）", 8000, 0, 16000, 1, "raw"),
        number("precilock.fastOutput", "快反馈输出上限", 0, 0, 5, .001, "V"),
        number("precilock.slowOutput", "慢反馈输出上限", 0, -1, 5, .001, "V"),
        number("sequencePolicy.stepIntervalS", "动作最小写入间隔", 1, .1, 10, .1, "s"),
    ]


class TaskSimulator:
    def __init__(self, simulator):
        self.simulator = simulator
        from .devices import SimulatedDevices
        self.devices = simulator.devices = SimulatedDevices(simulator)
        self.lock = threading.RLock()
        self.path = simulator.settings.data_dir / "tasks.json"
        self.runs: dict[str, dict] = {}
        self.idempotency: dict[str, dict] = {}
        self.workers: set[asyncio.Task] = set()
        # These defaults are public, local-test credentials, not real API secrets.
        self.execute_token = os.environ.get("KUYUAN_SIMULATOR_EXECUTE_TOKEN") or "simulator-execute-token"
        self.read_token = os.environ.get("KUYUAN_SIMULATOR_READ_TOKEN") or "simulator-read-token"
        if secrets.compare_digest(self.execute_token, self.read_token):
            raise ValueError("模拟器执行令牌与只读令牌必须不同")
        self.config = {"scenario": "success", "actionDurationSec": 1.5, "failActionId": "ramp-1844-amplifier",
                       "dispatchEnabled": True, "observationAvailable": True}
        if self.path.is_file():
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            self.runs = doc.get("runs", {})
            self.idempotency = doc.get("idempotency", {})
            for run in self.runs.values():
                if run["status"] in ACTIVE:
                    run["status"] = "failed"
                    run["error"] = {"code": "backend_restarted", "message": "模拟器重启，执行未重放，请人工核查。"}
                    run["completedAt"] = utc_iso()
                    run["updatedAt"] = run["completedAt"]
                    run["finalFocus"] = self.focus(run)
                    self.event(run, "failed", "模拟器重启，未重放任何动作")
            self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "runs": self.runs, "idempotency": self.idempotency}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def prepare_840_demo(self):
        """Reset only the local 840 plant; preserve history and unrelated channels."""
        from .service import PDH_STATISTICS
        from dataclasses import replace

        currents = ('precilasers-amp-com6', '1-1844', '2-1544.amp')
        required = {d + ':' + s for d in currents for s in
                    ('amp_total_current', 'amp_current1', 'amp_current2', 'amp_current3', 'amp_current_power')}
        required.add('1-1844:amp_pd1')
        required.update('precilock-com5:' + s for s in
                        ('is_lock', 'sweeping_range', 'lock_threshold', 'transmission', 'error', *PDH_STATISTICS))
        with self.lock, self.simulator.lock:
            if any(r['status'] in ACTIVE for r in self.runs.values()):
                raise TaskError(409, 'device_busy', '存在活动设备任务，请等待任务结束后再预处理')
            missing = sorted(required - self.simulator.channels.keys())
            if missing:
                raise TaskError(422, 'demo_points_missing', '840演示所需测点缺失：' + '、'.join(missing))
            for device in (*currents, 'precilock-com5'):
                self.devices.overrides[device] = True
                self.devices.faults[device] = 'none'
            for device in currents:
                self.devices.outputs[device] = False
                self.devices.current(device, 0)
            self.devices.lock_mode(False)
            self.devices.write('precilock-com5', 'sweeping_range', 2.0)
            self.devices.write('precilock-com5', 'lock_threshold', 0)
            for signal in PDH_STATISTICS:
                channel = self.simulator.channels['precilock-com5:' + signal]
                self.devices.configure(channel, replace(channel.config, mode='constant', deriveFromWaveform=True))
            for point_id in sorted(required):
                self.simulator.set_running(point_id, True)
            self.simulator._save_state()
            return {'preparedAt': utc_iso(self.simulator.clock()), 'simulated': True,
                    'operationId': 'laser.840.start.v1', 'pointCount': len(required),
                    'taskConfig': dict(self.config),
                    'points': [self.simulator.sample(p, count=True) for p in sorted(required)]}

    def authorize(self, request: Request, execute=False):
        grant=getattr(request.state,'partner_grant',None)
        if grant:
            if ('operations:execute' if execute else 'operations:read') not in grant['scopes']:
                raise TaskError(403,'forbidden','缺少任务读取或执行权限')
            return grant['actorId']
        supplied = request.headers.get("authorization", "")
        if not supplied.startswith("Bearer "):
            raise TaskError(401, "invalid_credentials", "任务接口需要Bearer令牌")
        token = supplied[7:]
        full = secrets.compare_digest(token, self.execute_token)
        read = secrets.compare_digest(token, self.read_token)
        if not (full or read):
            raise TaskError(401, "invalid_credentials", "令牌无效")
        if execute and not full:
            raise TaskError(403, "forbidden", "缺少operations:execute权限")
        return "simulator-operator" if full else "simulator-reader"

    def operations(self, system_id=None):
        if system_id and system_id != "ultrastable-cavity":
            return []
        return [self.definition(f"laser.840.{kind}.v1") for kind in ("start", "stop")]

    def definition(self, operation):
        if operation not in {"laser.840.start.v1", "laser.840.stop.v1"}:
            raise TaskError(404, "operation_not_found", "模拟器没有该操作")
        start = operation == "laser.840.start.v1"
        fixture = Path(__file__).with_name('fixtures') / f'{operation}-20261027.json'
        actions = json.loads(fixture.read_text(encoding='utf-8-sig'))['data']['actions']
        with self.simulator.lock:
            blockers = self.devices.blockers(actions)
        if self.config['scenario'] == 'blocked':
            blockers.append({'code':'device_offline','message':'模拟故障：设备离线'})
        return {"operationId": operation, "displayName": "840 nm光路启动" if start else "840 nm光路关闭",
                "systemId": "ultrastable-cavity", "executionKind": "hardware", "simulated": True,
                "hardwareExecutionEnabled": self.config["dispatchEnabled"],
                "canExecute": self.config["dispatchEnabled"] and not blockers,
                "blockerCount": len(blockers), 'blockedReasons':blockers, "stepCount": 12 if start else 8,
                'localExecution':True,'supportedSystemIds':['ultrastable-cavity'],
                'supports':{'localExecution':True,'statePreview':False,'skipCompleted':False,'expectedPlanRevision':True},
                "links": {"plan": f"/api/v2/operations/{operation}/plan"}}

    def validate(self, operation, overrides):
        if not isinstance(overrides, dict):
            raise TaskError(422, "invalid_parameters", "parameters必须为对象")
        if operation.endswith("stop.v1") and overrides:
            raise TaskError(422, "invalid_parameters", "关闭操作不接受参数覆盖")
        defaults = {p["key"]: p["default"] for p in parameter_schema()}
        schema = {p["key"]: p for p in parameter_schema()}
        for key, value in overrides.items():
            spec = schema.get(key)
            if spec is None:
                raise TaskError(422, "invalid_parameters", f"不支持的参数：{key}")
            if value is None and spec.get("nullable"):
                defaults[key] = None
                continue
            valid = type(value) is bool if spec["type"] == "boolean" else value in spec["enum"] if spec["type"] == "enum" else (
                type(value) in (int, float) and math.isfinite(value) and spec["minimum"] <= value <= spec["maximum"]
                and math.isclose((value - spec["minimum"]) / spec["step"], round((value - spec["minimum"]) / spec["step"]), abs_tol=1e-6))
            if not valid:
                raise TaskError(422, "invalid_parameters", f"参数类型、范围或步长无效：{key}")
            defaults[key] = value
        if defaults["doublingLock.lockThresholdPeakFraction.0"] >= defaults["doublingLock.lockThresholdPeakFraction.1"]:
            raise TaskError(422, "invalid_parameters", "峰顶比例下限必须小于上限")
        return defaults

    def plan(self, operation, overrides=None):
        definition = self.definition(operation)
        values = self.validate(operation, overrides or {})
        # Captured read-only upstream plans are data, never executable commands.
        fixture = Path(__file__).with_name('fixtures') / f'{operation}-20261027.json'
        plan = json.loads(fixture.read_text(encoding='utf-8-sig'))['data']
        with self.simulator.lock:
            for action in plan['actions']:
                device=action['deviceId']
                action['before'].update(connectionState=self.devices.connection_state(device),
                    isLock=self.devices.value(device,'is_lock'),sweepingRange=self.devices.value(device,'sweeping_range'),
                    totalCurrent=self.devices.value(device,'amp_total_current'))
        if operation.endswith('start.v1'):
            targets = {'ramp-1844-seed':('1844 种子源升流到', 'roles.1844-seed.targetA'),
                       'ramp-1844-amplifier':('1844 放大升流到', 'roles.1844-amp.targetA'),
                       'ramp-1544-amplifier':('2-1544 放大升流到', 'roles.1544-amp.targetA')}
            for action in plan['actions']:
                key = targets.get(action['actionId'])
                if key and key[1] in (overrides or {}):
                    value = values[key[1]]
                    action['target']['value'] = action['command']['parameters']['value'] = value
                    action['displayName'] = f'{key[0]}{value:g} A'
                if action['actionId'] == 'configure-doubling-sweep' and 'doublingLock.sweepRangeVpp' in (overrides or {}):
                    value = values['doublingLock.sweepRangeVpp']
                    action['target']['value'] = action['command']['parameters']['value'] = value
                    action['displayName'] = f'设置锁频器扫描范围为 {value:g} Vpp'
                    plan['parameterEffects']['doublingLock.sweepRangeVpp']['currentVpp'] = value
                if action['actionId'] == 'set-doubling-threshold':
                    action['command']['parameters']['fraction'] = [values['doublingLock.lockThresholdPeakFraction.0'], values['doublingLock.lockThresholdPeakFraction.1']]
            if overrides:
                for phase in plan['phases']:
                    members = [a for a in plan['actions'] if a['phaseId'] == phase['phaseId']]
                    phase['displayName'] = '；'.join(a['displayName'] for a in members)
                    for action in members:
                        action['phaseName'] = phase['displayName']
                plan['appliedParameters'] = copy.deepcopy(overrides)
            plan['policy'].update(stepIntervalS=values['sequencePolicy.stepIntervalS'], sweepRange=values['doublingLock.sweepRangeVpp'])
        # The plan schema and reference mappings stay identical to the capture;
        # runtime health/permissions and effective simulation defaults are local.
        result={**definition, **plan, 'simulated':True,
                'effectiveParameters':values if operation.endswith('start.v1') else {}}
        revision={'operationId':operation,'recipeVersion':result.get('recipeVersion'),
                  'actions':[{k:v for k,v in action.items() if k!='before'} for action in result['actions']],
                  'phases':result['phases'],'parameters':result['parameters'],
                  'effectiveParameters':result['effectiveParameters'],'policy':result['policy']}
        result['planRevision']=hashlib.sha256(json.dumps(revision,sort_keys=True,allow_nan=False).encode()).hexdigest()
        return result

    def event(self, run, kind, message):
        events = run.setdefault("events", [])
        events.append({"cursor": len(events)+1, "type": kind, "message": message, "at": utc_iso()})

    def get(self, run_id):
        if run_id not in self.runs:
            raise TaskError(404, "run_not_found", "任务不存在")
        return self.runs[run_id]

    def create(self, operation, payload, caller, key, parent=None):
        if not key or len(key) > 128:
            raise TaskError(422, "invalid_parameters", "必须提供有效Idempotency-Key")
        fingerprint = hashlib.sha256(json.dumps([operation, payload, parent], sort_keys=True).encode()).hexdigest()
        idem_key = caller + ":" + key
        with self.lock:
            existing = self.idempotency.get(idem_key)
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise TaskError(409, "idempotency_conflict", "同一幂等键不能用于不同参数或操作")
                return self.get(existing["runId"])
            if not self.config["dispatchEnabled"]:
                raise TaskError(403, "task_dispatch_disabled", "模拟任务下发已关闭")
            try:
                validated=RunInput.model_validate(payload)
            except ValueError:
                raise TaskError(422, "invalid_parameters", "请求字段不符合任务契约")
            if validated.skipCompleted or validated.fromActionId:
                raise TaskError(422,'unsupported_execution_mode','本地模拟器暂不支持跳过已完成或指定起点；请使用actionId逐动作推进')
            payload={**payload,'systemId':payload.get('systemId') or 'ultrastable-cavity'}
            if payload.get("systemId") != "ultrastable-cavity":
                raise TaskError(422, "invalid_scope", "本机840操作只适用于超稳腔系统")
            overrides = payload.get("parameters") or {}
            if not isinstance(overrides, dict):
                raise TaskError(422, "invalid_parameters", "parameters必须为对象")
            plan = self.plan(operation, overrides)
            if payload['expectedPlanRevision'] != plan['planRevision']:
                raise TaskError(409,'plan_revision_conflict','计划版本已变化，请重新读取并确认计划')
            index = next((i for i, a in enumerate(plan["actions"]) if a["actionId"] == payload.get("actionId")), None)
            single = payload.get('actionId') is not None
            if single and index is None:
                raise TaskError(422, "invalid_parameters", "actionId不属于当前计划")
            if self.config['scenario'] != 'blocked' and any(r['status'] in ACTIVE for r in self.runs.values()):
                raise TaskError(409, 'device_busy', '已有模拟设备任务正在执行，请等待结束')
            run_id = "run-" + uuid.uuid4().hex
            run = {"runId": run_id, "operationId": operation, "displayName": plan["displayName"], "systemId": payload["systemId"],
                   "requestedBy": caller, "status": "queued", "sequence": len(self.runs)+1, "createdAt": utc_iso(), "updatedAt": utc_iso(), "completedAt": None,
                   "parameters": plan["effectiveParameters"], "overrides": copy.deepcopy(overrides), "plan": plan,
                   "actionId": payload.get("actionId"), "singleAction": single, "mode": "single" if single else "full", "startIndex": index or 0, "index": index or 0,
                   "completedActionIds": [], "parentRunId": parent, "error": None, "blockedReasons": [],
                   "actionProgress": 0, "lastCompleted": None, "events": [], "scenario": self.config["scenario"],
                   "failActionId": self.config["failActionId"], "actionDurationSec": self.config["actionDurationSec"]}
            self.event(run, "queued", "模拟任务已受理；尚未执行设备动作")
            self.runs[run_id] = run
            self.idempotency[idem_key] = {"runId": run_id, "fingerprint": fingerprint}
            try:
                self.save()
            except Exception:
                # 首次保存和幂等键共同决定是否受理。保存失败时还没有执行器，允许原键重试。
                del self.runs[run_id]
                del self.idempotency[idem_key]
                raise
            worker = asyncio.create_task(self.execute(run_id))
            self.workers.add(worker)
            worker.add_done_callback(self.workers.discard)
            return run

    async def execute(self, run_id):
        try:
            await self._execute(run_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            with self.lock:
                run = self.get(run_id)
                if run['status'] in ACTIVE:
                    run['error'] = {'code':'simulator_execution_error','message':'模拟执行器异常，动作未判定成功，请核查设备与目录配置'}
                    self.finish(run,'failed')

    async def _execute(self, run_id):
        await asyncio.sleep(.03)
        with self.lock:
            run = self.get(run_id)
            if run["status"] == "cancellation_requested":
                self.finish(run, "cancelled")
                return
            required = [run['plan']['actions'][run['index']]] if run['singleAction'] else run['plan']['actions']
            with self.simulator.lock:
                blockers = self.devices.blockers(required)
            if run["scenario"] == "blocked" or blockers:
                run["blockedReasons"] = blockers or [{"code": "device_offline", "message": "模拟故障：设备离线，未产生设备动作"}]
                self.finish(run, "blocked")
                return
            run["status"] = "running"
            self.event(run, "running", "本地模拟执行器开始处理任务")
            self.save()
        while True:
            started = time.monotonic()
            duration = run["actionDurationSec"]
            while time.monotonic() - started < duration:
                await asyncio.sleep(min(.05, duration))
                with self.lock:
                    if run["status"] == "cancellation_requested":
                        self.finish(run, "cancelled")
                        return
                    run["actionProgress"] = min(1, (time.monotonic()-started)/duration)
                    action = run['plan']['actions'][run['index']]
                    with self.simulator.lock:
                        blockers = self.devices.blockers([action])
                        failure = self.devices.tick(run, action, min(.99, run['actionProgress'])) if not blockers else (blockers[0]['code'], blockers[0]['message'])
                    if failure:
                        run['error'] = {'code':failure[0], 'message':failure[1]}
                        self.finish(run, 'failed')
                        return
            with self.lock:
                action = run["plan"]["actions"][run["index"]]
                if run["scenario"] in {"failed", "manual_recovery_required"} and action["actionId"] == run["failActionId"]:
                    run["error"] = {"code": "readback_timeout", "message": "模拟读回超时，请核查设备状态"}
                    self.finish(run, run["scenario"])
                    return
                with self.simulator.lock:
                    blockers = self.devices.blockers([action])
                    failure = self.devices.tick(run, action, 1) if not blockers else (blockers[0]['code'], blockers[0]['message'])
                if failure:
                    run['error'] = {'code':failure[0], 'message':failure[1]}
                    self.finish(run, 'failed')
                    return
            if action['command']['name'] == 'ramp_to':
                for _ in range(int(run['plan']['policy'].get('currentStableSamples',2))):
                    await asyncio.sleep(min(.05,duration))
                    with self.lock, self.simulator.lock:
                        if run['status'] == 'cancellation_requested':
                            self.finish(run,'cancelled')
                            return
                        blockers = self.devices.blockers([action])
                        current = self.devices.value(action['deviceId'],'amp_total_current')
                        target = action['target']['value']
                        if blockers or current is None or not math.isclose(current,target,abs_tol=float(run['plan']['policy'].get('currentToleranceA',.15))):
                            run['error'] = {'code':blockers[0]['code'] if blockers else 'current_unstable','message':blockers[0]['message'] if blockers else '电流稳定读回检查失败'}
                            self.finish(run,'failed')
                            return
            with self.lock:
                if run['status'] == 'cancellation_requested':
                    self.finish(run,'cancelled')
                    return
                run.setdefault('actionDurations',{})[action['actionId']] = int((time.monotonic()-started)*1000)
                run["completedActionIds"].append(action["actionId"])
                run["actionProgress"] = 1
                run["updatedAt"] = utc_iso()
                run["lastCompleted"] = self.focus(run, action, completed=True)
                if action['command']['name'] in ('measure_peak', 'verify_lock'):
                    evidence = []
                    with self.simulator.lock:
                        for signal in ('transmission','error'):
                            frame = self.simulator.waveform(action['deviceId']+':'+signal)
                            samples = frame['samples']; stride = max(1, math.ceil(len(samples)/512))
                            evidence.append({'kind':'waveform','actionId':action['actionId'],'deviceId':action['deviceId'],'signal':signal,'unit':'V',
                                             'capturedAt':frame['timestamp'],'sampleCount':len(samples),'stride':stride,'samples':samples[::stride],
                                             'peak':max(samples),'peakIndex':samples.index(max(samples)),'minimum':min(samples),'maximum':max(samples),'peakToPeak':max(samples)-min(samples)})
                    run['lastCompleted']['evidence'] = evidence
                run.setdefault("completedSnapshots", {})[action["actionId"]] = copy.deepcopy(run["lastCompleted"])
                self.event(run, "action_completed", action["displayName"])
                if run["singleAction"] or run["index"] == len(run["plan"]["actions"])-1:
                    self.finish(run, "succeeded")
                    return
                run["index"] += 1
                run["actionProgress"] = 0
                run["updatedAt"] = utc_iso()
                self.save()

    def finish(self, run, status):
        run["status"] = status
        run["completedAt"] = run["updatedAt"] = utc_iso()
        run["finalFocus"] = self.focus(run)
        self.event(run, status, "任务终态：" + status)
        with self.simulator.lock:
            self.simulator._save_state()
        self.save()

    def steps(self, run):
        result = []
        current_id = run["plan"]["actions"][run["index"]]["actionId"]
        def action_status(action):
            if action["actionId"] in run["completedActionIds"]:
                return "completed"
            if run["status"] == "blocked":
                return "blocked"
            if action["actionId"] == current_id:
                return "pending" if run["status"] in {"queued", "succeeded"} else run["status"]
            if run["status"] in {"failed", "manual_recovery_required", "cancelled"}:
                return "not_executed"
            return "pending"
        for phase in run["plan"]["phases"]:
            actions = [a for a in run["plan"]["actions"] if a["phaseId"] == phase["phaseId"]]
            done = [a for a in actions if a["actionId"] in run["completedActionIds"]]
            current = run["plan"]["actions"][run["index"]]["phaseId"] == phase["phaseId"]
            status = "completed" if len(done) == len(actions) else "pending"
            if current and status != "completed":
                status = {"queued": "pending", "running": "running", "succeeded": "pending", "failed": "failed", "manual_recovery_required": "manual_recovery_required", "cancelled": "cancelled", "cancellation_requested": "cancellation_requested", "blocked": "blocked"}[run["status"]]
            elif not done and run["status"] in {"failed", "manual_recovery_required", "cancelled"}:
                status = "not_executed"
            report = {"summary": f"{len(done)}/{len(actions)}个动作完成", "lines": [a["displayName"] for a in done],
                      "readings": {}, "durationMs": sum(run.get('actionDurations',{}).get(a['actionId'],int(run['actionDurationSec']*1000)) for a in done), "evidence": []}
            if done:
                report["readings"] = self.focus(run, done[-1], completed=True)["device"]["readings"]
            report['evidence'] = [e for a in done for e in run.get('completedSnapshots',{}).get(a['actionId'],{}).get('evidence',[])]
            result.append({**phase, "stepId": run["runId"]+"-"+phase["phaseId"], "status": status,
                           "actionsCompleted": len(done), "actionsTotal": len(actions), "actions": [{**a, **copy.deepcopy(run.get('completedSnapshots',{}).get(a['actionId'],{})), "status": action_status(a), 'durationMs':run.get('actionDurations',{}).get(a['actionId'])} for a in actions], **report, "report": report})
        return result

    def focus(self, run, action=None, completed=False):
        action = action or run["plan"]["actions"][run["index"]]
        saved = run.get("completedSnapshots", {}).get(action["actionId"])
        if saved:
            return copy.deepcopy(saved)
        if action["actionId"] == run["plan"]["actions"][run["index"]]["actionId"] and run.get("finalFocus"):
            return copy.deepcopy(run["finalFocus"])
        is_complete = completed or action["actionId"] in run["completedActionIds"]
        with self.simulator.lock:
            readings = self.devices.readings(action)
            online = self.devices.online(action['deviceId'])
        return {**action, "status": "completed" if is_complete else run["status"],
                "device": {"deviceId": action["deviceId"], "displayName": action["deviceName"],
                           "connectionState": self.devices.connection_state(action['deviceId']), "readings": readings}}

    def next_info(self, run):
        if not run["singleAction"]:
            return {"stepComplete": True, "nextAction": None}
        index = run["index"] + 1
        with self.simulator.lock:
            blockers = self.devices.blockers([run['plan']['actions'][index]]) if index < len(run['plan']['actions']) else []
        return {"stepComplete": index >= len(run["plan"]["actions"]), "nextAction": copy.deepcopy(run["plan"]["actions"][index]) if index < len(run["plan"]["actions"]) else None,
                "canExecute": run["status"] == "succeeded" and index < len(run["plan"]["actions"]) and self.config["dispatchEnabled"] and not blockers,
                'blockedReasons':blockers}

    def public(self, run):
        steps = self.steps(run)
        total = 1 if run["singleAction"] else len(steps)
        completed = int(run["status"] == "succeeded") if run["singleAction"] else sum(s["status"] == "completed" for s in steps)
        return {k: copy.deepcopy(run[k]) for k in ("runId", "operationId", "displayName", "systemId", "requestedBy", "status", "createdAt", "updatedAt", "completedAt", "parameters", "overrides", "actionId", "singleAction", "mode", "parentRunId", "error", "blockedReasons")} | {
            "progress": {"completed": completed, "total": total, "percent": round(completed/total*100, 2)},
            "currentStepId": run["runId"]+"-"+run["plan"]["actions"][run["index"]]["phaseId"],
            "nextAction": self.next_info(run)["nextAction"], "phases": steps, "simulated": True}

    def observation(self, run):
        if not self.config["observationAvailable"]:
            raise TaskError(503, "observation_unavailable", "模拟观测断连：后台任务继续执行")
        return {"run": self.public(run), "steps": self.steps(run), "focus": None if run["status"] in {"queued", "blocked"} else self.focus(run),
                "lastCompleted": copy.deepcopy(run["lastCompleted"]), "pollAfterMs": 1000}

    def report(self, run):
        steps = self.steps(run)
        return {**self.public(run), "schemaVersion": "run-report.v1", "steps": steps,
                "summary": {"total": len(steps), "completed": sum(s["status"] == "completed" for s in steps), "failed": sum(s["status"] in {"failed", "manual_recovery_required"} for s in steps)}}

    async def close(self):
        for worker in list(self.workers):
            worker.cancel()
        if self.workers:
            await asyncio.gather(*self.workers, return_exceptions=True)


def attach_tasks(app, simulator):
    engine = TaskSimulator(simulator)
    app.state.task_simulator = engine

    def envelope(data, links=None):
        from .partner_policy import current_request_id
        return {"data": data, "links": links or {}, "meta": {"requestId": current_request_id(), "apiVersion": "2", "generatedAt": utc_iso()}}

    def run_links(run):
        base = "/api/v2/runs/"+run["runId"]
        return {"self": base, **{k: base+"/"+k for k in ("observation", "stream", "steps", "events", "result", "report", "next", "cancel")}}

    @app.exception_handler(TaskError)
    async def task_error(_, exc):
        rid=envelope(None)['meta']['requestId']
        headers={'X-Request-ID':rid,**({'WWW-Authenticate':'Bearer'} if exc.status==401 else {})}
        return JSONResponse({"error": {"code": exc.code, "message": exc.message, "details": [], "retryable":False}, 'requestId':rid,"meta": envelope(None)["meta"]},status_code=exc.status,headers=headers)

    @app.get("/api/v2/health")
    async def health():
        with simulator.lock:
            from .v2 import endpoint_summary, twin_and_ids
            tree, _ = twin_and_ids(simulator)
            endpoints = [d for s in tree['systems'] for m in s['modules'] for d in m['devices']]
            physical_count = endpoint_summary(endpoints)['physicalDeviceCount']
            ids = {c.deviceId for c in simulator.channels.values()}
            states={d:engine.devices.connection_state(d) for d in ids}
            online=sum(state=='running' for state in states.values())
            by_state={state:sum(value==state for value in states.values()) for state in set(states.values())}
            fresh_devices={d for d in ids if states[d]=='running' and engine.devices.faults.get(d) not in ('stale_data','bad_quality','no_data')}
            fresh=len(fresh_devices)
            cached={sample['deviceId'] for sample in getattr(simulator,'v2_sample_cache',{}).values()}
            stale=len({d for d in cached-fresh_devices if engine.devices.faults.get(d)!='no_data'})
            last=max((c.lastEmittedAt for c in simulator.channels.values() if c.lastEmittedAt),default=None)
        return envelope({"status": "ok", 'apiVersion':'2','time':utc_iso(simulator.clock()), "operations": True, "dispatchEnabled": engine.config["dispatchEnabled"],
            "devices": {"total":len(ids),'physicalDeviceCount':physical_count,"online":online,'offline':len(ids)-online,'stale':0,
                        'byState':by_state,'hardwareReady':False,'autoConnect':0,'autoConnectDevices':[],
                        'freshness':{'fresh':fresh,'stale':stale,'no-data':len(ids)-fresh-stale},
                        'lastDataAt':last,'lastDataAgeS':max(0,simulator.clock()-parse_time(last)) if last else None,
                        'ports':{'configured':0,'present':0,'configuredPorts':[],'presentPorts':[],'missingPorts':[]}},
            'features':{'twin':True,'signals':True,'statePreview':False,'skipCompleted':False,'runObservation':True,'runStream':True,'testMode':getattr(engine,'partner_policy',{}).get('testMode',False),'debug':False}, "simulated": True})

    @app.get("/api/v2/operations")
    async def operations(request:Request, systemId: str | None = None, localExecution: bool = False):
        items = engine.operations(systemId)
        grant=getattr(request.state,'partner_grant',None)
        if grant:
            items=[item for item in items if all(app.state.partner_module_allowed(grant,a['deviceId']) for a in engine.plan(item['operationId'])['actions'])]
        return envelope({"items": items, "operations": items, "count": len(items)})

    @app.get("/api/v2/operations/{operation_id}/plan")
    async def plan(operation_id: str, systemId: str | None = None, parameters: str | None = None):
        if systemId and systemId != "ultrastable-cavity":
            raise TaskError(422, "invalid_scope", "该操作仅适用于超稳腔系统")
        try:
            overrides = json.loads(parameters) if parameters else {}
        except ValueError:
            raise TaskError(422, "invalid_parameters", "parameters不是有效JSON")
        if not isinstance(overrides, dict):
            raise TaskError(422, "invalid_parameters", "parameters必须为对象")
        return envelope(engine.plan(operation_id, overrides))

    @app.get("/api/v2/operations/{operation_id}")
    async def definition(operation_id: str):
        return envelope(engine.definition(operation_id))

    bearer=HTTPBearer(auto_error=False,scheme_name='PartnerBearer')
    async def execute_caller(request: Request, credentials=Depends(bearer)):
        return engine.authorize(request, True)

    @app.post("/api/v2/operations/{operation_id}/runs", status_code=202)
    async def create(operation_id: str, request: Request, payload: RunInput, caller: str=Depends(execute_caller)):
        run = engine.create(operation_id, payload.model_dump(exclude_none=True), caller, request.headers.get("idempotency-key"))
        return envelope(engine.public(run), run_links(run))

    @app.get("/api/v2/runs")
    async def runs(request: Request, status: str | None = None, operationId: str | None = None, systemId: str | None = None, cursor: str = "0", limit: int = 50):
        engine.authorize(request)
        if status and status not in ACTIVE | TERMINAL:
            raise TaskError(422, "invalid_status", "任务状态无效")
        if not cursor.isdigit() or not 1 <= limit <= 100:
            raise TaskError(422, "invalid_cursor", "分页参数无效")
        with engine.lock:
            numbered = list(enumerate(engine.runs.values(), 1))
            items = [r for number, r in reversed(numbered) if (not int(cursor) or r.get("sequence", number)<int(cursor)) and (not status or r["status"] == status) and (not operationId or r["operationId"] == operationId) and (not systemId or r["systemId"] == systemId)]
            page = items[:limit]
            last_sequence = next((number for number, candidate in numbered if page and candidate["runId"] == page[-1]["runId"]), 0)
            return envelope({"items": [engine.public(r) for r in page], "nextCursor": str(last_sequence) if len(items)>limit else None})

    @app.get("/api/v2/runs/{run_id}")
    async def detail(run_id: str, request: Request):
        engine.authorize(request)
        with engine.lock:
            run = engine.get(run_id)
            return envelope(engine.public(run), run_links(run))

    @app.get("/api/v2/runs/{run_id}/next")
    async def next_info(run_id: str, request: Request):
        engine.authorize(request)
        with engine.lock:
            return envelope(engine.next_info(engine.get(run_id)))

    @app.post("/api/v2/runs/{run_id}/next", status_code=202)
    async def next_action(run_id: str, request: Request):
        caller = engine.authorize(request, True)
        with engine.lock:
            old = engine.get(run_id)
            if old["requestedBy"] != caller:
                raise TaskError(403, "forbidden", "下一动作必须由原调用方发起")
            if old["status"] != "succeeded":
                raise TaskError(409, "step_not_complete", "当前任务尚未成功，不能继续")
            if not old.get('plan',{}).get('planRevision'):
                raise TaskError(409,'plan_revision_missing','旧任务没有计划版本，请重新读取并确认计划，不能直接继续旧单步链')
            info = engine.next_info(old)
            if info["stepComplete"]:
                raise TaskError(409, "step_complete", "已经没有下一动作")
            payload = {"systemId": old["systemId"], "parameters": old["overrides"], "actionId": info["nextAction"]["actionId"],
                       'expectedPlanRevision':old['plan']['planRevision']}
            run = engine.create(old["operationId"], payload, caller, request.headers.get("idempotency-key"), parent=run_id)
            # The full resolved parameters remain frozen even if future defaults change.
            run["parameters"] = copy.deepcopy(old["parameters"])
            run["plan"] = copy.deepcopy(old["plan"])
            engine.save()
            return envelope(engine.public(run), run_links(run))

    @app.post("/api/v2/runs/{run_id}/cancel")
    async def cancel(run_id: str, request: Request):
        caller = engine.authorize(request, True)
        with engine.lock:
            run = engine.get(run_id)
            if run["requestedBy"] != caller:
                raise TaskError(403, "forbidden", "只能取消原调用方任务")
            if run["status"] in ACTIVE and run["status"] != "cancellation_requested":
                run["status"] = "cancellation_requested"
                engine.event(run, "cancellation_requested", "已请求协作式取消；不是急停")
                engine.save()
            return envelope(engine.public(run), run_links(run))

    @app.get("/api/v2/runs/{run_id}/observation")
    async def observation(run_id: str, request: Request):
        engine.authorize(request)
        with engine.lock:
            return envelope(engine.observation(engine.get(run_id)))

    @app.get("/api/v2/runs/{run_id}/steps")
    async def steps(run_id: str, request: Request):
        engine.authorize(request)
        with engine.lock:
            return envelope({"steps": engine.steps(engine.get(run_id))})

    @app.get("/api/v2/runs/{run_id}/events")
    async def events(run_id: str, request: Request, cursor: str = "0", limit: int = 100):
        engine.authorize(request)
        if not cursor.isdigit() or not 1 <= limit <= 500:
            raise TaskError(422, "invalid_cursor", "事件游标无效")
        with engine.lock:
            items = engine.get(run_id)["events"][int(cursor):int(cursor)+limit]
            return envelope({"items": copy.deepcopy(items), "nextCursor": str(int(cursor)+len(items))})

    @app.get("/api/v2/runs/{run_id}/result")
    @app.get("/api/v2/runs/{run_id}/report")
    async def report(run_id: str, request: Request):
        engine.authorize(request)
        with engine.lock:
            return envelope(engine.report(engine.get(run_id)))

    @app.get("/api/v2/runs/{run_id}/stream")
    async def stream(run_id: str, request: Request):
        engine.authorize(request)
        with engine.lock:
            engine.observation(engine.get(run_id))
        async def frames():
            resumed = bool(request.headers.get("last-event-id"))
            last_id = request.headers.get("last-event-id", "")
            tail = last_id.removeprefix(run_id+":")
            sequence = int(tail) if last_id.startswith(run_id+":") and tail.isdigit() else 0
            first = True
            while not await request.is_disconnected():
                with engine.lock:
                    try:
                        snapshot = engine.observation(engine.get(run_id))
                    except TaskError:
                        return
                    sequence += 1
                    snapshot["resumed"] = resumed and first
                    first = False
                    body = json.dumps(envelope(snapshot), ensure_ascii=False)
                    done = snapshot["run"]["status"] in TERMINAL
                yield f"retry: 2000\nid: {run_id}:{sequence}\nevent: observation\ndata: {body}\n\n"
                if done:
                    return
                await asyncio.sleep(1)
        return StreamingResponse(frames(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/console/tasks/config")
    async def console_config():
        return {**engine.config, "simulated": True, "authorization": "默认本机测试令牌可通过环境变量覆盖；令牌不保存在状态文件。"}

    @app.get('/api/console/devices')
    async def console_devices():
        with simulator.lock:
            return {'items':[{'deviceId':d,'online':engine.devices.online(d),'fault':engine.devices.faults.get(d,'none'),
                              'connectionState':engine.devices.connection_state(d),
                              'outputEnabled':engine.devices.output(d)} for d in sorted({c.deviceId for c in simulator.channels.values()})]}

    @app.post('/api/console/demo/840/prepare')
    async def prepare_840_demo():
        return engine.prepare_840_demo()

    @app.patch('/api/console/devices/{device_id}')
    async def set_console_device(device_id: str, request: Request):
        payload = await request.json()
        if not isinstance(payload,dict) or not payload or set(payload)-{'online','fault','outputEnabled'} or any(type(payload[k]) is not bool for k in ('online','outputEnabled') if k in payload) or payload.get('fault','none') not in ('none','current_stuck','lock_failure','connection_error','stale_data','bad_quality','no_data'):
            raise TaskError(422,'invalid_parameters','设备控制字段无效')
        with simulator.lock:
            if device_id not in {c.deviceId for c in simulator.channels.values()}:
                raise TaskError(404,'device_not_found','模拟设备不存在')
            if 'online' in payload:engine.devices.overrides[device_id] = payload['online']
            if 'fault' in payload:engine.devices.faults[device_id] = payload['fault']
            if 'outputEnabled' in payload:
                engine.devices.outputs[device_id] = payload['outputEnabled']
                if not payload['outputEnabled']:engine.devices.current(device_id,0)
                simulator._save_state()
        return {'deviceId':device_id,**payload}

    @app.patch("/api/console/tasks/config")
    async def set_console_config(request: Request):
        payload = await request.json()
        if not isinstance(payload, dict) or set(payload)-set(engine.config):
            raise TaskError(422, "invalid_parameters", "不支持的模拟控制字段")
        merged = {**engine.config, **payload}
        if merged["scenario"] not in {"success", "failed", "blocked", "manual_recovery_required"} or type(merged["actionDurationSec"]) not in (int, float) or not math.isfinite(merged["actionDurationSec"]) or not .01 <= merged["actionDurationSec"] <= 60:
            raise TaskError(422, "invalid_parameters", "情形或动作耗时无效")
        if any(type(merged[k]) is not bool for k in ("dispatchEnabled", "observationAvailable")):
            raise TaskError(422, "invalid_parameters", "开关必须为布尔值")
        if merged["failActionId"] not in {a["actionId"] for kind in ("start", "stop") for a in engine.plan(f"laser.840.{kind}.v1")["actions"]}:
            raise TaskError(422, "invalid_parameters", "失败动作不存在")
        engine.config = merged
        return dict(engine.config)

    @app.get("/api/console/tasks")
    async def console_tasks():
        with engine.lock:
            return {"items": [engine.public(r) for r in reversed(list(engine.runs.values()))][:50]}

    return engine
