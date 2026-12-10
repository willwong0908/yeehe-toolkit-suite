import {createHash} from 'node:crypto'
import {createReadStream} from 'node:fs'
import {realpath} from 'node:fs/promises'
import {basename,extname,isAbsolute,relative,resolve,sep} from 'node:path'

// .xls already has a native reader in the installed preprocessing workflow.
const legacyOffice = new Set(['.doc','.odt','.ppt','.odp','.ods'])
const needsOffice = name => legacyOffice.has(extname(name).toLowerCase())
let adapters
async function formats() {
  if (!adapters) {
    let url
    try { url = new URL('file-formats.mjs',import.meta.resolve('@yeehe/dsh-translation-preview/package.json')) }
    catch { url = new URL('../translation-preview/file-formats.mjs',import.meta.url) }
    adapters = import(url.href)
  }
  return adapters
}

export async function officeInputs(kit, op, args, sessionId, workspace, signal, originals, list) {
  const files = originals || []
  if (!['inspect_source','read_rows','preview','classic_start'].includes(op)) return files
  // Listing attachment names and paths requires no conversion.
  if (op === 'inspect_source' && args.includeHeaders === false) return files
  let selected
  if (op === 'read_rows' || op === 'preview') selected = [args.file]
  else if (op === 'classic_start' && args.files) selected = args.files.map(f => f.path)
  else {
    const manifest = await list({path:args.path,includeHeaders:false})
    // Document previews supply their own source. Only an ODS header request needs OfficeKit here.
    selected = manifest.files.filter(f => op !== 'inspect_source' || extname(f.name).toLowerCase() === '.ods').map(f => f.path)
  }
  const byId = new Map(files.map(f => [f.id,f]))
  for (const id of new Set(selected)) {
    const original = byId.get(id)
    const name = original?.name || id
    if (!needsOffice(name)) continue
    let path = original?.path
    if (!path) {
      if (isAbsolute(id)) throw Error('请选择工作区相对路径或当前聊天附件。')
      const root = await realpath(workspace)
      path = await realpath(resolve(root,id))
      const child = relative(root,path)
      if (child === '..' || child.startsWith('..'+sep) || isAbsolute(child)) throw Error('文件不在本会话的项目目录。')
    }
    if (!kit?.convertTo) throw Error('此文件需桌面版 Office 转换组件，请先另存为现代 Office 格式。')
    const hash = createHash('sha256')
    for await (const chunk of createReadStream(path,{signal})) hash.update(chunk)
    const version = hash.digest('hex')
    const {fileFormat,convertedAttachment} = await formats()
    const ref = await convertedAttachment(kit,sessionId,{attachmentId:id,name:basename(name)},path,fileFormat(name),version,signal)
    byId.set(id,{id,name:original?.name || basename(name),path:ref.localPath,adapterName:ref.name,originalPath:path,version,projectSource:!original})
  }
  return [...byId.values()]
}
