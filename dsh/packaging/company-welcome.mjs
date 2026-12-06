// Match only the pinned native welcome integration. Keep its IPC sender checks,
// Host cookie and window lifecycle; share account state with the workbench.
export function patchWelcomePreload(source,one) {
  return one(source,'saveApiKey: (value) => electron.ipcRenderer.invoke(WELCOME_IPC.saveApiKey, value)',
    'login: (value) => electron.ipcRenderer.invoke(WELCOME_IPC.saveApiKey, value)')
}
export function patchCompanyWelcome(source,one) {
  const a=source.indexOf('function connectDesktopWelcome('), b=source.indexOf('//#endregion',a)
  if(a<0||b<0)throw Error('找不到 DSH 欢迎页 Host')
  let part=source.slice(a,b)
  const start=part.indexOf('const read = async () => {'), end=part.indexOf('\n\treturn {\n\t\taccount,',start)
  const save=part.indexOf('async save(apiKey) {'), stop=part.indexOf('\n\t\t}\n\t};',save)
  if(Math.min(start,end,save,stop)<0)throw Error('DSH 欢迎页接口已改变')
  part=part.slice(0,save)+`async save(input) {
      const result=await company({op:'login',username:input.username,password:input.password})
      return result.ok ? {ok:true} : {ok:false,error:String(result.error?.message || '登录失败')}
  `+part.slice(stop)
  part=part.slice(0,start)+`const company = async (payload) => {
    const rpcId=randomUUID()
    const response=await send(new URL('/api/yeehe/workbench',origin).href,{
      method:'POST',redirect:'error',signal:AbortSignal.timeout(12000),
      headers:{'content-type':'application/json',cookie},
      body:JSON.stringify({type:'client-request',rpcId,method:'yeehe/workbench',payload})
    })
    if(!response.ok)throw Error('工作台账户服务暂不可用')
    const envelope=await response.json()
    if(envelope.rpcId!==rpcId || !envelope.result)throw Error('无效的账户服务响应')
    return envelope.result
  }
  const read=async()=>{
    const settings=await invoke({namespace:'settings',method:'describe',args:{}})
    const result=await company({op:'auth'}).catch(()=>({ok:false}))
    return {loggedIn:false,hasApiKey:result.ok && result.value?.configured===true,writable:true,
      localePreference:localePreference(settings.namespaces),themePreference:themePreference(settings.namespaces)}
  };`+part.slice(end)
  source=source.slice(0,a)+part+source.slice(b)
  source=one(source,'if (typeof value !== "string" || !/^[\\x21-\\x7e]+$/.test(value)) return { ok: false };',
    'if (!value || typeof value.username!=="string" || typeof value.password!=="string" || value.username.length>100 || value.password.length>256) return {ok:false};')
  return one(source,'skip: enterWorkspace','skip: async () => { if ((await readWelcomeState()).hasApiKey) await enterWorkspace(); }')
}
