const username = document.querySelector('#username')
const password = document.querySelector('#password')
const form = document.querySelector('form')
const submit = form.querySelector('button')
const error = document.querySelector('#error')
form.addEventListener('input', () => {
  submit.disabled = !username.value.trim() || !password.value
  error.textContent = ''
})
form.addEventListener('submit', async event => {
  event.preventDefault()
  if (submit.disabled) return
  submit.disabled = username.disabled = password.disabled = true
  submit.textContent = '正在登录…'
  try {
    const result = await window.dshWelcome.login({username:username.value.trim(),password:password.value})
    if (!result.ok) throw Error(result.error || '公司登录服务暂时不可用。')
    password.value = ''
  } catch (cause) {
    error.textContent = cause.message || '登录失败，请重试。'
    submit.disabled = username.disabled = password.disabled = false
    submit.textContent = '登录'
    password.focus()
  }
})
