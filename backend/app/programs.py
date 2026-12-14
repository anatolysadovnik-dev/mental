"""Программы и версии их контента (#35).

Клиенты (iOS, бот) знают только канонические коды программ из content/programs.yaml (ANX, BOUND,
BURN, …). За одним кодом может стоять несколько записей `modules` — версий контента:

    ANX_V1  — v1, на ней идут уже начатые маршруты (module.program: ANX)
    ANX     — v2 (VERGE 2.0): код записи = код программы, как в content/SCHEMA-v2.md

Какая запись отдаётся *новым* записям на программу и показывается в каталоге, решает реестр:
по умолчанию запись с кодом программы (v2), либо `serves: <код записи>` у программы (пока идёт v1:
`serves: ANX_V1`). Переключение v1 → v2 — убрать строку `serves` и перезапустить backend (загрузчик
выставит `modules.serves_new`).
Начатые маршруты остаются на своей записи: `enrollments.module_code` не меняется никогда.

Наружу (ответы API) всегда уходит канонический код — `program_of()`.
"""
from __future__ import annotations

import functools
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.config import settings

# статусы реестра, при которых программа показывается в каталоге
CATALOG_STATUSES = ("live",)


@functools.lru_cache(maxsize=8)
def _read(path: str, mtime: float) -> dict[str, dict]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {p["code"]: p for p in data.get("programs", [])}


def registry() -> dict[str, dict]:
    """code → запись реестра (в порядке файла). Пустой, если реестра нет."""
    p = Path(settings.content_dir) / "programs.yaml"
    if not p.exists():
        return {}
    return _read(str(p), p.stat().st_mtime)


def program_of(db: Session, row_code: str | None) -> str | None:
    """Код записи modules → канонический код программы (для ответов API)."""
    if not row_code:
        return row_code
    mod = db.get(m.Module, row_code)
    return (mod.program_code if mod and mod.program_code else row_code)


def rows_of(db: Session, program: str) -> list[str]:
    """Все записи (версии) программы."""
    program = program.upper()
    rows = db.execute(select(m.Module).where(
        (m.Module.program_code == program) | ((m.Module.program_code.is_(None)) & (m.Module.code == program))
    )).scalars().all()
    return [r.code for r in rows]


def serving_row(db: Session, program: str) -> str | None:
    """Запись, на которую встают новые записи на программу."""
    program = program.upper()
    rows = db.execute(select(m.Module).where(m.Module.serves_new.is_(True))).scalars().all()
    for r in rows:
        if (r.program_code or r.code) == program:
            return r.code
    return None


def catalog(db: Session) -> list[m.Module]:
    """Каталог: ровно по одной записи на программу из реестра со статусом live, в порядке реестра.
    Служебные коды (QA, архивные версии *_V1) сюда не попадают."""
    reg = registry()
    serving = {}
    for r in db.execute(select(m.Module).where(m.Module.serves_new.is_(True))).scalars().all():
        serving.setdefault(r.program_code or r.code, r)
    return [serving[c] for c, e in reg.items() if e.get("status") in CATALOG_STATUSES and c in serving]


def enroll_target(db: Session, user_id: int, requested: str, mode: str = "normal") -> str:
    """Запись, на которую зачислить пользователя по запросу «хочу программу X».

    * уже идёт маршрут этой программы → он же (начатое не переключается на новую версию);
    * иначе запись, которую отдаёт реестр;
    * запрошен код самой записи (бот, старые клиенты, тесты) → он же.
    """
    requested = (requested or "").upper()
    program = program_of(db, requested) if db.get(m.Module, requested) else requested
    rows = rows_of(db, program)
    if rows:
        cur = db.execute(
            select(m.Enrollment).where(m.Enrollment.user_id == user_id,
                                       m.Enrollment.module_code.in_(rows),
                                       m.Enrollment.status != "completed",
                                       m.Enrollment.mode == mode)
            .order_by(m.Enrollment.id.desc())
        ).scalars().first()
        if cur:
            return cur.module_code
    if db.get(m.Module, requested) is not None and requested not in registry():
        return requested                      # прямой код записи (в т.ч. служебной)
    return serving_row(db, program) or requested


def reconcile(db: Session) -> list[str]:
    """Привести modules.serves_new в соответствие с реестром. Возвращает сообщения (ERROR… — ошибки)."""
    reg = registry()
    msgs: list[str] = []
    rows = db.execute(select(m.Module)).scalars().all()
    by_prog: dict[str, list[m.Module]] = {}
    for r in rows:
        if not r.program_code:
            r.program_code = r.code
        by_prog.setdefault(r.program_code, []).append(r)
    for prog, rs in by_prog.items():
        entry = reg.get(prog)
        target = None
        if entry is not None:
            target = entry.get("serves") or prog
            if target not in {r.code for r in rs}:
                msgs.append(f"ERROR {prog}: реестр отдаёт запись {target}, а её нет в БД — флаги не тронуты")
                continue
        for r in rs:
            want = r.code == target
            if r.serves_new != want:
                r.serves_new = want
                msgs.append(f"{prog}: запись {r.code} {'теперь отдаётся новым записям' if want else 'больше не отдаётся новым записям'}")
    have = {r.program_code or r.code for r in rows}
    for code, e in reg.items():
        if e.get("status") == "live" and code not in have:
            msgs.append(f"ERROR {code}: в реестре live, но записи в БД нет")
    db.commit()
    return msgs
