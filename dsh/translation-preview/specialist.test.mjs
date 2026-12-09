import assert from 'node:assert/strict'
import test from 'node:test'
import {resolveGeneratedRow,translateBatch,workbookBatchId} from './specialist.mjs'
import {exportedDrafts,findStyleChanges} from './live-style.mjs'

test('Excel export uses specialist text and evidence; refuses missing or misaddressed receipts',async()=>{
  const input={source:'打开',sheet:'UI',excelRow:2,sourceCol:1,targetCol:2}
  const selection={provider:'custom',model:'writer'}
  const receipts=new Map()
  const options={selection,fileKey:'original',args:{sourceLanguage:'中文',targetLanguage:'英语',rows:[input]},
    guide:'UI 用 sentence case',userText:'只翻译首行',
    evidenceFor:()=>({evidence:{source:'打开',tb:[{hits:[{source:'打开',target:'Activate',forbidden:true,entry:309}]}],tm:[]}}),
    generate:async(route,messages)=>{
      assert.equal(route,selection)
      assert.match(messages[1].content,/只翻译首行/)
      assert.doesNotMatch(messages[0].content,/\bused\b|\bnote\b/)
      assert.deepEqual(JSON.parse(messages[1].content).rows[0].tb,[{source:'打开',target:'Activate',forbidden:true}])
      return {items:[{id:1,translation:'Open'}]}
    },save:(id,data)=>receipts.set(id,data)}
  const batch=await translateBatch(options)
  const receipt=receipts.get(batch.generationId)
  const row={...input,generationId:batch.generationId,generationRow:1,translation:'changed by coordinator'}
  assert.equal(resolveGeneratedRow(row,selection,receipt,'original').translation,'Open')
  assert.throws(()=>resolveGeneratedRow(input,selection,undefined,'original'))
  assert.throws(()=>resolveGeneratedRow(row,selection,receipt,'other file'))
  assert.throws(()=>resolveGeneratedRow({...row,targetCol:3},selection,receipt,'original'))
  assert.throws(()=>resolveGeneratedRow({...row,source:'关上'},selection,receipt,'original'))
  assert.equal(resolveGeneratedRow(input,null,undefined,'original'),input)
  await assert.rejects(translateBatch({...options,generate:async()=>({items:[]})}))
  assert.equal(receipts.size,1)
})

test('a compact batch receipt retains the exact TM baseline needed after MTPE',async()=>{
  const direction=['zho-CN','eng'], source='打开背包', tmIds=['selected-memory']
  const entry=17, before='Open inventory', draft='Open the inventory', final='Open your inventory'
  const input={sheet:'UI',source,excelRow:2,sourceCol:1,targetCol:2}
  const selection={provider:'example',model:'writer'}
  const group={hits:[{source,target:before,exact:true,entry},{source:'别的条目',target:'A fuzzy hit',exact:false}]}
  let receipt
  await translateBatch({selection,fileKey:'book',args:{sourceLanguage:direction[0],targetLanguage:direction[1],rows:[input]},
    evidenceFor:()=>({direction,tmIds,errors:[],evidence:{source,tb:[],tm:[group]}}),
    generate:async()=>({items:[{id:1,translation:draft}]}),save:(_,v)=>{receipt=v}})
  const record=receipt.rows[0], {evidence}=record.reference
  assert.deepEqual(evidence.tm[0].hits,[{entry,target:before,exact:true}])
  const samples=[...exportedDrafts([{...input,translation:draft,evidence}], [record],()=>undefined,[],
    {name:'输入.xlsx',attachmentId:'book'})]
  const lookup=async target=>({errors:[],rows:[{source,tm:[{id:tmIds[0],library:'TM',hits:[{entry,target,exact:true}]}]}]})
  const check=target=>findStyleChanges(samples,[{id:tmIds[0]}],0,()=>lookup(target))
  assert.equal((await check(before)).completed.length,0)
  assert.deepEqual((await check(draft)).completed,[samples[0].cell])
  const changed=await check(final)
  assert.deepEqual(changed.evidence.map(e=>[e.before,e.after]),[[draft,final]])
})

