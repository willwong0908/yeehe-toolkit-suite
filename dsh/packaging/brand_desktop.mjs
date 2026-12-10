// Rebuild only the MIT desktop shell's presentation layer with Electron's ASAR
// writer, including the pinned right-sidebar adapter for embedded project chats.
import { readFileSync } from 'node:fs'
import { join, normalize } from 'node:path'
import { pathToFileURL } from 'node:url'
import { Readable } from 'node:stream'
import { companyModelRuntime, verifiedModelCapacities } from '../workbench/company-auto.mjs'
import { patchCompanyWelcome, patchWelcomePreload } from './company-welcome.mjs'
import { patchContextGuard, patchPressureBackoff } from './pressure-backoff.mjs'
import { patchContextBudget, patchSmallWindowSafety } from './context-budget.mjs'
import { brandUpdates, brandUpdatePreload } from './update-patch.mjs'

const [source, output, toolkit, assets, icon, appVersion, dshVersion] = process.argv.slice(2)
const asar = await import(pathToFileURL(toolkit))
const brand = '译禾小助手'
const copyright = 'DeepSeek Harness © 2026 DeepSeek · MIT'
const replacements = new Map()
const bytes = file => readFileSync(join(assets, file))
const add = (name, content) => replacements.set(name, Buffer.isBuffer(content) ? content : Buffer.from(content))

const pkg = JSON.parse(asar.extractFile(source, 'package.json'))
if (pkg.version !== dshVersion || pkg.main !== 'lib/main.js') throw Error('不支持的 DSH 桌面外壳版本')
// Keep the upstream version and package identity used by Host compatibility checks.
pkg.productName = brand
delete pkg.dshMandatoryUpdatePolicy
delete pkg.dshDesktopUpdateChannel
pkg.main = 'lib/yeehe-entry.mjs'
add('package.json', JSON.stringify(pkg, null, 2))
add('lib/yeehe-entry.mjs', bytes('desktop-entry.mjs'))
add('lib/company-bridge.mjs', bytes('company-bridge.mjs'))
add('lib/yeehe-gateway-ca.pem', bytes('../../feishu-transfer-ca.pem'))
add('lib/preload-welcome.cjs',patchWelcomePreload(asar.extractFile(source,normalize('lib/preload-welcome.cjs')).toString('utf8'),one))
add('lib/yeehe-updates.mjs', bytes('yeehe-updates.mjs'))
const preload = brandUpdatePreload(asar.extractFile(source, normalize('lib/preload-app.cjs')).toString('utf8'), appVersion)
add('lib/preload-app.cjs', one(preload,
  'pick: () => electron.ipcRenderer.invoke(DESKTOP_IPC.directoryPick)',
  'pick: () => electron.ipcRenderer.invoke(DESKTOP_IPC.directoryPick), pickWorkbook: () => electron.ipcRenderer.invoke(DESKTOP_IPC.directoryPick, "workbook")'))
add('renderer/welcome.html', bytes('welcome.html'))
add('renderer/yeehe-welcome.css', bytes('welcome.css'))
add('renderer/yeehe-welcome.js', bytes('welcome.js'))
add('renderer/yeehe-icon.png', readFileSync(icon))
// Windows displays About and updater prompts inside an app-owned WebContentsView.
const dialogCss = asar.extractFile(source, normalize('renderer/update-dialog.css')).toString('utf8')
add('renderer/update-dialog.css', dialogCss + `
#title { padding-inline-start: 36px; background: url("yeehe-icon.png") left top / 28px 28px no-repeat; image-rendering: pixelated; }
`)

