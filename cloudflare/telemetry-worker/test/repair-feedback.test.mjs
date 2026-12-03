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
      writes++
      const {fields}=JSON.parse(options.body)
      assert.deepEqual(fields['日志'],[{file_token:'fixtureFile'}])
      assert.match(fields['反馈'],/译禾插件修复/)
      data={record:{record_id:'recFixture'}}
    }else assert.fail(pathname)
    return Response.json({code:0,data})
  })
  const receipt=await reportRepair({plugin:'review',baseHash:'a'.repeat(64),summary:'Test patch',diff},{
    fetchImpl:(url,options)=>worker.fetch(new Request(url,options),{FEISHU_APP_ID:'fixture',FEISHU_APP_SECRET:'fixture'}, {})})
  assert.equal(receipt.record_id,'recFixture')
  assert.equal(writes,1)
})
