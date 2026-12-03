// Owner-side controls for the two local Excel tools. Agent tools have their own
// session-scoped entry point and never receive this desktop-only capability.
const common = {status:[],open:['path','sheet','cell'],openFolder:['path']}
const actions = {
  diff:{...common,status:['resultId'],headers:['left','right'],compare:['left','right','mode','reference','fields','referenceB','fieldsB','unmatched','ignoreCase','trim'],
    page:['resultId','offset','limit','query'],export:['resultId','query'],highlight:['resultId','side','color','query'],clear:['resultId']},
  search:{...common,scan:['folder'],search:['folder','query','limit'],merge:['folder','headers','keepFormat']},
}
export function installDirect(ctx, python) {
  const method = 'yeehe/excel-desktop'
  ctx.inject(['connection'], host=>host.connection.fetch.register({
    path:'/api/'+method,methods:['POST'],requestBody:'buffered',
    async fetch(req) {
      const message = await req.json().catch(()=>null)
      if(message?.type!=='client-request' || typeof message.rpcId!=='string' || message.method!==method ||
          !message.payload || typeof message.payload!=='object' || Array.isArray(message.payload)) {
        return new Response('Invalid request',{status:400})
      }
      const respond=result=>Response.json({type:'server-response',rpcId:message.rpcId,result})
      try {
        const {module,op,...args}=message.payload
        if(!Object.hasOwn(actions,module) || !Object.hasOwn(actions[module],op) ||
            !Object.keys(args).every(k=>actions[module][op].includes(k))) throw Error('无效的桌面工具操作')
        await ctx.yeeheWorkbench.requireKey()
        const execute=()=>python({...args,module,op,entry:'excel-desktop'},req.signal)
        const task=['scan','compare','export','highlight','search','merge'].includes(op)
        return respond({ok:true,value:task?await ctx.yeeheWorkbench.duringTask(execute):await execute()})
      } catch(error) {return respond({ok:false,error:{code:method,message:error.message,details:{}}})}
    },
  }))
}
