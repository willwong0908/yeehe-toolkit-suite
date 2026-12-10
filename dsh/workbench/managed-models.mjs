import {createHash,randomUUID} from 'node:crypto'

import {readFileSync} from 'node:fs'
import {request as httpsRequest} from 'node:https'
import {join} from 'node:path'

export const managedModelOrigin = 'https://biz.iyeely.com:28480/model-relay'
export const managedProvider = 'yeehe-managed'
const completionPath = '/v1/chat/completions'
// Includes preflight and time for a receipt after the relay's 600-second upstream deadline.
const completionTimeoutMs = 630000

// These stop the review/translation loop. A pending or duplicate gateway
// response must not be rewritten as an ordinary batch failure, or the next
// packet is sent while the ledger is still holding the account.
export const gatewayHoldCodes = new Set([
  'managed_model_401',
  'managed_model_403',
  'managed_model_429',
  'managed_model_pending',
  'managed_model_duplicate',
  'managed_model_mismatch',
  'managed_upstream_credentials',
  'managed_upstream_quota',
])

// The relay bills the first time it sees an Idempotency-Key and answers 409
// on every repeat. The key is a hash of the logical batch id plus the exact
// request body, so a retry of that body cannot mint a new charge, while a
// subset or a new user turn (different id or body) remains a separate request.
export function logicalBatchKey(logicalId, body) {
  return createHash('sha256').update(JSON.stringify([String(logicalId ?? ''), body])).digest('hex')
}

export function gatewayRequest(url, {method,headers,body,signal}) {
  const dest=new URL(url)
  if(dest.origin!==new URL(managedModelOrigin).origin || !dest.pathname.startsWith('/model-relay/'))
    throw Error('托管模型地址不属于公司网关。')
  const caPath=process.env.YEEHE_DSH_REPO ? join(process.env.YEEHE_DSH_REPO,'feishu-transfer-ca.pem') : new URL('../../feishu-transfer-ca.pem',import.meta.url)
  const ca=readFileSync(caPath)
  return new Promise((resolve,reject)=>{
    // The packaged Electron TLS runtime requires explicit partial-chain trust
    // to terminate verification at the company's bundled certificate.
    const req=httpsRequest(dest,{method,headers,signal,ca,allowPartialTrustChain:true,rejectUnauthorized:true},res=>{
      const chunks=[]
      res.on('data',chunk=>chunks.push(chunk))
      res.on('error',reject)
      res.on('end',()=>resolve({ok:res.statusCode>=200 && res.statusCode<300,status:res.statusCode,headers:res.headers,
        json:async()=>JSON.parse(Buffer.concat(chunks).toString('utf8'))}))
    })
    req.on('error',reject)
    req.end(body)
  })
}

function parsedObject(text) {
  const blocks=[...text.matchAll(/```(?:json)?\s*([\s\S]*?)\s*```/gi)]
  const candidates=[text.trim()]
  if(blocks.length===1)candidates.push(blocks[0][1])
  for(const candidate of candidates){
    try{
      const result=JSON.parse(candidate)
      if(result&&typeof result==='object'&&!Array.isArray(result))return result
    }catch{}
  }
}

