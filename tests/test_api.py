import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy import delete, select

from app.api.auth import reset_rate_limit, telegram_user
from app.config import Settings, settings
from app.db.engine import Session, engine
from app.db.models import AthleteProfile, MorningCheckin, User, WorkoutSession
from app.main import app

TOKEN = "test-token"
PASSWORD = "secret"
GATED = (
    ("POST", "/api/onboarding"),
    ("GET", "/api/workout/current"),
    ("POST", "/api/workout/complete"),
    ("POST", "/api/checkin/morning"),
    ("PATCH", "/api/me/settings"),
    ("GET", "/api/history"),
    ("GET", "/api/profile/export"),
)
OPEN = (("GET", "/api/me"), ("POST", "/api/auth/unlock"))
BODIES = {
    "/api/auth/unlock": {"password": "wrong"},
    "/api/onboarding": {
        "baseline_1set_max": 20,
        "goal_1set_max": 40,
        "sessions_per_week": 3,
    },
    "/api/workout/complete": {"effort": "comfortable"},
    "/api/checkin/morning": {"pain_score": 0},
    "/api/me/settings": {"notifications_enabled": False},
}


def sign_init(telegram_id: int, auth_date: int | None = None, token: str = TOKEN) -> str:
    if auth_date is None:
        auth_date = int(time.time())
    user = json.dumps(
        {"id": telegram_id, "first_name": "Ann", "username": "ann"},
        separators=(",", ":"),
    )
    pairs = {"auth_date": str(auth_date), "query_id": "qid", "user": user}
    check = "\n".join(f"{key}={value}" for key, value in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    digest = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode({**pairs, "hash": digest})


def _headers(telegram_id: int) -> dict[str, str]:
    return {"X-Telegram-Init-Data": sign_init(telegram_id)}


@pytest.fixture(autouse=True)
def _api_settings(monkeypatch):
    monkeypatch.setattr(settings, "bot_token", TOKEN)
    monkeypatch.setattr(settings, "app_access_password", PASSWORD)
    monkeypatch.setattr(settings, "debug", False)
    monkeypatch.setattr(settings, "debug_dev_telegram_id", None)
    reset_rate_limit()


@pytest.fixture
async def api():
    ids: list[int] = []
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http, ids
    await _purge(ids)
    await engine.dispose()


async def _purge(ids: list[int]) -> None:
    if not ids:
        return
    async with Session() as session:
        async with session.begin():
            user_ids = list(
                await session.scalars(select(User.id).where(User.telegram_id.in_(ids)))
            )
            if not user_ids:
                return
            await session.execute(
                delete(MorningCheckin).where(MorningCheckin.user_id.in_(user_ids))
            )
            await session.execute(
                delete(WorkoutSession).where(WorkoutSession.user_id.in_(user_ids))
            )
            await session.execute(
                delete(AthleteProfile).where(AthleteProfile.user_id.in_(user_ids))
            )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


def test_access_password_rejected_at_startup():
    for bad in ("", "   ", "abc", "  a "):
        with pytest.raises(ValidationError):
            Settings(app_access_password=bad)
    assert Settings(app_access_password="abcd").app_access_password == "abcd"


def test_init_data_signature_and_freshness():
    raw = sign_init(7, auth_date=1_700_000_000)
    assert telegram_user(raw, TOKEN, now=1_700_000_000)["id"] == 7
    assert telegram_user(raw, TOKEN, now=1_700_000_000 + 24 * 60 * 60)["id"] == 7
    with pytest.raises(ValueError):
        telegram_user(raw + "x", TOKEN, now=1_700_000_000)
    with pytest.raises(ValueError):
        telegram_user(raw, "other-token", now=1_700_000_000)
    with pytest.raises(ValueError):
        telegram_user(raw, TOKEN, now=1_700_000_000 + 24 * 60 * 60 + 1)
    with pytest.raises(ValueError):
        telegram_user(sign_init(7, auth_date=1_700_000_061), TOKEN, now=1_700_000_000)


@pytest.mark.parametrize("method,path", OPEN + GATED)
async def test_invalid_init_data_401(api, method, path):
    http, _ids = api
    missing = await http.request(method, path, json=BODIES.get(path))
    assert missing.status_code == 401
    forged = await http.request(
        method,
        path,
        headers={"X-Telegram-Init-Data": "auth_date=1&user=%7B%22id%22%3A1%7D&hash=dead"},
        json=BODIES.get(path),
    )
    assert forged.status_code == 401
    stale = await http.request(
        method,
        path,
        headers={"X-Telegram-Init-Data": sign_init(1, auth_date=int(time.time()) - 100_000)},
        json=BODIES.get(path),
    )
    assert stale.status_code == 401


async def test_password_required_403(api):
    http, ids = api
    telegram_id = 910030
    ids.append(telegram_id)
    headers = _headers(telegram_id)
    me = await http.get("/api/me", headers=headers)
    assert me.status_code == 200
    assert me.json() == {
        "is_authorized": False,
        "has_profile": False,
        "notifications_enabled": True,
        "timezone": "Asia/Irkutsk",
    }
    for method, path in GATED:
        response = await http.request(method, path, headers=headers, json=BODIES.get(path))
        assert response.status_code == 403
        assert response.json() == {"detail": "password_required"}


async def test_unlock_503_when_password_not_configured(api, monkeypatch):
    http, ids = api
    telegram_id = 910050
    ids.append(telegram_id)
    headers = _headers(telegram_id)
    for blank in ("", "   ", "abc"):
        monkeypatch.setattr(settings, "app_access_password", blank)
        response = await http.post(
            "/api/auth/unlock",
            headers=headers,
            json={"password": blank},
        )
        assert response.status_code == 503
        assert response.json() == {"detail": "password_not_configured"}


async def test_unlock_rate_limit_429(api):
    http, ids = api
    telegram_id = 910020
    ids.append(telegram_id)
    headers = _headers(telegram_id)
    for _ in range(5):
        wrong = await http.post("/api/auth/unlock", headers=headers, json={"password": "wrong"})
        assert wrong.status_code == 401
        assert wrong.json()["detail"] == "invalid_password"
    blocked = await http.post("/api/auth/unlock", headers=headers, json={"password": PASSWORD})
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "rate_limited"}
    me = await http.get("/api/me", headers=headers)
    assert me.json()["is_authorized"] is False


