import assert from 'node:assert/strict'
import test from 'node:test'
import {skillToolActivation} from './skill-tools.mjs'

function fixture(events=[],header) {
  const listeners={},reads=[]
  const ctx={on:(name,fn)=>{listeners[name]=fn},get:()=>({}),sessionQuery:{
    async observeSession(id){reads.push(id);return {events,[Symbol.dispose](){}}}
  }}
  const gate=skillToolActivation(ctx)
  const session={id:'chat',requestHeader:()=>header}
  const step={agent:{session}}
  return {ctx,gate,step,listeners,reads}
}
const skill='yeehe-desktop-maintenance',tools=['yeehe_plugin_repair','yeehe_sidebar_plugin']
test('fresh sessions declare maintenance only after a successful native skill load or explicit invocation',async()=>{
  const {gate,step,listeners,reads}=fixture()
  const admitted=gate(skill,tools)
  assert.equal(await admitted(step),false)
  const exec={...step,name:'skill',arguments:{name:skill}}
  listeners['tools/result'](exec,{isError:true})
  assert.equal(await admitted(step),false)
  listeners['tools/result'](exec,{isError:false})
  assert.equal(await admitted(step),true)
  assert.equal(await gate('yeehe-desktop-help',['yeehe_help'])(step),false)
  const other={agent:{session:{id:'other'}}}
  assert.equal(await admitted(other),false)
  listeners['session/event'](other.agent.session,{type:'user/message',data:{source:{kind:'skill-invocation',name:skill}}})
  assert.equal(await admitted(other),true)
  assert.deepEqual(reads,[])
})
test('resume supports native declarations, nested PTC calls and successful direct skill loads',async()=>{
  const saved=(type,data)=>({type,data})
  const examples=[
    [{tools:[{name:tools[0]}]},[],true],
    [{tools:[{name:'run_code'}]},[saved('tool/ptc-dispatch',{name:tools[1],isError:true})],true],
    [{tools:[{name:'run_code'}]},[saved('tool/ptc-dispatch',{name:'skill',arguments:{name:skill},isError:false})],true],
    [{tools:[{name:'run_code'}]},[saved('tool/ptc-dispatch',{name:'skill',arguments:{name:skill},isError:true})],false],
    [{tools:[]},[saved('tool/call',{name:'skill',callId:'c',arguments:JSON.stringify({name:skill})}),
      saved('tool/result',{message:{toolCallId:'c',isError:false}})],true],
    [{tools:[]},[saved('user/message',{source:{kind:'user'},content:[{type:'text',text:skill}]})],false],
  ]
  for(const [header,events,expected] of examples){
    const {gate,step,reads}=fixture(events,header)
    const admitted=gate(skill,tools)
    assert.deepEqual(await Promise.all([admitted(step),admitted(step)]),[expected,expected])
    assert.equal(await admitted(step),expected)
    assert.ok(reads.length<=1)
  }
})
test('an unreadable restored history keeps legacy access and never scans repeatedly',async()=>{
  const {ctx,gate,step}=fixture([],{tools:[{name:'run_code'}]})
  let reads=0,warnings=0
  ctx.sessionQuery.observeSession=async()=>{reads++;throw Error('offline')}
  ctx.logger={warn(){warnings++}}
  const admitted=gate(skill,tools)
  assert.deepEqual(await Promise.all([admitted(step),admitted(step)]),[true,true])
  assert.equal(await admitted(step),true)
  assert.deepEqual([reads,warnings],[1,1])
})
