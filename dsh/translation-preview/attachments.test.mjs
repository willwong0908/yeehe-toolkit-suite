import test from 'node:test'
import assert from 'node:assert/strict'
import {selectAttachment} from './attachments.mjs'

test('read attached sheets by unique file name, or by ID for duplicate names', () => {
  const file = {name:'小样.xlsx',attachmentId:'id1'}
  const duplicate = {...file,attachmentId:'id2'}
  assert.equal(selectAttachment([file]), file)
  assert.equal(selectAttachment([file], file.name), file)
  assert.equal(selectAttachment([file,duplicate]), null)
  assert.equal(selectAttachment([file,duplicate], 'id2'), duplicate)
  assert.throws(() => selectAttachment([file,duplicate], file.name), /id1.*id2/)
  assert.throws(() => selectAttachment([file], 'missing.xlsx'), /id1/)
})
