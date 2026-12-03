// Only the owner's desktop can submit local file bytes. Model tools have no
// absolute path or staging capability.
export function registerReviewIntake(ctx, call) {
  ctx.inject(['connection','yeeheFileIntake'], host => {
    host.connection.fetch.register({path:'/api/yeehe/review-intake',methods:['POST'],requestBody:'buffered',async fetch(request){
      const msg=await request.json().catch(()=>null)
      if(msg?.type!=='client-request'||typeof msg.rpcId!=='string'||msg.method!=='yeehe/review-intake'||
        typeof msg.payload?.sessionId!=='string')return new Response('Invalid request',{status:400})
      const reply=result=>Response.json({type:'server-response',rpcId:msg.rpcId,result})
      try {
        const {sessionId,op,...args}=msg.payload
        await ctx.yeeheWorkbench.requireKey()
        await ctx.yeeheWorkbench.requireProject(sessionId,'review')
        const intake=host.yeeheFileIntake
        let value
        if(op==='accept'){
          const staged=await intake.stagedFile(sessionId,args.id)
          value=await call(sessionId,'inspectStaged',{name:staged.filename,path:staged.stagedPath})
          await intake.discard(sessionId,args.id)
        }else{
          if(!['begin','chunk','discard'].includes(op))throw Error('未知的附件操作')
          value=await intake.stage(sessionId,op,args)
        }
        return reply({ok:true,value})
      }catch(error){return reply({ok:false,error:{code:'yeehe/review-intake',message:error.message,details:{}}})}
    }})
  })
}
