import {existsSync, readFileSync, renameSync, writeFileSync} from 'node:fs'
import {join} from 'node:path'
import {createRequire} from 'node:module'
import {defineTool} from '@deepseek-ai/dsh-tools'

const slugPattern = /^[a-z][a-z0-9-]{0,63}$/
const packagePattern = /^(?:@[a-z0-9][a-z0-9-]{0,63}\/)?[a-z][a-z0-9-]{0,63}$/
const json = value => JSON.stringify(value, null, 2) + '\n'

function template(profile, panel, title) {
  // Anchor to the running Harness distribution, including its ASAR in Desktop.
  const modulePaths = createRequire(profile.installAnchor).resolve.paths('@deepseek-ai/dsh-agent-preset')
  const dir = modulePaths.map(path => join(path, '@deepseek-ai/dsh-agent-preset/skills/dsh-doc/templates/decoration'))
    .find(path => existsSync(join(path, 'package.json')))
  if (!dir) throw Error('当前 DSH 安装中缺少 dsh-doc 官方模板。')
  const original = name => readFileSync(join(dir, name), 'utf8')
  const pkg = '@local/' + panel
  const manifest = JSON.parse(original('package.json'))
  manifest.name = pkg
  manifest.dsh.client.inject = ['@deepseek-ai/dsh-client-ui-layout', '@deepseek-ai/dsh-client-ui-sidebar']
  manifest.files = ['index.js', 'client.js', 'cordis.patch.yml', 'icon.svg']
  delete manifest.exports['./locale/*.json']
  const client = `window.__ModuleLoader__.load({
  id: ${JSON.stringify(pkg)},
  factory(require) {
    const h = require('react').createElement
    const panel = ${JSON.stringify(panel)}
    const title = ${JSON.stringify(title)}
    function Page() {
      return h('section', {style: {padding: 24}}, h('h1', null, title))
    }
    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist', id: panel, label: title
        }, ({size = 16}) => h('svg', {viewBox: '0 0 24 24', width: size, height: size,
          fill: 'none', stroke: 'currentColor', 'aria-hidden': true},
          h('rect', {x: 3, y: 4, width: 18, height: 16, rx: 3}),
          h('path', {d: 'M9 4v16'}))))
        ctx.slots.inject('main', () => ctx.slots.register({name: 'main', key: panel}, Page))
      }
    }
  }
})
`
  return {'package.json':json(manifest), 'index.js':original('index.js'),
    'cordis.patch.yml':original('cordis.patch.yml').replaceAll('my-decoration', panel),
    'client.js':client, 'icon.svg':original('icon.svg')}
}

