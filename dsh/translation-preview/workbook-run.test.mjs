import assert from 'node:assert/strict'
import test from 'node:test'
import {runWorkbook} from './workbook-run.mjs'

function sheet(name,n) {
  return {name,headers:['zh','en','pt-BR','context'],languages:['zho','eng','por-BR','context'],
    sourceColumns:[1],targetColumns:[2],pending:Array.from({length:n},(_,i)=>({
      excelRow:i+2,sourceCol:1,targetCol:2,source:'获得道具 '+i,context:{4:'任务'}
    }))}
}
function fixture(sheets,changes={}) {
  const events={scans:0,batches:[],lookups:[],exports:[]}
  const options={selected:{tm:[{languages:['zho-CN','eng']}],tb:[{languages:['zho-TW','zho-CN','eng']}]},
    languages:{sourceLanguages:['auto'],targetLanguages:['eng']},languageCode:v=>v,options:{},signal:new AbortController().signal,
    scan:()=>{events.scans++;return sheets},
    lookup:(rows,src,dst)=>{events.lookups.push([rows,src,dst]);return {batchId:String(events.lookups.length),errors:[]}},
    generate:batch=>{events.batches.push(batch);return {generationId:String(events.batches.length)}},
    deliver:(ids,coordinates)=>{events.exports.push(ids);return {file:'QA.xlsx',written:coordinates.length}},
    ...changes}
  return {events,run:()=>runWorkbook(options)}
}

test('cross-sheet selected language and reference direction take one batch and one save',async()=>{
  const {run,events}=fixture([sheet('功能文案',12),sheet('公告',5)])
  const receipt=await run()
  assert.equal(receipt.written,17)
  assert.equal(events.scans,1)
  assert.deepEqual(events.exports,[['1']])
  assert.equal(events.batches.length,1)
  assert.deepEqual(events.lookups[0].slice(1),['zho-CN','eng'])
  assert.equal(events.batches[0].rows[12].context,'context：任务')
  assert.equal(events.batches[0].rows[12].sheet,'公告')
  assert(!JSON.stringify(receipt).includes('获得道具'))
})
test('scope and unknown/ambiguous mapping are decided before any model request',async()=>{
  const duplicate={...sheet('UI',1),targetColumns:[2,3],languages:['zho','eng','eng']}
  const a=fixture([sheet('按钮',2),duplicate])
  assert.equal((await a.run()).state,'needs_mapping')
  assert.equal(a.events.batches.length+a.events.lookups.length,0)
  const b=fixture([sheet('UI',100)],{options:{firstRow:4,lastRow:7}})
  assert.equal((await b.run()).written,4)
  assert.deepEqual(b.events.batches[0].rows.map(r=>r.excelRow),[4,5,6,7])
})
test('large runs keep four batches in flight, share one scan and one output',async()=>{
  let busy=0,maxBusy=0,rows=0,calls=0
  const {run,events}=fixture([sheet('UI',12000)],{generate:async batch=>{
    assert(batch.rows.length<=32)
    maxBusy=Math.max(maxBusy,++busy)
    await new Promise(resolve=>setImmediate(resolve))
    rows+=batch.rows.length
    busy--
    return {generationId:String(++calls)}
  }})
  await run()
  assert.equal(maxBusy,4)
  assert.equal(calls,375)
  assert.equal(rows,12000)
  assert.equal(events.scans,1)
  assert.equal(events.exports.length,1)
})

