import assert from 'node:assert/strict'
import test from 'node:test'
import {join} from 'node:path'
import {pathToFileURL} from 'node:url'
import {sessionFileHistory} from './attachments.mjs'

const filesOf=(_id,msg)=>msg.content.flatMap(b=>b.type==='file'?[b.attachment]:[])
const user=(seq,files=[])=>({type:'user/message',seq,time:seq+100,
  data:{id:'message-'+seq,role:'user',source:{kind:'user'},content:files.map(name=>({type:'file',attachment:{name,attachmentId:name}}))}})
function checkpoint(seq,shadowed){
  const id='checkpoint-'+seq, refs=[seq-2,seq-1,...shadowed]
  return [{type:'compaction/start',seq:seq-2,data:{compactionId:id}},
          {type:'compaction/summary',seq:seq-1,data:{compactionId:id,shadowedSeqs:shadowed}},
          {type:'user/message',seq,time:seq+100,data:{source:{kind:'compact-checkpoint',compactionId:id}},
           sourceEventSeqs:refs,surfaceOp:{op:'replace',startSeq:shadowed[0],endSeq:shadowed.at(-1)}}]
}
function restore(events,nodes){
  const bySeq=new Map(events.map(e=>[e.seq,e]))
  return {id:'project',surface:{nodes,contentGeneration:0},eventAt:seq=>bySeq.get(seq),
    deriveEventMessage:event=>event.data, bySeq}
}
test('latest user file group survives native nested checkpoints and process restart',()=>{
  const events=[user(0,['old.xls']),user(1,['a.po','b.po']),...checkpoint(4,[0,1]),
                user(5),...checkpoint(8,[4,5]),user(9)]
  const expected=['a.po','b.po']
  const session=restore(events,[8,9])
  const read=sessionFileHistory(filesOf)
  for(const state of [read(session),sessionFileHistory(filesOf)(restore(events,[8,9]))]){
    assert.equal(state.last.id,'message-9')
    assert.deepEqual(state.fileTurn.files.map(f=>f.name),expected)
  }
  session.bySeq.set(10,user(10,['new.txt']))
  session.surface.nodes.push(10)
  assert.deepEqual(read(session).fileTurn.files.map(f=>f.name),['new.txt'])
  session.surface={nodes:[0,9],contentGeneration:1}
  assert.deepEqual(read(session).fileTurn.files.map(f=>f.name),['old.xls'])
  session.surface={nodes:[],contentGeneration:2}
  assert.equal(read(session).fileTurn,undefined)
})
test('ordinary replacements, tampered ancestry, project removal, and reload do not expose discarded files',()=>{
  const upload=user(0,['private.docx'])
  const events=[upload,...checkpoint(3,[0]),user(4)]
  const read=sessionFileHistory(filesOf)
  const session=restore(events,[3,4])
  assert.equal(read(session).fileTurn.files[0].name,'private.docx')
  assert.equal(read(session,undefined,{seq:5,time:200}).fileTurn,undefined)
  const restart=restore(events,[3,4])
  assert.equal(sessionFileHistory(filesOf)(restart,undefined,{seq:null,time:102}).fileTurn,undefined)
  session.surface={nodes:[4],contentGeneration:1}
  assert.equal(read(session).fileTurn,undefined)
  const shadowed=restore(events,[3,4])
  shadowed.bySeq.set(2,{type:'compaction/summary',seq:2,data:{compactionId:'other',shadowedSeqs:[0]}})
  assert.equal(read(shadowed).fileTurn,undefined)
  const next=user(5,['fresh.docx'])
  restart.bySeq.set(5,next);restart.surface.nodes.push(5)
  assert.equal(read(restart,undefined,{seq:5,time:200}).fileTurn.files[0].name,'fresh.docx')
})
test('native event projections are respected and auxiliary sources cannot introduce files',()=>{
  const projected=restore([user(0,['old.docx']),...checkpoint(3,[0]),user(4)], [3,4])
  projected.deriveEventMessage=e=>e.seq===0?{...e.data,content:[]}:e.data
  assert.equal(sessionFileHistory(filesOf)(projected).fileTurn,undefined)
  const userMessage=user(1,['chat.pdf']).data
  assert.equal(sessionFileHistory(filesOf)(undefined,[userMessage]).fileTurn.files[0].name,'chat.pdf')
  assert.equal(sessionFileHistory(filesOf)(undefined,[userMessage],{seq:4,time:200}).fileTurn,undefined)
})

// Run against the actual desktop packages with Electron in Node mode.
const nativeModules=process.env.YEEHE_DSH_QA_MODULES
test('desktop Session restores file ancestry after actual compaction and a subsequent replacement',
  {skip:!nativeModules},async()=>{
    const load=name=>import(pathToFileURL(join(nativeModules,'@deepseek-ai',name,'lib/index.js')))
    const {Session}=await load('dsh-session')
    const {BasicCompactionEngine}=await load('dsh-compaction-basic')
    const session=Session.create('attachment-regression')
    const read=sessionFileHistory(filesOf)
    session.append('turn/start',{turn:1})
    const upload=session.append('user/message',user(1,['attached.docx']).data,{surfaceOp:'append'})
    session.append('user/message',user(2).data,{surfaceOp:'append'})
    const engine=Object.create(BasicCompactionEngine.prototype)
    engine.regionDependencies=()=>({
      meter:{measure:s=>({nodes:s.surface.nodes.map(seq=>({seq,tokens:1000,heuristicTokens:1000}))}),estimateMessage:()=>20},
      summarize:async()=>({provider:'fixture',model:'fixture',summary:[{type:'text',text:'Finished.'}]}),
      recover:()=>false,
    })
    await engine.compactRegion(upload.seq,upload.seq,{session})
    assert.equal(read(session).fileTurn.files[0].name,'attached.docx')
    const checkpoint=session.surface.nodes[0]
    await engine.compactRegion(checkpoint,session.surface.nodes[1],{session})
    const events=Array.from({length:session.seq},(_,i)=>session.eventAt(i))
    const restored=Session.create('attachment-regression',events)
    assert.equal(read(restored).fileTurn.files[0].name,'attached.docx')
    const head=restored.surface.nodes[0]
    restored.append('user/message',user(restored.seq).data,{surfaceOp:{op:'replace',startSeq:head,endSeq:head},sourceEventSeqs:[head]})
    assert.equal(read(restored).fileTurn,undefined)
  })
