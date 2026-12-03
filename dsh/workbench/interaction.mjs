// Public DSH policy accessors. Read at invocation time so an open session can
// inherit a new default or override it without restarting the plugin.
export function asksForConfirmation(approval, session) {
  return (approval.overrideOf(session) ?? approval.config.policy) !== 'never'
}

// Optional product confirmations for actions already within the host's scope.
// Sandbox escalation and questions about missing user input have separate APIs.
export async function confirmAction(ctx, exec, question, {requiresWrite=false}={}) {
  const checkAccess=()=>{
    exec.signal?.throwIfAborted()
    if(requiresWrite && ctx.sandboxPolicy.resolve({session:exec.agent.session}).mode==='read-only'){
      throw Error('当前会话处于只读模式。')
    }
  }
  checkAccess()
  if (!asksForConfirmation(ctx.approval, exec.agent.session)) return true
  const service = ctx.get('userQuestions')
  if (!service) throw Error('当前客户端无法展示操作确认。请在桌面会话中继续。')
  const reply = await service.ask({agent:exec.agent, signal:exec.signal, questions:[{
    id:'approve', header:'确认操作', question, options:[{label:'确认执行'}, {label:'取消'}],
  }]})
  checkAccess()
  return reply.answers.some(a => a.id === 'approve' && a.selected?.includes('确认执行') && !a.custom?.trim())
}
