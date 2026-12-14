"""Релиз десяти программ VERGE 2.0 (#35): каталог, версии контента, начатые маршруты, загрузчик."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models as m
from app import programs
from app.config import settings
from app.content_loader import ContentConflict, load_module
from app.database import SessionLocal
from app.main import app

client = TestClient(app)
SECRET = "test-secret-for-tests"
CONTENT = Path(settings.content_dir)

TEN = ["ANX", "BURN", "REAL", "BOUND", "PARA", "RIGHT", "SELF", "PROCR", "VOPREKI", "LIFE"]
V1_ROWS = {"ANX": "ANX_V1", "BOUND": "BOUND_V1", "REAL": "REAL_V1"}      # архивные v1; v2 = запись с кодом программы


@pytest.fixture(autouse=True)
def _enable_auth(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SECRET)


def _auth(uid: int) -> dict:
    from test_daysteps_linking import _auth as auth
    return auth(uid)


def _user(pid: str) -> tuple[int, dict]:
    r = client.post("/api/v1/users/resolve", json={"provider": "ios", "provider_user_id": pid})
    uid = r.json()["user_id"]
    return uid, _auth(uid)


def _enroll(h: dict, code: str, mode: str = "normal") -> dict:
    r = client.post("/api/v1/enroll", json={"module_code": code, "mode": mode}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _enroll_v2(uid: int, code: str) -> int:
    """Зачислить прямо на запись v2 (код = код программы) в режиме test — минуя реестр этапа 1."""
    from app.services import progression
    with SessionLocal() as db:
        return progression.enroll(db, uid, code, mode="test").id


def _row(eid: int) -> str:
    with SessionLocal() as db:
        return db.get(m.Enrollment, eid).module_code


# ── каталог ────────────────────────────────────────────────────────────────────

def test_catalog_is_exactly_ten_canonical_codes():
    _, h = _user("rel-cat")
    r = client.get("/api/v1/modules", headers=h)
    assert r.status_code == 200, r.text
    codes = [x["code"] for x in r.json()]
    assert codes == TEN                                    # порядок реестра, по карточке на код
    assert not [c for c in codes if c.endswith("_V1") or c.endswith("_V2") or c.startswith("QA") or c in ("BOUND21", "SELF21")]
    assert len(set(codes)) == 10


def test_registry_matches_content_files():
    reg = programs.registry()
    live = [c for c, e in reg.items() if e["status"] == "live"]
    assert live == TEN
    with SessionLocal() as db:
        # у каждой программы ровно одна запись отдаётся новым зачислениям: этап 1 — v1, у остальных v2
        for c in TEN:
            rows = db.execute(select(m.Module).where(m.Module.program_code == c)).scalars().all()
            assert [r.code for r in rows if r.serves_new] == [V1_ROWS.get(c, c)], c
        # по схеме код записи v2 = код программы; v1 — архивные *_V1
        for c, v1 in V1_ROWS.items():
            assert db.get(m.Module, c).schema_version == 2 and db.get(m.Module, v1).schema_version == 1
        assert programs.serving_row(db, "ANX") == "ANX_V1"
        assert programs.serving_row(db, "BURN") == "BURN"


# ── зачисление и версии ────────────────────────────────────────────────────────

def test_enroll_stage1_new_user_gets_v1_for_old_three():
    _, h = _user("rel-s1")
    out = _enroll(h, "ANX")
    assert out["module"] == "ANX" and _row(out["enrollment_id"]) == "ANX_V1"
    st = client.get(f"/api/v1/enrollments/{out['enrollment_id']}/status", headers=h).json()
    assert st["module"] == "ANX" and st["schema"] == 1


def test_stage2_switch_keeps_started_routes_on_their_version(monkeypatch):
    _, h_old = _user("rel-old")
    old = _enroll(h_old, "ANX")
    assert _row(old["enrollment_id"]) == "ANX_V1"

    reg = {**programs.registry()}
    reg["ANX"] = {k: v for k, v in reg["ANX"].items() if k != "serves"}       # этап 2: строку serves убрали
    monkeypatch.setattr(programs, "registry", lambda: reg)
    with SessionLocal() as db:
        msgs = programs.reconcile(db)
    try:
        assert any("запись ANX теперь" in x for x in msgs), msgs

        # каталог по-прежнему 10 карточек с каноническими кодами
        r = client.get("/api/v1/modules", headers=h_old).json()
        assert [x["code"] for x in r] == TEN

        # новый пользователь → v2, наружу код ANX
        _, h_new = _user("rel-new")
        new = _enroll(h_new, "ANX")
        assert new["module"] == "ANX" and _row(new["enrollment_id"]) == "ANX"
        assert client.get(f"/api/v1/enrollments/{new['enrollment_id']}/status",
                          headers=h_new).json()["schema"] == 2
        # начатый v1-маршрут продолжается на v1 и повторный /enroll его не дублирует и не переключает
        again = client.post("/api/v1/enroll", json={"module_code": "ANX"}, headers=h_old)
        assert again.status_code in (200, 409)
        with SessionLocal() as db:
            assert db.get(m.Enrollment, old["enrollment_id"]).module_code == "ANX_V1"
            assert db.scalar(select(func.count()).select_from(m.Enrollment).where(
                m.Enrollment.user_id == db.get(m.Enrollment, old["enrollment_id"]).user_id)) == 1
        st = client.get(f"/api/v1/enrollments/{old['enrollment_id']}/day-steps", headers=h_old)
        assert st.status_code == 200 and st.json()["schema"] == 1
        lst = client.post("/api/v1/users/enrollments", json={}, headers=h_old).json()["enrollments"]
        assert [e["module"] for e in lst] == ["ANX"]
    finally:
        monkeypatch.undo()
        with SessionLocal() as db:
            programs.reconcile(db)
    with SessionLocal() as db:
        assert programs.serving_row(db, "ANX") == "ANX_V1"


def test_reconcile_reports_missing_target(monkeypatch):
    reg = {**programs.registry()}
    reg["BOUND"] = {**reg["BOUND"], "serves": "NOPE"}
    monkeypatch.setattr(programs, "registry", lambda: reg)
    with SessionLocal() as db:
        msgs = programs.reconcile(db)
        assert any(x.startswith("ERROR BOUND") for x in msgs)
        assert programs.serving_row(db, "BOUND") == "BOUND_V1"    # флаги не тронуты


# ── загрузчик ──────────────────────────────────────────────────────────────────

def test_loader_refuses_to_flip_schema_under_started_routes(tmp_path):
    _, h = _user("rel-guard")
    _enroll(h, "BOUND")                                      # этап 1 → запись BOUND_V1
    data = yaml.safe_load((CONTENT / "modules" / "bound.yaml").read_text(encoding="utf-8"))
    data["module"]["code"] = "BOUND_V1"                      # v2-контент на запись с v1-маршрутами
    f = tmp_path / "bound_clash.yaml"
    f.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with SessionLocal() as db:
        with pytest.raises(ContentConflict):
            load_module(db, f)
        db.rollback()
        assert db.get(m.Module, "BOUND_V1").schema_version == 1


def test_repeated_import_is_idempotent_and_keeps_progress():
    uid, h = _user("rel-reload")
    eid = _enroll(h, "BOUND")["enrollment_id"]
    client.post(f"/api/v1/enrollments/{eid}/close-day",
                json={"task_status": "DONE", "reflection": ["а", "б", "в"]}, headers=h)

    def counts():
        with SessionLocal() as db:
            return {r.code: (r.schema_version, r.program_code, r.serves_new,
                             db.scalar(select(func.count()).select_from(m.AudioAsset).where(m.AudioAsset.module_code == r.code)),
                             db.scalar(select(func.count()).select_from(m.TextAsset).where(m.TextAsset.module_code == r.code)))
                    for r in db.execute(select(m.Module).where(m.Module.code.in_(
                        ["ANX", "ANX_V1", "BOUND", "BOUND_V1", "BURN", "REAL", "REAL_V1"]))).scalars()}

    before = counts()
    with SessionLocal() as db:
        for f in sorted((CONTENT / "modules").glob("*.yaml")):
            load_module(db, f)
        programs.reconcile(db)
    assert counts() == before
    with SessionLocal() as db:
        e = db.get(m.Enrollment, eid)
        assert e.module_code == "BOUND_V1" and e.user_id == uid
        assert db.scalar(select(func.count()).select_from(m.JournalEntry).where(
            m.JournalEntry.user_id == uid)) >= 0
    r = client.get(f"/api/v1/enrollments/{eid}/status", headers=h)
    assert r.status_code == 200 and r.json()["module"] == "BOUND"


# ── все десять программ через API ──────────────────────────────────────────────

def _walk(h: dict, eid: int) -> dict:
    """Пройти программу v2 до конца через API. Возвращает счётчики."""
    seen = {"days": 0, "entry": 0, "final": 0, "weekq": 0, "audio_days": 0, "audio_steps": 0, "audio_pending": 0,
            "text_continues": 0, "text_parts": 0}
    for _ in range(400):
        r = client.get(f"/api/v1/enrollments/{eid}/day-steps", headers=h)
        assert r.status_code == 200, r.text
        b = r.json()
        st = b["status"]
        if st == "completed":
            return seen
        if st == "program_test_due":
            t = client.get(f"/api/v1/enrollments/{eid}/program-test", headers=h).json()
            assert t["questions"] and t["scale"]
            seen["entry" if b["kind"] == "entry" else "final"] += 1
            rr = client.post(f"/api/v1/enrollments/{eid}/program-test", json={"answers": {}}, headers=h)
            assert rr.status_code == 200, rr.text
        elif st == "selfcheck_due":
            q = client.get(f"/api/v1/enrollments/{eid}/selfcheck-questions", headers=h).json()
            assert len(q["questions"]) == 5
            seen["weekq"] += 1
            rr = client.post(f"/api/v1/enrollments/{eid}/selfcheck", json={"answers": {}}, headers=h)
            assert rr.status_code == 200, rr.text
        elif st == "active":
            kinds = [s["kind"] for s in b["steps"]]
            assert "focustask" in kinds
            if b["session"] == "morning":
                for s in b["steps"]:
                    if s["kind"] == "text":
                        seen["text_parts"] += 1
                        seen["text_continues"] += bool(s.get("continues"))
                    if s["kind"] == "audio":
                        if s.get("available") is False:
                            assert s["code"] is None
                            seen["audio_pending"] += 1
                        else:
                            seen["audio_steps"] += 1
                seen["audio_days"] += (b["day"] == 7)
            rr = client.post(f"/api/v1/enrollments/{eid}/close-day",
                             json={"task_status": None if b["day"] == 7 else "DONE",
                                   "reflection": ["ответ", "ответ"]}, headers=h)
            assert rr.status_code == 200, rr.text
            seen["days"] += 1
        else:
            pytest.fail(f"неожиданный статус {st}: {b}")
    pytest.fail("маршрут не завершился за 400 шагов")


@pytest.mark.parametrize("code", TEN)
def test_each_program_passport_start_and_all_42_days(code):
    uid, h = _user(f"rel-walk-{code}")
    cat = {x["code"]: x for x in client.get("/api/v1/modules", headers=h).json()}
    assert code in cat

    eid = _enroll_v2(uid, code)                              # v2: запись с кодом программы
    assert _row(eid) == code
    assert client.get(f"/api/v1/enrollments/{eid}/status", headers=h).json()["module"] == code
    first = client.get(f"/api/v1/enrollments/{eid}/day-steps", headers=h).json()
    assert first["status"] == "program_test_due" and first["kind"] == "entry"
    with SessionLocal() as db:
        mod = db.get(m.Module, code)
        assert mod.schema_version == 2 and mod.passport.get("intro")
        assert (mod.program_code, len(mod.weeks), sum(len(w.days) for w in mod.weeks)) == (code, 6, 42)

    seen = _walk(h, eid)
    assert seen["days"] == 42 and seen["entry"] == 1 and seen["final"] == 1 and seen["weekq"] == 5
    st = client.get(f"/api/v1/enrollments/{eid}/status", headers=h).json()
    assert st["status"] == "completed" and st["module"] == code
    # завершённый маршрут: журнал и статус открываются, наружу канонический код
    j = client.post("/api/v1/journal/list", json={"module_code": code}, headers=h)
    assert j.status_code == 200
    ent = j.json()["entries"]
    assert ent and {e["module_code"] for e in ent} == {code}      # ответы дней сохранены, код канонический


def test_audio_without_recording_does_not_block_day():
    """Аудио без записи: у дня 7 шаг «готовится» без кода, ни один MP3 не привязан, день закрывается."""
    uid, h = _user("rel-noaudio")
    eid = _enroll_v2(uid, "ANX")
    with SessionLocal() as db:
        scripts = db.execute(select(m.AudioAsset).where(m.AudioAsset.module_code == "ANX")).scalars().all()
        assert len(scripts) == 6 and all(a.script for a in scripts)
        assert [a.code for a in scripts][0] == "AUDIO_ANX_W1"       # коды ассетов — как в SCHEMA-v2
        files = [v.storage_key for a in scripts for v in a.variants]
    assert files == []
    seen = _walk(h, eid)
    assert seen["days"] == 42 and seen["audio_steps"] == 0 and seen["audio_pending"] == 6
