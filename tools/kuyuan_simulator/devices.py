"""Small deterministic plant shared by telemetry and the local task executor."""
from dataclasses import replace
import copy
import math

from .service import Segment


class SimulatedDevices:
    def __init__(self, simulator):
        self.simulator = simulator
        # Connection overrides and faults are deliberately transient on restart.
        self.overrides = {}
        self.faults = {}
        self.outputs = {}

    def online(self, device):
        channels = [c for c in self.simulator.channels.values() if c.deviceId == device]
        return bool(channels) and self.faults.get(device)!='connection_error' and self.overrides.get(device, any(c.running for c in channels))

    def connection_state(self, device):
        return 'error' if self.faults.get(device)=='connection_error' else 'running' if self.online(device) else 'disconnected'

    def read(self, device, signal):
        pid = device + ':' + signal
        if not self.online(device) or pid not in self.simulator.channels or self.faults.get(device) in ('stale_data','bad_quality','no_data'):
            return None
        return self.simulator.sample(pid)

    def value(self, device, signal):
        sample = self.read(device, signal)
        return sample['value'] if sample else None

    def write(self, device, signal, value):
        channel = self.simulator.channels.get(device + ':' + signal)
        if channel is None:
            return
        config = replace(channel.config, mode='constant', amplitude=0, deriveFromWaveform=False,
                         **({'booleanValue':bool(value)} if channel.dataType == 'boolean' else {'center':float(value)}))
        self.configure(channel, config)

    def configure(self, channel, config):
        if channel.config == config:
            return
        now = self.simulator.clock()
        if channel.running:
            channel.segments[-1].end = now
            channel.segments.append(Segment(start=now, config=copy.deepcopy(config)))
        channel.config = config

    def output(self, device):
        if device not in self.outputs:
            current = self.simulator.channels.get(device + ':amp_total_current')
            self.outputs[device] = bool(current and current.config.center > 0)
        return self.outputs[device]

    def current(self, device, value):
        self.write(device, 'amp_total_current', value)
        for i in range(1, 4):
            self.write(device, 'amp_current'+str(i), value/3)
        self.write(device, 'amp_current_power', value*.1)
        if device == 'precilasers-amp-com6':
            # A demonstration transfer function, not calibrated hardware physics.
            self.write('1-1844', 'amp_pd1', min(1000., max(0., value/6.5*500)))

    def lock_mode(self, locked):
        self.write('precilock-com5', 'is_lock', locked)
        for name in ('transmission', 'error'):
            channel = self.simulator.channels.get('precilock-com5:'+name)
            if channel:
                config = replace(channel.config, mode='sine' if locked else 'pulse',
                                 center=.8 if name == 'transmission' and locked else 0.,
                                 amplitude=.015 if locked else .2)
                self.configure(channel, config)

    def blockers(self, actions):
        issues = []
        for action in actions:
            device = action['deviceId']
            if not self.online(device):
                issues.append({'code':'device_offline', 'deviceId':device, 'message':device+' 设备离线'})
                continue
            refs = list(action.get('readbackSignals', []))
            if action['command']['name'] in ('measure_peak','verify_lock','set_lock_threshold'):
                refs += ['transmission', 'error']
            for ref in set(refs):
                signal = ref.removeprefix(device+':')
                if self.read(device, signal) is None:
                    issues.append({'code':'readback_unavailable','deviceId':device,'signal':signal,'message':device+':'+signal+' 未采集'})
        return list({(i['code'],i['deviceId'],i.get('signal')):i for i in issues}.values())

    def readings(self, action):
        result = {}
        for ref in action.get('readbackSignals', []):
            signal = ref.removeprefix(action['deviceId']+':')
            sample = self.read(action['deviceId'], signal)
            if sample is None:
                continue
            channel = self.simulator.channels[action['deviceId']+':'+signal]
            result[signal] = {'signalId':channel.pointId,'deviceId':channel.deviceId,'displayName':channel.name,
                              'value':sample['value'],'unit':channel.unit,'quality':sample['quality'],
                              'stale':sample['stale'],'at':sample['timestamp']}
            if channel.dataType == 'waveform':
                result[signal]['samples'] = self.simulator.waveform(channel.pointId)['samples']
        return result

    def tick(self, run, action, fraction):
        device, command = action['deviceId'], action['command']['name']
        if command not in {'enable_output','disable_output','ramp_to','set_sweeping_range','set_sweep_mode','set_lock_mode','set_lock_threshold','gate','measure_peak','verify_lock'}:
            return 'unsupported_simulated_command', '该动作尚未实现设备状态模型'
        fault = self.faults.get(device)
        target = (action.get('target') or {}).get('value')
        if command == 'enable_output':
            self.outputs[device] = True
        elif command == 'disable_output':
            self.outputs[device] = False
            self.current(device, 0)
        elif command == 'ramp_to':
            if target and not self.output(device):
                return 'output_disabled', '输出尚未开启，不能升流'
            start = run.setdefault('actionStartValues', {}).setdefault(action['actionId'], self.value(device,'amp_total_current'))
            if start is None:
                return 'readback_unavailable', '未收到实际电流'
            if fault != 'current_stuck':
                # Duration scales simulation time; stepA still produces a staircase.
                distance = abs(float(target)-start)
                step = float(action['command']['parameters'].get('stepA') or run['plan']['policy'].get('stepA') or 1)
                travelled = distance if fraction >= 1 else min(distance,math.floor(distance*fraction/step)*step)
                self.current(device, start+math.copysign(travelled,float(target)-start))
        elif command == 'set_sweeping_range':
            if run['operationId'].endswith('start.v1') and run['parameters'].get('precilock.enterSweepMode',True):
                self.lock_mode(False)
            self.write(device, 'sweeping_range', target)
        elif command == 'set_sweep_mode':
            self.lock_mode(False)
        elif command == 'set_lock_mode':
            mode = run['parameters'].get('doublingLock.mode','relock')
            self.lock_mode(fraction >= 1 and fault != 'lock_failure' and mode != 'scan')
        elif command == 'set_lock_threshold':
            frame = self.simulator.waveform(device+':transmission')
            threshold = run['parameters'].get('doublingLock.lockThresholdMv')
            # This catalog's lock_threshold signal is V; command override is mV.
            threshold = threshold/1000 if threshold is not None else max(frame['samples'])*sum(action['command']['parameters']['fraction'])/2
            self.write(device,'lock_threshold',threshold)
        if fraction < 1:
            return None
        if command == 'ramp_to' and not math.isclose(self.value(device,'amp_total_current'),float(target),abs_tol=float(run['plan']['policy'].get('currentToleranceA',.15))):
            return 'current_not_reached', '实际电流未达到目标'
        if command == 'gate':
            params = action['command']['parameters']; value = self.value(device,params['signal'])
            if value is None or not params['minimum'] <= value <= params['maximum']:
                return 'gate_failed', '实际 PD1 未通过计划范围检查'
        if command in ('set_lock_mode','verify_lock') and run['parameters'].get('doublingLock.mode','relock') != 'scan':
            if run['parameters'].get('lockCheck.requireIsLock',True) and not self.value(device,'is_lock'):
                return 'lock_failed', '锁定状态未通过读回检查'
            limit = run['parameters'].get('lockCheck.errorPpMaxV')
            if command == 'verify_lock' and limit is not None:
                value = self.value(device,'error_pp_v')
                if value is None or value > limit:
                    return 'lock_error_exceeded', '误差峰峰值超过计划上限'
        return None
