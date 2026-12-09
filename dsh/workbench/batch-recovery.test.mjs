import assert from 'node:assert/strict'
import test from 'node:test'
import {recoverBatch} from './batch-recovery.mjs'

const rows = [{id:1,source:'保存'},{id:2,source:'继续'},{id:3,source:'返回'}]
const replies = ['Save','Continue','Back'].map((translation,i)=>({id:i+1,translation}))
const messages = [{role:'system',content:'translate to English'},{role:'user',content:JSON.stringify({rows})}]
const batch = {index:1,field:'rows'}
const unexpected = () => assert.fail('unexpected model call')

const reviewMessages = [{role:'user',content:JSON.stringify({result_format:'compact',items:rows})}]
const reviewPacket = {index:0,field:'items',partialReview:true}

test('checkpointed translation only accepts unique complete rows and preserves the input IDs',async()=>{
  const first={id:'1',translation:'Save "], [" as…'}
  for(const [flags,reason] of [[{finishReason:'length'},'truncated'],[{code:'ETIMEDOUT'},'unconfirmed'],[{finishReason:'stream_interrupted'},'unconfirmed'],
    [{billedPartial:true,finishReason:'length'},'settled']]){
    let calls=0
    const complete=[first,replies[1],replies[1],{id:4,translation:'other'},{id:3,translation:'   '}]
    const modelReply='```json\n{"items":['+complete.map(row=>JSON.stringify(row)).join(',')+',{"id":3,'
    const result=await recoverBatch({batch:{...batch,partialTranslation:true},messages,format:unexpected,
      generate:async()=>{calls++;throw Object.assign(Error(),flags,{modelReply})}})
    assert.equal(calls,1)
    assert.deepEqual(result,{items:[{...first,id:1}],partialReason:reason})
  }
})

test('checkpointed translation rejects embedded examples and propagates unknown payment state',async()=>{
  for(const prefix of ['Example: ', '{"nested":']){
    const result=await recoverBatch({batch:{...batch,partialTranslation:true},messages,format:unexpected,
      generate:async()=>{throw Object.assign(Error(),{finishReason:'length',modelReply:prefix+'{"items":['+JSON.stringify(replies[0])+','})}})
    assert.deepEqual(result,{items:[],partialReason:'truncated'})
  }
  assert.deepEqual(await recoverBatch({batch:{...batch,partialTranslation:true},messages,format:unexpected,
    generate:async()=>{throw Object.assign(Error(),{finishReason:'stream_interrupted',modelReply:'The answer is…'})}}),
    {items:[],partialReason:'unconfirmed'})
  for(const code of ['managed_model_pending','managed_model_duplicate']){
    const error=Object.assign(Error(),{code,name:'TimeoutError'})
    await assert.rejects(recoverBatch({batch:{...batch,partialTranslation:true},messages,format:unexpected,
      generate:async()=>{throw error}}),e=>e===error)
  }
})

test('a settled malformed reply survives a missing finish reason or formatter outage',async()=>{
  const batchWithDraft={...batch,partialTranslation:true}
  const settled=text=>async()=>{throw Object.assign(Error(),{modelReply:text,settled:true})}
  const result=await recoverBatch({batch:batchWithDraft,messages,format:unexpected,
    generate:settled('{"items":['+JSON.stringify(replies[0])+',{"id":')})
  assert.deepEqual(result,{items:[replies[0]],partialReason:'settled'})
  const unreadable=await recoverBatch({batch:batchWithDraft,messages,
    format:async()=>{throw Error('formatter offline')},generate:settled('a free-form reply')})
  assert.deepEqual(unreadable,{items:[],partialReason:'settled'})
})

