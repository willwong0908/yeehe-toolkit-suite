// Use the same activation signals as the native Office tools. Native headers
// retain direct declarations. PTC headers contain only run_code, so restore
// previously used tools and loaded skills from structured events once per session.
export function skillToolActivation(ctx) {
  const sessions=new WeakMap()
  function state(session) {
    let record=sessions.get(session)
    if(!record){
      record={skills:new Set(),tools:new Set(),restored:false}
      sessions.set(session,record)
    }
    return record
  }
  function activateSkill(record,args) {
    if(typeof args?.name==='string')record.skills.add(args.name)
  }
  ctx.on('tools/result',(exec,result)=>{
    if(exec.agent?.session && exec.name==='skill' && !result.isError)
      activateSkill(state(exec.agent.session),exec.arguments)
  },{global:true})
  ctx.on('session/event',(session,event)=>{
    if(event.type==='user/message' && event.data.source?.kind==='skill-invocation')
      activateSkill(state(session),event.data.source)
  },{global:true})

  async function restore(session,record,signal) {
    // A newly created session has nothing to restore even after later steps
    // start retaining their own headers.
    if(!session.requestHeader?.() && !session.header?.isSeeded){record.restored=true;return}
    const observation=await ctx.sessionQuery.observeSession(session.id,{projectionMode:'none',signal})
    try {
      const skillCalls=new Map()
      for(const {type,data} of observation.events){
        if(type==='user/message' && data.source?.kind==='skill-invocation')activateSkill(record,data.source)
        if(type==='tool/ptc-dispatch'){
          record.tools.add(data.name)
          if(data.name==='skill' && !data.isError)activateSkill(record,data.arguments)
        }
        if(type==='tool/call'){
          record.tools.add(data.name)
          if(data.name==='skill'){
            try{skillCalls.set(data.callId,JSON.parse(data.arguments))}catch{}
          }
        }
        if(type==='tool/result' && !data.message?.isError)
          activateSkill(record,skillCalls.get(data.message?.toolCallId))
      }
      record.restored=true
    } finally { observation[Symbol.dispose]() }
  }
  return function skillTools(skillName,toolNames) {
    return async ({agent,signal})=>{
      const session=agent?.session
      if(!session)return false
      // Removing the native skill service must not strand the legacy tools.
      if(!ctx.get('skills'))return true
      const record=state(session)
      if(record.skills.has(skillName) || session.requestHeader?.()?.tools?.some(t=>toolNames.includes(t.name)))return true
      if(!record.restored){
        record.restore??=restore(session,record,signal).catch(error=>{
          signal?.throwIfAborted()
          // Keep the older session usable if its tool history cannot be read.
          // Each operation still checks its project, account and permissions.
          ctx.logger.warn('无法恢复会话工具目录，沿用兼容模式',error.name)
          record.unknownHistory=true
          record.restored=true
        }).finally(()=>{delete record.restore})
        await record.restore
      }
      return record.unknownHistory===true || record.skills.has(skillName) || toolNames.some(name=>record.tools.has(name))
    }
  }
}
