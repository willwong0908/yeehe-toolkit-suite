// Run with ELECTRON_RUN_AS_NODE=1, the branded Electron executable, and
// an isolated desktop profile path after its normal launcher has prepared it.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {pathToFileURL} = require('node:url')

async function main() {
  const modules = path.resolve(process.argv[2], 'node_modules')
  const vendor = '@deepseek-ai/dsh-llm-pi-ai/lib/index.js'
  const bundled = path.join(process.resourcesPath, 'app.asar/dsh/node_modules', vendor)
  const installed = [path.join(modules, vendor), path.join(modules, '@yeehe/node_modules', vendor)].filter(file => fs.existsSync(file))
  assert.ok(installed.length, 'Expected the desktop profile to have the native adapter')
  for (const file of installed) assert.deepEqual(fs.readFileSync(file), fs.readFileSync(bundled))
  const {apply} = await import(pathToFileURL(bundled))
  let raw = {}
  let adapter, routes, directory
  const events = new Map()
  const record = save => value => { save(value); return {replace: save} }
  const ctx = {
    fiber: {}, inject() {}, get() {}, on: (name, callback) => events.set(name, callback),
    llm: {
      registerModelDiscovery() {},
      registerConfigurableProviders: record(value => { directory = value }),
      registerAdapter(names, instance) {
        adapter = instance
        return record(value => { routes = value })(names)
      },
    },
  }
  process.env.YEEHE_AGENT_BRIDGE = 'http://127.0.0.1:24567/v1'
  delete process.env.YEEHE_COMPANY_SESSION
  apply(ctx, {providers: {get: () => raw}})
  assert.deepEqual(routes, ['yeehe-auto'])
  const models = await adapter.listModels('yeehe-auto')
  assert.deepEqual(models.map(model => model.id), ['auto'])
  assert.deepEqual(models[0].inputModalities, ['text', 'image'])
  const credentials = {resolve: async () => undefined}
  ctx.get = name => name === 'credentials' ? credentials : undefined
  const selection = {provider: 'yeehe-auto', model: 'auto'}
  const request = adapter.stream({...selection, messages: []})
  await assert.rejects(request.next(), error => error.code === 'MISSING_CREDENTIAL')

  const custom = {
    api: 'openai-completions', baseURL: 'http://127.0.0.1:24568/v1',
    models: [{id: 'custom', name: 'Custom'}],
  }
  raw = {'qa-user': custom, 'yeehe-auto': custom}
  events.get('loader/volatile-update')()
  assert.deepEqual([...routes].sort(), ['qa-user', 'yeehe-auto'])
  assert.equal(directory.some(entry => entry.provider === 'yeehe-auto'), false)
  assert.equal((await adapter.prepareCall('qa-user', 'custom')).model.id, 'custom')
  const auto = (await adapter.prepareCall('yeehe-auto', 'auto')).model
  assert.equal(auto.id, 'auto')
  assert.deepEqual(auto.inputModalities, ['text', 'image'])
  // The standalone Electron process lacks the desktop's Cordis peer resolver.
  require('node:module').registerHooks({resolve(specifier, context, next) {
    if (specifier === '@deepseek-ai/dsh-credentials') {
      const file = path.join(process.resourcesPath, 'app.asar/dsh/node_modules', specifier, 'lib/index.js')
      return {url: pathToFileURL(file).href, shortCircuit: true}
    }
    return next(specifier, context)
  }})
  const {legacyRoute} = await import(pathToFileURL(path.join(modules, '@yeehe/dsh-workbench/legacy-route.mjs')))
  await assert.rejects(legacyRoute({credentials}, selection), /登录公司账号/)
  credentials.resolve = async ref => ref === 'YEEHE_COMPANY_SESSION' ? {value: 'fixture-only'} : undefined
  const worker = await legacyRoute({credentials}, selection)
  assert.equal(worker.baseURL, process.env.YEEHE_AGENT_BRIDGE)
  assert.equal(worker.key, 'fixture-only')
  console.log('Passed: upgraded provider catalog, personal provider edits, account gating and worker route.')
}

main().catch(error => { console.error(error); process.exitCode = 1 })
