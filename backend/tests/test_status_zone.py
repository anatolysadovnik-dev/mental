"""В /status старые iOS-клиенты получают только известные зоны."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import models as m
from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.services import progression
from test_daysteps_linking import SECRET, _auth

client = TestClient(app)


@pytest.fixture(autouse=True)
def _enable_auth(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", SECRET)


def test_status_hides_unrecognized_zone_from_older_ios():
    with SessionLocal() as db:
        u = m.User(preferred_language="ru", timezone="Europe/Kyiv")
        db.add(u); db.commit()
        e = progression.enroll(db, u.id, "BOUND", mode="test")
        db.add(m.SelfcheckResult(enrollment_id=e.id, week_n=1, core_score=0, zone="UNKNOWN",
                                 triggered_criticals=[], flags={}))
        db.add(m.SelfcheckResult(enrollment_id=e.id, week_n=2, core_score=5, zone="GREEN",
                                 triggered_criticals=[], flags={}))
        db.commit()
        uid, eid = u.id, e.id
    r = client.get(f"/api/v1/enrollments/{eid}/status", headers=_auth(uid))
    assert r.status_code == 200
    assert r.json()["weeks"] == [{"week": 2, "zone": "GREEN"}]
