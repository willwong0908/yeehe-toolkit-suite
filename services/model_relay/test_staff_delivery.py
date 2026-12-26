"""Exercise the real queue and sheet transport boundary without external calls."""
import asyncio
import json
import secrets
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from . import staff_admin
from .accounts import Accounts
from .ledger import Ledger
from .staff_admin import StaffAdmin
from .staff_sheet import StaffSheet, SheetError


class StaffDelivery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(str(Path(tmp.name) / "queue.db"))
        self.accounts = Accounts(self.ledger)
        self.master = secrets.token_hex(32)
        self.admin = StaffAdmin(self.ledger, self.master, {})
        self.now = 1000
        self.enterContext(patch.object(staff_admin, "time", SimpleNamespace(time=lambda: self.now)))
        self.body = dict(name="Member", login="member", password=secrets.token_urlsafe(16))
        self.uid = self.admin.write(None, self.body)["uid"]
        self.sheet = StaffSheet(None, {})
        self.sheet._record = self.record
        self.rows, self.tokens, self.calls, self.lookups = {}, set(), [], []
        self.on_read = self.on_write = None

    def pending(self):
        with self.ledger.db() as db:
            row = db.execute("SELECT * FROM staff_sync WHERE uid=?", (self.uid,)).fetchone()
            return json.loads(self.admin.cipher.decrypt(row["payload"])) if row else None

    async def work(self):
        return await self.admin.sync_one(None, self.sheet)

    def advance(self):
        self.now += staff_admin.SHEET_SETTLE_SECONDS + 1

    async def record(self, http, uid, *, verify_fields=()):
        self.lookups.append((uid, set(verify_fields)))
        if self.on_read:
            self.on_read()
        found = [{"record_id": uid, "fields": self.rows[uid].copy()}] if uid in self.rows else []

        async def api(method, path, **kw):
            self.calls.append((method, uid))
            def commit():
                if method == "DELETE":
                    self.rows.pop(uid, None)
                elif method == "POST":
                    token = kw["params"]["client_token"]
                    if token not in self.tokens:
                        self.assertNotIn(uid, self.rows)
                        self.tokens.add(token)
                        self.rows[uid] = kw["json"]["fields"].copy()
                else:
                    self.rows[uid].update(kw["json"]["fields"])
            hook, self.on_write = self.on_write, None
            if hook:
                hook(commit)
            else:
                commit()
        return api, "records", found

    def delay(self, commit):
        self.late = commit
        raise TimeoutError()

    async def test_lost_receipt_restart_reads_without_replaying_or_leaving_ciphertext(self):
        def lost(commit):
            commit()
            raise asyncio.CancelledError()
        self.on_write = lost
        with self.assertRaises(asyncio.CancelledError):
            await self.work()
        self.admin = StaffAdmin(self.ledger, self.master, {})
        self.assertFalse(await self.work())
        self.advance()
        self.assertTrue(await self.work())
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(self.pending())

    async def test_delete_recreate_never_reads_or_deletes_namesake(self):
        self.on_write = self.delay
        await self.work()
        self.admin.write(self.uid, None, delete=True)
        new = self.admin.write(None, self.body)["uid"]
        self.assertEqual(self.pending(), {"delete": True})
        self.assertTrue(await self.work())
        self.assertIn(new, self.rows)
        self.late()
        self.advance()
        self.lookups.clear()
        await self.work()
        self.assertEqual(self.lookups, [(self.uid, set())] * 2)
        self.assertEqual(list(self.rows), [new])
        self.assertIsNone(self.pending())

    async def test_late_password_and_followup_edit_during_repair(self):
        await self.work()
        self.admin.write(self.uid, {"password": secrets.token_urlsafe(20)})
        self.on_write = self.delay
        await self.work()
        latest = secrets.token_urlsafe(20)
        self.admin.write(self.uid, {"password": latest})
        self.assertEqual(self.pending()["登录密码"], latest)
        self.assertFalse(await self.work())
        self.late()
        self.advance()
        def rename(commit):
            self.admin.write(self.uid, {"name": "Latest"})
            commit()
        self.on_write = rename
        await self.work()
        self.assertEqual(self.pending()["姓名"], "Latest")
        await self.work()
        self.assertEqual(self.rows[self.uid]["登录密码"], latest)
        self.assertEqual(self.rows[self.uid]["姓名"], "Latest")
        self.assertIsNone(self.pending())

    async def test_preflight_edit_skips_obsolete_operation(self):
        self.on_read = lambda: self.admin.write(self.uid, None, delete=True)
        await self.work()
        self.on_read = None
        self.assertEqual(self.pending(), {"delete": True})
        await self.work()
        self.assertFalse(self.calls)
        self.assertIsNone(self.pending())

    async def test_failure_after_new_revision_and_ambiguous_recheck(self):
        def reset(commit):
            self.admin.write(self.uid, {"name": "Renamed"})
            self.delay(commit)
        self.on_write = reset
        await self.work()
        self.assertFalse(await self.work())
        self.late()
        self.advance()
        def unreadable():
            raise SheetError("账号表权限发生变化")
        self.on_read = unreadable
        await self.work()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.pending()["姓名"], "Renamed")
        self.on_read = None
        self.advance()
        self.on_write = lambda commit: None  # positive receipt, but old row still visible
        await self.work()
        self.assertIsNotNone(self.pending())
        self.advance()
        await self.work()
        self.assertIsNone(self.pending())
        self.assertEqual(self.rows[self.uid]["姓名"], "Renamed")

    async def test_stale_reader_cannot_erase_a_concurrent_unknown_delivery(self):
        # Two background loops during a handover can both start the same lookup.
        entered, release = asyncio.Event(), asyncio.Event()
        async def stale_lookup(*args, **kwargs):
            entered.set()
            await release.wait()
            raise TimeoutError()
        old = StaffSheet(None, {})
        old._record = stale_lookup
        stale = asyncio.create_task(self.admin.sync_one(None, old))
        await entered.wait()
        self.on_write = self.delay
        await self.work()
        release.set()
        await stale
        self.admin.write(self.uid, None, delete=True)
        self.assertFalse(await self.work())
        self.late()
        self.advance()
        self.assertTrue(await self.work())
        self.assertNotIn(self.uid, self.rows)
        self.assertIsNone(self.pending())

    async def test_original_creation_token_is_reused_even_after_edit(self):
        self.on_write = self.delay
        await self.work()
        self.admin.write(self.uid, {"name": "Renamed"})
        self.advance()
        await self.work()
        self.late()
        self.assertEqual(len(self.tokens), 1)
        self.assertEqual(self.rows[self.uid]["姓名"], "Renamed")
        self.assertIsNone(self.pending())