function one(text, before, after) {
  if (text.split(before).length !== 2) throw Error('DSH 外壳资源与固定版本不一致：' + before)
  return text.replace(before, after)
}
// DSH 0.2.2-rc.5 mounts its file viewers only for the main conversation.
// Give its existing view manager the visible plugin conversation as well. This
// preserves native tab retention, workspace isolation, layout and float actions.
const rightbarPath = 'dsh/node_modules/@deepseek-ai/dsh-client-ui-sidebar-right/lib/client.js'
let rightbar = asar.extractFile(source, normalize(rightbarPath)).toString('utf8')
rightbar = one(rightbar, 'function RightbarRoot(', `
function yeeheProject(panelId) {
  const project = globalThis.__yeeheProjectSidebar;
  return project && panelId === project.panelId ? project.sessionId : undefined;
}
function RightbarRoot(`)
rightbar = one(rightbar, 'info=>info.activePanelId===null', 'info=>info.activePanelId===null||!!yeeheProject(info.activePanelId)')
rightbar = one(rightbar,
  'const sync=()=>{views.select(current.getSnapshot().key)};const unsubscribe=current.subscribe(sync);sync();return()=>{unsubscribe();views.dispose()}',
  `const panels=ctx.layout.panelInfo;
  let queued=false,disposed=false;
  const sync=()=>{
    if(queued||disposed)return;
    queued=true;
    queueMicrotask(()=>{
      queued=false;if(disposed)return;
      const panel=panels.getSnapshot().activePanelId;
      views.select(panel===null?current.getSnapshot().key:yeeheProject(panel));
    });
  };
  const unsubscribe=current.subscribe(sync),unpanel=panels.subscribe(sync);
  globalThis.addEventListener('yeehe:project-sidebar',sync);sync();
  return()=>{disposed=true;unsubscribe();unpanel();globalThis.removeEventListener('yeehe:project-sidebar',sync);views.dispose()}`)
rightbar = one(rightbar, 'show(layout.panelInfo.getSnapshot().activePanelId===null?selected?.sessionId:void 0)',
  'const panel=layout.panelInfo.getSnapshot().activePanelId;show(panel===null||yeeheProject(panel)===selected?.sessionId?selected?.sessionId:void 0)')
add(rightbarPath, rightbar)
const adaptedFiles = new Map([[rightbarPath, rightbar]])
// Keep Auto in the native adapter so personal provider settings remain editable
// and a profile saved by a previous release cannot remove the company route.
const adapterPath = 'dsh/node_modules/@deepseek-ai/dsh-llm-pi-ai/lib/index.js'
let adapter = asar.extractFile(source, normalize(adapterPath)).toString('utf8')
adapter = one(adapter, 'const next = resolveProfiles(structuredClone(raw), "deferred");',
  'const next = resolveProfiles({...structuredClone(raw), "yeehe-auto":companyAutoProfile()}, "deferred");')
adapter = one(adapter, 'for (const [provider, profile] of profiles) declare(provider, profile.displayName, profile.catalogError);',
  'for (const [provider, profile] of profiles) if (provider !== "yeehe-auto") declare(provider, profile.displayName, profile.catalogError);')
// Discoverable before sign-in. Inference still resolves the company credential.
adapter = one(adapter, 'await this.config.resolveApiKey(provider, profile);',
  'if (provider !== "yeehe-auto") await this.config.resolveApiKey(provider, profile);')
adapter = one(adapter,'const profiles = () => {','let companyRevision;\nconst profiles = () => {')
adapter = one(adapter,'if (raw === lastRaw && memoized !== void 0) return memoized;',
  'if (raw === lastRaw && memoized !== void 0 && companyRevision === yeeheCompanyRuntime.revision) return memoized;')
adapter = one(adapter,'lastRaw = raw;','lastRaw = raw; companyRevision = yeeheCompanyRuntime.revision;')
adapter = one(adapter,'return Promise.resolve().then(() => {\n\t\t\tconst snapshot = this.current();\n\t\t\treturn this.modelInfo(snapshot, provider, model);',
  'return Promise.resolve().then(async () => {\n\t\t\tif (provider === "yeehe-auto") await yeeheCompanyRuntime.refresh(() => this.config.resolveApiKey(provider,this.profileOf(this.current(),provider)),_signal);\n\t\t\tconst snapshot = this.current();\n\t\t\treturn this.modelInfo(snapshot, provider, model);')
adapter = one(adapter,'prepareCall(provider, model, _signal) {\n\t\tconst snapshot = this.current();',
  'async prepareCall(provider, model, _signal) {\n\t\tif(provider==="yeehe-auto") await yeeheCompanyRuntime.refresh(() => this.config.resolveApiKey(provider,this.profileOf(this.current(),provider)),_signal);\n\t\tconst snapshot = this.current();')
adapter = one(adapter,'async *streamWithSnapshot(options, snapshot) {',
  'async *streamWithSnapshot(options, snapshot) {\n\t\tif(options.provider==="yeehe-auto"){await yeeheCompanyRuntime.refresh(() => this.config.resolveApiKey(options.provider,this.profileOf(snapshot,options.provider)),options.signal);snapshot=this.current();}')
