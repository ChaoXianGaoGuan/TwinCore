from __future__ import annotations

import copy
import hashlib
import json
import math
import random
import secrets
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import httpx

from elementary.services.kuyuan_catalog import normalize_legacy_catalog as normalize_catalog

from .config import SimulatorSettings

NUMBER_MODES = {"constant", "random", "sine"}
BOOLEAN_MODES = {"constant", "toggle", "random"}
WAVEFORM_MODES = {"flat", "noise", "sine", "pulse"}
DEFAULT_PROFILE_VERSION = 4
PDH_STATISTICS = {
    'transmission_mean_v': ('transmission', 'mean', 0.80, 'V'),
    'transmission_pp_v': ('transmission', 'pp', 0.03, 'V'),
    'transmission_peak_v': ('transmission', 'peak', 0.815, 'V'),
    'transmission_peak_index': ('transmission', 'index', 0.0, ''),
    'error_mean_v': ('error', 'mean', 0.0, 'V'),
    'error_pp_v': ('error', 'pp', 0.016, 'V'),
}


def utc_iso(timestamp: float | None = None) -> str:
    value = time.time() if timestamp is None else timestamp
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> float:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return parsed.timestamp()


@dataclass
class ChannelConfig:
    mode: str
    center: float = 0.0
    amplitude: float = 0.0
    periodSec: float = 10.0
    booleanValue: bool = False
    trueProbability: float = 0.5
    periodSamples: int = 64
    sampleCount: int = 256
    participatesInAll: bool = True
    deriveFromWaveform: bool = False


@dataclass
class Segment:
    start: float
    config: ChannelConfig
    end: float | None = None


@dataclass
class Channel:
    pointId: str
    moduleId: str
    moduleName: str
    deviceId: str
    deviceName: str
    name: str
    unit: str
    dataType: str
    access: dict[str, Any]
    config: ChannelConfig
    running: bool = False
    segments: list[Segment] = field(default_factory=list)
    lastValue: Any = None
    lastEmittedAt: str | None = None
    emitCount: int = 0

    @property
    def supports_history(self) -> bool:
        return self.dataType != "waveform" and self.access.get("history") is True

    @property
    def supports_waveform(self) -> bool:
        return self.dataType == "waveform" and self.access.get("waveform") is True

    @property
    def supports_realtime(self) -> bool:
        return self.access.get("realtime") is True


def legacy_default_config(point: dict[str, Any]) -> ChannelConfig:
    kind = point["dataType"]
    name = str(point.get("name", "")).lower()
    unit = str(point.get("unit", "")).lower()
    if kind == "boolean":
        return ChannelConfig(mode="constant", booleanValue=False)
    if kind == "waveform":
        return ChannelConfig(mode="sine", center=0.0, amplitude=1.0, periodSamples=64, sampleCount=256)
    center, amplitude = 0.0, 1.0
    if "温度" in name or unit in {"°c", "℃"}:
        center, amplitude = 25.0, 0.2
    elif unit == "%":
        center, amplitude = 45.0, 2.0
    elif "波长" in name or unit == "nm":
        center, amplitude = 1000.0, 0.05
    return ChannelConfig(mode="sine", center=center, amplitude=amplitude, periodSec=30.0)


def _number_profile(center: float, amplitude: float, period: float = 60.0) -> ChannelConfig:
    """Return bounded, deterministic jitter around a stable operating point."""
    return ChannelConfig(mode="random", center=center, amplitude=amplitude, periodSec=period)


