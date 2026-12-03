import test from 'node:test'
import assert from 'node:assert/strict'
import {confirmAction} from './interaction.mjs'

test('plugin confirmations follow the live session override, default and cancellation', async () => {
  const session = {}
  let choice = '确认执行', prompts = 0
  const ctx = {
    approval:{overrideOf:s => s.policy, config:{policy:'ask'}},
    get:() => ({ask:async () => {
      prompts++
      return {answers:[{id:'approve',selected:[choice]}]}
    }}),
  }
  const exec = {agent:{session}}
  const ask = () => confirmAction(ctx,exec,'发送所选文件？')
  assert.equal(await ask(),true)
  choice = '取消'
  assert.equal(await ask(),false)
  session.policy = 'never'
  assert.equal(await ask(),true)
  assert.equal(prompts,2)
  delete session.policy
  ctx.approval.config.policy = 'never'
  assert.equal(await ask(),true)
  session.policy = 'ask'
  assert.equal(await ask(),false)
  assert.equal(prompts,3)
  let mode='workspace-write'
  ctx.sandboxPolicy={resolve:()=>({mode})}
  ctx.get=()=>({ask:async()=>{mode='read-only';return {answers:[{id:'approve',selected:['确认执行']}]}}})
  await assert.rejects(confirmAction(ctx,exec,'修改文件？',{requiresWrite:true}),/只读/)
  session.policy='never'
  await assert.rejects(confirmAction(ctx,exec,'修改文件？',{requiresWrite:true}),/只读/)
  exec.signal = AbortSignal.abort()
  await assert.rejects(ask(),{name:'AbortError'})
})
