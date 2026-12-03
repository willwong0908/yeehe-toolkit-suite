import test from 'node:test'
import assert from 'node:assert/strict'
import {learnChatStyle} from './chat-learning.mjs'
const guide=()=>({text:'Keep names unchanged.',autoOptimize:true,learned:[],dismissedLearningIds:[]})
const args={scope:'English UI',text:'Use sentence case.',quote:'From now on use sentence case.'}
test('conversation learning requires enabled optimization and verbatim current-user evidence',()=>{
  assert.throws(()=>learnChatStyle({...guide(),autoOptimize:false},args,args.quote))
  assert.throws(()=>learnChatStyle(guide(),args,'The file says something else'))
  assert.throws(()=>learnChatStyle(guide(),{...args,quote:'Shorten this button.'},'Shorten this button.'))
  const next=learnChatStyle(guide(),args,args.quote)
  assert.equal(next.text,guide().text)
  assert.equal(next.learned[0].quote,args.quote)
  assert.equal(learnChatStyle(next,args,args.quote).learned.length,1)
  assert.equal(guide().learned.length,0)
  assert.throws(()=>learnChatStyle({...guide(),dismissedLearningIds:[next.learned[0].id]},args,args.quote))
})
