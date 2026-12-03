// Run against a disposable desktop. Pass --preview to check the translation demo entry.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { chromium } = require('playwright')

async function verify() {
  const profile = fs.realpathSync(process.argv[2])
  assert.equal(path.dirname(profile).toLowerCase(), fs.realpathSync(os.tmpdir()).toLowerCase())
  assert.match(path.basename(profile), /^yeehe-(translation-demo|plugin-audit)-/)
  const preview = process.argv.includes('--preview')
  const output = path.resolve(process.argv[3])
  fs.mkdirSync(output, {recursive:true})
  const port = fs.readFileSync(path.join(profile,'desktop-data','DevToolsActivePort'),'utf8').split('\n')[0].trim()
  const browser = await chromium.connectOverCDP('http://127.0.0.1:'+port)
  try {
    const page = browser.contexts()[0].pages()[0]
    if (preview) await page.emulateMedia({colorScheme:'dark'})
    const button = name => page.getByRole('button',{name,exact:true})
    const results = []
    page.setDefaultTimeout(15000)
    await button('AI 翻译').first().click()
    const trigger = button('风格指南')
    const reader = page.locator('[data-guide-reader]')
    async function openGuide() {
      await trigger.click()
      await reader.waitFor()
      assert.equal(await trigger.getAttribute('aria-expanded'),'true')
    }
    async function closed() {
      await reader.waitFor({state:'detached'})
      assert.equal(await trigger.getAttribute('aria-expanded'),'false')
    }
    await openGuide()
    await page.screenshot({path:path.join(output,(preview?'preview':'desktop')+'-guide.png')})
    await trigger.click()
    await closed()
    await openGuide()
    await button('收起风格指南').click({position:{x:22,y:14}})
    await closed()
    assert(await trigger.evaluate(el=>el===document.activeElement))
    await openGuide()
    await reader.getByText('收起',{exact:true}).click()
    await closed()
    await openGuide()
    await button('编辑风格指南').click()
    const editor = page.locator('[data-guide-editor]')
    const input = editor.getByRole('textbox')
    const original = await input.inputValue()
    const updated = original+'\nQA 单次验收'
    await input.fill(updated)
    await editor.getByRole('button',{name:'保存修改'}).click()
    await reader.getByText('QA 单次验收',{exact:false}).first().waitFor()
    assert.equal(await trigger.getAttribute('aria-expanded'),'true')
    await button('编辑风格指南').click()
    await input.fill(original)
    await editor.getByRole('button',{name:'保存修改'}).click()
    await editor.waitFor({state:'detached'})
    await button('收起风格指南').focus()
    await page.keyboard.press('Enter')
    await closed()
    results.push('风格指南从工具栏、标题、收起与键盘均可关闭；保存后保持展开')

    for (const module of preview?['AI 翻译']:['AI 翻译','AI 审校','文件预处理']) {
      await button(module).first().click()
      for (const role of module==='文件预处理'?['源语言']:['源语言','目标语言']) {
        const langButton = button(role)
        await langButton.click()
        const dialog = page.getByRole('dialog',{name:'选择'+role})
        const list = dialog.locator('.yp-language-list')
        await list.getByText('乌克兰语',{exact:true}).waitFor({state:'attached'})
        const labels = await list.locator('label').allTextContents()
        for (const name of ['简体中文','繁体中文','英语','日语','韩语','葡萄牙语（巴西）','葡萄牙语（葡萄牙）'])
          assert(labels.includes(name))
        assert(labels.length>=31)
        if (module==='AI 翻译' && role==='源语言') {
          await page.screenshot({path:path.join(output,(preview?'preview':'desktop')+'-languages.png')})
          if (preview) await dialog.screenshot({path:path.join(output,'common-languages.png')})
        }
        const search = dialog.getByRole('searchbox')
        await search.fill('葡萄牙')
        assert.equal(await list.locator('label').count(),3)
        const langOption = name => list.getByRole(module==='文件预处理'?'radio':'checkbox',{name,exact:true})
        if (module==='文件预处理') await langOption('葡萄牙语（巴西）').click()
        else await langOption('葡萄牙语（巴西）').check()
        if (module!=='文件预处理') {
          await langOption('葡萄牙语（葡萄牙）').check()
          await search.fill('QA 项目语种')
          if (!await langOption('QA 项目语种').count()) {
            await dialog.getByRole('button',{name:'添加并使用“QA 项目语种”'}).click()
          } else {
            await langOption('QA 项目语种').check()
          }
          await page.keyboard.press('Escape')
          await dialog.waitFor({state:'hidden'})
          await langButton.click()
          for (const name of ['葡萄牙语（巴西）','葡萄牙语（葡萄牙）','QA 项目语种']) {
            assert(await langOption(name).isChecked(),module+' '+role+' '+name)
          }
          await langOption('自动检测').check()
          await page.keyboard.press('Escape')
        } else {
          await dialog.waitFor({state:'hidden'})
          await langButton.click()
          await list.getByText('自动检测',{exact:true}).click()
        }
        await dialog.waitFor({state:'hidden'})
        results.push(module+' · '+role+' 已列出 '+labels.length+' 个选项，并可搜索选择')
      }
    }
    const record = JSON.stringify(results,null,2)
    fs.writeFileSync(path.join(output,(preview?'preview':'desktop')+'-controls.json'),record)
    console.log(record)
  } finally {
    if (process.argv.includes('--close')) {
      const session = await browser.newBrowserCDPSession()
      await session.send('Browser.close').catch(()=>{})
    }
    await browser.close()
  }
}
verify().catch(err=>{console.error(err);process.exitCode=1})
