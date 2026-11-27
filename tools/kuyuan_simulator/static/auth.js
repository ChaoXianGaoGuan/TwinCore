/* Only this simulator's local test credentials are displayed here. */
(()=>{
 const byId=id=>document.getElementById(id),notice=message=>{byId('auth-notice').textContent=message};
 async function load(){const data=await api('/api/console/auth');byId('directory-auth-mode').value=data.mode;for(const [id,key] of [['directory-token','directoryToken'],['task-read-token','taskReadToken'],['task-execute-token','taskExecuteToken']])byId(id).value=data[key];notice(data.mode==='bearer'?'目录、信号和波形读取需要 Bearer 认证。':'目录读取无需认证；设备任务始终需要任务令牌。')}
 byId('auth-form').addEventListener('submit',async event=>{event.preventDefault();const button=event.currentTarget.querySelector('button');button.disabled=true;try{await api('/api/console/auth',{method:'PATCH',body:JSON.stringify({mode:byId('directory-auth-mode').value})});await load()}catch(error){notice(error.message)}finally{button.disabled=false}});
 document.querySelectorAll('[data-copy-token]').forEach(button=>button.addEventListener('click',async()=>{const input=byId(button.dataset.copyToken);try{await navigator.clipboard.writeText(input.value);notice('已复制'+document.querySelector('label[for="'+input.id+'"]').textContent)}catch{input.focus();input.select();notice('已选中令牌，请按 Ctrl+C 复制。')}}));
 load().catch(error=>notice(error.message));
})();
