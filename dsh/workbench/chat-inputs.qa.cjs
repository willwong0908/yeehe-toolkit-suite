// Run against execution.qa.py's isolated desktop. The workbook must be external.
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const {chooseFolder} = require('./project-picker.qa.cjs')

async function main() {
  const profile = fs.realpathSync(process.argv[2])
  assert(fs.existsSync(path.join(profile,'.qa-dual-model')))
  const file = fs.realpathSync(process.argv[3])
  const port = fs.readFileSync(path.join(profile,'desktop-data','DevToolsActivePort'),'utf8').split('\n')[0].trim()
  const browser = await chromium.connectOverCDP('http://127.0.0.1:'+port)
  try {
    const page=browser.contexts()[0].pages()[0]
    page.setDefaultTimeout(20000)
    for (const [module,probe] of [['AI 审校','QA_ATTACHMENT_REVIEW'],['文件预处理','QA_ATTACHMENT_PREPROCESS']]) {
      const events=path.join(profile,'requests.jsonl')
      const requests=()=>fs.existsSync(events)?fs.readFileSync(events,'utf8').trim().split(/\r?\n/).filter(Boolean).map(JSON.parse):[]
      const previous=requests().length
      await page.getByRole('button',{name:module,exact:true}).first().click()
      const project=path.join(profile,'qa-projects',module)
      assert(!fs.existsSync(path.join(project,path.basename(file))))
      if (!await page.locator('.yt-project').count()) await chooseFolder(page,profile,project)
      const surface=page.locator('.yt-main').last()
      await surface.locator('[contenteditable=true]').first().waitFor()
      await page.locator('input[type=file]').first().setInputFiles(file)
      await surface.locator('[contenteditable=true]').first().fill(probe)
      await surface.getByRole('button',{name:'发送消息',exact:true}).click()
      if(module==='文件预处理') {
        const option=page.getByText('按此范围提取',{exact:true}).last()
        await option.click()
        const submit=page.getByRole('button',{name:/提交|确认选择|发送回答/}).last()
        if(await submit.isVisible())await submit.click()
      }
      const reply=surface.getByText(new RegExp('^'+probe+' .*(finished|background|running)')).last()
      await reply.waitFor({timeout:90000})
      const answer=await reply.innerText()
      const steps=requests().slice(previous).filter(r=>r.probe===probe&&r.runCode&&r.innerTools?.length)
      assert.deepEqual(steps.map(r=>r.innerTools),[module==='AI 审校'
        ? ['yeehe_read_table','yeehe_review_prepare','yeehe_review_start']
        : ['yeehe_read_table','yeehe_preprocess_classic_start']])
      if(module==='AI 审校') {
        assert.match(answer,/finished/)
        assert.match(answer,/processed.*[1-9]/)
        assert(fs.readdirSync(project,{recursive:true}).some(f=>path.basename(f).startsWith('review_result_')))
      }
      console.log(module,answer)
      await page.screenshot({path:path.join(profile,probe+'.png')})
      assert(!fs.existsSync(path.join(project,path.basename(file))))
    }
    const output=path.join(profile,'qa-projects','文件预处理','译禾输出')
    await (async()=>{for(let i=0;i<180;i++){
      if(fs.existsSync(output)&&fs.readdirSync(output,{recursive:true}).some(f=>f.endsWith('.xlsx')))return
      await page.waitForTimeout(500)
    }throw Error('批处理未导出')})()
    const surface=page.locator('.yt-main').last()
    await surface.locator('[contenteditable=true]').first().fill('QA_ATTACHMENT_TRIGGER')
    await surface.getByRole('button',{name:'发送消息',exact:true}).click()
    await surface.getByText('QA incident observed',{exact:true}).waitFor()
    console.log('DSH delivered the failed inner tool call to the coordinator.')
  } finally {await browser.close()}
}
main().catch(error=>{console.error(error);process.exitCode=1})