export function createManagedModels({origin=managedModelOrigin, readKey, readSession, request=gatewayRequest}) {
  let session
  async function send(path, bearer, body, signal, requestId) {
    signal?.throwIfAborted()
    const options={method:body===undefined?'GET':'POST',redirect:'error',signal,
      headers:{Authorization:'Bearer '+bearer,'Content-Type':'application/json',...(requestId?{'Idempotency-Key':requestId}:{})},
      ...(body===undefined?{}:{body:JSON.stringify(body)})}
    try{
      return await request(origin+path,options)
    }catch(error){
      if(path!==completionPath)throw error
      if(['ENOTFOUND','EAI_AGAIN','ECONNREFUSED','ENOENT'].includes(error?.code)){
        throw Object.assign(Error('未能连接公司网关，批次请求未发送。'),{code:'managed_service_unavailable'})
      }
      throw pendingReceipt()
    }
  }
  function pendingReceipt(detail=''){
    return Object.assign(Error('上一笔用量待核对。请勿再次提交同一批次，先核对用量后再继续。'+(detail?'（'+detail+'）':'')),
      {code:'managed_model_pending'})
  }
  async function readResult(path,res){
    if(!res.ok)await reject(res,path===completionPath)
    try{
      const data=await res.json()
      if(path===completionPath && !Array.isArray(data?.choices))throw Error()
      return data
    }catch(error){
      if(path!==completionPath)throw error
      throw pendingReceipt()
    }
  }
  async function reject(res,batch=false) {
    const status=typeof res==='number'?res:res?.status
    let detail=''
    if(res&&typeof res.json==='function'){
      try{
        const data=await res.json()
        if(typeof data?.detail==='string')detail=data.detail.trim()
      }catch{}
    }
    const mismatch=res?.headers?.get?.('x-yeehe-model-mismatch')??res?.headers?.['x-yeehe-model-mismatch']
    if(mismatch==='1')throw Object.assign(Error(detail||'上游返回的模型与所选模型不一致，已停止交付。'),
      {code:'managed_model_mismatch',settled:true,billedPartial:true})
    const header=res?.headers?.get?.('x-yeehe-upstream-status')??res?.headers?.['x-yeehe-upstream-status']
    const upstreamStatus=Number(/^\d{3}$/.test(header)?header:/模型服务返回 (\d{3})/.exec(detail)?.[1])
    const settledRejection=new Set([400,401,402,403,404,422,429])
    const rejectedUpstream=status===502&&settledRejection.has(upstreamStatus)
    const pending=batch&&status>=500&&!rejectedUpstream
    if(status===409){
      const base='这笔请求已登记，网关不会重放译文。请核对上一笔结果，不要换一个新编号重试同一批次。'
      throw Object.assign(Error(detail?base+'（'+detail+'）':base),{code:'managed_model_duplicate'})
    }
    if(pending){
      throw pendingReceipt(detail)
    }
    if(rejectedUpstream){
      let code='managed_model_502'
      let message='模型服务拒绝了这次请求（'+upstreamStatus+'），没有记入待核对。同一批次编号不能重放；请修正后再作为新批次提交。'
      if(upstreamStatus===401||upstreamStatus===403){
        code='managed_upstream_credentials'
        message='所选模型的上游凭据或模型访问权限无效（'+upstreamStatus+'），任务已暂停。请管理员检查该模型的基站授权，恢复后可续跑。'
      }else if(upstreamStatus===402){
        code='managed_upstream_quota'
        message='所选模型的供应商余额或套餐额度不足（402），任务已暂停。请管理员恢复模型上游额度后续跑。'
      }
      throw Object.assign(Error(message),{code,upstreamStatus,gatewayRejected:true})
    }
    const message={401:'当前账号未获公司模型授权，或登录已失效。',403:'当前账号或模型未获授权。',429:'当前账号已达到调用额度或频率限制。'}
    if(status===400 && /^(请求的)?输出 token/.test(detail)){
      throw Object.assign(Error(detail),{code:'managed_model_400'})
    }
    throw Object.assign(Error(message[status]||'托管模型服务调用失败（'+status+'）。'),{code:'managed_model_'+status})
  }
  async function authorize(key,fingerprint,signal) {
    if(session?.fingerprint===fingerprint && session.until>Date.now()+5000)return session.token
    const res=await send('/v1/session',key,{},signal)
    if(!res.ok)await reject(res)
    const data=await res.json()
    if(typeof data.access_token!=='string'||!data.access_token)throw Error('模型服务未返回登录凭证。')
    session={fingerprint,token:data.access_token,until:Date.now()+Number(data.expires_in)*1000}
    return session.token
  }
  async function checkService(signal) {
    try {
      const res=await request(origin+'/health',{method:'GET',redirect:'error',signal:AbortSignal.any([signal,AbortSignal.timeout(3500)])})
      if(res.ok){
        const health=await res.json()
        if(health.service==='yeehe-model-relay' && health.version===1)return
      }
    }catch(error){
      if(signal.aborted)throw error
      const detail=error.code==='ENOENT'?'缺少网关证书':/CERT|SIGNATURE/.test(error.code||'')?'网关证书校验失败':'无法连接公司网关'
      throw Object.assign(Error(detail+'。'),{code:'managed_service_unavailable'})
    }
    throw Object.assign(Error('公司模型中转服务尚未就绪。'),{code:'managed_service_unavailable'})
  }
  async function call(path,body,signal,idempotencyKey) {
    if(!origin)throw Error('托管模型服务尚未配置。')
    await checkService(signal)
    if(readSession){
      const token=await readSession()
      if(!token)throw Error('请先登录公司账号。')
      const res=await send(path,token,body,signal,body===undefined?undefined:(idempotencyKey||randomUUID()))
      return readResult(path,res)
    }
    const key=await readKey()
    if(!key)throw Error('请先绑定个人 DeepSeek API Key。')
    const fp=createHash('sha256').update(key).digest('hex')
    let token=await authorize(key,fp,signal)
    // Chat retries, including the 401 re-login below, keep this key. Listing
    // models does not send one. Session login is not a billed batch.
    const requestId=body===undefined?undefined:(idempotencyKey||randomUUID())
    let res=await send(path,token,body,signal,requestId)
    if(res.status===401){
      if(session?.token===token)session=undefined
      token=await authorize(key,fp,signal)
      res=await send(path,token,body,signal,requestId)
    }
    return readResult(path,res)
  }
  return {
    async list(purpose) {
      const data=await call('/v1/models?purpose='+encodeURIComponent(purpose),undefined,AbortSignal.timeout(15000))
      if(!Array.isArray(data.data))throw Error('托管模型列表格式错误。')
      return [...new Set(data.data.map(m=>m?.id).filter(id=>typeof id==='string'&&id.length))]
    },
    async generate(model,purpose,messages,signal,logicalId,selection={}) {
      const timeout=AbortSignal.timeout(completionTimeoutMs)
      const body={model,purpose,messages,response_format:{type:'json_object'}}
      if(selection.maxTokens!=null)body.max_tokens=selection.maxTokens
      // Only a known logical batch reuses a key. Style learning and other
      // one-shot calls keep a fresh id so a later identical body is not a 409.
      const idempotencyKey=typeof logicalId==='string'&&logicalId?logicalBatchKey(logicalId,body):undefined
      const data=await call(completionPath,body,signal?AbortSignal.any([signal,timeout]):timeout,idempotencyKey)
        .catch(error=>{signal?.throwIfAborted();throw error})
      const choice=data.choices?.[0], reason=choice?.finish_reason
      let text=choice?.message?.content
      // Some compatible providers put the batch JSON in a single function
      // argument. Read it only as result data; the batch still validates every ID.
      const toolCalls=choice?.message?.tool_calls
      if(reason==='tool_calls' && (text==null || (typeof text==='string' && !text.trim())) && toolCalls?.length===1){
        const args=toolCalls[0]?.function?.arguments
        const payload=typeof args==='string' && parsedObject(args)
        if(Array.isArray(payload?.items) || (purpose==='review' && Array.isArray(payload?.tm_queries)))text=args
      }
      const usable=typeof text==='string'?parsedObject(text):null
      if(reason==='stop'){
        if(usable){
          if(selection.checkpointed)Object.defineProperty(usable,'billedPartial',{value:true,enumerable:false})
          return usable
        }
        const error=Error(typeof text==='string'?'托管模型返回了无效 JSON。':'托管模型未完整返回结果。')
        if(typeof text==='string')Object.defineProperty(error,'modelReply',{value:text})
        if(selection.checkpointed)Object.assign(error,{code:'managed_model_settled_incomplete',finishReason:'stop',settled:true,billedPartial:true})
        throw error
      }
      // The relay has already settled this response. Keep the text, and any
      // JSON that did parse, for batch recovery. Callers that do not recover
      // must see a failure rather than a truncated object.
      const incomplete=typeof text==='string'&&!!text.trim()
      const error=Error(incomplete
        ?'托管模型已返回内容但未正常结束（'+(reason||'missing')+'）。已保留原文供恢复，不要重新提交同一批次。'
        :'托管模型未完整返回结果（'+(reason||'missing')+'）。上一笔可能已经计费，不要重新提交同一批次。')
      if(incomplete)Object.defineProperty(error,'modelReply',{value:text})
      if(usable)Object.defineProperty(error,'parsed',{value:usable})
      throw Object.assign(error,{code:'managed_model_settled_incomplete',finishReason:reason||'missing',settled:true,billedPartial:true})
    }
  }
}
