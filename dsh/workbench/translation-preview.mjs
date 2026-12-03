import {basename,dirname,join,resolve} from 'node:path'
import {mkdirSync} from 'node:fs'
import {LlmAdapter} from '@deepseek-ai/dsh-llm'
import {projectAction} from './projects.mjs'

export const previewEnabled = process.env.YEEHE_TRANSLATION_PREVIEW === '1'
const provider = 'yeehe-preview'
const model = 'translation-demo'

function sameFolder(a,b) {
  const canonical = p => process.platform === 'win32' ? resolve(p).toLowerCase() : resolve(p)
  return canonical(a) === canonical(b)
}

function previewDirectory() {
  const path = process.env.YEEHE_TRANSLATION_PREVIEW_PROJECT
  if (!path) throw Error('未配置样板文件夹，请从翻译样板启动器打开。')
  return resolve(path)
}
export function isPreviewDirectory(path) {
  if (!previewEnabled || !path) return false
  const initial = previewDirectory()
  return sameFolder(path,initial) || sameFolder(dirname(path),join(dirname(initial),'翻译项目'))
}
export function previewProjects() {
  if (!previewEnabled) return []
  return projectAction('list',{}).filter(p=>p.module==='translate'&&isPreviewDirectory(p.cwd))
}
export function createPreviewFolder(name) {
  if (!previewEnabled) throw Error('请从翻译样板启动器打开。')
  name=typeof name==='string'?name.trim():''
  if (!name || name.length>65 || /[<>:"/\\|?*\x00-\x1f]/.test(name) ||
      /[. ]$/.test(name) || /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)/i.test(name))
    throw Error('请输入可以用作 Windows 文件夹名称的项目名。')
  const cwd=join(dirname(previewDirectory()),'翻译项目',name)
  if (previewProjects().some(p=>sameFolder(p.cwd,cwd)||p.name.toLocaleLowerCase()===name.toLocaleLowerCase()))
    throw Error('已有同名项目，请直接在项目栏选择。')
  mkdirSync(cwd,{recursive:true})
  return {cwd,name:basename(cwd),provider,model}
}
export function previewProject() {
  if (!previewEnabled) return null
  const cwd = previewDirectory()
  const project = previewProjects().find(p => sameFolder(p.cwd,cwd))
  return {cwd,name:basename(cwd),sessionId:project?.sessionId,provider,model}
}

export async function bindPreview(host,sessionId) {
  const preview = previewProject()
  if (!preview || typeof sessionId !== 'string') throw Error('请从翻译样板启动器打开。')
  const header = host.sessions.get(sessionId)?.header ?? (await host.sessionPersistence.stat(sessionId))?.header
  if (!isPreviewDirectory(header?.cwd)) throw Error('请打开样板文件夹对应的会话。')
  const existing = previewProjects().find(p=>sameFolder(p.cwd,header.cwd))
  if (existing) return existing.sessionId
  return projectAction('bind',{module:'translate',name:basename(header.cwd),sessionId},header.cwd).sessionId
}

function humanTurnText(messages) {
  const start = messages.findLastIndex(message => message.role === 'assistant') + 1
  return messages.slice(start)
    .filter(message => message.role === 'user' && message.source?.kind === 'user')
    .flatMap(message => message.content.filter(block => block.type === 'text').map(block => block.text))
    .join('\n').trim()
}

export function installPreviewModel(ctx) {
  if (!previewEnabled) return
  async function* stream(options) {
    options.signal?.throwIfAborted()
    let reply
    if (options.purpose) {
      reply = 'AI 翻译样板'
    } else {
      const preview = ctx.get('yeeheTranslationPreview')
      if (options.sessionId && preview?.isPreview(options.sessionId)) {
        // DSH also delivers clock, workspace and other context as user-role messages.
        const text = humanTurnText(options.messages)
        reply = text ? (await preview.feedback(options.sessionId,text)).reply : '可以在聊天框中输入想调整的翻译风格。'
      } else {
        reply = '请点击左侧「AI 翻译」，在样板项目中试译和调整风格。'
      }
    }
    options.signal?.throwIfAborted()
    yield {type:'block-start',index:0,blockType:'text'}
    yield {type:'text-delta',index:0,text:reply}
    yield {type:'block-end',index:0,block:{type:'text',text:reply}}
    yield {type:'finish',reason:{kind:'stop'}}
  }
  class PreviewAdapter extends LlmAdapter {
    providerInfo() { return {id:provider,name:'译禾本地样板'} }
    async listModels() { return [await this.resolveModel(provider,model)] }
    async resolveModel(route,id) {
      if (route !== provider || id !== model) throw Error('未知的本地样板模型。')
      return {provider:route,id,name:'本地交互样板',inputModalities:['text'],context:{contextWindow:131072}}
    }
    stream(options) { return stream(options) }
  }
  ctx.llm.registerAdapter([provider],new PreviewAdapter())
  // Only this adapter answers local demo requests. Real provider selections must
  // reach their own native adapter, including auxiliary requests.
}