adapter = one(adapter,'context: { contextWindow: resolvedModel.contextWindow },',
  'context: { contextWindow: resolvedModel.contextWindow },\n\t\t\tmaxOutputTokens: resolvedModel.maxTokens,')
adapter = one(adapter,'...options.maxTokens === void 0 ? {} : { maxTokens: options.maxTokens },',
  '...options.maxTokens === void 0 ? {} : { maxTokens: options.maxTokens },\n' +
  '...(options.provider === "yeehe-auto" && options.maxTokens === void 0 ? {onPayload: payload => yeeheCompanyRuntime.payload(payload)} : {}),')
adapter = 'const yeeheCompanyRuntime=('+companyModelRuntime.toString()+')('+JSON.stringify(verifiedModelCapacities)+');\n' +
  'const companyAutoProfile=()=>yeeheCompanyRuntime.profile();\n' + patchContextGuard(adapter, one)
adapter = one(adapter,'if (replyOutOfRoom(options, model, context, clampMaxTokensToContext)) {',
  'if (!(options.provider === "yeehe-auto" && yeeheCompanyRuntime.passThrough) && replyOutOfRoom(options, model, context, clampMaxTokensToContext)) {')
add(adapterPath, adapter)
adaptedFiles.set(adapterPath, adapter)
// Once the runtime resolves a default, its numeric value can equal a user's
// explicit cap. Use the original intent, not the number, at dispatch.
const runtimePath='dsh/node_modules/@deepseek-ai/dsh-llm/lib/index.js'
let llmRuntime=asar.extractFile(source,normalize(runtimePath)).toString('utf8')
llmRuntime=one(llmRuntime, 'dispatch: (options) => adapterCall.stream(options)',
  'dispatch: (options) => adapterCall.stream(options.provider === "yeehe-auto" && adapterDefaults.maxTokens === true ? {...options, maxTokens: void 0} : options)')
llmRuntime=one(llmRuntime, 'dispatch = (options) => adapterCall.stream(options);',
  'const inheritedMaxTokens = options.provider === "yeehe-auto" && options.maxTokens === void 0;\n' +
  'dispatch = (options) => adapterCall.stream(inheritedMaxTokens ? {...options, maxTokens: void 0} : options);')
add(runtimePath,llmRuntime)
adaptedFiles.set(runtimePath,llmRuntime)
const officialPath='dsh/node_modules/@deepseek-ai/dsh-llm-deepseek/lib/index.js'
let official=asar.extractFile(source,normalize(officialPath)).toString('utf8')
official=one(official,'const DEFAULT_MAX_TOKENS = 256e3;','const DEFAULT_MAX_TOKENS = 393216;')
official=one(official,'maxTokens: config.maxTokens ?? 256e3,','maxTokens: config.maxTokens ?? 393216,')
add(officialPath,official)
adaptedFiles.set(officialPath,official)
const compactionPath = 'dsh/node_modules/@deepseek-ai/dsh-compaction-basic/lib/index.js'
const compaction = patchContextBudget(patchPressureBackoff(asar.extractFile(source, normalize(compactionPath)).toString('utf8'), one),one)
add(compactionPath, compaction)
adaptedFiles.set(compactionPath, compaction)
const simpleOptionsPath = 'dsh/node_modules/@earendil-works/pi-ai/dist/api/simple-options.js'
const simpleOptions = patchSmallWindowSafety(asar.extractFile(source, normalize(simpleOptionsPath)).toString('utf8'), one)
add(simpleOptionsPath, simpleOptions)
adaptedFiles.set(simpleOptionsPath, simpleOptions)

