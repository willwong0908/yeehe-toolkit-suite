import assert from 'node:assert/strict'
import {mkdtemp, mkdir, rm, writeFile} from 'node:fs/promises'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import {skillToolActivation} from '../workbench/skill-tools.mjs'

test('shared-table references and frozen review IDs reach prepare without listing or re-previewing', async t=>{
  const modules={
    '@deepseek-ai/dsh-tools':'export const defineTool = tool => tool',
    '@deepseek-ai/dsh-skill':'export const BUNDLED_SKILL_RANK = 1',
  }
  const hook=registerHooks({resolve(name,context,next){
    if(Object.hasOwn(modules,name))return {url:'data:text/javascript,'+encodeURIComponent(modules[name]),shortCircuit:true}
    return next(name,context)
  }})
  let apply
  try{({apply}=await import('./index.mjs'))}finally{hook.deregister()}
  const path=await mkdtemp(join(tmpdir(),'review-mapping-'))
  const tmp={path, remove:()=>rm(path,{recursive:true,force:true})}
  const project={sessionId:'review-input',module:'review',cwd:join(tmp.path,'workspace'),resources:{targetLanguage:'英语'}}
  await mkdir(project.cwd)
  const previous=process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA=join(tmp.path,'profile')
  const dispose=[],tools=new Map(),prompts=new Map()
  let cleanup
  t.after(async()=>{
    if(cleanup)await cleanup.remove(project)
    for(const fn of dispose)await fn()
    if(previous===undefined)delete process.env.LOCALAPPDATA
    else process.env.LOCALAPPDATA=previous
    await tmp.remove()
  })
  const upload={id:'upload-id',name:'attached.csv',path:join(tmp.path,'uploaded-bytes')}
  const uploads=[upload]
  await writeFile(upload.path,'source,target\n你好,Hello from chat')
  await writeFile(join(project.cwd,'local.csv'),'source,target\n你好,Hello from file')
  let shared=true
  const visibility=new Map(),events=new Map()
  const ctx={
    on(event,fn){if(event==='dispose')dispose.push(fn);else events.set(event,fn)},effect(){},inject(){},
    yeeheWorkbench:{requireKey:async()=>{},requireProject:async()=>project,getProject:()=>project,registerCleaner:(_key,value)=>{cleanup=value;return ()=>{}}},
    get(name){if(name==='skills')return this.skills
      if(name==='yeeheTableReader'&&shared)return {}
      if(name==='yeeheTranslationPreview')return {reviewAttachments:()=>uploads}
    },
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    skills:{registerProvider(){}},tools:{register(tool,{when}){tools.set(tool.name,tool);visibility.set(tool.name,when)}},
    systemPrompt:{section(def){prompts.set(def.name,def.text)}},
  }
  ctx.yeeheWorkbench.skillTools=skillToolActivation(ctx)
  apply(ctx)
  const exec={agent:{session:{id:project.sessionId,header:{cwd:project.cwd}}},signal:new AbortController().signal}
  const visible=op=>visibility.get('yeehe_review_'+op)(exec)
  const cold=['attached','inspect','readRows','next','submit','report','evidence','export','memory','lookupTM']
  for(const op of cold)assert.equal(await visible(op),false,op)
  for(const op of ['prepare','start','status','interruptRun','anchor','importFeedback'])assert.equal(await visible(op),true,op)
  const inherited={agent:{session:{id:project.sessionId,requestHeader:()=>({tools:[{name:'yeehe_review_readRows'}]})}}}
  assert.equal(await visibility.get('yeehe_review_readRows')(inherited),true)
  shared=false
  for(const op of cold)assert.equal(await visible(op),true,op)
  shared=true
  events.get('tools/result')({...exec,name:'skill',arguments:{name:'yeehe-review'}},{isError:false})
  for(const op of cold)assert.equal(await visible(op),true,op)
  const run=(op,args)=>tools.get('yeehe_review_'+op).execute(args,exec)
  const prepare=id=>run('prepare',{mappings:[{attachment_id:id,scope:'table',source_column_index:0,target_column_index:1,
    header_row:1,data_start_row:2,language:'英语'}]})
  assert.match(prompts.get('yeehe-review-attachments')(exec),/yeehe_read_table/)
  const chat=await prepare(upload.id)
  assert.equal(chat.targets[0].samples[0].target_text,'Hello from chat')
  const file=await prepare('local.csv')
  assert.equal(file.targets[0].samples[0].target_text,'Hello from file')
  await assert.rejects(prepare('../outside.csv'),/相对路径/)
  shared=false
  assert.match(prompts.get('yeehe-review-attachments')(exec),/yeehe_review_attached/)
  const {files:[snapshot]}=await run('attached',{fileId:upload.id})
  assert.equal(snapshot.tables[0].rows[1].values[1],'Hello from chat')
  assert.equal((await prepare(snapshot.attachmentId)).targets[0].samples[0].target_text,'Hello from chat')
  const clashPath=join(tmp.path,'chat-local.csv')
  await writeFile(clashPath,'source,target\n你好,Hello from the other local')
  uploads.push({id:'clash-id',name:'local.csv',path:clashPath})
  await assert.rejects(prepare('local.csv'),/同时对应/)
  uploads.pop()
  const onlyPath=join(tmp.path,'only.csv')
  await writeFile(onlyPath,'source,target\n你好,Only chat')
  uploads.push({id:'only-id',name:'only.csv',path:onlyPath})
  assert.equal((await prepare('only.csv')).targets[0].samples[0].target_text,'Only chat')
  const long='长'.repeat(400)
  await writeFile(join(project.cwd,'long.csv'),'source,target\n'+long+',Hello')
  const stored=(await run('inspect',{files:['long.csv']})).files[0].attachmentId
  const legacy=await run('readRows',{attachmentId:stored,offset:1,limit:1})
  assert.equal(legacy.tables[0].rows[0].values[0],long)
  const preview=await run('readRows',{attachmentId:stored,offset:1,limit:1,view:'preview'})
  assert.equal(preview.tables[0].rows[0].values[0].length,256)
  assert.ok(preview.tables[0].nextCellOffset)
  const full=await run('readRows',{attachmentId:stored,offset:1,limit:1,view:'rows'})
  assert.equal(full.tables[0].rows[0].values[0],long)
  assert.match(tools.get('yeehe_review_readRows').description,/从 0/)
})
