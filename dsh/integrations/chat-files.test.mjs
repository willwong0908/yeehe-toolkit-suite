import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,mkdir,readFile,rm,writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {composerFile,copyForAgent,removeChatInputs,turnAttachments} from './chat-files.mjs'

test('Feishu file copies are isolated by group and native prompt, and preserve original contents',async t=>{
  const home=await mkdtemp(join(tmpdir(),'yeehe-feishu-files-'))
  t.after(()=>rm(home,{recursive:true,force:true}))
  const group={sessionId:'group-a',cwd:join(home,'group')}
  const other={...group,sessionId:'group-b'}
  await mkdir(group.cwd)
  const file=join(home,'sample input.txt')
  await writeFile(file,'original')
  const pathSource=await composerFile({},group,{reference:'@"'+file+'"'})
  const agent={id:'group-a'}
  const services={
    agents:{get:id=>id===group.sessionId?agent:undefined},
    fileUploads:{resolve:(a,id)=>a===agent&&id==='mine'?{type:'file',attachment:{name:'sample input.txt'}}:undefined},
    attachments:{fileHostPath:()=>file},
  }
  const ctx={get:key=>services[key]}
  assert.deepEqual(await composerFile(ctx,group,{receiptId:'mine'}),pathSource)
  await assert.rejects(composerFile(ctx,other,{receiptId:'mine'}),/附件已失效/)
  await assert.rejects(composerFile(ctx,group,{reference:'@.'}),/非空文件/)
  const copy=await copyForAgent(group,pathSource,'prompt-1')
  await writeFile(file,'modified after sending')
  const session=rpcId=>({surface:{nodes:[1]},eventAt:()=>({type:'user/message',data:{source:{kind:'user',rpcId}}})})
  const [attachment]=await turnAttachments(session('prompt-1'),group)
  assert.equal(attachment.id,copy.id)
  assert.equal(await readFile(join(group.cwd,attachment.file),'utf8'),'original')
  assert.deepEqual(await turnAttachments(session('prompt-2'),group),[])
  assert.deepEqual(await turnAttachments(session('prompt-1'),other),[])
  await copyForAgent(other,pathSource,'prompt-1')
  await removeChatInputs(group)
  assert.deepEqual(await turnAttachments(session('prompt-1'),group),[])
  assert.equal((await turnAttachments(session('prompt-1'),other)).length,1)
  assert.equal(await readFile(file,'utf8'),'modified after sending')
})