test('out-of-order translations are exported once in workbook order',async()=>{
  const pending=[],saved=new Map()
  const {run,events}=fixture([sheet('UI',160)],{
    checkpoint:{plan(){},get:i=>saved.get(i),save:(i,id)=>saved.set(i,id)},
    generate:({rows})=>new Promise(resolve=>{
      const first=rows[0].excelRow
      pending.push(()=>resolve({generationId:String(first)}))
    })
  })
  const done=run()
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal(pending.length,4)
  pending[2]()
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal(pending.length,5)
  for(const i of [4,3,1,0]) pending[i]()
  assert.equal((await done).written,160)
  assert.deepEqual(events.exports,[['2','34','66','98','130']])
  assert.deepEqual([...saved.keys()],[2,4,3,1,0])
})
test('cancelled work does not export an incomplete workbook',async()=>{
  const controller=new AbortController()
  const f=fixture([sheet('UI',100)],{signal:controller.signal,
    generate:()=>{controller.abort();return {generationId:'skip'}}})
  await assert.rejects(f.run(),{name:'AbortError'})
  assert.equal(f.events.exports.length,0)
})

test('a failed lookup stops further model calls while already completed batches remain resumable',async()=>{
  const lookups=[],saved=new Map()
  let calls=0
  const f=fixture([sheet('UI',160)],{
    lookup:()=>new Promise((resolve,reject)=>lookups.push({resolve,reject})),
    generate:()=>({generationId:'translated-'+(++calls)}),
    checkpoint:{plan(){},get:i=>saved.get(i),save:(i,id)=>saved.set(i,id)}
  })
  const done=f.run(),tick=()=>new Promise(resolve=>setImmediate(resolve))
  await tick()
  assert.equal(lookups.length,4)
  lookups[0].resolve({batchId:'first'});await tick()
  assert.equal(lookups.length,5)
  lookups[1].reject(Error('lookup unavailable'));await tick()
  for (const item of lookups.slice(2)) item.resolve({batchId:'remaining'})
  await assert.rejects(done,/lookup unavailable/)
  assert.equal(calls,1)
  assert.deepEqual([...saved],[[0,'translated-1']])
  assert.equal(f.events.exports.length,0)
})

test('resume reuses only completed batches and exports all target coordinates at once',async()=>{
  const checkpoint={plan(){},get:i=>i===0?'stored-first-batch':undefined,save(){}}
  const scope=[]
  const {run,events}=fixture([sheet('任务文本',68)],{checkpoint,deliver:(ids,coordinates)=>{
    assert.equal(ids[0],'stored-first-batch')
    assert.equal(ids.length,3)
    scope.push(...coordinates)
    return {file:'all.xlsx',written:coordinates.length}
  }})
  assert.equal((await run()).written,68)
  assert.deepEqual(events.batches.map(b=>b.rows.length),[32,4])
  assert.deepEqual(scope.map(c=>c.excelRow),Array.from({length:68},(_,i)=>i+2))
})

test('partial batch preserves healthy workbook batches and withholds export until every cell is present',async()=>{
  const saved=new Map(),generated=[],lookups=[],exports=[]
  const state={restarting:false}
  const f=fixture([sheet('UI',65)],{
    checkpoint:{plan(){},get:i=>saved.get(i),hasDraft:i=>state.restarting&&i===1,save:(i,id)=>saved.set(i,id)},
    lookup:rows=>{lookups.push(rows.length);return {batchId:'evidence',errors:[]}},
    generate:(payload,batch)=>{
      generated.push(batch)
      return batch===2&&!state.restarting?{state:'incomplete',translated:13,remaining:19,reason:'settled'}:{generationId:'batch-'+batch}
    },
    deliver:(ids,coordinates)=>{exports.push(ids);return {written:coordinates.length,file:'result.xlsx'}}
  })
  const first=await f.run()
  assert.equal(first.state,'incomplete')
  assert.equal(first.translated,46)
  assert.equal(first.remaining,19)
  assert.equal(exports.length,0)
  assert.deepEqual([...saved.keys()].sort(),[0,2])
  state.restarting=true
  assert.equal((await f.run()).written,65)
  assert.deepEqual(generated,[1,2,3,2])
  assert.deepEqual(lookups,[32,32,1])
  assert.deepEqual(exports,[['batch-1','batch-2','batch-3']])
})
