import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import test from 'node:test'
import {runInNewContext} from 'node:vm'
import {webcrypto} from 'node:crypto'
import {setImmediate as nextTick} from 'node:timers/promises'

function elements(value) {
  if (Array.isArray(value)) return value.flatMap(elements)
  if (value?.type) return [value,...elements(value.children)]
  return []
}

test('native Feishu submit distinguishes real file chips, uploaded files, typed text, and group ownership',async()=>{
  const userSessions=[],rpc=[],released=[]
  let draft,dispose,component,activity,failStatus=true,failPrepare=false,abandoned=0
  const native={
    async sendSession(session,text,ids,mode,signal,accept){
      userSessions.push(session.sessionId)
      const submission=session.beginSubmission({})
      return session.prompt(text,mode,signal,submission.requestId)
    },
    input:{for:()=>({state:{getSnapshot:()=>draft}})},
    resolveDraftAttachments:ids=>ids.map(id=>({kind:'file',id,file:{name:'drop.txt',size:11}})),
    fileUploads:{getSnapshot:()=>({uploaded:{status:'ready',receiptId:'receipt'}})},
    releaseDraftAttachment:id=>released.push(id),
  }
  const original=native.sendSession
  const ctx={
    conversation:native,sessions:{binding:id=>({ctx:{id}})},
    connection:{rpc:{call:async(_url,_method,args)=>{
      rpc.push(args)
      if(args.op==='status'&&failStatus){failStatus=false;throw Error('回执连接中断')}
      if(args.op==='prepareAttachment'&&failPrepare)throw Error('附件已移走')
      const values={get:{module:args.sessionId==='group'?'feishu':'translate'},sendAttachment:{},prepareAttachment:{id:'bound'},status:{status:'sent'}}
      return {ok:true,value:values[args.op]}
    }}},
    effect:fn=>{dispose=fn()},slots:{inject(){},registerFactory(_options,fn){activity=fn}},
  }
  const react={createElement:(type,props,...children)=>({type,props,children}),useState:x=>[x,()=>{}],useSyncExternalStore(){},useLayoutEffect(){},useEffect(){}}
  const window={__ModuleLoader__:{load:entry=>{component=entry.factory(()=>react)}}}
  runInNewContext(readFileSync(new URL('./client.mjs',import.meta.url),'utf8'),{window,crypto:webcrypto,setTimeout})
  component.apply({...ctx,effect:fn=>fn(),inject:(_deps,cb)=>cb(ctx)})
  const prompts=[]
  const face=id=>({sessionId:id,beginSubmission:()=>({requestId:'native-request',abandon(){abandoned++}}),prompt:(...args)=>{prompts.push(args);return {kind:'success'}}})
  const chip={source:'reference',appearance:'file',ref:'@A.txt',label:'A.txt',offset:0,length:6}
  draft={draft:'@A.txt',occurrences:[chip]}
  await native.sendSession(face('group'),'@A.txt',['uploaded'],'queue')
  for(let i=0;i<5;i++)await nextTick()
  assert.deepEqual(userSessions,[])
  assert.deepEqual(rpc.filter(a=>a.op==='sendAttachment').map(a=>a.reference||a.receiptId),['@A.txt','receipt'])
  assert.deepEqual(released,['uploaded'])
  const view=activity({project:{sessionId:'group'},sessionId:'group'})
  const retry=elements(view.type(view.props)).find(el=>el.type==='button'&&el.children[0]==='重试')
  assert.ok(retry)
  await retry.props.onClick()
  assert.equal(rpc.filter(a=>a.op==='sendAttachment').length,2,'a confirmed send is not repeated after reconnecting')
  assert.equal(rpc.filter(a=>a.op==='status').at(-1).id,rpc.find(a=>a.op==='sendAttachment').id)
  draft={draft:'@A.txt 建一张进度表',occurrences:[chip]}
  await native.sendSession(face('group'),draft.draft,['uploaded'],'queue')
  assert.equal(prompts[0][0],draft.draft)
  assert.deepEqual(rpc.filter(a=>a.op==='prepareAttachment').map(a=>a.requestId),['native-request','native-request'])
  assert.equal(rpc.filter(a=>a.op==='sendAttachment').length,2)
  failPrepare=true
  await assert.rejects(native.sendSession(face('group'),draft.draft,['uploaded'],'queue'),/附件已移走/)
  assert.equal(prompts.length,1)
  assert.equal(abandoned,1,'failed preparation retires the native pending message')
  draft={draft:'@A.txt',occurrences:[]}
  await native.sendSession(face('group'),draft.draft,[],'queue')
  draft={draft:'',occurrences:[]}
  await native.sendSession(face('normal'),'', ['uploaded'],'queue')
  assert.deepEqual(userSessions,['group','group','group','normal'])
  dispose()
  assert.equal(native.sendSession,original)
})

