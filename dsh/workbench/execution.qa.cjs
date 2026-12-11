// Start execution.qa.py first. Accept only its disposable loopback fixture.
const fs = require('node:fs')
const path = require('node:path')
const os = require('node:os')
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const {chooseFolder} = require('./project-picker.qa.cjs')

async function main(){
  const directory=fs.realpathSync(process.argv[2])
  assert.equal(path.dirname(directory).toLowerCase(),fs.realpathSync(os.tmpdir()).toLowerCase())
  assert.ok(fs.existsSync(path.join(directory,'.qa-dual-model')))
  const port=fs.readFileSync(path.join(directory,'desktop-data','DevToolsActivePort'),'utf8').split('\n')[0].trim()
  const browser=await chromium.connectOverCDP('http://127.0.0.1:'+port)
  try{
    const page=browser.contexts()[0].pages()[0]
    page.setDefaultTimeout(10000)
    function steps(records,probe){
      return records.filter(r=>r.runCode&&r.probe===probe&&r.innerTools?.length).map(r=>r.innerTools)
    }
    async function open(module){
      await page.getByRole('button',{name:module,exact:true}).first().click()
      if(!await page.locator('.yt-project').count()){
        await chooseFolder(page,directory,path.join(directory,'qa-projects',module))
      }
      const main=page.locator('.yt-main').last()
      await main.locator('[contenteditable=true]').first().waitFor()
      return main
    }
    const modelName=id=>id?'QA '+id:'跟随对话模型'
    const item=(name)=>page.getByRole('menuitem',{name,exact:true})
    const choice=(name)=>page.getByRole('menuitemradio',{name,exact:true})
    const trigger=main=>main.locator('[data-slot="conversation.input.model"] button').first()
    async function closed(){
      await page.waitForFunction(()=>document.querySelector('.yt-main [data-slot="conversation.input.model"] button')?.getAttribute('aria-expanded')==='false')
    }
    async function menu(main,label){
      if(await trigger(main).getAttribute('aria-expanded')!=='true')await trigger(main).click()
      await item(label).waitFor()
    }
    async function selectModel(main,label,expected,next){
      await menu(main,label)
      assert.ok((await item(label).innerText()).includes(modelName(expected)))
      await item(label).click()
      const before=choice(modelName(expected))
      assert.equal(await before.getAttribute('aria-checked'),'true')
      if(next===undefined){
        await page.keyboard.press('Escape')
        await item(label).waitFor()
      }else{
        if(next==='plain'){
          const search=page.getByRole('searchbox',{name:'搜索模型'})
          await search.fill('QA-unavailable')
          assert.equal(await choice('QA plain').count(),0)
          await search.fill('QA plain')
          await page.screenshot({path:path.join(directory,'translate-search.png')})
        }
        await choice(modelName(next)).click()
        await closed()
      }
    }
    async function effort(main,label,value,alreadySelected=false){
      const rowLabel=label==='翻译模型'?'翻译推理等级':'审校推理等级'
      await menu(main,label)
      await item(rowLabel).click()
      const option=choice(new RegExp('^'+value+'$','i'))
      if(alreadySelected){
        assert.equal(await option.getAttribute('aria-checked'),'true')
        await page.keyboard.press('Escape')
        await item(rowLabel).waitFor()
      }else{
        await page.screenshot({path:path.join(directory,(label==='翻译模型'?'translate':'review')+'-efforts.png')})
        await option.click()
        await closed()
      }
    }
    async function captureMenu(main,label,name){
      await menu(main,label)
      const host=page.getByRole('menuitem',{name:/^模型\s/}).first()
      const rect=async element=>element.evaluate(el=>{const r=el.getBoundingClientRect();const s=getComputedStyle(el);return {width:r.width,height:r.height,left:r.left,font:s.fontSize}})
      const a=await rect(host),b=await rect(item(label))
      for(const key of ['height','left','width'])assert.ok(Math.abs(a[key]-b[key])<=1,`${key}: ${JSON.stringify({native:a,plugin:b})}`)
      assert.equal(a.font,b.font)
      await page.screenshot({path:path.join(directory,name+'.png')})
      await host.locator('xpath=ancestor::*[@role="menu"][1]').screenshot({path:path.join(directory,name+'-menu.png')})
      await main.locator('[contenteditable=true]').first().click()
    }
    async function send(main,text,reply){
      const done=main.getByText(reply,{exact:true})
      const count=await done.count()
      await main.locator('[contenteditable=true]').first().fill(text)
      await main.getByRole('button',{name:'发送消息',exact:true}).click()
      await done.nth(count).waitFor({timeout:45000})
    }
    const translation=await open('AI 翻译')
    if(process.argv[3]==='large-workbook'){
      const folder=path.join(directory,'qa-projects','AI 翻译')
      const history=path.join(directory,'requests.jsonl')
      const events=()=>fs.existsSync(history)?fs.readFileSync(history,'utf8').trim().split(/\r?\n/).filter(Boolean).map(JSON.parse):[]
      const before=events().length, files=new Set(fs.readdirSync(folder)), started=Date.now()
      await page.locator('input[type=file]').first().setInputFiles(path.join(folder,'workload.xlsx'))
      await translation.locator('[contenteditable=true]').first().fill('QA_FAST_WORKBOOK 翻译英语并导出')
      await translation.getByRole('button',{name:'发送消息',exact:true}).click()
      let completed
      for(let i=0;i<480&&!completed;i++){
        completed=fs.readdirSync(folder).find(f=>!files.has(f)&&f.startsWith('workload_已翻译_'))
        if(!completed)await page.waitForTimeout(250)
      }
      assert(completed,'大表未完成')
      const elapsed=Date.now()-started
      const calls=events().slice(before), batches=calls.filter(r=>r.translationRows)
      assert.equal(batches.reduce((sum,r)=>sum+r.translationRows,0),12000)
      assert.deepEqual(steps(calls,'QA_FAST_WORKBOOK'),[['yeehe_read_table','yeehe_translation_file']])
      console.log(JSON.stringify({elapsedMs:elapsed,modelBatches:batches.length,coordinatorCalls:calls.filter(r=>r.runCode).length,output:completed}))
      return
    }
    if(process.argv[3]==='fast-workbook'){
      const name=process.argv[4]||'route.xlsx'
      const expected=Number(process.argv[5]||1)
      const source=path.join(directory,'qa-projects','AI 翻译',name)
      assert(fs.existsSync(source))
      await page.locator('input[type=file]').first().setInputFiles(source)
      for(const model of ['chat','translator']){
        if(model==='translator')await selectModel(translation,'翻译模型','','translator')
        const requests=()=>fs.readFileSync(path.join(directory,'requests.jsonl'),'utf8').trim().split(/\r?\n/).filter(Boolean).map(JSON.parse)
        const before=fs.existsSync(path.join(directory,'requests.jsonl'))?requests().length:0
        await send(translation,'QA_FAST_WORKBOOK 翻译英语并导出','QA workbook complete')
        const calls=requests().slice(before)
        const models=calls.filter(r=>r.translationRows)
        const receipt=calls.findLast(r=>r.toolResult.includes("written"))
        assert(receipt?.toolResult.includes('written: '+expected),JSON.stringify(receipt?.toolResult))
        assert.equal(models.reduce((n,r)=>n+r.translationRows,0),expected)
        assert(models.every(r=>r.model===model))
        assert.deepEqual(steps(calls,'QA_FAST_WORKBOOK'),[['yeehe_read_table','yeehe_translation_file']])
        console.log(JSON.stringify({model,batchSizes:models.map(r=>r.translationRows),completion:receipt.toolResult}))
      }
      return
    }
    if(process.argv[3]==='review-background'){
      const review=await open('AI 审校')
      await selectModel(review,'审校模型','','reviewer')
      fs.writeFileSync(path.join(directory,'delay-review'),'')
      const requests=()=>fs.readFileSync(path.join(directory,'requests.jsonl'),'utf8').trim().split(/\r?\n/).filter(Boolean).map(JSON.parse)
      const offset=fs.existsSync(path.join(directory,'requests.jsonl'))?requests().length:0, started=Date.now()
      const completed=review.getByText('QA background complete',{exact:true}), previous=await completed.count()
      await send(review,'QA_REVIEW_BACKGROUND 审校 review-large.xlsx 并导出','QA background started')
      await completed.nth(previous).waitFor({timeout:45000})
      const calls=requests().slice(offset), batches=calls.filter(r=>r.model==='reviewer')
      assert.equal(new Set(batches.flatMap(r=>r.reviewSources)).size,79)
      assert.equal(batches.flatMap(r=>r.reviewIds).length,79)
      assert(batches.length>1)
      const coordinator=calls.filter(r=>r.model==='chat'&&r.runCode)
      assert.equal(coordinator.length,3)
      assert.deepEqual(steps(calls,'QA_REVIEW_BACKGROUND'),[['yeehe_read_table','yeehe_review_prepare','yeehe_review_start']])
      console.log(JSON.stringify({elapsedMs:Date.now()-started,batches:batches.map(r=>r.reviewIds.length),coordinatorRequests:coordinator.length}))
      return
    }
    if(process.argv[3]==='review-restart'){
      const review=await open('AI 审校')
      await selectModel(review,'审校模型','','reviewer')
      fs.writeFileSync(path.join(directory,'delay-review'),'')
      await review.locator('[contenteditable=true]').first().fill('QA_REVIEW 审校文件')
      await review.getByRole('button',{name:'发送消息',exact:true}).click()
      for(let i=0;i<100&&!fs.existsSync(path.join(directory,'review-entered'));i++)await page.waitForTimeout(200)
      assert(fs.existsSync(path.join(directory,'review-entered')))
      await review.getByRole('button',{name:/停止|中止/}).last().click()
      await selectModel(review,'审校模型','reviewer','')
      await send(review,'QA_REVIEW_FOLLOW 只用对话模型重新审校','QA complete')
      const requests=fs.readFileSync(path.join(directory,'requests.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse)
      assert.equal(requests.filter(r=>r.model==='reviewer').length,1)
      const batches=requests.filter(r=>r.model==='chat'&&r.reviewIds.length)
      assert.equal(new Set(batches.flatMap(r=>r.reviewSources)).size,79)
      assert(requests.some(r=>r.toolResult.includes('outputFile')&&r.toolResult.includes('processed: 79')))
      console.log('Follow mode covered 79 unique sources in '+batches.length+' direct chat-model batches, with zero further specialist requests; returned counts and Excel in the same tool call.')
      return
    }
    if(process.argv[3]==='plugin-repair'){
      await send(translation,'QA_PLUGIN_REPAIR_CHECK','QA repair checkout OK')
      const calls=fs.readFileSync(path.join(directory,'requests.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse)
      assert.deepEqual(steps(calls,'QA_PLUGIN_REPAIR_CHECK').slice(-2),[['skill'],['yeehe_plugin_repair']])
      const repairs=path.join(directory,'qa-projects','AI 翻译','.yeehe-plugin-repairs','review')
      assert(fs.readdirSync(repairs).some(ticket=>fs.existsSync(path.join(repairs,ticket,'operations.py'))))
      console.log('Desktop agent created a review-plugin repair checkout in its own workspace.')
      return
    }
    if(process.argv[3]==='file-preview'){
      const output=path.resolve(process.argv[4])
      fs.mkdirSync(output,{recursive:true})
      await send(translation,'QA_PRESENT 交付工作簿','QA complete')
      const card=translation.locator('[data-presented-file]').first()
      const surface=page.locator('[data-sidebar-right-session]:not([data-sidebar-right-panel]):not([hidden])')
      await card.getByRole('button',{name:/在侧边栏预览/}).click()
      await surface.locator('[data-excel-preview]').waitFor()
      const translationId=await surface.getAttribute('data-sidebar-right-session')
      await page.screenshot({path:path.join(output,'excel-sidebar.png')})
      await open('AI 审校')
      assert.notEqual(await surface.getAttribute('data-sidebar-right-session'),translationId)
      assert.equal(await surface.locator('[data-excel-preview]:visible').count(),0)
      await open('AI 翻译')
      await surface.locator('[data-excel-preview]').waitFor()
      await card.getByRole('button',{name:/在侧边栏预览/}).click({button:'right'})
      await page.getByText('在浮窗中打开',{exact:true}).last().click()
      await surface.locator('[data-dockkit-float] [data-excel-preview]').waitFor()
      await page.screenshot({path:path.join(output,'excel-float.png')})
      for(let switchCount=0;switchCount<5;switchCount++){
        await open('AI 审校')
        await open('AI 翻译')
        await surface.locator('[data-dockkit-float] [data-excel-preview]').waitFor()
        assert.equal(await page.locator('[data-slot-error="rightbar"]').count(),0)
      }
      console.log('Opened the delivered Excel in the sidebar and float; review and translation retained separate previews.')
      return
    }
    if(process.argv[3]==='language-scope'){
      async function selectTarget(main, previous, custom){
        const trigger=main.getByRole('button',{name:'目标语言',exact:true})
        await trigger.click()
        const dialog=page.getByRole('dialog',{name:'选择目标语言'})
        if(previous)await dialog.getByRole('checkbox',{name:previous,exact:true}).click()
        else await dialog.getByRole('checkbox',{name:'英语',exact:true}).check()
        await dialog.getByRole('searchbox').fill(custom)
        await dialog.getByRole('button',{name:'添加并使用“'+custom+'”'}).click()
        await page.keyboard.press('Escape')
        await dialog.waitFor({state:'hidden'})
        await send(main,'QA_SCOPE_PROBE','模型收到英语与'+custom)
      }
      for(const module of ['AI 翻译','AI 审校']){
        const main=await open(module)
        await selectTarget(main,null,'QA目标甲')
        await selectTarget(main,'QA目标甲','QA目标乙')
      }
      console.log('Native composer language selections reached the first HTTP model request in both projects and changed on the next turn.')
      return
    }
    if(process.argv[3]==='surface'){
      const output=path.resolve(process.argv[4])
      fs.mkdirSync(output,{recursive:true})
      for(const [module,label,model,short] of [['AI 翻译','翻译','translator','translate'],['AI 审校','审校','reviewer','review']]){
        const main=await open(module)
        await selectModel(main,label+'模型','',model)
        for(const theme of ['dark','light']){
          await page.emulateMedia({colorScheme:theme})
          await page.evaluate(dark=>document.body.toggleAttribute('data-ds-dark-theme',dark),theme==='dark')
          for(const kind of ['模型','推理等级']){
            await menu(main,label+kind)
            await item(label+kind).click()
            const panel=page.locator('[role=menu]:has(> .ye-model-pane)')
            const color=await panel.evaluate(el=>getComputedStyle(el).backgroundColor)
            assert.match(color,/^rgb\(\d+, \d+, \d+\)$/,'Menu must be opaque: '+color)
            assert.equal(Number(color.match(/\d+/)[0])<128,theme==='dark',color)
            await page.screenshot({path:path.join(output,short+'-'+theme+'-'+(kind==='模型'?'model':'effort')+'.png')})
            await item('返回').click()
            await item(label+kind).waitFor()
          }
          await main.locator('[contenteditable=true]').first().click()
        }
      }
      console.log('Verified eight opaque desktop menus in translation and review.')
      return
    }
    if(process.argv[3]==='restore'){
      await selectModel(translation,'翻译模型','translator')
      await effort(translation,'翻译模型','high',true)
      await captureMenu(translation,'翻译模型','translate-restored')
      const review=await open('AI 审校')
      await selectModel(review,'审校模型','reviewer')
      await effort(review,'审校模型','low',true)
      await captureMenu(review,'审校模型','review-restored')
      await open('AI 翻译')
      await effort(translation,'翻译模型','模型默认')
      await effort(translation,'翻译模型','模型默认',true)
      await translation.locator('[contenteditable=true]').first().click()
      await send(translation,'QA_TRIAL 切回默认后试译','QA complete')
      const requests=fs.readFileSync(path.join(directory,'requests.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse)
      assert.equal(requests.filter(r=>r.model==='translator').at(-1)?.reasoning_effort,null)
      await selectModel(translation,'翻译模型','translator','')
      console.log('Restored independent models/efforts after restart and verified clearing an explicit effort at the HTTP endpoint.')
      return
    }
    await menu(translation,'翻译模型')
    const chatEffort=page.getByRole('menuitem',{name:/^推理等级/}).first()
    await chatEffort.click()
    await choice(/^low$/i).click()
    await closed()
    await captureMenu(translation,'翻译模型','translate-follow')
    await selectModel(translation,'翻译模型','','plain')
    await menu(translation,'翻译模型')
    assert.equal(await item('翻译推理等级').count(),0)
    await selectModel(translation,'翻译模型','plain','translator')
    await effort(translation,'翻译模型','模型默认',true)
    await translation.locator('[contenteditable=true]').first().click()
    await page.locator('input[type=file]').first().setInputFiles(path.join(directory,'qa-projects','AI 翻译','route.xlsx'))
    await send(translation,'QA_TRIAL 按模型默认强度先试译','QA complete')
    await effort(translation,'翻译模型','high')
    await captureMenu(translation,'翻译模型','translate-translator')
    await send(translation,'QA_TRANSLATE 翻译第一条并导出','QA complete')
    await send(translation,'QA_BYPASS 测试绕过专用译文写回','QA rejected unapproved translation')
    await send(translation,'QA_TRIAL 先试译','QA complete')
    await send(translation,'QA_EXPORT_LAST 沿用刚才的试译并导出','QA complete')
    await page.screenshot({path:path.join(directory,'translate-result.png')})
    const review=await open('AI 审校')
    await selectModel(review,'审校模型','','reviewer')
    await effort(review,'审校模型','low')
    await captureMenu(review,'审校模型','review-reviewer')
    await send(review,'QA_REVIEW 检查 review.xlsx 并导出','QA complete')
    await page.getByText('Open 和 Close 方向相反',{exact:true}).first().waitFor()
    await page.screenshot({path:path.join(directory,'review-result.png')})
    await open('AI 翻译')
    await effort(translation,'翻译模型','high',true)
    await selectModel(translation,'翻译模型','translator','')
    await menu(translation,'翻译模型')
    assert.equal(await item('翻译推理等级').count(),0)
    await translation.locator('[contenteditable=true]').first().click()
    await send(translation,'QA_FOLLOW 使用对话模型翻译并导出','QA complete')
    await open('AI 审校')
    await selectModel(review,'审校模型','reviewer')
    await effort(review,'审校模型','low',true)
    await review.locator('[contenteditable=true]').first().click()
    await open('AI 翻译')
    await selectModel(translation,'翻译模型','','translator')
    await effort(translation,'翻译模型','high')
    const requests=fs.readFileSync(path.join(directory,'requests.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse)
    const translatorRequests=requests.filter(r=>r.model==='translator')
    assert.equal(translatorRequests.length,3)
    assert.equal(requests.filter(r=>r.model==='reviewer').length,1)
    assert.deepEqual(steps(requests,'QA_TRANSLATE'),[['yeehe_read_table','yeehe_translation_file']])
    assert.deepEqual(steps(requests,'QA_REVIEW'),[['yeehe_read_table','yeehe_review_prepare','yeehe_review_start']])
    assert.deepEqual(steps(requests,'QA_TRIAL'),Array.from({length:2},()=>[['skill'],['yeehe_read_table','yeehe_translation_batch']]).flat())
    for(const marker of ['QA_EXPORT_LAST','QA_BYPASS','QA_FOLLOW']){
      assert.deepEqual(steps(requests,marker),[['skill'],['yeehe_read_table','yeehe_translation_export']])
    }
    assert.equal(translatorRequests[0].reasoning_effort,null)
    assert(translatorRequests.slice(1).every(r=>r.reasoning_effort==='high'))
    assert(requests.filter(r=>r.model==='reviewer').every(r=>r.reasoning_effort==='low'))
    assert(requests.some(r=>r.model==='chat'&&r.reasoning_effort==='low'))
    console.log('Native model menus, independent selections, specialist Excel write-back, coordinator rejection, cross-turn export, follow mode, review report and export passed.')
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e.stack);process.exitCode=1})
