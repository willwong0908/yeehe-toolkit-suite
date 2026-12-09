import assert from 'node:assert/strict'
import {mkdtempSync, rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import {Worker} from 'node:worker_threads'
import {projectAction,requireProject,getProject,beginRemoval,endRemoval,saveExecutionModel,resolveReviewRuleProject} from './projects.mjs'
import {validateExecutionSelection} from './execution-model.mjs'

test('session, report, group and resource ownership survive reopen', () => {
  const previous = process.env.DSH_HOME
  const isolated = mkdtempSync(join(tmpdir(),'yeehe-workbench-test-'))
  process.env.DSH_HOME = isolated
  try {
    const bind = (module,sessionId,extra={}) => projectAction('bind',{sessionId,module,name:'项目',...extra},isolated)
    const a = bind('translate','t1'), b = bind('translate','t2'), review = bind('review','r1')
    assert.notEqual(a.sessionId,b.sessionId)
    assert.throws(()=>requireProject(a.sessionId,'review'))
    assert.throws(()=>bind('review','t1'))
    projectAction('resources',{...a,resources:{style:'口语化',tb:'PT术语'}})
    projectAction('resources',{...a,resources:{tm:'对白 TM'}})
    assert.deepEqual(getProject('t1').resources,{style:'口语化',tb:'PT术语',tm:'对白 TM'})
    assert.deepEqual(getProject('t2').resources,{})
    assert.throws(()=>projectAction('resources',{...a,resources:{secretKey:'invalid'}}))
    projectAction('record',{...review,id:'report-1',title:'任务报告',report:true})
    assert.equal(projectAction('tasks',review)[0].id,'report-1')
    assert.deepEqual(projectAction('tasks',b),[])
    assert.throws(()=>projectAction('tasks',{sessionId:'r1',module:'feishu'}))
    const group = bind('feishu','group-session',{name:'测试群',groupId:'a-group'})
    assert.equal(bind('feishu','competing-session',{name:'测试群',groupId:'a-group'}).sessionId,group.sessionId)
    assert.equal(getProject('competing-session'),null)
    assert.equal(requireProject('group-session','feishu').groupId,'a-group')
    beginRemoval(review.sessionId,'review')
    assert.throws(()=>requireProject(review.sessionId,'review'),/正在删除/)
    assert.throws(()=>projectAction('record',{...review,id:'late',title:'迟到的结果'}),/正在删除/)
    endRemoval(review.sessionId,false)
    assert.equal(projectAction('tasks',review).length,1)
    beginRemoval(review.sessionId,'review')
    endRemoval(review.sessionId,true)
    assert.equal(getProject(review.sessionId),null)
    assert.deepEqual(getProject('t1').resources,{style:'口语化',tb:'PT术语',tm:'对白 TM'})
  } finally {
    if (previous === undefined) delete process.env.DSH_HOME
    else process.env.DSH_HOME=previous
    rmSync(isolated,{recursive:true,force:true})
  }
})

test('explicitly sharing a folder keeps sessions, reports and settings separate',async t=>{
  const previous=process.env.DSH_HOME
  const dir=mkdtempSync(join(tmpdir(),'yeehe-shared-project-'))
  process.env.DSH_HOME=dir
  t.after(()=>{
    if(previous===undefined)delete process.env.DSH_HOME;else process.env.DSH_HOME=previous
    rmSync(dir,{recursive:true,force:true})
  })
  const bind=(module,sessionId)=>projectAction('bind',{module,sessionId,name:'PT'},dir)
  const first=bind('translate','first')
  assert.deepEqual(projectAction('list',{}).map(p=>p.sessionId),['first'])
  assert.equal(bind('review','review').name,'PT')
  // Two desktop windows may submit the same folder at once.
  const code=`
    import {workerData,parentPort} from 'node:worker_threads'
    const {projectAction}=await import(workerData.file)
    const project=projectAction('bind',{module:'translate',sessionId:workerData.id,name:'PT'},workerData.dir)
    parentPort.postMessage(project)
  `
  const file=new URL('./projects.mjs',import.meta.url).href
  function fromWindow(id){
    const worker=new Worker(new URL('data:text/javascript,'+encodeURIComponent(code)),{workerData:{id,dir,file}})
    return new Promise((resolve,reject)=>{worker.once('message',resolve);worker.once('error',reject)})
  }
  const [a,b]=await Promise.all([fromWindow('second'),fromWindow('third')])
  assert.deepEqual(new Set([a.name,b.name]),new Set(['PT（2）','PT（3）']))
  assert.equal(first.cwd,a.cwd)
  assert.equal(getProject('review').cwd,b.cwd)
  assert.equal(bind('translate',a.sessionId).name,a.name)
  assert.equal(getProject(first.sessionId).name,'PT')
  assert.equal(projectAction('list',{}).length,4)
  projectAction('resources',{...a,resources:{style:'简短对白'}})
  assert.equal(getProject(b.sessionId).resources.style,undefined)
  assert.equal(getProject('review').resources.style,undefined)
  projectAction('record',{...a,id:'report',title:'译文报告',report:true})
  projectAction('record',{...b,id:'report',title:'试译报告',report:true})
  assert.deepEqual(projectAction('tasks',a).map(t=>t.title),['译文报告'])
  assert.deepEqual(projectAction('tasks',b).map(t=>t.title),['试译报告'])
  assert.deepEqual(projectAction('tasks',{module:'review',sessionId:'review'}),[])
})

test('specialist reasoning preferences preserve explicit efforts, provider defaults, and per-plugin ownership',async t=>{
  const directory=mkdtempSync(join(tmpdir(),'yeehe-specialist-effort-'))
  const previous=process.env.DSH_HOME
  process.env.DSH_HOME=directory
  t.after(()=>{
    if(previous===undefined)delete process.env.DSH_HOME
    else process.env.DSH_HOME=previous
    rmSync(directory,{recursive:true,force:true})
  })
  const bind=(sessionId,module)=>projectAction('bind',{sessionId,module,name:sessionId},directory)
  const reader=bind('review','review'),writer=bind('translation','translate')
  const route={provider:'qa',model:'specialist'}
  const llm={async resolveCallConfig(selected){
    if(selected.reasoningEffort!==undefined && !['off','high'].includes(selected.reasoningEffort))throw Error('unsupported effort')
    return {...selected,reasoningEffort:selected.reasoningEffort??'high',maxTokens:8000}
  }}
  const set=async(project,selection)=>saveExecutionModel(project.sessionId,project.module,await validateExecutionSelection(llm,selection))
  await set(writer,route)
  assert.deepEqual(getProject('translation').resources.executionModel,route)
  await set(reader,{...route,reasoningEffort:'off'})
  assert.deepEqual(bind('second-review','review').resources.executionModel,{...route,reasoningEffort:'off'})
  await assert.rejects(set(reader,{...route,reasoningEffort:'max'}),/unsupported effort/)
  assert.equal(getProject('review').resources.executionModel.reasoningEffort,'off')
  await set(reader,null)
  assert.equal(bind('next-review','review').resources.executionModel,null)
  assert.equal(getProject('second-review').resources.executionModel.reasoningEffort,'off')
  assert.deepEqual(getProject('translation').resources.executionModel,route)
})

test('review chats share a stable rule owner only with explicitly linked chats',async t=>{
  const previous=process.env.DSH_HOME
  const dir=mkdtempSync(join(tmpdir(),'yeehe-review-chats-'))
  process.env.DSH_HOME=dir
  t.after(()=>{
    if(previous===undefined)delete process.env.DSH_HOME;else process.env.DSH_HOME=previous
    rmSync(dir,{recursive:true,force:true})
  })
  const a='account-a', b='account-b', module='review'
  const bind=(sessionId,name,account)=>projectAction('bind',{module,sessionId,name},dir,account)
  const child=(sessionId,parentSessionId,account,cwd=dir)=>projectAction('bindReviewChat',{module,sessionId,parentSessionId},cwd,account)
  const root=bind('root','游戏',a), other=bind('other','游戏',a), foreign=bind('foreign','游戏',b)
  assert.equal(root.reviewOwnerId,root.sessionId)
  assert.equal(other.reviewOwnerId,other.sessionId)
  assert.equal(other.name,'游戏（2）')
  assert.equal(foreign.name,'游戏')
  const chat=child('chat',root.sessionId,a)
  const second=child('second',chat.sessionId,a)
  assert.equal(chat.name,'对话 2')
  assert.equal(second.name,'对话 3')
  assert.equal(child('chat',root.sessionId,a).sessionId,'chat')
  assert.throws(()=>child('chat',other.sessionId,a),/绑定/)
  assert.throws(()=>child('wrong-dir',root.sessionId,a,join(dir,'other')),/目录/)
  assert.throws(()=>child('wrong-account',root.sessionId,b))
  assert.throws(()=>child('root',root.sessionId,a))
  assert.equal(projectAction('get',{sessionId:'chat',reviewAccountId:a},undefined,b),null)
  assert.deepEqual(projectAction('list',{},undefined,b).map(p=>p.sessionId),['foreign'])
  assert.throws(()=>projectAction('resources',{...chat,resources:{reviewOwnerId:'foreign'}},undefined,a),/无效/)
  projectAction('record',{...chat,id:'same',title:'当前对话报告',report:true},undefined,a)
  assert.deepEqual(projectAction('tasks',second,undefined,a),[])
  assert.throws(()=>projectAction('tasks',chat,undefined,b))
  assert.equal(resolveReviewRuleProject('general','游戏',a).sessionId,root.sessionId)
  assert.equal(resolveReviewRuleProject('general','游戏',b).sessionId,foreign.sessionId)
  assert.equal(resolveReviewRuleProject('second',undefined,a).reviewOwnerId,root.sessionId)
  assert.equal(resolveReviewRuleProject('chat','游戏（2）',a).sessionId,other.sessionId)
  assert.equal(requireProject('chat','review',a).reviewOwnerId,root.sessionId)
  assert.throws(()=>resolveReviewRuleProject('chat','游戏',b))
  assert.throws(()=>resolveReviewRuleProject('general','游戏',null))
  projectAction('rename',{...root,name:'重命名项目'},undefined,a)
  projectAction('rename',{...other,name:'重命名项目'},undefined,a)
  assert.throws(()=>resolveReviewRuleProject('general','重命名项目',a),/多个同名/)
  assert.equal(resolveReviewRuleProject('chat','重命名项目',a).sessionId,chat.sessionId)
  assert.throws(()=>beginRemoval('root','review',a),/其他对话/)
  assert.throws(()=>beginRemoval('chat','review',b))
  beginRemoval('chat','review',a)
  assert.throws(()=>child('late','chat',a),/正在删除/)
  endRemoval('chat',true)
  assert.equal(getProject('second').reviewOwnerId,'root')
  beginRemoval('second','review',a)
  endRemoval('second',true)
  beginRemoval('root','review',a)
  assert.throws(()=>child('late','root',a),/正在删除/)
  endRemoval('root',true)
  assert.equal(getProject('root'),null)
  assert.equal(getProject('other').reviewOwnerId,'other')

  // Old bindings have no account record. Reading from either account must not
  // claim the project or expose the other account's private conversations.
  const legacy=bind('legacy','旧项目')
  assert.equal(legacy.reviewOwnerId,'legacy')
  assert.equal(legacy.reviewAccountId,null)
  assert.equal(resolveReviewRuleProject('legacy',undefined,a).reviewAccountId,a)
  assert.equal(resolveReviewRuleProject('legacy',undefined,b).reviewAccountId,b)
  assert.equal(getProject('legacy').reviewAccountId,null)
  const own=child('own','legacy',a)
  assert.equal(own.reviewAccountId,a)
  assert.equal(projectAction('get',own,undefined,b),null)
})
