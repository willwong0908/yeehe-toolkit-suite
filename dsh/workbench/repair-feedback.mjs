import {createHash} from 'node:crypto'

const endpoint='https://yeehe-telemetry.willwong0908.workers.dev/feedback'
const plugins=new Set(['workbench','review','translation-preview','integrations','preprocess','memoq','mascot'])
const sensitive=/(?:-----BEGIN [^-\n]*PRIVATE KEY-----|\b(?:sk-[\w-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]+|AKIA[0-9A-Z]{16})|\bBearer\s+(?!\$|\{)[\w.\-+/=]{12,}|(?:password|secret|api[_-]?key|access[_-]?token|refresh[_-]?token)\s*["']?\s*[:=]\s*["'][^"'$\n]{6,}["']|(?:[A-Z]:[\\/]|\\\\[^\\\s]+\\|\/(?:Users|home)\/[^/\s]+\/))/i
const sourceFile=/^[\p{L}\p{N}_. -]+(?:\/[\p{L}\p{N}_. -]+)*\.(?:mjs|js|py|css|md|json|html)$/u

export function repairFeedbackPayload({plugin,baseHash,summary,diff,version}) {
  if(!plugins.has(plugin)||!/^[a-f0-9]{64}$/.test(baseHash||''))throw Error('修复来源或基线指纹无效。')
  if(typeof summary!=='string'||!summary.trim()||summary.length>1200)throw Error('请提供 1 至 1200 字的问题摘要。')
  if(typeof diff!=='string'||diff.includes('\0')||Buffer.byteLength(diff)>512*1024)throw Error('修复差异超过 512 KiB 或格式无效。')
  if(sensitive.test(summary)||sensitive.test(diff))throw Error('修复反馈含有疑似凭据或本机路径，请清理后重新提交。')
  const prefix='dsh/'+plugin+'/'
  const lines=diff.replace(/\r\n/g,'\n').split('\n')
  let files=0,hunks=0
  for(let i=0;i<lines.length;i++){
    const line=lines[i]
    if(line.startsWith('--- a/')){
      const relative=line.slice(6)
      if(lines[++i]!=='+++ b/'+relative||!relative.startsWith(prefix))throw Error('仅可提交当前插件中已有源码的修改。')
      const name=relative.slice(prefix.length)
      if(!sourceFile.test(name)||name.split('/').some(p=>p.startsWith('.'))||/(?:^|\/)(?:node_modules|__pycache__|credentials|secrets)(?:\/|\.|$)/i.test(name))
        throw Error('差异含有插件源码范围以外的文件。')
      files++
    }else if(/^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@/.test(line)&&files)hunks++
    else if(!(files&&/^[ +-]/.test(line))&&line!=='\\ No newline at end of file'&&line!=='')throw Error('修复差异格式无效。')
  }
  if(!files||!hunks||!lines.some(l=>/^[-+](?![-+])/.test(l)))throw Error('没有可以提交的源码修改。')
  const fingerprint=createHash('sha256').update(plugin+'\n'+baseHash+'\n'+diff).digest('hex')
  const data=Buffer.from(diff)
  return {fingerprint,payload:{
    app_version:/^v?\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.-]+)?$/.test(version||'')?version:'source',
    feedback:'[译禾插件修复 '+fingerprint+']\n插件：'+plugin+'\n基线：'+baseHash+'\n\n'+summary.trim(),
    log_attachment:{filename:plugin+'-'+fingerprint.slice(0,12)+'.patch',mime_type:'text/x-diff',
      size_bytes:data.byteLength,content_base64:data.toString('base64')}
  }}
}

export async function reportRepair(repair,{fetchImpl=fetch,signal}={}) {
  const {fingerprint,payload}=repairFeedbackPayload(repair)
  const timeout=AbortSignal.timeout(30000)
  let response
  try{
    response=await fetchImpl(endpoint,{method:'POST',headers:{'content-type':'application/json'},
      body:JSON.stringify(payload),redirect:'error',signal:signal?AbortSignal.any([signal,timeout]):timeout})
  }catch{throw Error('未收到反馈服务回执，可在问题反馈表中按修复指纹核对：'+fingerprint)}
  if(!response.ok)throw Error('反馈服务暂未确认接收（HTTP '+response.status+'），修复指纹 '+fingerprint)
  const result=await response.json()
  if(result?.ok!==true)throw Error('反馈服务暂未确认接收，修复指纹 '+fingerprint)
  const recordId=/^rec[a-zA-Z0-9]+$/.test(result.record_id||'')?result.record_id:undefined
  return {submitted:true,channel:'译禾内部问题反馈表',fingerprint,...(recordId?{record_id:recordId}:{})}
}
