"""Отчёт «какие программы на какой версии» (#35): код в каталоге, запись в БД, схема, недели/дни,
готовность аудио, сколько маршрутов идёт на записи.

    cd backend && python -m scripts.release_report
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models as m
from app import programs


def rows(db: Session) -> list[dict]:
    out = []
    reg = programs.registry()
    mods = db.execute(select(m.Module)).scalars().all()
    order = {c: i for i, c in enumerate(reg)}
    mods.sort(key=lambda x: (order.get(x.program_code or x.code, 99), x.code))
    for x in mods:
        weeks = db.scalar(select(func.count()).select_from(m.ModuleWeek).where(m.ModuleWeek.module_code == x.code)) or 0
        wids = [w for (w,) in db.execute(select(m.ModuleWeek.id).where(m.ModuleWeek.module_code == x.code)).all()]
        days = db.scalar(select(func.count()).select_from(m.ModuleDay).where(m.ModuleDay.week_id.in_(wids))) if wids else 0
        assets = db.execute(select(m.AudioAsset).where(m.AudioAsset.module_code == x.code)).scalars().all()
        with_file = sum(1 for a in assets if a.variants)
        scripts = sum(1 for a in assets if (a.script or "").strip())
        started = db.scalar(select(func.count()).select_from(m.Enrollment).where(m.Enrollment.module_code == x.code)) or 0
        prog = x.program_code or x.code
        in_catalog = x in programs.catalog(db)
        out.append({
            "program": prog, "row": x.code, "schema": x.schema_version, "version": x.content_version,
            "weeks": weeks, "days": days, "audio": len(assets), "audio_files": with_file, "audio_scripts": scripts,
            "serves_new": bool(x.serves_new), "in_catalog": in_catalog, "enrollments": started,
            "registry": (reg.get(prog) or {}).get("status", "—"),
        })
    return out


def print_report(db: Session) -> None:
    print("=== ПРОГРАММЫ И ВЕРСИИ КОНТЕНТА ===")
    print(f"{'программа':9} {'запись':8} {'схема':5} {'версия':7} {'нед×дн':7} {'аудио (файл/сценарий/всего)':28} "
          f"{'новым':6} {'каталог':8} {'маршрутов':9} реестр")
    for r in rows(db):
        print(f"{r['program']:9} {r['row']:8} v{r['schema']:<4} {r['version']:7} {r['weeks']}×{r['days'] // max(r['weeks'], 1):<4} "
              f"{r['audio_files']}/{r['audio_scripts']}/{r['audio']:<22} {'да' if r['serves_new'] else 'нет':6} "
              f"{'да' if r['in_catalog'] else 'нет':8} {r['enrollments']:<9} {r['registry']}")
    cat = programs.catalog(db)
    print(f"\nв каталоге: {len(cat)} программ — {', '.join(x.program_code or x.code for x in cat)}")
    print(f"из них на v2: {sum(1 for x in cat if x.schema_version == 2)} — "
          f"{', '.join(x.program_code or x.code for x in cat if x.schema_version == 2) or '—'}")


if __name__ == "__main__":
    from app.database import SessionLocal
    with SessionLocal() as db:
        print_report(db)
