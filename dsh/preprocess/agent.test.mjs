import assert from 'node:assert/strict'
import { mkdtempDisposable, mkdir, writeFile, access } from 'node:fs/promises'
import { registerHooks } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

// Substitute only the desktop SDK exports. Registered tools still use the real Python worker.
const stubs = {
  '@deepseek-ai/dsh-tools': 'export const defineTool = value => value',
  '@deepseek-ai/dsh-credentials': 'export const credentialRef = value => value',
  '@deepseek-ai/dsh-skill': 'export const BUNDLED_SKILL_RANK = 1',
}
const hook = registerHooks({resolve(specifier, context, next) {
  return Object.hasOwn(stubs, specifier)
    ? {url:'data:text/javascript,' + encodeURIComponent(stubs[specifier]), shortCircuit:true}
    : next(specifier, context)
}})
const {apply} = await import('./index.mjs')
const {legacyRoute} = await import('../workbench/legacy-route.mjs')
hook.deregister()

test('registered tools use the project directory, accept scope revisions and export only after confirmation', async t => {
  const fixture = await mkdtempDisposable(join(tmpdir(), 'yeehe-preprocess-test-'))
  const root = fixture.path
  t.after(() => fixture.remove())
  const cwd = join(root, 'project')
  await mkdir(cwd)
  await writeFile(join(cwd, 'texts.csv'), 'ID,原文\n1,星之门\n2,星之门\n')
  const oldLocal = process.env.LOCALAPPDATA
  process.env.LOCALAPPDATA = join(root, 'data')
  t.after(() => { if (oldLocal === undefined) delete process.env.LOCALAPPDATA; else process.env.LOCALAPPDATA = oldLocal })
  const registered = new Map(), questions = []
  let accept = false
  const ctx = {
    effect() {}, on() {}, inject() {},
    tools:{register(tool) { registered.set(tool.name, tool) }},
    skills:{registerProvider() {}},
    sandboxPolicy:{resolve:() => ({mode:'workspace-write'})},
    yeeheWorkbench:{requireProject:async () => ({cwd}), recordTask() {}, legacyRoute:route=>legacyRoute(ctx,route),
      projectModel:async (id,module) => {
        assert.equal(id,'offline-test')
        assert.equal(module,'preprocess')
        return {provider:'deepseek-official',model:'deepseek-flash'}
      }},
    credentials:{describe:async () => ({configured:true}), resolve:async () => ({value:'unused-test-value'})},
    llm:{resolveCallConfig:async route=>route, listConfigurableProviders:() => [{provider:'deepseek-official', settingsNs:'model', settingsPath:[]}]},
    settings:{describe:() => [{ns:'model', value:{baseURL:'http://127.0.0.1:1'}}]},
    get:() => ({ask:async ({questions:[question]}) => {
      questions.push(question.question)
      return {answers:[{id:'scope', selected:[accept ? '按此范围提取' : '继续调整'], custom:accept ? '' : '只提取地点名'}]}
    }}),
  }
  apply(ctx)
  const exec = {agent:{session:{id:'offline-test', header:{cwd}}}}
  const run = (op, args = {}) => registered.get('yeehe_preprocess_' + op).execute(args, exec)
  const revised = await run('classic_start', {mode:'term', headers:['原文'], scope:'专名'})
  assert.equal(revised.status, 'scope_revision_requested')
  assert.match(questions[0], /texts\.csv · 原文/)
  assert.match(questions[0], /术语导出前自动复核已提取术语/)
  assert.equal((await run('classic_status')).status, 'empty')

  const preview = await run('preview', {file:'texts.csv'})
  const task = {taskId:preview.taskId}
  const proposal = await run('confirm', {...task, scope:'专名'})
  assert.equal(proposal.feedback, '只提取地点名')
  assert.equal((await run('status', task)).status, 'preview')
  accept = true
  const accepted = await run('confirm', {...task, scope:'只提取地点名'})
  assert.equal(accepted.sourceCount, 2)
  assert.equal(accepted.total, 1)
  const {rows} = await run('batch', task)
  const report = await run('advance', {...task, offset:0, terms:[{row:rows[0].row, term:'星之门'}]})
  assert.equal(report.status, 'reviewing')
  assert.equal(report.review.mode, 'full')
  assert.match(questions.at(-1), /导出前自动复核已提取术语/)
  assert.equal(report.review.checked, 0)
  assert.equal(report.review.planned, 1)
  assert.ok(registered.has('yeehe_preprocess_review_step'))
  assert.equal((await run('finish', task)).outputFile, undefined)
  await assert.rejects(access(join(cwd, '译禾输出')))
})
