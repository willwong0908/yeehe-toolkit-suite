import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { parseRelease, UPDATE_FEED, YeeheUpdates } from './yeehe-updates.mjs'

const payload = Buffer.from('MZ mock installer content')
const release = {
  product: 'yeehe-assistant', platform: 'win32-x64', latest_version: 'v3.0.1',
  release_notes: '测试更新说明', asset_name: '译禾助手.exe', size_bytes: payload.length,
  sha256: createHash('sha256').update(payload).digest('hex'),
  download_url: 'https://atomgit.com/example/project/releases/test.exe',
  fallback_download_url: 'https://github.com/example/project/releases/download/test/test.exe',
}

async function updater(t, fetch, extra) {
  const directory = await mkdtemp(join(tmpdir(), 'yeehe-update-test-'))
  t.after(() => rm(directory, { recursive: true, force: true }))
  const instance = new YeeheUpdates({ directory, version: '3.0.0', fetch, ...extra })
  await instance.initialize()
  return instance
}

test('initial rollout, same release and older releases do not offer a download', async t => {
  for (const version of [null, 'v3.0.0', 'v2.99.99']) {
    const app = await updater(t, async (url, options) => {
      assert.equal(url, UPDATE_FEED)
      assert.equal(options.credentials, 'omit')
      return version ? Response.json({ ...release, latest_version: version }) : new Response(null, { status: 204 })
    })
    const result = await app.checkForUpdates()
    assert.equal(result.isUpdateAvailable, false)
    await assert.rejects(app.downloadUpdate(result.cancellationToken))
  }
})

test('refuses the old product, unexpected platform, bad version, URL, checksum or length', async t => {
  for (const fields of [{ product: 'yeehe-toolkit' }, { platform: 'win32-arm64' }, { latest_version: '3.1' },
    { download_url: 'http://example.com/a.exe' }, { asset_name: '../test.exe' }, { size_bytes: -1 }, { sha256: '' }])
    assert.throws(() => parseRelease({ ...release, ...fields }))
  const app = await updater(t, async () => new Response(null, { status: 503 }))
  await assert.rejects(app.checkForUpdates(), /503/)
})

test('new release uses a verified fallback after a corrupted mirror and reports native progress', async t => {
  const requests = [], progress = [], installed = []
  const app = await updater(t, async url => {
    requests.push(url)
    if (url === UPDATE_FEED) return Response.json(release)
    return new Response(url === release.download_url ? Buffer.alloc(payload.length) : payload)
  }, { install: async path => installed.push(path) })
  app.on('download-progress', ({ percent }) => progress.push(percent))
  const result = await app.checkForUpdates()
  assert.equal(result.isUpdateAvailable, true)
  assert.equal(app.release.notes, '测试更新说明')
  await app.downloadUpdate(result.cancellationToken)
  assert.deepEqual(requests, [UPDATE_FEED, release.download_url, release.fallback_download_url])
  assert.equal(progress.at(-1), 100)
  assert.deepEqual(installed, [])
  assert.deepEqual(await readFile(app.installer), payload)
  await app.downloadUpdate(result.cancellationToken)
  assert.equal(requests.length, 3)
  await app.quitAndInstall()
  assert.deepEqual(installed, [app.installer])
  await writeFile(app.installer, Buffer.alloc(payload.length))
  await assert.rejects(app.quitAndInstall(), /已变更/)
  assert.equal(installed.length, 1)
  assert.deepEqual(await readdir(app.directory), ['译禾小助手更新.exe'])
})

test('both download sources failing leave nothing executable', async t => {
  const app = await updater(t, async url => url === UPDATE_FEED ? Response.json(release) : new Response('bad'))
  const result = await app.checkForUpdates()
  await assert.rejects(app.downloadUpdate(result.cancellationToken), /校验失败/)
  assert.deepEqual(await readdir(app.directory), [])
})

test('remind later and skip persist independently of checks for the next version', async t => {
  let now = 1000
  const fetch = async () => Response.json(release)
  const first = await updater(t, fetch, { now: () => now })
  await first.defer('3.0.1')
  const second = new YeeheUpdates({ directory: first.directory, version: '3.0.0', fetch, now: () => now })
  await second.initialize()
  assert.equal(second.shouldRemind('3.0.1'), false)
  now += 24 * 3600 * 1000
  assert.equal(second.shouldRemind('3.0.1'), true)
  await second.defer('3.0.1', true)
  await first.initialize()
  now += 48 * 3600 * 1000
  assert.equal(first.shouldRemind('3.0.1'), false)
  assert.equal(first.shouldRemind('3.0.2'), true)
  assert.equal((await first.checkForUpdates()).isUpdateAvailable, true)
})
