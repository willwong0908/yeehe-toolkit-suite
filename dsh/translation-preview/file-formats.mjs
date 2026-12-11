import {basename,extname} from 'node:path'
import {readFile,stat} from 'node:fs/promises'
import {createHash} from 'node:crypto'
import {fileURLToPath} from 'node:url'

const table=new Set(['xlsx','xlsm','csv','tsv','psv'])
const documents=new Map()
function register(extensions,script,options={}){
  const adapter=fileURLToPath(new URL(script,import.meta.url))
  for(const ext of extensions.split(' '))documents.set(ext,{ext,adapter,output:ext,...options})
}
register('docx','./docx_io.py')
register('txt md markdown srt vtt json jsonl ndjson','./text_io.py')
register('xlf xliff sdlxliff mqxliff','./localization_io.py',{bilingual:true})
register('pptx html htm xml resx','./structured_io.py')
register('pdf','./structured_io.py',{output:'txt'})
register('po pot','./resource_io.py',{output:'po',bilingual:true})
const conversions={doc:'docx',odt:'docx',ppt:'pptx',odp:'pptx',xls:'xlsx',ods:'xlsx'}

export function fileFormat(name){
  const ext=extname(name).slice(1).toLowerCase()
  if(Object.hasOwn(conversions,ext))return {...fileFormat('file.'+conversions[ext]),convertFrom:ext}
  return table.has(ext)?{ext,table:true,output:ext}:documents.get(ext)
}

// Hand the native conversion service only the attachment already resolved by the host.
export async function convertedAttachment(kit,session,ref,path,format,version,signal){
  if(!kit?.convertTo)throw Error('此文件需桌面版 Office 转换组件，或先另存为 .'+format.ext+' 后导入。')
  const name=basename(ref.name,extname(ref.name))+'.'+format.ext
  const source={key:JSON.stringify([session,ref.attachmentId,format.convertFrom]),version,bytes:(await stat(path)).size,
    async read(readSignal,maxBytes){
      if(source.bytes>maxBytes)throw Error('文件超过桌面转换组件的读取限额。')
      const bytes=await readFile(path,{signal:readSignal})
      if(bytes.length>maxBytes||createHash('sha256').update(bytes).digest('hex')!==version)throw Error('待转换的附件已变化。')
      return {bytes,version}
    }}
  const output=await kit.convertTo({extension:format.convertFrom,format:format.ext,source,output:{owner:session,name}},signal)
  return {...ref,name,localPath:output.path}
}

export function languageTag(name,languageCode){
  if(!name||['auto','自动检测'].includes(name))return undefined
  // A user-specified region is more precise than the lookup service's language family.
  const values=/^[a-z]{2,3}[-_]/i.test(name)?[name,languageCode(name)]:[languageCode(name),name]
  for(const value of values){
    try{return new Intl.Locale(value.replaceAll('_','-')).toString()}catch{}
  }
}

// Reject broken placeholders before the scheduler checkpoints a translation, so
// a retry can replace that row while retaining the other completed segments.
export function validFileTranslation(format,source,target){
  const markers=/⟦(?:X)?\d+⟧/gu
  const variables=/\{\{[^{}\r\n]+\}\}|\$\{[^{}\r\n]+\}|\{(?:[A-Za-z_][\w.:-]*|\d+)(?:,[^{}\r\n]+)?\}|%(?:\d+\$)?[-+0 #]*\d*(?:\.\d+)?[sdifouxXeEgGc]|\\[nrt]|%%/gu
  const matches=(value,regex)=>value.match(regex)||[]
  const same=(a,b)=>a.length===b.length&&a.every((v,i)=>v===b[i])
  if(!same(matches(source,markers),matches(target,markers)))return false
  if(['txt','srt','vtt','md','markdown'].includes(format.ext)&&/[\r\n]/.test(target))return false
  return same(matches(source,variables).sort(),matches(target,variables).sort())
}
