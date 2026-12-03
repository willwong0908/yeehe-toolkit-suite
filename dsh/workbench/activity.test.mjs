import assert from 'node:assert/strict'
import test from 'node:test'
import {createActivity} from './activity.mjs'

test('idle mascot activity leaves no request open for the desktop update lock', async t => {
  t.mock.timers.enable({apis:['setTimeout']})
  const activity = createActivity()
  const signal = new AbortController().signal
  const initial = activity.read(undefined, signal)
  assert.deepEqual(initial, {running:false, revision:0})
  // An older renderer can still wait for a revision, but it must drain well
  // within the native desktop coordinator's 10s deadline.
  const oldRequest = activity.read(initial.revision, signal)
  let drained = false
  oldRequest.then(() => { drained = true })
  t.mock.timers.tick(2500)
  await Promise.resolve()
  assert.equal(drained, true)
  const notifications = []
  activity.subscribe(running => notifications.push(running))
  await activity.during(() => {
    assert.deepEqual(activity.read(undefined, signal), {running:true, revision:1})
  })
  assert.deepEqual(activity.read(undefined, signal), {running:false, revision:2})
  assert.deepEqual(notifications, [true,false])
})