def _amplifier_profile(point_id: str) -> ChannelConfig | None:
    """Representative steady-state values for the five fiber-amplifier groups."""
    groups = {
        "pdh.laser.chassis1-1844.": (2.0, (2.35, 2.40, 2.30)),
        "pdh.laser.amp840.": (5.0, (3.15, 3.20, 3.10)),
        "pdh.laser.amp1013.": (10.0, (5.20, 5.35, 5.10)),
        "device-bee4e287e3d024af518b.amp_": (4.94, (3.10, 3.20, 3.05)),
        "device-290cf5e0927bcf2b8676.amp_": (5.27, (3.25, 3.35, 3.20)),
    }
    matched = next(((prefix, values) for prefix, values in groups.items() if point_id.startswith(prefix)), None)
    if matched is None:
        return None
    prefix, (power, currents) = matched
    signal = point_id.removeprefix(prefix).replace("-", "_")
    if signal == "current_power":
        return _number_profile(power, max(power * 0.0075, 0.01), 180.0)
    if signal in {"current1", "current2", "current3"}:
        index = int(signal[-1]) - 1
        return _number_profile(currents[index], 0.01, 120.0)
    if signal == "total_current":
        return _number_profile(sum(currents), 0.02, 120.0)
    if signal.startswith("temp") and signal[-1:].isdigit():
        temperatures = (28.2, 29.1, 30.0, 31.0)
        return _number_profile(temperatures[int(signal[-1]) - 1], 0.05, 300.0)
    if signal == "rh":
        return _number_profile(38.0, 0.3, 600.0)
    if signal.startswith("pd") and signal[-1:].isdigit():
        # The upstream contract has no unit/scale for PD1-PD5. Treat them as normalized readbacks.
        levels = (0.82, 0.79, 0.86, 0.76, 0.81)
        return _number_profile(levels[int(signal[-1]) - 1], 0.005, 120.0)
    return None


def _hanyu_profile(point_id: str) -> ChannelConfig | None:
    sources = {
        "device-0d2839b51aafcd909f75.": {
            "seed_current_ma": 145.0,
            "pump_current_ma": 1800.0,
            "pump1_current_ma": 900.0,
            "pump2_current_ma": 900.0,
            "output_power": 50.0,
            "output_power_dbm": 16.99,
            "input_power_dbm": 10.0,
        },
        "device-d4fdaed4d16bc8d02117.": {
            "seed_current_ma": 155.0,
            "pump_current_ma": 8200.0,
            "pump1_current_ma": 4100.0,
            "pump2_current_ma": 4100.0,
            "output_power": 250.0,
            "output_power_dbm": 23.98,
            "input_power_dbm": 16.99,
        },
    }
    matched = next(((prefix, values) for prefix, values in sources.items() if point_id.startswith(prefix)), None)
    if matched is None:
        return None
    prefix, values = matched
    signal = point_id.removeprefix(prefix)
    if signal in values:
        center = values[signal]
        if signal.endswith("current_ma"):
            amplitude = max(center * 0.002, 0.2)
        elif signal == "output_power":
            amplitude = center * 0.01
        else:
            amplitude = 0.04
        return _number_profile(center, amplitude, 180.0)
    temperatures = {
        "seed_temperature_c": 25.0,
        "pump_temperature_c": 29.0,
        "pump1_temperature_c": 29.2,
        "pump2_temperature_c": 29.5,
        "module_temperature_c": 30.5,
        "crystal_temperature_c": 80.6,
        "grating_temperature_c": 25.0,
    }
    if signal in temperatures:
        amplitude = 0.03 if signal != "crystal_temperature_c" else 0.02
        return _number_profile(temperatures[signal], amplitude, 300.0)
    if signal == "output_wavelength_nm":
        return _number_profile(852.3, 0.0005, 300.0)
    return None


def previous_default_config(point: dict[str, Any]) -> ChannelConfig:
    """Build a representative stable-running laboratory operating profile.

    Values are scenario baselines, not safety limits or device calibration data. The
    This function is retained unchanged for saved-default migration and v1 points.
    """
    kind = point["dataType"]
    point_id = str(point.get("pointId", "")).lower()
    name = str(point.get("name", "")).lower()
    unit = str(point.get("unit", "")).lower()

    if kind == "boolean":
        healthy_on = any(
            token in point_id for token in ("is-lock", "is_current_on", "is-current-on", "stab1", "stab2")
        )
        return ChannelConfig(mode="constant", booleanValue=healthy_on)

    if kind == "waveform":
        if point_id.endswith(".transmission"):
            return ChannelConfig(mode="noise", center=0.80, amplitude=0.015, periodSamples=64, sampleCount=512)
        if point_id.endswith(".error"):
            return ChannelConfig(mode="noise", center=0.0, amplitude=0.008, periodSamples=64, sampleCount=512)
        return ChannelConfig(mode="noise", center=0.0, amplitude=0.02, periodSamples=64, sampleCount=512)

    if profile := _hanyu_profile(point_id):
        return profile
    if profile := _amplifier_profile(point_id):
        return profile

    dfb_profiles = {
        "pdh.laser.dfb1844.": (1844.0, 120.0),
        "device-38a96c347e37748b4318.": (1569.0, 120.0),
        "device-d7c10d5c4d028bcf511a.": (780.24, 150.0),
    }
    matched = next(((prefix, values) for prefix, values in dfb_profiles.items() if point_id.startswith(prefix)), None)
    if matched:
        prefix, (wavelength, current) = matched
        signal = point_id.removeprefix(prefix).replace("-", "_")
        if signal in {"current", "dfb_current_act"}:
            return _number_profile(current, 0.2, 120.0)
        if signal in {"wavelength", "dfb_wavelength"}:
            return _number_profile(wavelength, 0.0005, 300.0)
        if signal in {"pd_power", "dfb_power_pd"}:
            return _number_profile(0.80, 0.005, 120.0)

    if point_id == "pdh.cavity.temperature.inner":
        return _number_profile(31.20, 0.005, 900.0)
    if point_id == "pdh.cavity.temperature.outer":
        return _number_profile(25.0, 0.05, 600.0)

    # Fallbacks also cover points introduced by a manually synchronized catalog.
    if "温度" in name or unit in {"°c", "℃"}:
        return _number_profile(25.0, 0.05, 300.0)
    if unit == "%":
        return _number_profile(40.0, 0.5, 600.0)
    if "波长" in name or unit == "nm":
        return _number_profile(1000.0, 0.001, 300.0)
    return _number_profile(1.0, 0.01, 120.0)


