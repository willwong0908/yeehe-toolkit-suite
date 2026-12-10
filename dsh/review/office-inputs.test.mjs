import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {mkdtempDisposable, mkdir, writeFile, unlink} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import test from 'node:test'
import {workers} from './bridge.mjs'
import {inspectOfficeInputs} from './office-inputs.mjs'

test('review reopens a converted chat upload after worker restart using its original identity', async t=>{
  const tmp=await mkdtempDisposable(join(tmpdir(),'yeehe-review-office-'))
  const root=join(tmp.path,'project')
  await mkdir(root)
  const previous=process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA=join(tmp.path,'profile')
  const project={sessionId:'office-review',cwd:root,resources:{targetLanguage:'英语',sourceLanguage:'none'}}
  const pool=workers()
  t.after(async ()=>{
    await pool.stop(project)
    if(previous===undefined) delete process.env.LOCALAPPDATA
    else process.env.LOCALAPPDATA=previous
    await tmp.remove()
  })
  const call=(op,args)=>pool.call(project,op,args)
  const attachment={name:'guide.odt',chatFileId:'fixture',path:join(tmp.path,'extensionless')}
  await writeFile(attachment.path,'revision one')
  const modern=join(tmp.path,'guide.docx')
  let conversions=0
  const kit={async convertTo({source,output,extension,format},signal){
    conversions++
    assert.deepEqual([extension,format,output.owner],['odt','docx',project.sessionId])
    const {bytes}=await source.read(signal,1024)
    execFileSync(process.env.YEEHE_PYTHON || 'python',['-c',[
      'from zipfile import ZipFile',
      'import sys',
      'with ZipFile(sys.argv[1],"w") as z: z.writestr("word/document.xml",'
        + "'<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body><w:p><w:r><w:t>' + sys.argv[2] + '</w:t></w:r></w:p></w:body></w:document>')",
    ].join('\n'),modern,bytes.toString()])
    return {path:modern}
  }}
  const inspect=()=>inspectOfficeInputs(kit,project,'inspectStaged',attachment,undefined,call)
  const [first]=(await inspect()).files
  assert.equal(first.filename,'guide.odt')
  assert.equal(first.adapterName,'guide.docx')
  await pool.stop(project)
  await unlink(modern)
  assert.equal((await inspect()).files[0].attachmentId,first.attachmentId)
  assert.equal(conversions,1)
  assert.equal((await call('resumeAttachment',{id:first.attachmentId})).filename,'guide.odt')
  const prepared=await call('prepare',{attachments:[first.attachmentId]})
  assert.equal(prepared.targets[0].samples[0].target_text,'revision one')
  assert.equal(prepared.targets[0].samples[0].source_file,'guide.odt')
  await writeFile(attachment.path,'revision two')
  assert.notEqual((await inspect()).files[0].attachmentId,first.attachmentId)
  assert.equal(conversions,2)
  await assert.rejects(()=>inspectOfficeInputs(kit,project,'inspect',{files:['../private.doc']},undefined,call),/相对路径/)
})
