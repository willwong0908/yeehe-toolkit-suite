import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {fileURLToPath} from 'node:url'

// One sequential reader per workbook; the model can translate a previous
// batch while memoQ looks up the next one. Standalone queries use the CLI.
export function workbookResources(signal) {
  let child, closed = false
  const pending = []
  function fail(error) {
    closed = true
    for (const item of pending.splice(0)) item.reject(error)
    child?.kill()
  }
  function start() {
    signal.throwIfAborted()
    child = spawn(process.env.YEEHE_PYTHON || 'python', [
      '-X','utf8',fileURLToPath(new URL('./memoq_resources.py', import.meta.url)), '--workbook',
    ], {windowsHide:true, stdio:['pipe','pipe','pipe'], signal})
    let diagnostic = ''
    child.stderr.setEncoding('utf8').on('data', text => { diagnostic = (diagnostic + text).slice(-1200) })
    child.once('error', fail)
    child.stdin.on('error', fail)
    child.once('close', () => fail(Error(diagnostic.trim() || 'memoQ 工作簿查询已结束')))
    createInterface({input:child.stdout}).on('line', line => {
      const item = pending.shift()
      if (!item) return
      try {
        const reply = JSON.parse(line)
        if (reply.error) throw Error(reply.error)
        item.resolve(reply.data)
      } catch (error) {
        item.reject(error)
      }
    })
  }
  return {
    query(payload) {
      signal.throwIfAborted()
      if (closed) throw Error('memoQ 工作簿查询已结束')
      if (!child) start()
      return new Promise((resolve,reject) => {
        pending.push({resolve,reject})
        child.stdin.write(JSON.stringify(payload) + '\n')
      })
    },
    close() {
      closed = true
      child?.stdin.end()
    },
  }
}
