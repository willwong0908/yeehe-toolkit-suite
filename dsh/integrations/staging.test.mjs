import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { stage, stagedFile, removeSessionFiles } from './staging.mjs'

test('intake preserves multiple blocks and isolates pending files by project', async () => {
  const previous = process.env.DSH_HOME
  const root = await mkdtemp(join(tmpdir(),'yeehe-intake-'))
  process.env.DSH_HOME = root
  try {
    const data = randomBytes(1024 * 1024 + 53)
    const { id, blockSize } = await stage('first','begin',{name:'待审校.xlsx',size:data.length})
    await assert.rejects(stagedFile('first',id))
    await assert.rejects(stage('first','chunk',{id,offset:1,content:'YQ=='}))
    for (let offset=0; offset<data.length; offset+=blockSize) {
      const chunk = data.subarray(offset,offset+blockSize)
      const reply = await stage('first','chunk',{id,offset,content:chunk.toString('base64')})
      assert.equal(reply.offset,offset+chunk.length)
    }
    const file = await stagedFile('first',id)
    assert.equal(file.filename,'待审校.xlsx')
    assert.deepEqual(await readFile(file.stagedPath),data)
    await assert.rejects(stagedFile('second',id))
    const other = await stage('second','begin',{name:'另一个文件.txt',size:1})
    await stage('second','chunk',{id:other.id,offset:0,content:'Yg=='})
    await removeSessionFiles('first')
    await assert.rejects(stagedFile('first',id))
    assert.equal((await readFile((await stagedFile('second',other.id)).stagedPath)).toString(),'b')
  } finally {
    if(previous===undefined)delete process.env.DSH_HOME
    else process.env.DSH_HOME=previous
    await rm(root,{recursive:true,force:true})
  }
})
