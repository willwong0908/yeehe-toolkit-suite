import {test} from 'node:test'
import assert from 'node:assert/strict'
import {DatabaseSync} from 'node:sqlite'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {mkdtempSync,mkdirSync,rmSync,rmdirSync} from 'node:fs'
import {registerHooks} from 'node:module'
import {createState} from './model.mjs'
import {exportedDrafts,unambiguousDrafts,findStyleChanges} from './live-style.mjs'
import {DAY,CHAR_LIMIT,SAMPLE_LIMIT,sampleDrafts,styleSchema,queueDrafts,migrateStyleHistory,cancelStyleJobs,
  claimStyleJob,postponeStyleJob,saveObservation,takeEdits,finishLearning,addLearnedStyles} from './style-jobs.mjs'

const lib={id:'pt-tm',name:'PT'},direction=['zho-CN','eng']
const row=i=>({cell:'cell-'+i,file:'活动.xlsx',sheet:'页'+i%3,source:'赛季奖励说明'+i,target:'Season reward '+i,
  direction,before:[{id:lib.id,hits:[]}]})
const lookup=targets=>async({texts})=>({errors:[],rows:texts.map(source=>({
  source,tm:[{...lib,library:lib.name,hits:targets.has(source)?[{entry:77,exact:true,target:targets.get(source)}]:[]}]}))})
function open(file=':memory:'){const db=new DatabaseSync(file); styleSchema(db); return db}
const jobs=(db,s)=>db.prepare('SELECT * FROM style_jobs WHERE session=? ORDER BY due').all(s)

test('large projects use diverse bounded samples and exclude prefilled, failed, and ambiguous rows',()=>{
  function* large(){for(let i=0;i<20000;i++)yield {...row(i),source:'赛季文本'.repeat(25)+i,target:'translated text '.repeat(15)+i}}
  const rows=sampleDrafts(large())
  assert.ok(rows.length>=3&&rows.length<=SAMPLE_LIMIT)
  assert.equal(new Set(rows.map(r=>r.sheet)).size,3)
  assert.ok(rows.reduce((s,r)=>s+r.source.length+r.target.length,0)<=CHAR_LIMIT)
  const data=[2,3,4,5].map(excelRow=>({sheet:'UI',targetCol:27,excelRow,translation:'draft',
    evidence:{source:'原文'+excelRow,tm:[{hits:excelRow===5?[{exact:true},{exact:true}]:[]}]}}))
  const records=data.map(r=>({reference:{direction,tmIds:[lib.id],errors:r.excelRow===3?[{}]:[]}}))
  const drafts=[...exportedDrafts(data,records,()=>null,['UI!AA4'],{name:'a.xlsx',attachmentId:'a'})]
  assert.deepEqual(drafts.map(r=>r.source),['原文2'])
})

