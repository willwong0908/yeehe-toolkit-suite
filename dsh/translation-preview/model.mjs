// Static translations and resource entries drive the interaction prototype entirely on the device.
import {DEFAULT_STYLE_PROMPT,learnBeforeTranslation,cacheTranslations,demoPreviousTranslations,demoConfirmedEntries,allowsLearnedRule} from "./guide-rules.mjs"
import {withinStyleTarget,withdrawnIds} from "./style-compaction.mjs"
const strings = [
  ["event.title","活动标题","雾港灯会","Mistport Lantern Festival","","活动页标题"],
  ["event.claim","界面按钮","领取灯会奖励","","","按钮，移动端"],
  ["event.greeting","角色对白","嘿，旅人！雾港的灯都为你亮着呢。","","","守灯人招呼刚到港的玩家"],
  ["event.beacon","玩法说明","点亮 {count} 盏潮灯，解锁 <b>夜航</b>。","","","{count} 由游戏填入"],
  ["event.enter","界面按钮","进入雾港","","","前往活动地图"],
  ["event.warning","角色对白","慢着，雾还没散。你听见钟声了吗？","","","守灯人提醒玩家"],
  ["event.sigil","物品名称","引潮印","","","尚未确认是印章还是法印"],
  ["event.bonus","玩法说明","夜航期间，潮灯能量恢复速度提高 20%。","","","机制描述"],
]
export const workbook = {
  fileName:"雾港灯会.xlsx",sheet:"活动文本",sourceLanguage:"简体中文",
  columns:["ID","文本类型","简体中文","English","Português (Brasil)","备注"].map((label,i)=>({id:"ABCDEF"[i],label})),
  rows:strings.map((values,i)=>({row:i+2,cells:Object.fromEntries(values.map((v,j)=>["ABCDEF"[j],v]))})),
}
workbook.overview = {
  total:workbook.rows.length, types:[...new Set(strings.map(row=>row[1]))].map(kind=>({kind,count:strings.filter(r=>r[1]===kind).length})),
  keywords:["雾港","灯会","潮灯","夜航","引潮印"],
}

export const resources = {
  tb:[
    {id:"tb-event",name:"雾港活动术语库",description:"地名、活动和玩法名词"},
    {id:"tb-ui",name:"游戏界面术语库",description:"按钮、操作和系统用语"},
  ],
  tm:[
    {id:"tm-event",name:"雾港历届活动记忆",description:"灯会、雾港对白和玩法说明"},
    {id:"tm-story",name:"港城纪事·剧情记忆",description:"其他篇章的叙事和人物对白"},
  ],
}

const en = "英语", pt = "葡萄牙语（巴西）"

const memory = {
  "tm-event":[
    ["雾港灯会","Mistport Lantern Festival","Festival das Lanternas de Porto Névoa","活动标题","雾港"],
    ["点亮潮灯，解锁夜航。","Light Tide Lanterns to unlock Night Sailing.","Acenda as Lanternas da Maré para desbloquear a Navegação Noturna.","玩法说明","潮灯"],
    ["旅人，欢迎来到雾港。","Welcome to Mistport, traveler.","Boas-vindas a Porto Névoa, viajante.","角色对白","雾港"],
    ["领取巡游奖励","Claim Parade Rewards","Resgatar recompensas do desfile","界面按钮","奖励"],
    ["今夜，潮灯将照亮海面。","Tonight, the Tide Lanterns will light the sea.","Esta noite, as Lanternas da Maré vão iluminar o mar.","角色对白","潮灯"],
    ["登船巡游","Join the Parade","Participar do desfile","界面按钮","巡游"],
  ],
  "tm-story":[
    ["风从钟楼那边吹来。","The wind swept down from the belfry.","O vento vinha do campanário.","叙事","钟楼"],
    ["天亮以前，请不要叫醒我。","Pray leave me sleeping till dawn.","Peço que me deixe dormir até o amanhecer.","角色对白","天亮"],
    ["雨声歇了，山城仍在沉睡。","The rain had ceased. The hill town still slept.","A chuva cessara. A cidade serrana ainda dormia.","叙事","山城"],
    ["请坐，听我讲一个故事。","Be seated, and hear my tale.","Sente-se e escute minha história.","角色对白","故事"],
    ["山路尽头有一座驿站。","An inn stood at the end of the mountain road.","Uma estalagem se erguia ao fim da estrada da serra.","叙事","山路"],
    ["别急，清晨自有答案。","Have patience. Morning shall bring its answer.","Tenha paciência. A manhã trará sua resposta.","角色对白","清晨"],
    ["旅店挂起了蓝色的帘子。","Blue curtains hung at the inn.","Cortinas azuis pendiam na estalagem.","叙事","帘子"],
    ["我们终将再会。","We shall meet again.","Haveremos de nos reencontrar.","角色对白","再会"],
    ["他敲了三下门。","Three knocks sounded at the door.","Três batidas soaram à porta.","叙事","敲门"],
    ["请收下这封信。","Pray accept this letter.","Peço que aceite esta carta.","角色对白","信件"],
    ["塔顶传来鸦鸣。","A crow called from atop the tower.","No alto da torre, um corvo grasnou.","叙事","鸦鸣"],
    ["愿星光引领你。","May the stars be your guide.","Que as estrelas guiem seus passos.","角色对白","星光"],
    ["一枚银针落在窗台。","A silver needle lay on the sill.","Uma agulha de prata repousava no peitoril.","叙事","银针"],
    ["我们该告别了。","It is time we took our leave.","É hora de nos despedirmos.","角色对白","告别"],
  ],
}

