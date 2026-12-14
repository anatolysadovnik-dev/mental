"""Схема контента v2 — стандарт VERGE 2.0 (формат описан в content/SCHEMA-v2.md, задача #34).

v2 живёт рядом с v1: YAML с `schema: 2` проверяется и грузится здесь, всё остальное —
по-старому в app.content_loader. Таблицы те же (ModuleWeek/ModuleDay/TextAsset/AudioAsset/
SelfcheckQuestion), плюс несколько полей v2 (см. миграцию c7d8e9f0a1b2):

  день 1–6:  фокус → текстовая практика (часть пары дней) → задание из 2 шагов → 2 рефлексии
  день 7:    фокус → аудиопрактика недели → 2 рефлексии
  недели 1–5: 5 вопросов недели на шкале, без весов, зон и интерпретаций
  программа: тест (входной = финальный), доп. блоки

Правка текста = правка YAML + перезагрузка `python -m scripts.load_content`: тексты лежат
в данных (JSON/Text-колонки), а не в схеме, поэтому миграция для этого не нужна.
"""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app import models as m

SCHEMA_VERSION = 2

WEEKS = 6
DAYS = 7
REFLECTIONS = 2
TASK_STEPS = 2
WEEK_QUESTIONS = 5
WEEKS_WITH_QUESTIONS = range(1, 6)      # после недели 6 — финальный тест программы

# где показывается дополнительный блок (по уровню)
BLOCK_AT = {
    "program": {"before_start", "after_finish"},
    "week": {"week_start", "week_end", "week_questions"},
    "day": {"before_task", "after_task", "after_audio", "after_reflection"},
}

_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,15}$")
_RANGE_RE = re.compile(r"^(\d)(?:-(\d))?$")
# v1-поля, которых в v2 быть не должно: их наличие — признак перепутанного формата
_V1_ONLY_TOP = ("markers",)
_V1_ONLY_WEEK = ("selfcheck", "zones", "critical_triggers")
_V1_ONLY_DAY = ("quiz",)


def is_v2(data: dict) -> bool:
    return (data or {}).get("schema") == SCHEMA_VERSION


def parse_day_range(value) -> list[int]:
    """'1-2' → [1, 2]; '7' → [7]; 7 → [7]. Неверный формат → []."""
    mt = _RANGE_RE.match(str(value if value is not None else "").strip())
    if not mt:
        return []
    lo = int(mt.group(1))
    hi = int(mt.group(2) or lo)
    return list(range(lo, hi + 1)) if 1 <= lo <= hi <= DAYS else []


def _filled(v) -> bool:
    return isinstance(v, str) and bool(v.strip())


def resolve_scale(data: dict, scale) -> list[str] | None:
    """Шкала — имя из `scales:` или список вариантов прямо на месте."""
    if isinstance(scale, str):
        scale = (data.get("scales") or {}).get(scale)
    if isinstance(scale, list) and len(scale) >= 2 and all(_filled(x) for x in scale):
        return [x.strip() for x in scale]
    return None


def _check_blocks(blocks, level: str, where: str, issues: list[str]) -> None:
    for i, b in enumerate(blocks or []):
        if not isinstance(b, dict):
            issues.append(f"{where}: блок #{i + 1} — не словарь")
            continue
        if not _filled(b.get("kind")):
            issues.append(f"{where}: блок #{i + 1} без kind")
        if not _filled(b.get("text")):
            issues.append(f"{where}: блок «{b.get('kind')}» без text")
        if b.get("at") not in BLOCK_AT[level]:
            issues.append(f"{where}: блок «{b.get('kind')}»: at={b.get('at')!r}, "
                          f"допустимо {sorted(BLOCK_AT[level])}")


