import { createHash, randomUUID } from 'node:crypto'
import { mkdir, readFile, readdir, rm, stat, writeFile, open, realpath } from 'node:fs/promises'
import { basename, dirname, join, resolve } from 'node:path'
import { tmpdir } from 'node:os'

const blockSize = 512 * 1024
const lifetime = 24 * 3600 * 1000
const active = new Set()

function directory(sessionId) {
  const key = createHash('sha256').update(sessionId).digest('hex')
  return join(process.env.DSH_HOME || tmpdir(), 'yeehe-file-intake', key)
}
function paths(session, id) {
  if (!/^[a-f0-9-]{36}$/i.test(id)) throw new Error('无效的文件任务')
  const dir = directory(session)
  return {meta:join(dir,id+'.json'), file:join(dir,id+'.part')}
}
export async function stagedFile(session, id) {
  const {meta,file} = paths(session,id)
  const item = JSON.parse(await readFile(meta,'utf8'))
  if ((await stat(file)).size !== item.size) throw new Error('文件尚未准备好')
  return {filename:item.name, stagedPath:file}
}
export async function discard(session,id) {
  const {meta,file} = paths(session,id)
  await rm(file,{force:true})
  await rm(meta,{force:true})
}
export async function removeSessionFiles(session) {
  const dir = directory(session)
  const actual = await realpath(dir).catch(error => {
    if (error.code !== 'ENOENT') throw error
  })
  if (!actual) return
  const base = await realpath(process.env.DSH_HOME || tmpdir())
  const parent = join(base, 'yeehe-file-intake')
  if (dirname(resolve(actual)) !== parent || basename(actual) !== basename(dir)) throw new Error('项目暂存目录异常')
  await rm(actual,{recursive:true,force:true})
}
export async function stage(session, op, args) {
  if (op === 'begin') {
    const dir = directory(session)
    await mkdir(dir,{recursive:true})
    for (const entry of await readdir(dir)) {
      if (entry.endsWith('.json')) {
        const id = entry.slice(0,-5)
        const stats = await stat(join(dir, entry)).catch(()=>null)
        if (stats && stats.mtimeMs < Date.now()-lifetime && !active.has(id)) await discard(session,id)
      }
    }
    const name=basename(args.name || '')
    if (!name || /[\\/:\x00-\x1f]/.test(name) || !Number.isSafeInteger(args.size) || args.size < 1) throw new Error('请选择有效的非空文件')
    const id=randomUUID(), {meta,file}=paths(session,id)
    await writeFile(meta,JSON.stringify({name,size:args.size}),{flag:'wx'})
    await writeFile(file,'',{flag:'wx'})
    return {id,blockSize}
  }
  const id=args.id
  if (active.has(id)) throw new Error('上一个分片尚未完成')
  active.add(id)
  try {
    if (op==='discard') {await discard(session,id); return {removed:true}}
    const {meta,file}=paths(session,id)
    const {size}=JSON.parse(await readFile(meta,'utf8'))
    if (!Number.isSafeInteger(args.offset) || typeof args.content!=='string' || args.content.length > 4*Math.ceil(blockSize/3)) throw new Error('分片格式错误')
    const bytes=Buffer.from(args.content,'base64')
    if (!bytes.length || bytes.length > blockSize || args.offset+bytes.length>size) throw new Error('分片超出文件大小')
    const fd=await open(file,'r+')
    try {
      const offset=(await fd.stat()).size
      if(offset!==args.offset) throw new Error('文件分片顺序错误，请重新选择文件')
      let written = 0
      while (written < bytes.length) {
        const result = await fd.write(bytes, written, bytes.length-written, offset+written)
        if (!result.bytesWritten) throw new Error('无法写入文件分片')
        written += result.bytesWritten
      }
    } finally {await fd.close()}
    return {offset:args.offset+bytes.length}
  } finally {active.delete(id)}
}