test('same-turn retries share work and its saved receipt; changes to provider, user turn or evidence require generation',async()=>{
  const receipts=new Map(),retry={turn:'t1',pending:new Map(),read:key=>receipts.get(key)}
  let calls=0,context='游戏内'
  const job={retry,fileKey:'file1',args:{sourceLanguage:'中文',targetLanguage:'英语',rows:[{source:'打开'}]},
    selection:{provider:'a',model:'writer'},guide:'自然',userText:'仅一行',
    evidenceFor:()=>({evidence:{source:'打开',tb:[],tm:[]},context}),
    generate:async()=>{calls++;await new Promise(resolve=>setImmediate(resolve));return {items:[{id:1,translation:'Open',used:[]}]}},
    save:(id,data)=>receipts.set(id,data)}
  const [first,concurrent]=await Promise.all([translateBatch(job),translateBatch(job)])
  assert.deepEqual(first,concurrent)
  assert.deepEqual(first,await translateBatch({...job,retry:{...retry,pending:new Map()}}))
  assert.equal(calls,1)
  assert.notEqual(first.generationId,(await translateBatch({...job,selection:{provider:'b',model:'writer'}})).generationId)
  assert.notEqual(first.generationId,(await translateBatch({...job,selection:{...job.selection,reasoningEffort:'high'}})).generationId)
  assert.notEqual(first.generationId,(await translateBatch({...job,retry:{...retry,turn:'t2'}})).generationId)
  context='帮助菜单'
  assert.notEqual(first.generationId,(await translateBatch(job)).generationId)
  assert.equal(calls,5)
})

test('a retry of the same logical batch reuses its idempotency key and accepts string ids', async () => {
  const receipts = new Map()
  const retry = {turn:'t1', pending:new Map(), read:key => receipts.get(key)}
  const keys = []
  let calls = 0
  const job = {retry, fileKey:'file1', args:{sourceLanguage:'中文', targetLanguage:'英语', rows:[{source:'打开'}]},
    selection:{provider:'a', model:'writer'},
    evidenceFor:() => ({evidence:{source:'打开', tb:[], tm:[]}}),
    generate:async (_route, _messages, meta) => {
      keys.push(meta.idempotencyKey)
      if (++calls === 1) throw Error('连接中断')
      return {items:[{id:'1', translation:'Open'}]}
    },
    save:(id, data) => receipts.set(id, data)}
  await assert.rejects(translateBatch(job), /连接中断/)
  const done = await translateBatch({...job, retry:{...retry, pending:new Map()}})
  assert.equal(keys[0], keys[1])
  assert.equal(keys[0], done.generationId)
  assert.equal(done.rows[0].translation, 'Open')
  assert.equal(calls, 2)
})

test('TM prompt keeps every exact hit and caps lower-scoring fuzzy hits', async () => {
  const previous = process.env.YEEHE_TM_PROMPT_FUZZY_CAP
  delete process.env.YEEHE_TM_PROMPT_FUZZY_CAP
  const fuzzy = Array.from({length:10}, (_, i) => ({source:'打开', target:'F'+i, exact:false, score:70 + i}))
  const exact = [{source:'打开', target:'Exact A', exact:true, score:100}, {source:'打开', target:'Exact B', exact:true, score:100}]
  let seen, receipt
  try {
    await translateBatch({selection:{provider:'a', model:'writer'}, fileKey:'book',
      args:{sourceLanguage:'中文', targetLanguage:'英语', rows:[{source:'打开'}]},
      evidenceFor:() => ({evidence:{tb:[], tm:[{hits:[...fuzzy, ...exact]}]}}),
      generate:async (_route, messages) => {
        seen = JSON.parse(messages[1].content).rows[0].tm
        return {items:[{id:1, translation:'Open'}]}
      },
      save:(_id, value) => {receipt = value}})
    assert.deepEqual(seen.filter(hit => hit.exact).map(hit => hit.target), ['Exact A', 'Exact B'])
    assert.deepEqual(seen.filter(hit => !hit.exact).map(hit => hit.target), ['F9', 'F8', 'F7'])
    assert.deepEqual(receipt.promptLimits, [{row:1, library:'tm', kept:5, omitted:7, cap:3}])
    process.env.YEEHE_TM_PROMPT_FUZZY_CAP = '1'
    let narrowed
    await translateBatch({selection:{provider:'a', model:'writer'}, fileKey:'book',
      args:{sourceLanguage:'中文', targetLanguage:'英语', rows:[{source:'打开'}]},
      evidenceFor:() => ({evidence:{tb:[], tm:[{hits:[...fuzzy, ...exact]}]}}),
      generate:async (_route, messages) => {
        narrowed = JSON.parse(messages[1].content).rows[0].tm
        return {items:[{id:1, translation:'Open'}]}
      },
      save:() => {}})
    assert.deepEqual(narrowed.filter(hit => !hit.exact).map(hit => hit.target), ['F9'])
    assert.equal(narrowed.filter(hit => hit.exact).length, 2)
  } finally {
    if (previous === undefined) delete process.env.YEEHE_TM_PROMPT_FUZZY_CAP
    else process.env.YEEHE_TM_PROMPT_FUZZY_CAP = previous
  }
})