def v3_default_config(point: dict[str, Any]) -> ChannelConfig:
    """Adapt known v2 identities; unknown points retain the previous fallback.

    These are simulation scenarios, not measured/calibrated device parameters.
    See docs/simulator-internals.md.
    """
    pid = str(point.get('pointId', ''))
    device, separator, signal = pid.partition(':')
    if not separator:
        return previous_default_config(point)
    kind, unit = point['dataType'], point.get('unit', '')
    if device == 'precilock-com5':
        if kind == 'waveform' and unit == 'V' and signal in ('transmission', 'error'):
            return previous_default_config({**point, 'pointId':'pdh.cavity.lock840.' + signal})
        if kind == 'number' and signal == 'is_lock' and not unit:
            return ChannelConfig(mode='constant', center=1.0)
    amplifier_aliases = {
        '1-1844':'pdh.laser.chassis1-1844.',
        '2-1544.amp':'pdh.laser.amp840.',
        'precilasers-amp-com6':'pdh.laser.amp1013.',
    }
    if kind == 'number' and device in amplifier_aliases and signal.startswith('amp_'):
        key = signal.removeprefix('amp_')
        if key in ('stab1_open','stab2_open','temp_alarm','pd_alarm') and not unit:
            return ChannelConfig(mode='constant', center=0.0 if key.endswith('alarm') else 1.0)
        expected_units = {'current_power':'W','total_current':'A','rh':'%'}
        expected_units.update({f'current{i}':'A' for i in range(1,4)})
        expected_units.update({f'temp{i}':'°C' for i in range(1,5)})
        expected_units.update({f'pd{i}':'' for i in range(1,6)})
        if key in expected_units and unit == expected_units[key]:
            profile = _amplifier_profile(amplifier_aliases[device] + key)
            if profile is not None:
                return profile
    if device == '2-1544.dfb' and kind == 'number':
        if signal == 'dfb_is_current_on' and not unit:
            return ChannelConfig(mode='constant', center=1.0)
        if signal == 'dfb_wavelength' and unit == 'nm':
            return _number_profile(1544.0, 0.0005, 300.0)
        if signal == 'dfb_current_act' and unit == 'mA':
            return _number_profile(120.0, 0.2, 120.0)
        if signal == 'dfb_power_pd' and not unit:
            return _number_profile(0.80, 0.005, 120.0)
    return previous_default_config(point)


def default_config(point: dict[str, Any]) -> ChannelConfig:
    """Literature-bounded demonstration settings, not hardware set points."""
    if point['dataType'] == 'boolean' and ':' in str(point.get('pointId', '')):
        signal = point['pointId'].partition(':')[2]
        return ChannelConfig(mode='constant', booleanValue=signal in ('is_lock', 'dfb_is_current_on', 'amp_stab1_open', 'amp_stab2_open'))
    device, _, signal = str(point.get('pointId', '')).partition(':')
    if device == 'precilock-com5' and point['dataType'] == 'number':
        unit = point.get('unit', '')
        if unit == 'V':
            if signal == 'lock_threshold':
                return ChannelConfig(mode='constant', center=0.40)
            if signal == 'fast_output':
                return _number_profile(0.0, 0.01, 30.0)
            if signal == 'slow_output':
                return ChannelConfig(mode='sine', center=0.0, amplitude=0.02, periodSec=120.0)
        if signal in PDH_STATISTICS and unit == PDH_STATISTICS[signal][3]:
            return ChannelConfig(mode='constant', center=PDH_STATISTICS[signal][2], deriveFromWaveform=True)
    return v3_default_config(point)


