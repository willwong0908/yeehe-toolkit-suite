import test from 'node:test'
import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'

test('memoQ capability prompt and generic API registration reflect native operations',async()=>{
  const hooks=registerHooks({resolve(specifier,context,next){
    if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
    if(specifier==='@deepseek-ai/dsh-skill')return {url:'data:text/javascript,export const BUNDLED_SKILL_RANK=1',shortCircuit:true}
    return next(specifier,context)
  }})
  let apply
  try{({apply}=await import('./index.mjs'))}finally{hooks.deregister()}
  let tool, help
  const ctx={
    effect(fn){fn()},on(){},inject(){},skills:{registerProvider(){}},
    tools:{register(value){tool=value}},
    sandboxPolicy:{resolve:()=>({mode:'read-only'})},
    yeeheWorkbench:{registerHelp(...args){help=args},getProject:()=>null,requireKey:async()=>{}},
  }
  apply(ctx)
  assert.match(help[2],/导入或重新导入/)
  assert.match(help[2],/维护 TM\/TB/)
  assert.doesNotMatch(help[2],/没有相应.*写入/)
  assert.ok(tool.parameters.op.enum.includes('apiRequest'))
  await assert.rejects(tool.execute({op:'apiRequest',args:{service:'resources',method:'POST',path:'/tms/x/entries/1/update'}},
    {agent:{session:{id:'a',header:{cwd:'C:/workspace'}}}}),/只读/)
})
