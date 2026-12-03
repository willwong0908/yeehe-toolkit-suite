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
}

function bridge(){
  let current
  function open(){
    const env={}
    for(const key of ['PATH','SystemRoot','WINDIR','TEMP','TMP','LOCALAPPDATA','APPDATA','USERPROFILE','DSH_HOME','YEEHE_DSH_REPO','SSL_CERT_FILE'])
      if(process.env[key])env[key]=process.env[key]
    env.YEEHE_AI_REVIEW_DATA_ROOT=join(env.DSH_HOME,'yeehe-feishu')
    const child=spawn(process.env.YEEHE_PYTHON||'python',['-I','-X','utf8','-u',fileURLToPath(new URL('./backend.py',import.meta.url))],
      {env,windowsHide:true,stdio:['pipe','pipe','ignore']})
    const pending=[]
    const worker={child,pending}
    const fail=()=>{
      if(current===worker)current=undefined
      for(const entry of pending.splice(0))entry.reject(Error('memoQ 进程已退出；写操作请先回读现状'))
    }
    child.on('error',fail);child.on('close',fail);child.stdin.on('error',fail)
    createInterface({input:child.stdout}).on('line',line=>{
      const entry=pending.shift()
      if(!entry)return
      try{
        const reply=JSON.parse(line)
        if(!reply.ok)throw Error(reply.error)
        entry.resolve(reply.data)
      }catch(e){entry.reject(e)}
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

async function approve(ctx,exec,question){
  const service=ctx.get('userQuestions')
  if(!service)throw Error('当前客户端无法显示 memoQ 确认框')
  const reply=await service.ask({agent:exec.agent,signal:exec.signal,questions:[{
    id:'confirm',header:'memoQ',question,options:[{label:'确认执行'},{label:'取消'}]}]})
  return reply.answers.some(a=>a.id==='confirm'&&a.selected?.includes('确认执行')&&!a.custom?.trim())
}

export function apply(ctx){
  ctx.effect(() => ctx.yeeheWorkbench.registerHelp('操作 memoQ',
    '在通用对话中咨询。实际访问公司项目时，先在「设置 → memoQ 账号」登录。',
    '介绍 memoQ 时覆盖项目跟进、资源维护和文件交付。当前对话插件可绑定项目，查文档进度、负责人、交期、术语与历史译文，经确认修改指定角色的文档交期。也能指导用户按项目指定的过滤器和列设置导入或重新导入文件，更新 TM 中的原译文对与 TB 中的术语条目，并从 memoQ 导出原格式译稿用于交付；需要双语核对稿时可导出双语表。后面这些操作在 memoQ 中完成，当前插件没有相应的写入、导入或导出指令。仅咨询功能时无需登录或查询账号。', {inGeneralChat:true}),
    'memoQ 使用说明')
  const worker=bridge()
  ctx.on('dispose',()=>worker.close())
  const skill={name:skillName,provider:skillName,source:'bundled',description:'公司 memoQ 项目、进度、交期和资源查询。',
    invocation:{modelInvocable:true,userInvocable:true},resourceBase:{kind:'directory',path:fileURLToPath(new URL('./skills/yeehe-memoq/',import.meta.url))}}
  ctx.skills.registerProvider(()=>({name:skillName,list:async()=>[{...skill,rank:BUNDLED_SKILL_RANK,locator:skillFile}],
    get:async()=>({...skill,content:await readFile(skillFile,'utf8')})}))
  ctx.tools.register(defineTool({name:'yeehe_memoq',description:'用当前公司账号操作 memoQ。先读 yeehe-memoq 技能，可查项目、进度、交期和术语记忆，按角色更改指定文档的交期。',
    parameters:{op:{type:'string',required:true,description:Object.keys(operations).join('、')},
      args:{type:'object',properties:{},additionalProperties:true,required:true,description:'参数见技能'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,r)=>[{type:'text',text:JSON.stringify(r)}]},
    async execute({op,args},exec){
      const session=exec.agent.session
      if(!general(ctx,session))throw Error('请在通用对话中操作 memoQ')
      await ctx.yeeheWorkbench.requireKey()
      if(!Object.hasOwn(operations,op)||!args||typeof args!=='object'||Array.isArray(args)||Object.keys(args).some(k=>!operations[op].includes(k)))throw Error('未知 memoQ 操作或参数')
      const call=(op,args,account)=>worker.call({op,args,account,sessionId:session.id})
      if(!['bindProject','bindResources','changeDeadline'].includes(op))return call(op,args)
      if(op==='changeDeadline'&&ctx.sandboxPolicy.resolve({session}).mode==='read-only')throw Error('当前对话处于只读模式')
      if(op==='bindProject'){
        const {account,project}=await call('projectPlan',args)
        if(!await approve(ctx,exec,'将此对话绑定到「'+project.name+'」？\n账号：'+account+'\n项目 ID：'+project.id))return {cancelled:true}
        return call(op,{project},account)
      }
      if(op==='bindResources'){
        const plan=await call('resourcePlan',args)
        const list=k=>plan.selected[k].map(v=>v.name).join('、')||'未选择'
        if(!await approve(ctx,exec,'保存「'+plan.project.name+'」'+plan.source+' → '+plan.target+' 的资源选择？\n术语库：'+list('tb')+'\n记忆库：'+list('tm')))return {cancelled:true}
        return call(op,plan,plan.account)
      }
      const {account,plan}=await call('deadlinePlan',args)
      const role={translator:'翻译',reviewer1:'一审',reviewer2:'二审'}[plan.role]
      const lines=plan.items.map(i=>i.name+'（'+(i.user||'负责人名称未知')+'，原交期 '+(i.before||'未设置')+'，文档 '+i.id+'）')
      if(!await approve(ctx,exec,'修改「'+plan.project.name+'」以下 '+lines.length+' 份文档的'+role+'交期为 '+plan.deadline+'？\n'+lines.join('\n')))return {cancelled:true}
      exec.signal?.throwIfAborted()
      return call(op,{plan},account)
    }}),{when:({agent})=>general(ctx,agent?.session)})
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