async def test_dev_telegram_id_only_when_debug(api, monkeypatch):
    http, ids = api
    ids.append(910001)
    monkeypatch.setattr(settings, "debug", True)
    monkeypatch.setattr(settings, "debug_dev_telegram_id", 910001)
    opened = await http.get("/api/me")
    assert opened.status_code == 200
    assert opened.json()["is_authorized"] is False
    monkeypatch.setattr(settings, "debug", False)
    closed = await http.get("/api/me")
    assert closed.status_code == 401
    monkeypatch.setattr(settings, "debug", True)
    bad = await http.get("/api/me", headers={"X-Telegram-Init-Data": "nope"})
    assert bad.status_code == 401


async def test_unlock_onboarding_complete_and_checkin(api):
    http, ids = api
    telegram_id = 910010
    ids.append(telegram_id)
    headers = _headers(telegram_id)

    locked = await http.get("/api/workout/current", headers=headers)
    assert locked.status_code == 403

    unlocked = await http.post("/api/auth/unlock", headers=headers, json={"password": PASSWORD})
    assert unlocked.status_code == 200
    assert unlocked.json()["is_authorized"] is True
    assert unlocked.json()["has_profile"] is False

    missing = await http.get("/api/workout/current", headers=headers)
    assert missing.status_code == 404

    onboard = await http.post(
        "/api/onboarding",
        headers=headers,
        json={
            "baseline_1set_max": 20,
            "goal_1set_max": 40,
            "sessions_per_week": 3,
            "equipment": ["band"],
            "joints": [],
        },
    )
    assert onboard.status_code == 200
    body = onboard.json()
    assert body["mode"] == "NORMAL"
    assert body["medical_pause"] is False
    assert body["morning_checkin_pending"] is False
    assert body["workout"]["type"] == "DAY_A"
    assert body["guides"]["classic_pushups"]["purpose"]
    assert body["zones"] == []
    assert body["extra_zones"]
    assert body["est_minutes"] >= 5
    assert any(step["is_main"] for step in body["workout"]["steps"])
    sets = next(step["sets"] for step in body["workout"]["steps"] if step["is_main"])

    current = await http.get("/api/workout/current", headers=headers)
    assert current.status_code == 200
    assert current.json()["workout"]["type"] == "DAY_A"

    done = await http.post(
        "/api/workout/complete",
        headers=headers,
        json={"effort": "comfortable", "actual_sets": sets, "pain_by_zone": {}},
    )
    assert done.status_code == 200
    done_body = done.json()
    assert done_body["headline"] == "Отличная тренировка!"
    assert done_body["microcycle_day"] == "B"
    assert done_body["rules"] == []
    assert done_body["next_workout_at"]

    nxt = await http.get("/api/workout/current", headers=headers)
    assert nxt.json()["workout"]["type"] == "DAY_B"
    assert nxt.json()["microcycle_day"] == "B"

    checkin = await http.post(
        "/api/checkin/morning",
        headers=headers,
        json={"pain_score": 0, "stiffness_worse": True, "affected_joints": []},
    )
    assert checkin.status_code == 200
    checkin_body = checkin.json()
    assert "RULE_0B_YELLOW_JOINT" in checkin_body["rules"]
    before = datetime.fromisoformat(done_body["next_workout_at"])
    after = datetime.fromisoformat(checkin_body["next_workout_at"])
    assert after - before == timedelta(hours=24)
    assert checkin_body["morning_checkin_due_at"] is None

    history = await http.get("/api/history", headers=headers)
    assert history.status_code == 200
    sessions = history.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["actual_sets"] == sets
    assert sessions[0]["headline"] == "Отличная тренировка!"
    assert sessions[0]["mode"] == "NORMAL"
    assert sessions[0]["microcycle_day"] == "A"

    exported = await http.get("/api/profile/export", headers=headers)
    assert exported.status_code == 200
    payload = exported.json()
    assert payload["telegram_id"] == telegram_id
    assert payload["profile"]["baseline_1set_max"] == 20
    assert payload["state"]["microcycle_day"] == "B"
    assert payload["checkins"][0]["session_id"] == sessions[0]["id"]
    assert payload["checkins"][0]["stiffness_worse"] is True

    patched = await http.patch(
        "/api/me/settings",
        headers=headers,
        json={"notifications_enabled": False, "timezone": "Europe/Moscow"},
    )
    assert patched.status_code == 200
    assert patched.json()["notifications_enabled"] is False
    assert patched.json()["timezone"] == "Europe/Moscow"
    again = await http.get("/api/profile/export", headers=headers)
    assert again.json()["profile"]["timezone"] == "Europe/Moscow"
    assert again.json()["timezone"] == "Europe/Moscow"

    bad_tz = await http.patch(
        "/api/me/settings",
        headers=headers,
        json={"timezone": "Not/AZone"},
    )
    assert bad_tz.status_code == 422


async def test_complete_blocked_during_medical_pause(api):
    http, ids = api
    telegram_id = 910040
    ids.append(telegram_id)
    headers = _headers(telegram_id)
    unlocked = await http.post("/api/auth/unlock", headers=headers, json={"password": PASSWORD})
    assert unlocked.status_code == 200
    onboard = await http.post(
        "/api/onboarding",
        headers=headers,
        json={
            "baseline_1set_max": 20,
            "goal_1set_max": 40,
            "sessions_per_week": 3,
            "pain_score": 4,
        },
    )
    assert onboard.status_code == 200
    assert onboard.json()["medical_pause"] is True
    assert onboard.json()["workout"]["type"] == "MEDICAL_PAUSE"
    assert onboard.json()["morning_checkin_pending"] is True
    blocked = await http.post(
        "/api/workout/complete",
        headers=headers,
        json={"effort": "comfortable"},
    )
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "medical_pause"}