def validate_config(kind: str, config: ChannelConfig) -> None:
    modes = {"number": NUMBER_MODES, "boolean": BOOLEAN_MODES, "waveform": WAVEFORM_MODES}[kind]
    if config.mode not in modes:
        raise ValueError(f"{kind} 不支持模式 {config.mode}")
    for name in ("center", "amplitude", "periodSec", "trueProbability"):
        if not math.isfinite(float(getattr(config, name))):
            raise ValueError(f"{name} 必须是有限数字")
    if config.amplitude < 0:
        raise ValueError("amplitude 不能小于 0")
    if config.periodSec <= 0:
        raise ValueError("periodSec 必须大于 0")
    if not 0 <= config.trueProbability <= 1:
        raise ValueError("trueProbability 必须在 0–1 之间")
    if not 2 <= config.periodSamples <= 32768:
        raise ValueError("periodSamples 必须在 2–32768 之间")
    if not 16 <= config.sampleCount <= 32768:
        raise ValueError("sampleCount 必须在 16–32768 之间")


def deterministic_random(point_id: str, timestamp: float, salt: str = "") -> float:
    bucket = math.floor(timestamp)
    digest = hashlib.sha256(f"{point_id}|{bucket}|{salt}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big")).random()


def scalar_value(channel: Channel, config: ChannelConfig, timestamp: float, started: float) -> Any:
    elapsed = max(0.0, timestamp - started)
    if channel.dataType == "boolean":
        if config.mode == "constant":
            return config.booleanValue
        if config.mode == "toggle":
            return config.booleanValue ^ (math.floor(elapsed / config.periodSec) % 2 == 1)
        return deterministic_random(channel.pointId, timestamp, "boolean") < config.trueProbability
    if config.mode == "constant":
        return config.center
    if config.mode == "random":
        factor = deterministic_random(channel.pointId, timestamp, "number") * 2 - 1
        return config.center + config.amplitude * factor
    return config.center + config.amplitude * math.sin(2 * math.pi * elapsed / config.periodSec)


def waveform_values(channel: Channel, config: ChannelConfig, timestamp: float) -> list[float]:
    values: list[float] = []
    for index in range(config.sampleCount):
        if config.mode == "flat":
            value = config.center
        elif config.mode == "noise":
            factor = deterministic_random(channel.pointId, timestamp, f"wave-{index}") * 2 - 1
            value = config.center + config.amplitude * factor
        elif config.mode == "pulse":
            value = config.center + (config.amplitude if index % config.periodSamples < config.periodSamples / 2 else 0)
        else:
            value = config.center + config.amplitude * math.sin(2 * math.pi * index / config.periodSamples)
        values.append(value)
    return values


