import assert from 'node:assert/strict'
import test from 'node:test'
import {resolveGeneratedRow,translateBatch} from './specialist.mjs'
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
