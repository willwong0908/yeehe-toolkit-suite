import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { parseRelease, patchChain, UPDATE_FEED, YeeheUpdates } from './yeehe-updates.mjs'

const payload = Buffer.from('MZ mock installer content')
const release = {
  product: 'yeehe-assistant', platform: 'win32-x64', latest_version: 'v3.0.1',
  release_notes: '测试更新说明', asset_name: '译禾助手.exe', size_bytes: payload.length,
  sha256: createHash('sha256').update(payload).digest('hex'),
  download_url: 'https://atomgit.com/example/project/releases/test.exe',
  fallback_download_url: 'https://github.com/example/project/releases/download/test/test.exe',
}

test('finds a complete lowest-byte chain and hands it off once', async t => {
  const bodies=[Buffer.from('first'),Buffer.from('second')]
  const entries=bodies.map((body,i)=>({format:'yeehe-patch-v1',from_version:'v3.0.'+i,
    to_version:'v3.0.'+(i+1),size_bytes:body.length,sha256:createHash('sha256').update(body).digest('hex'),
    download_url:'https://atomgit.com/'+i,fallback_download_url:'https://github.com/'+i}))
  const manifest={...release,latest_version:'v3.0.2',installer_version:'v3.0.0',patches:entries}
  const calls=[]
  const app=await updater(t,async url=>url===UPDATE_FEED?Response.json(manifest):new Response(bodies[Number(url.at(-1))]),{
    install:()=>assert.fail('expected patch chain'),
    patch:{check:async(path,hash,to)=>calls.push(['check',to]),installChain:async steps=>calls.push(['chain',steps.map(s=>s.to)])},
  })
  const state=await app.checkForUpdates()
  assert.equal(patchChain(app.release,'2.9.0').length,0)
  await app.downloadUpdate(state.cancellationToken)
  await app.quitAndInstall()
  assert.deepEqual(calls,[['check','3.0.1'],['chain',['3.0.1','3.0.2']]])
})

test('patch-only downloads can be retried and an intermediate version never installs an older checkpoint', async t => {
  const delta = Buffer.from('delta')
  const hash = createHash('sha256').update(delta).digest('hex')
  const manifest = {...release, latest_version:'v3.0.2', installer_version:'v2.9.0', patch:{
    format:'yeehe-patch-v1', from_version:'v3.0.0', sha256:hash, size_bytes:delta.length,
    download_url:'https://atomgit.com/patch.zip', fallback_download_url:'https://github.com/patch.zip',
  }}
  let unavailable = true, applied = false
  const app = await updater(t, async url => {
    if (url === UPDATE_FEED) return Response.json(manifest)
    assert.match(url, /\.zip$/)
    return unavailable ? new Response(null,{status:503}) : new Response(delta)
  }, {
    install: () => assert.fail('unexpected installation of an older checkpoint'),
    patch:{check:async()=>{},installChain:async()=>{applied=true}},
  })
  const {cancellationToken} = await app.checkForUpdates()
  await assert.rejects(app.downloadUpdate(cancellationToken), /503/)
  unavailable = false
  // Simulate a failure recorded by the previous process, after its rollback.
  await writeFile(app.patchFailure, JSON.stringify({hash,reason:'locked base file'}))
  await assert.rejects(app.downloadUpdate(cancellationToken), /已保留当前版本/)
  await app.downloadUpdate(cancellationToken)
  await app.quitAndInstall()
  assert.equal(applied,true)
})

