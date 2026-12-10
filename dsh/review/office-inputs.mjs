import {createHash} from 'node:crypto'
import {createReadStream} from 'node:fs'
import {realpath} from 'node:fs/promises'
import {basename,extname,isAbsolute,relative,resolve,sep} from 'node:path'

// XLS keeps its existing reader and workbook treatment in review.
const extensions=new Set(['.doc','.odt','.ppt','.odp','.ods'])
const needsConversion=name=>extensions.has(extname(name).toLowerCase())
let formats
function loadFormats(){
  if(!formats){
    let url
    try{url=new URL('file-formats.mjs',import.meta.resolve('@yeehe/dsh-translation-preview/package.json'))}
    catch{url=new URL('../translation-preview/file-formats.mjs',import.meta.url)}
    formats=import(url.href)
  }
  return formats
}

export async function inspectOfficeInputs(kit,project,op,args,signal,call){
  async function staged(input){
    const hash=createHash('sha256')
    for await(const chunk of createReadStream(input.path,{signal}))hash.update(chunk)
    const originalVersion=hash.digest('hex')
    if(input.chatFileId){
      const cached=await call('inspectStaged',{...input,originalVersion,onlyCached:true})
      if(cached.files.length)return cached
    }
    const {convertedAttachment,fileFormat}=await loadFormats()
    const ref=await convertedAttachment(kit,project.sessionId,{attachmentId:input.chatFileId||input.path,name:input.name},
      input.path,fileFormat(input.name),originalVersion,signal)
    return call('inspectStaged',{...input,path:ref.localPath,adapterName:ref.name,originalVersion})
  }
  if(op==='inspectStaged'&&needsConversion(args.name))return staged(args)
  if(op!=='inspect'||!Array.isArray(args.files)||!args.files.some(needsConversion))return
  if(args.files.length>50)throw Error('请添加 1 至 50 个工作区文件')
  const root=await realpath(project.cwd),files=[]
  for(const file of args.files){
    if(!needsConversion(file)){files.push(...(await call('inspect',{...args,files:[file]})).files);continue}
    if(isAbsolute(file)||file.split(/[\\/]/).includes('..'))throw Error('请选择工作区相对路径')
    const path=await realpath(resolve(root,file)),child=relative(root,path)
    if(child==='..'||child.startsWith('..'+sep)||isAbsolute(child))throw Error('文件不在当前项目工作区')
    files.push(...(await staged({name:basename(file),path,physical:args.physical})).files)
  }
  return {files}
}
