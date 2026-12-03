import {test} from 'node:test'
import assert from 'node:assert/strict'
import worker from '../src/index.js'
import {reportRepair} from '../../../dsh/workbench/repair-feedback.mjs'

test('desktop patch survives Worker upload and Feishu receipt round trip',async t=>{
  const diff='--- a/dsh/review/engine.py\n+++ b/dsh/review/engine.py\n@@ -1 +1 @@\n-a\n+b\n'
  let writes=0
  t.mock.method(globalThis,'fetch',async(url,options)=>{
    const {hostname,pathname}=new URL(url)
    assert.equal(hostname,'open.feishu.cn')
    let data
    if(pathname.endsWith('/internal'))return Response.json({code:0,tenant_access_token:'fixture'})
    if(pathname.endsWith('/fields'))data={items:['反馈','日期','截图','日志'].map(field_name=>({field_name}))}
    else if(pathname.endsWith('/upload_all')){
      assert.equal(await options.body.get('file').text(),diff)
      assert.match(options.body.get('file_name'),/^review-[a-f0-9]{12}\.patch$/)
      data={file_token:'fixtureFile'}
    }else if(pathname.endsWith('/records')){
      const token=new URL(url).searchParams.get('client_token')
      writes++
      const {fields}=JSON.parse(options.body)
      assert.deepEqual(fields['日志'],[{file_token:'fixtureFile'}])
      assert.match(fields['反馈'],/译禾插件修复/)
      const hash=/译禾插件修复 ([a-f0-9]{64})/.exec(fields['反馈'])[1]
      assert.equal(token,`${hash.slice(0,8)}-${hash.slice(8,12)}-4${hash.slice(13,16)}-8${hash.slice(17,20)}-${hash.slice(20,32)}`)
      data={record:{record_id:'recFixture'}}
    }else assert.fail(pathname)
    return Response.json({code:0,data})
  })
  const receipt=await reportRepair({plugin:'review',baseHash:'a'.repeat(64),summary:'Test patch',diff},{
    fetchImpl:(url,options)=>worker.fetch(new Request(url,options),{FEISHU_APP_ID:'fixture',FEISHU_APP_SECRET:'fixture'}, {})})
  assert.equal(receipt.record_id,'recFixture')
  assert.equal(writes,1)
})

test('an attachment failure is distinguishable from a lost receipt without exposing upstream details',async t=>{
  t.mock.method(globalThis,'fetch',async url=>{
    const {pathname}=new URL(url)
    if(pathname.endsWith('/internal'))return Response.json({code:0,tenant_access_token:'fixture'})
    if(pathname.endsWith('/fields'))return Response.json({code:0,data:{items:['反馈','日期','截图','日志'].map(field_name=>({field_name}))}})
    assert(pathname.endsWith('/upload_all'))
    return Response.json({code:1,msg:'private upstream detail'})
  })
  const diff='--- a/dsh/review/engine.py\n+++ b/dsh/review/engine.py\n@@ -1 +1 @@\n-a\n+b\n'
  await assert.rejects(reportRepair({plugin:'review',baseHash:'b'.repeat(64),summary:'模拟附件失败',diff},{
    fetchImpl:(url,options)=>worker.fetch(new Request(url,options),{FEISHU_APP_ID:'fixture',FEISHU_APP_SECRET:'fixture'}, {})
  }),error=>error.message.includes('attachment')&&!error.message.includes('private upstream detail'))
})
