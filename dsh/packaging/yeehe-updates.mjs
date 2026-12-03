import { EventEmitter } from 'node:events'
import { createHash, randomUUID } from 'node:crypto'
import { createReadStream, createWriteStream } from 'node:fs'
import { mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { Readable, Transform } from 'node:stream'
import { pipeline } from 'node:stream/promises'

export const UPDATE_FEED = 'https://yeehe-telemetry.willwong0908.workers.dev/assistant-update'
const reminderDelay = 24 * 60 * 60 * 1000

function httpsUrl(value) {
  const url = new URL(value)
  if (url.protocol !== 'https:' || url.username || url.password) throw Error('安装包下载地址无效')
  return url.href
}

export function parseRelease(value) {
  if (value?.product !== 'yeehe-assistant' || value.platform !== 'win32-x64' ||
      !/^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(value.latest_version) ||
      typeof value.release_notes !== 'string' || typeof value.asset_name !== 'string' ||
      !/^[^/\\:*?"<>|\x00-\x1f]+\.exe$/i.test(value.asset_name) ||
      !Number.isSafeInteger(value.size_bytes) || value.size_bytes <= 0 ||
      !/^[a-f0-9]{64}$/.test(value.sha256)) throw Error('译禾更新清单无效')
  return {
    version: value.latest_version.replace(/^v/, ''), notes: value.release_notes,
    hash: value.sha256, size: value.size_bytes,
    urls: [...new Set([value.download_url, value.fallback_download_url].map(httpsUrl))],
  }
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
  constructor({ directory, version, fetch, install, now = Date.now }) {
    super()
    this.directory = directory
    this.version = version
    this.fetch = fetch
    this.install = install
    this.now = now
    this.installer = join(directory, '译禾小助手更新.exe')
    this.preferences = join(directory, 'reminder.json')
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
    if (!await matchesRelease(this.installer, release)) {
      for (const [index, url] of release.urls.entries()) {
        const temporary = this.installer + '.' + randomUUID() + '.part'
        try {
          await this.receive(url, release, temporary, token.signal)
          await rename(temporary, this.installer)
          break
        } catch (error) {
          if (token.signal.aborted || ['ENOSPC', 'EACCES', 'EPERM'].includes(error.code) ||
              index + 1 === release.urls.length) throw error
        } finally { await rm(temporary, { force: true }) }
      }
    }
    this.emit('update-downloaded', { version: release.version })
  }

  async quitAndInstall() {
    if (!this.release || !await matchesRelease(this.installer, this.release)) {
      throw Object.assign(Error('安装包已变更，请重新下载'), { code: 'YEEHE_INSTALLER_CHANGED' })
    }
    await this.install(this.installer)
  }
}
