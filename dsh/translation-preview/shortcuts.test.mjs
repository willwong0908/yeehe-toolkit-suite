import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'
import test from 'node:test'

test('translation composer adds resource and guide buttons; review leaves its native attachments alone',()=>{
  let plugin,render,active
  const react={
    createElement(type,props,...children){return typeof type==='function'?type(props):{type,children}},
    useSyncExternalStore:(_,snapshot)=>snapshot(),useState:()=>[active,()=>{}],useEffect(){},
  }
  const window={__ModuleLoader__:{load:mod=>{plugin=mod.factory(()=>react)}}}
  const source=readFileSync(new URL('./client.mjs',import.meta.url),'utf8')
  runInNewContext(source,{window})
  const ctx={
    slots:{inject:(_,install)=>install(),register:(_,fn)=>{render=fn}},effect(){},
    get conversation(){throw Error('native attachment service belongs to DSH')},
  }
  plugin.apply(ctx)
  const props={ctx,sessionId:'current',useInput(){throw Error('plugin must not subscribe to uploaded files or mentions')}}
  active={enabled:true,memoq:{tm:[],tb:[]}}
  assert.deepEqual(Array.from(render(props).children.filter(e=>e.type==='button'),e=>e.children[0]),['术语库','记忆库','风格指南'])
  active={enabled:false,mappingOnly:true}
  assert.equal(render(props),null)
})

