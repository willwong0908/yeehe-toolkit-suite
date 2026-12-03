import {AsyncLocalStorage} from 'node:async_hooks'
import {getProject,moduleModel,requireProject,saveModuleModel} from './projects.mjs'

// The pinned DSH controller uses the same native command for the menu and /model.
// It validates/adopts the session selection and then calls saveSelection without a session ID.
// Carry the owning module across that single async call, including concurrent selections.
export function installModelScopes(controller,defaults) {
  const scope=new AsyncLocalStorage()
  const create=controller.create, select=controller.selectModel, save=defaults.saveSelection
  const createDescriptor=Object.getOwnPropertyDescriptor(controller,'create')
  const selectDescriptor=Object.getOwnPropertyDescriptor(controller,'selectModel')
  const saveDescriptor=Object.getOwnPropertyDescriptor(defaults,'saveSelection')
  function selectModel(request) {
    const project=getProject(request.sessionId)
    return scope.run(project?.module,()=>select.call(this,request))
  }
  async function saveSelection(selection) {
    const module=scope.getStore()
    if (!module) return save.call(this,selection)
    saveModuleModel(module,selection)
  }
  // Native "New chat" may suggest any blank session in this folder. A bound
  // plugin project owns its session even before the user sends the first turn.
  function createSession(request) {
    if (!request.sessionId || !getProject(request.sessionId)) return create.call(this,request)
    const {sessionId,...fresh}=request
    return create.call(this,fresh)
  }
  Object.defineProperty(controller,'create',{configurable:true,writable:true,value:createSession})
  Object.defineProperty(controller,'selectModel',{configurable:true,writable:true,value:selectModel})
  Object.defineProperty(defaults,'saveSelection',{configurable:true,writable:true,value:saveSelection})
  return () => {
    if (createDescriptor) Object.defineProperty(controller,'create',createDescriptor)
    else delete controller.create
    if (selectDescriptor) Object.defineProperty(controller,'selectModel',selectDescriptor)
    else delete controller.selectModel
    if (saveDescriptor) Object.defineProperty(defaults,'saveSelection',saveDescriptor)
    else delete defaults.saveSelection
  }
}

export function pinProjectModel(ctx,agent,module) {
  // Existing sessions can already have durable choices made before module defaults existed.
  if (ctx.sessionProjections.snapshot(agent.session,['modelSelection']).values.modelSelection?.next) return
  agent.model.select(moduleModel(module))
}

export async function projectModel(ctx,sessionId,module) {
  requireProject(sessionId,module)
  const active=ctx.agents.get(sessionId)
  if (active) {
    pinProjectModel(ctx,active,module)
    return active.model.current()
  }
  const observation=await ctx.sessionQuery.observeSession(sessionId,{projectionMode:'all'})
  try {
    return observation.projections?.values.modelSelection?.next ?? moduleModel(module)
  } finally {
    observation[Symbol.dispose]()
  }
}
