import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { setImmediate as tick } from 'node:timers/promises'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

// Mount the real, registered DSH report with per-component hooks and a local RPC fixture.
function reportFixture(rpc) {
  const instances = new Map(), effects = [], slots = new Map()
  let plugin, hooks, cursor
  const h = (type, props, ...children) => ({ type, props: props || {}, children })
  function useState(initial) {
    const state = hooks, index = cursor++
    if (!(index in state)) state[index] = typeof initial === 'function' ? initial() : initial
    return [state[index], value => { state[index] = typeof value === 'function' ? value(state[index]) : value }]
  }
  const react = {
    createElement: h, Fragment: Symbol('fragment'), useState,
    cloneElement: (el, props) => ({ ...el, props: { ...el.props, ...props } }),
    useRef: value => useState(() => ({ current: value }))[0],
    useEffect(fn, deps) {
      const state = hooks, index = cursor++, previous = state[index]
      if (!previous || !deps || deps.some((val, i) => val !== previous.deps?.[i])) {
        effects.push(() => { previous?.cleanup?.(); state[index] = { deps, cleanup: fn() } })
      }
    },
  }
  const window = new EventTarget()
  window.__ModuleLoader__ = { load: entry => { plugin = entry.factory(() => react) } }
  runInNewContext(readFileSync(new URL('./client.mjs', import.meta.url), 'utf8'), {
    window, document: new EventTarget(), CustomEvent, setTimeout: () => 1, clearTimeout() {},
  })
  plugin.apply({ slots: { inject: (_, fn) => fn(), register: ({ name }, fn) => slots.set(name, fn) } })
  const report = slots.get('yeehe.workbench.report')({ sessionId: 'project', reportId: 'task', rpc })
  return () => {
    const elements = []
    function visit(node, path) {
      if (Array.isArray(node)) return node.forEach((child, i) => visit(child, `${path}/${child?.props?.key ?? i}`))
      if (!node?.type) return
      if (typeof node.type === 'function') {
        const id = `${path}/${node.type.name}`
        if (!instances.has(id)) instances.set(id, [])
        hooks = instances.get(id); cursor = 0
        return visit(node.type(node.props), id)
      }
      elements.push(node)
      visit(node.children, path)
    }
    visit(report, 'report')
    effects.splice(0).forEach(fn => fn())
    return elements
  }
}

test('the desktop report ignores once, accepts a reason later, and keeps learning questions out of the report', async () => {
  const writes = []
  let feedback = null
  const render = reportFixture(async (service, request) => {
    assert.equal(service, 'review')
    if (request.op === 'report') {
      const row = { id: 'result', has_issue: !feedback, kind: feedback ? 'clean' : 'issue', feedback }
      return { id: 'task', offset: 0, rows: [row], counts: { [row.kind]: 1 }, filteredTotal: 1, total: 1, status: 'completed' }
    }
    if (request.op === 'learningActivity') {
      return { questions: [{ id: 'legacy', prompt: '旧版遗留的范围问题', options: [] }], enabled: true, feedbackRevision: writes.length }
    }
    assert.equal(request.op, 'ignore')
    assert.equal(request.taskId, 'task')
    assert.equal(request.resultId, 'result')
    writes.push(request.reason)
    feedback = { decision: 'disagree', reason: request.reason }
    return { changed: 1, caseOnly: request.reason ? 0 : 1, learningEnabled: true, learningSubmitted: !!request.reason }
  })
  const button = label => {
    const result = render().find(el => el.type === 'button' && el.children[0] === label)
    assert.ok(result, `missing button: ${label}`)
    assert.ok(!result.props.disabled, `disabled button: ${label}`)
    return result
  }
  render()
  await tick()
  await button('忽略').props.onClick()
  assert.deepEqual(writes, [''])
  await tick()
  assert.ok(!render().some(el => el.children.includes('旧版遗留的范围问题')))
  await button('补充原因').props.onClick()
  const reason = '角色名采用项目术语库中的固定译名。'
  render().find(el => el.type === 'textarea' && el.props['aria-label'] === '忽略原因').props.onChange({ target: { value: reason } })
  await button('保存原因').props.onClick()
  assert.deepEqual(writes, ['', reason])
})

test('a failed review with no completed rows can still open its report', async () => {
  const instances = new Map(), effects = [], slots = new Map()
  let plugin, hooks, cursor
  const h = (type, props, ...children) => ({ type, props: props || {}, children })
  function useState(initial) {
    const state = hooks, index = cursor++
    if (!(index in state)) state[index] = typeof initial === 'function' ? initial() : initial
    return [state[index], value => { state[index] = typeof value === 'function' ? value(state[index]) : value }]
  }
  const react = {
    createElement: h, Fragment: Symbol('fragment'), useState,
    useRef: value => useState(() => ({ current: value }))[0],
    useEffect(fn, deps) {
      const state = hooks, index = cursor++, previous = state[index]
      if (!previous || !deps || deps.some((val, i) => val !== previous.deps?.[i]))
        effects.push(() => { previous?.cleanup?.(); state[index] = { deps, cleanup: fn() } })
    },
  }
  const window = new EventTarget()
  window.__ModuleLoader__ = { load: entry => { plugin = entry.factory(() => react) } }
  runInNewContext(readFileSync(new URL('./client.mjs', import.meta.url), 'utf8'), {
    window, document: new EventTarget(), CustomEvent, setTimeout: () => 1, clearTimeout() {},
  })
  plugin.apply({ slots: { inject: (_, fn) => fn(), register: ({ name }, fn) => slots.set(name, fn) } })
  const opened = []
  const panel = slots.get('yeehe.workbench.tool')({
    sessionId: 'project', view: 'tasks', openReport: task => opened.push(task.id),
    rpc: async (_service, request) => {
      assert.equal(request.op, 'status')
      return { tasks: [
        { id: 'failed', target_language: '英语', completed_count: 0, total_count: 4, status: 'failed' },
        { id: 'waiting', target_language: '日语', completed_count: 0, total_count: 4, status: 'pending' },
      ] }
    },
  })
  function render() {
    const elements = []
    function visit(node, path) {
      if (Array.isArray(node)) return node.forEach((child, i) => visit(child, `${path}/${child?.props?.key ?? i}`))
      if (!node?.type) return
      if (typeof node.type === 'function') {
        const id = `${path}/${node.type.name}`
        if (!instances.has(id)) instances.set(id, [])
        hooks = instances.get(id); cursor = 0
        return visit(node.type(node.props), id)
      }
      elements.push(node)
      visit(node.children, path)
    }
    visit(panel, 'tasks')
    effects.splice(0).forEach(fn => fn())
    return elements
  }
  render()
  await tick()
  const buttons = render().filter(el => el.type === 'button' && el.children[0] === '打开报告')
  assert.equal(buttons.length, 2)
  assert.equal(buttons[0].props.disabled, false)
  assert.equal(buttons[1].props.disabled, true)
  await buttons[0].props.onClick()
  assert.deepEqual(opened, ['failed'])
})
