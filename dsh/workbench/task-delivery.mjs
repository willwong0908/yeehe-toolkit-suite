import { execFile } from 'node:child_process'
import { statSync, realpathSync } from 'node:fs'
import { resolve, relative, isAbsolute, sep } from 'node:path'
import { randomUUID } from 'node:crypto'

// Windows uses the same application identity as the installed shortcut.
// Pass text as data so project names can never become PowerShell or XML.
const toastScript = `
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime] > $null
[Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime] > $null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(4)
$nodes = $t.GetElementsByTagName('text')
$nodes.Item(0).InnerText = $env:YEEHE_TASK_NOTICE
$toast = [Windows.UI.Notifications.ToastNotification]::new($t)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:YEEHE_NOTICE_APP).Show($toast)
`
function notify(text, warn) {
  if (process.platform !== 'win32') return
  const app = process.env.YEEHE_SOURCE_RELAUNCH ? 'Yeehe.Assistant.Source' : 'Yeehe.Assistant.Desktop'
  execFile('powershell.exe', ['-NoProfile','-NonInteractive','-EncodedCommand',Buffer.from(toastScript,'utf16le').toString('base64')], {
    windowsHide:true, timeout:12000, env:{...process.env,YEEHE_TASK_NOTICE:text,YEEHE_NOTICE_APP:app},
  }, error => { if(error)warn('Windows 未能发送任务通知：'+error.message.split('\n')[0].slice(0,80)) })
}

// Only state transitions and numeric progress reach the desktop. Model text and tool arguments stay in DSH.
export function taskMonitor(ctx) {
  const sessions=new Map()
  function state(id) {
    if(!sessions.has(id))sessions.set(id,{phase:'idle',tools:new Set(),tasks:new Map(),revision:0,filesVersion:0,listeners:new Set()})
    return sessions.get(id)
  }
  function changed(s) {
    s.revision++
    for(const done of [...s.listeners])done()
  }
  function phase(id,next) {
    const s=state(id)
    if(s.phase!==next){s.phase=next;changed(s)}
  }
  ctx.on('session/event',(session,event)=>{
    const {id}=session
    if(event.type==='turn/start'){state(id).tools.clear();phase(id,'thinking')}
    if(event.type==='tool/call'){state(id).tools.add(event.data.callId);phase(id,'executing')}
    if(event.type==='tool/result'){
      const s=state(id);s.tools.delete(event.data.message?.source?.callId)
      if(!s.tools.size)phase(id,'thinking')
    }
    if(event.type==='turn/end'){state(id).tools.clear();phase(id,'idle')}
  },{global:true})
  ctx.on('llm/stream',async function*(options,next){
    let last
    for await(const chunk of next()){
      if(options.sessionId&&!options.purpose){
        const type=chunk.type==='block-start'?chunk.blockType:chunk.type
        const nextPhase=({text:'speaking','text-delta':'speaking',reasoning:'thinking','reasoning-delta':'thinking','tool-call':'executing','tool-call-delta':'executing'})[type]
        if(nextPhase&&nextPhase!==last){phase(options.sessionId,nextPhase);last=nextPhase}
      }
      yield chunk
    }
  })
  ctx.on('dispose',()=>{for(const s of sessions.values())for(const done of [...s.listeners])done();sessions.clear()})
  return {
    update(id,row){
      const s=state(id)
      if(row.state==='running')s.tasks.set(row.id,row)
      else s.tasks.delete(row.id)
      changed(s)
    },
    delivered(id){const s=state(id);s.filesVersion++;changed(s)},
    async read(id,revision,signal){
      const s=state(id)
      if(s.revision===revision&&!signal.aborted)await new Promise(resolve=>{
        function done(){clearTimeout(timer);s.listeners.delete(done);signal.removeEventListener('abort',done);resolve()}
        const timer=setTimeout(done,2000)
        s.listeners.add(done);signal.addEventListener('abort',done,{once:true})
      })
      return {phase:s.phase,tasks:[...s.tasks.values()],revision:s.revision,filesVersion:s.filesVersion}
    }
  }
}
export function taskDelivery(ctx, project, title, sendNotice=notify, monitor, saveFiles) {
  const session=ctx.agents.get(project.sessionId)?.session
  const turn=session && ctx.agents.turnBoundaryOf(session).lastTurn
  const id=randomUUID()
  let last='', ended=false
  function append(type,data) {
    if(!session || !(turn>=1))return
    try {
      // A successful append need not return a receipt on every supported host.
      return {seq:session.append(type,{turn,...data})?.seq}
    } catch(e) { ctx.logger.warn(e.message) }
  }
  function update(stage,done,total,state='running') {
    if(ended)return
    const measured=Number.isFinite(total)&&total>0&&Number.isFinite(done)
    const row={id,title,stage,state,...(measured&&{done:Math.min(total,Math.max(0,done)),total})}
    const signature=JSON.stringify(row)
    if(signature===last)return
    last=signature
    monitor?.update(project.sessionId,row)
  }
  return {update,finish(stage,paths=[],state='completed') {
    if(ended)return
    const files=[]
    const expected=new Set(paths.filter(Boolean))
    for(const path of expected) {
      try {
        const root=realpathSync(project.cwd), file=realpathSync(resolve(root,path)), local=relative(root,file)
        if(!local||isAbsolute(local)||local==='..'||local.startsWith('..'+sep)||!statSync(file).isFile())throw Error('导出文件不可用')
        files.push({path:file,description:title})
      } catch(e) {ctx.logger.warn('交付文件不可用：'+e.message)}
    }
    if(files.length!==expected.size){state='failed';stage='部分结果文件不可用'}
    if(files.length){
      const receipt=append('deliverables/presented',{callId:id,files})
      let available=Boolean(receipt)
      if(turn>=1 && saveFiles){
        try {
          // -1 marks a backup link only; native event sequence numbers are nonnegative.
          saveFiles(project.sessionId,turn,files,receipt ? receipt.seq : -1)
          available=true
        }catch(e){ctx.logger.warn('记录交付文件失败：'+e.message)}
      }
      if(available)monitor?.delivered(project.sessionId)
      else{
        if(state==='completed')state='partial'
        stage='文件已导出，但未能添加到会话，请查看项目输出目录'
      }
    }
    update(stage,undefined,undefined,state)
    ended=true
    if(state==='completed'||state==='partial'||state==='failed'){
      try {sendNotice([project.name,title].filter(Boolean).join(' · ')+' · '+stage,message=>ctx.logger.warn(message))}
      catch(e){ctx.logger.warn(e.message)}
    }
  }}
}
