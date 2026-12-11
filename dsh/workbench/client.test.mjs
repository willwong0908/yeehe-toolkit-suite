import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {setImmediate as tick} from 'node:timers/promises'
import test from 'node:test'
import {runInNewContext} from 'node:vm'

function loadWorkbench(rpc) {
  const factories = [], registered = []
  let plugin
  const h = (type, props, ...children) => ({type, props: props || {}, children})
  const host = {context: null}
  const React = {
    createElement: h, Fragment: Symbol('fragment'), createContext: () => ({Provider: 'provider'}),
    useState: initial => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffect() {}, useRef: value => ({current: value}),
    useSyncExternalStore: (_subscribe, get) => get(),
    useLayoutEffect() {}, useCallback: fn => fn, useMemo: value => value(),
    useContext: () => host.context,
  }
  const icons = new Proxy({}, {get: () => () => null})
  const window = new EventTarget()
  window.__ModuleLoader__ = {load: entry => {plugin = entry.factory(name => name === 'react' ? React : icons)}}
  const document = new EventTarget()
  document.head = new EventTarget()
  document.title = ''
  runInNewContext(readFileSync(new URL('./client.mjs', import.meta.url), 'utf8'), {
    window, document, CustomEvent, localStorage: {getItem: () => null, setItem() {}},
    MutationObserver: class { observe() {} disconnect() {} },
    setTimeout: () => 1, clearTimeout() {},
  })
  const ctx = {
    effect(fn) { const stop = fn(); return () => stop?.() },
    inject() {},
    slots: {
      inject(_name, fn) { fn() },
      register(spec, component) { registered.push({spec, component}) },
      registerFactory(_spec, fn) { factories.push(fn) },
      entries: () => [], entriesOfSlot: () => [], subscribe: () => () => {},
    },
    sidebarRightTabs: {register() {}},
    sessions: {list: {getSnapshot: () => [], subscribe: () => () => {}}, binding: () => null, retain: () => ({ready: Promise.resolve(), release() {}})},
    workspaces: {list: {getSnapshot: () => [], subscribe: () => () => {}}},
    conversation: {input: {for: () => ({state: {getSnapshot: () => ({draft: '', occurrences: []})}, focus() {}}), requestDraftInitialization() {}}},
    connection: {rpc: {call: async (_path, _method, payload) => rpc(payload)}},
    layout: {selectPanel() {}},
    uiWorkspace: {startSession() {}},
  }
  plugin.apply(ctx)
  const surface = factories.find(fn => {
    try { return fn({module: 'review'}).type?.name === 'ProjectSurface' || fn({module: 'review'}).props?.api } catch { return false }
  })
  const view = factories.map(fn => {
    try { return fn({module: 'review', nativeChat: () => null, renderSlot: () => null, renderFactorySlot: () => null}) } catch { return null }
  }).find(el => el?.props?.api)
  return {api: view.props.api, element: view, h, registered, host}
}

test('a failed project refresh keeps the signed-in project list and shows the error', async () => {
  let fail = false
  const {api} = loadWorkbench(async payload => {
    if (payload.op !== 'overview') return {ok: true, value: {}}
    if (fail) return {ok: false, error: {message: '列表刷新失败'}}
    return {ok: true, value: {auth: {configured: true, username: 'will'}, projects: [{sessionId: 'p', module: 'review', name: '审校一'}]}}
  })
  await tick()
  assert.equal(api.overview().auth.configured, true)
  assert.equal(api.overview().projects[0].name, '审校一')
  fail = true
  await api.refreshOverview()
  assert.equal(api.overview().auth.configured, true)
  assert.equal(api.overview().projects[0].name, '审校一')
  assert.equal(api.overview().error, '列表刷新失败')
})

test('selected library and language controls expose the current value', async () => {
  const project = {
    sessionId: 'p', module: 'review', name: '审校一', cwd: '/tmp/review',
    resources: {reviewIntensity: '高', sourceLanguage: '简体中文', targetLanguage: '英语', tb: '很长的项目术语库名称', tm: '', remoteTB: '[]', remoteTM: '[]'},
  }
  const {api, registered, host} = loadWorkbench(async payload => {
    if (payload.op === 'overview') return {ok: true, value: {auth: {configured: true}, projects: [project], languageOptions: []}}
    return {ok: true, value: {}}
  })
  host.context = {api, project}
  const options = registered.find(entry => entry.spec?.id === 'yeehe-project-options')
  assert.ok(options, 'missing project input options')
  function walk(node, found = []) {
    if (!node || typeof node !== 'object') return found
    if (Array.isArray(node)) { node.forEach(child => walk(child, found)); return found }
    if (node.type === 'button') found.push(node)
    walk(node.children, found)
    if (typeof node.type === 'function') walk(node.type(node.props), found)
    return found
  }
  const buttons = walk(options.component({}))
  const intensity = buttons.find(button => String(button.children).includes('审校强度'))
  const language = buttons.find(button => String(button.children).includes('源语言'))
  const terms = buttons.find(button => String(button.children).includes('术语库'))
  assert.ok(intensity, 'missing review intensity control')
  assert.match(intensity.props.title, /高/)
  assert.match(intensity.props['aria-label'], /高/)
  assert.ok(language, 'missing source language control')
  assert.match(language.props['aria-label'], /简体中文/)
  assert.match(terms.props.title, /很长的项目术语库名称/)
  assert.match(terms.props['aria-label'], /很长的项目术语库名称/)
})
