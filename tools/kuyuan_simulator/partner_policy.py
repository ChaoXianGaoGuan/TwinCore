"""Isolated partner v2.1 policy simulation. Never issues real credentials or calls hardware."""
import hashlib
import ipaddress
import math
import os
import secrets
import uuid
from contextvars import ContextVar

from fastapi import Request
from fastapi.responses import JSONResponse

SCOPES={'operations:read','operations:execute','operations:parameters','operations:step','test:read','test:execute'}
_request_id=ContextVar('simulator_partner_request_id',default=None)


def current_request_id():
    return _request_id.get() or uuid.uuid4().hex


def attach_policy(app,engine):
    from .tasks import TaskError
    mode=os.environ.get('KUYUAN_SIMULATOR_DIRECTORY_AUTH','none')
    token=os.environ.get('KUYUAN_SIMULATOR_DIRECTORY_TOKEN') or 'simulator-directory-token'
    if mode not in ('none','bearer') or not token or len(token)>4096 or any(ord(c)<33 or ord(c)>126 for c in token):
        raise ValueError('模拟器目录认证方式或令牌无效')
    if token in (engine.read_token,engine.execute_token):raise ValueError('目录令牌与任务令牌必须不同')
    state={'mode':mode,'directoryToken':token,'taskReadToken':engine.read_token,'taskExecuteToken':engine.execute_token}
    grants={};controls={'credentialsConfigured':True,'rateUntil':0}
    test_mode=os.getenv('KUYUAN_SIMULATOR_TEST_MODE','0')=='1'
    networks=[ipaddress.ip_network(v.strip()) for v in os.getenv('KUYUAN_SIMULATOR_TEST_ALLOWED_CIDRS','127.0.0.1/32').split(',')]
    clock=engine.simulator.clock

    def grant(value,scopes,actor,allowed=None,expires=None):
        record={'tokenId':'simtok-'+uuid.uuid4().hex,'scopes':list(scopes),'actorId':actor,'allowedModules':allowed,'expiresAt':expires}
        grants[hashlib.sha256(value.encode()).hexdigest()]=record
        return record
    grant(token,{'operations:read'},'simulator-directory')
    grant(engine.read_token,{'operations:read'},'simulator-reader')
    grant(engine.execute_token,SCOPES,'simulator-operator')
    app.state.directory_auth=state
    engine.partner_policy={'state':state,'grants':grants,'testMode':test_mode}
    app.state.partner_auth_policy=lambda:{'scheme':'Bearer','policyVersion':'2.1','directory':{'required':state['mode']=='bearer','scope':'operations:read'},'operations':{'required':True},'test':{'required':True}}

    def allowed(record,device_id):
        modules=record.get('allowedModules')
        if modules is None:return True
        for module in engine.simulator.raw_catalog['modules']:
            for device in module['devices']:
                if device['deviceId']==device_id:return bool(set(modules)&{module['moduleId'],device.get('group','')})
        return False
    app.state.partner_module_allowed=allowed

    def reject(request,status,code,message,headers=None):
        rid=request.state.partner_request_id
        extra={'X-Request-ID':rid,**(headers or {})}
        if status==401:extra['WWW-Authenticate']='Bearer'
        return JSONResponse({'error':{'code':code,'message':message,'details':[],'retryable':status==429},'requestId':rid},status_code=status,headers=extra)

    @app.middleware('http')
    async def protect(request,call_next):
        path=request.url.path.rstrip('/')
        if not (path=='/api/v2' or path.startswith('/api/v2/')):return await call_next(request)
        rid=request.headers.get('X-Request-ID','')
        request.state.partner_request_id=rid if rid and len(rid)<=128 and all(c.isalnum() or c in '._:-' for c in rid) else uuid.uuid4().hex
        task=path.startswith('/api/v2/runs') or request.method not in ('GET','HEAD')
        testing=path.startswith('/api/v2/test')
        supplied=request.headers.get('Authorization','')
        if state['mode']=='bearer' or task or testing or supplied:
            if not controls['credentialsConfigured']:return reject(request,503,'credentials_not_configured','模拟服务未配置合作方凭据')
            if not supplied.startswith('Bearer ') or not supplied[7:]:return reject(request,401,'authentication_required','请提供合作方 Bearer 凭据')
            record=grants.get(hashlib.sha256(supplied[7:].encode()).hexdigest())
            if not record or record['expiresAt'] is not None and record['expiresAt']<=clock():return reject(request,401,'invalid_credentials','令牌无效、过期或已吊销')
            scope=('test:read' if request.method in ('GET','HEAD') else 'test:execute') if testing else 'operations:execute' if task and request.method not in ('GET','HEAD') else 'operations:read'
            if scope not in record['scopes']:return reject(request,403,'forbidden','缺少'+scope)
            request.state.partner_grant=record
            if testing:
                try:permitted=any(ipaddress.ip_address(request.client.host) in net for net in networks)
                except ValueError:permitted=False
                if not permitted:return reject(request,403,'test_ip_denied','测试来源地址不允许')
            remaining=controls['rateUntil']-clock()
            if remaining>0:return reject(request,429,'rate_limited','模拟接口限流',{'Retry-After':str(math.ceil(remaining))})
            if path.startswith('/api/v2/signals'):
                ids=request.query_params.get('ids','').split(',') if path=='/api/v2/signals' else [path.split('/signals/',1)[-1].removesuffix('/waveform')]
                if any(sid and not allowed(record,sid.partition(':')[0]) for sid in ids):return reject(request,403,'module_forbidden','该信号模块未授权')
            if '/operations/' in path:
                operation=path.split('/operations/',1)[1].split('/')[0]
                try:devices={a['deviceId'] for a in engine.plan(operation)['actions']}
                except TaskError:devices=set()
                if any(not allowed(record,d) for d in devices):return reject(request,403,'module_forbidden','该任务模块未授权')
            if path.startswith('/api/v2/runs/'):
                run_id=path.split('/runs/',1)[1].split('/')[0]
                old=engine.runs.get(run_id)
                if old and any(not allowed(record,a['deviceId']) for a in old.get('plan',{}).get('actions',[])):return reject(request,403,'module_forbidden','该任务的模块未授权')
            if request.method=='POST' and '/operations/' in path and path.endswith('/runs'):
                try:body=await request.json()
                except ValueError:return reject(request,422,'invalid_request','请求必须为JSON对象')
                if not isinstance(body,dict):return reject(request,422,'invalid_request','请求必须为JSON对象')
                if body.get('parameters') and 'operations:parameters' not in record['scopes']:return reject(request,403,'forbidden','缺少operations:parameters')
                if (body.get('actionId') or body.get('fromActionId') or body.get('skipCompleted')) and 'operations:step' not in record['scopes']:return reject(request,403,'forbidden','缺少operations:step')
                if state['mode']=='bearer' and not body.get('expectedPlanRevision'):return reject(request,409,'plan_confirmation_required','请先读取并确认计划版本')
            if request.method=='POST' and path.endswith('/next') and 'operations:step' not in record['scopes']:return reject(request,403,'forbidden','缺少operations:step')
        context=_request_id.set(request.state.partner_request_id)
        try:response=await call_next(request)
        finally:_request_id.reset(context)
        response.headers['X-Request-ID']=request.state.partner_request_id
        return response

    @app.get('/api/console/auth')
    async def credentials():return JSONResponse(dict(state),headers={'Cache-Control':'no-store'})

    @app.patch('/api/console/auth')
    async def configure(request:Request):
        try:body=await request.json()
        except ValueError:body=None
        if not isinstance(body,dict) or not body or set(body)-{'mode','retryAfterSec','credentialsConfigured'} or ('mode' in body and body['mode'] not in ('none','bearer')):raise TaskError(422,'invalid_parameters','认证模式或模拟字段无效')
        if 'retryAfterSec' in body and (type(body['retryAfterSec']) not in (int,float) or not math.isfinite(body['retryAfterSec']) or not 0<=body['retryAfterSec']<=3600):raise TaskError(422,'invalid_parameters','retryAfterSec应为0至3600秒')
        if 'credentialsConfigured' in body and type(body['credentialsConfigured']) is not bool:raise TaskError(422,'invalid_parameters','credentialsConfigured须为布尔')
        if 'mode' in body:state['mode']=body['mode']
        if 'retryAfterSec' in body:controls['rateUntil']=clock()+body['retryAfterSec']
        if 'credentialsConfigured' in body:controls['credentialsConfigured']=body['credentialsConfigured']
        return JSONResponse({'mode':state['mode']},headers={'Cache-Control':'no-store'})

    @app.post('/api/console/auth/tokens')
    async def issue(request:Request):
        try:body=await request.json()
        except ValueError:raise TaskError(422,'invalid_request','请求须为JSON')
        if not isinstance(body,dict) or set(body)-{'name','actorId','scopes','allowedModules','expiresInDays'}:raise TaskError(422,'invalid_parameters','令牌配置无效')
        actor=body.get('actorId');scopes=body.get('scopes');modules=body.get('allowedModules');days=body.get('expiresInDays',30)
        if not isinstance(actor,str) or not 1<=len(actor)<=80 or not isinstance(scopes,list) or not scopes or any(not isinstance(s,str) or s not in SCOPES for s in scopes) or not isinstance(modules,list) or not modules or any(not isinstance(m,str) or not m or len(m)>128 or m=='*' for m in modules) or type(days) not in (int,float) or not math.isfinite(days) or not 0<days<=30:raise TaskError(422,'invalid_parameters','需要有效actorId/scopes/allowedModules/有效期，禁止通配授权')
        value='sim_'+secrets.token_urlsafe(32)
        record=grant(value,scopes,actor,modules,clock()+days*86400)
        return JSONResponse({**record,'token':value,'simulated':True},headers={'Cache-Control':'no-store'})

    @app.delete('/api/console/auth/tokens/{token_id}')
    async def revoke(token_id:str):
        for digest,record in list(grants.items()):
            if record['tokenId']==token_id:del grants[digest]
        return {'revoked':token_id}

    def test_device(request,device):
        if not test_mode:raise TaskError(404,'test_mode_disabled','本实例未启用独立模拟测试模式')
        if not device.startswith('precilock-') or not any(c.deviceId==device for c in engine.simulator.channels.values()):raise TaskError(403,'test_device_denied','该设备类型不允许测试')
        if not allowed(request.state.partner_grant,device):raise TaskError(403,'module_forbidden','该模块未授权')
        return {'deviceId':device,'connectionState':engine.devices.connection_state(device),'commands':['set_sweeping_range']}

    def envelope(request,data):return {'data':data,'links':{},'meta':{'apiVersion':'2','requestId':request.state.partner_request_id}}

    @app.get('/api/v2/test')
    async def tests(request:Request):
        if not test_mode:raise TaskError(404,'test_mode_disabled','本实例未启用独立模拟测试模式')
        devices=sorted({c.deviceId for c in engine.simulator.channels.values() if c.deviceId.startswith('precilock-') and allowed(request.state.partner_grant,c.deviceId)})
        return envelope(request,{'items':[test_device(request,d) for d in devices],'simulated':True})

    @app.get('/api/v2/test/{device_id}')
    async def test_detail(device_id:str,request:Request):return envelope(request,test_device(request,device_id))

    @app.post('/api/v2/test/{device_id}/commands')
    async def command(device_id:str,request:Request):
        test_device(request,device_id)
        try:body=await request.json()
        except ValueError:raise TaskError(422,'invalid_request','请求须为JSON')
        if not isinstance(body,dict) or set(body)!={'command','value','confirm','reason'} or body.get('confirm')!=device_id or body.get('command')!='set_sweeping_range' or not isinstance(body.get('reason'),str) or not body['reason'].strip() or len(body['reason'])>200 or type(body.get('value')) not in (int,float) or not math.isfinite(body['value']) or not 0<=body['value']<=6:raise TaskError(422,'invalid_parameters','命令、设备确认、原因或扫描范围无效')
        with engine.simulator.lock:engine.devices.write(device_id,'sweeping_range',body['value'])
        return envelope(request,{'deviceId':device_id,'command':body['command'],'value':body['value'],'simulated':True})
