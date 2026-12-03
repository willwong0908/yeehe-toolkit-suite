export function selectAttachment(files, identifier) {
  if (!identifier) return files.length === 1 ? files[0] : null
  const byId = files.find(file => file.attachmentId === identifier)
  if (byId) return byId
  const byName = files.filter(file => file.name === identifier)
  if (byName.length === 1) return byName[0]
  const choices = (byName.length ? byName : files).map(file => `${file.name} (${file.attachmentId})`)
  throw Error(`请按实际附件 ID 选择文件。当前可选：${choices.join('、') || '无附件'}`)
}
