// pi-ai and the detached Python workers use the same chat endpoint. Terminate
// their loopback connection here so only the company origin uses its private CA.
import {createServer} from 'node:http'
import {request as requestHttps} from 'node:https'
import {readFileSync} from 'node:fs'
import {once} from 'node:events'

export async function startCompanyBridge(caPath, endpoint = 'https://biz.iyeely.com:28480/model-relay/agent/v1/chat/completions') {
  const ca=readFileSync(caPath)
  const server=createServer((request,response)=>{
    const models=request.method==='GET'&&request.url==='/v1/models'
    if((!models&&(request.method!=='POST'||request.url!=='/v1/chat/completions'))||request.headers.origin||
       !/^Bearer yh1_[\w-]{43}$/.test(request.headers.authorization||'')){
      response.writeHead(403).end(); return
    }
    const upstream=requestHttps(models?endpoint.replace(/chat\/completions$/,'models'):endpoint,{
      method:models?'GET':'POST',ca,allowPartialTrustChain:true,rejectUnauthorized:true,
      headers:{'Content-Type':'application/json',Authorization:request.headers.authorization,
        ...(request.headers['x-yeehe-batch'] && {'X-Yeehe-Batch':request.headers['x-yeehe-batch']})},
    },reply=>{
      response.writeHead(reply.statusCode,{'Content-Type':reply.headers['content-type']||'application/json',
        'Cache-Control':'no-store'})
      reply.on('error',()=>response.destroy())
      reply.pipe(response)
    })
    upstream.setTimeout(190000,()=>upstream.destroy(Error('timeout')))
    upstream.on('error',()=>{
      if(response.headersSent || response.destroyed)response.destroy()
      else response.writeHead(502,{'Content-Type':'application/json'}).end(JSON.stringify({error:{message:'公司 Auto 网关连接中断'}}))
    })
    response.on('close',()=>upstream.destroy())
    request.on('error',()=>upstream.destroy())
    request.pipe(upstream)
  })
  server.listen(0,'127.0.0.1')
  await once(server,'listening')
  server.unref()
  return {baseURL:'http://127.0.0.1:'+server.address().port+'/v1',close:()=>server.close()}
}
