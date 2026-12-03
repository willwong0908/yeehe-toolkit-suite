import assert from 'node:assert/strict'
import {test} from 'node:test'
import {runDriver,sameReviewModel} from './run-driver.mjs'

test('long model requests survive tool poll deadlines and always run once',async()=>{
  const driver=runDriver(15)
  driver.bind('session','run')
  const gate=Promise.withResolvers()
  let calls=0
  const work=()=>{calls++;return gate.promise}
  let wakeups=0,jobDone
  const background=pending=>{wakeups++;jobDone=pending;return 'review-123'}
  const replies=await Promise.all([driver.poll('session','run',work,background),driver.poll('session','run',work,background)])
  assert.deepEqual(replies.map(r=>r.state),['background','background'])
  assert.equal(replies[0].jobId,replies[1].jobId)
  gate.resolve({state:'finished'})
  assert.deepEqual((await jobDone).value,{state:'finished'})
  assert.equal(calls,1);assert.equal(wakeups,1)
})

test('a cancelled or replaced run cannot obtain another batch',async()=>{
  const driver=runDriver()
  const run=driver.bind('session','previous')
  const gate=Promise.withResolvers()
  const poll=driver.poll('session','previous',()=>gate.promise)
  driver.bind('session','new')
  assert.equal(run.controller.signal.aborted,true)
  gate.resolve({state:'submitted'})
  await assert.rejects(poll,/停止/)
  await assert.rejects(driver.poll('session','previous',()=>assert.fail('stale work')),/runId/)
  driver.stop('session','previous')
  assert.equal(driver.current('session'),'new')
  driver.stop('session','new')
  assert.equal(driver.current('session'),undefined)
})

test('recognizes a change in provider, model, reasoning or output limit',()=>{
  const route={provider:'test',model:'chat',reasoningEffort:'high',maxTokens:4096}
  assert(sameReviewModel(route,{...route}))
  for(const key of Object.keys(route))assert(!sameReviewModel(route,{...route,[key]:undefined}))
})
