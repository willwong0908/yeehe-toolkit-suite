// Invoke with the pinned desktop Electron in Node mode and --experimental-import-meta-resolve. No upstream calls.
import {readFileSync,mkdtempSync,writeFileSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {pathToFileURL} from 'node:url'
import assert from 'node:assert/strict'
import {patchPressureBackoff} from './pressure-backoff.mjs'
import {patchContextBudget} from './context-budget.mjs'

const modules=process.env.YEEHE_DSH_QA_MODULES
if(!modules)throw Error('YEEHE_DSH_QA_MODULES must name the pinned runtime node_modules')
const scratch=mkdtempSync(join(tmpdir(),'yeehe-capacity-native-'))
function one(s,needle,value){
  assert.equal(s.split(needle).length,2,'native patch anchor '+needle.slice(0,60))
  return s.replace(needle,value)
}
async function patched(pkg,transform,extra=''){
  const original=join(modules,'@deepseek-ai',pkg,'lib/index.js')
  const resolve=name=>import.meta.resolve(name,pathToFileURL(original).href)
  let source=transform(readFileSync(original,'utf8'))
  source=source.replace(/from "([^"]+)"/g,(all,name)=>name.startsWith('node:')?all:
    'from '+JSON.stringify(resolve(name)))
  source=source.replace('createRequire(import.meta.url)("../package.json")',
    'createRequire(import.meta.url)('+JSON.stringify(join(modules,'@deepseek-ai',pkg,'package.json'))+')')
  const target=join(scratch,pkg+'.mjs')
  writeFileSync(target,source+'\n'+extra)
  return import(pathToFileURL(target))
}
try{
  const {Session}=await import(pathToFileURL(join(modules,'@deepseek-ai/dsh-session/lib/index.js')))
  const {BasicCompactionEngine,resolveConfig}=await patched('dsh-compaction-basic',
    s=>patchContextBudget(patchPressureBackoff(s,one),one),'export {resolveConfig};')
  for(const failureCode of ['MAX_TOKENS','CONTEXT_WINDOW_EXCEEDED'])for(const failCount of [1,2]){
    const session=Session.create('capacity-'+failCount)
    session.append('turn/start',{turn:1})
    for(let i=0;i<8;i++)session.append('user/message',{id:'m'+i,role:'user',source:{kind:'user'},
      content:[{type:'text',text:'message '+i}]},{surfaceOp:'append'})
    const measure=s=>({totalTokens:s.surface.nodes.length*30000,
      nodes:s.surface.nodes.map(seq=>({seq,tokens:30000,heuristicTokens:30000}))})
    let calls=0
    const engine=Object.create(BasicCompactionEngine.prototype)
    engine.config=resolveConfig({auto:false,thresholdRatio:.7,headroomTokens:8192,maxTokens:2147483647})
    engine.ctx={get:()=>undefined,tokenMeter:{measure},
      llm:{resolveModelInfo:async()=>({context:{contextWindow:262144},maxOutputTokens:131072})}}
    engine.regionDependencies=()=>({
      meter:{measure,estimateMessage:()=>20},
      summarize:async()=>{if(++calls<=failCount)throw Object.assign(Error('truncated'),{code:failureCode})
        return {provider:'fixture',model:'auto',summary:[{type:'text',text:'saved'}]}},
      recover:()=>false,
    })
    const agent={session,options:{provider:'fixture',model:'auto'}}
    if(failCount===1){
      await engine.compactPressure(agent,{config:{provider:'fixture',model:'auto',maxTokens:131072}},undefined,false)
      assert.ok(calls>=2&&calls<=3)
      assert.ok(session.surface.replaceGeneration>0)
    }else{
      await assert.rejects(engine.compactPressure(agent,{config:{provider:'fixture',model:'auto',maxTokens:131072}},undefined,false),/truncated/)
      const count=calls
      for(let i=0;i<9;i++)await engine.compactPressure(agent,{config:{provider:'fixture',model:'auto',maxTokens:131072}},undefined,false)
      assert.equal(calls,count)
      assert.equal(session.surface.replaceGeneration,0)
    }
  }
  let summaryLimit
  const {BasicCompactionEngine:SummaryEngine,resolveConfig:summaryConfig}=await patched('dsh-compaction-basic',
    s=>patchContextBudget(patchPressureBackoff(s,one),one),'export {resolveConfig};')
  const summaryEngine=Object.create(SummaryEngine.prototype)
  summaryEngine.config=summaryConfig({auto:false,maxTokens:2147483647})
  summaryEngine.ctx={llm:{
    resolveModelInfo:async()=>({context:{contextWindow:1048576},maxOutputTokens:393216,defaultMaxTokens:8192}),
    async *stream(options){
      summaryLimit=options.maxTokens
      yield {type:'block-start',index:0,blockType:'text'}
      yield {type:'text-delta',index:0,text:'saved'}
      yield {type:'block-end',index:0,block:{type:'text',text:'saved'}}
      yield {type:'finish',reason:{kind:'stop'}}
    },
  }}
  const summarySession=Session.create('summary-budget')
  await summaryEngine.summarize({messages:[]},{session:summarySession,options:{provider:'fixture',model:'long'}},undefined)
  assert.equal(summaryLimit,393216)
  if(process.env.YEEHE_DSH_QA_BRANDED_MODULES){
    const oldFetch=globalThis.fetch
    globalThis.fetch=async()=>({ok:true,json:async()=>({data:[{id:'auto',context_window:1048576,max_output_tokens:393216}]})})
    try{
      const branded=join(process.env.YEEHE_DSH_QA_BRANDED_MODULES,'@deepseek-ai/dsh-llm-pi-ai/lib/index.js')
      const {PiAiAdapter,resolveProfiles,companyAutoProfile,yeeheCompanyRuntime}=await patched('dsh-llm-pi-ai',
        ()=>readFileSync(branded,'utf8'),'export {resolveProfiles,companyAutoProfile,yeeheCompanyRuntime};')
      let revision,profiles
      const adapter=new PiAiAdapter({
        profiles:()=>{if(!profiles||revision!==yeeheCompanyRuntime.revision){
          profiles=resolveProfiles({'yeehe-auto':companyAutoProfile()},'deferred')
          revision=yeeheCompanyRuntime.revision
        }return profiles},
        resolveApiKey:async()=> 'fixture',
        auth:{},
      })
      const info=await adapter.resolveModel('yeehe-auto','auto')
      assert.equal(info.context.contextWindow,1048576)
      assert.equal(info.maxOutputTokens,393216)
      assert.equal((await adapter.prepareCall('yeehe-auto','auto')).model.defaultMaxTokens,393216)
      const snapshot=adapter.current()
      const sentinel=Error('captured transport options')
      let sent
      adapter.current=()=>({...snapshot,models:{getModel:snapshot.models.getModel.bind(snapshot.models),streamSimple:(_model,_context,options)=>{sent=options;throw sentinel}}})
      for(const [maxTokens,upstream] of [[undefined,true],[393216,false],[32768,false],[8192,false],[512,false]]){
        sent=undefined
        await assert.rejects(async()=>{
          for await(const _ of adapter.streamWithSnapshot({provider:'yeehe-auto',model:'auto',messages:[],maxTokens},adapter.current())){}
        },error=>error===sentinel)
        assert.ok(sent)
        if(upstream){
          assert.equal(typeof sent.onPayload,'function')
          assert.deepEqual(sent.onPayload({model:'auto',max_tokens:8192,max_completion_tokens:8192}),
            {model:'auto'})
        }else{assert.equal(sent.maxTokens,maxTokens);assert.equal(sent.onPayload,undefined)}
      }
      const runtimeSource=join(process.env.YEEHE_DSH_QA_BRANDED_MODULES,'@deepseek-ai/dsh-llm/lib/index.js')
      const {LlmRuntime}=await patched('dsh-llm',()=>readFileSync(runtimeSource,'utf8'))
      const runtime=Object.create(LlmRuntime.prototype)
      runtime.registration=()=>({adapter,provider:{id:'yeehe-auto'}})
      runtime.streamWithRegistration=(options,prepared)=>runtime.adapterStream(options,prepared)
      for(const prepared of [false,true])for(const maxTokens of [undefined,393216,8192,32768]){
        sent=undefined
        const call={provider:'yeehe-auto',model:'auto',...(maxTokens===undefined?{}:{maxTokens})}
        let stream
        if(prepared){
          const bound=await runtime.prepareCall(call)
          assert.equal(bound.adapterDefaults.maxTokens,maxTokens===undefined?true:undefined)
          stream=bound.stream({...bound.config,messages:[]})
        }else stream=runtime.stream({...call,messages:[]})
        let terminal;for await(const chunk of stream){terminal=chunk}
        assert.ok(sent,'runtime never reached transport for '+JSON.stringify({prepared,maxTokens,terminal}))
        assert.equal(sent.maxTokens,maxTokens)
        assert.equal(typeof sent.onPayload,maxTokens===undefined?'function':'undefined')
      }
      console.log('Branded native adapter refreshed limits and preserved default-versus-explicit output policy at the real transport seam.')
    }finally{globalThis.fetch=oldFetch}
  }
  console.log('Native compaction passed: exact model output ceiling, smaller-prefix recovery, 9 repeated pressure events suppressed.')
}finally{rmSync(scratch,{recursive:true,force:true})}