// DSH retains the general chat as mainView behind every plugin panel. Actions
// that change the general chat must only resolve while that chat is visible.
function adaptClient(module, changes) {
  const path = 'dsh/node_modules/@deepseek-ai/dsh-client-ui-' + module + '/lib/client.js'
  let sourceText = asar.extractFile(source, normalize(path)).toString('utf8')
  for (const [before, after] of changes) sourceText = one(sourceText, before, after)
  adaptedFiles.set(path, sourceText)
  add(path, sourceText)
}
adaptClient('workspace', [[
  'const current=()=>Object.values(ctx.sessions.list.getSnapshot().byId).find(row=>(row.retainedBy.mainView??0)>0);const addReason=',
  'const current=()=>ctx.layout.panelInfo.getSnapshot().activePanelId===null?Object.values(ctx.sessions.list.getSnapshot().byId).find(row=>(row.retainedBy.mainView??0)>0):void 0;const addReason='
]])
// Use the enclosing loader entry, since the renderer's default registrant is
// the name of the effect that registers the slot.
adaptClient('renderer', [[
  'function register(rawOptions,component){const options=rawOptions;',
  `function register(rawOptions,component){
    let options=rawOptions;
    if(options.name==="sidebar.panellist"){
      for(let fiber=this.ctx.fiber;fiber&&fiber.uid!==0;fiber=fiber.parent?.fiber){
        const owner=fiber.entry?.options.name;
        if(owner){options={...options,registrant:owner};break;}
        if(fiber.parent?.fiber===fiber)break;
      }
    }`
]])
adaptClient('sidebar', [
  ['function PanelRow({id,label,wide,', 'function PanelRow({id,label,owner,contextMenu,wide,'],
  ['"aria-current":active?`page`:void 0,onClick:()=>{const entry=officialEntry(id);',
   `"aria-current":active?"page":void 0,...contextMenu?.getTriggerProps(
      typeof owner==="string"&&owner===owner.toLowerCase()&&!owner.startsWith("@yeehe/")&&!owner.startsWith("@deepseek-ai/")
        ?{kind:"yeehe.sidebar-plugin",value:{owner,id}}:void 0),
    onClick:()=>{const entry=officialEntry(id);`],
  ['usePanelInfo,t,renderSlot,renderFactorySlot}){const panels=', 'usePanelInfo,t,renderSlot,renderFactorySlot,useContextMenu}){const contextMenu=useContextMenu?.();const panels='],
  ['.map(({id,label})=>(0,react_jsx_runtime.jsx)(PanelRow,{id,label,wide,',
   '.map(({id,label,owner})=>(0,react_jsx_runtime.jsx)(PanelRow,{id,label,owner,contextMenu,wide,'],
  ['.map(({options})=>{const id=options.id;return{id,order:',
   '.map(({options,registrant})=>{const id=options.id;return{id,owner:registrant,order:'],
  ['panel.id===candidate.id&&panel.order===candidate.order',
   'panel.id===candidate.id&&panel.owner===candidate.owner&&panel.order===candidate.order']
])
adaptClient('plugin-manager', [
  ['const inject=[`slots`,`locale`,`remote`,`remote.pluginManager`',
   'const inject=[`contextMenus`,`slots`,`locale`,`remote`,`remote.pluginManager`'],
  [',state.confirm===null?null:(0,react_jsx_runtime.jsx)(ConfirmDialog,{name:packageText(state.packages.find(pkg=>pkg.name===state.confirm?.packageName)??{name:state.confirm.packageName},resolveText).title,t,onConfirm:props.confirm,onCancel:props.cancelConfirm})',
   ''],
  ['function PluginRefreshToast(', `function PluginUninstallOverlay({usePluginManager,resolveText,t,confirm,cancelConfirm}){
    const state=usePluginManager(snapshot=>snapshot);
    if(state.confirm===null)return null;
    const {packageName}=state.confirm;
    const pkg=state.packages.find(row=>row.name===packageName)??{name:packageName};
    return (0,react_jsx_runtime.jsx)(ConfirmDialog,{name:packageText(pkg,resolveText).title,t,onConfirm:confirm,onCancel:cancelConfirm});
  }function PluginRefreshToast(`],
  ['function PluginRefreshToast({usePluginManager,dismissNotice,t}){const notice=usePluginManager(state=>state.notice);if(notice?.kind!==`refresh-failed`)return null;',
   `function PluginRefreshToast({usePluginManager,usePanelInfo,dismissNotice,t}){
    const notice=usePluginManager(state=>state.notice);
    const onManager=usePanelInfo(info=>info.activePanelId===PANEL_ID);
    if(notice?.kind!=="refresh-failed"&&(onManager||!notice||!(notice.kind==="restart"||notice.kind==="failed"&&notice.action==="uninstall")))return null;`],
  ['hooks:{pluginManager:face.hooks.pluginManager},dismissNotice:face.dismissNotice',
   'hooks:{pluginManager:face.hooks.pluginManager,panelInfo:ctx.layout.panelInfo},dismissNotice:face.dismissNotice'],
  ['yield ctx.slots.inject(`main`,function*(){const handle=createNavigationStore()',
   `yield ctx.slots.inject("shell.overlay",()=>ctx.slots.register({
      name:"shell.overlay",id:"plugin-manager.uninstall",locale:NS,inject:()=>face
    },PluginUninstallOverlay));
    const removable=(owner,id)=>{
      if(owner.startsWith("@yeehe/")||owner.startsWith("@deepseek-ai/"))return false;
      const state=controller.getSnapshot();
      const pkg=state.packages.find(row=>row.name===owner);
      const panels=ctx.slots.entriesOfSlot("sidebar.panellist").filter(entry=>entry.options.id===id);
      return panels.length===1&&panels[0].registrant===owner&&pkg?.installed&&!pkg.official&&
        pkg.removable&&pkg.readOnlyReason===void 0&&!bundleBusy(state,owner)&&state.confirm===null;
    };
    yield ctx.contextMenus.register({id:"yeehe.sidebar-plugin.uninstall",target:"yeehe.sidebar-plugin",order:100,
      async resolve({owner,id}){
        if(controller.getSnapshot().status!=="ready")await controller.load();
        if(!removable(owner,id))return [];
        return [{id:"uninstall",label:ctx.locale.bind(NS)("uninstall"),danger:true,
          run:()=>{if(removable(owner,id))face.uninstall(owner);}}];
      }
    });
    yield ctx.slots.inject(\x60main\x60,function*(){const handle=createNavigationStore()`]
])
adaptClient('open-in-app', [[
  'const target=()=>{if(ctx.layout.panelInfo.getSnapshot().activePanelId!==null)return void 0;const session=Object.values(ctx.sessions.list.getSnapshot().byId).find(row=>(row.retainedBy.mainView??0)>0);',
  'const target=()=>{const panel=ctx.layout.panelInfo.getSnapshot().activePanelId;const rows=ctx.sessions.list.getSnapshot().byId;const project=globalThis.__yeeheProjectSidebar;const session=panel===null?Object.values(rows).find(row=>(row.retainedBy.mainView??0)>0):project&&project.panelId===panel?rows[project.sessionId]:void 0;'
]])
adaptClient('agent-preset', [
  ['const inject=[`slots`,`sessions`,`locale`,', 'const inject=[`layout`,`slots`,`sessions`,`locale`,'],
  ['const captureBlankSessionSync=()=>{const summary=', 'const captureBlankSessionSync=()=>{if(ctx.layout.panelInfo.getSnapshot().activePanelId!==null)return async()=>{};const summary='],
  ['if(seat===void 0||sessionId===void 0||binding===void 0||seats.get(binding)!==seat)', 'if(ctx.layout.panelInfo.getSnapshot().activePanelId!==null||seat===void 0||sessionId===void 0||binding===void 0||seats.get(binding)!==seat)']
])
adaptClient('cordis', [
  ['const inject=[`slots`,`locale`,`remote`,`remote.dynamicCordisRunner`','const inject=[`layout`,`slots`,`locale`,`remote`,`remote.dynamicCordisRunner`'],
  ['function CordisPanel({wide,useSessions,','function CordisPanel({wide,usePanelInfo,useSessions,'],
  ['id:`cordis-panel`,locale:NS,inject:()=>({hooks:{inventory,','id:`cordis-panel`,locale:NS,inject:()=>({hooks:{panelInfo:ctx.layout.panelInfo,inventory,'],
  ['const current=useSessions(state=>Object.values(state.byId).find(session=>(session.retainedBy.mainView??0)>0)?.id);',
   `const panel=usePanelInfo(info=>info.activePanelId);
    const general=useSessions(state=>Object.values(state.byId).find(session=>(session.retainedBy.mainView??0)>0)?.id);
    const project=react.useSyncExternalStore(subscribeProject,()=>globalThis.__yeeheProjectSidebar);
    const current=panel===null?general:project?.panelId===panel?project.sessionId:void 0;`],
  ['function CordisPanel({','function subscribeProject(listener){globalThis.addEventListener("yeehe:project-sidebar",listener);return()=>globalThis.removeEventListener("yeehe:project-sidebar",listener)}function CordisPanel({']
])
let main = patchCompanyWelcome(asar.extractFile(source, normalize('lib/main.js')).toString('utf8'),one)
// Both Excel controls use the parented DSH shell dialog, including its existing
// window ownership, top-frame checks, cancellation and duplicate-dialog handling.
main = one(main, 'ipcMain.handle(DESKTOP_IPC.directoryPick, async (event) => {',
  'ipcMain.handle(DESKTOP_IPC.directoryPick, async (event, kind) => {')
