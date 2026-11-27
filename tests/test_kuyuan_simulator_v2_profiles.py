import copy
import json
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient

from tools.kuyuan_simulator.app import create_app
from tools.kuyuan_simulator.config import SimulatorSettings
from tools.kuyuan_simulator.service import SimulatorService, default_config, previous_default_config, v3_default_config


def point(pid, unit='', kind='number'):
    return {'pointId':pid, 'name':pid, 'unit':unit, 'dataType':kind}


@pytest.mark.parametrize('pid,unit,kind,mode,center,amplitude',[
    ('precilock-com5:transmission','V','waveform','noise',0.8,0.015),
    ('precilock-com5:error','V','waveform','noise',0,0.008),
    ('precilock-com5:is_lock','','number','constant',1,0),
    ('1-1844:amp_current_power','W','number','random',2,0.015),
    ('2-1544.amp:amp_current_power','W','number','random',5,0.0375),
    ('precilasers-amp-com6:amp_current_power','W','number','random',10,0.075),
    ('1-1844:amp_current1','A','number','random',2.35,0.01),
    ('2-1544.amp:amp_total_current','A','number','random',9.45,0.02),
    ('precilasers-amp-com6:amp_temp4','°C','number','random',31,0.05),
    ('1-1844:amp_rh','%','number','random',38,0.3),
    ('1-1844:amp_pd5','','number','random',0.81,0.005),
    ('1-1844:amp_stab1_open','','number','constant',1,0),
    ('1-1844:amp_temp_alarm','','number','constant',0,0),
    ('2-1544.amp:amp_pd_alarm','','number','constant',0,0),
    ('2-1544.dfb:dfb_is_current_on','','number','constant',1,0),
    ('2-1544.dfb:dfb_wavelength','nm','number','random',1544,0.0005),
    ('2-1544.dfb:dfb_current_act','mA','number','random',120,0.2),
    ('2-1544.dfb:dfb_power_pd','','number','random',0.8,0.005),
])
def test_known_v2_profiles(pid,unit,kind,mode,center,amplitude):
    config=default_config(point(pid,unit,kind))
    assert config.mode==mode
    assert config.center==pytest.approx(center)
    assert config.amplitude==pytest.approx(amplitude)


def test_unknown_or_changed_units_keep_fallback_and_v1_unchanged():
    for item in (point('unknown:is_lock'), point('1-1844:amp_current_power','mW'),
                 point('1-1844:amp_temp99','°C'), point('precilock-com5:sweeping_range'),
                 point('pdh.cavity.temperature.inner','℃')):
        assert default_config(item)==previous_default_config(item)


def v2_tree():
    signals=[('transmission','V','waveform'),('error','V','waveform'),('is_lock','','scalar')]
    return {'data':{'schemaVersion':'twin.v1','systems':[{'systemId':'S','name':'系统','modules':[
        {'moduleId':'M','name':'模块','devices':[{'deviceId':'precilock-com5','displayName':'PreciLock',
         'state':'registered','signals':[{'signalId':'precilock-com5:'+key,'signal':key,'label':key,'unit':unit,'dataType':kind}
                                      for key,unit,kind in signals]}]}]}]},
        'links':{'signals':'/api/v2/signals/{signalId}'},'meta':{'apiVersion':'2'}}


def test_v2_saved_defaults_upgrade_preserves_manual_edits_and_stopped_state(tmp_path):
    settings=SimulatorSettings(data_dir=tmp_path/'simulator')
    simulator=SimulatorService(settings)
    tree=v2_tree()
    simulator._replace_catalog(tree,'test')
    simulator.catalog_file.write_text(json.dumps(tree),encoding='utf-8')
    old={pid:asdict(previous_default_config(simulator._catalog_point(pid))) for pid in simulator.channels}
    old['precilock-com5:error']['center']=0.123
    simulator.state_file.write_text(json.dumps({'version':2,'channels':old}),encoding='utf-8')
    restarted=SimulatorService(settings)
    assert restarted.channels['precilock-com5:transmission'].config.center==0.8
    assert restarted.channels['precilock-com5:is_lock'].config.mode=='constant'
    assert restarted.channels['precilock-com5:error'].config.center==0.123
    assert not any(c.running for c in restarted.channels.values())
    assert json.loads(restarted.state_file.read_text(encoding='utf-8'))['version']==4
    # A newer saved configuration is authoritative, even when it equals an old default.
    restarted.update_channel('precilock-com5:transmission',{'center':0.0,'amplitude':0.02})
    assert SimulatorService(settings).channels['precilock-com5:transmission'].config.center==0.0


def test_v2_new_catalog_and_api_summary_use_profiles(tmp_path):
    simulator=SimulatorService(SimulatorSettings(data_dir=tmp_path/'simulator'))
    simulator._replace_catalog(v2_tree(),'test')
    simulator.start_all()
    client=TestClient(create_app(service=simulator))
    sample=client.get('/api/v2/signals/precilock-com5:is_lock').json()['data']
    assert sample['value']==1 and type(sample['value']) is not bool
    wave=client.get('/api/v2/signals/precilock-com5:transmission').json()['data']
    assert wave['value'] is None
    assert 0.785<=wave['preview']['mean']<=0.815
    assert wave['preview']['count']==512
    # Directory refresh must not overwrite an existing channel edited by the user.
    simulator.update_channel('precilock-com5:transmission',{'center':2.0})
    simulator._replace_catalog(copy.deepcopy(v2_tree()),'test')
    assert simulator.channels['precilock-com5:transmission'].config.center==2.0


