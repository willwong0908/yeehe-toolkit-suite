import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'
import {setImmediate as tick} from 'node:timers/promises'
import {runInNewContext} from 'node:vm'

test('the workbench links a fresh chat to the selected review project and recovers a lost bind receipt',async()=>{
  const root={module:'review',sessionId:'root',reviewOwnerId:'root',reviewAccountId:'a',name:'游戏',cwd:'/project',groupId:null}
  const child={...root,sessionId:'child',name:'对话 2',reviewProjectName:root.name}
  const calls=[], selection=new Map()
  let plugin,surface
  const react={
    Fragment:Symbol('fragment'),createContext:()=>({}),createElement:(type,props,...children)=>({type,props,children}),
    useEffect(){},useState:x=>[typeof x==='function'?x():x,()=>{}],useRef:current=>({current}),
    useCallback:fn=>fn,useSyncExternalStore:(_subscribe,snapshot)=>snapshot(),
  }
  const window={__ModuleLoader__:{load:entry=>{plugin=entry.factory(()=>react)}}}
  runInNewContext(readFileSync(new URL('./client.mjs',import.meta.url),'utf8'),{
    window,crypto:{randomUUID:()=>child.sessionId},
    localStorage:{getItem:key=>selection.get(key),setItem:(key,value)=>selection.set(key,value)},
  })
  const host={
    effect(fn,name){if(name==='译禾工作台')fn()},inject(){},
    slots:{inject(){},registerFactory(_spec,render){surface=render}},
    sessions:{create(spec){calls.push({...spec});return spec.sessionId}},
    workspaces:{archiveSession(){assert.fail('a committed chat must survive a lost response')}},
    uiWorkspace:{pickDirectory(){assert.fail('a linked chat must use its selected project folder')}},
    connection:{rpc:{async call(_base,_endpoint,args){
      calls.push({...args})
      if(args.op==='overview')return {ok:true,value:{auth:{configured:true,accountId:'a'},projects:[root],projectSessionIds:['root']}}
      if(args.op==='bindReviewChat')return {ok:false,error:{message:'模拟回执丢失'}}
      if(args.op==='get')return {ok:true,value:child}
      assert.fail('unexpected workbench operation')
    }}},
  }
  plugin.apply(host)
  await tick()
  function buttons(node) {
    if(!node?.type)return []
    if(typeof node.type==='function')return buttons(node.type(node.props))
    return [...(node.type==='button'?[node]:[]),...node.children.flatMap(buttons)]
  }
  const controls=()=>buttons(surface({module:'review'}))
  await controls().find(b=>b.children[0]==='在此项目新建对话').props.onClick()
  assert.deepEqual(calls.slice(1),[
    {cwd:root.cwd,sessionId:child.sessionId,agentPreset:'ptc'},
    {op:'bindReviewChat',module:'review',sessionId:child.sessionId,parentSessionId:root.sessionId},
    {op:'get',sessionId:child.sessionId},
  ])
  assert.equal(selection.get('yeehe.project.review'),'child')
  const rail=controls().filter(b=>b.props.className==='yt-project')
  assert.deepEqual(rail.map(b=>b.props.key),['root','child'])
  assert.equal(rail[1].props['aria-current'],'page')
  rail[0].props.onClick()
  assert.equal(selection.get('yeehe.project.review'),'root')
})
