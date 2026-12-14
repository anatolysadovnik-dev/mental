"""Схема контента v2 (стандарт VERGE 2.0, задача #34): валидатор и загрузчик."""
from __future__ import annotations

import copy

import pytest
import yaml
from sqlalchemy import select

from app import models as m
from app import content_v2
from app.content_loader import check_module, load_module
from app.database import SessionLocal

from v2_sample import AGREE, sample  # noqa: E402


def test_sample_is_valid():
    assert check_module(sample()) == []


@pytest.mark.parametrize("mutate, expected", [
    (lambda d: d["weeks"][0]["days"][0]["reflection"].append("третий?"), "W1D1: рефлексий 3"),
    (lambda d: d["weeks"][0]["days"][1]["task"]["steps"].pop(), "W1D2: шагов задания 1"),
    (lambda d: d["weeks"][2].pop("week_questions"), "W3: нет week_questions"),
    (lambda d: d["weeks"][5].update(week_questions=d["weeks"][0]["week_questions"]),
     "W6: после недели 6 вопросов недели нет"),
    (lambda d: d["weeks"][1]["week_questions"]["questions"].pop(), "нужно ровно 5"),
    (lambda d: d["text_map"].pop(0), "W1D1: нет текстовой практики"),
    (lambda d: d["text_map"][0].update(parts=["a", "b", "c"]), "частей 3"),
    (lambda d: d["audio_map"].pop(), "W6D7: нет аудиопрактики"),
    (lambda d: d["weeks"][0]["days"][6].update(task={"steps": [{"text": "x"}]}), "в день 7 учебного задания нет"),
    (lambda d: d["program_test"].update(scale="nope"), "program_test.scale"),
    (lambda d: d["program_test"]["questions"].append({"id": "T1", "text": "дубль"}), "повторяющиеся id"),
    (lambda d: d["weeks"][0]["days"][0].update(quiz={"question": "?"}), "quiz — поле схемы v1"),
    (lambda d: d["blocks"][0].update(at="somewhere"), "at='somewhere'"),
    (lambda d: d["module"].update(code="anx"), "module.code"),
])
def test_validator_catches(mutate, expected):
    data = sample()
    mutate(data)
    issues = check_module(data)
    assert any(expected in i for i in issues), issues


def test_parse_day_range():
    assert content_v2.parse_day_range("1-2") == [1, 2]
    assert content_v2.parse_day_range(7) == [7]
    assert content_v2.parse_day_range("6-8") == []
    assert content_v2.parse_day_range("x") == []


def _load(tmp_path, data):
    f = tmp_path / f"{data['module']['code'].lower()}.yaml"
    f.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
    with SessionLocal() as db:
        return load_module(db, f)


def test_load_v2(tmp_path):
    assert _load(tmp_path, sample()) == "TESTV2"
    with SessionLocal() as db:
        mod = db.get(m.Module, "TESTV2")
        assert mod.schema_version == 2
        assert mod.program_test["scale"][0] == "Ни разу"
        assert [q["id"] for q in mod.program_test["questions"]][:2] == ["T1", "T2"]
        assert mod.blocks[0]["at"] == "before_start"
        assert len(mod.weeks) == 6

        w1 = next(w for w in mod.weeks if w.n == 1)
        assert w1.intro_screen == "Что будет на неделе 1"
        assert any(b["kind"] == "week_questions" for b in w1.blocks)
        d1 = next(d for d in w1.days if d.day_n == 1)
        assert d1.task_steps == [{"title": "Вспомните случай", "text": "Шаг 1 W1D1"},
                                 {"title": None, "text": "Шаг 2 W1D1"}]
        assert d1.task_subtasks[0].startswith("Вспомните случай\n")
        assert len(d1.reflection) == 2 and d1.quiz == {}

        survey = sorted(w1.selfcheck, key=lambda q: q.q_index)
        assert [q.kind for q in survey] == ["survey"] * 5
        assert [o["text"] for o in survey[0].options] == AGREE
        w6 = next(w for w in mod.weeks if w.n == 6)
        assert w6.selfcheck == [] and w6.zones == []

        t1 = next(t for t in mod.texts if t.code == "TEXT_TESTV2_W1_T1")
        assert t1.day_range == "1-2" and t1.variants[0].parts == ["Часть 1 W1T1", "Часть 2 W1T1"]
        t3 = next(t for t in mod.texts if t.code == "TEXT_TESTV2_W1_T3")
        assert t3.variants[0].parts == ["Одна часть на два дня W1"]
        a1 = next(a for a in mod.audio if a.week_n == 1)
        assert (a1.slot, a1.day_range) == ("FINAL", "7") and "[пауза 5 сек]" in a1.script
        assert a1.variants == []                                  # записи ещё нет — только сценарий


def test_reload_is_idempotent_and_text_edit_needs_no_migration(tmp_path):
    data = sample("TESTV2B")
    _load(tmp_path, data)
    edited = copy.deepcopy(data)
    edited["text_map"][0]["parts"][1] = "Исправленная вторая часть"
    edited["weeks"][0]["days"][0]["focus"] = "Новый фокус"
    _load(tmp_path, edited)
    with SessionLocal() as db:
        mod = db.get(m.Module, "TESTV2B")
        assert len(mod.texts) == 18 and len(mod.audio) == 6
        t = next(t for t in mod.texts if t.code == "TEXT_TESTV2B_W1_T1")
        assert t.variants[0].parts[1] == "Исправленная вторая часть"
        w1 = next(w for w in mod.weeks if w.n == 1)
        assert next(d for d in w1.days if d.day_n == 1).focus == "Новый фокус"
        assert db.execute(select(m.SelfcheckQuestion).join(m.ModuleWeek)
                          .where(m.ModuleWeek.module_code == "TESTV2B")).scalars().all().__len__() == 25


def test_invalid_v2_is_rejected(tmp_path):
    data = sample("TESTV2C")
    data["weeks"][0]["days"][0]["reflection"] = ["один?"]
    with pytest.raises(ValueError, match="TESTV2C не прошёл валидацию"):
        _load(tmp_path, data)


def test_v1_modules_untouched():
    """Модули v1 (ANX/BOUND/REAL из content/modules) грузятся как раньше и помечены schema 1."""
    with SessionLocal() as db:
        v1 = db.execute(select(m.Module).where(m.Module.code.in_(["ANX_V1", "BOUND_V1", "REAL_V1"]))).scalars().all()
        assert v1 and all(x.schema_version == 1 and x.program_test is None for x in v1)
