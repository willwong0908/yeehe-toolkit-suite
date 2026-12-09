import assert from 'node:assert/strict'
import {mkdtemp, rm, writeFile} from 'node:fs/promises'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import * as projects from '../dsh/workbench/projects.mjs'

// Use the desktop's public tool interfaces. Only the DSH host and the model transport
// are fixtures. The registry, Python workers, frozen prompts and reports run locally.
const hook=registerHooks({resolve(name,context,next) {
  const modules={
    '@deepseek-ai/dsh-tools':'export const defineTool=x=>x',
    '@deepseek-ai/dsh-skill':'export const BUNDLED_SKILL_RANK=0',
  }
  return name in modules ? {url:'data:text/javascript,'+modules[name],shortCircuit:true} : next(name,context)
}})
const {apply:installReview}=await import('../dsh/review/index.mjs')
const {installReviewChatLearning}=await import('../dsh/workbench/review-chat-learning.mjs')
hook.deregister()

const account='account-fixture'
const route={provider:'offline',model:'review-fixture'}
const source='Do not enable Quest for {user}'
const target='启用 Quest'
const expectedFindings=new Map([
  [source,{issue:'漏译否定词和 {user} 占位符',suggestion:'不要为 {user} 启用 Quest'}],
  ['Close Quest',{issue:'目标行实际遗漏了 Quest',suggestion:'关闭 Quest'}],
])
const quote='Project A 项目以后审校时，Quest 保留原文，不要报漏译。'
const exception='这次把 Quest 按任务名审校，中文必须译成“任务”。'

function desktop() {
  const tools=new Map(), services=new Map(), history=new Map(), requests=[]
  const disposals=[]
  const ctx={
    tools:{register:tool=>tools.set(tool.name,tool)},
    skills:{registerProvider(){}},systemPrompt:{section(){}},effect(){},inject(){},
    on(name,listener){if(name==='dispose')disposals.push(listener)},
    provide(name,value){services.set(name,value)},get:name=>services.get(name),
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    sessionQuery:{async observeSession(id){
      return {events:history.get(id)||[],inheritedEventCount:0,[Symbol.dispose](){}}
    }},
    llm:{resolveCallConfig:async selection=>selection},
    yeeheWorkbench:{
      getProject:projects.getProject,requireProject:(id,module)=>projects.requireProject(id,module,account),
      requireKey:async()=>account,projectModel:async()=>route,
      legacyRoute:async()=>({key:'offline-fixture',model:route.model,accountId:account}),
      registerCleaner:()=>()=>{},recordTask(){},shouldPauseForGatewayError:()=>false,
      async executionJson(_route,id,messages,purpose,_signal,batch){
        assert.equal(purpose,'yeehe-review')
        const [first,last]=batch.bounds
        const {items}=JSON.parse(messages[batch.index].content.slice(first,last))
        requests.push({id,system:messages.filter(m=>m.role==='system').map(m=>m.content).join('\n'),items})
        // A stipulated finding checks whether any downstream code suppresses unrelated
        // errors on the same row. This response does not evaluate model accuracy.
        return {items:items.map(row=>{
          const finding=expectedFindings.get(row.source)
          if(finding)return {id:row.id,has_issue:true,issue_type:'漏译',...finding}
          return {id:row.id,has_issue:false,issue_type:'',issue:'',suggestion:''}
        })}
      },
    },
  }
  installReview(ctx)
  installReviewChatLearning(ctx,{
    resolveProject:(id,name)=>projects.resolveReviewRuleProject(id,name,account),
    call:(...args)=>ctx.get('yeeheProjectRules').call(...args),
  })
  function invoke(id,name,args) {
    return tools.get(name).execute(args,{agent:{session:{id}},signal:new AbortController().signal})
  }
  function say(id,action,quote,wholeMessage=quote) {
    const events=history.get(id)||[]
    if(events.length)events.push({seq:events.length+1,type:'turn/end',data:{reason:{kind:'completed'}}})
    events.push({seq:events.length+1,type:'turn/start',data:{}})
    events.push({seq:events.length+1,type:'user/message',
      data:{role:'user',source:{kind:'user'},content:[{type:'text',text:wholeMessage}]}})
    history.set(id,events)
    return invoke(id,'yeehe_project_rule',{action,quote})
  }
  return {say,requests,close:()=>disposals.forEach(dispose=>dispose()),review:(id,op,args={})=>invoke(id,'yeehe_review_'+op,args)}
}

