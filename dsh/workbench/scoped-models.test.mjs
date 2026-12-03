import assert from 'node:assert/strict'
import {mkdtempSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {setImmediate} from 'node:timers/promises'
import test from 'node:test'
import {moduleModel,projectAction} from './projects.mjs'
import {installModelScopes,pinProjectModel,projectModel} from './scoped-models.mjs'

test('native model selection, default persistence and blank-session reuse respect project ownership',async t=>{
  const directory=mkdtempSync(join(tmpdir(),'yeehe-model-'))
  const previous=process.env.DSH_HOME
  process.env.DSH_HOME=directory
  t.after(()=>{
    if(previous===undefined) delete process.env.DSH_HOME
    else process.env.DSH_HOME=previous
    rmSync(directory,{recursive:true,force:true})
  })
  const route=model=>({provider:'test',model})
  for(const module of ['translate','review'])
    projectAction('bind',{sessionId:module,module,name:module},directory)

  const globalSaves=[]
  const defaults={async saveSelection(selection){globalSaves.push(selection)}}
  class Controller {
    create(request){return request}
    async selectModel({model}){
      await setImmediate()
      if(model==='invalid') throw Error('unavailable')
      await defaults.saveSelection(route(model))
    }
  }
  const controller=new Controller()
  const dispose=installModelScopes(controller,defaults)
  try {
    await Promise.all(['translate','review','general'].map(sessionId=>controller.selectModel({sessionId,model:sessionId})))
    assert.deepEqual(globalSaves,[route('general')])
    assert.deepEqual(moduleModel('translate'),route('translate'))
    assert.deepEqual(moduleModel('review'),route('review'))
    await assert.rejects(controller.selectModel({sessionId:'review',model:'invalid'}))
    assert.deepEqual(moduleModel('review'),route('review'))
    assert.deepEqual(controller.create({sessionId:'review',workspaceId:'workspace'}),{workspaceId:'workspace'})
    assert.deepEqual(controller.create({sessionId:'general'}),{sessionId:'general'})

    let recorded,closed=0
    const agent={session:{},model:{select(value){recorded=value},current:()=>recorded}}
    const ctx={
      sessionProjections:{snapshot:()=>({values:{modelSelection:{next:recorded}}})},
      agents:{get:()=>undefined},
      sessionQuery:{async observeSession(){return {projections:{values:{modelSelection:{next:recorded}}},
        [Symbol.dispose](){closed++}}}},
    }
    pinProjectModel(ctx,agent,'translate')
    assert.deepEqual(recorded,route('translate'))
    recorded=route('old project')
    pinProjectModel(ctx,agent,'translate')
    assert.deepEqual(await projectModel(ctx,'translate','translate'),route('old project'))
    assert.equal(closed,1)
    await assert.rejects(projectModel(ctx,'translate','review'))
  } finally {
    dispose()
  }
  await controller.selectModel({sessionId:'translate',model:'restored'})
  assert.deepEqual(globalSaves.at(-1),route('restored'))
  assert.deepEqual(controller.create({sessionId:'review'}),{sessionId:'review'})
})
