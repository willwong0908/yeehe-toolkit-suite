import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import worker from "../src/index.js";

test("assistant feed is independent, authenticated, validated and metadata only", async (t) => {
  const db = new DatabaseSync(":memory:");
  t.after(() => db.close());
  db.exec(readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
  db.prepare("INSERT INTO worker_state VALUES (?, ?, ?)").run("app_update_info_v1", JSON.stringify({ latest_version: "v2.3.3" }), "");
  const env = {
    ADMIN_SYNC_TOKEN: "test",
    DB: { prepare: (sql) => ({
      bind: (...args) => ({
        first: async () => db.prepare(sql).get(...args),
        run: async () => ({ meta: db.prepare(sql).run(...args) }),
      }),
    }) },
  };
  const endpoint = "https://worker.example";
  const get = (path) => worker.fetch(new Request(endpoint + path), env, {});
  const save = (payload, token = "test") => worker.fetch(new Request(endpoint + "/admin/assistant-update", {
    method: "POST", headers: { authorization: "Bearer " + token }, body: JSON.stringify(payload),
  }), env, {});
  const source = "https://github.com/example/assistant/releases/download/assistant-v3.0.0/installer.exe";
  const manifest = {
    product: "yeehe-assistant", platform: "win32-x64", latest_version: "v3.0.0",
    release_notes: "更新说明", published_at: "2026-12-01T09:00:00Z", asset_name: "installer.exe",
    size_bytes: 250000000, sha256: "1".repeat(64), download_url: source, fallback_download_url: source,
  };
  assert.equal((await get("/assistant-update")).status, 204);
  assert.equal((await save(manifest, "wrong")).status, 401);
  assert.equal((await save(manifest)).status, 200);
  const mirror = "https://mirror.example/releases/v3.0.0/installer.exe";
  const mirrored = { ...manifest, download_url: mirror };
  assert.equal((await save(mirrored)).status, 400);
  const verification = { url: mirror, size_bytes: manifest.size_bytes, sha256: manifest.sha256 };
  assert.equal((await save({ ...mirrored, mirror_verification: { ...verification, sha256: "2".repeat(64) } })).status, 400);
  assert.equal((await save({ ...mirrored, mirror_verification: verification })).status, 200);
  const previous = source.replace("v3.0.0", "v2.9.0");
  assert.equal((await save({ ...manifest, latest_version: "v2.9.0", download_url: previous, fallback_download_url: previous })).status, 409);
  assert.equal((await save({ ...manifest, sha256: "2".repeat(64) })).status, 409);
  for (const invalid of [
    { latest_version: "v3.0.1" }, { fallback_download_url: "https://mirror.example/install.exe" },
    { size_bytes: -1 }, { sha256: "abc" }, { product: "toolkit" }, { asset_name: "../installer.exe" },
    { download_url: "http://mirror.example/installer.exe" }, { fallback_download_url: source + "?private=1" },
  ]) {
    assert.equal((await save({ ...manifest, ...invalid })).status, 400);
  }
  const client = await (await get("/assistant-update")).json();
  assert.equal(client.download_url, mirror);
  assert.equal(client.fallback_download_url, source);
  assert.equal(client.size_bytes, manifest.size_bytes);
  assert.equal(client.sha256, manifest.sha256);
  assert.ok(!("mirror_verification" in client));
  const patchSource = source.replace("installer.exe", "patch.zip");
  const patch = { format: "yeehe-patch-v1", from_version: "v2.9.0", asset_name: "patch.zip",
    download_url: patchSource, fallback_download_url: patchSource, sha256: "a".repeat(64), size_bytes: 100 };
  const patched = { ...manifest, patch };
  assert.equal((await save(patched)).status, 200);
  assert.deepEqual((await (await get("/assistant-update")).json()).patch, patch);
  assert.equal((await save({ ...patched, patch: { ...patch, from_version: "v3.0.0" } })).status, 400);
  assert.equal((await save({ ...patched, patch: { ...patch, sha256: "b".repeat(64) } })).status, 409);
  assert.equal((await (await get("/app-update")).json()).latest_version, "v2.3.3");
  const withVersion = (version) => {
    const url = source.replace("v3.0.0", version);
    return { ...manifest, latest_version: version, fallback_download_url: url, download_url: url };
  };
  const concurrent = await Promise.all([save(withVersion("v3.1.0")), save(withVersion("v3.9.0"))]);
  assert.deepEqual(concurrent.map(response => response.status).sort(), [200, 409]);
  assert.equal((await save(withVersion("v3.10.0"))).status, 200);
  const after = await (await get("/assistant-update")).json();
  assert.deepEqual(after.patches, [{...patch, to_version:"v3.0.0"}]);
  assert.equal((await save({...withVersion("v3.10.0"),patches:[{...patch,to_version:"v3.0.0",sha256:"b".repeat(64)}]})).status,409);
  let base = "v3.10.0";
  for (let i = 1; i <= 160; i++) {
    const version = "v3.10." + i;
    const next = withVersion(version);
    const url = next.download_url.replace("installer.exe", "patch.zip");
    const delta = { ...patch, from_version: base, download_url: url, fallback_download_url: url };
    assert.equal((await save({ ...next, patch: delta })).status, 200);
    base = version;
  }
  const rolling = await (await get("/assistant-update")).json();
  assert.equal(rolling.patches.length, 32);
  assert.deepEqual(rolling.patches.map(p => p.to_version), Array.from({length: 32}, (_, i) => "v3.10." + (160-i)));
  const stale = withVersion("v3.10.161");
  const url = stale.download_url.replace("installer.exe", "patch.zip");
  assert.equal((await save({...stale, patch: {...patch, from_version:"v3.10.159", download_url:url, fallback_download_url:url}})).status,409);
  const checkpoint = {...withVersion("v4.0.0"), patch_only_supported:true, release_notes:"checkpoint"};
  const patchOnly = (from, to) => {
    const url = withVersion(to).download_url.replace("installer.exe", "patch.zip");
    return {product:manifest.product, platform:manifest.platform, latest_version:to,
      installer_version:"v4.0.0", release_notes:to, published_at:manifest.published_at,
      patch:{...patch, from_version:from, download_url:url, fallback_download_url:url}};
  };
  const first = patchOnly("v4.0.0", "v4.0.1");
  assert.equal((await save(first)).status,409);
  assert.equal((await save(checkpoint)).status,200);
  assert.equal((await save(first)).status,200);
  const second = patchOnly("v4.0.1", "v4.0.2");
  assert.equal((await save(second)).status,200);
  assert.equal((await save(second)).status,200);
  const modern = await (await get("/assistant-update?patch_only=1")).json();
  assert.equal(modern.latest_version,"v4.0.2");
  assert.equal(modern.installer_version,"v4.0.0");
  assert.equal(modern.download_url,checkpoint.download_url);
  assert.deepEqual(modern.patches.slice(0,2).map(step=>step.to_version),["v4.0.2","v4.0.1"]);
  const legacy = await (await get("/assistant-update")).json();
  assert.equal(legacy.latest_version,"v4.0.0");
  assert.equal(legacy.release_notes,"checkpoint");
  assert.equal(legacy.patch,undefined);
  assert.ok(!legacy.patches.some(step=>step.from_version.startsWith("v4.")));
  const oversized = patchOnly("v4.0.2","v4.0.3");
  oversized.patch.size_bytes = manifest.size_bytes - 100;
  assert.equal((await save(oversized)).status,409);
  assert.equal((await save({...withVersion("v4.1.0"), patch_only_supported:true})).status,200);
  assert.equal((await (await get("/assistant-update")).json()).latest_version,"v4.1.0");
});