const defaultMapping = {source:{column:"C",language:"简体中文"},targets:[{column:"D",language:en}]}
function initialGuide() {
  return {schemaVersion:4,text:DEFAULT_STYLE_PROMPT,autoOptimize:false,learned:[],dismissedLearningIds:[],lastOptimization:null}
}
export function createState() {
  return {mapping:structuredClone(defaultMapping),selection:{tb:["tb-event"],tm:["tm-event"]},
    guide:initialGuide(),translationCache:[],historySeeded:false,samples:[],results:[],report:null,feedback:[],feedbackReply:""}
}
function canonicalLang(input) {
  const l=String(input||"").trim()
  if (["English","en","en-US","英文",en].includes(l)) return en
  if (["Portuguese (Brazil)","Português (Brasil)","pt-BR","葡萄牙语(巴西)","巴葡",pt].includes(l)) return pt
  if (["Simplified Chinese","zh-CN","zh-Hans","中文",workbook.sourceLanguage].includes(l)) return workbook.sourceLanguage
  return l
}
function invalidated(state) {
  return {...state,samples:[],results:[],report:null}
}
export function setMapping(state, mapping) {
  if(mapping?.source?.column!=="C" || canonicalLang(mapping.source.language)!==workbook.sourceLanguage)
    throw new Error("模拟文件的原文为 C 列简体中文。")
  if(!Array.isArray(mapping.targets)||!mapping.targets.length) throw new Error("请至少选一列译文。")
  const targets=mapping.targets.map(x=>({column:x.column,language:canonicalLang(x.language)}))
  if(targets.some(x=>!["D","E"].includes(x.column)||![en,pt].includes(x.language)))
    throw new Error("本样板提供英语和巴西葡语译例，译文可写入 D 列或 E 列。")
  if(new Set(targets.map(x=>x.column)).size!==targets.length) throw new Error("每个目标列只能指定一种语种。")
  const next={source:{...defaultMapping.source},targets}
  return JSON.stringify(next)===JSON.stringify(state.mapping)?state:{...invalidated(state),mapping:next}
}
export function selectResources(state, selected) {
  const selection={}
  for(const kind of ["tb","tm"]) {
    const ids=selected[kind]??state.selection[kind]
    if(!Array.isArray(ids)||ids.some(id=>!resources[kind].some(r=>r.id===id))) throw new Error("请选择列表内的资源。")
    selection[kind]=[...new Set(ids)]
  }
  if(JSON.stringify(selection)===JSON.stringify(state.selection)) return state
  return {...invalidated(state),selection}
}
export function effectiveStyle(guide) {
  return [guide.text,...guide.learned.filter(r=>allowsLearnedRule(guide,r)).map(entry=>entry.text)].filter(Boolean).join("\n")
}

export function upgradeStyleState(state,previousResults=state.results) {
  if(state.guide?.schemaVersion===4)return state
  const old=state.guide||{}
  const manualKeys=new Set(old.manualRuleKeys||[])
  const edits=(old.rules||[]).filter(r=>manualKeys.has(JSON.stringify([r.language,r.kind])))
  const manualText=[old.legacyNote|| (old.manualText ? old.text : ""),...edits.map(r=>r.kind+" · "+r.rule)].filter(Boolean).join("\n")
  const guide=initialGuide()
  if(manualText) guide.text=manualText
  const migrated={...state,guide,translationCache:state.translationCache||[],historySeeded:false}
  return previousResults?.length?cacheTranslations(migrated,previousResults,{runId:"previous-export"}):migrated
}