test('poll after restart, survive five weeks, then consume partial MTPE updates individually',async()=>{
  const dir=mkdtempSync(join(tmpdir(),'yeehe-style-')),file=join(dir,'db.sqlite')
  let db=open(file)
  try{
    const rows=[row(1),row(2),row(3),row(4)]
    queueDrafts(db,'project','turn',rows,0)
    queueDrafts(db,'project','turn',rows,50)
    assert.equal(jobs(db,'project').length,1)
    assert.equal(claimStyleJob(db,DAY-1),undefined)
    db.close();db=open(file)
    let now=DAY
    for(let i=0;i<7;i++){
      const job=claimStyleJob(db,now)
      assert.ok(job)
      assert.equal(claimStyleJob(db,now),undefined)
      const result=await findStyleChanges(rows,[lib],0,lookup(new Map()))
      saveObservation(db,job,rows,result,now)
      const queued=jobs(db,'project')[0]
      assert.equal(JSON.parse(queued.data).length,4)
      assert.ok(queued.due-now<=7*DAY);now=queued.due
    }
    assert.ok(now>=35*DAY)
    const j=claimStyleJob(db,now)
    const approved=new Map([[rows[0].source,'Season rewards'],[rows[1].source,rows[1].target]])
    const change=await findStyleChanges(rows,[lib],0,lookup(approved))
    assert.equal(change.evidence.length,1)
    saveObservation(db,j,rows,change,now)
    const waiting=jobs(db,'project')[0],left=JSON.parse(waiting.data)
    assert.deepEqual(left.map(r=>r.cell),[rows[2].cell,rows[3].cell])
    assert.equal(jobs(db,'project').length,1)
    const again=claimStyleJob(db,waiting.due)
    approved.set(rows[2].source,'Season bonuses')
    saveObservation(db,again,left,await findStyleChanges(left,[lib],0,lookup(approved)),waiting.due)
    const learning=claimStyleJob(db,waiting.due)
    assert.match(learning.task,/^learn\//)
    assert.equal(takeEdits(db,learning,['different']).length,0)
    const edits=takeEdits(db,learning,[lib.id])
    assert.equal(edits.length,2)
    assert.equal(finishLearning(db,learning,edits,()=>true,now),true)
    assert.equal(jobs(db,'project').length,1)
    assert.deepEqual(JSON.parse(jobs(db,'project')[0].data).map(r=>r.cell),[rows[3].cell])
    queueDrafts(db,'project','turn',rows,waiting.due+1)
    assert.equal(JSON.parse(jobs(db,'project')[0].data).length,1)
  }finally{db.close();rmSync(file,{force:true});rmdirSync(dir)}
})

test('expired leases, opt-out and new project cannot write one another’s pending result',()=>{
  const db=open(),rows=[row(10),row(11)]
  try{
    queueDrafts(db,'a','same',rows,0);queueDrafts(db,'b','same',rows,1)
    const stale=claimStyleJob(db,DAY)
    const fresh=claimStyleJob(db,DAY+9*60_000)
    assert.notEqual(stale.lease,fresh.lease)
    saveObservation(db,stale,rows,{evidence:[],completed:rows.map(r=>r.cell)},DAY)
    assert.equal(jobs(db,'a').length,1)
    postponeStyleJob(db,fresh,DAY,true)
    assert.ok(claimStyleJob(db,DAY+2).session==='b')
    cancelStyleJobs(db,'a')
    assert.equal(jobs(db,'a').length,0)
    assert.equal(jobs(db,'b').length,1)
  }finally{db.close()}
})

test('newer exports supersede pending and in-flight lookups, conflicting cells never teach a rule',async()=>{
  const db=open(),first=[row(1),row(2)],second={...first[0],target:'Revised draft'}
  try{
    queueDrafts(db,'a','old',first,0)
    const job=claimStyleJob(db,DAY)
    const results=await findStyleChanges(first,[lib],0,lookup(new Map(first.map(r=>[r.source,'Final '+r.source]))))
    queueDrafts(db,'a','new',[second],DAY+1)
    saveObservation(db,job,first,results,DAY+2)
    assert.deepEqual(db.prepare('SELECT source FROM style_edits').all().map(r=>r.source),[first[1].source])
    const next=claimStyleJob(db,DAY*2+1)
    saveObservation(db,next,[second],await findStyleChanges([second],[lib],0,lookup(new Map([[second.source,'Final '+second.source]]))),DAY*2+2)
    const learn=claimStyleJob(db,DAY*2+2),edits=takeEdits(db,learn,[lib.id])
    assert.equal(edits.find(e=>e.source===second.source).before,'Revised draft')
    queueDrafts(db,'a','newer',[{...second,target:'Third draft'}],DAY*2+3)
    assert.equal(finishLearning(db,learn,edits,()=>assert.fail('must not apply retired evidence')),false)
    assert.deepEqual(unambiguousDrafts([first[0]],[
      {source:first[0].source,translation:first[0].target,reference:{direction}},
      {source:first[0].source,translation:second.target,reference:{direction}}],()=>null),[])
  }finally{db.close()}
})

test('migrate legacy snapshots within one budget, keep existing exact TM baseline for comparison',async()=>{
  const db=open()
  try{
    db.exec('CREATE TABLE previews(id TEXT PRIMARY KEY,data TEXT)')
    const rows=Array.from({length:120},(_,i)=>row(i))
    for(const r of rows)r.before[0].hits=[[77,'Existing before export']]
    const doc={state:{guide:{autoOptimize:true}},liveHistory:rows}
    const data=JSON.stringify(doc)
    db.prepare('INSERT INTO previews VALUES(?,?)').run('old',data)
    migrateStyleHistory(db,'old',doc,data,0)
    assert.equal(doc.liveHistory,undefined)
    const stored=JSON.parse(jobs(db,'old')[0].data)
    assert.ok(stored.length<=SAMPLE_LIMIT&&stored.length>1)
    const same=new Map(stored.map(r=>[r.source,'Existing before export']))
    assert.deepEqual((await findStyleChanges(stored,[lib],0,lookup(same))).completed,[])
    assert.equal(jobs(db,'old')[0].due,DAY)
  }finally{db.close()}
})

test('rules need two distinct edits with the same language pair; manual withdrawal survives',()=>{
  const guide={text:'手写指南',learned:[],dismissedLearningIds:[]}
  const e1={id:'a',source:'一号',direction},e2={id:'b',source:'二号',direction}
  const rule={text:'动作标签使用动词开头',scope:'英语按钮',evidenceIds:['a','b']}
  assert.equal(addLearnedStyles(guide,[e1],[rule]),false)
  assert.equal(addLearnedStyles(guide,[e1,{...e2,direction:['zho-CN','por']}],[rule]),false)
  assert.equal(addLearnedStyles(guide,[e1,e2],[rule]),true)
  guide.dismissedLearningIds.push(guide.learned.pop().id)
  assert.equal(addLearnedStyles(guide,[e1,e2],[rule]),false)
  assert.equal(guide.text,'手写指南')
})

test('a multilingual export polls each exact language pair and only its observed libraries',async()=>{
  const frLib={id:'fr',name:'法语库'},other={id:'other',name:'另一英语库'}
  const en=row(1),fr={...row(2),direction:['zho-CN','fra'],before:[{id:'fr',hits:[]}]}
  const en2={...row(3),before:[{id:other.id,hits:[]}]}
  const calls=[]
  const result=await findStyleChanges([en,fr,en2],[lib,frLib,other],0,async({target,selected,texts})=>{
    calls.push([target,selected.tm.map(l=>l.id)])
    return {rows:texts.map(source=>({source,tm:[{id:selected.tm[0].id,library:selected.tm[0].name,hits:[{exact:true,entry:4,target:'Approved'}]}]})),errors:[]}
  })
  assert.deepEqual(calls,[['eng',[lib.id]],['fra',[frLib.id]],['eng',[other.id]]])
  assert.equal(result.evidence.length,3)
})

test('the registered background worker yields to foreground work, then applies confirmed edits to its own guide',async t=>{
  const hooks=registerHooks({resolve(specifier,context,next){
    if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
    return next(specifier,context)
  }})
  let apply
  try{({apply}=await import('./index.mjs'))}finally{hooks.deregister()}
  const root=mkdtempSync(join(tmpdir(),'yeehe-style-worker-')),dir=join(root,'yeehe-translation-preview')
  mkdirSync(dir)
  const file=join(dir,'preview.sqlite'),db=open(file),previous=process.env.DSH_HOME
  process.env.DSH_HOME=root
  let busy=true,tick,dispose,calls=0
  const project={module:'translate',cwd:root}
  t.mock.method(globalThis,'setInterval',fn=>{tick=fn;return {unref(){}}})
  try{
    const state=createState();state.guide.autoOptimize=true
    db.exec('CREATE TABLE previews(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
    db.prepare('INSERT INTO previews VALUES(?,?)').run('project',JSON.stringify({state,memoq:{tm:[lib],tb:[]},revision:2}))
    const rows=[row(1),row(2)]
    queueDrafts(db,'project','turn',rows,0)
    const watcher=claimStyleJob(db,DAY)
    const edits=await findStyleChanges(rows,[lib],0,lookup(new Map(rows.map(r=>[r.source,'Final '+r.source]))))
    saveObservation(db,watcher,rows,edits,DAY)
    apply({
      effect(fn,label){if(label==='翻译风格后台优化')dispose=fn()},
      on(){},provide(){},inject(){},tools:{register(){}},
      yeeheWorkbench:{getProject:()=>project,registerCleaner:()=>()=>{},isTaskRunning:()=>busy,
        projectModel:async()=>({model:'mock-project'}),executionJson:async(route,session,messages,purpose)=>{
          calls++;assert.equal(route.model,'mock-project');assert.equal(session,'project');assert.equal(purpose,'yeehe-translation-style')
          const examples=JSON.parse(messages[1].content).edits
          return {rules:[{text:'动词开头',scope:'英语按钮',evidenceIds:examples.map(r=>r.id)}]}
        }},
    })
    await tick();assert.equal(calls,0)
    busy=false;await tick();assert.equal(calls,1)
    const result=JSON.parse(db.prepare('SELECT data FROM previews WHERE id=?').get('project').data)
    assert.equal(result.state.guide.learned[0].text,'英语按钮：动词开头')
    assert.equal(result.revision,3)
    await tick();assert.equal(calls,1)
  }finally{
    dispose?.();db.close()
    if(previous===undefined)delete process.env.DSH_HOME;else process.env.DSH_HOME=previous
    rmSync(file,{force:true});rmdirSync(dir);rmdirSync(root)
  }
})

test('registered style worker resumes a due project, rejects a stale rewrite and preserves evidence on disk',async t=>{
  const hooks=registerHooks({resolve(specifier,context,next){
    if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
    return next(specifier,context)
  }})
  let apply
  try{({apply}=await import('./index.mjs'))}finally{hooks.deregister()}
  const root=mkdtempSync(join(tmpdir(),'yeehe-style-compact-')),dir=join(root,'yeehe-translation-preview')
  mkdirSync(dir)
  const file=join(dir,'preview.sqlite'),db=open(file),previous=process.env.DSH_HOME
  process.env.DSH_HOME=root
  const state=createState()
  state.guide.autoOptimize=true
  state.guide.learned=Array.from({length:48},(_,i)=>({id:'p'+i,source:'用户对话',quote:'原始依据'+i,
    text:'英语按钮'+Math.floor(i/2)+(i%2?'用动词开头。':'以动作词起句。')}))
  const groups=Array.from({length:16},(_,i)=>({ids:['p'+i*2,'p'+(i*2+1)],text:'英语按钮'+i+'以动词开头。'}))
  const project={module:'translate',cwd:root}
  let tick,dispose,status,busy=true,race=true,calls=0
  t.mock.method(globalThis,'setInterval',fn=>{tick=fn;return {unref(){}}})
  const get=()=>JSON.parse(db.prepare("SELECT data FROM previews WHERE id='project'").get().data)
  try{
    db.exec('CREATE TABLE previews(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
    db.prepare('INSERT INTO previews VALUES(?,?)').run('project',JSON.stringify({state,revision:2}))
    apply({
      effect(fn,label){if(label==='翻译风格后台优化')dispose=fn()},on(){},inject(){},tools:{register(){}},
      provide(name,service){if(name==='yeeheTranslationPreview')status=service.status},
      yeeheWorkbench:{getProject:()=>project,requireProject:()=>project,registerCleaner:()=>()=>{},isTaskRunning:()=>busy,
        projectModel:async()=>({model:'project-model'}),executionJson:async(route,id,messages)=>{
          calls++;assert.equal(id,'project');assert.equal(route.model,'project-model')
          const input=JSON.parse(messages[1].content)
          if(input.rules)return {groups}
          if(race){
            const fresh=get();fresh.state.guide.text='我刚写的风格。';fresh.revision++
            db.prepare("UPDATE previews SET data=? WHERE id='project'").run(JSON.stringify(fresh))
            race=false
          }
          return {accepted:input.groups.map(g=>g.index)}
        }},
    })
    status('project')
    await tick();assert.equal(calls,0)
    busy=false;await tick()
    assert.equal(calls,2);assert.equal(get().state.guide.learned.length,48)
    assert.equal(get().state.guide.text,'我刚写的风格。')
    db.prepare("UPDATE style_jobs SET due=0 WHERE session='project'").run()
    await tick();assert.equal(calls,4)
    const visible=status('project')
    assert.equal(visible.state.guide.learned.length,32)
    assert.equal(visible.state.guide.text,'我刚写的风格。')
    assert.equal(get().state.guide.learned[0].members[0].quote,'原始依据0')
    assert.ok(!visible.effectiveStyle.includes('原始依据'))
    await tick();assert.equal(calls,4)
  }finally{
    dispose?.();db.close()
    if(previous===undefined)delete process.env.DSH_HOME;else process.env.DSH_HOME=previous
    rmSync(file,{force:true});rmdirSync(dir);rmdirSync(root)
  }
})
