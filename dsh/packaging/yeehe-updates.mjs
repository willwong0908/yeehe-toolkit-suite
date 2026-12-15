import { get } from 'node:https'
import { readFileSync } from 'node:fs'
import { EventEmitter } from 'node:events'
import { createHash, randomUUID } from 'node:crypto'
import { createReadStream, createWriteStream } from 'node:fs'
import { mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { Readable, Transform } from 'node:stream'
import { pipeline } from 'node:stream/promises'

export const UPDATE_FEED = 'https://biz.iyeely.com:28480/model-relay/assistant-update?patch_only=1'
export function updateFetch(url, options, fallback) {
  const target = new URL(url)
  if (target.origin !== new URL(UPDATE_FEED).origin) return fallback(url, options)
  const ca = readFileSync(new URL('./yeehe-gateway-ca.pem', import.meta.url))
  return new Promise((resolve, reject) => {
    get(target, {ca, allowPartialTrustChain:true, signal:options.signal}, res => {
      if (res.statusCode !== 200) {
        res.resume()
        resolve({status:res.statusCode})
        return
      }
      resolve(new Response(Readable.toWeb(res), {status:200}))
    }).on('error', reject)
  })
}
const reminderDelay = 24 * 60 * 60 * 1000
const versionPattern = /^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/
const patchFormat = 'yeehe-patch-v1'

function httpsUrl(value) {
  const url = new URL(value)
  if (url.protocol !== 'https:' || url.username || url.password) throw Error('安装包下载地址无效')
  return url.href
}

export function parseRelease(value) {
  if (value?.product !== 'yeehe-assistant' || value.platform !== 'win32-x64' ||
      !versionPattern.test(value.latest_version) ||
      typeof value.release_notes !== 'string' || typeof value.asset_name !== 'string' ||
      !/^[^/\\:*?"<>|\x00-\x1f]+\.exe$/i.test(value.asset_name) ||
      !Number.isSafeInteger(value.size_bytes) || value.size_bytes <= 0 ||
      !/^[a-f0-9]{64}$/.test(value.sha256)) throw Error('译禾更新清单无效')
  const version = value.latest_version.replace(/^v/, '')
  const installerVersion = value.installer_version ?? value.latest_version
  if (!versionPattern.test(installerVersion) || newer(installerVersion.replace(/^v/, ''), version))
    throw Error('译禾完整安装包版本无效')
  const release = {
    version, installerVersion: installerVersion.replace(/^v/, ''), notes: value.release_notes,
    hash: value.sha256, size: value.size_bytes,
    urls: [...new Set([value.download_url, value.fallback_download_url].map(httpsUrl))],
  }
  const patch = value.patch
  if (patch?.format === patchFormat && typeof patch.from_version === 'string' &&
      versionPattern.test(patch.from_version) && /^[a-f0-9]{64}$/.test(patch.sha256) &&
      Number.isSafeInteger(patch.size_bytes) && patch.size_bytes > 0 && patch.size_bytes < release.size) {
    try {
      const from = patch.from_version.replace(/^v/, '')
      if (newer(release.version, from)) release.patch = { from, hash: patch.sha256, size: patch.size_bytes,
        urls: [...new Set([patch.download_url, patch.fallback_download_url].map(httpsUrl))] }
    } catch {
      // Older or invalid patch metadata leaves the full installer usable.
    }
  }
  release.patches = []
  if (Array.isArray(value.patches)) {
    for (const entry of value.patches.slice(0, 128)) {
      if (entry?.format !== patchFormat || !versionPattern.test(entry.from_version) ||
          !versionPattern.test(entry.to_version) || !/^[a-f0-9]{64}$/.test(entry.sha256) ||
          !Number.isSafeInteger(entry.size_bytes) || entry.size_bytes <= 0 || entry.size_bytes >= release.size) continue
      try {
        const from=entry.from_version.replace(/^v/, ''), to=entry.to_version.replace(/^v/, '')
        if (newer(to,from) && !newer(to,release.version))
          release.patches.push({from,to,hash:entry.sha256,size:entry.size_bytes,
            urls:[...new Set([entry.download_url,entry.fallback_download_url].map(httpsUrl))]})
      } catch { /* Ignore invalid entries and retain the installer fallback. */ }
    }
  }
  if (release.patch && !release.patches.some(p=>p.from===release.patch.from && p.to===release.version))
    release.patches.push({...release.patch,to:release.version})
  return release
}

export function patchChain(release, version, excluded = []) {
  const queue=[{version,steps:[],size:0}], best=new Map([[version,0]])
  while (queue.length) {
    queue.sort((a,b)=>a.size-b.size)
    const current=queue.shift()
    if (current.version===release.version) return current.steps
    if (current.size!==best.get(current.version) || current.steps.length>=32) continue
    for (const step of release.patches || []) {
      if (step.from!==current.version || excluded.includes(step.hash)) continue
      const size=current.size+step.size
      if (size>=release.size || size >= (best.get(step.to) ?? Infinity)) continue
      best.set(step.to,size)
      queue.push({version:step.to,steps:[...current.steps,step],size})
    }
  }
  return []
}

function newer(candidate, current) {
  const installed = current.split('.').map(BigInt)
  for (const [index, value] of candidate.split('.').map(BigInt).entries()) {
    if (value !== installed[index]) return value > installed[index]
  }
  return false
}

async function matchesRelease(path, release) {
  try {
    if ((await stat(path)).size !== release.size) return false
    const hash = createHash('sha256')
    for await (const chunk of createReadStream(path)) hash.update(chunk)
    return hash.digest('hex') === release.hash
  } catch (error) {
    if (error.code === 'ENOENT') return false
    throw error
  }
}

// Transport for DSH's native update coordinator. The coordinator owns dialogs,
// concurrent operations and the active-task/clean-host-shutdown handshake.
export class YeeheUpdates extends EventEmitter {
  constructor({ directory, version, fetch, install, patch, now = Date.now }) {
    super()
    this.directory = directory
    this.version = version
    this.fetch = fetch
    this.install = install
    this.patch = patch
    this.now = now
    this.installer = join(directory, '译禾小助手更新.exe')
    this.preferences = join(directory, 'reminder.json')
    this.patchFile = join(directory, 'assistant-patch.zip')
    this.patchFailure = join(directory, 'patch-failed.json')
    this.repairAttempt = join(directory, 'repair-attempt.json')
  }

  async initialize() {
    try { this.reminder = JSON.parse(await readFile(this.preferences, 'utf8')) }
    catch (error) {
      if (error.code !== 'ENOENT') console.warn('译禾更新提醒设置读取失败')
    }
  }

  shouldRemind(version) {
    return this.reminder?.version !== version ||
      (!this.reminder.skip && !(this.reminder.until > this.now()))
  }

  async defer(version, skip = false) {
    this.reminder = { version, skip, until: this.now() + reminderDelay }
    const temporary = this.preferences + '.' + randomUUID()
    try {
      await mkdir(this.directory, { recursive: true })
      await writeFile(temporary, JSON.stringify(this.reminder), { flag: 'wx' })
      await rename(temporary, this.preferences)
    } finally { await rm(temporary, { force: true }) }
  }

  async checkForUpdates() {
    const response = await this.fetch(UPDATE_FEED, {
      credentials: 'omit', redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(15000),
    })
    if (response.status === 204) this.release = undefined
    else {
      if (response.status !== 200) throw Error('译禾更新检查失败，HTTP ' + response.status)
      const release = parseRelease(await response.json())
      if (release.version !== this.release?.version) {
        this.fallbackNotice = false
        this.rejectedPatch = undefined
      }
      this.release = newer(release.version, this.version) ? release : undefined
    }
    const cancellation = new AbortController()
    return {
      updateInfo: { version: this.release?.version ?? this.version },
      isUpdateAvailable: Boolean(this.release),
      cancellationToken: { signal: cancellation.signal, cancel: () => cancellation.abort() },
    }
  }

  async receive(url, release, temporary, signal) {
    // Apply an inactivity deadline. Large installers may take several minutes.
    const idle = new AbortController()
    const combined = AbortSignal.any([signal, idle.signal])
    let deadline
    const touch = () => {
      clearTimeout(deadline)
      deadline = setTimeout(() => idle.abort(Error('安装包下载超时')), 60000)
    }
    touch()
    try {
      const response = await this.fetch(url, { credentials: 'omit', signal: combined })
      if (response.status !== 200 || !response.body) throw Error('安装包下载失败，HTTP ' + response.status)
      if (response.url) httpsUrl(response.url)
      const hash = createHash('sha256')
      let count = 0, percent = -1
      const progress = new Transform({ transform: (chunk, _encoding, done) => {
        touch()
        count += chunk.length
        if (count > release.size) return done(Error('安装包长度与发布记录不符'))
        hash.update(chunk)
        const next = Math.floor(count * 100 / release.size)
        if (next !== percent) {
          this.emit('download-progress', { percent: next })
          percent = next
        }
        done(null, chunk)
      } })
      await pipeline(Readable.fromWeb(response.body), progress, createWriteStream(temporary, { flags: 'wx' }), { signal: combined })
      if (count !== release.size || hash.digest('hex') !== release.hash) throw Error('安装包完整性校验失败')
    } finally {
      clearTimeout(deadline)
      idle.abort()
    }
  }

  async downloadUpdate(token) {
    const release = this.release
    if (!release) throw Error('请重新检查更新')
    await mkdir(this.directory, { recursive: true })
    this.selectedPatch = undefined
    this.selectedChain = undefined
    this.selectedInstaller = undefined
    const failure = await readFile(this.patchFailure, 'utf8').then(JSON.parse).catch(() => null)
    const patchOnly = release.installerVersion !== release.version
    const candidate = release.patch
    let fallbackReason = '当前版本没有通往最新版的完整补丁路径'
    const chain = this.patch?.installChain ? patchChain(release,this.version,[failure?.hash,this.rejectedPatch]) : []
    if (chain.length) {
      let downloaded = false
      try {
        for (const step of chain) {
          step.file=join(this.directory,'patch-'+step.hash+'.zip')
          await this.downloadAsset(step,step.file,token.signal)
        }
        downloaded = true
        await this.patch.check(chain[0].file,chain[0].hash,chain[0].to,token.signal)
        token.signal.throwIfAborted()
        this.selectedChain=chain
      } catch (error) {
        if (token.signal.aborted) throw error
        // A download failure can be retried without reinstalling the base.
        if (patchOnly && !downloaded) throw error
        this.rejectedPatch=chain[0].hash
        fallbackReason='连续补丁下载或校验失败'
      }
    }
    if (!this.selectedChain && this.patch && candidate?.from === this.version && candidate.hash !== failure?.hash &&
        candidate.hash !== this.rejectedPatch) {
      try {
        await this.downloadAsset(candidate, this.patchFile, token.signal)
        await this.patch.check(this.patchFile, candidate.hash, release.version, token.signal)
        token.signal.throwIfAborted()
        this.selectedPatch = candidate
      } catch (error) {
        if (token.signal.aborted) throw error
        this.rejectedPatch = candidate.hash
        fallbackReason='补丁下载或基础文件校验失败'
      }
    }
    if (!this.selectedPatch && !this.selectedChain) {
      if (patchOnly) {
        const repaired = await readFile(this.repairAttempt, 'utf8').then(JSON.parse).catch(() => null)
        if (newer(this.version, release.installerVersion) || repaired?.version === release.version) {
          if (failure?.hash) await rm(this.patchFailure, {force:true})
          this.rejectedPatch = undefined
          throw Error('补丁未应用。已保留当前版本，可重试补丁。若仍失败，可将完整安装版 ' +
            release.installerVersion + ' 安装到新目录后再更新。')
        }
      }
      if (!this.fallbackNotice) {
        this.fallbackNotice=true
        const reason=failure?.reason ? '上次补丁应用失败：'+String(failure.reason).slice(0,150) : fallbackReason
        throw Error(reason + (patchOnly
          ? '。重试将安装完整版本 ' + release.installerVersion + '，重启后可继续更新。'
          : '。重试将下载完整安装包并更新到当前目录。'))
      }
      await this.downloadAsset(release, this.installer, token.signal)
      this.selectedInstaller = release
    }
    this.emit('update-downloaded', { version: release.version })
  }

  async downloadAsset(asset, destination, signal) {
    signal.throwIfAborted()
    if (await matchesRelease(destination, asset)) return
    for (const [index, url] of asset.urls.entries()) {
      const temporary = destination + '.' + randomUUID() + '.part'
      try {
        await this.receive(url, asset, temporary, signal)
        await rename(temporary, destination)
        return
      } catch (error) {
        if (signal.aborted || ['ENOSPC', 'EACCES', 'EPERM'].includes(error.code) ||
            index + 1 === asset.urls.length) throw error
      } finally { await rm(temporary, { force: true }) }
    }
  }

  async quitAndInstall() {
    if (this.selectedChain) {
      try {
        for (const step of this.selectedChain)
          if (!await matchesRelease(step.file,step)) throw Error('补丁文件已变更')
        return await this.patch.installChain(this.selectedChain)
      } catch {
        this.rejectedPatch=this.selectedChain[0].hash
        this.selectedChain=undefined
        throw Object.assign(Error('补丁无法启动，请重试更新'), {code:'YEEHE_INSTALLER_CHANGED'})
      }
    }
    if (this.selectedPatch) {
      const { hash } = this.selectedPatch
      try {
        if (this.selectedPatch !== this.release?.patch || !await matchesRelease(this.patchFile, this.selectedPatch))
          throw Error('补丁文件已变更')
        return await this.patch.install(this.patchFile, hash, this.release.version)
      } catch {
        this.selectedPatch = undefined
        this.rejectedPatch = hash
        throw Object.assign(Error('补丁无法启动，请重试以下载完整安装包'), { code: 'YEEHE_INSTALLER_CHANGED' })
      }
    }
    const installer = this.selectedInstaller
    if (!installer || installer !== this.release || !await matchesRelease(this.installer, installer)) {
      throw Object.assign(Error('安装包已变更，请重新下载'), { code: 'YEEHE_INSTALLER_CHANGED' })
    }
    if (installer.installerVersion !== installer.version) {
      await writeFile(this.repairAttempt, JSON.stringify({version:installer.version}))
      await rm(this.patchFailure, {force:true})
      try { await this.install(this.installer) }
      catch (error) {
        await rm(this.repairAttempt, {force:true})
        throw error
      }
    } else {
      await this.install(this.installer)
    }
  }
}