// Exercise the registered desktop component's buttons and actual rendered cell tree.
function desktopFixture(module,call,globals={}) {
  const hooks=[], registered=new Map(), effects=[]
  let cursor=0, plugin
  const react={
    createElement:(type,props,...children)=>({type,props:props||{},children}),
    useState(initial){
      const i=cursor++
      if(!(i in hooks))hooks[i]=typeof initial==='function'?initial():initial
      return [hooks[i],value=>{hooks[i]=typeof value==='function'?value(hooks[i]):value}]
    },
    useRef(value){return this.useState(()=>({current:value}))[0]},
    useEffect(effect,deps){
      const i=cursor++,previous=hooks[i]
      if(!previous||!deps||deps.some((d,j)=>!Object.is(d,previous.deps?.[j]))){
        effects.push(()=>{previous?.cleanup?.();hooks[i]={deps,cleanup:effect()}})
      }
    },useMemo:fn=>fn(),
  }
  react.useRef=react.useRef.bind(react)
  const window={__ModuleLoader__:{load(entry){plugin=entry.factory(()=>react)}}}
  runInNewContext(readFileSync(new URL('./client.mjs',import.meta.url),'utf8'),{window,...globals})
  plugin.apply({inject(){},effect(){},slots:{inject:(_name,fn)=>fn(),register:({name,id},component)=>registered.set(name+'/'+id,component)}})
  const component=registered.get('yeehe.workbench.desktop/'+module)
  assert.ok(component)
  return ()=>{
    cursor=0
    const tree=elements(component({call}))
    for(const run of effects.splice(0))run()
    return tree
  }
}

async function diffPreview(rows) {
  const calls=[]
  const call=async(op,args)=>{
    calls.push({op,...args})
    if(op==='compare')return {resultId:'r',total:rows.length,mode:'field_match'}
    if(op==='page')return {records:rows,matched_count:rows.length,offset:0}
    return {}
  }
  const render=desktopFixture('diff',call)
  render()
  await nextTick()
  const inputs=render().filter(el=>el.type.name==='NativePath')
  inputs[0].props.onChange('D:/old.xlsx');inputs[1].props.onChange('D:/new.xlsx')
  await render().find(el=>el.type==='button'&&el.children[0]==='开始比对').props.onClick()
  return {calls,pairs:render().filter(el=>el.type.name==='PreviewValues').map(el=>el.type(el.props))}
}

test('Diff waits for restoration without local storage and displays both paths before any focus event',async()=>{
  const calls=[]
  let settle
  const result=new Promise(resolve=>{settle=resolve})
  const render=desktopFixture('diff',async(op)=>{
    calls.push(op)
    if(op==='status')return result
    if(op==='page')return {records:[],matched_count:0,offset:0}
  })
  const initial=render()
  assert.ok(initial.some(el=>el.props.role==='status'))
  assert.equal(initial.some(el=>el.type.name==='NativePath'),false)
  assert.deepEqual(calls,['status'])
  settle({resultId:'restored',left:'D:/old.xlsx',right:'D:/new.xlsx',mode:'position',total:0})
  await nextTick()
  const inputs=render().filter(el=>el.type.name==='NativePath')
  assert.deepEqual(inputs.map(el=>el.props.value),['D:/old.xlsx','D:/new.xlsx'])
  assert.deepEqual(calls,['status','page'])
})
const row=(oldValue,newValue)=>({value_a:oldValue,value_b:newValue,file_path_a:'D:/old.xlsx',file_path_b:'E:/new.xlsx',
  sheet_a:'旧表',sheet_b:'新表',cell_address_a:'B2',cell_address_b:'F7',diff_kind:'field_value'})
const deltas=(cell,kind)=>elements(cell).filter(el=>el.type==='strong'&&el.props['data-change']===kind).map(el=>el.children[0]).join('|')
function cellText(cell) {
  if(Array.isArray(cell))return cell.map(cellText).join('')
  return cell?.type?cell.children.map(cellText).join(''):String(cell??'')
}