main = one(main, 'dialog.showOpenDialog(window, { properties: ["openDirectory", "createDirectory"] })',
  'dialog.showOpenDialog(window, kind === "workbook" ? { title: "选择比对工作簿", properties: ["openFile"], filters: [{ name: "Excel 工作簿", extensions: ["xlsx", "xlsm"] }] } : { properties: ["openDirectory", "createDirectory"] })')
// These are display-copy keys in the upstream locale table, not paths or provider identities.
main = main.replace(/(\b(?:aboutMenu|aboutProduct|hideApplication|quitApplication|openApplication|quitTitle|startupFailed|welcomeTitle):\s*")([^"\n]*)"/g,
  (_match, key, value) => key + value.replaceAll('DeepSeek Harness', brand) + '"')
main = one(main, 'detail: formatDesktopMessage(locale.messages.aboutVersion, { version: app.getVersion() })',
  'detail: ' + JSON.stringify('版本 ' + appVersion + '\nDeepSeek Harness ' + dshVersion + '\n' + copyright))
main = one(main, 'applicationName: "DeepSeek Harness",\n\t\tapplicationVersion: app.getVersion(),',
  'applicationName: ' + JSON.stringify(brand) + ',\n\t\tapplicationVersion: ' + JSON.stringify(appVersion) + ',')