test('a failed patch from the checkpoint can be repaired once and then retried', async t => {
  const delta = Buffer.from('delta')
  const hash = createHash('sha256').update(delta).digest('hex')
  const manifest = {...release, installer_version:'v3.0.0', patch:{
    format:'yeehe-patch-v1', from_version:'v3.0.0', sha256:hash, size_bytes:delta.length,
    download_url:'https://atomgit.com/patch.zip', fallback_download_url:'https://github.com/patch.zip',
  }}
  let repairs = 0, fail = true
  const app = await updater(t, async url => {
    if (url === UPDATE_FEED) return Response.json(manifest)
    return new Response(url.endsWith('.zip') ? delta : payload)
  }, {
    install: async path => { assert.deepEqual(await readFile(path), payload); repairs++ },
    patch:{check:async()=>{if (fail) throw Error('bad base')},installChain:async()=>{}},
  })
  const {cancellationToken} = await app.checkForUpdates()
  await assert.rejects(app.downloadUpdate(cancellationToken), /重试将安装完整版本 3\.0\.0/)
  await app.downloadUpdate(cancellationToken)
  await app.quitAndInstall()
  assert.equal(repairs,1)
  const restarted = new YeeheUpdates({directory:app.directory,version:app.version,fetch:app.fetch,patch:app.patch})
  await restarted.initialize()
  const next = await restarted.checkForUpdates()
  await assert.rejects(restarted.downloadUpdate(next.cancellationToken), /已保留当前版本/)
  fail = false
  await restarted.downloadUpdate(next.cancellationToken)
  await restarted.quitAndInstall()
  assert.equal(repairs,1)
})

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
  await assert.rejects(app.downloadUpdate(result.cancellationToken), /没有通往最新版的完整补丁路径/)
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
  await assert.rejects(app.downloadUpdate(result.cancellationToken), /没有通往最新版的完整补丁路径/)
  await assert.rejects(app.downloadUpdate(result.cancellationToken), /校验失败/)
  assert.deepEqual(await readdir(app.directory), [])
})

test('exact-version patch is preferred and can hand off without the installer', async t => {
  const delta = Buffer.from('PK fixture')
  const patch = { format:'yeehe-patch-v1', from_version:'v3.0.0', size_bytes:delta.length,
    sha256:createHash('sha256').update(delta).digest('hex'),
    download_url:'https://atomgit.com/example/releases/patch.zip',
    fallback_download_url:'https://github.com/example/releases/patch.zip' }
  const calls = []
  const app = await updater(t, async url => {
    calls.push(url)
    return url === UPDATE_FEED ? Response.json({...release, patch}) : new Response(delta)
  }, {
    install: () => assert.fail('unexpected full installer'),
    patch: {
      check: async (path, hash, version) => {
        assert.deepEqual(await readFile(path), delta)
        assert.equal(hash, patch.sha256)
        assert.equal(version, '3.0.1')
      },
      install: async () => calls.push('handoff'),
    }
  })
  const state = await app.checkForUpdates()
  await app.downloadUpdate(state.cancellationToken)
  await app.quitAndInstall()
  assert.deepEqual(calls, [UPDATE_FEED, patch.download_url, 'handoff'])
})

test('bad base or corrupt patch falls back without changing the release version', async t => {
  const delta = Buffer.from('PK fixture')
  const patch = { format:'yeehe-patch-v1', from_version:'v3.0.0', size_bytes:delta.length,
    sha256:createHash('sha256').update(delta).digest('hex'),
    download_url:'https://atomgit.com/example/releases/patch.zip',
    fallback_download_url:'https://github.com/example/releases/patch.zip' }
  for (const scenario of ['base', 'corrupt', 'different-version', 'previous-failure']) {
    const requests = []
    const app = await updater(t, async url => {
      requests.push(url)
      if (url === UPDATE_FEED) return Response.json({...release,patch:{...patch,
        from_version:scenario === 'different-version' ? 'v2.9.0' : patch.from_version}})
      if (url === release.download_url) return new Response(payload)
      return new Response(scenario === 'corrupt' ? 'bad' : delta)
    }, {
      install: async path => assert.deepEqual(await readFile(path), payload),
      patch: {check:async()=>{throw Error('different ASAR')},install:()=>assert.fail()},
    })
    if (scenario === 'previous-failure') await writeFile(app.patchFailure, JSON.stringify({hash:patch.sha256}))
    const state = await app.checkForUpdates()
    await assert.rejects(app.downloadUpdate(state.cancellationToken), /重试将下载完整安装包/)
    await app.downloadUpdate(state.cancellationToken)
    await app.quitAndInstall()
    const expected = [UPDATE_FEED]
    if (scenario === 'base' || scenario === 'corrupt') expected.push(patch.download_url)
    if (scenario === 'corrupt') expected.push(patch.fallback_download_url)
    expected.push(release.download_url)
    assert.deepEqual(requests, expected, scenario)
  }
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
