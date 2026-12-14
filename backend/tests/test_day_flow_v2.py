"""Прохождение программы схемы v2 через API (задача #36): тесты программы, шаги дня,
части текстовой практики, вопросы недели без зон."""
from __future__ import annotations

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models as m
from app.config import settings
from app.content_loader import load_module
from app.database import SessionLocal
from app.main import app
from v2_sample import AGREE, sample

client = TestClient(app)
SECRET = "test-secret-for-tests"
CODE = "FLOWV2"


@pytest.fixture(autouse=True)
def _enable_auth(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SECRET)


@pytest.fixture(scope="module", autouse=True)
def _module(tmp_path_factory):
    data = sample(CODE)
    data["blocks"].append({"kind": "outro", "title": "После программы", "text": "Спасибо", "at": "after_finish"})
    data["weeks"][0]["blocks"] = [
        {"kind": "week_start", "title": "Начало недели", "text": "Привет", "at": "week_start"},
        {"kind": "week_end", "title": "Короткое завершение недели", "text": "Итог", "at": "week_end"}]
    data["weeks"][0]["days"][6]["blocks"] = [
        {"kind": "after_audio", "title": "После аудио — для себя", "text": "…", "at": "after_audio"}]
    f = tmp_path_factory.mktemp("v2") / "flowv2.yaml"
    f.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    with SessionLocal() as db:
        load_module(db, f)


def _auth(uid: int) -> dict:
    from test_daysteps_linking import _auth as auth
    return auth(uid)


def _start(pid: str) -> tuple[int, int, dict]:
    r = client.post("/api/v1/users/resolve", json={"provider": "ios", "provider_user_id": pid})
    uid = r.json()["user_id"]
    h = _auth(uid)
    r = client.post("/api/v1/enroll", json={"module_code": CODE, "mode": "test"}, headers=h)
    assert r.status_code == 200, r.text
    return uid, r.json()["enrollment_id"], h


