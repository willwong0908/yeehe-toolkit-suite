import {registerHooks} from 'node:module'
import {mkdtempSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {DatabaseSync} from 'node:sqlite'
import {createState} from './model.mjs'
import {execFileSync} from 'node:child_process'
import test from 'node:test'
import assert from 'node:assert/strict'

test('native file and mention uploads ignore persisted mapping drafts and honor chat scope', async () => {
  const hooks=registerHooks({resolve(specifier, context, next){
    if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
    return next(specifier,context)
  }})
  let apply
  try {({apply}=await import('./index.mjs'))} finally {hooks.deregister()}
  const dir=mkdtempSync(join(tmpdir(),'translation-draft-'))
  Object.assign(process.env,{DSH_HOME:dir,YEEHE_TRANSLATION_PREVIEW:'1',YEEHE_TRANSLATION_PREVIEW_PROJECT:dir})
  const project={module:'translate',cwd:dir,resources:{sourceLanguage:'简体中文,繁体中文',targetLanguage:'英语,日语'}},tools={},id='session'
  const ref={name:'demo.csv',attachmentId:'sha256:'+'a'.repeat(64)}
  writeFileSync(join(dir,ref.name),'中文,英语\n打开,Open\n')
  let stream, endpoint, service
  const modelRequests=[]
  const jobs=new Map()
  apply({jobs:{start(spec){const id='job-'+jobs.size;jobs.set(id,spec.run({id,updateProgress(){}}));return id},wait:id=>jobs.get(id).done},sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},llm:{resolveCallConfig:async route=>route},on:(event,fn)=>{if(event==='llm/stream')stream=fn},effect(){},yeeheWorkbench:{getProject:()=>project,requireProject:()=>project,registerCleaner:()=>()=>{},
    executionJson:async (_route,_id,messages)=>{
      const request=JSON.parse(messages.at(-1).content)
      modelRequests.push(request)
      return {items:request.rows.map(({id})=>({id,translation:'Open'}))}
    }},
    provide:(_,value)=>{service=value},tools:{register:t=>tools[t.name]=t},get:()=>({fileHostPath:()=>join(dir,ref.name)}),
    inject:(_,fn)=>fn({connection:{fetch:{register:r=>endpoint=r.fetch}}})})
  async function rpc(op,args={}){
    const response=await endpoint({json:async()=>({type:'client-request',method:'yeehe/translation-preview',rpcId:'1',payload:{op,sessionId:id,ref,...args}})})
    const {result}=await response.json()
    assert.ok(result.ok,result.error?.message)
    return result.value
  }
  async function send(messageId){
    const message={id:messageId,role:'user',source:{kind:'user'},content:[{type:'file',attachment:ref}]}
    const events=stream({messages:[message],sessionId:id},async function*(){yield 'chunk'})
    assert.deepEqual(await Array.fromAsync(events),['chunk'])
  }
  const exec={agent:{session:{id}}}
  const legacy={台词:{0:{role:'source',language:'日语'},2:{role:'target',language:'葡语',sourceIndex:'0'}}}
  await rpc('status')
  const db=new DatabaseSync(join(dir,'yeehe-translation-preview','preview.sqlite'))
  db.prepare('INSERT INTO previews VALUES(?,?)').run(id,JSON.stringify({state:createState(),revision:1,
    fileMappings:{[JSON.stringify([ref.attachmentId,ref.name])]:legacy},lastFileTurn:{messageId:'first',mappings:legacy}}))
  db.close()
  await send('first')
  const attached=await tools.yeehe_translation_context.execute({fileId:ref.name,raw:true},exec)
  assert.equal('manualMapping' in attached,false)
  assert.deepEqual(attached.sheets[0].rows,[['打开','Open']])
  assert.equal('fileMappings' in await rpc('status'),false)
  await assert.rejects(()=>rpc('setFileMapping',{mapping:legacy}))
  const name='台词 版本.xlsx',mention='@"'+name+'"',python=process.env.YEEHE_PYTHON||'python'
  execFileSync(python,['-c',[
    'from openpyxl import Workbook','import sys','w=Workbook();s=w.active;s.title="台词"',
    's.append(["简体中文","en","en","pt-BR"]);s.append(["打开",None,None,None]);w.save(sys.argv[1]);w.close()'
  ].join('\n'),join(dir,name)])
  const message={id:'english',role:'user',source:{kind:'user'},content:[{type:'text',text:'只翻英语 '+mention}]}
  project.resources.sourceLanguage='简体中文';project.resources.targetLanguage='英语'
  project.resources.executionModel={provider:'qa',model:'translator'}
  await Array.fromAsync(stream({messages:[message],sessionId:id},async function*(){}))
  const inferred=await tools.yeehe_translation_workbook.execute({},exec)
  assert.equal(inferred.state,'needs_mapping')
  assert.equal(modelRequests.length,0)
  project.resources.targetLanguage='巴葡'
  const native=await tools.yeehe_translation_context.execute({fileId:name,raw:true},exec)
  assert.deepEqual(native.files.map(f=>f.name),[name])
  assert.deepEqual(native.targetLanguages,['英语'])
  const pinned=await tools.yeehe_translation_workbook.execute({sheet:'台词',sourceCol:1,targetCol:4},exec)
  assert.equal(pinned.state,'failed')
  assert.match(pinned.error,/语种不符/)
  assert.equal(modelRequests.length,0)
  const result=await tools.yeehe_translation_workbook.execute({sheet:'台词',sourceCol:1,targetCol:3},exec)
  assert.equal(result.written,1,JSON.stringify(result))
  assert.deepEqual(modelRequests.map(r=>r.targetLanguage),['eng'])
  const cells=file=>JSON.parse(execFileSync(python,['-c',[
    'import sys,json','from openpyxl import load_workbook','w=load_workbook(sys.argv[1])',
    'print(json.dumps([c.value for c in w.active[2]]));w.close()'
  ].join('\n'),file],{encoding:'utf8'}))
  assert.deepEqual(cells(result.file),['打开',null,'Open',null])
  assert.deepEqual(cells(join(dir,name)),['打开',null,null,null])
  project.module='review'
  await send('review')
  assert.deepEqual(service.reviewAttachments(id).map(f=>[f.name,f.path,'mapping' in f]),[[ref.name,join(dir,ref.name),false]])
  await service.removeReviewAttachments(id)
  assert.deepEqual(service.reviewAttachments(id),[])
})