export function editGuide(state,patch) {
  const current=state.guide
  const guide={...current}
  if(typeof patch.autoOptimize==="boolean")guide.autoOptimize=patch.autoOptimize
  if(typeof patch.text==="string" && patch.text.trim()!==effectiveStyle(current)) {
    const text=patch.text.trim()
    // Untouched learned lines retain their evidence; edited or removed ones become the user's decision.
    const preserved=current.learned.filter(r=>text.split("\n").some(line=>line===r.text))
    const preservedLines=new Set(preserved.map(r=>r.text))
    guide.text=text.split("\n").filter(line=>!preservedLines.has(line)).join("\n").trim()
    guide.learned=preserved
      guide.dismissedLearningIds=[...new Set([...current.dismissedLearningIds,...current.learned.filter(r=>!preserved.includes(r)).flatMap(withdrawnIds)])]
      if(guide.compactionBaseline && withinStyleTarget(guide))guide.compactionBaseline=null
  }
  if(JSON.stringify(guide)===JSON.stringify(current))return state
  const changed=effectiveStyle(guide)!==effectiveStyle(current)
  return {...(changed?invalidated(state):state),guide}
}

export function seedHistory(state) {
  if(state.historySeeded)return state
  const seeded=cacheTranslations(state,demoPreviousTranslations(),{runId:"previous-sample"})
  return {...seeded,historySeeded:true}
}

function sampleConfirmations(cache,libraries) {
  const sources=new Set(cache.map(entry=>entry.source))
  return demoConfirmedEntries().filter(entry=>libraries.includes(entry.library)&&sources.has(entry.source))
}

function prepareTranslation(state,lookupConfirmed=sampleConfirmations) {
  if(!state.guide.autoOptimize)return state
  const before=effectiveStyle(state.guide)
  const eligible=state.translationCache.length>0&&state.selection.tm.length>0
  const next=learnBeforeTranslation(state,eligible?lookupConfirmed(state.translationCache,state.selection.tm):[])
  if(!next.guide.lastOptimization)return next
  return {...next,guide:{...next.guide,lastOptimization:{...next.guide.lastOptimization,styleBefore:before,styleAfter:effectiveStyle(next.guide)}}}
}

function translationReferences(state) {
  return state.selection.tm.flatMap(library=>
    memory[library].map(([source,english,portuguese,,keyword])=>({source,english,portuguese,keyword,
      origin:resources.tm.find(r=>r.id===library).name})))
}