test('a cut-off review keeps only delimited rows and their evidence requests without another model call',async()=>{
  const issue = {id:2,has_issue:true,issue:'wrong ], " }',issue_type:'meaning',suggestion:'Use [A], then "B"'}
  const requests = [{item_id:2,reason:'verify'},{item_id:3,reason:'unfinished'}]
  const modelReply = '{"context_requests":'+JSON.stringify(requests)+',"items":[1,'+JSON.stringify(issue)+',3'
  const result=await recoverBatch({messages:reviewMessages,batch:reviewPacket,format:unexpected,
    generate:async()=>{throw Object.assign(Error(),{finishReason:'length',modelReply})}})
  assert.deepEqual(result.items.map(i=>i.id),[1,2])
  assert.deepEqual(result.items[1],issue)
  assert.deepEqual(result.context_requests,[requests[0]])
  assert.equal(result.partialReason,'truncated')
})

test('an incomplete evidence header or trailing evidence cannot silently turn into a verdict',async()=>{
  for(const modelReply of ['{"context_requests":[{"item_id":1,"reason":"cut','{"items":[1,2,']) {
    const result=await recoverBatch({messages:reviewMessages,batch:reviewPacket,format:unexpected,
      generate:async()=>{throw Object.assign(Error(),{finishReason:'length',modelReply})}})
    assert.deepEqual(result,{items:[],partialReason:'truncated'})
  }
})

test('partial review excludes duplicate IDs, honors settlement and leaves retries to the worker',async()=>{
  const parsed={items:[1,1,2,99]}
  const result=await recoverBatch({messages:reviewMessages,batch:reviewPacket,format:unexpected,
    generate:async()=>{throw Object.assign(Error(),{finishReason:'length',settled:true,parsed})}})
  assert.deepEqual(result.items.map(i=>i.id),[2])
  assert.equal(result.partialReason,'settled')
  const timed=await recoverBatch({messages:reviewMessages,batch:reviewPacket,format:unexpected,
    generate:async()=>{throw new DOMException('deadline','TimeoutError')}})
  assert.deepEqual(timed,{items:[],partialReason:'unconfirmed'})
})

test('settlement survives a complete wire schema so downstream quality validation cannot rebill',async()=>{
  const parsed={items:[1,2,{id:3,has_issue:true,issue_type:'format',issue:'tag mismatch',suggestion:''}]}
  const result=await recoverBatch({messages:reviewMessages,batch:reviewPacket,format:unexpected,
    generate:async()=>{throw Object.assign(Error(),{settled:true,finishReason:'length',parsed})}})
  assert.deepEqual(result.items.map(i=>i.id),[1,2,3])
  assert.equal(result.partialReason,'settled')
})

test('compact review keeps explicit passes, evidence and corrections; retries only unaccounted IDs', async()=>{
  const initial = {result_format:'compact',items:rows}
  let calls = 0
  const problem = {id:2,has_issue:true,issue:'wrong meaning',issue_type:'meaning',suggestion:'Continue'}
  const query = {item_id:1,kind:'rules',reason:'check the label'}
  const result = await recoverBatch({messages:[{role:'user',content:JSON.stringify(initial)}],
    batch:{index:0,field:'items'},format:unexpected,generate:async packet=>{
      if (++calls === 1) return {items:[1,problem],context_requests:[query]}
      assert.deepEqual(JSON.parse(packet[0].content).items,[rows[2]])
      return {items:[3]}
    }})
  assert.equal(calls,2)
  assert.deepEqual(result.items.map(i=>i.has_issue),[false,true,false])
  assert.deepEqual(result.items[1],problem)
  assert.deepEqual(result.context_requests,[query])
})

test('complete out-of-order response needs one execution call', async()=>{
  const result = await recoverBatch({batch,messages,format:unexpected,generate:async()=>({items:[...replies].reverse()})})
  assert.deepEqual(result,{items:replies})
})