def _steps(eid, h):
    r = client.get(f"/api/v1/enrollments/{eid}/day-steps", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _close(eid, h, **extra):
    payload = {"task_status": "DONE", "reflection": ["ответ 1", "ответ 2"], **extra}
    r = client.post(f"/api/v1/enrollments/{eid}/close-day", json=payload, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _pass_entry(eid, h):
    r = client.post(f"/api/v1/enrollments/{eid}/program-test", json={"answers": {}}, headers=h)
    assert r.status_code == 200, r.text


def test_entry_test_comes_first():
    uid, eid, h = _start("v2-entry")
    body = _steps(eid, h)
    assert body["status"] == "program_test_due" and body["kind"] == "entry" and body["steps"] == []

    t = client.get(f"/api/v1/enrollments/{eid}/program-test", headers=h).json()
    assert t["kind"] == "entry" and len(t["questions"]) == 10
    assert t["scale"][0] == "Ни разу"
    assert [b["kind"] for b in t["blocks"]] == ["safety"]          # before_start

    with pytest.raises(ValueError, match="входной тест"):
        client.post(f"/api/v1/enrollments/{eid}/open-day", headers=h)

    r = client.post(f"/api/v1/enrollments/{eid}/program-test",
                    json={"answers": {"T1": 0, "T2": 4}}, headers=h)
    assert r.status_code == 200 and r.json()["next"]["status"] == "active"
    assert _steps(eid, h)["status"] == "active"
    with SessionLocal() as db:
        res = db.execute(select(m.ProgramTestResult).where(
            m.ProgramTestResult.enrollment_id == eid)).scalar_one()
        assert (res.kind, res.answers) == ("entry", {"T1": 0, "T2": 4})
    # второй раз тест уже не ждут
    assert client.get(f"/api/v1/enrollments/{eid}/program-test", headers=h).status_code == 409


def test_program_test_rejects_bad_answers():
    _, eid, h = _start("v2-bad")
    r = client.post(f"/api/v1/enrollments/{eid}/program-test", json={"answers": {"T1": 9}}, headers=h)
    assert r.status_code == 422
    r = client.post(f"/api/v1/enrollments/{eid}/program-test", json={"answers": {"X": 0}}, headers=h)
    assert r.status_code == 422


def test_day_steps_v2_shape_and_text_parts():
    _, eid, h = _start("v2-days")
    _pass_entry(eid, h)

    # день 1, утро: блок начала недели → фокус + 2 шага → текст «часть 1 из 2»
    b = _steps(eid, h)
    assert b["schema"] == 2 and b["session"] == "morning" and b["day"] == 1
    kinds = [s["kind"] for s in b["steps"]]
    assert kinds == ["info", "focustask", "text"]
    assert b["steps"][0]["block_kind"] == "week_start"
    ft = b["steps"][1]
    assert [s["text"] for s in ft["task"]["steps"]] == ["Шаг 1 W1D1", "Шаг 2 W1D1"]
    assert "Шаг 1." in ft["text"] and ft["asks_status"] is False
    tx = b["steps"][2]
    assert (tx["part"], tx["parts_total"], tx["continues"], tx["label"]) == (1, 2, False, "Часть 1 из 2")

    # вечер: статус задания + 2 рефлексии, без квиза
    client.post(f"/api/v1/enrollments/{eid}/open-day", headers=h)
    ev = _steps(eid, h)
    assert [s["kind"] for s in ev["steps"]] == ["focustask", "free_text", "free_text"]
    assert ev["steps"][0]["asks_status"] is True
    _close(eid, h)

    # день 2: вторая часть, вчерашняя — первая
    tx = next(s for s in _steps(eid, h)["steps"] if s["kind"] == "text")
    assert (tx["part"], tx["previous_part"], tx["label"]) == (2, 1, "Часть 2 из 2")
    r = client.get(f"/api/v1/text/{tx['code']}/resolve")
    assert r.json()["parts"] == ["Часть 1 W1T1", "Часть 2 W1T1"]

    for _ in range(2, 6):                                         # дни 2–5
        _close(eid, h)
    # день 6: одна часть на пару 5–6 → «продолжаем вчерашнюю»
    b6 = _steps(eid, h)
    assert b6["day"] == 6
    tx = next(s for s in b6["steps"] if s["kind"] == "text")
    assert (tx["continues"], tx["label"]) == (True, "Продолжаем вчерашнюю практику")
    _close(eid, h)

    # день 7: только фокус (без задания и текста), вечер — 2 рефлексии и итог недели
    b7 = _steps(eid, h)
    assert b7["day"] == 7
    # аудио недели без записи (#35): шаг «готовится» без кода, дальше блок после аудио
    assert [s["kind"] for s in b7["steps"]] == ["focustask", "audio", "info"]
    assert (b7["steps"][1]["code"], b7["steps"][1]["available"]) == (None, False)
    assert b7["steps"][0]["task"]["steps"] == []
    client.post(f"/api/v1/enrollments/{eid}/open-day", headers=h)
    ev7 = _steps(eid, h)
    assert [s["kind"] for s in ev7["steps"]] == ["free_text", "free_text", "info"]
    assert ev7["steps"][-1]["block_kind"] == "week_end"
    assert _close(eid, h, task_status=None)["status"] == "selfcheck_due"
    due = _steps(eid, h)
    assert (due["status"], due["schema"]) == ("selfcheck_due", 2)


def test_week_questions_without_zones_and_final_test():
    _, eid, h = _start("v2-full")
    _pass_entry(eid, h)
    for week in range(1, 7):
        for _ in range(7):
            _close(eid, h)
        if week < 6:
            q = client.get(f"/api/v1/enrollments/{eid}/selfcheck-questions", headers=h).json()
            assert len(q["questions"]) == 5 and q["questions"][0]["options"] == AGREE
            assert q["morning_markers"] == [] and q["evening_markers"] == []
            assert q["schema"] == 2 and q["title"] == "Пять вопросов недели"
            r = client.post(f"/api/v1/enrollments/{eid}/selfcheck",
                            json={"answers": {"1": 4, "2": 0}}, headers=h)
            assert r.status_code == 200, r.text
            assert r.json()["zone"] is None and r.json()["next"]["week"] == week + 1

    # после недели 6 — финальный тест вместо вопросов недели
    b = _steps(eid, h)
    assert (b["status"], b["kind"]) == ("program_test_due", "final")
    t = client.get(f"/api/v1/enrollments/{eid}/program-test", headers=h).json()
    assert t["kind"] == "final" and [x["kind"] for x in t["blocks"]] == ["outro"]
    r = client.post(f"/api/v1/enrollments/{eid}/program-test", json={"answers": {"T1": 1}}, headers=h)
    assert r.json()["next"]["status"] == "completed"
    assert _steps(eid, h)["status"] == "completed"

    st = client.get(f"/api/v1/enrollments/{eid}/status", headers=h).json()
    assert st["schema"] == 2 and st["status"] == "completed"
    assert [w["zone"] for w in st["weeks"]] == [None] * 5
    with SessionLocal() as db:
        saved = db.execute(select(m.SelfcheckResult).where(
            m.SelfcheckResult.enrollment_id == eid).order_by(m.SelfcheckResult.week_n)).scalars().all()
        assert saved[0].answers == {"1": 4, "2": 0}
        kinds = {r.kind for r in db.execute(select(m.ProgramTestResult).where(
            m.ProgramTestResult.enrollment_id == eid)).scalars()}
        assert kinds == {"entry", "final"}


def test_v1_day_unchanged():
    """BOUND (v1): шаги как раньше — квиз/3 рефлексии на месте, schema 1, тестов программы нет."""
    r = client.post("/api/v1/users/resolve", json={"provider": "ios", "provider_user_id": "v1-check"})
    uid = r.json()["user_id"]
    h = _auth(uid)
    eid = client.post("/api/v1/enroll", json={"module_code": "BOUND"}, headers=h).json()["enrollment_id"]
    b = _steps(eid, h)
    assert b["status"] == "active" and b["schema"] == 1 and "task_steps" not in b
    assert client.get(f"/api/v1/enrollments/{eid}/program-test", headers=h).status_code == 409
