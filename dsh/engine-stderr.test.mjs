import assert from 'node:assert/strict'
import {chmod,mkdtemp,writeFile} from 'node:fs/promises'
import {registerHooks} from 'node:module'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'

async function failingPython(t){
  const root=await mkdtemp(join(tmpdir(),'yeehe-stderr-'))
  const script=join(root,'fail.py')
  await writeFile(script,'#!/usr/bin/env python3\nimport sys\nprint("engine exploded: missing codec", file=sys.stderr)\nraise SystemExit(1)\n')
  await chmod(script,0o755)
  const previous=process.env.YEEHE_PYTHON
  const previousHome=process.env.DSH_HOME
  process.env.YEEHE_PYTHON=script
  process.env.DSH_HOME=root
  t.after(()=>{
    if(previous===undefined)delete process.env.YEEHE_PYTHON;else process.env.YEEHE_PYTHON=previous
    if(previousHome===undefined)delete process.env.DSH_HOME;else process.env.DSH_HOME=previousHome
  })
  return root
}

test('review, memoq, preprocess and integrations keep stderr when the engine returns nothing', async t => {
  await failingPython(t)
  const hook=registerHooks({resolve(specifier,context,next){
    const stubs={
      '@deepseek-ai/dsh-tools':'export const defineTool=tool=>tool',
      '@deepseek-ai/dsh-skill':'export const BUNDLED_SKILL_RANK=1',
    }
    return Object.hasOwn(stubs,specifier)?{url:'data:text/javascript,'+stubs[specifier],shortCircuit:true}:next(specifier,context)
  }})
  let reviewWorkers, memoqApply, preprocessApply, integrationsApply
  try{
    ;({workers:reviewWorkers}=await import('./review/bridge.mjs'))
    ;({apply:memoqApply}=await import('./memoq/index.mjs'))
    ;({apply:preprocessApply}=await import('./preprocess/index.mjs'))
    ;({apply:integrationsApply}=await import('./integrations/index.mjs'))
  }finally{hook.deregister()}

  const review=reviewWorkers()
  t.after(()=>review.close())
  await assert.rejects(review.call({sessionId:'s',cwd:'/tmp'},'status',{}),/engine exploded: missing codec/)

  const memoqTools=new Map()
  memoqApply({
    effect(fn){fn()},on(){},inject(){},
    skills:{registerProvider(){}},
    tools:{register(tool){memoqTools.set(tool.name,tool)}},
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    yeeheWorkbench:{
      registerHelp(){},skillTools:()=>()=>true,requireKey:async()=>{},
      getProject:()=>null,confirmAction:async()=>false,
    },
  })
  const session={id:'chat',header:{cwd:'/tmp'}}
  await assert.rejects(memoqTools.get('yeehe_memoq').execute({op:'context',args:{}},{agent:{session},signal:new AbortController().signal}),/engine exploded: missing codec/)
  await assert.rejects(memoqTools.get('yeehe_memoq').execute({op:'projects',query:'今日'},{agent:{session}}),/放进 args/)

  const preprocess=new Map()
  const cwd='/tmp'
  preprocessApply({
    effect(){},on(){},inject(){},
    skills:{registerProvider(){}},
    tools:{register(tool){preprocess.set(tool.name,tool)}},
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    yeeheWorkbench:{
      getProject:()=>({module:'preprocess',cwd,resources:{}}),
      requireProject:async()=>({cwd,resources:{}}),
      requireKey:async()=>{},recordTask(){},taskDelivery:()=>null,
      legacyRoute:async()=>({provider:'deepseek-official',model:'deepseek-flash'}),
      projectModel:async()=>({provider:'deepseek-official',model:'deepseek-flash'}),
      skillTools:()=>()=>true,
    },
    credentials:{describe:async()=>({configured:true}),resolve:async()=>({value:'unused'})},
    llm:{resolveCallConfig:async route=>route,listConfigurableProviders:()=>[{provider:'deepseek-official',settingsNs:'model',settingsPath:[]}]},
    settings:{describe:()=>[{ns:'model',value:{baseURL:'http://127.0.0.1:9'}}]},
    get:()=>({}),
  })
  await assert.rejects(preprocess.get('yeehe_preprocess_read_rows').execute({file:'missing.csv'},{agent:{session:{id:'p',header:{cwd}}},signal:new AbortController().signal}),/engine exploded: missing codec/)

  const integrations=new Map()
  integrationsApply({
    effect(){},provide(){},inject(){},on(){},
    skills:{registerProvider(){}},systemPrompt:{section(){}},
    tools:{register(tool){integrations.set(tool.name,tool)}},
    sandboxPolicy:{resolve:()=>({mode:'workspace-write'})},
    yeeheWorkbench:{
      requireKey:async()=>{},getProject:()=>({module:'diff',cwd,sessionId:'d'}),
      requireProject:async()=>({module:'diff',cwd,sessionId:'d'}),
      skillTools:()=>()=>true,registerHelp(){},registerCleaner(){},
    },
    get:()=>({}),
  })
  await assert.rejects(integrations.get('yeehe_diff').execute({op:'status',args:{}},{agent:{session:{id:'d',header:{cwd}}},signal:new AbortController().signal}),/engine exploded: missing codec/)
})