def check_module(data: dict) -> list[str]:
    """Структурная проверка YAML v2 по стандарту VERGE 2.0. Пустой список — всё в порядке."""
    issues: list[str] = []
    mod = data.get("module") or {}
    code = mod.get("code")
    if not isinstance(code, str) or not _CODE_RE.match(code):
        issues.append(f"module.code {code!r}: латиница в верхнем регистре, 2–16 символов")
    for f in ("name", "content_version"):
        if not _filled(mod.get(f)):
            issues.append(f"module.{f} не заполнено")
    prog = mod.get("program")
    if prog is not None and (not isinstance(prog, str) or not _CODE_RE.match(prog)):
        issues.append(f"module.program {prog!r}: канонический код программы (как в content/programs.yaml)")
    for k in _V1_ONLY_TOP:
        if k in data:
            issues.append(f"{k}: поле схемы v1, в v2 не используется")

    # тест программы: входной = финальный
    pt = data.get("program_test") or {}
    if not resolve_scale(data, pt.get("scale")):
        issues.append("program_test.scale: нужна шкала (имя из scales или список ≥ 2 вариантов)")
    qs = pt.get("questions") or []
    if not qs:
        issues.append("program_test.questions пуст")
    ids = [q.get("id") for q in qs if isinstance(q, dict)]
    if len(ids) != len(qs) or not all(_filled(i) for i in ids):
        issues.append("program_test.questions: у каждого вопроса нужны id и text")
    elif len(set(ids)) != len(ids):
        issues.append("program_test.questions: повторяющиеся id")
    if any(not _filled((q or {}).get("text")) for q in qs if isinstance(q, dict)):
        issues.append("program_test.questions: пустой text")

    _check_blocks(data.get("blocks"), "program", "blocks", issues)

    # практики: коды, диапазоны, части
    text_cover: dict[tuple[int, int], str] = {}
    codes: set[str] = set()
    for t in data.get("text_map") or []:
        c = t.get("code")
        where = f"text_map {c}"
        if not _filled(c):
            issues.append("text_map: запись без code"); continue
        if c in codes:
            issues.append(f"{where}: повторяющийся code")
        codes.add(c)
        days = parse_day_range(t.get("days"))
        week = t.get("week")
        if not days:
            issues.append(f"{where}: days={t.get('days')!r} — ожидается «N» или «N-M» в пределах 1–7")
        if week not in range(1, WEEKS + 1):
            issues.append(f"{where}: week={week!r}")
        parts = t.get("parts")
        if parts is None:
            parts = [t.get("text")]
        if not parts or not all(_filled(p) for p in parts):
            issues.append(f"{where}: пустой текст (text или parts)")
        elif days and len(parts) not in (1, len(days)):
            issues.append(f"{where}: частей {len(parts)}, а дней в диапазоне {len(days)} "
                          "(нужна 1 часть на весь диапазон или по части на день)")
        for d in days:
            if (week, d) in text_cover:
                issues.append(f"{where}: W{week}D{d} уже покрыт {text_cover[(week, d)]}")
            text_cover[(week, d)] = c

    audio_cover: set[int] = set()
    for a in data.get("audio_map") or []:
        c = a.get("code")
        where = f"audio_map {c}"
        if not _filled(c):
            issues.append("audio_map: запись без code"); continue
        if c in codes:
            issues.append(f"{where}: повторяющийся code")
        codes.add(c)
        if parse_day_range(a.get("days", "7")) != [7]:
            issues.append(f"{where}: в v2 аудио недели — только день 7 (days: \"7\")")
        if a.get("week") not in range(1, WEEKS + 1):
            issues.append(f"{where}: week={a.get('week')!r}")
        elif a.get("week") in audio_cover:
            issues.append(f"{where}: у недели {a.get('week')} уже есть аудио")
        else:
            audio_cover.add(a.get("week"))
        if not _filled(a.get("title")):
            issues.append(f"{where}: нет title")
        if not (_filled(a.get("script")) or a.get("file") or a.get("files")):
            issues.append(f"{where}: нужен script (сценарий) или file (запись)")

    weeks = data.get("weeks") or []
    if [w.get("n") for w in weeks] != list(range(1, WEEKS + 1)):
        issues.append(f"weeks: ожидаются недели 1–{WEEKS} по порядку, есть {[w.get('n') for w in weeks]}")
    for w in weeks:
        n = w.get("n")
        W = f"W{n}"
        if not _filled(w.get("title")):
            issues.append(f"{W}: нет title")
        for k in _V1_ONLY_WEEK:
            if w.get(k):
                issues.append(f"{W}: {k} — поле схемы v1, в v2 вопросы недели задаются в week_questions")
        _check_blocks(w.get("blocks"), "week", W, issues)

        wq = w.get("week_questions")
        if n in WEEKS_WITH_QUESTIONS:
            if not wq:
                issues.append(f"{W}: нет week_questions ({WEEK_QUESTIONS} вопросов после недель 1–5)")
            else:
                if not resolve_scale(data, wq.get("scale")):
                    issues.append(f"{W}: week_questions.scale — нужна шкала")
                q = wq.get("questions") or []
                if len(q) != WEEK_QUESTIONS or not all(_filled(x) for x in q):
                    issues.append(f"{W}: week_questions — нужно ровно {WEEK_QUESTIONS} непустых вопросов, есть {len(q)}")
        elif wq:
            issues.append(f"{W}: после недели {n} вопросов недели нет — их заменяет финальный тест")

        days = w.get("days") or []
        if [d.get("d") for d in days] != list(range(1, DAYS + 1)):
            issues.append(f"{W}: ожидаются дни 1–{DAYS} по порядку, есть {[d.get('d') for d in days]}")
        for d in days:
            dn = d.get("d")
            D = f"{W}D{dn}"
            if not _filled(d.get("title")):
                issues.append(f"{D}: нет title")
            if not _filled(d.get("focus")):
                issues.append(f"{D}: нет focus")
            refl = d.get("reflection") or []
            if len(refl) != REFLECTIONS or not all(_filled(x) for x in refl):
                issues.append(f"{D}: рефлексий {len(refl)}, нужно {REFLECTIONS} непустых")
            for k in _V1_ONLY_DAY:
                if d.get(k):
                    issues.append(f"{D}: {k} — поле схемы v1")
            _check_blocks(d.get("blocks"), "day", D, issues)
            steps = (d.get("task") or {}).get("steps") or []
            if dn == DAYS:
                if steps:
                    issues.append(f"{D}: в день 7 учебного задания нет (стандарт VERGE 2.0, слайд 8)")
                if n not in audio_cover:
                    issues.append(f"{D}: нет аудиопрактики недели (audio_map, week: {n})")
            else:
                if len(steps) != TASK_STEPS or not all(_filled((s or {}).get("text")) for s in steps):
                    issues.append(f"{D}: шагов задания {len(steps)}, нужно {TASK_STEPS} с непустым text")
                if (n, dn) not in text_cover:
                    issues.append(f"{D}: нет текстовой практики (text_map)")
    return issues


