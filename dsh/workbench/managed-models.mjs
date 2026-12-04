import {createHash,randomUUID} from 'node:crypto'

import {readFileSync} from 'node:fs'
import {request as httpsRequest} from 'node:https'
import {join} from 'node:path'

export const managedModelOrigin = 'https://biz.iyeely.com:28480/model-relay'
export const managedProvider = 'yeehe-managed'

function gatewayRequest(url, {method,headers,body,signal}) {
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
      res.on('end',()=>resolve({ok:res.statusCode>=200 && res.statusCode<300,status:res.statusCode,
        json:async()=>JSON.parse(Buffer.concat(chunks).toString('utf8'))}))
    })
    req.on('error',reject)
    req.end(body)
  })
}

export function createManagedModels({origin=managedModelOrigin, readKey, request=gatewayRequest}) {
  let session
  async function send(path, bearer, body, signal, requestId) {
    return request(origin+path,{method:body===undefined?'GET':'POST',redirect:'error',signal,
      headers:{Authorization:'Bearer '+bearer,'Content-Type':'application/json',...(requestId?{'Idempotency-Key':requestId}:{})},
      ...(body===undefined?{}:{body:JSON.stringify(body)})})
  }
  function reject(status) {
    const message={401:'当前 DeepSeek Key 未获公司模型授权，或登录已失效。',403:'当前账号或模型未获授权。',429:'当前账号已达到调用额度或频率限制。'}
    throw Object.assign(Error(message[status]||'托管模型服务调用失败（'+status+'）。'),{code:'managed_model_'+status})
  }
  async function authorize(key,fingerprint,signal) {
    if(session?.fingerprint===fingerprint && session.until>Date.now()+5000)return session.token
    const res=await send('/v1/session',key,{},signal)
    if(!res.ok)reject(res.status)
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
  async function call(path,body,signal) {
    if(!origin)throw Error('托管模型服务尚未配置。')
    await checkService(signal)
    const key=await readKey()
    if(!key)throw Error('请先绑定个人 DeepSeek API Key。')
    const fp=createHash('sha256').update(key).digest('hex')
    let token=await authorize(key,fp,signal)
    const requestId=body===undefined?undefined:randomUUID()
    let res=await send(path,token,body,signal,requestId)
    if(res.status===401){
      if(session?.token===token)session=undefined
      token=await authorize(key,fp,signal)
      res=await send(path,token,body,signal,requestId)
    }
    if(!res.ok)reject(res.status)
    return res.json()
  }
  return {
    async list(purpose) {
      const data=await call('/v1/models?purpose='+encodeURIComponent(purpose),undefined,AbortSignal.timeout(15000))
      if(!Array.isArray(data.data))throw Error('托管模型列表格式错误。')
      return [...new Set(data.data.map(m=>m?.id).filter(id=>typeof id==='string'&&id.length))]
    },
    async generate(model,purpose,messages,signal) {
      const timeout=AbortSignal.timeout(180000)
      const data=await call('/v1/chat/completions',{model,purpose,messages,response_format:{type:'json_object'}},
        signal?AbortSignal.any([signal,timeout]):timeout)
      const choice=data.choices?.[0], text=choice?.message?.content
      if(choice?.finish_reason!=='stop'||typeof text!=='string')throw Error('托管模型未完整返回结果。')
      const blocks=[...text.matchAll(/```(?:json)?\s*([\s\S]*?)\s*```/gi)]
      let result
      try{result=JSON.parse(text.trim())}catch{
        if(blocks.length===1)try{result=JSON.parse(blocks[0][1])}catch{}
      }
      if(!result||typeof result!=='object'||Array.isArray(result))throw Object.defineProperty(Error('托管模型返回了无效 JSON。'),'modelReply',{value:text})
      return result
    }
  }
}
