import test from 'node:test'
import assert from 'node:assert/strict'
import {DatabaseSync} from 'node:sqlite'
import {learnChatStyle} from './chat-learning.mjs'
import {editGuide,effectiveStyle} from './model.mjs'
import {addLearnedStyles,claimStyleJob,finishStyleCompaction,queueStyleCompaction,styleSchema} from './style-jobs.mjs'
import {compactStyle,compactionDue,expandStyleGroup,guideSize,styleInventory} from './style-compaction.mjs'

const manual='对白保留角色语气。\n例外：角色 Mira 保留正式敬称。'
const rule=i=>({id:'chat/'+i,pattern:'conversation',source:'用户对话',quote:'这个项目以后都用这条偏好 '+i,
  text:'角色 '+Math.floor(i/2)+(i%2?' 的对白使用敬称。':' 对话需要用敬称。')})
const guide=(n=48)=>({text:manual,autoOptimize:true,dismissedLearningIds:[],learned:Array.from({length:n},(_,i)=>rule(i))})
const proposals=Array.from({length:16},(_,i)=>({ids:['chat/'+(i*2),'chat/'+(i*2+1)],text:'角色 '+i+' 的对白用敬称。'}))
const accept=(system,input)=>'rules' in input?{groups:proposals}:{accepted:input.groups.map(g=>g.index)}

test('verified merges leave headroom and raw evidence; restored or withdrawn groups respect user decisions',async()=>{
  const initial=guide(),next=await compactStyle(initial,accept)
  assert.equal(guideSize(next).rules,32)
  assert.equal(next.text,manual)
  assert.equal(next.compactionBaseline,null)
  assert.equal(compactionDue(next),false)
  const merged=next.learned[0]
  assert.deepEqual(merged.members,initial.learned.slice(0,2))
  assert.ok(!effectiveStyle(next).includes(merged.members[0].quote))
  assert.ok(!JSON.stringify(styleInventory(next)).includes(merged.members[0].quote))
  const restored=expandStyleGroup(next,merged.id)
  assert.equal(restored.learned.length,33)
  assert.deepEqual(restored.learned.slice(0,2),merged.members)
  const edited=editGuide({guide:next},{text:effectiveStyle(next).replace(merged.text,'这句由我手写。')}).guide
  assert.ok(edited.text.includes('这句由我手写。'))
  assert.ok(merged.members.every(r=>edited.dismissedLearningIds.includes(r.id)))
  assert.equal(compactionDue({...next,learned:[...next.learned,...guide(15).learned.map(r=>({...r,id:r.id+'new'}))]}),false)
  assert.equal(compactionDue({...next,learned:[...next.learned,...guide(16).learned.map(r=>({...r,id:r.id+'new'}))]}),true)
})

test('independent verification, direction boundaries and growth after an incomplete pass',async()=>{
  const initial=guide()
  initial.learned[0].direction=['zh','en'];initial.learned[1].direction=['zh','ja']
  const next=await compactStyle(initial,(system,input)=>{
    if(input.rules)return {groups:[...proposals,{ids:['imaginary','chat/9'],text:'错误'}]}
    assert.equal(input.groups.length,15)
    return {accepted:[0]}
  })
  assert.equal(next.learned.length,47)
  assert.ok(next.learned.some(r=>r.id==='chat/0'))
  assert.ok(next.learned.some(r=>r.id==='chat/1'))
  const more=n=>({...next,learned:[...next.learned,...Array.from({length:n},(_,i)=>rule(50+i))]})
  assert.equal(compactionDue(more(1)),false)
  assert.equal(compactionDue(more(15)),false)
  assert.equal(compactionDue(more(16)),true)
  const none=await compactStyle(initial,()=>({groups:[]}))
  assert.deepEqual(none.learned,initial.learned)
  assert.equal(await compactStyle(none,()=>assert.fail('already considered')),none)
  const long=guide(4);long.text+='甲'.repeat(8000)
  assert.ok(compactionDue(long))
  assert.equal(compactionDue({...long,learned:[]}),false)
  assert.equal(compactionDue({...initial,autoOptimize:false}),false)
})

