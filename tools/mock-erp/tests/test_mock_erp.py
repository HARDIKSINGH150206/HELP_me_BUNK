"""Mock ERP behaviour the sync tests rely on (P4-01; ARCHITECTURE §17; DECISIONS A-44).

Each test names the SRS requirement whose verification it makes possible.
"""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from main import FIXTURES, MOCK_PASSWORD

USER = "TEST0001"
STUDENT_ID = 2001
DETAILS = "/api/student/getStudentDetailsBasedOnAuidAndStrudentId"
CALENDAR = "/api/academic/timeTableDetailsOfStudentOrEmployeeForMobile"


def fixture(scenario: str, name: str) -> Any:
    return json.loads((FIXTURES / scenario / name).read_text())


async def login(erp: httpx.AsyncClient, user: str = USER, password: str = MOCK_PASSWORD) -> str:
    resp = await erp.post("/api/authenticate", json={"username": user, "password": password})
    assert resp.status_code == 200, resp.text
    token: str = resp.json()["data"]["token"]
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def attendance(erp: httpx.AsyncClient, token: str, sem: int = 5) -> httpx.Response:
    return await erp.get(f"/api/student/{STUDENT_ID}/attendance/{sem}", headers=bearer(token))


async def configure(erp: httpx.AsyncClient, **body: Any) -> None:
    resp = await erp.post("/__admin/config", json=body)
    assert resp.status_code == 200, resp.text


async def test_login(erp: httpx.AsyncClient) -> None:  # ERP-03
    resp = await erp.post("/api/authenticate", json={"username": USER, "password": MOCK_PASSWORD})
    body = resp.json()
    assert (resp.status_code, body["status"], body["success"]) == (200, 200, True)
    assert body["data"]["userId"] == fixture("normal", "authenticate.json")["data"]["userId"]
    assert body["data"]["token"] != (await login(erp))  # a fresh token per login


async def test_wrong_password_is_401(erp: httpx.AsyncClient) -> None:  # ERP-05
    resp = await erp.post("/api/authenticate", json={"username": USER, "password": "wrong"})
    assert resp.status_code == 401
    # The real ERP's shape (ERP-CONTRACT §3.1), not the data wrapper.
    body = resp.json()
    assert set(body) == {"details", "message", "timestamp"}
    assert all(isinstance(value, str) for value in body.values())
    datetime.fromisoformat(body["timestamp"])


async def test_full_chain_serves_the_fixtures(erp: httpx.AsyncClient) -> None:  # ERP-03, SYNC-04
    token = await login(erp)
    details = await erp.get(DETAILS, params={"auid": USER}, headers=bearer(token))
    assert details.json() == fixture("normal", "student-details.json")
    sem = details.json()["data"][0]["current_sem"]
    assert (await attendance(erp, token, sem)).json() == fixture(
        "normal", "attendance-summary.json"
    )
    for month in (9, 10, 11, 12):
        resp = await erp.get(
            CALENDAR,
            params={"student_id": STUDENT_ID, "year": 2026, "month": month},
            headers=bearer(token),
        )
        assert resp.json() == fixture("normal", f"calendar-month-2026-{month:02d}.json")


@pytest.mark.parametrize(("year", "month", "days"), [(2027, 2, 28), (2028, 2, 29), (2026, 8, 31)])
async def test_unpublished_month_has_empty_days(  # SYNC-04 (ERP-CONTRACT §3.6)
    erp: httpx.AsyncClient, year: int, month: int, days: int
) -> None:
    token = await login(erp)
    resp = await erp.get(
        CALENDAR,
        params={"student_id": STUDENT_ID, "year": year, "month": month},
        headers=bearer(token),
    )
    assert resp.json() == {"data": [[] for _ in range(days)], "status": 200, "success": True}


async def test_data_calls_need_a_valid_token(erp: httpx.AsyncClient) -> None:  # ERP-08
    for headers in ({}, bearer("not-issued"), {"Authorization": "Basic x"}):
        resp = await erp.get(f"/api/student/{STUDENT_ID}/attendance/5", headers=headers)
        assert resp.status_code == 401


async def test_wrong_student_or_semester_is_404(erp: httpx.AsyncClient) -> None:  # SYNC-04
    token = await login(erp)
    assert (await attendance(erp, token, sem=6)).status_code == 404
    resp = await erp.get("/api/student/9999/attendance/5", headers=bearer(token))
    assert resp.status_code == 404


async def test_auid_other_than_the_login_gives_no_student(  # ERP-03 (ERP-CONTRACT §3.2)
    erp: httpx.AsyncClient,
) -> None:
    token = await login(erp)
    resp = await erp.get(DETAILS, params={"auid": "TEST9999"}, headers=bearer(token))
    assert resp.json()["data"] == []


async def test_scenario_per_user_and_default(erp: httpx.AsyncClient) -> None:  # SYNC-04, 6.3
    assert (await erp.post("/__admin/users", json={"TEST0002": "invalid-data"})).status_code == 200
    normal = await attendance(erp, await login(erp))
    invalid = await attendance(erp, await login(erp, "TEST0002"))
    assert normal.json() == fixture("normal", "attendance-summary.json")
    assert invalid.json() == fixture("invalid-data", "attendance-summary.json")

    await configure(erp, default_scenario="changed-shape")
    changed = await attendance(erp, await login(erp, "TEST0003"))
    assert "attended" in changed.json()["data"]["details"][0]


