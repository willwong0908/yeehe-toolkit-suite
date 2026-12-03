// Invoked by library-footer.qa.py against its disposable native desktop.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {chromium} = require('playwright')
const {chooseFolder} = require('./project-picker.qa.cjs')

async function main() {
  const profile = fs.realpathSync(process.argv[2])
  assert.equal(path.dirname(profile).toLowerCase(), fs.realpathSync(os.tmpdir()).toLowerCase())
  assert.match(path.basename(profile), /^yeehe-library-footer-/)
  const output = path.resolve(process.argv[3])
  const port = fs.readFileSync(path.join(profile,'desktop-data','DevToolsActivePort'),'utf8').split('\n')[0].trim()
  const browser = await chromium.connectOverCDP('http://127.0.0.1:'+port)
  const page = browser.contexts()[0].pages()[0]
  const results = []
  page.setDefaultTimeout(15000)
  const button = (scope,name) => scope.getByRole('button',{name,exact:true})
  async function openModule(module) {
    await page.setViewportSize({width:1280,height:820})
    await button(page,module).first().click()
    await page.locator('.yt-railhead').first().waitFor()
    if (!(await page.locator('.yt-project').count())) {
      await chooseFolder(page,profile,path.join(profile,'qa-projects',module))
    }
    await page.locator('.yt-main [contenteditable=true]').first().waitFor()
  }
  async function controls(dialog) {
    const values = {}
    for (const name of ['取消','应用']) {
      const value = await button(dialog,name).evaluate(el=>{
        const rect=el.getBoundingClientRect()
        const x=rect.left+rect.width/2,y=rect.top+rect.height/2
        const hit=document.elementFromPoint(x,y)
        return {top:rect.top,bottom:rect.bottom,
          visible:rect.left>=0&&rect.top>=0&&rect.right<=innerWidth&&rect.bottom<=innerHeight&&el.contains(hit)}
      })
      assert(value.visible,name+' is obscured '+JSON.stringify(value))
      values[name]=value.top
    }
    return values
  }
  async function test(module,kind,theme,size) {
    await openModule(module)
    await page.emulateMedia({colorScheme:theme})
    const label = kind==='tm'?'记忆库':'术语库'
    const name = n=>'QA '+kind.toUpperCase()+' '+String(n).padStart(3,'0')
    const trigger = page.locator('.yt-main').getByRole('button',{name:new RegExp('^'+label+'(?:$|\\s|·)')}).first()
    const dialog = page.locator('dialog:modal')
    const query = dialog.getByRole('searchbox')
    const checkbox = n=>dialog.getByRole('checkbox',{name:new RegExp(name(n))})
    await trigger.click()
    await checkbox(1).waitFor({state:'attached'})
    await page.setViewportSize(size)
    const start=await controls(dialog)
    if(module==='AI 审校'){
      const account=dialog.locator('details summary')
      await account.click()
      await controls(dialog)
      await account.click()
      const source=dialog.getByLabel('资源来源')
      await source.selectOption('file')
      await controls(dialog)
      await source.selectOption('memoq')
      await checkbox(1).waitFor({state:'attached'})
    }
    const scroller=await checkbox(1).evaluateHandle(el=>{
      for(let current=el.parentElement;current;current=current.parentElement) {
        if(current.scrollHeight>current.clientHeight+2&&['auto','scroll'].includes(getComputedStyle(current).overflowY))return current
      }
    })
    const scroll=async end=>scroller.evaluate(async(el,end)=>{
      if(!el)throw Error('There is no scrollable list')
      el.scrollTop=end?el.scrollHeight:0
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
      return el.scrollTop
    },end)
    assert(await scroll(true)>0)
    for(const n of ['应用','取消'])assert(Math.abs((await controls(dialog))[n]-start[n])<1,n+' moved while scrolling')
    assert.equal(await dialog.evaluate(el=>el.scrollTop),0,'the entire dialog scrolled')
    assert(await query.evaluate(el=>{const r=el.getBoundingClientRect();return el===document.elementFromPoint(r.x+8,r.y+r.height/2)}),'search is obscured')
    await button(dialog,'显示更多').click()
    await checkbox(100).waitFor({state:'attached'})
    await controls(dialog)
    await scroll(false)
    await query.fill('No such library')
    assert.equal(await dialog.getByRole('checkbox').count(),0)
    await controls(dialog)
    await query.fill(name(125))
    await checkbox(125).check()
    await query.fill(name(2))
    await checkbox(2).check()
    await query.fill('')
    await scroll(true)
    const stem=({ 'AI 翻译':'translation','AI 审校':'review','文件预处理':'preprocess' })[module]+'-'+kind+'-'+size.height
    await controls(dialog)
    await dialog.screenshot({path:path.join(output,stem+'.png')})
    await button(dialog,'应用').click()
    await dialog.waitFor({state:'hidden'})
    await page.setViewportSize({width:1280,height:820})
    await trigger.click()
    await query.fill(name(2))
    await checkbox(2).waitFor({state:'attached'})
    assert(await checkbox(2).isChecked(),'multi-selection was not saved')
    await query.fill(name(125))
    await checkbox(125).waitFor({state:'attached'})
    assert(await checkbox(125).isChecked(),'applied item was not saved')
    await checkbox(125).uncheck()
    await page.setViewportSize(size)
    await controls(dialog)
    await button(dialog,'取消').click()
    await dialog.waitFor({state:'hidden'})
    await page.setViewportSize({width:1280,height:820})
    await trigger.click()
    await query.fill(name(125))
    await checkbox(125).waitFor({state:'attached'})
    assert(await checkbox(125).isChecked(),'cancel modified the saved selection')
    await button(dialog,'取消').click()
    results.push({module,kind,theme,viewport:size,buttonsAtY:start,selectedAfterApply:[2,125],cancelDiscarded:true})
    console.log(stem+' OK')
  }
  try {
    const small={width:640,height:692},short={width:800,height:400}
    await test('AI 翻译','tm','dark',small)
    await test('AI 翻译','tb','light',short)
    await test('AI 审校','tm','dark',short)
    await test('AI 审校','tb','light',small)
    await test('文件预处理','tb','dark',small)
    fs.writeFileSync(path.join(output,'checks.json'),JSON.stringify(results,null,2))
  } catch (error) {
    await page.screenshot({path:path.join(output,'debug.png')}).catch(()=>{})
    throw error
  } finally {
    const cdp=await browser.newBrowserCDPSession()
    await cdp.send('Browser.close').catch(()=>{})
    await browser.close()
  }
}
main().catch(err=>{console.error(err);process.exitCode=1})