test('chat and confirmed TM changes reuse scoped preferences, including after compression, and accept new ones past 30',async()=>{
  const quote='这个项目以后在角色对白里使用敬称。'
  const next=await compactStyle(guide(),accept),ruleId=next.learned[0].id
  const input={quote,scope:'角色 0',text:'对白应称呼对方为您。',reuseId:ruleId}
  assert.equal(learnChatStyle(next,input,quote),next)
  assert.equal(learnChatStyle(next,{...input,reuseId:'manual/0'},quote),next)
  assert.throws(()=>learnChatStyle(next,{...input,reuseId:'unknown'},quote))
  const evidence=['a','b'].map(id=>({id,source:id,direction:['zh','en']}))
  const proposal={scope:'角色 0',text:input.text,evidenceIds:['a','b'],reuseId:ruleId}
  assert.equal(addLearnedStyles(next,evidence,[proposal]),false)
  const many=guide(30)
  assert.equal(learnChatStyle(many,{...input,reuseId:undefined},quote).learned.length,31)
  assert.equal(addLearnedStyles(many,evidence,[{...proposal,reuseId:undefined}]),true)
  assert.equal(many.learned.length,31)
})

test('length alone triggers concise rewrites while retaining every original, and manual reductions re-arm the high mark',async()=>{
  const initial=guide(15)
  initial.learned=initial.learned.map((r,i)=>{
    const body='英语角色 '+i+' 对白用敬称，发怒时除外。'
    return {...r,text:body.repeat(30)}
  })
  assert.ok(guideSize(initial).chars>=8000)
  const next=await compactStyle(initial,(system,input)=>input.rules?
    {groups:input.rules.map((r,i)=>({ids:[r.id],text:'英语角色 '+i+' 对白用敬称，发怒时除外。'}))}:
    {accepted:input.groups.map(g=>g.index)})
  assert.equal(next.learned.length,15)
  assert.ok(guideSize(next).chars<=5500)
  assert.equal(next.learned[0].members[0].text,initial.learned[0].text)
  assert.equal(next.compactionBaseline,null)
  const afterFailedPass=await compactStyle(guide(50),()=>({groups:[]}))
  const reduced=editGuide({guide:afterFailedPass},{text:[manual,...afterFailedPass.learned.slice(0,32).map(r=>r.text)].join('\n')}).guide
  assert.equal(reduced.compactionBaseline,null)
  assert.ok(compactionDue({...reduced,learned:[...reduced.learned,...Array.from({length:16},(_,i)=>rule(60+i))]}))
})

test('SQLite worker keeps one project job; stale proposals cannot overwrite a manual change or a disabled guide',async()=>{
  const db=new DatabaseSync(':memory:')
  try{
    styleSchema(db)
    db.exec('CREATE TABLE previews(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
    const initial=guide(), next=await compactStyle(initial,accept)
    const set=(id,g)=>db.prepare('INSERT OR REPLACE INTO previews VALUES(?,?)').run(id,JSON.stringify({state:{guide:g},revision:7}))
    const get=id=>JSON.parse(db.prepare('SELECT data FROM previews WHERE id=?').get(id).data)
    set('A',initial);set('B',initial)
    queueStyleCompaction(db,'A',initial,0);queueStyleCompaction(db,'A',initial,1)
    assert.equal(db.prepare('SELECT COUNT(*) AS n FROM style_jobs').get().n,1)
    const job=claimStyleJob(db,1)
    assert.equal(job.task,'compact/guide')
    set('A',{...initial,text:'用户刚刚修改。'})
    assert.equal(finishStyleCompaction(db,job,initial,next),false)
    assert.equal(get('A').state.guide.text,'用户刚刚修改。')
    const retry=claimStyleJob(db,Date.now()+20*60_000)
    const fresh=get('A').state.guide
    assert.equal(finishStyleCompaction(db,retry,fresh,await compactStyle(fresh,accept)),true)
    assert.equal(get('A').state.guide.learned.length,32)
    assert.equal(get('B').state.guide.learned.length,48)
    queueStyleCompaction(db,'A',get('A').state.guide)
    queueStyleCompaction(db,'B',{...initial,autoOptimize:false})
    assert.equal(db.prepare('SELECT COUNT(*) AS n FROM style_jobs').get().n,0)
  }finally{db.close()}
})
