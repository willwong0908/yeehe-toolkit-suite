import assert from 'node:assert/strict'
import test from 'node:test'
import {mkdtempDisposable,writeFile,realpath} from 'node:fs/promises'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {taskDelivery,taskMonitor} from './task-delivery.mjs'

test('only foreground stream and actual tool events change the current session bird',async()=>{
  const hooks={},ctx={on:(type,fn)=>{hooks[type]=fn}}
  const monitor=taskMonitor(ctx)
  const read=id=>monitor.read(id,null,new AbortController().signal)
  const event=(type,data={})=>hooks['session/event']({id:'A'},{type,data})
  event('turn/start')
  assert.equal((await read('A')).phase,'thinking')
  event('tool/call',{callId:'search-1'})
  event('tool/call',{callId:'search-2'})
  event('tool/result',{message:{source:{callId:'search-1'}}})
  assert.equal((await read('A')).phase,'executing')
  event('tool/result',{message:{source:{callId:'search-2'}}})
  assert.equal((await read('A')).phase,'thinking')
  const stream=async function*(){yield {type:'text-delta',text:'reply'}}
  await Array.fromAsync(hooks['llm/stream']({sessionId:'A',purpose:'title'},stream))
  assert.equal((await read('A')).phase,'thinking')
  await Array.fromAsync(hooks['llm/stream']({sessionId:'A'},stream))
  assert.equal((await read('A')).phase,'speaking')
  assert.equal((await read('B')).phase,'idle')
  event('turn/end')
  assert.equal((await read('A')).phase,'idle')
})

test('background export belongs to its original turn and notifies once after the file exists',async t=>{
  const temp=await mkdtempDisposable(join(tmpdir(),'yeehe-delivery-'))
  t.after(()=>temp.remove())
  const cwd=temp.path, file=join(cwd,'本次 结果.xlsx')
  await writeFile(file,'fixture')
  const events=[],notices=[],receipts=[],warnings=[]
  let turn=1
  const session={append:(type,data)=>{events.push([type,data]);return {seq:42}}}
  const ctx={agents:{get:()=>({session}),turnBoundaryOf:()=>({lastTurn:turn})},on(){},logger:{warn:m=>warnings.push(m)}}
  const monitor=taskMonitor(ctx), read=()=>monitor.read('A',null,new AbortController().signal)
  const start=()=>taskDelivery(ctx,{sessionId:'A',cwd,name:'PT'},'AI 审校',m=>notices.push(m),monitor,(...args)=>receipts.push(args))
  const task=start()
  task.update('正在审校',5,8)
  assert.equal((await read()).tasks[0].done,5)
  turn=2
  task.finish('已导出',[file,file])
  task.finish('已导出',[file])
  assert.equal((await read()).tasks.length,0)
  assert.equal(events.length,1)
  assert.equal(receipts.length,1)
  assert.deepEqual(receipts[0],['A',1,[{path:await realpath(file),description:'AI 审校'}],42])
  assert.equal(notices.length,1)
  start().finish('已导出',[join(cwd,'缺失.xlsx')])
  assert.equal(receipts.length,1)
  assert.ok(warnings.length)
  assert.match(notices.at(-1),/不可用/)
})

test('native card refresh is independent from history and backup links are used only on append failure',async t=>{
  const temp=await mkdtempDisposable(join(tmpdir(),'yeehe-delivery-'))
  t.after(()=>temp.remove())
  const file=join(temp.path,'导出.xlsx')
  await writeFile(file,'fixture')
  for(const [native,history,version,expectedSeq] of [
    ['ok','fail',1,undefined],
    ['void','ok',1,undefined],
    ['fail','ok',1,-1],
    ['fail','fail',0,undefined],
  ]){
    const events=[],saved=[],notices=[]
    const session={append:(type,row)=>{
      if(native==='fail')throw Error('native fixture')
      events.push([type,row])
      if(native==='ok')return {seq:42}
    }}
    const ctx={agents:{get:()=>({session}),turnBoundaryOf:()=>({lastTurn:3})},
      on(){},logger:{warn(){}}}
    const monitor=taskMonitor(ctx)
    const delivery=taskDelivery(ctx,{sessionId:'fixture',cwd:temp.path},'翻译',
      notice=>notices.push(notice),monitor,(...args)=>{
        if(history==='fail')throw Error('history fixture')
        saved.push(args)
      })
    delivery.finish('已导出',[file])
    delivery.finish('已导出',[file])
    assert.equal((await monitor.read('fixture',null,new AbortController().signal)).filesVersion,version)
    assert.equal(events.length,native==='fail'?0:1)
    assert.equal(saved.length,history==='fail'?0:1)
    if(saved.length)assert.equal(saved[0][3],expectedSeq)
    assert.equal(notices.length,1)
    if(version)assert.match(notices[0],/已导出$/)
    else assert.match(notices[0],/未能添加到会话.*项目输出目录/)
  }
})
