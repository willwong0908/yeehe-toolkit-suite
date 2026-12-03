const input = document.querySelector('#key')
const submit = document.querySelector('button')
const error = document.querySelector('#error')
input.addEventListener('input', () => {
  submit.disabled = !input.value.trim()
  error.textContent = ''
})
document.querySelector('form').addEventListener('submit', async event => {
  event.preventDefault()
  const key = input.value.trim()
  if (!/^[\x21-\x7e]+$/.test(key) || /^[A-Z][A-Z0-9_]*=/.test(key) || /^["'`]/.test(key)) {
    error.textContent = '请输入完整的 API Key。'
    input.focus()
    return
  }
  input.disabled = submit.disabled = true
  submit.textContent = '正在打开工作台…'
  try {
    const result = await window.dshWelcome.saveApiKey(key)
    if (!result.ok) throw new Error()
    input.value = ''
  } catch {
    error.textContent = '密钥保存失败，请重试。'
    input.disabled = submit.disabled = false
    submit.textContent = '保存并进入工作台'
    input.focus()
  }
})