class SimulatorService:
    def __init__(
        self,
        settings: SimulatorSettings,
        *,
        clock: Callable[[], float] = time.time,
        catalog_fetcher: Callable[[str], Any] | None = None,
    ) -> None:
        settings.validate()
        self.settings = settings
        self.clock = clock
        self.catalog_fetcher = catalog_fetcher
        self.lock = threading.RLock()
        self.runtime_id = uuid.uuid4().hex
        self.sequence = 0
        self.catalog_source = "archive"
        self.catalog_source_url: str | None = None
        self.catalog_synced_at: str | None = None
        self.catalog_error: str | None = None
        self.tickets: dict[str, tuple[float, bool]] = {}
        self.raw_catalog = self._load_initial_catalog()
        self.channels: dict[str, Channel] = {}
        self._build_channels()
        self._load_state()

    @property
    def state_file(self) -> Path:
        return self.settings.data_dir / "state.json"

    @property
    def catalog_file(self) -> Path:
        return self.settings.data_dir / "catalog.json"

    def _read_json(self, path: Path) -> dict[str, Any]:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        from .v2 import internal_catalog
        value = internal_catalog(value)
        normalize_catalog(value)
        return value

    def _load_initial_catalog(self) -> dict[str, Any]:
        if self.catalog_file.is_file():
            try:
                self.catalog_source = "synced-cache"
                return self._read_json(self.catalog_file)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                self.catalog_source = "archive"
        return self._read_json(self.settings.archive_file)

    def _build_channels(self, old: dict[str, Channel] | None = None) -> None:
        old = old or {}
        fresh: dict[str, Channel] = {}
        for module in self.raw_catalog["modules"]:
            for device in module["devices"]:
                for point in device["points"]:
                    pid = point["pointId"]
                    previous = old.get(pid)
                    config = previous.config if previous and previous.dataType == point['dataType'] else default_config(point)
                    if previous and previous.dataType == 'number' and point['dataType'] == 'boolean' and previous.config.mode == 'constant' and previous.config.center in (0, 1):
                        config = ChannelConfig(mode='constant', booleanValue=bool(previous.config.center))
                    validate_config(point["dataType"], config)
                    fresh[pid] = Channel(
                        pointId=pid,
                        moduleId=module["moduleId"],
                        moduleName=module.get("name", module["moduleId"]),
                        deviceId=device["deviceId"],
                        deviceName=device.get("name", device["deviceId"]),
                        name=point.get("name", pid),
                        unit=point.get("unit", ""),
                        dataType=point["dataType"],
                        access=point.get("access", {}),
                        config=config,
                    )
        self.channels = fresh

    def _load_state(self) -> None:
        if not self.state_file.is_file():
            self._save_state()
            return
        try:
            document = json.loads(self.state_file.read_text(encoding="utf-8"))
            profile_version = int(document.get("version", 1))
            for pid, raw in document.get("channels", {}).items():
                if pid not in self.channels or not isinstance(raw, dict):
                    continue
                if profile_version < DEFAULT_PROFILE_VERSION:
                    point = self._catalog_point(pid)
                    factory = legacy_default_config if profile_version < 2 else (previous_default_config if profile_version < 3 else v3_default_config)
                    legacy = asdict(factory(point)) if point else None
                    if legacy is not None and 'deriveFromWaveform' not in raw:
                        legacy.pop('deriveFromWaveform', None)
                    # Upgrade only exact old defaults; preserve non-default console edits.
                    if legacy is not None and raw == legacy:
                        continue
                candidate = ChannelConfig(**{**asdict(self.channels[pid].config), **raw,
                                             'deriveFromWaveform':raw.get('deriveFromWaveform',False)})
                if self.channels[pid].dataType == 'boolean' and ':' in pid and document.get('channelTypes', {}).get(pid, 'number') == 'number':
                    if raw.get('mode') == 'constant' and raw.get('center') in (0, 1):
                        candidate = ChannelConfig(mode='constant', booleanValue=bool(raw['center']))
                    else:
                        continue  # Numeric sine/random modes cannot be silently reinterpreted as boolean.
                try:
                    validate_config(self.channels[pid].dataType, candidate)
                except (ValueError, TypeError):
                    continue  # One changed upstream type must not discard other saved channels.
                self.channels[pid].config = candidate
            if profile_version < DEFAULT_PROFILE_VERSION:
                self._save_state()
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass

    def _catalog_point(self, point_id: str) -> dict[str, Any] | None:
        for module in self.raw_catalog.get("modules", []):
            for device in module.get("devices", []):
                for point in device.get("points", []):
                    if point.get("pointId") == point_id:
                        return point
        return None

    def _atomic_json(self, path: Path, value: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def _save_state(self) -> None:
        self._atomic_json(
            self.state_file,
            {
                "version": DEFAULT_PROFILE_VERSION,
                "channelTypes": {pid: channel.dataType for pid, channel in self.channels.items()},
                "channels": {pid: asdict(channel.config) for pid, channel in self.channels.items()},
            },
        )

    def _channel_dict(self, channel: Channel) -> dict[str, Any]:
        return {
            "pointId": channel.pointId,
            "moduleId": channel.moduleId,
            "moduleName": channel.moduleName,
            "deviceId": channel.deviceId,
            "deviceName": channel.deviceName,
            "name": channel.name,
            "unit": channel.unit,
            "dataType": channel.dataType,
            **asdict(channel.config),
            "running": channel.running,
            "lastValue": channel.lastValue,
            "lastEmittedAt": channel.lastEmittedAt,
            "emitCount": channel.emitCount,
        }

    def channel_list(self) -> list[dict[str, Any]]:
        with self.lock:
            return [self._channel_dict(item) for item in self.channels.values()]

    def status(self) -> dict[str, Any]:
        with self.lock:
            counts = {kind: sum(c.dataType == kind for c in self.channels.values()) for kind in ("number", "boolean", "waveform")}
            return {
                "ok": True,
                "runtimeId": self.runtime_id,
                "channelCount": len(self.channels),
                "runningCount": sum(c.running for c in self.channels.values()),
                "counts": counts,
                "catalog": {
                    "source": self.catalog_source,
                    "sourceUrl": self.catalog_source_url,
                    "syncedAt": self.catalog_synced_at,
                    "error": self.catalog_error,
                },
                "refreshHz": self.settings.refresh_hz,
            }

    def require(self, point_id: str) -> Channel:
        try:
            return self.channels[point_id]
        except KeyError as exc:
            raise KeyError("测点不存在") from exc

    def update_channel(self, point_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = set(asdict(ChannelConfig(mode="constant")))
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"不支持的配置项：{', '.join(sorted(unknown))}")
        with self.lock:
            channel = self.require(point_id)
            values = {**asdict(channel.config), **changes}
            if 'deriveFromWaveform' not in changes and {'mode','center','amplitude','periodSec'} & changes.keys():
                values['deriveFromWaveform'] = False
            if values['deriveFromWaveform']:
                device, _, signal = point_id.partition(':')
                if device != 'precilock-com5' or signal not in PDH_STATISTICS or channel.dataType != 'number' or channel.unit != PDH_STATISTICS[signal][3]:
                    raise ValueError('仅已知 PDH 统计测点支持从波形派生')
            for name in ("center", "amplitude", "periodSec", "trueProbability"):
                values[name] = float(values[name])
            for name in ("periodSamples", "sampleCount"):
                values[name] = int(values[name])
            values["booleanValue"] = bool(values["booleanValue"])
            values["participatesInAll"] = bool(values["participatesInAll"])
            candidate = ChannelConfig(**values)
            validate_config(channel.dataType, candidate)
            now = self.clock()
            if channel.running:
                channel.segments[-1].end = now
                channel.segments.append(Segment(start=now, config=copy.deepcopy(candidate)))
            channel.config = candidate
            self._save_state()
            return self._channel_dict(channel)

    def set_running(self, point_id: str, running: bool) -> dict[str, Any]:
        with self.lock:
            channel = self.require(point_id)
            now = self.clock()
            if running and not channel.running:
                channel.running = True
                channel.segments.append(Segment(start=now, config=copy.deepcopy(channel.config)))
            elif not running and channel.running:
                channel.running = False
                channel.segments[-1].end = now
            return self._channel_dict(channel)

    def start_all(self) -> dict[str, Any]:
        with self.lock:
            for channel in self.channels.values():
                if channel.config.participatesInAll and not channel.running:
                    self.set_running(channel.pointId, True)
            return self.status()

    def stop_all(self) -> dict[str, Any]:
        with self.lock:
            for channel in self.channels.values():
                if channel.running:
                    self.set_running(channel.pointId, False)
            return self.status()

    def _active_segment(self, channel: Channel, timestamp: float) -> Segment | None:
        for segment in reversed(channel.segments):
            if segment.start <= timestamp and (segment.end is None or timestamp < segment.end):
                return segment
        return None

    def waveform_samples(self, point_id: str, timestamp: float, cache: dict | None = None) -> list[float] | None:
        """Read one active frame without counting a separate upstream poll."""
        with self.lock:
            if cache is not None and point_id in cache:
                return cache[point_id]
            channel = self.channels.get(point_id)
            segment = self._active_segment(channel,timestamp) if channel else None
            values = waveform_values(channel,segment.config,timestamp) if segment and channel.dataType=='waveform' else None
            if cache is not None:
                cache[point_id] = values
            return values

    def sample(self, point_id: str, timestamp: float | None = None, *, count: bool = False, waveforms: dict | None = None) -> dict[str, Any] | None:
        with self.lock:
            channel = self.require(point_id)
            now = self.clock() if timestamp is None else timestamp
            if hasattr(self, 'devices') and not self.devices.online(channel.deviceId):
                return None
            segment = self._active_segment(channel, now)
            if segment is None:
                return None
            stamp = utc_iso(now)
            if channel.dataType == "waveform":
                value = None
                frame = {"frameId": f"{point_id}:{math.floor(now)}", "synthetic": True}
            elif segment.config.deriveFromWaveform:
                device, _, signal = point_id.partition(':')
                spec = PDH_STATISTICS.get(signal) if device=='precilock-com5' else None
                if not spec or channel.unit != spec[3]:
                    return None
                source = self.channels.get(device+':'+spec[0])
                if source is None or source.unit != 'V':
                    return None
                values = self.waveform_samples(device+':'+spec[0],now,waveforms)
                if not values:
                    return None
                value = {'mean':lambda:sum(values)/len(values), 'pp':lambda:max(values)-min(values),
                         'peak':lambda:max(values), 'index':lambda:values.index(max(values))}[spec[1]]()
                frame = None
            else:
                value = scalar_value(channel, segment.config, now, segment.start)
                frame = None
            if count:
                channel.lastValue = value
                channel.lastEmittedAt = stamp
                channel.emitCount += 1
            return {
                "pointId": point_id,
                "value": value,
                "quality": "good",
                "timestamp": stamp,
                "stale": False,
                "frame": frame,
                "source": {"simulated": True, "mode": segment.config.mode},
            }

    def latest_for_module(self, module_id: str) -> dict[str, Any]:
        with self.lock:
            if not any(c.moduleId == module_id for c in self.channels.values()):
                raise KeyError("模块不存在")
            now = self.clock()
            values = [
                value
                for channel in self.channels.values()
                if channel.moduleId == module_id and (value := self.sample(channel.pointId, now, count=True)) is not None
            ]
            return {"timestamp": utc_iso(now), "values": values, "source": {"simulated": True}}

    def history(self, point_id: str, start: str, end: str, limit: int) -> dict[str, Any]:
        if not 1 <= limit <= 5000:
            raise ValueError("limit 必须在 1–5000 之间")
        begin, finish = parse_time(start), parse_time(end)
        if finish <= begin or finish - begin > 86400:
            raise ValueError("历史范围必须为正且不超过 24 小时")
        with self.lock:
            channel = self.require(point_id)
            if not channel.supports_history:
                raise ValueError("该测点不支持历史查询")
            samples: list[dict[str, Any]] = []
            first, last = math.ceil(begin), math.floor(finish)
            for second in range(first, last + 1):
                segment = self._active_segment(channel, float(second))
                if segment is None:
                    continue
                samples.append(
                    {
                        "timestamp": utc_iso(float(second)),
                        "value": scalar_value(channel, segment.config, float(second), segment.start),
                        "quality": "good",
                        "source": {"simulated": True, "mode": segment.config.mode},
                    }
                )
            return {
                "pointId": point_id,
                "samples": samples[-limit:],
                "source": {"simulated": True},
            }

    def waveform(self, point_id: str) -> dict[str, Any]:
        with self.lock:
            channel = self.require(point_id)
            if not channel.supports_waveform:
                raise ValueError("该测点不支持波形")
            now = self.clock()
            segment = self._active_segment(channel, now)
            if hasattr(self, 'devices') and not self.devices.online(channel.deviceId):
                raise LookupError('模拟设备离线')
            if segment is None:
                raise LookupError("该测点当前没有波形帧")
            return {
                "pointId": point_id,
                "samples": waveform_values(channel, segment.config, now),
                "frameId": f"{point_id}:{math.floor(now)}",
                "timestamp": utc_iso(now),
                "source": {"simulated": True, "mode": segment.config.mode},
            }

    def discovery(self) -> dict[str, Any]:
        """旧版能力取当前目录中至少一个测点支持的功能，和通道启停无关。"""
        with self.lock:
            channels = self.channels.values()
            return {
                "apiVersion": self.raw_catalog.get("apiVersion", "1.4.0"),
                "capabilities": {
                    "telemetry": bool(self.channels),
                    "history": any(c.supports_history for c in channels),
                    "waveform": any(c.supports_waveform for c in channels),
                    "realtime": any(c.supports_realtime for c in channels),
                },
                "source": {"simulated": True},
            }

    def bootstrap(self) -> dict[str, Any]:
        with self.lock:
            data = copy.deepcopy(self.raw_catalog)
            capabilities = self.discovery()["capabilities"]
            # v1 归档在 bootstrap 用复数 waveforms，discovery 沿用单数 waveform。
            capabilities["waveforms"] = capabilities.pop("waveform")
            data.setdefault("capabilities", {}).update(capabilities)
            data["runtimeId"] = self.runtime_id
            data["resumeFromSequence"] = self.sequence
            data["simulation"] = {"enabled": True, "generator": "kuyuan-simulator-console"}
            data["links"] = {
                **data.get("links", {}),
                "self": "/api/v1/bootstrap",
                "discovery": "/api/v1/discovery",
                "health": "/api/v1/health",
                "realtimeTickets": "/api/v1/realtime-tickets" if capabilities["realtime"] else None,
                "realtime": "/api/v1/realtime" if capabilities["realtime"] else None,
            }
            now = self.clock()
            for module in data["modules"]:
                mid = module["moduleId"]
                module.setdefault("links", {})["latest"] = f"/api/v1/modules/{quote(mid, safe='')}/latest"
                for device in module["devices"]:
                    for point in device["points"]:
                        pid = point["pointId"]
                        encoded = quote(pid, safe="")
                        channel = self.channels[pid]
                        access = point["access"]
                        access.update(history=channel.supports_history, waveform=channel.supports_waveform,
                                      realtime=channel.supports_realtime)
                        point["links"] = {
                            "latest": f"/api/v1/points/{encoded}/latest",
                            "history": f"/api/v1/points/{encoded}/history" if access.get("history") else None,
                            "waveform": f"/api/v1/points/{encoded}/waveform" if access.get("waveform") else None,
                            "realtime": None,
                        }
                        point["current"] = self.sample(pid, now) or {
                            "value": None,
                            "quality": "unavailable",
                            "timestamp": None,
                            "stale": False,
                            "frame": None,
                            "source": {"simulated": True},
                        }
            return data

    def issue_ticket(self) -> dict[str, Any]:
        with self.lock:
            now = self.clock()
            self.tickets = {key: value for key, value in self.tickets.items() if value[0] > now and not value[1]}
            token = secrets.token_urlsafe(24)
            self.tickets[token] = (now + 30, False)
            return {"ticket": token, "expiresInS": 30}

    def consume_ticket(self, token: str) -> bool:
        with self.lock:
            value = self.tickets.get(token)
            if not value or value[0] <= self.clock() or value[1]:
                return False
            self.tickets[token] = (value[0], True)
            return True

    def realtime_values(self, point_ids: list[str]) -> dict[str, Any]:
        with self.lock:
            now = self.clock()
            values = [value for pid in point_ids if pid in self.channels and (value := self.sample(pid, now, count=True))]
            self.sequence += 1
            return {
                "type": "update",
                "runtimeId": self.runtime_id,
                "sequence": self.sequence,
                "values": values,
                "source": {"simulated": True},
            }

    def _replace_catalog(self, raw: dict[str, Any], source: str, source_url: str | None = None) -> None:
        from .v2 import internal_catalog
        raw = internal_catalog(raw)
        normalize_catalog(raw)
        with self.lock:
            old = self.channels
            self.raw_catalog = raw
            self._build_channels(old)
            self.runtime_id = uuid.uuid4().hex
            self.sequence = 0
            self.catalog_source = source
            self.catalog_source_url = source_url
            self.catalog_synced_at = utc_iso(self.clock())
            self.catalog_error = None
            self._save_state()

    async def sync_catalog(self, base_url: str) -> dict[str, Any]:
        base = base_url.strip().rstrip("/")
        parsed = urlsplit(base)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("请填写不包含凭据的 HTTP 或 HTTPS 服务地址")
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("请只填写服务基地址")
        try:
            if self.catalog_fetcher:
                raw = await self.catalog_fetcher(base)
            else:
                async with httpx.AsyncClient(
                    timeout=self.settings.request_timeout, follow_redirects=False, trust_env=False
                ) as client:
                    async with client.stream("GET", base + "/api/v2/twin") as response:
                        response.raise_for_status()
                        chunks, size = [], 0
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > self.settings.max_bytes:
                                raise ValueError("目录响应超过 8 MiB 限制")
                            chunks.append(chunk)
                        raw = json.loads(b"".join(chunks))
            self._replace_catalog(raw, "synced", base)
            self._atomic_json(self.catalog_file, raw)
            return self.status()
        except Exception as exc:
            with self.lock:
                self.catalog_error = str(exc)
            if isinstance(exc, ValueError):
                raise
            raise RuntimeError(f"目录同步失败：{exc}") from exc

    def reset_catalog(self) -> dict[str, Any]:
        raw = self._read_json(self.settings.archive_file)
        self._replace_catalog(raw, "archive")
        if self.catalog_file.exists():
            self.catalog_file.unlink()
        return self.status()
