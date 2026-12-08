import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { registerHooks } from 'node:module'
import worker from '../src/index.js'
import { sendFeedback } from '../../../dsh/workbench/repair-feedback.mjs'

const hook = registerHooks({ resolve(name, context, next) {
  if (name === '@deepseek-ai/dsh-tools') return { url: 'data:text/javascript,export const defineTool=x=>x', shortCircuit: true }
  return next(name, context)
} })
const { installProductFeedback } = await import('../../../dsh/workbench/product-feedback.mjs')
hook.deregister()

const environment = { FEISHU_APP_ID: 'fixture', FEISHU_APP_SECRET: 'fixture' }
const normalize = value => value.normalize('NFKC').trim().replace(/\s+/gu, ' ').toLowerCase()

function payload(module, summary, app_version = '0.1.16') {
  const hash = createHash('sha256').update(JSON.stringify([normalize(module), normalize(summary)])).digest('hex')
  return { app_version, feedback: `[译禾产品建议 ${hash}]\n功能：${module}\n建议：${summary}` }
}

async function submit(body) {
  return worker.fetch(new Request('https://test.invalid/feedback', {
    method: 'POST', body: JSON.stringify(body),
  }), environment)
}

function sendFromDesktop(sessionId, summary) {
  const quote = '希望小助手增加这个功能：' + summary
  const events = [
    { type: 'turn/start', seq: 1 },
    { type: 'user/message', seq: 2, data: { role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text: quote }] } },
  ]
  let tool
  const ctx = {
    tools: { register(value) { tool = value } }, systemPrompt: { section() {} },
    sessionQuery: { observeSession: async () => ({ events, inheritedEventCount: 0, [Symbol.dispose]() {} }) },
    get(name) { assert.equal(name, 'userQuestions'); return { ask: async ({questions}) => ({answers:[{id:questions[0].id, selected:['确认提交']}]}) } },
  }
  installProductFeedback(ctx, (report, options) => sendFeedback(report, {
    ...options, fetchImpl: (url, request) => worker.fetch(new Request(url, request), environment),
  }))
  return tool.execute({ module: 'AI 审校', summary, quote }, { agent: { session: { id: sessionId } } })
}

test('concurrent suggestions and later retries share one Feishu receipt', async t => {
  const rows = new Map()
  let creates = 0
  const waiting = Promise.withResolvers()
  let searches = 0
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const { pathname, searchParams } = new URL(url)
    assert.equal(new URL(url).hostname, 'open.feishu.cn')
    if (pathname.endsWith('/internal')) return Response.json({ code: 0, tenant_access_token: 'fixture' })
    let data
    if (pathname.endsWith('/fields')) {
      data = { items: ['反馈','日期','截图','日志'].map(field_name => ({ field_name })) }
    } else if (pathname.endsWith('/records/search')) {
      const { filter, field_names } = JSON.parse(options.body)
      assert.deepEqual(field_names, ['反馈'])
      const [condition] = filter.conditions
      assert.equal(condition.operator, 'contains')
      assert.equal(condition.field_name, '反馈')
      const [marker] = condition.value
      assert.match(marker, /^\[译禾产品建议 [0-9a-f]{64}\]$/u)
      const items = [...rows.values()].filter(row => row.fields['反馈'][0].text.includes(marker))
      // Force the first two callers to observe the same empty snapshot.
      if (++searches === 2) waiting.resolve()
      await waiting.promise
      data = { items }
    } else if (pathname.endsWith('/records')) {
      const token = searchParams.get('client_token')
      assert.match(token, /^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-8[\da-f]{3}-[\da-f]{12}$/u)
      creates++
      if (rows.has(token)) return Response.json({ code: 2, msg: 'duplicate token' })
      const { fields } = JSON.parse(options.body)
      const row = { record_id: 'rec' + creates, fields: { '反馈': [{ type:'text', text: fields['反馈'] }] } }
      rows.set(token, row)
      if (creates === 1) throw new Error('write succeeded but response was lost')
      data = { record: row }
    } else assert.fail(pathname)
    return Response.json({ code: 0, data })
  })
  const suggestions = [payload('审校','支持 ＡＩ  检索'), payload('审校','支持 ai 检索','0.1.17')]
  const responses = await Promise.all(suggestions.map(submit))
  const receipts = await Promise.all(responses.map(r => r.json()))
  assert(receipts.every(r => r.ok && r.record_id === 'rec1'))
  assert.equal(rows.size, 1)
  const retry = await (await submit(suggestions[0])).json()
  assert.equal(retry.existing, true)
  assert.equal(retry.record_id, 'rec1')
  assert.equal(creates, 2)
  const other = await (await submit(payload('翻译','支持 AI 检索'))).json()
  assert.equal(other.existing, false)
  assert.notEqual(other.record_id, retry.record_id)
  const first = await sendFromDesktop('session1','希望增加 ＡＩ 检索。')
  const second = await sendFromDesktop('session2','希望增加 ai  检索。')
  assert.equal(first.submitted, true)
  assert.equal(first.existing, false)
  assert.equal(second.submitted, true)
  assert.equal(second.existing, true)
  assert.equal(second.record_id, first.record_id)
  assert.equal(second.fingerprint, first.fingerprint)
  assert.equal(creates, 4)
})

test('rejects mismatched suggestion identifiers before contacting Feishu', async t => {
  t.mock.method(globalThis, 'fetch', () => assert.fail('unexpected Feishu request'))
  const body = payload('审校','按语言过滤')
  body.feedback = body.feedback.replace('过滤', '排序')
  assert.equal((await submit(body)).status, 400)
})
