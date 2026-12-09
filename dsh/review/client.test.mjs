import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { setImmediate as tick } from 'node:timers/promises'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

// Mount the real, registered DSH report with per-component hooks and a local RPC fixture.
function reportFixture(rpc, slot='yeehe.workbench.report', props={ sessionId:'project', reportId:'task' }) {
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
  react.useLayoutEffect=react.useEffect
  const window = new EventTarget()
  window.__ModuleLoader__ = { load: entry => { plugin = entry.factory(() => react) } }
  runInNewContext(readFileSync(new URL('./client.mjs', import.meta.url), 'utf8'), {
    window, document: new EventTarget(), CustomEvent, setTimeout: () => 1, clearTimeout() {},
  })
  plugin.apply({ connection:{rpc:{call:rpc}}, slots: { inject: (_, fn) => fn(), register: ({ name }, fn) => slots.set(name, fn) } })
  const report = slots.get(slot)({ ...props, rpc })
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

test('a saved rule receipt revokes the displayed project rule and revision, and allows retry after failure',async()=>{
  let requests=0
  const result={state:'saved',receipt:'已记住 A 项目的按钮译法。',projectId:'project-A',ruleId:'project/abc',ruleVersion:3}
  const render=reportFixture(async(path,endpoint,args)=>{
    assert.deepEqual([path,endpoint],['/api','yeehe/review'])
    assert.deepEqual({...args},{op:'revokeProjectRule',sessionId:'project-A',id:'project/abc',expectedRuleVersion:3})
    return ++requests===1?{ok:false,error:{message:'暂时无法保存'}}:{ok:true,value:{changed:true}}
  },'tool.call.toolview',{callId:'call-id',phase:'result',block:{content:[{type:'text',text:JSON.stringify(result)}]}})
  const undo=()=>render().find(el=>el.type==='button'&&el.children.includes('撤销'))
  const first=undo()
  await Promise.all([first.props.onClick(),first.props.onClick()])
  assert.equal(requests,1)
  assert.ok(render().some(el=>el.props.role==='alert'&&el.children.includes('暂时无法保存')))
  await undo().props.onClick()
  assert.equal(requests,2)
  assert.equal(undo(),undefined)
})

test('the project rules panel can withdraw a chat instruction even with automatic learning disabled',async()=>{
  const rule={id:'project/test',text:'本项目的权限按钮 Allow 统一译为允许',updatedVersion:4}
  let present=true
  const render=reportFixture(async(service,request)=>{
    assert.equal(service,'review')
    if(request.op==='memory')return {version:0,rules:[],events:[],questions:[],history:[],
      options:{learning_enabled:false,cache_enabled:false},projectRules:present?[rule]:[]}
    assert.deepEqual({...request},{op:'revokeProjectRule',id:rule.id,expectedRuleVersion:4})
    present=false
    return {changed:true}
  },'yeehe.workbench.tool',{sessionId:'A',view:'rules'})
  render();await tick()
  assert.ok(render().some(el=>el.children.includes(rule.text)))
  await render().find(el=>el.type==='button'&&el.children.includes('撤销')).props.onClick()
  assert.ok(!render().some(el=>el.children.includes(rule.text)))
})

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
