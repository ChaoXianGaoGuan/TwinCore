"""只供演示子进程使用的内存仿真台。没有地址、凭据或硬件命令通道。"""

from base64 import b64encode
import math
import time
from uuid import uuid4

from .algorithms import decode
from .catalog import CHANNELS, PARAMETERS, PROFILE, SOURCE, SHOTS

SCENES = {
    "ideal_clean": "理想标定态",
    "rear_lens_false_fault": "后收集镜假漂",
    "coma_4f_cancel_trap": "4f 对称彗差抵消",
    "thermal_slow_drift": "主物镜热慢漂",
}
MAX_ACTIONS = 32
ACTUAL_TYPES = {"float32": "<f4", "float64": "<f8", "uint8": "u1", "uint16": "<u2"}


def _value(key, value):
    """只编码 SDK 给出的原始数组。标量保持 JSON 原生类型。"""
    spec = CHANNELS[key][2]
    if not spec["shape"]:
        return value
    if list(value.shape) != spec["shape"]:
        raise ValueError(f"仿真机 {key} 的实际形状不符合 wide_64 配置")
    buf = value.astype(ACTUAL_TYPES[spec["dtype"]], copy=False).tobytes(order="C")
    return dict(dtype=spec["dtype"], shape=spec["shape"], data_b64=b64encode(buf).decode("ascii"))