for(const prose of [true,false]) test('recover two anchored results and re-request only the missing ID, prose='+prose,async()=>{
  let calls=0
  const raw='保存 → Save\n继续 → Continue'
  const generate=async packet=>{
    if(++calls===1){
      if(prose)throw Object.assign(Error('format'),{modelReply:raw})
      return {answer:raw}
    }
    assert.deepEqual(JSON.parse(packet[1].content).rows,[rows[2]])
    return {items:[replies[2]]}
  }
  const format=async packet=>{
    assert.ok(JSON.parse(packet[1].content).reply.includes('Save'))
    return {items:[{...replies[0],reply_quote:'保存 → Save'},{...replies[1],reply_quote:'继续 → Continue'},
      {...replies[2],reply_quote:'保存 → Save'}]}
  }
  const result=await recoverBatch({batch,messages,generate,format})
  assert.deepEqual(result,{items:replies,recovery:{retained:2,retried:1,formatCalls:1}})
  assert.equal(calls,2)
})

test('duplicate and unknown IDs cannot overwrite accepted results',async()=>{
  let calls=0
  const result=await recoverBatch({batch,messages,format:unexpected,generate:async packet=>{
    if(!calls++)return {items:[...replies,replies[1],{id:10,translation:'wrong'}]}
    assert.deepEqual(JSON.parse(packet[1].content).rows,[rows[1]])
    return {items:[{id:1,translation:'wrong'},replies[1]]}
  }})
  assert.deepEqual(result.items,replies)
})

test('scoped review retry preserves instructions, requests evidence only for the missing item',async()=>{
  const prefix='样例🎮\n', suffix='\n审核全部返回的 ID'
  const items=[{id:'en1',source:'一'},{id:'en2',source:'二'}]
  const input={items,questions:{en1:[1],en2:[2]},initial_results:items}
  const text=JSON.stringify(input)
  const messages=[{role:'user',content:prefix+text+suffix},{role:'user',content:'历史翻译'}]
  const batch={index:0,field:'items',bounds:[prefix.length,prefix.length+text.length]}
  const verdict=id=>({id,has_issue:false,issue_type:'',issue:'',suggestion:''})
  let calls=0
  const result=await recoverBatch({batch,messages,format:unexpected,generate:async packet=>{
    if(!calls++)return {items:[verdict('en1')],context_requests:[{item_id:'en1'}]}
    assert.deepEqual(packet[1],messages[1])
    assert.equal(packet[0].content,prefix+JSON.stringify({items:[items[1]],questions:{en2:[2]},initial_results:[items[1]]})+suffix)
    return {items:[verdict('en2')]}
  }})
  assert.deepEqual(result.items,items.map(r=>verdict(r.id)))
  assert.deepEqual(result.context_requests,[{item_id:'en1'}])
})

test('review TM handoff and transport failures do not generate replacement requests',async()=>{
  const tm={tm_queries:['rank']}
  assert.equal(await recoverBatch({batch:{...batch,allowTM:true},messages,format:unexpected,generate:async()=>tm}),tm)
  let calls=0
  await assert.rejects(recoverBatch({batch,messages,format:unexpected,generate:async()=>{calls++;throw Error('429')}}),/429/)
  assert.equal(calls,1)
  await assert.rejects(recoverBatch({batch,messages,format:unexpected,generate:unexpected,signal:AbortSignal.abort()}),{name:'AbortError'})
})

test('execution length keeps a usable reply instead of dropping it', async () => {
  const {requestExecutionJson} = await import('./execution-model.mjs')
  const stream = text => ({async *stream() {
    yield {type:'text-delta', text}
    yield {type:'finish', reason:{kind:'length'}}
  }})
  await assert.rejects(requestExecutionJson(stream('保存 → Save'), {model:'chat'}, 's',
    [{role:'user', content:'x'}], 'yeehe-format-recovery'),
    error => error.finishReason === 'length' && error.modelReply === '保存 → Save' && error.billedPartial === undefined && error.code === undefined)
  await assert.rejects(requestExecutionJson(stream('{"items":[{"id":1,"translation":"Open"}]}'), {model:'chat'}, 's',
    [{role:'user', content:'x'}], 'yeehe-translation'),
    error => error.parsed.items[0].translation === 'Open' && error.modelReply.includes('Open') && error.billedPartial === undefined)
})