function recoveryJob(n=6){
  const completed=new Map(),drafts=new Map()
  const rows=Array.from({length:n},(_,i)=>({source:'Text '+i,sheet:i%2?'story':'UI',excelRow:2+i,sourceCol:1,targetCol:3}))
  const retry={turn:'t1',workbookBatchId:workbookBatchId('run',1),pending:new Map(),read:id=>completed.get(id),
    readDraft:id=>structuredClone(drafts.get(id)),writeDraft:(id,value)=>drafts.set(id,structuredClone(value))}
  const options={selection:{provider:'test',model:'writer'},retry,fileKey:'book1',args:{rows,sourceLanguage:'zh',targetLanguage:'en'},
    evidenceFor:()=>({evidence:{tb:[],tm:[]}}),save:(id,value)=>{completed.set(id,value);drafts.delete(id)}}
  return {options,completed,drafts}
}
const packetIds=messages=>JSON.parse(messages[1].content).rows.map(r=>r.id)
const outputs=ids=>ids.map(id=>({id,translation:'translated-'+id}))

test('translation checkpoints complete items, preserves destination coordinates and bounds missing-only children',async()=>{
  const {options,completed,drafts}=recoveryJob()
  const calls=[]
  const receipt=await translateBatch({...options,generate:async (_,messages)=>{
    const ids=packetIds(messages)
    calls.push(ids)
    if(calls.length===1)return {partialReason:'truncated',items:[...outputs([4,1]),...outputs([5,5]),{id:2,translation:'\x01'},...outputs([99])]}
    const [draft]=drafts.values()
    assert.deepEqual(Object.keys(draft.translations).sort(),calls.length===2?['1','4']:['1','2','3','4'])
    return {items:outputs([...ids].reverse())}
  }})
  assert.deepEqual(calls,[[1,2,3,4,5,6],[2,3],[5,6]])
  const rows=completed.get(receipt.generationId).rows
  assert.deepEqual(rows.map(({sheet,excelRow,targetCol,translation})=>[sheet,excelRow,targetCol,translation]),
    options.args.rows.map((r,i)=>[r.sheet,r.excelRow,3,'translated-'+(i+1)]))
  assert.equal(drafts.size,0)
})

test('an unconfirmed native translation keeps valid rows but needs explicit resume before filling holes',async()=>{
  const {options,drafts}=recoveryJob()
  const calls=[]
  const run=(turn,explicitResume=false)=>translateBatch({...options,
    selection:{provider:'yeehe-auto',model:'auto'},
    retry:{...options.retry,turn,explicitResume},generate:async (_,messages)=>{
      const ids=packetIds(messages)
      calls.push(ids)
      return calls.length===1?{partialReason:'unconfirmed',items:outputs([1,4])}:{items:outputs(ids)}
    }})
  const partial=await run('t1')
  assert.equal(partial.reason,'unconfirmed')
  assert.equal(partial.translated,2)
  assert.deepEqual(Object.keys([...drafts.values()][0].translations),['1','4'])
  assert.deepEqual(await run('t1',true),partial)
  assert.deepEqual(await run('background'),partial)
  assert.deepEqual(calls,[[1,2,3,4,5,6]])
  assert.equal((await run('t2',true)).rows.length,6)
  assert.deepEqual(calls,[[1,2,3,4,5,6],[2,3,5,6]])
})

