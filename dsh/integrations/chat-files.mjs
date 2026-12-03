import {createHash,randomUUID} from 'node:crypto'
import {constants} from 'node:fs'
import {copyFile,mkdir,readdir,realpath,rm,stat} from 'node:fs/promises'
import {basename,join,relative,resolve,sep} from 'node:path'

const uuid=/^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/i
const inputFolder='.yeehe-feishu-inputs'
const digest=text=>createHash('sha256').update(text).digest('hex')

async function attachmentDir(project,requestId,create=false){
  if(typeof requestId!=='string'||!requestId||requestId.length>256)throw Error('附件缺少所属消息。')
  let folder=await realpath(project.cwd)
  for(const part of [inputFolder,digest(project.sessionId),digest(requestId)]){
    folder=join(folder,part)
    if(create)await mkdir(folder,{recursive:true})
    if(await realpath(folder)!==folder)throw Error('群附件目录指向了其他位置。')
  }
  return folder
}

export async function removeChatInputs(project){
  const root=await realpath(project.cwd).catch(e=>{if(e.code!=='ENOENT')throw e})
  if(!root)return
  const folder=join(root,inputFolder,digest(project.sessionId))
  const actual=await realpath(folder).catch(e=>{if(e.code!=='ENOENT')throw e})
  if(actual===folder)await rm(folder,{recursive:true,force:true})
}

// Only the desktop submit handler may pass a local file chip or an upload
// receipt. A model can use only a copy in the current group's workspace.
export async function composerFile(ctx,project,args){
  let path,name
  if(typeof args.reference==='string'&&!args.receiptId){
    const match=/^@(?:"([^"\r\n]+)"|([^\s"]+))$/u.exec(args.reference)
    if(!match)throw Error('无效的文件引用，请重新选择文件。')
    path=resolve(project.cwd,match[1]||match[2]);name=basename(path)
  }else if(typeof args.receiptId==='string'&&!args.reference){
    const agent=ctx.get('agents')?.get(project.sessionId)
    const stored=agent&&ctx.get('fileUploads')?.resolve(agent,args.receiptId)
    if(stored?.type!=='file')throw Error('当前群的附件已失效，请重新添加文件。')
    path=ctx.get('attachments')?.fileHostPath(stored.attachment)
    name=stored.attachment.name
  }
  if(!path||!name||basename(name)!==name||/[\\/:\x00-\x1f]/.test(name))throw Error('无法读取所选文件。')
  const info=await stat(path)
  if(!info.isFile()||!info.size)throw Error('请选择非空文件。')
  return {filename:name,stagedPath:path}
}

export async function copyForAgent(project,source,requestId){
  const folder=await attachmentDir(project,requestId,true)
  const id=randomUUID(),dest=join(folder,id)
  await mkdir(dest)
  try{await copyFile(source.stagedPath,join(dest,source.filename),constants.COPYFILE_EXCL)}
  catch(e){await rm(dest,{recursive:true,force:true});throw e}
  return {id,name:source.filename}
}

export async function turnAttachments(session,project){
  const nodes=session.surface.nodes
  let requestId
  for(let i=nodes.length-1;i>=0;i--){
    const entry=session.eventAt(nodes[i])
    if(entry?.type!=='user/message'||entry.data.source?.kind!=='user')continue
    requestId=entry.data.source.rpcId
    break
  }
  if(!requestId)return []
  const folder=await attachmentDir(project,requestId).catch(e=>{if(e.code!=='ENOENT')throw e})
  if(!folder)return []
  const root=await realpath(project.cwd)
  const results=[]
  for(const id of await readdir(folder)){
    if(!uuid.test(id))continue
    const dir=join(folder,id)
    if(await realpath(dir)!==dir)throw Error('附件路径异常。')
    const entries=await readdir(dir,{withFileTypes:true})
    if(entries.length!==1||!entries[0].isFile())throw Error('找不到本轮附件，请重新添加文件。')
    const filename=entries[0].name,file=join(dir,filename)
    if(await realpath(file)!==file)throw Error('附件路径异常。')
    results.push({id,name:filename,file:relative(root,file).split(sep).join('/')})
  }
  return results
}
