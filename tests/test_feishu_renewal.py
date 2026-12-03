import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from services.feishu_transfer import renewal
from services.feishu_transfer.renewal import run_check


GRANTED = datetime(2026, 12, 1, 8, 51, tzinfo=timezone.utc)
INTERVAL = timedelta(hours=12)


def auth_status(now, granted):
    def iso(value):
        return value.isoformat().replace("+00:00", "Z")

    return {
        "identity": "user",
        "identities": {
            "bot": {"status": "ready"},
            "user": {
                "status": "ready",
                "tokenStatus": "valid",
                "scope": "offline_access im:chat:readonly",
                "grantedAt": iso(granted),
                "expiresAt": iso(now + timedelta(hours=2)),
                "refreshExpiresAt": iso(now + timedelta(days=7)),
            },
        },
    }


def check(state, now, probe, notify, *, granted=GRANTED):
    run_check(
        state,
        now=now,
        status=lambda: auth_status(now, granted),
        probe=probe,
        notify=notify,
    )
    # Each timer invocation may be a fresh process with only persisted state.
    return json.loads(json.dumps(state))


def test_healthy_check_calls_user_api_even_without_client_activity():
    probe = Mock(return_value={"open_id": "ou_test"})
    notify = Mock()
    state = check({}, GRANTED, probe, notify)
    check(state, GRANTED + INTERVAL, probe, notify)
    assert probe.call_count == 2
    notify.assert_not_called()


def test_two_consecutive_failures_alert_once_and_recovery_resets_the_streak():
    fails = Mock(side_effect=RuntimeError("unavailable"))
    succeeds = Mock(return_value={"open_id": "ou_test"})
    notify = Mock()
    state = check({}, GRANTED, fails, notify)
    notify.assert_not_called()

    state = check(state, GRANTED + INTERVAL, fails, notify)
    notify.assert_called_once()
    state = check(state, GRANTED + 2 * INTERVAL, fails, notify)
    notify.assert_called_once()

    state = check(state, GRANTED + 3 * INTERVAL, succeeds, notify)
    notify.reset_mock()
    state = check(state, GRANTED + 4 * INTERVAL, fails, notify)
    notify.assert_not_called()
    check(state, GRANTED + 5 * INTERVAL, fails, notify)
    notify.assert_called_once()


def test_yearly_reminder_uses_original_grant_date_and_resets_on_reauthorization():
    probe = Mock(return_value={"open_id": "ou_test"})
    notify = Mock()
    before_window = GRANTED + timedelta(days=350, hours=18)
    state = check({}, before_window, probe, notify)
    notify.assert_not_called()
    state = check(state, before_window + INTERVAL, probe, notify)
    notify.assert_called_once()
    state = check(state, before_window + 2 * INTERVAL, probe, notify)
    notify.assert_called_once()

    reauthorized = before_window + 3 * INTERVAL
    state = check(state, reauthorized, probe, notify, granted=reauthorized)
    notify.reset_mock()
    check(state, reauthorized + timedelta(days=352), probe, notify, granted=reauthorized)
    notify.assert_called_once()


def test_unsent_failure_alert_is_retried_after_restart():
    probe = Mock(side_effect=RuntimeError("unavailable"))
    notify = Mock(side_effect=[RuntimeError("notification unavailable"), None])
    state = check({}, GRANTED, probe, notify)
    state = check(state, GRANTED + INTERVAL, probe, notify)
    notify.assert_called_once()
    state = check(state, GRANTED + 2 * INTERVAL, probe, notify)
    assert notify.call_count == 2
    check(state, GRANTED + 3 * INTERVAL, probe, notify)
    assert notify.call_count == 2


@pytest.mark.parametrize("defect", ["missing_offline_access", "no_refresh_window"])
def test_working_user_api_without_renewable_credentials_triggers_alert(defect):
    probe = Mock(return_value={"open_id": "ou_test"})
    notify = Mock()
    state = {}
    for tick in (GRANTED, GRANTED + INTERVAL):
        response = auth_status(tick, GRANTED)
        user = response["identities"]["user"]
        if defect == "missing_offline_access":
            user["scope"] = "im:chat:readonly"
        else:
            user["refreshExpiresAt"] = user["expiresAt"]
        run_check(state, now=tick, status=lambda: response, probe=probe, notify=notify)
        state = json.loads(json.dumps(state))
    assert probe.call_count == 2
    notify.assert_called_once()


def test_unsent_annual_reminder_is_retried_then_deduplicated():
    probe = Mock(return_value={"open_id": "ou_test"})
    notify = Mock(side_effect=[RuntimeError("notification unavailable"), None])
    in_window = GRANTED + timedelta(days=352)
    state = check({}, in_window, probe, notify)
    notify.assert_called_once()
    state = check(state, in_window + INTERVAL, probe, notify)
    assert notify.call_count == 2
    assert notify.call_args_list[0] == notify.call_args_list[1]
    check(state, in_window + 2 * INTERVAL, probe, notify)
    assert notify.call_count == 2


@pytest.mark.parametrize(
    ("recipient", "recipient_type"),
    [("ou_test", "open_id"), ("oc_test", "chat_id")],
)
def test_notification_uses_configured_bot_route_and_requires_receipt(
    tmp_path, monkeypatch, recipient, recipient_type
):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "renewal-recipient").write_text(recipient)
    monkeypatch.setattr(renewal, "ROOT", tmp_path)
    cli = Mock(side_effect=[{}, {"message_id": "om_confirmed"}])
    monkeypatch.setattr(renewal, "cli", cli)

    with pytest.raises(RuntimeError):
        renewal.notify_owner("授权即将到期")
    renewal.notify_owner("授权即将到期")

    assert cli.call_count == 2
    assert cli.call_args_list[0] == cli.call_args_list[1]
    args = cli.call_args.args
    assert args[:3] == ("api", "POST", "/open-apis/im/v1/messages")
    assert args[args.index("--as") + 1] == "bot"
    assert json.loads(args[args.index("--params") + 1]) == {"receive_id_type": recipient_type}
    body = json.loads(args[args.index("--data") + 1])
    assert body["receive_id"] == recipient
    assert body["msg_type"] == "text"
    assert json.loads(body["content"]) == {"text": "授权即将到期"}
