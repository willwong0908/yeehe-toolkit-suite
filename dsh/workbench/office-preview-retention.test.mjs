import assert from 'node:assert/strict'
import test from 'node:test'
import {consumedOfficePages,installOfficePreviewRetention} from './office-preview-retention.mjs'

function pages(ids,source='ptc-mode',id='render'){
  return {id,role:'user',source:{kind:source},content:[{type:'text',text:`Rendered ${ids.length} images of fixture.docx (12 in the document) at 110 DPI.`},
    ...ids.flatMap((n,i)=>[{type:'text',text:'Page '+(i+1)},{type:'image',attachment:{attachmentId:n,mediaType:'image/png'}}])]}
}
const inspected={id:'assistant',role:'assistant',source:{kind:'model'},content:[{type:'reasoning',text:'…'}]}
const old=pages(['p1','p2','p3'])
const dispatch={seq:9,type:'tool/ptc-dispatch',data:{name:'office_render',isError:false,content:old.content}}
const history=[dispatch,{seq:10,type:'user/message',data:old}]
const user=pages(['p1','p2','p3'],'user','upload')
const selectedPage=pages(['p3'],'ptc-mode','current-page')
const expected=[{seq:10,imageIndexes:[0,1,2]}]

test('expires only inspected tool pages, preserving direct uploads, latest pages and earlier offload selections',()=>{
  const events=[...history,{seq:11,type:'user/message',data:user},{seq:14,type:'tool/ptc-dispatch',data:{...dispatch.data,content:selectedPage.content}},{seq:15,type:'user/message',data:selectedPage}]
  assert.deepEqual(consumedOfficePages(events,[old,user]),[])
  assert.deepEqual(consumedOfficePages(events,[old,user,inspected,selectedPage]),expected)
  const partial=structuredClone(old)
  partial.content[2].offloaded=true
  assert.deepEqual(consumedOfficePages(events,[partial,inspected]),[{seq:10,imageIndexes:[1,2]}])
  const differentTurn=[dispatch,{seq:9.5,type:'turn/start',data:{turn:2}},history[1]]
  assert.deepEqual(consumedOfficePages(differentTurn,[old,inspected]),[])
  assert.deepEqual(consumedOfficePages(history.slice(1),[old,inspected]),[])
  assert.deepEqual(consumedOfficePages([{...dispatch,data:{...dispatch.data,isError:true}},history[1]],[old,inspected]),[])
})

test('restores a closed turn on next Auto step and leaves other routes or shadowed previews untouched',async()=>{
  let hook
  const records=[]
  const session={id:'session',surface:{nodes:[10,11]},deriveMessages:()=>[old,inspected],append:(type,data)=>records.push([type,data])}
  const ctx={on:(key,fn)=>{if(key==='agent/pre-step')hook=fn},get:()=>({readSession:async()=>({events:history})})}
  installOfficePreviewRetention(ctx)
  const step=provider=>hook({agent:{session},modelSelection:{provider}},()=>Promise.resolve('continue'))
  assert.equal(await step('local'),'continue')
  assert.deepEqual(records,[])
  assert.equal(await step('yeehe-auto'),'continue')
  assert.deepEqual(records,[['image/offload',{targets:expected}]])
  session.surface.nodes=[]
  await step('yeehe-auto')
  assert.equal(records.length,1)
})

test('ordinary Auto steps skip the full history scan until a preview or surface change', async () => {
  const hooks = new Map()
  let projections = 0
  let messages = []
  const records = []
  const session = { id: 'restored', surface: {nodes:[10], contentGeneration:0}, deriveMessages() { projections++; return messages }, append:(type,data)=>records.push([type,data]) }
  installOfficePreviewRetention({ on:(key,fn)=>hooks.set(key,fn), get:()=>({readSession:async()=>({events:history})}) })
  const step = () => hooks.get('agent/pre-step')({agent:{session},modelSelection:{provider:'yeehe-auto'}},async()=>{})
  await step()
  await step()
  assert.equal(projections,1)
  session.surface.contentGeneration++
  await step()
  assert.equal(projections,2)
  messages = [old]
  hooks.get('session/event')(session,history[1])
  await step()
  assert.deepEqual(records,[])
  messages = [old,inspected]
  await step()
  assert.deepEqual(records,[['image/offload',{targets:expected}]])
})