class Simulator:
    """同一时刻只允许一次采集或操作。所有调用通过私有管道顺序到达。"""

    def __init__(self, factory):
        self.factory = factory
        self.rig = None
        self.receipts = {}

    def start(self, preset):
        if preset not in SCENES:
            raise ValueError("未知光镊预设")
        self.rig = self.factory(array=PROFILE, seed=42)
        self.rig.load_preset(preset)
        info = self.rig.get_info()
        if (info["array"] != PROFILE or info["ccd_shape"] != [512, 512]
                or info["grid_shape"] != [8, 8] or info["site_order"] != "row_major_top_left_to_bottom_right"):
            raise ValueError("此演示要求 wide_64 和左上角起逐行排列")
        self.session_id = "os_" + uuid4().hex
        self.preset = preset
        self.latest_fast = None
        self.action_count = 0
        self.receipts.clear()
        return dict(
            session_id=self.session_id, name=SCENES[preset], subject_id="od_array",
            source_id=SOURCE, started_at=time.time(), description="独立虚拟实验台 · 种子 42 · 无硬件连接",
            context=dict(clock="virtual_seconds", preset=preset, array=PROFILE, grid_shape=info["grid_shape"],
                         site_order=info["site_order"], calibration="wide_64_v1", seed=42,
                         device_id=info["device_id"], protocol_version=info["protocol_version"],
                         ccd_shape=info["ccd_shape"], pixel_um=info["pixel_um"], site_pitch_um=info["site_pitch_um"]),
        )

    def status(self):
        return dict(enabled=True, session_id=self.session_id, source_id=SOURCE, array=PROFILE,
                    preset=self.preset, preset_name=SCENES[self.preset], t_s=self.rig.t_s,
                    latest_fast_id=self.latest_fast and self.latest_fast["capture_id"],
                    action_count=self.action_count, max_actions=MAX_ACTIONS)

    def _fast(self, context, noise):
        r = self.rig
        frame = r.capture_ccd(camera="post", noise=noise)
        telemetry = r.get_telemetry()
        temperatures = telemetry["temperature_c"]
        valid = frame.slm_settled_t_s <= frame.t_exp_start_s < frame.t_exp_end_s
        context.update(valid=valid, exposure_start_s=frame.t_exp_start_s, exposure_end_s=frame.t_exp_end_s,
                       slm_settled_s=frame.slm_settled_t_s, noise=noise, camera=frame.camera,
                       dark_bg=frame.dark_bg, ref_intensity=frame.ref_intensity)
        # 不转发 get_info/state 的整包，以免把注入扰动当成特征。真值只在标签通道发布。
        truth = r.get_ground_truth()
        return dict(
            ccd=frame.image, targets=frame.site_centers_px, power_pd=float(frame.sensors["power_pd"]),
            power_scale=float(r.current_params.power_scale), frame_valid=valid, stage=telemetry["seq_state_flag"],
            phase=r.get_slm_phase_uint8(), weights=r.current_params.weights, zernike=r.current_params.zernike_coeffs,
            main_temp=temperatures["main_obj"], rear_temp=temperatures["rear_obj"],
            ambient_temp=temperatures["table_air"], slm_temp=temperatures["slm_heatsink"],
            vibration=telemetry["vibration_rms_mg"],
            mean_depth=truth.well_depth_mean, depths=truth.well_depths, valid_pct=truth.valid_trap_pct,
        )

    def capture(self, kind, advance_s=0, *, noise=True, verification_of=None):
        if kind not in ("fast_loop", "fluorescence", "ramsey") and not (kind == "verification" and verification_of):
            raise ValueError("不支持的采集类型")
        if type(advance_s) not in (float, int) or not 0 <= advance_s <= 80:
            raise ValueError("无效的仿真时间步长")
        self.latest_fast = None
        capture_id = "oc_" + uuid4().hex
        r = self.rig
        if advance_s:
            r.advance_time(advance_s)
        # UTC 仅描述本机采集，所有曝光时间与仿真时钟均独立保留，不冒充 Unix 秒。
        started = time.time()
        context = dict(calibration="wide_64_v1", virtual_start_s=r.t_s)
        if kind in ("fast_loop", "verification"):
            if verification_of:
                context["verification_of"] = verification_of
            values = self._fast(context, noise)
        elif kind == "fluorescence":
            frame = r.capture_scmos(n_shots=SHOTS, is_piggyback=False)
            context.update(n_shots=frame.n_shots, is_piggyback=frame.is_piggyback,
                           valid=r.slm_settled_t_s <= frame.t_start_s < frame.t_end_s)
            # loading_rate 来自仿真内部占据状态，因此必须标成 truth。
            values = dict(patches=frame.site_patches, counts=frame.site_counts, loading=frame.loading_rate)
        else:
            ramsey = r.run_ramsey(n_shots=20)
            context.update(n_shots=ramsey.n_shots, valid=r.slm_settled_t_s <= ramsey.t_start_s < ramsey.t_end_s)
            values = dict(ramsey=ramsey.scores, ramsey_mean=ramsey.mean_score)
        context.update(virtual_end_s=r.t_s, sdk_seq=r.seq)
        # 明确列出允许随训练包交付的时间元数据，内部扰动和仿真评分不参与特征。
        context["export_timing"] = dict(clock_id="virtual_seconds", start_s=context["virtual_start_s"],
                                        end_s=r.t_s, sequence=r.seq, calibration_id=context["calibration"],
                                        valid=context["valid"])
        if "exposure_start_s" in context:
            context["export_timing"].update(exposure_start_s=context["exposure_start_s"],
                                             exposure_end_s=context["exposure_end_s"],
                                             settled_s=context["slm_settled_s"])
        ended = time.time()
        samples = {
            "ot_" + key: dict(value=_value(key, value), collected_at=ended, observation_id=capture_id, quality="good")
            for key, value in values.items()
        }
        if kind == "fast_loop" and context["valid"]:
            self.latest_fast = dict(capture_id=capture_id, pd=values["power_pd"], taken=time.monotonic())
        return dict(capture_id=capture_id, session_id=self.session_id, kind=kind, source_id=SOURCE,
                    started_at=started, ended_at=ended, context=context, expected=list(samples), samples=samples)

    def _checked_params(self, operation, parameters, specs):
        """操作端再查单位与步长，避免自定义流程把数值相似的其他测量交给执行器。"""
        allowed = PARAMETERS.get(operation)
        if (not allowed or not isinstance(parameters, dict) or not parameters
                or not isinstance(specs, dict) or parameters.keys() != specs.keys()
                or parameters.keys() - allowed.keys()):
            raise ValueError("当前虚拟台只接受 set_power 或 apply_slm 的已声明参数")
        for key, spec in specs.items():
            expected = allowed[key]
            if (not isinstance(spec, dict)
                    or any(spec.get(k) != expected[k] for k in ("unit", "shape", "dtype"))
                    or spec.get("semantic") != expected["semantic"]
                    or spec.get("dimensions", []) != expected.get("dimensions", [])):
                raise ValueError(f"{key} 的类型、形状、单位、语义或轴顺序不符合仿真参数要求")
        current = self.rig.get_info()["current_params"]
        if operation == "set_power":
            power = parameters["power_scale"]
            if (type(power) not in (int, float) or not 0.7 <= power <= 1.3
                    or abs(power - current["power_scale"]) > 0.08000001):
                raise ValueError("仿真倍率超出 0.7–1.3 或单步变化超过 0.08")
            return {"power_scale": float(power)}
        updates = {}
        for key, value in parameters.items():
            low, high, step = (0.5, 2, 0.1) if key == "weights" else (-1.5, 1.5, 0.05)
            data = decode(value, allowed[key], "f").tolist()
            if any(not low <= n <= high or abs(n - old) > step + 1e-7
                   for n, old in zip(data, current[key], strict=True)):
                raise ValueError("SLM 配方超出仿真绝对范围或单步限制")
            updates[key] = data
        return updates

    def apply(self, operation, parameters, request_id, context):
        """只允许最新快环帧执行一次。重复请求返回首次回执，复测不会产生新快环。"""
        identity = (operation, parameters, context)
        if request_id in self.receipts:
            previous, result = self.receipts[request_id]
            if previous != identity:
                raise ValueError("同一请求标识不能绑定不同操作")
            if result is None:
                raise RuntimeError("上次仿真操作结果未知，禁止重试")
            return dict(result=result)
        latest = self.latest_fast
        if not request_id or self.action_count >= MAX_ACTIONS:
            raise ValueError("缺少请求标识或本次仿真已达操作上限")
        if (not latest or context.get("session_id") != self.session_id
                or context.get("capture_id") != latest["capture_id"] or time.monotonic() - latest["taken"] > 300):
            raise ValueError("仅可对当前会话 5 分钟内最新的快环帧执行一次，请重新采集")
        if self.rig.seq_state_flag != "idle_no_atom":
            raise ValueError("实验不在允许操作的空档")
        params = self._checked_params(operation, parameters, context.get("parameter_specs"))
        # 从这里起已消耗操作资格。SDK 改值后若读取或复测出错，不能将其解释为未执行。
        self.receipts[request_id] = identity, None
        self.latest_fast = None
        self.action_count += 1
        try:
            self.rig.apply_params(params)
            current = self.rig.get_info()["current_params"]
            readback = {key: current[key] for key in params}
            checked = current["power_scale"]
            matches = (math.isclose(checked, params["power_scale"], abs_tol=1e-8) if operation == "set_power"
                       else readback == params)
            check = self.capture("verification", verification_of=request_id)
        except Exception as exc:
            raise RuntimeError("仿真操作回执未知，请核对状态，禁止重试") from exc
        valid = check["context"]["valid"]
        verification = dict(capture_id=check["capture_id"], readback_matches=matches, valid=valid,
                            pd_before=latest["pd"], pd_after=check["samples"]["ot_power_pd"]["value"],
                            virtual_time_s=self.rig.t_s)
        # 参数回读和复测有效性分别报告。复测失败不能暗示已采用的命令没有执行。
        result = dict(applied=matches, readback=readback, verification=verification)
        if not matches:
            result["reason"] = "回读与请求不符，禁止重发"
        elif not valid:
            result["reason"] = "参数已回读，但复测曝光无效，禁止重发"
        self.receipts[request_id] = identity, result
        return dict(result=result, capture=check)
