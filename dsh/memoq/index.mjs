import {spawn} from 'node:child_process'
import {readFile} from 'node:fs/promises'
import {join} from 'node:path'
import {createInterface} from 'node:readline'
import {fileURLToPath} from 'node:url'
import {defineTool} from '@deepseek-ai/dsh-tools'
import {BUNDLED_SKILL_RANK} from '@deepseek-ai/dsh-skill'

export const name='yeehe-memoq'
export const inject=['tools','skills','yeeheWorkbench','sandboxPolicy']
const skillName='yeehe-memoq'
const skillFile=fileURLToPath(new URL('./skills/yeehe-memoq/SKILL.md',import.meta.url))
const operations={
  context:[], projects:['query','offset','limit'],bindProject:['projectId'],
  documents:['query','language','role','user','dueDate','unfinished','offset','limit'],
  changeDeadline:['documentIds','role','deadline'],catalog:['kind','query','offset','limit'],
  bindResources:['source','target','tb','tm'],tbSearch:['source','target','query'],tmLookup:['source','target','texts'],
  apiRequest:['service','method','path','query','body'],
}

function bridge(){
  let current
  function open(){
    const env={}
    for(const key of ['PATH','SystemRoot','WINDIR','TEMP','TMP','LOCALAPPDATA','APPDATA','USERPROFILE','DSH_HOME','YEEHE_DSH_REPO','SSL_CERT_FILE'])
      if(process.env[key])env[key]=process.env[key]
    env.YEEHE_AI_REVIEW_DATA_ROOT=join(env.DSH_HOME,'yeehe-feishu')
    const child=spawn(process.env.YEEHE_PYTHON||'python',['-I','-X','utf8','-u',fileURLToPath(new URL('./backend.py',import.meta.url))],
      {env,windowsHide:true,stdio:['pipe','pipe','pipe']})
    const pending=[]
    let err=''
    child.stderr.setEncoding('utf8')
    child.stderr.on('data',part=>{err=(err+part).slice(-1200)})
    const worker={child,pending}
    const fail=()=>{
      if(current===worker)current=undefined
      const detail=err.trim()
      const message=detail?'memoQ 进程已退出；写操作请先回读现状\n'+detail:'memoQ 进程已退出；写操作请先回读现状'
      for(const entry of pending.splice(0))entry.reject(Error(message))
    }
    child.on('error',fail);child.on('close',fail);child.stdin.on('error',fail)
    createInterface({input:child.stdout}).on('line',line=>{
      const entry=pending.shift()
      if(!entry)return
      try{
        const reply=JSON.parse(line)
        if(!reply.ok)throw Error(reply.error)
        entry.resolve(reply.data)
      }catch(e){entry.reject(e instanceof SyntaxError&&err.trim()?Error('memoQ 引擎未返回结果。\n'+err.trim()):e)}
    })
    return worker
  }
  return {
    call(payload){
      current??=open()
      return new Promise((resolve,reject)=>{
        current.pending.push({resolve,reject})
        current.child.stdin.write(JSON.stringify(payload)+'\n')
      })
    },
    close(){current?.child.stdin.end()},
  }
}

function general(ctx,session){
  return Boolean(session?.id && !session.header?.parentId && session.header?.origin!=='subagent' &&
    session.header?.cwd && !ctx.yeeheWorkbench.getProject(session.id))
}