async def test_unknown_scenario_is_rejected(erp: httpx.AsyncClient) -> None:
    assert (await erp.post("/__admin/config", json={"default_scenario": "nope"})).status_code == 422
    assert (await erp.post("/__admin/users", json={USER: "nope"})).status_code == 422


async def test_503_for_the_next_three_requests(erp: httpx.AsyncClient) -> None:  # SYNC-06
    await configure(erp, fault={"kind": "status", "status": 503, "times": 3})
    for _ in range(3):
        resp = await erp.post(
            "/api/authenticate", json={"username": USER, "password": MOCK_PASSWORD}
        )
        assert resp.status_code == 503
        assert resp.json() == {"data": None, "status": 503, "success": False}
    await login(erp)  # the fault cleared itself
    stats = (await erp.get("/__admin/stats")).json()
    assert stats["requests"]["authenticate"] == {"200": 1, "503": 3}
    assert stats["fault"] is None


async def test_429_has_retry_after(erp: httpx.AsyncClient) -> None:  # SYNC-06
    await configure(erp, fault={"kind": "status", "status": 429})
    resp = await erp.post("/api/authenticate", json={"username": USER, "password": MOCK_PASSWORD})
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "30"


@pytest.mark.parametrize("status", [401, 403])
async def test_fault_on_data_calls_only(  # ERP-08, SYNC-06 (ERP_FORBIDDEN)
    erp: httpx.AsyncClient, status: int
) -> None:
    await configure(erp, fault={"kind": "status", "status": status, "target": "data"})
    token = await login(erp)  # login still works
    assert (await attendance(erp, token)).status_code == status


async def test_fault_on_one_route(erp: httpx.AsyncClient) -> None:  # SYNC-06
    await configure(erp, fault={"kind": "status", "status": 500, "target": "calendar_month"})
    token = await login(erp)
    assert (await attendance(erp, token)).status_code == 200
    resp = await erp.get(
        CALENDAR,
        params={"student_id": STUDENT_ID, "year": 2026, "month": 10},
        headers=bearer(token),
    )
    assert resp.status_code == 500


async def test_unknown_fault_target_is_rejected(erp: httpx.AsyncClient) -> None:
    resp = await erp.post(
        "/__admin/config", json={"fault": {"kind": "status", "target": "courses"}}
    )
    assert resp.status_code == 422


async def test_slow_responses(erp: httpx.AsyncClient) -> None:  # SYNC-08 (timeouts)
    token = await login(erp)
    await configure(erp, fault={"kind": "slow", "delay_s": 0.2, "target": "data"})
    loop = asyncio.get_running_loop()
    start = loop.time()
    resp = await attendance(erp, token)
    assert resp.status_code == 200
    assert loop.time() - start >= 0.2


async def test_instant_token_expiry(erp: httpx.AsyncClient) -> None:  # ERP-07, ERP-08
    await configure(erp, token_ttl_s=0)
    token = await login(erp)
    assert (await attendance(erp, token)).status_code == 401


async def test_expire_tokens_mid_sync(erp: httpx.AsyncClient) -> None:  # ERP-07
    token = await login(erp)
    assert (await attendance(erp, token)).status_code == 200
    assert (await erp.post("/__admin/expire-tokens")).json() == {"expired": 1}
    assert (await attendance(erp, token)).status_code == 401


async def test_max_concurrent_is_recorded(erp: httpx.AsyncClient) -> None:  # SYNC-07, PERF-04
    token = await login(erp)
    await configure(erp, fault={"kind": "slow", "delay_s": 0.2, "target": "data"})
    await asyncio.gather(*(attendance(erp, token) for _ in range(4)))
    stats = (await erp.get("/__admin/stats")).json()
    assert stats["max_concurrent"] == 4
    assert stats["in_flight"] == 0
    assert stats["requests"]["attendance"] == {"200": 4}


async def test_reset(erp: httpx.AsyncClient) -> None:
    await configure(erp, default_scenario="labs", token_ttl_s=0, fault={"kind": "status"})
    await erp.post("/__admin/users", json={USER: "labs"})
    defaults = (await erp.post("/__admin/reset")).json()
    assert defaults == {
        "default_scenario": "normal",
        "token_ttl_s": 3600.0,
        "fault": None,
        "users": {},
    }
    assert (await attendance(erp, await login(erp))).status_code == 200


async def test_unknown_path_is_wrapped_404(erp: httpx.AsyncClient) -> None:
    resp = await erp.get("/api/student/marks")
    assert resp.status_code == 404
    assert resp.json()["success"] is False


def test_every_scenario_has_every_file() -> None:  # P1-07 fixtures, as the mock loads them
    names = {"authenticate.json", "student-details.json", "attendance-summary.json"}
    for folder in (p for p in Path(FIXTURES).iterdir() if p.is_dir()):
        files = {f.name for f in folder.glob("*.json")}
        assert names <= files, folder.name
        assert any(f.startswith("calendar-month-") for f in files), folder.name
