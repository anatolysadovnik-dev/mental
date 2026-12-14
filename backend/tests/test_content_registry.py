"""Реестр программ и контакты помощи (#66)."""
from __future__ import annotations

from pathlib import Path

import yaml

CONTENT = Path(__file__).resolve().parents[2] / "content"


def test_program_codes_unique_and_live_modules_exist():
    reg = yaml.safe_load((CONTENT / "programs.yaml").read_text(encoding="utf-8"))
    codes = [p["code"] for p in reg["programs"]]
    assert len(codes) == len(set(codes))
    # архивная версия программы (ANX_V1) — отдельная запись; в реестре ей соответствует module.program
    mods = [yaml.safe_load(f.read_text(encoding="utf-8"))["module"] for f in (CONTENT / "modules").glob("*.yaml")]
    modules = {x.get("program") or x["code"] for x in mods}
    rows = {x["code"] for x in mods}
    live = {p["code"] for p in reg["programs"] if p["status"] == "live"}
    assert live <= modules, f"live без модуля: {live - modules}"
    assert modules <= set(codes), f"модуль без записи в реестре: {modules - set(codes)}"
    for p in reg["programs"]:
        assert p["status"] in {"live", "ready", "review"}
        assert p["weeks"] in {3, 6}
        if p.get("serves"):
            assert p["serves"] in rows, f"{p['code']}: serves {p['serves']} — нет такой записи в content/modules"


def test_support_contacts_emergency_first_and_excluded_not_shown():
    sup = yaml.safe_load((CONTENT / "support.yaml").read_text(encoding="utf-8"))
    for country in sup["countries"].values():
        shown = [c for c in country["contacts"] if c["verified"]]
        assert shown and shown[0]["kind"] == "emergency"
        excluded = {e["phone"] for e in country.get("excluded", [])}
        assert not excluded & {c.get("phone") for c in country["contacts"]}
