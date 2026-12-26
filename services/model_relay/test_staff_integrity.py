"""Offline account isolation and partial-write regressions with synthetic data."""

import asyncio
import json
import secrets
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from . import staff_admin, staff_models
from .accounts import Accounts
from .ledger import Ledger
from .staff_admin import StaffAdmin
from .staff_sheet import SheetError, StaffSheet


class StaffIntegrity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ledger = Ledger(str(self.root / "fixture.db"))
        self.accounts = Accounts(ledger)
        self.admin = StaffAdmin(ledger, secrets.token_hex(32), {
            "legacy": {"id": "legacy-person", "name": "Shared name"}
        })
        self.person = secrets.token_hex(32)
        self.choice = dict(person=self.person, previous=False, advanced=True)  # old client
        self.body = dict(name="Shared name", login="first", password=secrets.token_urlsafe(16))

    def test_recreating_namesake_does_not_reactivate_retired_identity(self):
        old = self.admin.write(None, self.body)["uid"]
        self.assertEqual("legacy-person", old)
        token = self.accounts.login("first", self.body["password"])["access_token"]
        self.admin.write(old, None, delete=True)
        self.assertEqual("already_imported", self.admin.write(None, self.body, import_id="seed")["sync"])
        new = self.admin.write(None, {**self.body, "login": "second"})["uid"]
        self.assertNotEqual(old, new)
        self.assertIsNone(self.accounts.user(token))
        self.assertTrue(self.admin.managed(old))
        self.assertEqual(2, self.admin.listing()["pending"])

    async def test_omitted_fields_preserve_later_edits_in_account_and_sheet(self):
        uid = self.admin.write(None, self.body)["uid"]
        self.admin.write(uid, {"login": "updated"})
        token = self.accounts.login("updated", self.body["password"])["access_token"]
        self.admin.write(uid, {"name": "Renamed"})
        self.assertIsNotNone(self.accounts.user(token))
        new = secrets.token_urlsafe(16)
        self.admin.write(uid, {"password": new})
        self.assertIsNone(self.accounts.user(token))
        self.admin.write(uid, {"name": "Latest"})
        self.assertIsNotNone(self.accounts.login("updated", new))
        sheet = AsyncMock()
        await self.admin.sync_one(None, sheet)
        payload = sheet.write.await_args.args[-1]
        self.assertEqual((payload["账号"],payload["姓名"]), ("updated","Latest"))
        self.assertTrue(secrets.compare_digest(payload["登录密码"], new))

    async def test_disabled_account_rejects_stale_edits_but_still_allows_delete(self):
        uid = self.admin.write(None, self.body)["uid"]
        sheet = AsyncMock()
        await self.admin.sync_one(None, sheet)
        self.accounts.configure("first")
        with patch.object(staff_models, "bind") as bind:
            for body in ({"name": "Renamed"}, {"login": "changed"}, {"password": secrets.token_urlsafe(16)},
                         {"name": "Renamed", "person_id": self.person}, {"person_id": self.person}):
                with self.assertRaises(HTTPException) as ctx:
                    self.admin.write(uid, body)
                self.assertEqual(ctx.exception.status_code, 404)
            bind.assert_not_called()
        self.assertFalse(await self.admin.sync_one(None, sheet))
        self.admin.write(uid, None, delete=True)
        self.assertTrue(await self.admin.sync_one(None, sheet))
        self.assertEqual(sheet.write.await_args.args[-1], {"delete": True})
        self.assertEqual(sheet.write.await_count, 2)

    async def test_stale_password_reset_cannot_replace_inflight_revision_after_disable(self):
        uid = self.admin.write(None, self.body)["uid"]
        sheet = AsyncMock()
        rejected = []

        async def in_flight(*args, **kwargs):
            self.accounts.configure("first")
            try:
                self.admin.write(uid, {"password": secrets.token_urlsafe(16)})
            except HTTPException as exc:
                rejected.append(exc.status_code)

        sheet.write.side_effect = in_flight
        self.assertTrue(await self.admin.sync_one(None, sheet))
        self.assertEqual(rejected, [404])
        self.assertEqual(self.admin.listing(), {"users": [], "pending": 0})
        self.assertFalse(await self.admin.sync_one(None, sheet))
        sheet.write.assert_awaited_once()

    def test_partial_edit_does_not_relax_create_or_accept_invalid_explicit_fields(self):
        uid = self.admin.write(None, self.body)["uid"]
        for body in ({"name":"only"}, {"login":"only"}, {}):
            with self.assertRaises(HTTPException) as ctx:
                self.admin.write(None, body)
            self.assertEqual(ctx.exception.status_code, 400)
        for body in ({}, {"unexpected":True}, {"model_choice":self.choice}, {"password":""},
                     {"login":None,"name":"edit"}, {"name":None,"login":"edit"},
                     {"login":" "}, {"name":" "}, {"name":""}, {"login":""}):
            with self.assertRaises(HTTPException) as ctx:
                self.admin.write(uid, body)
            self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(self.admin.listing()["users"][0]["login"], "first")

    def test_binding_receipt_loss_reads_back_the_exact_binding_without_replaying(self):
        links = {}
        ops = []

        def request(op, **args):
            ops.append(op)
            if op == "list":
                return dict(links=dict(links), people=[dict(id=self.person)])
            if op == "bind":
                links[args["account"]] = args["person"]
            else:
                links.pop(args["account"])
            raise HTTPException(503, "lost acknowledgement")

        with patch.object(staff_models, "request", side_effect=request):
            uid = self.admin.write(None, {**self.body, "person_id": self.person})["uid"]
            self.assertEqual(links, {staff_models.account(uid): self.person})
            self.assertEqual(1, len(self.admin.listing()["users"]))
            self.admin.write(uid, None, delete=True, unlink_member=True)
            self.assertFalse(self.admin.listing()["users"])
            self.assertFalse(links)
            self.assertEqual(["bind", "list", "delete", "list"], ops)

    def test_inconclusive_confirmation_never_commits_an_edit_or_retries_a_write(self):
        uid = self.admin.write(None, self.body)["uid"]
        key = staff_models.account(uid)
        old = self.accounts.login("first", self.body["password"])["access_token"]
        for reply in ({"links": {}, "people": []},
                      {"links": {key: self.person}, "people": []},
                      {"links": {key: self.person}, "people": [{"id": "different"}]},
                      {"links": {key: "other"}, "people": [{"id": self.person}]}):
            with patch.object(staff_models, "request", side_effect=[HTTPException(503), reply]) as call:
                with self.assertRaises(HTTPException):
                    self.admin.write(uid, {**self.body, "login": "new", "person_id": self.person})
                self.assertEqual("first", self.admin.listing()["users"][0]["login"])
                self.assertIsNotNone(self.accounts.user(old))
                self.assertEqual(1, sum(c.kwargs["op"] == "bind" for c in call.call_args_list))
        with patch.object(staff_models, "request", side_effect=HTTPException(409)) as call:
            with self.assertRaises(HTTPException):
                self.admin.write(uid, {"person_id":self.person})
            call.assert_called_once()

    def sheet(self, search):
        cfg = self.root / "sheet.json"
        cfg.write_text(json.dumps(dict(app_token="fixture", table_id="test", allowed_members=["owner"])))
        sheet = StaffSheet(cfg, dict(FEISHU_APP_ID="app", FEISHU_APP_SECRET="fixture"))
        sent = []

        def reply(req):
            if req.url.path.endswith("/internal"):
                return httpx.Response(200, json={"tenant_access_token": "offline"})
            if req.url.path.endswith("/public"):
                data = {"permission_public": {"link_share_entity": "closed", "external_access_entity": "closed"}}
            elif req.url.path.endswith("/members"):
                data = {"items": [{"member_id": "owner"}]}
            elif req.url.path.endswith("/search"):
                return httpx.Response(200, json=search)
            else:
                sent.append(req.method)
                data = {}
            return httpx.Response(200, json={"code": 0, "data": data})

        return sheet, sent, httpx.AsyncClient(transport=httpx.MockTransport(reply))

    async def test_sheet_search_cannot_overwrite_or_delete_a_different_account(self):
        wrong = dict(record_id="test", fields={"人员 ID": [{"text": "other"}]})
        sheet, sent, client = self.sheet(dict(code=0, data={"items": [wrong]}))
        async with client:
            for fields in ({"账号": "updated"}, {"delete": True}):
                with self.assertRaises(SheetError):
                    await sheet.write(client, "expected", "revision", fields)
        self.assertFalse(sent)

    async def test_contradictory_search_cannot_confirm_absence(self):
        sheet, sent, client = self.sheet(dict(code=0, data={"items": [], "total": 1}))
        uid = self.admin.write(None, self.body)["uid"]
        async with client:
            await self.admin.sync_one(client, sheet)
            self.admin.write(uid, None, delete=True)
            await self.admin.sync_one(client, sheet)
        self.assertEqual((sent, self.admin.listing()["pending"]), ([], 1))

    async def test_sheet_update_and_delete_accept_the_requested_record(self):
        match = dict(record_id="test", fields={"人员 ID": [{"text": "expected"}]})
        sheet, sent, client = self.sheet(dict(code=0, data={"items": [match]}))
        async with client:
            for fields in ({"账号": "updated"}, {"delete": True}):
                await sheet.write(client, "expected", "revision", fields)
        self.assertEqual(["PUT", "DELETE"], sent)

    async def test_missing_sheet_row_after_rename_stays_pending_until_full_sync(self):
        uid = self.admin.write(None, self.body)["uid"]
        sheet, sent, client = self.sheet(dict(code=0, data={"items": []}))
        async with client:
            await self.admin.sync_one(client, sheet)
            self.assertEqual(["POST"], sent)
            self.admin.write(uid, {"name": "Renamed"})
            await self.admin.sync_one(client, sheet)
            self.assertEqual(["POST"], sent)
            state = self.admin.listing()
            self.assertEqual(1, state["pending"])
            self.assertIn("账号表缺少记录", state["users"][0]["sync"])
            self.assertNotIn(self.body["password"], json.dumps(state))
            self.assertIsNotNone(self.accounts.login(self.body["login"], self.body["password"]))
            self.admin.write(uid, {"password": secrets.token_urlsafe(16)})
            await self.admin.sync_one(client, sheet)
            self.assertEqual(["POST", "POST"], sent)
            self.assertEqual(0, self.admin.listing()["pending"])
            self.admin.write(uid, None, delete=True)
            await self.admin.sync_one(client, sheet)
            self.assertEqual(["POST", "POST"], sent)
            self.assertEqual(0, self.admin.listing()["pending"])

    async def test_sheet_error_may_not_echo_private_fields_to_dashboard(self):
        self.admin.write(None, self.body)
        sheet, sent, client = self.sheet(dict(code=self.body["password"]))
        async with client:
            await self.admin.sync_one(client, sheet)
        self.assertFalse(sent)
        state = self.admin.listing()
        self.assertEqual(1, state["pending"])
        self.assertFalse(self.body["password"] in json.dumps(state))

    async def test_locked_ack_retries_sql_only_and_preserves_a_newer_delete(self):
        uid = self.admin.write(None, self.body)["uid"]
        token = self.accounts.login("first", self.body["password"])["access_token"]
        sheet = AsyncMock()
        with self.admin.db() as lock:
            lock.execute("BEGIN IMMEDIATE")

            async def release_and_delete(_):
                lock.rollback()
                self.admin.write(uid, None, delete=True)

            with patch.object(staff_admin, "asyncio") as clock:
                clock.sleep = AsyncMock(side_effect=release_and_delete)
                self.assertTrue(await self.admin.sync_one(None, sheet))
                clock.sleep.assert_awaited_once()
        self.assertIsNone(self.accounts.user(token))
        self.assertEqual({"users": [], "pending": 1}, self.admin.listing())
        sheet.write.assert_awaited_once()
        self.assertTrue(await self.admin.sync_one(None, sheet))
        self.assertEqual({"delete": True}, sheet.write.await_args.args[-1])
        self.assertEqual(2, sheet.write.await_count)
        self.assertFalse(await self.admin.sync_one(None, sheet))

    async def test_locked_failure_record_does_not_repeat_delivery(self):
        self.admin.write(None, self.body)
        sheet = AsyncMock()
        sheet.write.side_effect = TimeoutError()
        with self.admin.db() as lock:
            lock.execute("BEGIN IMMEDIATE")
            with patch.object(staff_admin, "asyncio") as clock:
                clock.sleep = AsyncMock(side_effect=lambda _: lock.rollback())
                self.assertTrue(await self.admin.sync_one(None, sheet))
                clock.sleep.assert_awaited_once()
        self.assertIn("TimeoutError", self.admin.listing()["users"][0]["sync"])
        self.assertFalse(await self.admin.sync_one(None, sheet))
        sheet.write.assert_awaited_once()

    async def test_queue_read_recovers_and_can_be_cancelled_while_busy(self):
        self.admin.write(None, self.body)
        sheet = AsyncMock()
        original = self.admin.db
        with patch.object(self.admin, "db", side_effect=[sqlite3.OperationalError("busy"),
                          original(), original()]), patch.object(staff_admin, "asyncio") as clock:
            clock.sleep = AsyncMock()
            self.assertTrue(await self.admin.sync_one(None, sheet))
            clock.sleep.assert_awaited_once()
        with patch.object(self.admin, "db", side_effect=sqlite3.OperationalError("busy")), \
                patch.object(staff_admin, "asyncio") as clock:
            clock.sleep = AsyncMock(side_effect=asyncio.CancelledError)
            with self.assertRaises(asyncio.CancelledError):
                await self.admin.sync_one(None, sheet)
        sheet.write.assert_awaited_once()

    async def test_staff_audit_retains_actions_without_raw_personal_identifiers(self):
        uid = self.admin.write(None, self.body)["uid"]
        sheet = AsyncMock()
        await self.admin.sync_one(None, sheet)
        sheet.password.return_value = self.body["password"]
        with self.assertLogs("uvicorn.error", level="INFO") as captured:
            await self.admin.reveal(None, sheet, uid)
            with patch.object(staff_models, "request", return_value={"person":self.person}):
                self.admin.write(uid, {"person_id":self.person})
        self.assertEqual(2, len(captured.output))
        for line in captured.output:
            self.assertFalse(any(value in line for value in (uid, self.body["password"], self.person)))


    def test_directory_list_preserves_accounts_on_malformed_receipt(self):
        uid = self.admin.write(None, self.body)["uid"]
        key = staff_models.account(uid)
        member = {"id": self.person, "name": "Fixture member"}
        invalid = [
            {"people": []},
            {"links": {}, "people": [None]},
            {"links": {key: []}, "people": []},
            {"links": {}, "people": [member, member]},
            {"links": {key: self.person, "other": self.person}, "people": [member]},
        ]
        for receipt in invalid:
            with self.subTest(receipt_type=type(receipt)), patch.object(
                    staff_models, "request", return_value=receipt):
                original = self.admin.listing()
                result = staff_models.listing(self.admin.listing())
                self.assertEqual(result["users"], original["users"])
                self.assertEqual(result["pending"], original["pending"])
                self.assertIn("directory_error", result)
                self.assertNotIn("available_people", result)
        with patch.object(staff_models, "request", return_value={
                "links": {key: self.person}, "people": [member]}):
            result = staff_models.listing(self.admin.listing())
            self.assertEqual(result["users"][0]["person"], member)
            self.assertEqual(result["available_people"], [])
            self.assertNotIn("directory_error", result)

    def test_directory_error_receipt_type_is_handled(self):
        from unittest.mock import MagicMock
        for value in ([], {}, None, "duplicate"):
            with self.subTest(value=value), patch.object(staff_models.socket, "socket") as factory:
                connection = MagicMock()
                factory.return_value.__enter__.return_value = connection
                connection.makefile.return_value.__enter__.return_value.readline.return_value = (
                    json.dumps({"error": value}).encode() + b"\n")
                with self.assertRaises(HTTPException) as raised:
                    staff_models.request(op="list")
                self.assertEqual(raised.exception.status_code, 409 if value == "duplicate" else 503)