export function sidebarInstalls(ctx) {
  const records = new Map()
  let registry, pending, dirty = false, disposed = false
  const file = join(ctx.profileContext.dir, 'yeehe-sidebar-installs.json')
  if (existsSync(file)) {
    for (const item of JSON.parse(readFileSync(file, 'utf8'))) {
      delete item.observed
      records.set(JSON.stringify([item.session,item.package]), item)
    }
  }
  function save() {
    writeFileSync(file + '.tmp', json([...records.values()]))
    renameSync(file + '.tmp', file)
  }
  async function reconcile() {
    if (!records.size || disposed) return
    dirty = true
    if (pending) return pending
    pending = (async () => {
      while (dirty && !disposed) {
        dirty = false
        const [bundles, plugins] = await Promise.all([ctx.pluginManager.listBundles(), ctx.pluginManager.listPlugins()])
        if (disposed) return
        let changed = false
        for (const r of records.values()) {
          const bundle = bundles.find(b => b.name === r.package)
          const hosts = plugins.filter(p => p.moduleName === r.package)
          const host = hosts.some(p => p.fiberPhase === 'active')
          const entry = registry?.sidebar.includes(r.panel)
          const page = registry?.main.includes(r.panel)
          const state = !bundle?.installed ? 'not-installed'
            : bundle.availability === 'missing' ? 'package-missing'
            : !bundle.enabled ? 'disabled'
            : hosts.some(p => p.fiberPhase === 'failed') ? 'host-failed'
            : !host ? 'waiting-for-host'
            : !registry ? 'waiting-for-desktop'
            : !entry || !page ? 'missing-client-slot' : 'ready'
          const observed = {state, host, sidebar:entry ?? null, main:page ?? null}
          if (JSON.stringify(r.observed) !== JSON.stringify(observed)) { r.observed = observed; changed = true }
        }
        if (changed) save()
      }
    })()
    try { await pending } finally { pending = undefined }
  }
  let retry
  function refresh() {
    reconcile().catch(error => {
      if (disposed) return
      ctx.logger.warn('侧栏安装状态读取失败', error)
      clearTimeout(retry)
      retry = setTimeout(refresh, 5000)
    })
  }
  ctx.on('plugin-manager/operation', op => {
    if (op.reason === 'install' && op.phase !== 'started') {
      for (const r of records.values()) if (op.target === r.package && op.time >= r.since) {
        r.receipt = {phase:op.phase, application:op.application, errorCode:op.errorCode, restartReason:op.restartReason}
        save()
      }
      refresh()
    }
  }, {global:true})
  ctx.on('plugin-manager/changed', refresh, {global:true})
  ctx.effect(() => () => { disposed = true; clearTimeout(retry) })
  refresh()
  ctx.tools.register(defineTool({
    name:'yeehe_sidebar_plugin',
    description:'生成当前 DSH 侧栏插件文件，或在原生 plugin_manager 安装前登记观察、安装后查询桌面实际状态。查询不会重装。',
    parameters:{action:{type:'string',required:true,enum:['template','watch','status']},
      panel:{type:'string',description:'侧栏 id，与 main key 相同'}, title:{type:'string'},
      package:{type:'string',description:'现有插件的完整包名，默认 @local/<panel>'}},
    output:{schema:{type:'object',additionalProperties:true},render:(_args,v)=>[{type:'text',text:JSON.stringify(v)}]},
    async execute(args, exec) {
      const session = exec.agent?.id
      if (!session) throw Error('请在工作区会话中调用。')
      if (args.action !== 'status') {
        if (!slugPattern.test(args.panel ?? '')) throw Error('panel 需要小写英文 id。')
        const pkg = args.package ?? '@local/' + args.panel
        if (!packagePattern.test(pkg)) throw Error('需要完整的插件包名。')
        if (args.action === 'template') {
          const title = args.title?.trim()
          if (!title || title.length > 100) throw Error('请提供侧栏显示名称。')
          return {package:'@local/'+args.panel, panel:args.panel, files:template(ctx.profileContext,args.panel,title)}
        }
        records.set(JSON.stringify([session,pkg]), {session, package:pkg, panel:args.panel, since:new Date().toISOString()})
        save()
      }
      const record = recent(session, args.package)
      if (!record) return {state:'not-watched'}
      await reconcile()
      const {session:_, ...result} = record
      const state = result.observed?.state
      const next = {
        disabled:'包已安装。若本次用户要求启用，请用原生 plugin_manager set_bundle 启用这个包并重新查询，无需重装。',
        'not-installed':'当前配置尚未安装此包。若原安装正在进行，等待它结束；先核对原生安装日志及待审批构建项。',
        'missing-client-slot':'核对客户端模块加载错误和 sidebar.panellist 的 id、main 的 key。',
        'waiting-for-host':'核对原生插件清单的加载阶段和是否要求重启。',
        'host-failed':'读取原生 Host 加载诊断并修复插件。'
      }[state]
      return {...result,...(next ? {next} : {})}
    },
  }))
  function recent(session, pkg) {
    if (pkg) return records.get(JSON.stringify([session,pkg]))
    return [...records.values()].filter(r => r.session === session).sort((a,b) => b.since.localeCompare(a.since))[0]
  }
  ctx.systemPrompt.section({name:'yeehe-sidebar-install',order:218,text:({agent})=>{
    const record = recent(agent?.id)
    return '为用户创建左侧插件时，先用 yeehe_sidebar_plugin(template) 获取随本机 DSH 的骨架，写入工作区，补业务逻辑。已有插件可直接使用。安装前用 watch 登记实际包名和 panel，再用原生 plugin_manager 安装并启用。回执丢失、断线或重启后用 status 核实；不要因缺回执重复安装。ready 表示两个客户端插槽就绪，功能验收另需打开面板实际操作。'
      + (record ? ' 当前会话最近一次桌面检查：'+JSON.stringify({package:record.package,panel:record.panel,...record.observed,receipt:record.receipt}) : '')
  }})
  return async observed => {
    if (!['sidebar','main'].every(k => Array.isArray(observed[k]) && observed[k].length <= 1024 && observed[k].every(s=>typeof s==='string' && s.length<=256))) throw Error('无效的桌面插槽列表')
    const next = {sidebar:observed.sidebar, main:observed.main}
    if (JSON.stringify(registry) === JSON.stringify(next)) return
    registry = next
    await reconcile()
  }
}
