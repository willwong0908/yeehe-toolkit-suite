// Drive the actual Windows folder picker, restricted to the test Electron PID.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const {execFile} = require('node:child_process')
const {promisify} = require('node:util')

async function chooseFolder(page, profile, directory, button = page.locator('.yt-railhead button').first()) {
  if (directory !== null) {
    const base = fs.realpathSync(profile)
    const relative = path.relative(base, path.resolve(directory))
    assert(relative && !relative.startsWith('..') && !path.isAbsolute(relative))
    fs.mkdirSync(directory, {recursive:true})
  }
  const host=await page.context().browser().newBrowserCDPSession()
  let pid
  try {
    const {processInfo}=await host.send('SystemInfo.getProcessInfo')
    pid=processInfo.find(p=>p.type==='browser').id
  } finally {
    await host.detach()
  }
  const open=button.click()
  const answer=promisify(execFile)('python',['-X','utf8',path.join(__dirname,'project-picker.qa.py'),String(pid),directory||''],{timeout:18000})
  await Promise.all([open,answer])
}

module.exports = {chooseFolder}
