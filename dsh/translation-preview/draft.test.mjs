import {registerHooks} from 'node:module'
import {mkdirSync, mkdtempSync, readFileSync, symlinkSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join, relative} from 'node:path'
import {DatabaseSync} from 'node:sqlite'
import {createState} from './model.mjs'
import {execFileSync} from 'node:child_process'
import test from 'node:test'
import assert from 'node:assert/strict'

test('native file and mention uploads ignore persisted mapping drafts and honor chat scope', async () => {
  const hooks=registerHooks({resolve(specifier, context, next){
    if(specifier==='@deepseek-ai/dsh-tools')return {url:'data:text/javascript,export const defineTool=t=>t',shortCircuit:true}
    return next(specifier,context)
  }})
  let apply
  try {({apply}=await import('./index.mjs'))} finally {hooks.deregister()}
  const dir=mkdtempSync(join(tmpdir(),'translation-draft-'))
  Object.assign(process.env,{DSH_HOME:dir,YEEHE_TRANSLATION_PREVIEW:'1',YEEHE_TRANSLATION_PREVIEW_PROJECT:dir})
  const project={module:'translate',cwd:dir,resources:{sourceLanguage:'简体中文,繁体中文',targetLanguage:'英语,日语'}},tools={},id='session'
  const ref={name:'demo.csv',attachmentId:'sha256:'+'a'.repeat(64)}
  writeFileSync(join(dir,ref.name),'中文,英语\n打开,Open\n')
  let stream, endpoint, service, sharedReader, sessionEvent, mode='workspace-write'
  const prompts={},activation={}
  let skills,installSkills,skillLoaded=false
  const updates=[],deliveries=[]
  const modelRequests=[],modelRoutes=[]
  let coordinator={provider:'yeehe-auto',model:'auto'}
  let holdModel,partialReply,convertedPath
  const jobs=new Map()
  apply({jobs:{start(spec){const id='job-'+jobs.size;jobs.set(id,spec.run({id,updateProgress(){}}));return id},wait:id=>jobs.get(id).done},sandboxPolicy:{resolve:()=>({mode})},llm:{resolveCallConfig:async route=>route},on:(event,fn)=>{if(event==='llm/stream')stream=fn; if(event==='session/event')sessionEvent=fn},effect(){},yeeheWorkbench:{skillTools:()=>()=>skillLoaded,projectModel:()=>coordinator,taskDelivery:()=>({update:(...args)=>updates.push(args),finish:(...args)=>deliveries.push(args)}),getProject:()=>project,requireProject:()=>project,registerCleaner:()=>()=>{},
    executionJson:async (_route,_id,messages)=>{
      const request=JSON.parse(messages.at(-1).content)
      modelRequests.push(request)
      modelRoutes.push(_route)
      if(holdModel)await holdModel()
      if(partialReply)return partialReply(request)
      return {items:request.rows.map(({id})=>({id,translation:'Open'}))}
    }},
    provide:(_,value)=>{service=value},systemPrompt:{section:s=>{prompts[s.name]=s.text}},
    tools:{register:(t,options)=>{tools[t.name]=t;activation[t.name]=options.when}},
    get:key=>key==='skills'?skills:key==='yeeheTableReader'?sharedReader:key==='officeKit'?
      {convertTo:async()=>({path:convertedPath})}:{fileHostPath:()=>join(dir,ref.name)},
    inject:(services,fn)=>{
      if(services.includes('skills'))installSkills=fn
      else fn({connection:{fetch:{register:r=>endpoint=r.fetch}}})
    }})
  // DSH rejects the complete plugin if any nested object omits this flag.
  function checkParameter(schema,path){
    if(schema.type==='object')assert.equal(typeof schema.additionalProperties,'boolean',path)
    for(const [name,child] of Object.entries(schema.properties||{}))checkParameter(child,path+'.'+name)
    if(schema.items)checkParameter(schema.items,path+'[]')
  }
  for(const tool of Object.values(tools))
    for(const [key,schema] of Object.entries(tool.parameters||{}))checkParameter(schema,tool.name+'.'+key)
  async function rpc(op,args={}){
    const response=await endpoint({json:async()=>({type:'client-request',method:'yeehe/translation-preview',rpcId:'1',payload:{op,sessionId:id,ref,...args}})})
    const {result}=await response.json()
    assert.ok(result.ok,result.error?.message)
    return result.value
  }
  async function send(messageId){
    const message={id:messageId,role:'user',source:{kind:'user'},content:[{type:'file',attachment:ref}]}
    const events=stream({messages:[message],sessionId:id},async function*(){yield 'chunk'})
    assert.deepEqual(await Array.fromAsync(events),['chunk'])
  }
  const exec={agent:{session:{id}}}
  const sendPlain=async messageId=>Array.fromAsync(stream({messages:[{id:messageId,role:'user',source:{kind:'user'},content:[{type:'text',text:'翻译项目文件'}]}],sessionId:id},async function*(){}))
  project.resources.targetLanguage='英语'
  await sendPlain('workspace-file')
  const file='source/工作 流程.csv'
  mkdirSync(join(dir,'source'))
  writeFileSync(join(dir,file),'中文,英语\n欢迎,\n')
  const translate=args=>tools.yeehe_translation_file.execute(args,exec)
  assert.equal((await translate({})).state,'select_file')
  assert.equal((await translate({file})).file,file)
  assert.equal((await tools.yeehe_translation_context.execute({file},exec)).file,file)
  await assert.rejects(translate({file,fileId:ref.attachmentId}),/只能|选择其中一个/)
  const outside=mkdtempSync(join(tmpdir(),'translation-outside-'))
  writeFileSync(join(outside,'input.csv'),'中文,英语\n外部,\n')
  symlinkSync(outside,join(dir,'linked'),'junction')
  for(const invalid of [relative(dir,join(outside,'input.csv')),join(outside,'input.csv'),'linked/input.csv'])
    await assert.rejects(translate({file:invalid}),/本项目/)
  assert.equal(modelRequests.length,0)
  const delivered=await translate({file,layouts:[{sheet:'table',headerRow:1,dataStartRow:2,sourceCol:1,
    sourceLanguage:'简体中文',targets:[{column:2,language:'英语'}]}]})
  assert.equal(delivered.written,1,JSON.stringify(delivered))
  assert.match(readFileSync(delivered.file,'utf8'),/欢迎,Open/)
  assert.equal(readFileSync(join(dir,file),'utf8'),'中文,英语\n欢迎,\n')
  await sendPlain('workspace-resume')
  assert.equal((await translate({file,resume:true})).runId,delivered.runId)
  assert.equal(modelRequests.length,1)
  assert.equal((await translate({})).state,'select_file')
  modelRequests.length=0
  modelRoutes.length=0
  jobs.clear()
  project.resources.targetLanguage='英语,日语'
  const available=()=>Object.keys(activation).filter(key=>activation[key](exec)).sort()
  let provider
  skills={registerProvider:factory=>{provider=factory()}}
  installSkills({skills})
  const registeredSkill=await provider.get({name:'yeehe-translation'})
  assert.equal(registeredSkill.name,'yeehe-translation')
  assert.equal(registeredSkill.provider,provider.name)
  assert.deepEqual(available(),['yeehe_translation_context','yeehe_translation_file'])
  skillLoaded=true
  assert.equal(available().length,9)
  skillLoaded=false
  skills=undefined
  assert.equal(available().length,9)
  const legacy={台词:{0:{role:'source',language:'日语'},2:{role:'target',language:'葡语',sourceIndex:'0'}}}
  await rpc('status')
  const db=new DatabaseSync(join(dir,'yeehe-translation-preview','preview.sqlite'))
  db.prepare('INSERT INTO previews VALUES(?,?)').run(id,JSON.stringify({state:createState(),revision:1,
    fileMappings:{[JSON.stringify([ref.attachmentId,ref.name])]:legacy},lastFileTurn:{messageId:'first',mappings:legacy}}))
  db.close()
  await send('first')
  const attached=await tools.yeehe_translation_context.execute({fileId:ref.name,raw:true},exec)
  assert.equal('manualMapping' in attached,false)
  assert.deepEqual(attached.sheets[0].rows,[['中文','英语'],['打开','Open']])
  assert.match(prompts['yeehe-translation-model'](exec),/需要看表时用 yeehe_translation_context/)
  const pageRequests=[]
  sharedReader={readPage:async args=>{
    pageRequests.push(args)
    return {sheets:['table'],tables:[{name:'table',firstColumn:2,rows:[{row:2,values:['Open']}],nextOffset:null,nextColumnOffset:null}]}
  }}
  assert.match(prompts['yeehe-translation-model'](exec),/需要看表时用 yeehe_read_table/)
  const legacyPage=await tools.yeehe_translation_context.execute({fileId:ref.name,offset:1,columnOffset:1},exec)
  assert.deepEqual(legacyPage.sheets,[{name:'table',firstRow:2,firstColumn:2,rows:[['Open']],nextOffset:null,nextColumnOffset:null}])
  assert.equal(pageRequests[0].workspace,dir)
  assert.equal(pageRequests[0].file,ref.name)
  assert.equal(pageRequests[0].view,'window')
  assert.equal(pageRequests[0].cellChars,128)
  const settings=await tools.yeehe_translation_context.execute({settingsOnly:true},exec)
  assert.equal(settings.sheets,undefined)
  assert.deepEqual(settings.files,[{name:ref.name,fileId:ref.attachmentId}])
  assert.equal(pageRequests.length,1)
  const pendingMap=await tools.yeehe_translation_file.execute({},exec)
  assert.equal(pendingMap.state,'needs_mapping')
  assert.equal(pendingMap.tool,'yeehe_read_table')
  assert.deepEqual(pendingMap.preview.tables[0].rows,[{row:2,values:['Open']}])
  assert.equal(pageRequests[1].view,'preview')
  assert.equal(jobs.size,0)
  sharedReader=undefined
  assert.equal('fileMappings' in await rpc('status'),false)
  await assert.rejects(()=>rpc('setFileMapping',{mapping:legacy}))
  const name='台词 版本.xlsx',mention='@"'+name+'"',python=process.env.YEEHE_PYTHON||'python'
  execFileSync(python,['-c',[
    'from openpyxl import Workbook','import sys','w=Workbook();s=w.active;s.title="台词"',
    's.append(["简体中文","en","en","pt-BR"]);s.append(["打开",None,None,None]);w.save(sys.argv[1]);w.close()'
  ].join('\n'),join(dir,name)])
  const message={id:'english',role:'user',source:{kind:'user'},content:[{type:'text',text:'只翻英语 '+mention}]}
  project.resources.sourceLanguage='简体中文';project.resources.targetLanguage='英语'
  project.resources.executionModel={provider:'qa',model:'translator'}
  await Array.fromAsync(stream({messages:[message],sessionId:id},async function*(){}))
  const inferred=await tools.yeehe_translation_workbook.execute({},exec)
  assert.equal(inferred.state,'needs_mapping')
  assert.deepEqual(inferred.preview[0].rows[0],['简体中文','en','en','pt-BR'])
  assert.equal(modelRequests.length,0)
  project.resources.targetLanguage='巴葡'
  const native=await tools.yeehe_translation_context.execute({fileId:name,raw:true},exec)
  assert.deepEqual(native.files.map(f=>f.name),[name])
  assert.deepEqual(native.targetLanguages,['英语'])
  const choose=column=>({layouts:[{sheet:'台词',headerRow:1,dataStartRow:2,sourceCol:1,sourceLanguage:'简体中文',targets:[{column,language:'英语'}]}]})
  const pinned=await tools.yeehe_translation_workbook.execute(choose(4),exec)
  assert.equal(pinned.state,'failed')
  assert.match(pinned.error,/语种不符/)
  assert.equal(modelRequests.length,0)
  const result=await tools.yeehe_translation_file.execute(choose(3),exec)
  assert.equal(result.written,1,JSON.stringify(result))
  const oldReceipt=await tools.yeehe_translation_workbook.execute({resume:true},exec)
  assert.equal(oldReceipt.runId,result.runId)
  assert.equal(oldReceipt.file,result.file)
  assert.deepEqual(modelRequests.map(r=>r.targetLanguage),['eng'])
  const cells=file=>JSON.parse(execFileSync(python,['-c',[
    'import sys,json','from openpyxl import load_workbook','w=load_workbook(sys.argv[1])',
    'print(json.dumps([c.value for c in w.active[2]]));w.close()'
  ].join('\n'),file],{encoding:'utf8'}))
  assert.deepEqual(cells(result.file),['打开',null,'Open',null])
  assert.deepEqual(cells(join(dir,name)),['打开',null,null,null])
  const larger='test.xlsx'
  execFileSync(python,['-c',[
    'from openpyxl import Workbook','import sys','w=Workbook();s=w.active',
    's.append(["Key","Text","en","jp"])',
    'for i in range(210): s.append([i,"界面文本 "+str(i)," " if i%2 else "",None])',
    's.append([210,"已有","Keep Me",None]);w.save(sys.argv[1]);w.close()'
  ].join('\n'),join(dir,larger)])
  project.resources.sourceLanguage='自动检测';project.resources.targetLanguage='英语'
  await Array.fromAsync(stream({messages:[{...message,id:'full',content:[{type:'text',text:'翻译 @"test.xlsx"'}]}],sessionId:id},async function*(){}))
  const workbook=args=>tools.yeehe_translation_workbook.execute(args,exec)
  assert.equal((await workbook({resume:true})).state,'no_checkpoint')
  const mapping=await workbook({})
  assert.equal(mapping.state,'needs_mapping')
  const contents=await tools.yeehe_translation_context.execute({fileId:larger,offset:0,limit:2},exec)
  assert.deepEqual(contents.sheets[0].rows[0],['Key','Text','en','jp'])
  const fullScope={layouts:[{sheet:'Sheet',headerRow:1,dataStartRow:2,sourceCol:2,
    sourceLanguage:'中文',targets:[{column:3,language:'英语'}]}]}
  const entered=Promise.withResolvers(), release=Promise.withResolvers()
  holdModel=()=>{entered.resolve();return release.promise}
  const inProgress=workbook(fullScope)
  try {
    await Promise.race([entered.promise,inProgress.then(()=>{throw Error('workbook finished before dispatch')})])
    const repeated=await workbook(fullScope)
    assert.equal(repeated.state,'running')
    await assert.rejects(tools.yeehe_translation_export.execute({...fullScope,generationIds:['premature']},exec),/等待后台通知/)
  } finally {holdModel=undefined;release.resolve()}
  const completed=await inProgress
  assert.equal(completed.state,'completed',JSON.stringify(completed))
  assert.equal(completed.written,210)
  assert.ok(updates.some(([stage,count,total])=>stage==='正在翻译'&&count>0&&total>=count))
  assert.equal(deliveries.filter(([,files])=>files?.includes(completed.file)).length,1)
  assert.equal((await workbook({resume:true})).file,completed.file)
  assert.equal(deliveries.filter(([,files])=>files?.includes(completed.file)).length,1)
  execFileSync(python,['-c',[
    'from openpyxl import load_workbook','import sys','s=load_workbook(sys.argv[1]).active',
    'assert all(s.cell(i,3).value=="Open" and s.cell(i,4).value is None for i in range(2,212))',
    'assert s["C212"].value=="Keep Me"'
  ].join('\n'),completed.file])
  const sendBookTurn=async turnId=>Array.fromAsync(stream({messages:[{...message,id:turnId,
    content:[{type:'text',text:'翻译 @"test.xlsx"'}]}],sessionId:id},async function*(){}))
  await sendBookTurn('partial-batch')
  partialReply=request=>({partialReason:'settled',items:request.rows.filter(row=>row.id%2).map(({id})=>({id,translation:'Saved '+id}))})
  const partial=await workbook({...fullScope,firstRow:2,lastRow:7,resume:false})
  assert.equal(partial.state,'incomplete',JSON.stringify(partial))
  assert.equal(partial.translated,3)
  assert.equal(partial.remaining,3)
  assert.equal(partial.file,undefined)
  const notification=await [...jobs.values()].at(-1).done
  assert.equal(notification.status,'failed')
  assert.match(notification.detail,/已保存 3 条，剩余 3 条/)
  assert.equal(JSON.parse(notification.result).runId,partial.runId)
  const observedRequests=modelRequests.length
  assert.equal((await workbook({resume:true})).state,'incomplete')
  assert.equal(modelRequests.length,observedRequests)
  partialReply=undefined
  const partialDb=new DatabaseSync(join(dir,'yeehe-translation-preview','preview.sqlite'))
  try{
    const record=partialDb.prepare('SELECT data FROM translation_drafts WHERE session_id=?').get(id)
    assert.deepEqual(Object.keys(JSON.parse(record.data).translations),['1','3','5'])
  }finally{partialDb.close()}
  await sendBookTurn('resume-partial-batch')
  const resumed=await workbook({resume:true})
  assert.equal(resumed.runId,partial.runId)
  assert.equal(resumed.written,6,JSON.stringify(resumed))
  assert.equal(modelRequests.length,observedRequests+1)
  assert.deepEqual(modelRequests.at(-1).rows.map(r=>r.id),[2,4,6])
  execFileSync(python,['-c',[
    'from openpyxl import load_workbook','import sys','s=load_workbook(sys.argv[1]).active',
    'assert [s.cell(i,3).value for i in range(2,8)]==["Saved 1","Open","Saved 3","Open","Saved 5","Open"]',
    'assert s["C212"].value=="Keep Me"'
  ].join('\n'),resumed.file])
  const first='first.xlsx'
  execFileSync(python,['-c','from openpyxl import Workbook;import sys;w=Workbook();w.active.append(["第一句"]);w.save(sys.argv[1])',join(dir,first)])
  await Array.fromAsync(stream({messages:[{...message,id:'headerless',content:[{type:'text',text:'翻译 @"first.xlsx"'}]}],sessionId:id},async function*(){}))
  const explicit=await workbook({layouts:[{sheet:'Sheet',headerRow:0,dataStartRow:1,sourceCol:1,
    sourceLanguage:'中文',targets:[{column:2,language:'英语'}]}]})
  assert.equal(explicit.written,1,JSON.stringify(explicit))
  execFileSync(python,['-c','from openpyxl import load_workbook;import sys;s=load_workbook(sys.argv[1]).active;assert s["A1"].value=="第一句" and s["B1"].value=="Open"',explicit.file])
  const current={id}
  const event=(type,data={})=>sessionEvent(current,{type,data})
  event('model/selection') // dedicated execution model keeps its own route
  assert.equal((await workbook({resume:true})).file,explicit.file)
  project.resources.executionModel=null
  sessionEvent({id:'other'},{type:'model/selection'})
  assert.equal((await workbook({resume:true})).file,explicit.file)
  event('model/selection')
  assert.equal((await workbook({})).state,'interrupted')
  const nextTurn=async messageId=>Array.fromAsync(stream({messages:[{...message,id:messageId,content:[{type:'text',text:'继续 @"first.xlsx"'}]}],sessionId:id},async function*(){}))
  await nextTurn('headerless') // a tool receipt in the same turn cannot restart the job
  assert.equal((await workbook({})).state,'interrupted')
  await nextTurn('resume-original')
  assert.equal((await workbook({resume:true})).file,explicit.file)
  mode='read-only'
  event('sandbox/mode')
  await assert.rejects(workbook({}),/只读/)
  mode='workspace-write'
  assert.equal((await workbook({})).state,'interrupted')
  await nextTurn('new-request')
  event('turn/end',{reason:{kind:'aborted'}})
  assert.equal((await workbook({})).state,'interrupted')
  const wordFile='界面 提示.docx'
  execFileSync(python,['-c',[
    'import sys,zipfile','p="<w:p><w:r><w:t>打开</w:t></w:r></w:p>"',
    `with zipfile.ZipFile(sys.argv[1],"w") as z: z.writestr("word/document.xml", ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+p+p+"</w:body></w:document>").encode())`
  ].join('\n'),join(dir,wordFile)])
  project.resources.sourceLanguage='中文';project.resources.targetLanguage='英语,日语'
  await Array.fromAsync(stream({messages:[{...message,id:'word-export',content:[{type:'text',text:'翻译 @"'+wordFile+'"'}]}],sessionId:id},async function*(){}))
  const info=await tools.yeehe_translation_context.execute({},exec)
  assert.equal(info.tool,'yeehe_translation_word')
  assert.equal(info.sheets,undefined)
  const before=modelRequests.length
  const wordTask=args=>tools.yeehe_translation_word.execute(args,exec)
  const word=await wordTask({})
  assert.equal(word.state,'completed',JSON.stringify(word))
  assert.equal(word.uniqueSegments,1)
  assert.equal(word.written,4)
  assert.equal(word.files.length,2)
  assert.equal(modelRequests.length-before,2)
  assert.deepEqual((await wordTask({resume:true})).files,word.files)
  assert.equal(modelRequests.length-before,2)
  project.resources.targetLanguage='英语'
  const attachFile=(name,turnId)=>Array.fromAsync(stream({messages:[{...message,id:turnId,
    content:[{type:'text',text:'翻译 @"'+name+'"'}]}],sessionId:id},async function*(){}))
  const trialBook='trial.xlsx',fullCell='操作说明'.repeat(32)+'结束。'
  execFileSync(python,['-c','from openpyxl import Workbook;import sys;w=Workbook();s=w.active;s["A1"]="步骤";s["A19"]=sys.argv[2];w.save(sys.argv[1]);w.close()',join(dir,trialBook),fullCell])
  await attachFile(trialBook,'trial-source')
  const trial=source=>tools.yeehe_translation_batch.execute({sourceLanguage:'中文',targetLanguage:'英语',
    rows:[{sheet:'Sheet',excelRow:19,sourceCol:1,targetCol:2,source}]},exec)
  const exportTrial=receipt=>tools.yeehe_translation_export.execute({generationIds:[receipt.generationId],
    layouts:[{sheet:'Sheet',headerRow:1,dataStartRow:2,sourceCol:1,sourceLanguage:'中文',targets:[{column:2,language:'英语'}]}]},exec)
  const beforeTrial=modelRequests.length
  const excerpt=fullCell.slice(0,27)
  const partialTrial=await trial(excerpt)
  assert.equal(modelRequests.length,beforeTrial+1)
  assert.equal(modelRequests.at(-1).rows[0].source,excerpt)
  const originalWorkbook=readFileSync(join(dir,trialBook))
  await assert.rejects(exportTrial(partialTrial),/原文不符/)
  assert.deepEqual(readFileSync(join(dir,trialBook)),originalWorkbook)
  const validTrial=await trial(fullCell)
  assert.equal(modelRequests.length,beforeTrial+2)
  assert.equal(modelRequests.at(-1).rows[0].source,fullCell)
  assert.equal((await exportTrial(validTrial)).written,1)
  convertedPath=join(dir,trialBook)
  writeFileSync(join(dir,'legacy.xls'),'office converter fixture')
  await attachFile('legacy.xls','trial-legacy')
  const converted=await exportTrial(await trial(fullCell))
  assert.equal(converted.written,1)
  assert.match(converted.file,/\.xlsx$/)
  const fileTask=(args={})=>tools.yeehe_translation_file.execute(args,exec)
  for(const [name,source,options,expected] of [
    ['greeting.txt','开始\r\n开始\r\n',{},'Open\r\nOpen\r\n'],
    ['captions.srt','1\n00:00:01,000 --> 00:00:02,000\n按钮\n',{},'1\n00:00:01,000 --> 00:00:02,000\nOpen\n'],
    ['menu.json','{"key":"keep","button":"继续"}',{fields:['/button']},'{"key":"keep","button":"Open"}'],
    ['labels.csv','开始,\r\n结束,Keep Me\r\n',{layouts:[{sheet:'table',headerRow:0,dataStartRow:1,
      sourceCol:1,sourceLanguage:'中文',targets:[{column:2,language:'英语'}]}]},'开始,Open\r\n结束,Keep Me\r\n'],
  ]){
    writeFileSync(join(dir,name),source)
    await attachFile(name,name)
    if(name.endsWith('.json')){
      const before=modelRequests.length
      assert.equal((await tools.yeehe_translation_context.execute({},exec)).state,'needs_selection')
      assert.equal((await fileTask()).state,'needs_selection')
      assert.equal(modelRequests.length,before)
    }
    const receipt=await fileTask(options)
    assert.equal(receipt.state,'completed',JSON.stringify(receipt))
    assert.equal(readFileSync(receipt.file,'utf8'),expected)
    assert.equal(readFileSync(join(dir,name),'utf8'),source)
  }
  writeFileSync(join(dir,'same-bytes.txt'),readFileSync(join(dir,'labels.csv')))
  await attachFile('same-bytes.txt','different-file-type')
  assert.equal((await fileTask({resume:true})).state,'no_checkpoint')
  const bilingual='game.xlf'
  const xml='<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2" version="1.2"><file original="game" datatype="plaintext" source-language="zh" target-language="en"><body>'+
    '<trans-unit id="1"><source>领取</source></trans-unit><trans-unit id="2"><source>你好 <x id="p"/></source></trans-unit>'+
    '<trans-unit id="3"><source>返回</source><target>Keep</target></trans-unit></body></file></xliff>'
  writeFileSync(join(dir,bilingual),xml)
  project.resources.sourceLanguage='auto';project.resources.targetLanguage='auto'
  await attachFile(bilingual,'bilingual')
  const failed=await fileTask()
  assert.equal(failed.state,'incomplete',JSON.stringify(failed))
  assert.equal(failed.remaining,1)
  const calls=modelRequests.length
  await attachFile(bilingual,'repair-marker')
  partialReply=req=>({items:req.rows.map(({id,source})=>({id,translation:source.replace('你好','Hello')}))})
  const repaired=await fileTask({resume:true})
  partialReply=undefined
  assert.equal(repaired.state,'completed',JSON.stringify(repaired))
  assert.equal(repaired.written,2)
  assert.deepEqual(modelRequests.slice(calls).map(r=>r.rows.length),[1])
  const translated=readFileSync(repaired.file,'utf8')
  assert.match(translated,/>Keep<\/target>/)
  assert.match(translated,/Hello/)
  assert.equal(readFileSync(join(dir,bilingual),'utf8'),xml)
  coordinator={provider:'custom',model:'gpt-6.1-terra'}
  project.resources.executionModel={provider:'yeehe-managed',model:'gemini-4-neon'}
  project.resources.sourceLanguage='中文';project.resources.targetLanguage='英语'
  writeFileSync(join(dir,'neon.txt'),'领取奖励')
  await attachFile('neon.txt','independent-neon')
  const neon=await fileTask()
  assert.equal(neon.state,'completed',JSON.stringify(neon))
  assert.equal(modelRoutes.at(-1).provider,'yeehe-managed')
  assert.equal(modelRoutes.at(-1).model,'gemini-4-neon')
  assert.equal(readFileSync(neon.file,'utf8'),'Open')
  project.module='review'
  await send('review')
  assert.deepEqual(service.reviewAttachments(id).map(f=>[f.name,f.path,'mapping' in f]),[[ref.name,join(dir,ref.name),false]])
  await service.removeReviewAttachments(id)
  assert.deepEqual(service.reviewAttachments(id),[])
})
