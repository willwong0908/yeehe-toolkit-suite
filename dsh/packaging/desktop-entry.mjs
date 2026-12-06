// Native branding for the Yeehe distribution. The upstream desktop main keeps
// ownership of credential storage, local Host startup, IPC and window security.
import { app, shell } from 'electron'
import { existsSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

const brand = '译禾小助手'
const launcher = resolve(process.resourcesPath, '..', '..', '译禾小助手.exe')
const source = !existsSync(launcher)
const appId = source ? 'Yeehe.Assistant.Source' : 'Yeehe.Assistant.Desktop'
const taskbarIcon = join(process.resourcesPath, 'yeehe-tray.ico')
const relaunchCommand = source ? process.env.YEEHE_SOURCE_RELAUNCH : '"' + launcher + '"'
app.setName(brand)
app.setAppUserModelId(appId)
app.once('ready', () => {
  const installedLinks = join(process.resourcesPath, 'yeehe-shortcuts.txt')
  if (!existsSync(installedLinks)) return
  for (const link of readFileSync(installedLinks, 'utf16le').trim().split(/\r?\n/)) {
    try {
      const current = shell.readShortcutLink(link)
      if (resolve(current.target).toLowerCase() === launcher.toLowerCase() &&
          (current.appUserModelId !== appId || current.icon !== taskbarIcon)) {
        shell.writeShortcutLink(link, 'update', { target: launcher, appUserModelId: appId, icon: taskbarIcon, iconIndex: 0 })
      }
    } catch {
      // Users may remove or replace either shortcut after installation.
    }
  }
})
app.on('browser-window-created', (_event, window) => {
  window.setIcon(join(process.resourcesPath, 'yeehe-icon.png'))
  window.setAppDetails({ appId, appIconPath: taskbarIcon, appIconIndex: 0,
    ...(relaunchCommand && {relaunchCommand, relaunchDisplayName: brand}) })
  window.setTitle(brand)
  window.on('page-title-updated', (event, title) => {
    if (!title || /DeepSeek Harness/i.test(title)) {
      event.preventDefault()
      window.setTitle(title ? title.replace(/DeepSeek Harness/gi, brand) : brand)
    }
  })
})
if(process.env.YEEHE_TRANSLATION_PREVIEW!=='1'){
  const {startCompanyBridge}=await import('./company-bridge.mjs')
  const bridge=await startCompanyBridge(new URL('./yeehe-gateway-ca.pem', import.meta.url))
  process.env.YEEHE_AGENT_BRIDGE=bridge.baseURL
  app.once('will-quit',bridge.close)
}
await import('./main.js')
