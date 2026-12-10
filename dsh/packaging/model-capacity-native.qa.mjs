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
  const target=join(scratch,pkg+'.mjs')
  writeFileSync(target,source+'\n'+extra)
  return import(pathToFileURL(target))
}
try{
  const {Session}=await import(pathToFileURL(join(modules,'@deepseek-ai/dsh-session/lib/index.js')))
  const {BasicCompactionEngine,resolveConfig}=await patched('dsh-compaction-basic',
    s=>patchContextBudget(patchPressureBackoff(s,one),one),'export {resolveConfig};')
  for(const failCount of [1,2]){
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
      summarize:async()=>{if(++calls<=failCount)throw Object.assign(Error('truncated'),{code:'MAX_TOKENS'})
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
      const sent=[]
      const current=adapter.current.bind(adapter)
      adapter.current=()=>{
        const snapshot=current()
        snapshot.models.streamSimple=async function*(model,_context,options){
          sent.push(options.maxTokens??model.maxTokens)
          yield {type:'done',message:{stopReason:'stop',content:[{type:'text',text:'ok'}],
            usage:{input:1,output:1,totalTokens:2,cacheRead:0,cacheWrite:0}}}
        }
        return snapshot
      }
      for(const maxTokens of [8192,32768,undefined]){
        for await(const _ of adapter.stream({provider:'yeehe-auto',model:'auto',maxTokens,
          messages:[{role:'user',content:[{type:'text',text:'fixture'}]}]})){}
      }
      assert.deepEqual(sent,[8192,32768,393216])
      console.log('Branded native adapter refreshed model limits and preserved both explicit wire caps.')
    }finally{globalThis.fetch=oldFetch}
  }
  console.log('Native compaction passed: exact model output ceiling, smaller-prefix recovery, 9 repeated pressure events suppressed.')
}finally{rmSync(scratch,{recursive:true,force:true})}