test('a chat rule is frozen at review start, shared only by its project, and reversible',async t=>{
  const dir=await mkdtemp(join(tmpdir(),'yeehe-review-rule-'))
  const env={DSH_HOME:dir,LOCALAPPDATA:dir,XDG_DATA_HOME:dir,YEEHE_DSH_RELEASE:'0'}
  const previous=Object.fromEntries(Object.keys(env).map(name=>[name,process.env[name]]))
  Object.assign(process.env,env)
  let host
  t.after(async()=>{
    host?.close()
    for(const [name,value] of Object.entries(previous)){
      if(value===undefined)delete process.env[name]
      else process.env[name]=value
    }
    await rm(dir,{recursive:true,force:true,maxRetries:5,retryDelay:100})
  })
  const bind=(sessionId,name)=>projects.projectAction('bind',{module:'review',sessionId,name},dir,account)
  const root=bind('owner','Project A').sessionId
  const child=projects.projectAction('bindReviewChat',{
    sessionId:'new-chat',module:'review',parentSessionId:root,
  },dir,account).sessionId
  const other=bind('same-folder','Project B').sessionId
  await writeFile(join(dir,'ui.csv'),['English,简体中文',source+','+target,'Open Quest,打开 Quest','Close Quest,关闭'].join('\n'))
  host=desktop()
  const {say,review,requests}=host

  async function start(id,requirements='') {
    const {files}=await review(id,'inspect',{files:['ui.csv']})
    const aid=files[0].attachmentId
    const plan=await review(id,'prepare',{attachments:[aid],sourceLanguage:'英语',
      mappings:[{attachment_id:aid,language:'简体中文',scope:'table',header_row:1,
        data_start_row:2,source_column_index:0,target_column_index:1}],requirements})
    return review(id,'start',{runId:plan.runId})
  }
  async function finish(id,run,expectedRule){
    const first=requests.length
    const result=await review(id,'next',{runId:run.runId})
    assert.equal(result.state,'finished')
    const packets=requests.slice(first).filter(p=>p.id===id)
    assert.ok(packets.length,'expected a fresh request at the execution model boundary')
    assert.deepEqual(packets.flatMap(p=>p.items.map(r=>[r.source,r.target])).sort(),
      [[source,target],['Open Quest','打开 Quest'],['Close Quest','关闭']].sort())
    const report=await review(id,'report',{taskId:run.tasks[0].task_id,kind:'issue'})
    assert.equal(report.filteredTotal,expectedFindings.size)
    assert.deepEqual(new Map(report.rows.map(row=>[row.source_text,row.issue])),
      new Map([...expectedFindings].map(([source,finding])=>[source,finding.issue])))
    const evidence=await review(id,'evidence',{
      taskId:run.tasks[0].task_id,resultId:report.rows[0].id,kind:'rules',query:saved.ruleId,
    })
    assert.deepEqual(evidence.records.map(rule=>rule.id),expectedRule?[saved.ruleId]:[])
    return packets.map(p=>p.system).join('\n')
  }

  await assert.rejects(()=>say(root,'save','这一行把 Quest 改成“任务”。'))
  assert.deepEqual((await review(root,'memory')).projectRules,[])
  await assert.rejects(()=>say('ordinary-chat','save','本项目以后 Quest 保留原文。'))
  const saved=await say(other,'save',quote)
  const duplicate=await say('ordinary-chat','save',quote)
  assert.equal(duplicate.ruleId,saved.ruleId)
  assert.equal(duplicate.changed,false)
  assert.equal(saved.state,'saved')
  assert.equal(saved.projectId,root)
  const active=(await review(child,'memory')).projectRules
  assert.deepEqual(active.map(rule=>rule.id),[saved.ruleId])
  assert.deepEqual((await review(other,'memory')).projectRules,[])
  const instruction=active[0].text

  const normal=await finish(child,await start(child),true)
  assert.ok(normal.includes(instruction))
  assert.match(normal,/明确要求优先[^。]*项目规范[^。]*历史反馈/)
  assert.match(normal,/否定/)
  assert.match(normal,/占位符|变量/)
  assert.ok(!normal.includes(exception))

  const once=await finish(child,await start(child,exception),true)
  assert.ok(once.includes(instruction))
  assert.ok(once.includes(exception))
  assert.match(once,/本次[^\n]*优先/)
  assert.equal((await review(child,'memory')).projectRules.some(rule=>rule.text.includes(exception)),false)

  const isolated=await finish(other,await start(other),false)
  assert.ok(!isolated.includes(instruction))
  const running=await start(root)
  const revoked=await say(child,'revoke','撤销项目规则 '+saved.ruleId)
  assert.equal(revoked.state,'revoked')
  assert.deepEqual((await review(root,'memory')).projectRules,[])
  const frozen=await finish(root,running,true)
  assert.ok(frozen.includes(instruction))
  assert.ok(!frozen.includes(exception))
  const after=await finish(root,await start(root),false)
  assert.ok(!after.includes(instruction))
  assert.ok(!after.includes(exception))
  await assert.rejects(()=>say('ordinary-chat','save',quote,quote+'仅用于按钮。'))
  assert.deepEqual((await review(root,'memory')).projectRules,[])
})