test('a settled partial translation is available after restart, and only explicit user resume spends on holes',async()=>{
  const {options,completed}=recoveryJob()
  const calls=[]
  const run=(turn,explicitResume=false)=>translateBatch({...options,selection:{provider:'yeehe-managed',model:'managed'},
    evidenceFor:turn==='t1'?options.evidenceFor:()=>assert.fail('saved references must be reused'),
    retry:{...options.retry,pending:new Map(),turn,explicitResume},generate:async (_,messages)=>{
      const ids=packetIds(messages)
      calls.push(ids)
      return calls.length===1?{partialReason:'settled',items:outputs([6,1,3])}:{items:outputs(ids)}
    }})
  const partial=await run('t1')
  assert.equal(partial.state,'incomplete')
  assert.equal(partial.remaining,3)
  assert.equal(completed.size,0)
  assert.deepEqual(await run('t1',true),partial)
  assert.deepEqual(await run('t2'),partial)
  const receipt=await run('t2',true)
  assert.equal(receipt.generationId,partial.resumeBatchId)
  assert.deepEqual(calls,[[1,2,3,4,5,6],[2,4,5]])
})

test('managed transport ambiguity preserves frozen packet and key; cancellation does not commit a late reply',async()=>{
  const {options,drafts,completed}=recoveryJob(3)
  const calls=[]
  const send=async(_,messages,meta)=>{
    calls.push([meta.idempotencyKey,messages])
    if(calls.length===1)throw Object.assign(Error('unknown receipt'),{code:'managed_model_pending'})
    return {items:outputs(packetIds(messages))}
  }
  await assert.rejects(translateBatch({...options,generate:send}),{code:'managed_model_pending'})
  assert.equal(completed.size,0)
  await assert.rejects(translateBatch({...options,generate:send}),{code:'managed_model_pending'})
  assert.equal(calls.length,1)
  const controller=new AbortController()
  const resume={...options.retry,turn:'t2',pending:new Map(),explicitResume:true}
  await assert.rejects(translateBatch({...options,retry:resume,guide:'new guide',evidenceFor:()=>assert.fail(),signal:controller.signal,
    generate:async(...args)=>{const value=await send(...args);controller.abort();return value}}),{name:'AbortError'})
  assert.equal(completed.size,0)
  assert.equal(drafts.size,1)
  await translateBatch({...options,retry:resume,generate:send})
  assert.deepEqual(calls[0],calls[1])
  assert.deepEqual(calls[1],calls[2])
})

test('direct trials can resume by saved ID only for their original attachment, model and physical cells',async()=>{
  const {options,completed}=recoveryJob(3)
  const retry={...options.retry,workbookBatchId:undefined}
  const partial=await translateBatch({...options,retry,generate:async()=>({partialReason:'settled',items:outputs([2])})})
  const resumed={...options,args:{...options.args,resumeBatchId:partial.resumeBatchId},
    retry:{...retry,turn:'t2',explicitResume:true},generate:async(_,messages)=>{
      assert.deepEqual(packetIds(messages),[1,3]);return {items:outputs([1,3])}
    }}
  await assert.rejects(translateBatch({...resumed,fileKey:'different attachment'}),/不符/)
  assert.equal((await translateBatch(resumed)).generationId,partial.resumeBatchId)
  assert.equal(completed.size,1)
})

test('confirmed upstream credential or quota rejection stops re-entry and uses a new key after explicit resume',async()=>{
  for(const [upstreamStatus,code] of [[401,'managed_upstream_credentials'],[402,'managed_upstream_quota'],[403,'managed_upstream_credentials']]){
    const {options}=recoveryJob(2),keys=[]
    const generate=async(_,messages,{idempotencyKey})=>{
      keys.push(idempotencyKey)
      if(keys.length===1)throw Object.assign(Error('upstream rejected'),{code,upstreamStatus,gatewayRejected:true})
      return {items:outputs(packetIds(messages))}
    }
    await assert.rejects(translateBatch({...options,generate}),{code,upstreamStatus})
    await assert.rejects(translateBatch({...options,generate,retry:{...options.retry,explicitResume:true}}),{code,upstreamStatus})
    await assert.rejects(translateBatch({...options,generate,retry:{...options.retry,turn:'t2'}}),{code,upstreamStatus})
    assert.equal(keys.length,1)
    const done=await translateBatch({...options,generate,retry:{...options.retry,turn:'t2',explicitResume:true}})
    assert.equal(done.rows.length,2)
    assert.equal(keys.length,2)
    assert.notEqual(keys[0],keys[1])
  }
})
