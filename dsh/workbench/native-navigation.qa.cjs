// Add --include-translation when testing a regular (non-demo) desktop profile.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {chromium} = require('playwright')
const {chooseFolder} = require('./project-picker.qa.cjs')

async function verify(){
  const directory=fs.realpathSync(process.argv[2])
  assert.equal(path.dirname(directory).toLowerCase(),fs.realpathSync(os.tmpdir()).toLowerCase())
  assert.match(path.basename(directory),/^yeehe-(translation-demo|native-final|plugin-audit)-/)
  const port=fs.readFileSync(path.join(directory,'desktop-data','DevToolsActivePort'),'utf8').split('\n')[0].trim()
  const browser=await chromium.connectOverCDP('http://127.0.0.1:'+port)
  try{
    const page=browser.contexts()[0].pages()[0]
    const editor=page.locator('.yt-main [contenteditable=true]').first()
    const panels=['AI 审校','文件预处理']
    if(process.argv.includes('--include-translation'))panels.push('AI 翻译')
    for(const panel of panels){
      await page.getByText(panel,{exact:true}).first().click()
      if(!await page.locator('.yt-project').count()){
        await chooseFolder(page,directory,path.join(directory,'qa-projects',panel))
      }
      await editor.waitFor()
      await editor.fill(panel+'草稿')
    }
    const frames=await page.evaluate(async names=>{
      const frames=[]
      for(let i=0;i<24;i++){
        const wanted=names[i%names.length]
        const button=[...document.querySelectorAll('button')].find(b=>b.textContent.trim()===wanted)
        button.click()
        for(let j=0;j<6;j++){
          await new Promise(requestAnimationFrame)
          frames.push({wanted,projectRail:document.querySelector('.yt-projects')?.getAttribute('aria-label'),
            draft:document.querySelector('.yt-main [contenteditable=true]')?.innerText.trim(),
            width:document.querySelector('.yt-projects')?.getBoundingClientRect().width,
            legacy:!!document.querySelector('.yw-chatbar')})
        }
      }
      return frames
    },panels)
    for(const f of frames){
      assert.equal(f.projectRail,f.wanted+'项目',JSON.stringify(f))
      assert.equal(f.draft,f.wanted+'草稿')
      assert.equal(f.legacy,false)
      assert.ok(f.width>0)
    }
    assert.equal(new Set(frames.map(f=>f.width)).size,1)
    console.log('24 switches / '+frames.length+' frames passed with independent native drafts')
  }finally{await browser.close()}
}
verify().catch(e=>{console.error(e.message);process.exitCode=1})