def _blocks(blocks) -> list[dict]:
    return [{"kind": b["kind"], "title": b.get("title"), "text": b["text"], "at": b["at"]}
            for b in blocks or []]


def load_content(db: Session, data: dict, code: str, cache_snapshot: dict) -> None:
    """Пишет содержимое v2-модуля. Module уже создан/обновлён и очищен вызывающим (load_module)."""
    module = db.get(m.Module, code)
    pt = data["program_test"]
    module.schema_version = SCHEMA_VERSION
    module.source = data.get("source")
    module.program_test = {
        "title": pt.get("title"), "intro": pt.get("intro"),
        "scale": resolve_scale(data, pt["scale"]),
        "questions": [{"id": str(q["id"]), "text": q["text"]} for q in pt["questions"]],
    }
    module.blocks = _blocks(data.get("blocks"))

    for i, t in enumerate(data.get("text_map") or []):
        parts = t.get("parts") or [t["text"]]
        asset = m.TextAsset(
            module_code=code, week_n=t["week"], slot=t.get("slot") or f"T{i % 3 + 1}",
            code=t["code"], day_range=str(t["days"]), title=t.get("title"), theme=t.get("theme"),
        )
        db.add(asset)
        asset.variants.append(m.TextVariant(
            language=t.get("language", "ru"), body="\n\n".join(p.strip() for p in parts),
            parts=[p.strip() for p in parts],
        ))

    # аудио: всегда день 7 → slot FINAL (так get_today уже выбирает аудио седьмого дня)
    from app.content_loader import _audio_variant_specs     # общий разбор file/files с v1
    for a in data.get("audio_map") or []:
        asset = m.AudioAsset(
            module_code=code, week_n=a["week"], slot="FINAL", code=a["code"], day_range="7",
            title=a.get("title"), theme=a.get("theme"), script=a.get("script"),
        )
        db.add(asset)
        for lang, spec in _audio_variant_specs(a):
            if not spec.get("file"):
                continue
            cached_key, cached = cache_snapshot.get((a["code"], lang), (None, {}))
            asset.variants.append(m.AudioVariant(
                language=lang, storage_key=spec["file"], mime=spec.get("mime"),
                duration_sec=spec.get("duration_sec"), size_bytes=spec.get("size_bytes"),
                channel_cache=cached if cached_key == spec["file"] else {},
            ))

    for w in data["weeks"]:
        wq = w.get("week_questions") or {}
        week_blocks = _blocks(w.get("blocks"))
        if wq and (wq.get("title") or wq.get("intro")):
            week_blocks.append({"kind": "week_questions", "title": wq.get("title"),
                                "text": wq.get("intro") or "", "at": "week_questions"})
        week = m.ModuleWeek(
            module_code=code, n=w["n"], title=w["title"], intro_screen=w.get("intro", "") or "",
            meaning="", goal=w.get("goal", "") or "", result="", key_themes=[], intent_questions=[],
            blocks=week_blocks,
        )
        db.add(week)
        db.flush()
        for d in w["days"]:
            steps = (d.get("task") or {}).get("steps") or []
            db.add(m.ModuleDay(
                week_id=week.id, day_n=d["d"], title=d["title"], focus=d["focus"],
                # task_text/subtasks — для клиентов, которые ещё не знают task_steps (бот, старый iOS)
                task_text="",
                task_subtasks=[(f"{s['title']}\n{s['text']}" if s.get("title") else s["text"]) for s in steps],
                task_steps=[{"title": s.get("title"), "text": s["text"]} for s in steps],
                quiz={}, reflection=list(d["reflection"]), blocks=_blocks(d.get("blocks")),
            ))
        if wq:
            options = [{"text": label} for label in resolve_scale(data, wq["scale"])]
            for qi, text in enumerate(wq["questions"], start=1):
                db.add(m.SelfcheckQuestion(week_id=week.id, q_index=qi, kind="survey", tag=None,
                                           question=text, options=options))
