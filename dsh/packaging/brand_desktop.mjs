// Rebuild only the MIT desktop shell's presentation layer with Electron's ASAR
// writer, including the pinned right-sidebar adapter for embedded project chats.
import { readFileSync } from 'node:fs'
import { join, normalize } from 'node:path'
import { pathToFileURL } from 'node:url'
import { Readable } from 'node:stream'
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
let main = asar.extractFile(source, normalize('lib/main.js')).toString('utf8')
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
  if (name === rightbarPath) {
    if (!asar.extractFile(output,normalize(name)).equals(Buffer.from(rightbar)) || after.unpacked !== before.unpacked)
      throw Error('项目会话右栏资源校验失败')
    continue
  }
  if (before.integrity?.hash !== after.integrity?.hash || before.size !== after.size ||
      !!before.unpacked !== !!after.unpacked) throw Error('DSH 核心文件不一致：' + name)
}
