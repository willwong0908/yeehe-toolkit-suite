import {createHash} from 'node:crypto'
import {execFile} from 'node:child_process'
import {fileURLToPath} from 'node:url'

const endpoint='https://yeehe-telemetry.willwong0908.workers.dev/feedback'
const plugins=new Set(['workbench','review','translation-preview','integrations','preprocess','memoq','mascot'])
const sensitive=/(?:-----BEGIN [^-\n]*PRIVATE KEY-----|\b(?:sk-[\w-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]+|AKIA[0-9A-Z]{16})|\bBearer\s+(?!\$|\{)[\w.\-+/=]{12,}|(?:password|secret|api[_-]?key|access[_-]?token|refresh[_-]?token)\s*["']?\s*[:=]\s*["'][^"'$\n]{6,}["']|(?:[A-Z]:[\\/]|\\\\[^\\\s]+\\|\/(?:Users|home)\/[^/\s]+\/))/i
const sourceFile=/^[\p{L}\p{N}_. -]+(?:\/[\p{L}\p{N}_. -]+)*\.(?:mjs|js|py|css|md|json|html)$/u

export function containsSensitiveFeedback(text) {
  return sensitive.test(text)
}

export function repairFeedbackPayload({plugin,baseHash,summary,diff,version}) {
  if(!plugins.has(plugin)||!/^[a-f0-9]{64}$/.test(baseHash||''))throw Error('修复来源或基线指纹无效。')
  if(typeof summary!=='string'||!summary.trim()||summary.length>1200)throw Error('请提供 1 至 1200 字的问题摘要。')
  if(typeof diff!=='string'||diff.includes('\0')||Buffer.byteLength(diff)>512*1024)throw Error('修复差异超过 512 KiB 或格式无效。')
  if(containsSensitiveFeedback(summary)||containsSensitiveFeedback(diff))throw Error('修复反馈含有疑似凭据或本机路径，请清理后重新提交。')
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

function windowsFeedback(_url,{body,signal}) {
  return new Promise((resolve,reject)=>{
    const script=fileURLToPath(new URL('./feedback_post.py',import.meta.url))
    const child=execFile(process.env.YEEHE_PYTHON||'python',['-I','-X','utf8',script],
      {windowsHide:true,encoding:'utf8',signal,maxBuffer:512*1024},(error,stdout,stderr)=>{
        if(error)return reject(Error('系统网络请求失败',{cause:{code:/^[\w -]{1,50}$/.test(stderr.trim())?stderr.trim():'SYSTEM_NETWORK_ERROR'}}))
        try{
          const reply=JSON.parse(stdout)
          resolve(new Response(reply.body||null,{status:reply.status}))
        }catch(error){reject(error)}
      })
    child.stdin.on('error',reject)
    child.stdin.end(body)
  })
}

export async function reportRepair(repair,options) {
  return sendFeedback(repairFeedbackPayload(repair),options)
}

export async function sendFeedback({fingerprint,payload},{fetchImpl=fetch,signal,
  connectFallback=process.platform==='win32'&&fetchImpl===fetch?windowsFeedback:fetchImpl}={}) {
  const timeout=AbortSignal.timeout(90000)
  const requestSignal=signal?AbortSignal.any([signal,timeout]):timeout
  let response
  const request={method:'POST',headers:{'content-type':'application/json'},
    body:JSON.stringify(payload),redirect:'error',signal:requestSignal}
  for(let attempt=0;attempt<2;attempt++){
    try{response=await (attempt?connectFallback:fetchImpl)(endpoint,request);break}
    catch(error){
      const code=error.cause?.code
      if(!attempt&&!requestSignal.aborted&&['ENOTFOUND','EAI_AGAIN','ENETUNREACH','EHOSTUNREACH','UND_ERR_CONNECT_TIMEOUT','ECONNREFUSED'].includes(code))continue
      const reason=signal?.aborted?'请求已取消':timeout.aborted?'等待回执超时':
        /^[\w -]{2,50}$/.test(code??'')?code:'网络连接失败'
      throw Error('未收到反馈服务回执（'+reason+'），请按指纹核对：'+fingerprint)
    }
  }
  const result=await response.json().catch(()=>null)
  if(!response.ok||result?.ok!==true||!/^rec[a-zA-Z0-9]+$/.test(result.record_id||'')){
    const stage=['feishu_auth','feedback_table','attachment','record'].includes(result?.stage)?'，'+result.stage:''
    throw Error('反馈服务未确认接收（HTTP '+response.status+stage+'，缺少有效记录回执），请按指纹核对：'+fingerprint)
  }
  return {submitted:true,channel:'译禾内部问题反馈表',fingerprint,record_id:result.record_id,
    ...(typeof result.existing==='boolean'?{existing:result.existing}:{})}
}
