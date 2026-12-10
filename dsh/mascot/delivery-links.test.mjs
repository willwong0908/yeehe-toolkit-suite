import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {setImmediate as settle} from 'node:timers/promises'
import test from 'node:test'
import {runInNewContext} from 'node:vm'

test('the native slot stays mounted and only backup links for the original turn are shown',async t=>{
  const tail='conversation.chat.turnTail'
  const subscriptions=new Map(), registrations=new Map(), cleanup=[], waiting=[], opened=[]
  const Native=()=>null
  const entry={locale:'deliverables',component:Native}
  let plugin, useIndex=0, error='', rows=[]
  const React={
    createElement:(type,props,...children)=>({type,props,children}),
    useState:()=>[error,value=>{error=value}],
    useSyncExternalStore:(subscribe,read)=>{
      if(!subscriptions.has(useIndex))subscriptions.set(useIndex,subscribe(()=>{}))
      useIndex++
      return read()
    },
  }
  const window={__ModuleLoader__:{load:m=>{plugin=m.factory(()=>React)}}}
  runInNewContext(readFileSync(new URL('./client.mjs',import.meta.url),'utf8'),{
    window,document:{createElement:()=>({getContext:()=>({fillRect(){}})})},
    matchMedia:()=>({matches:false}),AbortController,setTimeout:()=>0,clearTimeout(){},
  })
  plugin.apply({
    effect(fn,title){if(title==='会话结果文件')cleanup.push(fn())},
    on(name,fn){if(name==='dispose')cleanup.push(fn)},
    slots:{entries:name=>name===tail?[entry]:[],subscribe:()=>()=>{},
      inject(name,fn){if(name===tail)fn()},register:(spec,component)=>registrations.set(spec.id,{spec,component})},
    sessions:{list:{getSnapshot:()=>({byId:{}}),subscribe:()=>()=>{}}},
    connection:{rpc:{async call(_api,_service,args,signal){
      if(args.op==='activity')return {ok:true,value:{running:false}}
      assert.equal(args.sessionId,'fixture')
      if(args.op==='deliveryFiles')return {ok:true,value:rows}
      assert.equal(args.op,'taskView')
      return new Promise(resolve=>{
        const done=(revision,filesVersion)=>resolve({ok:true,value:{phase:'idle',tasks:[],revision,filesVersion}})
        signal.addEventListener('abort',()=>done(0,0),{once:true})
        waiting.push(done)
      })
    }}},
  })
  t.after(()=>{for(const stop of subscriptions.values())stop();for(const stop of cleanup)stop()})
  const fallback=registrations.get('yeehe-result-fallback')
  const props={...fallback.spec.inject('fixture'),turn:{turn:3},openFile:async path=>{opened.push(path)}}
  const render=()=>{
    useIndex=0
    assert.equal(entry.component(props).type,Native)
    return fallback.component(props)
  }
  assert.equal(render(),null)
  rows=[{turn:3,path:'/out/native.xlsx',seq:42}]
  waiting.shift()(1,1)
  await settle()
  assert.equal(render(),null,'a native card never gets a duplicate link')
  rows.push({turn:4,path:'/out/another.xlsx',seq:-1},
    {turn:3,path:'C:\\test\\导出.xlsx',seq:-1})
  waiting.shift()(2,2)
  await settle()
  const link=render().children[0]
  assert.equal(link.type,'button')
  assert.equal(link.children[0],'导出.xlsx')
  await link.props.onClick()
  assert.deepEqual(opened,['C:\\test\\导出.xlsx'])
  assert.deepEqual(render().children.filter(Boolean).map(v=>v.children[0]).join(','),'导出.xlsx')
})
