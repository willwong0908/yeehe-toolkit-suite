import assert from 'node:assert/strict'
import {mkdtemp,writeFile} from 'node:fs/promises'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'

test('a workspace file is not translated when a chat attachment has the same name', async t => {
  const hook=registerHooks({resolve(specifier,context,next){
    if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=tool=>tool',shortCircuit:true}
    if(specifier==='@deepseek-ai/dsh-skill')return {url:'data:text/javascript,export const BUNDLED_SKILL_RANK=1',shortCircuit:true}
    return next(specifier,context)
  }})
  let apply
  try{({apply}=await import('./index.mjs'))}finally{hook.deregister()}
  const root=await mkdtemp(join(tmpdir(),'yeehe-file-clash-'))
  const previous={
    DSH_HOME:process.env.DSH_HOME,
    YEEHE_TRANSLATION_PREVIEW:process.env.YEEHE_TRANSLATION_PREVIEW,
    YEEHE_TRANSLATION_PREVIEW_PROJECT:process.env.YEEHE_TRANSLATION_PREVIEW_PROJECT,
  }
  Object.assign(process.env,{DSH_HOME:root,YEEHE_TRANSLATION_PREVIEW:'1',YEEHE_TRANSLATION_PREVIEW_PROJECT:join(root,'project')})
  t.after(()=>{
    for(const [key,value] of Object.entries(previous)){
      if(value===undefined)delete process.env[key]
      else process.env[key]=value
    }
  })
  const cwd=join(root,'project')
  const {mkdir}=await import('node:fs/promises')
  await mkdir(cwd)
  await writeFile(join(cwd,'same.csv'),'中文,英语\n工作区,Workspace\n')
  await writeFile(join(cwd,'other.csv'),'中文,英语\n别的,Other\n')
  const chat=join(root,'chat-same.csv')
  await writeFile(chat,'中文,英语\n聊天,Chat\n')
  const tools=new Map()
  let stream
  const project={module:'translate',cwd,resources:{sourceLanguage:'简体中文',targetLanguage:'英语'}}
  apply({
    effect(){},inject(){},jobs:{start(){return 'job'},wait:async()=>{}},
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    llm:{resolveCallConfig:async route=>route},
    on(event,fn){if(event==='llm/stream')stream=fn},
    yeeheWorkbench:{
      getProject:()=>project,requireProject:()=>project,requireKey:async()=>{},
      registerCleaner:()=>()=>{},projectModel:async()=>({provider:'qa',model:'translator'}),
      isPreviewDirectory:()=>true,skillTools:()=>()=>true,
    },
    provide(){},systemPrompt:{section(){}},skills:{registerProvider(){}},
    tools:{register(tool){tools.set(tool.name,tool)}},
    get:key=>key==='attachments'?{fileHostPath:ref=>ref.path}:{},
  })
  const message={id:'m1',role:'user',source:{kind:'user'},content:[
    {type:'file',attachment:{name:'same.csv',attachmentId:'chat-same',path:chat}},
    {type:'text',text:'翻译'},
  ]}
  const exec={agent:{session:{id:'session',header:{cwd}}},signal:new AbortController().signal}
  await Array.fromAsync(stream({sessionId:'session',messages:[message]},async function*(){}))
  const context=tools.get('yeehe_translation_context')
  await assert.rejects(context.execute({file:'same.csv'},exec),/同时对应/)
  const other=await context.execute({file:'other.csv',settingsOnly:false,limit:1},exec)
  assert.equal(other.file,'other.csv')
})