test('Diff highlights changed runs and preserves unchanged text and independent A/B coordinates',async()=>{
  const cases=[row('A🔥B多C旧D','A🎮B新C改D'),row('abc',''),row('','增'),row('aaaBbbaa','aaBbCaa'),
    row('红'+'xyz'.repeat(450)+'左'+'盾'.repeat(200)+'尾','蓝'+'xyz'.repeat(450)+'右'+'盾'.repeat(200)+'终')]
  const {pairs,calls}=await diffPreview(cases)
  for(let i=0;i<pairs.length;i++){
    for(const [j,key] of ['value_a','value_b'].entries()){
      assert.equal(cellText(pairs[i][j]),cases[i][key]||'（空）')
    }
  }
  assert.equal(deltas(pairs[0][0],'removed'),'🔥|多|旧')
  assert.equal(deltas(pairs[0][1],'added'),'🎮|新|改')
  assert.equal(deltas(pairs[1][0],'removed'),'abc');assert.equal(deltas(pairs[1][1],'added'),'')
  assert.equal(deltas(pairs[2][0],'removed'),'');assert.equal(deltas(pairs[2][1],'added'),'增')
  assert.equal(deltas(pairs[3][0],'removed'),'a|b');assert.equal(deltas(pairs[3][1],'added'),'C')
  assert.equal(deltas(pairs[4][0],'removed'),'红|左|尾');assert.equal(deltas(pairs[4][1],'added'),'蓝|右|终')
  for(const cell of pairs[0])await elements(cell).find(el=>el.type==='button').props.onClick()
  assert.deepEqual(calls.filter(c=>c.op==='open'),[{op:'open',path:'D:/old.xlsx',sheet:'旧表',cell:'B2'},{op:'open',path:'E:/new.xlsx',sheet:'新表',cell:'F7'}])
})

test('single-sided field matches render one actionable cell and mark the reference value only',async()=>{
  const left={...row(null,null),diff_kind:'unmatched_reference',reference_value:'SK-77',cell_address_b:'',sheet_b:''}
  const right={...row(null,null),diff_kind:'unmatched_reference',reference_value:'SK-88',cell_address_a:'',sheet_a:''}
  const {pairs}=await diffPreview([left,right])
  assert.equal(elements(pairs[0][1]).some(el=>el.type==='button'),false)
  assert.equal(elements(pairs[1][0]).some(el=>el.type==='button'),false)
  assert.equal(deltas(pairs[0][0],'removed'),'SK-77');assert.equal(deltas(pairs[1][1],'added'),'SK-88')
})

test('clicking a search hit opens the matched cell; expanded cells have separate open and copy actions',async()=>{
  const calls=[],clipboard=[]
  const path='D:/项目/归档/台词.xlsx',sheet='对白',values=Array(27).fill('')
  values[1]='剧情对白';values[26]='你好，旅行者'
  const hit={path,file_name:'台词.xlsx',relative_path:'归档/台词.xlsx',sheet_name:sheet,row_index:90,
    row_values:values,matched_columns:[26],cell:'AA90'}
  const render=desktopFixture('search',async(op,args)=>{
    calls.push({op,...args})
    if(op==='search')return {query:'你好',items:[hit],scanned_rows:92}
  },{navigator:{clipboard:{writeText:async text=>clipboard.push(text)}}})
  render().find(el=>el.type.name==='NativePath').props.onChange('D:/项目')
  render().find(el=>el.props.placeholder==='输入要搜索的文字').props.onChange({target:{value:'你好'}})
  render().find(el=>el.type==='form').props.onSubmit({preventDefault(){},nativeEvent:{submitter:{}}})
  await nextTick()
  const item=render().find(el=>el.type.name==='SearchHit')
  assert.ok(item)
  const row=elements(item.type(item.props))
  const detail=elements(row.find(el=>el.type==='details'))
  await row.find(el=>el.props.className==='cross-open').props.onClick()
  await detail.find(el=>el.props.title==='在源文件中定位 B90').props.onClick()
  assert.deepEqual(clipboard,[])
  await detail.find(el=>el.props['aria-label']==='复制 B90').props.onClick()
  assert.deepEqual(clipboard,['剧情对白'])
  assert.deepEqual(calls.filter(c=>c.op==='open'),[{op:'open',path,sheet,cell:'AA90'},{op:'open',path,sheet,cell:'B90'}])
})