export function apply(ctx){
  ctx.effect(() => ctx.yeeheWorkbench.registerHelp('操作 memoQ',
    '在通用对话中咨询。实际访问公司项目时，先在「设置 → memoQ 账号」登录。',
    '介绍 memoQ 时覆盖项目跟进、资源维护和文件交付，包括按项目要求导入或重新导入文档、维护 TM/TB、导出原格式或双语核对稿。实际执行根据当前账号权限、可用接口与文件下载方式核实，成功须以结果为准。仅咨询功能时无需登录或查询账号。', {inGeneralChat:true}),
    'memoQ 使用说明')
  const worker=bridge()
  ctx.on('dispose',()=>worker.close())
  const skill={name:skillName,provider:skillName,source:'bundled',description:'在通用对话中操作公司 memoQ 项目、文档、术语库和翻译记忆。',
    invocation:{modelInvocable:true,userInvocable:true},resourceBase:{kind:'directory',path:fileURLToPath(new URL('./skills/yeehe-memoq/',import.meta.url))}}
  ctx.skills.registerProvider(()=>({name:skillName,list:async()=>[{...skill,rank:BUNDLED_SKILL_RANK,locator:skillFile}],
    get:async()=>({...skill,content:await readFile(skillFile,'utf8')})}))
  const admitted=ctx.yeeheWorkbench.skillTools?.(skillName,['yeehe_memoq'])
  ctx.tools.register(defineTool({name:'yeehe_memoq',description:'用当前公司账号操作 memoQ。调用形式是 {op, args}，业务字段放在 args 里。除常用操作外，apiRequest 可按 yeehe-memoq 技能调用公司 memoQ 接口。',
    parameters:{op:{type:'string',required:true,enum:Object.keys(operations)},
      args:{type:'object',properties:{},additionalProperties:true,description:'按操作传参，具体字段见 yeehe-memoq 技能。'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,r)=>[{type:'text',text:JSON.stringify(r)}]},
    async execute(input,exec){
      if(!input||typeof input!=='object'||Array.isArray(input))throw Error('请使用 {op, args} 调用。')
      const extra=Object.keys(input).filter(key=>key!=='op'&&key!=='args')
      if(extra.length)throw Error('请把 '+extra.join('、')+' 放进 args。调用形式是 {op, args:{...}}。')
      const {op,args={}}=input
      const session=exec.agent.session
      if(!general(ctx,session))throw Error('请在通用对话中操作 memoQ')
      await ctx.yeeheWorkbench.requireKey()
      if(!Object.hasOwn(operations,op)||!args||typeof args!=='object'||Array.isArray(args)||Object.keys(args).some(k=>!operations[op].includes(k)))throw Error('未知 memoQ 操作或参数')
      const call=(op,args,account)=>worker.call({op,args,account,sessionId:session.id})
      if(op==='apiRequest'){
        const method=String(args.method||'GET').toUpperCase()
        const path=String(args.path||'')
        const readPost=method==='POST' && /\/(?:search|lookupsegments|lookupterms|concordance|comments)$/i.test(path)
        if(method!=='GET' && !readPost){
          if(ctx.sandboxPolicy.resolve({session}).mode==='read-only')throw Error('当前对话处于只读模式')
          if(!await ctx.yeeheWorkbench.confirmAction(exec,'向 memoQ 执行 '+method+' '+path+'？',{requiresWrite:true}))return {cancelled:true}
        }
        exec.signal?.throwIfAborted()
        return call(op,args)
      }
      if(!['bindProject','bindResources','changeDeadline'].includes(op))return call(op,args)
      if(op==='changeDeadline'&&ctx.sandboxPolicy.resolve({session}).mode==='read-only')throw Error('当前对话处于只读模式')
      if(op==='bindProject'){
        const {account,project}=await call('projectPlan',args)
        if(!await ctx.yeeheWorkbench.confirmAction(exec,'将此对话绑定到「'+project.name+'」？\n账号：'+account+'\n项目 ID：'+project.id))return {cancelled:true}
        return call(op,{project},account)
      }
      if(op==='bindResources'){
        const plan=await call('resourcePlan',args)
        const list=k=>plan.selected[k].map(v=>v.name).join('、')||'未选择'
        if(!await ctx.yeeheWorkbench.confirmAction(exec,'保存「'+plan.project.name+'」'+plan.source+' → '+plan.target+' 的资源选择？\n术语库：'+list('tb')+'\n记忆库：'+list('tm')))return {cancelled:true}
        return call(op,plan,plan.account)
      }
      const {account,plan}=await call('deadlinePlan',args)
      const role={translator:'翻译',reviewer1:'一审',reviewer2:'二审'}[plan.role]
      const lines=plan.items.map(i=>i.name+'（'+(i.user||'负责人名称未知')+'，原交期 '+(i.before||'未设置')+'，文档 '+i.id+'）')
      if(!await ctx.yeeheWorkbench.confirmAction(exec,'修改「'+plan.project.name+'」以下 '+lines.length+' 份文档的'+role+'交期为 '+plan.deadline+'？\n'+lines.join('\n'),{requiresWrite:true}))return {cancelled:true}
      exec.signal?.throwIfAborted()
      return call(op,{plan},account)
    }}),{when:step=>general(ctx,step.agent?.session) && (!admitted || admitted(step))})
  ctx.inject(['connection'],host=>host.connection.fetch.register({path:'/api/yeehe/memoq-account',methods:['POST'],requestBody:'buffered',
    async fetch(request){
      const msg=await request.json().catch(()=>null)
      if(msg?.type!=='client-request'||msg.method!=='yeehe/memoq-account'||typeof msg.rpcId!=='string')return new Response('Invalid request',{status:400})
      const reply=result=>Response.json({type:'server-response',rpcId:msg.rpcId,result})
      try{
        const {op,username,password}=msg.payload||{}
        if(!['accountStatus','accountLogin','accountLogout'].includes(op))throw Error('未知账号操作')
        const data=await worker.call({op,args:{username,password}})
        return reply({ok:true,value:data})
      }catch(e){return reply({ok:false,error:{code:'yeehe/memoq-account',message:e.message,details:{}}})}
    }}))
}