const fixtures = {
  "event.title":["Mistport Lantern Festival","Festival das Lanternas de Porto Névoa"],
  "event.claim":["Claim Festival Rewards","Resgatar recompensas do festival","Claim Rewards","Resgatar recompensas"],
  "event.greeting":["Greetings, traveler! All the lights of Mistport shine for you.","Saudações, viajante! Todas as luzes de Porto Névoa brilham para você.",
    "Hey, traveler! Mistport lit up just for you.","Ei, viajante! Porto Névoa se iluminou só pra você.",
    "Welcome, traveler. The lanterns of Mistport shine in your honor.","Boas-vindas, viajante. As lanternas de Porto Névoa brilham em sua homenagem."],
  "event.beacon":["Light {count} Tide Lanterns to unlock <b>Night Sailing</b>.","Acenda {count} Lanternas da Maré para desbloquear a <b>Navegação Noturna</b>."],
  "event.enter":["Enter Mistport","Entrar em Porto Névoa","Enter Mistport","Entrar em Porto Névoa"],
  "event.warning":["Wait, the mist hasn't lifted. Can you hear the bell?","Espere, a névoa ainda não se dissipou. Consegue ouvir o sino?",
    "Hold on, it's still foggy. Hear that bell?","Calma, ainda tá uma névoa danada. Ouviu o sino?",
    "Wait. The mist has yet to lift. Do you hear the bell?","Espere. A névoa ainda não se dissipou. Ouve o sino?"],
  "event.sigil":["Tide Sigil","Selo da Maré"],
  "event.bonus":["During Night Sailing, Tide Lantern energy regenerates 20% faster.",
    "Durante a Navegação Noturna, a energia das Lanternas da Maré se regenera 20% mais rápido."],
}
function toneFor(text) {
  if(/正式|庄重|书面|古典|避免口语|不要口语/.test(text)&&!/别.{0,3}书面|别.{0,3}正式|不要.{0,3}正式/.test(text)) return "formal"
  if(/口语|自然[一些点]|随意|亲切|活泼|轻松|别.{0,3}书面|casual/i.test(text)) return "casual"
  return ""
}
function wantsShort(text) {
  return /简短|短点|短一|短些|精简|简洁|更短|缩短|short/i.test(text)
}
function rowTranslations(state) {
  const guide=state.guide
  const instructions=state.feedback.join("\n")
  const requestedTone=state.feedback.map(toneFor).filter(Boolean).at(-1)
  const memories=translationReferences(state)
  const termbase=state.selection.tb.includes("tb-event")
  return state.mapping.targets.flatMap(({column,language})=>workbook.rows.map(({row,cells})=>{
    const source=cells[state.mapping.source.column], existing=cells[column], kind=cells.B
    const index=language===pt?1:0
    const variants=fixtures[cells.A]
    const refs=[]
    const context=cells.F
    let target=variants[index], note=""
    const applicable=guide.learned.filter(r=>r.language===language&&r.kind===kind&&allowsLearnedRule(guide,r))
    const style=[guide.text,...applicable.map(r=>r.text)].join("\n")
    const sentenceCase=language===en && kind==="界面按钮" && (applicable.some(r=>r.pattern==="sentence-case")||/sentence case|句首大写|句式大小写/i.test(guide.text))
    if(kind==="界面按钮"&&(wantsShort(instructions)||wantsShort(style))) target=variants[index+2]
    const tone=requestedTone||toneFor(style)
    if(kind==="角色对白"&&tone) target=variants[index+(tone==="formal"?4:2)]
    if(sentenceCase)target=target.replace(/\b(?:Festival|Rewards)\b/g,word=>word.toLowerCase())
    const hit=memories.find(e=>e.source===source)||memories.find(e=>source.includes(e.keyword))
    if(termbase) {
      const terms=workbook.overview.keywords.filter(k=>k!=="引潮印"&&source.includes(k))
      if(terms.length) refs.push("雾港活动术语库 · "+terms.join("、"))
    } else if(!hit) {
      target=target.replaceAll("Mistport","Fog Harbor").replaceAll("Tide Lantern","Tidal Lantern")
        .replaceAll("Night Sailing","Night Voyage").replaceAll("Porto Névoa","Porto da Névoa")
    }
    if(state.selection.tb.includes("tb-ui")&&kind==="界面按钮") refs.push("游戏界面术语库 · 操作动词")
    if(hit) refs.push(hit.origin+" · "+(language===pt?hit.portuguese:hit.english))
    if(applicable.length)refs.push(...applicable.map(r=>"项目风格 · "+r.text))
    if(cells.A==="event.sigil") note="请确认“引潮印”是实体印章还是角色施加的法印。当前译文采用法印。"
    if(existing) {
      target=existing
      note=column==="D"&&language!==en?"原表已有英语译文，与此列新选语种不同。请确认目标列。":""
      refs.length=0
      refs.push("原表已有译文")
    }
    const protectedTokens=source.match(/\{[^}]+\}|<[^>]+>|\d+%/g)||[]
    if(protectedTokens.some(t=>!target.includes(t))) note="请核对译文中的变量、标记或数值。"
    return {row,column,source,target,sourceLanguage:state.mapping.source.language,language,kind,context,refs,note,status:existing?"preserved":"translated"}
  }))
}
export function trial(state,{lookupConfirmed}={}) {
  return previewRows(prepareTranslation(state,lookupConfirmed))
}
function previewRows(state) {
  const rows=rowTranslations(state)
  const samples=state.mapping.targets.flatMap(({column})=>["界面按钮","角色对白","玩法说明"].map(kind=>
    rows.find(r=>r.column===column&&r.kind===kind&&r.status==="translated")).filter(Boolean))
  return {...state,samples,results:[],report:null}
}
export function applyFeedback(state, message) {
  const text=String(message||"").trim()
  if(!text) throw new Error("请输入风格调整要求。")
  const known=Boolean(toneFor(text)||wantsShort(text))
  const snapshot=state.samples.length?state.samples:previewRows(state).samples
  const feedback=[...state.feedback,text]
  const next=previewRows({...state,feedback})
  const samples=next.samples.map(r=>{
    const previous=snapshot.find(p=>p.row===r.row&&p.column===r.column)
    return {...r,previousTarget:previous?.target||"",changed:!!previous&&previous.target!==r.target}
  })
  const changed=samples.filter(r=>r.changed).length
  const feedbackReply=known?(changed?"已调整 "+changed+" 条试译，确认后会按这个风格翻译全表。":"当前试译已采用这一风格。"):
    "已记录这次要求。样板可演示“按钮短一点”“对白更口语”或“对白正式一些”，其他要求留待接入翻译引擎。"
  return {...next,samples,feedbackReply}
}
export function translate(state,{lookupConfirmed,runId,translatedAt}={}) {
  state=prepareTranslation(state,lookupConfirmed)
  const results=rowTranslations(state)
  const report={total:results.length,translated:results.filter(r=>r.status==="translated").length,
    preserved:results.filter(r=>r.status==="preserved").length,attention:results.filter(r=>r.note).length,rows:results}
  return cacheTranslations({...state,results,report},results,{runId,translatedAt})
}