test('a direct model can still request the rows missing from a non-settled reply', async () => {
  let calls = 0
  const result = await recoverBatch({batch, messages, format:unexpected, generate:async () => {
    if (++calls === 1) {
      const error = Error('执行模型未完整返回结果（length）。')
      error.modelReply = JSON.stringify({items:[replies[0], replies[1]]})
      error.parsed = {items:[replies[0], replies[1]]}
      throw error
    }
    return {items:[replies[2]]}
  }})
  assert.equal(calls, 2)
  assert.deepEqual(result.items, replies)
})

test('string item ids match numeric batch ids without a missing-item retry', async () => {
  let calls = 0
  const result = await recoverBatch({batch, messages, format:unexpected, generate:async () => {
    calls++
    return {items:replies.map(row => ({...row, id:String(row.id)}))}
  }})
  assert.equal(calls, 1)
  assert.deepEqual(result, {items:replies})
})

test('format recovery keeps JSON from a formatter that did not finish with stop', async () => {
  const {requestExecutionJson} = await import('./execution-model.mjs')
  const quote = {1:'保存 → Save', 2:'继续 → Continue', 3:'返回 → Back'}
  const raw = '保存 → Save\n继续 → Continue\n返回 → Back'
  let calls = 0
  const llm = {async *stream() {
    yield {type:'text-delta', text:JSON.stringify({items:replies.map(row => ({...row, reply_quote:quote[row.id]}))})}
    yield {type:'finish', reason:{kind:'length'}}
  }}
  const result = await recoverBatch({batch, messages,
    generate:async () => {
      calls++
      const error = Error('上游已结算')
      error.modelReply = raw
      error.billedPartial = true
      throw error
    },
    format:packet => requestExecutionJson(llm, {model:'chat'}, 's', packet, 'yeehe-format-recovery')})
  assert.equal(calls, 1)
  assert.deepEqual(result.items, replies)
  assert.equal(result.recovery.formatCalls, 1)
  assert.equal(result.recovery.retried, 0)
})

test('a settled length reply is formatted without a second billed request', async () => {
  const {createManagedModels} = await import('./managed-models.mjs')
  let calls = 0
  const managed = createManagedModels({readKey:async () => 'local-test', request:async (url) => {
    let data
    if (url.endsWith('/health')) data = {service:'yeehe-model-relay', version:1}
    else if (url.endsWith('/v1/session')) data = {access_token:'test-session', expires_in:600}
    else {
      calls++
      data = {choices:[{finish_reason:'length', message:{content:'保存 → Save\n继续 → Continue\n返回 → Back'}}]}
    }
    return {ok:true, json:async () => data}
  }})
  const quote = {1:'保存 → Save', 2:'继续 → Continue', 3:'返回 → Back'}
  const result = await recoverBatch({
    batch:{...batch, idempotencyKey:'logical-length'},
    messages,
    generate:(packet, logicalId) => {
      assert.equal(logicalId, 'logical-length')
      return managed.generate('gpt-6.2-sol', 'translation', packet, undefined, logicalId)
    },
    format:async () => ({items:replies.map(row => ({...row, reply_quote:quote[row.id]}))}),
  })
  assert.equal(calls, 1)
  assert.deepEqual(result.items, replies)
  assert.equal(result.recovery.formatCalls, 1)
  assert.equal(result.recovery.retried, 0)
})