def pdh_tree():
    tree=v2_tree()
    signals=tree['data']['systems'][0]['modules'][0]['devices'][0]['signals']
    for key in ('sweeping_range','lock_threshold','fast_output','slow_output','transmission_mean_v',
                'transmission_pp_v','transmission_peak_v','transmission_peak_index','error_mean_v','error_pp_v'):
        signals.append({'signalId':'precilock-com5:'+key,'signal':key,'label':key,
                        'unit':'' if key in ('sweeping_range','transmission_peak_index') else 'V','dataType':'scalar'})
    return tree


def test_control_defaults_and_untouched_v3_upgrade_preserve_manual_statistic(tmp_path):
    settings=SimulatorSettings(data_dir=tmp_path/'simulator')
    simulator=SimulatorService(settings)
    tree=pdh_tree()
    simulator._replace_catalog(tree,'test')
    simulator.catalog_file.write_text(json.dumps(tree),encoding='utf-8')
    old={pid:asdict(v3_default_config(simulator._catalog_point(pid))) for pid in simulator.channels}
    for config in old.values(): config.pop('deriveFromWaveform')  # actual v3 on-disk shape
    old['precilock-com5:error_mean_v']['center']=0.123
    simulator.state_file.write_text(json.dumps({'version':3,'channels':old}),encoding='utf-8')
    restarted=SimulatorService(settings)
    assert restarted.channels['precilock-com5:lock_threshold'].config.center==0.40
    assert restarted.channels['precilock-com5:fast_output'].config.amplitude==0.01
    slow=restarted.channels['precilock-com5:slow_output'].config
    assert (slow.mode,slow.center,slow.amplitude,slow.periodSec)==('sine',0,0.02,120)
    assert restarted.channels['precilock-com5:transmission_mean_v'].config.deriveFromWaveform
    assert not restarted.channels['precilock-com5:error_mean_v'].config.deriveFromWaveform
    assert restarted.channels['precilock-com5:error_mean_v'].config.center==0.123
    assert restarted.channels['precilock-com5:sweeping_range'].config==previous_default_config(point('precilock-com5:sweeping_range'))
    assert not any(c.running for c in restarted.channels.values())


def test_batch_statistics_share_frames_and_timestamp(tmp_path,monkeypatch):
    from tools.kuyuan_simulator import service as module
    clock_value=[1_800_000_000.9]
    def clock():
        value=clock_value[0]
        clock_value[0]+=0.2  # requests crossing integer-second boundaries
        return value
    simulator=SimulatorService(SimulatorSettings(data_dir=tmp_path/'simulator'),clock=clock)
    simulator._replace_catalog(pdh_tree(),'test')
    simulator.start_all()
    seen={}
    original=module.waveform_values
    def record(channel,config,stamp):
        values=original(channel,config,stamp)
        assert channel.pointId not in seen,'one frame generation per source per batch'
        seen[channel.pointId]=values
        return values
    monkeypatch.setattr(module,'waveform_values',record)
    names=['transmission_mean_v','transmission_pp_v','transmission_peak_v','transmission_peak_index',
           'error_mean_v','error_pp_v','transmission','error']
    response=TestClient(create_app(service=simulator)).get('/api/v2/signals',params={'ids':','.join('precilock-com5:'+name for name in names)})
    assert response.status_code==200
    results={item['signal']:item for item in response.json()['data']['items']}
    assert len({sample['at'] for sample in results.values()})==1
    assert len(seen)==2
    for prefix in ('transmission','error'):
        values=seen['precilock-com5:'+prefix]
        preview=results[prefix]['preview']
        assert results[prefix+'_mean_v']['value']==preview['mean']==sum(values)/len(values)
        assert results[prefix+'_pp_v']['value']==preview['max']-preview['min']==max(values)-min(values)
    values=seen['precilock-com5:transmission']
    assert results['transmission_peak_v']['value']==results['transmission']['preview']['max']
    assert results['transmission_peak_index']['value']==values.index(max(values))
    assert simulator.channels['precilock-com5:transmission'].emitCount==1


def test_derived_stop_edits_zero_amplitude_and_manual_override(tmp_path):
    simulator=SimulatorService(SimulatorSettings(data_dir=tmp_path/'simulator'))
    simulator._replace_catalog(pdh_tree(),'test')
    simulator.start_all()
    simulator.update_channel('precilock-com5:transmission',{'mode':'flat','center':1.25,'sampleCount':16})
    api=TestClient(create_app(service=simulator))
    def read(key): return api.get('/api/v2/signals/precilock-com5:'+key)
    assert read('transmission_mean_v').json()['data']['value']==1.25
    assert read('transmission_pp_v').json()['data']['value']==0
    assert read('transmission_peak_index').json()['data']['value']==0
    simulator.set_running('precilock-com5:transmission',False)
    before=simulator.channels['precilock-com5:transmission_mean_v'].emitCount
    assert read('transmission_mean_v').json()['data']['quality']=='stale'
    assert simulator.channels['precilock-com5:transmission_mean_v'].emitCount==before
    simulator.set_running('precilock-com5:transmission',True)
    simulator.set_running('precilock-com5:transmission_mean_v',False)
    assert read('transmission_mean_v').json()['data']['quality']=='stale'
    simulator.set_running('precilock-com5:transmission_mean_v',True)
    patched=api.patch('/api/console/channels/precilock-com5:transmission_mean_v',json={'center':3.0})
    assert patched.status_code==200 and not patched.json()['deriveFromWaveform']
    assert read('transmission_mean_v').json()['data']['value']==3.0
    restored=api.patch('/api/console/channels/precilock-com5:transmission_mean_v',json={'deriveFromWaveform':True})
    assert restored.status_code==200
    assert read('transmission_mean_v').json()['data']['value']==1.25
    assert api.patch('/api/console/channels/precilock-com5:is_lock',json={'deriveFromWaveform':True}).status_code==422
