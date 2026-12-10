import assert from 'node:assert/strict'
import {mkdtempDisposable, mkdir, writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import {officeInputs} from './office-inputs.mjs'

test('legacy attachments and workspace files use scoped native conversion and retain their identity', async t=>{
  const fixture = await mkdtempDisposable(join(tmpdir(),'yh-office-inputs-'))
  t.after(()=>fixture.remove())
  const root=join(fixture.path,'project'), outside=join(fixture.path,'blob')
  await mkdir(root)
  await writeFile(outside,'from attached')
  await writeFile(join(root,'local.ods'),'from project')
  const covered=[]
  const kit={async convertTo({source,extension,format,output},signal){
    const {bytes,version}=await source.read(signal,1024)
    assert.equal(version,source.version)
    assert.equal(output.owner,'session')
    covered.push([extension,format,bytes.toString()])
    return {path:join(fixture.path,output.name)}
  }}
  const files=[{id:'ref',name:'play.odt',path:outside}]
  const selected = await officeInputs(kit,'classic_start',{files:[{path:'ref'},{path:'local.ods'}]},'session',root,undefined,files)
  assert.deepEqual(covered,[['odt','docx','from attached'],['ods','xlsx','from project']])
  assert.deepEqual(selected.map(f=>[f.id,f.name,f.adapterName,f.projectSource]),[
    ['ref','play.odt','play.docx',false],['local.ods','local.ods','local.xlsx',true]])
  assert.equal(selected[0].originalPath,outside)
  assert.equal(covered.length,2)
  assert.equal(await officeInputs(kit,'inspect_source',{includeHeaders:false},'session',root,undefined,files),files)
  assert.equal(await officeInputs(kit,'status',{},'session',root,undefined,files),files)
  await writeFile(join(fixture.path,'wrong.doc'),'outside the workspace')
  await assert.rejects(()=>officeInputs(kit,'read_rows',{file:'../wrong.doc'},'session',root,undefined,[]),/不在本会话/)
  await assert.rejects(()=>officeInputs(null,'preview',{file:'ref'},'session',root,undefined,files),/Office/)
})