test('a settled partial reply does not open another billed request for the hole', async () => {
  const {createManagedModels} = await import('./managed-models.mjs')
  let calls = 0
  const managed = createManagedModels({readKey:async () => 'local-test', request:async (url) => {
    let data
    if (url.endsWith('/health')) data = {service:'yeehe-model-relay', version:1}
    else if (url.endsWith('/v1/session')) data = {access_token:'test-session', expires_in:600}
    else {
      calls++
      data = {choices:[{finish_reason:'length', message:{content:JSON.stringify({items:[replies[0], replies[1]]})}}]}
    }
    return {ok:true, json:async () => data}
  }})
  await assert.rejects(recoverBatch({
    batch:{...batch, idempotencyKey:'logical-partial'},
    messages,
    format:unexpected,
    generate:(packet, logicalId) => managed.generate('gpt-6.2-sol', 'translation', packet, undefined, logicalId),
  }), error => error.code === 'managed_model_settled_incomplete' && error.finishReason === 'length' && /不再发起新的计费请求/.test(error.message) && /不要重新提交/.test(error.message))
  assert.equal(calls, 1)
})

test('unresolved output never commits a partial packet',async()=>{
  let calls=0
  await assert.rejects(recoverBatch({batch,messages,format:unexpected,generate:async()=>{calls++;return {items:[replies[0]]}}}),{code:'model_batch_incomplete',message:/2 条无法可靠对应/})
  assert.equal(calls,2)
})

test('translation stores the reconstructed rows at their original Excel coordinates',async()=>{
  const {translateBatch,resolveGeneratedRow}=await import('../translation-preview/specialist.mjs')
  const {createManagedModels}=await import('./managed-models.mjs')
  const {requestExecutionJson}=await import('./execution-model.mjs')
  let specialistCalls=0, formatCalls=0, receipt
  const dataRows=rows.map(({source},i)=>({source,sheet:'UI',excelRow:5+i,sourceCol:1,targetCol:3}))
  const managed=createManagedModels({readKey:async()=>'local-test',request:async(url,options)=>{
    let data
    if(url.endsWith('/health'))data={service:'yeehe-model-relay',version:1}
    else if(url.endsWith('/v1/session'))data={access_token:'test-session',expires_in:600}
    else {
      assert.ok(url.endsWith('/v1/chat/completions'))
      const input=JSON.parse(options.body)
      assert.equal(input.model,'gpt-6.2-sol')
      const missing=JSON.parse(input.messages[1].content).rows.map(r=>r.id)
      assert.deepEqual(missing,++specialistCalls===1?[1,2,3]:[3])
      data={choices:[{finish_reason:'stop',message:{content:specialistCalls===1?'保存 → Save；继续 → Continue':JSON.stringify({items:[replies[2]]})}}]}
    }
    return {ok:true,json:async()=>data}
  }})
  const llm={async *stream(options){
    formatCalls++
    assert.equal(options.purpose,'yeehe-format-recovery')
    assert.equal(options.model,'chat-test')
    yield {type:'text-delta',text:JSON.stringify({items:[{...replies[1],reply_quote:'继续 → Continue'},{...replies[0],reply_quote:'保存 → Save'}]})}
    yield {type:'finish',reason:{kind:'stop'}}
  }}
  const output=await translateBatch({fileKey:'workbook',selection:{provider:'yeehe-managed',model:'gpt-6.2-sol'},
    args:{sourceLanguage:'中文',targetLanguage:'英语',rows:dataRows},
    evidenceFor:()=>({evidence:{tb:[],tm:[]}}),save:(id,value)=>{receipt=value},
    generate:(selection,messages)=>recoverBatch({batch,messages,
      generate:packet=>managed.generate(selection.model,'translation',packet),
      format:packet=>requestExecutionJson(llm,{model:'chat-test'},'pt',packet,'yeehe-format-recovery')})})
  assert.deepEqual(output.recovery,{retained:2,retried:1,formatCalls:1})
  assert.equal(formatCalls,1)
  for(const [i,row] of dataRows.entries()){
    const cell=resolveGeneratedRow({...row,generationId:output.generationId,generationRow:i+1},{},receipt,'workbook')
    assert.equal(cell.translation,replies[i].translation)
    assert.equal(cell.excelRow,5+i)
    assert.equal(cell.targetCol,3)
  }
})
