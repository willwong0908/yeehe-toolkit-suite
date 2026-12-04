const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {chromium} = require('playwright')
const {chooseFolder} = require('./project-picker.qa.cjs')

async function run() {
  const profile = fs.realpathSync(process.argv[2])
  assert.equal(path.dirname(profile).toLowerCase(),fs.realpathSync(os.tmpdir()).toLowerCase())
  assert.match(path.basename(profile),/^yeehe-project-isolation-/)
  const out = path.resolve(process.argv[3])
  const port = fs.readFileSync(path.join(profile,'desktop-data','DevToolsActivePort'),'utf8').split('\n')[0].trim()
  const browser = await chromium.connectOverCDP('http://127.0.0.1:'+port)
  const page = browser.contexts()[0].pages()[0]
  page.setDefaultTimeout(11000)
  const button = (name,root=page) => root.getByRole('button',{name,exact:true}).first()
  const rail = page.locator('nav.yt-projects')
  const editor = page.locator('.yt-main [contenteditable=true]').first()
  const errors = []
  page.on('pageerror',error=>errors.push(error.message))
  const diagnostics=[]
  page.on('console',event=>{if(['error','warning'].includes(event.type()))diagnostics.push(event.text().slice(0,500))})
  async function section(label) {
    await button(label).click()
    await page.getByRole('navigation',{name:label==='飞书文件传输'?'群会话':label+'项目',exact:true}).waitFor()
  }
  async function draft(expected) {
    await page.waitForFunction(text => document.querySelector('.yt-main [contenteditable=true]')?.innerText.trim() === text,expected)
  }
  async function group(label) {
    await button(label,rail).click()
    await page.locator('.yt-main header strong').filter({hasText:label}).waitFor()
    await editor.waitFor()
  }
  async function project(parent, name='PT') {
    const folder = path.join(profile,'qa-projects',parent,name)
    fs.mkdirSync(folder,{recursive:true})
    fs.writeFileSync(path.join(folder,parent+'.tmx'),'<tmx/>')
    await chooseFolder(page,profile,folder)
    await editor.waitFor()
    await rail.locator('.yt-project[aria-current=page]').filter({hasText:name}).waitFor()
    await draft('')
    await editor.fill(parent+'独立草稿')
    return folder
  }
  async function expectRail(names) {
    assert.deepEqual((await rail.locator('.yt-project').allTextContents()).map(x=>x.trim()).sort(),names.sort())
    assert.equal(await rail.getByText('default-workspace',{exact:true}).count(),0)
    assert.equal(await rail.getByText(/群聊\s*·/).count(),0)
  }
  try {
    await section('飞书文件传输')
    await group('星港测试群')
    const plus=page.locator('.yt-main button[aria-haspopup=listbox]').first()
    const pick=name=>page.getByRole('option',{name:new RegExp(name)})
    const capture=async name=>{
      await page.mouse.move(12,12)
      await page.screenshot({path:path.join(out,'feishu-group-'+name+'.png')})
    }
    await page.emulateMedia({colorScheme:'dark'})
    await plus.click()
    await pick('QuerySheet').waitFor()
    const fileOption=pick('上传文件')
    assert.equal(await page.getByRole('option').count(),3)
    await fileOption.waitFor()
    await capture('menu')
    assert.equal(await page.getByRole('option').count(),3)
    assert.ok((await page.getByRole('listbox').boundingBox()).height<225)
    await page.keyboard.press('Escape')
    await plus.click()
    await pick('QuerySheet').click()
    await draft('帮我按 QuerySheet 模板新建一张翻译提问表。')
    await capture('querysheet')
    await plus.click()
    await pick('Buglist').click()
    await draft('帮我按 Buglist 模板新建一张本地化缺陷表。')
    await capture('buglist')
    await editor.fill('项目语言为法语')
    await plus.click()
    await pick('QuerySheet').click()
    assert.match(await editor.innerText(),/项目语言为法语[\s\S]+帮我按 QuerySheet/)
    await editor.fill('星港独立草稿')
    await group('灯会测试群')
    await draft('')
    const upload=path.join(profile,'星港交付清单.csv')
    fs.writeFileSync(upload,'文件,状态\nUI翻译,待交付')
    await plus.click()
    await fileOption.waitFor()
    const [chooser]=await Promise.all([page.waitForEvent('filechooser'),fileOption.click()])
    await chooser.setFiles(upload)
    await page.locator('.yt-main').getByText('星港交付清单.csv',{exact:false}).first().waitFor()
    await capture('upload')
    await editor.fill('灯会独立草稿')
    await group('星港测试群')
    await draft('星港独立草稿')

    await section('AI 翻译')
    await expectRail([])
    const translation = await project('翻译')
    await plus.click()
    await page.getByRole('option',{name:/文件.*file/i}).waitFor()
    assert.equal(await pick('QuerySheet').count(),0)
    assert.equal(await pick('Buglist').count(),0)
    await page.keyboard.press('Escape')
    await expectRail(['PT'])
    await chooseFolder(page,profile,null)
    await expectRail(['PT'])
    await draft('翻译独立草稿')
    await chooseFolder(page,profile,translation)
    await button('PT（2）',rail).waitFor()
    await expectRail(['PT','PT（2）'])
    await draft('')
    await editor.fill('第二个翻译项目独立草稿')
    await button('PT',rail).click()
    await draft('翻译独立草稿')

    await section('AI 审校')
    await expectRail([])
    await chooseFolder(page,profile,translation)
    await button('PT',rail).waitFor()
    await draft('')
    await editor.fill('审校独立草稿')
    await expectRail(['PT'])
    await button('记忆库',page.locator('.yt-main')).click()
    const tm = page.getByRole('dialog',{name:'记忆库',exact:true})
    await tm.getByLabel('资源来源').selectOption('file')
    await tm.getByRole('option',{name:'翻译.tmx',exact:true}).waitFor({state:'attached'})
    assert.deepEqual(await tm.locator('select[size] option').allTextContents(),['不使用','翻译.tmx'])
    await button('取消',tm).click()
    await section('文件预处理')
    await expectRail([])
    await project('预处理')
    await expectRail(['PT'])

    for (const [module,names,saved] of [['AI 翻译',['PT','PT（2）'],'翻译'],['AI 审校',['PT'],'审校'],['文件预处理',['PT'],'预处理']]) {
      await section(module)
      await expectRail(names)
      await draft(saved+'独立草稿')
    }
    await section('飞书文件传输')
    await group('灯会测试群')
    await draft('灯会独立草稿')
    await section('AI 翻译')
    await draft('翻译独立草稿')
    await button('PT（2）',rail).click()
    await draft('第二个翻译项目独立草稿')
    await button('PT',rail).click()
    await draft('翻译独立草稿')
    assert.equal(await page.getByText(/^群聊\s*·\s*(星港|灯会)测试群$/).count(),0,'Feishu workspaces leaked into the general sidebar')
    assert.equal(await page.getByText('PT',{exact:true}).evaluateAll(nodes=>nodes.filter(el=>!el.closest('.yt-shell')).length),0)
    await page.getByText('默认工作区',{exact:true}).first().waitFor()
    await page.screenshot({path:path.join(out,'translation-projects.png')})
    const attachmentName = '仅本次会话的附件.csv'
    const attachment = path.join(profile,attachmentName)
    fs.writeFileSync(attachment,'source,target\n模拟文本,Text\n')
    const cdp = await page.context().newCDPSession(page)
    const bounds = await editor.boundingBox()
    try {
      for (const type of ['dragEnter','dragOver','drop'])
        await cdp.send('Input.dispatchDragEvent',{type,x:bounds.x+10,y:bounds.y+10,
          data:{items:[],files:[attachment],dragOperationsMask:1}})
    } finally { await cdp.detach() }
    const chip = page.locator('.yt-main').getByText(attachmentName,{exact:false}).first()
    await chip.waitFor()
    await button('PT（2）',rail).click()
    await draft('第二个翻译项目独立草稿')
    assert.equal(await chip.count(),0,'Pending native attachment leaked into another translation session')
    await section('AI 审校')
    await draft('审校独立草稿')
    assert.equal(await chip.count(),0,'Pending native attachment leaked into review in the same physical folder')
    await section('AI 翻译')
    await button('PT',rail).click()
    await chip.waitFor()
    async function expectShortcuts(files) {
      assert.deepEqual(await page.evaluate(()=>globalThis.qaProjectShortcuts()), {
        'session.archive':'blocked', 'session.fork':'blocked', 'workspace.files':files
      })
    }
    for (const module of ['AI 翻译','AI 审校','文件预处理','飞书文件传输']) {
      await section(module)
      await editor.waitFor()
      await expectShortcuts('handled')
    }
    for (const module of ['Diff 对比','跨 Excel 检索与合并']) {
      await button(module).click()
      await page.getByRole('heading',{name:module,exact:true}).first().waitFor()
      await expectShortcuts('blocked')
    }
    assert.deepEqual(errors,[])
    console.log('Verified independent project rails/drafts, opt-in reuse across and within modules, same-name distinct folders, native file lookup and group visibility.')
  } catch(error) {
    console.error('UI:',(await page.locator('body').innerText()).slice(-2800),'errors',errors,'console',diagnostics.slice(-15))
    await page.screenshot({path:path.join(out,'last-state.png')})
    throw error
  } finally {
    await browser.close()
  }
}

run().catch(error=>{console.error(error.message);process.exitCode=1})