main = one(main, 'copyright: "",\n\t\ticonPath: applicationIconPath',
  'copyright: ' + JSON.stringify(copyright) + ',\n\t\ticonPath: applicationIconPath')
main = one(main, 'join(process.resourcesPath, "tray.ico")', 'join(process.resourcesPath, "yeehe-tray.ico")')
main = one(main, 'join(process.resourcesPath, "icon.png")', 'join(process.resourcesPath, "yeehe-icon.png")')
// The standalone assistant does not own the user's deep links for upstream DSH.
main = one(main, 'if (app.isPackaged || process.env.DSH_DESKTOP_DEV_APP === "1") app.setAsDefaultProtocolClient("dsh");', '')
add('lib/main.js', brandUpdates(main, appVersion, one))

const streams = []
function file(name, data, stat, unpacked = false) {
  streams.push({ type:'file', path:name, unpacked, stat,
    streamGenerator:() => Readable.from([data ?? asar.extractFile(source, normalize(name))]) })
}
for (const full of asar.listPackage(source)) {
  const name = full.slice(1).replaceAll('\\', '/')
  const original = asar.statFile(source, normalize(name), false)
  if ('files' in original) {
    streams.push({ type:'directory', path:name, unpacked:!!original.unpacked })
  } else {
    if (original.link || original.executable) throw Error('发现意外的非 Windows 资源：' + name)
    const changed = replacements.get(name)
    file(name, changed, {size:changed?.length ?? original.size, mode:0o644}, !!original.unpacked)
    replacements.delete(name)
  }
}
for (const [name, data] of replacements) file(name, data, {size:data.length, mode:0o644})
await asar.createPackageFromStreams(output, streams)
// Check the complete official host and its dependencies, including unpacked native modules.
for (const full of asar.listPackage(source)) {
  const name = full.slice(1).replaceAll('\\', '/')
  if (!name.startsWith('dsh/')) continue
  const before = asar.statFile(source, normalize(name), false)
  const after = asar.statFile(output, normalize(name), false)
  if (adaptedFiles.has(name)) {
    if (!asar.extractFile(output,normalize(name)).equals(Buffer.from(adaptedFiles.get(name))) || after.unpacked !== before.unpacked)
      throw Error('桌面适配资源校验失败：' + name)
    continue
  }
  if (before.integrity?.hash !== after.integrity?.hash || before.size !== after.size ||
      !!before.unpacked !== !!after.unpacked) throw Error('DSH 核心文件不一致：' + name)
}
