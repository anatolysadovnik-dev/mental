"""Day-progression engine (§7.1) — детерминированное линейное продвижение.

Модуль = 6 недель × 7 дней. День 7 → недельная самопроверка → следующая неделя.
Ничего не блокирует переход (§10). Статусы enrollment:
  active | selfcheck_due | completed

Программы схемы v2 (стандарт VERGE 2.0, content/SCHEMA-v2.md) идут по тем же статусам:
  * перед неделей 1 — входной тест программы, после недели 6 — финальный (тот же).
    Отдельного статуса нет: /today отдаёт `program_test_due` с `kind` entry|final,
    пока нет ответа в program_test_results (entry — пока enrollment active, final —
    вместо самопроверки недели 6);
  * вопросы недели 1–5 — та же самопроверка (selfcheck_due), но без весов и зон:
    ответы сохраняются как есть, никаких интерпретаций (стандарт §7).
"""
from __future__ import annotations

from datetime import date as _date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app import content_v2
from app.services import scoring, i18n, clock


def _current_entry(db: Session, enrollment: m.Enrollment):
    return db.execute(
        select(m.DailyEntry).where(m.DailyEntry.enrollment_id == enrollment.id,
                                   m.DailyEntry.week_n == enrollment.current_week,
                                   m.DailyEntry.day_n == enrollment.current_day)
    ).scalar_one_or_none()


def _closed_today(db: Session, enrollment_id: int, day: _date) -> bool:
    """Закрыл ли пользователь какой-либо день (вечерняя сессия) в эту календарную дату."""
    return db.execute(
        select(m.DailyEntry.id).where(m.DailyEntry.enrollment_id == enrollment_id,
                                      m.DailyEntry.entry_date == day,
                                      m.DailyEntry.evening_done.is_(True)).limit(1)
    ).scalar_one_or_none() is not None


def closed_today(db: Session, enrollment: m.Enrollment, *, day: _date | None = None) -> bool:
    """Закрывал ли пользователь день в свою СЕГОДНЯШНЮЮ дату.

    Движок остаётся time-agnostic (§7.1): сам он ничего не гейтит, продвижение
    определяется только вызовами. Этот предикат — для клиентского слоя (API/бот),
    который решает, пускать ли закрытие дня ещё раз. Тест-режим гейт не касается:
    он специально проматывает много дней за одни сутки.
    """
    if enrollment.mode == "test":
        return False
    return _closed_today(db, enrollment.id, day or clock.today_for(enrollment.user))


def enroll(db: Session, user_id: int, module_code: str, *, mode: str = "normal") -> m.Enrollment:
    module_code = module_code.upper()
    if db.get(m.Module, module_code) is None:
        raise ValueError(f"модуль {module_code} не найден")
    existing = db.execute(
        select(m.Enrollment).where(m.Enrollment.user_id == user_id,
                                   m.Enrollment.module_code == module_code,
                                   m.Enrollment.status != "completed",
                                   m.Enrollment.mode == mode)
    ).scalar_one_or_none()
    if existing:
        return existing
    e = m.Enrollment(user_id=user_id, module_code=module_code,
                     current_week=1, current_day=1, status="active", mode=mode)
    db.add(e)
    db.commit()
    return e


def _day(db: Session, module_code: str, week_n: int, day_n: int, language: str):
    """Возвращает (week, day, week_view, day_view) — *_view уже локализованы под `language`
    (ru — как есть, иначе — оверлей из ModuleWeekTranslation/ModuleDayTranslation)."""
    week = db.execute(
        select(m.ModuleWeek).where(m.ModuleWeek.module_code == module_code,
                                   m.ModuleWeek.n == week_n)
    ).scalar_one()
    day = db.execute(
        select(m.ModuleDay).where(m.ModuleDay.week_id == week.id,
                                  m.ModuleDay.day_n == day_n)
    ).scalar_one()
    week_view = i18n.overlay(db, m.ModuleWeekTranslation, m.ModuleWeekTranslation.week_id, week.id,
                            language, week,
                            ["title", "intro_screen", "meaning", "goal", "result",
                             "key_themes", "intent_questions"])
    day_view = i18n.overlay(db, m.ModuleDayTranslation, m.ModuleDayTranslation.day_id, day.id,
                            language, day,
                            ["title", "focus", "task_text", "task_subtasks", "quiz", "reflection"])
    return week, day, week_view, day_view


def get_markers(db: Session, enrollment: m.Enrollment, *,
                language: str | None = None) -> tuple[list[dict], list[dict]]:
    """Маркеры модуля (утро/вечер) в языке пользователя.

    Спрашиваются РАЗ В НЕДЕЛЮ — блоком перед недельной самопроверкой, а не каждый день
    (ежедневные 10 вопросов оказались утомительными и однообразными). Само деление на
    morning/evening осталось контентным: это два разных набора вопросов (состояние на
    входе в день / итог дня), а не время суток.
    """
    language = language or i18n.resolve_language(enrollment.user)
    markers = db.execute(
        select(m.Marker).where(m.Marker.module_code == enrollment.module_code)
        .order_by(m.Marker.phase, m.Marker.idx)
    ).scalars().all()

    def _view(x: m.Marker) -> dict:
        v = i18n.overlay(db, m.MarkerTranslation, m.MarkerTranslation.marker_id, x.id,
                         language, x, ["question", "options"])
        return {"idx": x.idx, "question": v["question"], "options": v["options"]}

    return ([_view(x) for x in markers if x.phase == "morning"],
            [_view(x) for x in markers if x.phase == "evening"])


def is_v2(db: Session, enrollment: m.Enrollment) -> bool:
    mod = db.get(m.Module, enrollment.module_code)
    return bool(mod and mod.schema_version == content_v2.SCHEMA_VERSION)


def _test_result(db: Session, enrollment: m.Enrollment, kind: str) -> m.ProgramTestResult | None:
    return db.execute(
        select(m.ProgramTestResult).where(m.ProgramTestResult.enrollment_id == enrollment.id,
                                          m.ProgramTestResult.kind == kind)
    ).scalar_one_or_none()


def pending_program_test(db: Session, enrollment: m.Enrollment) -> str | None:
    """v2: какой тест программы сейчас ждёт ответа — 'entry', 'final' или None."""
    if not is_v2(db, enrollment):
        return None
    if enrollment.status == "active" and _test_result(db, enrollment, "entry") is None:
        return "entry"
    if (enrollment.status == "selfcheck_due" and enrollment.current_week == content_v2.WEEKS
            and _test_result(db, enrollment, "final") is None):
        return "final"
    return None


def get_today(db: Session, enrollment: m.Enrollment, *, today: _date | None = None) -> dict:
    # дата гейта — локальная дата ПОЛЬЗОВАТЕЛЯ, не серверного процесса (см. services/clock)
    today = today or clock.today_for(enrollment.user)
    if enrollment.status == "completed":
        mod = db.get(m.Module, enrollment.module_code)
        return {"status": "completed", "schema": mod.schema_version if mod else 1}
    pending = pending_program_test(db, enrollment)
    if pending:
        return {"status": "program_test_due", "kind": pending, "week": enrollment.current_week}
    if enrollment.status == "selfcheck_due":
        # schema — чтобы клиент подписал экран: v1 «самопроверка», v2 «вопросы недели»
        return {"status": "selfcheck_due", "week": enrollment.current_week,
                "schema": 2 if is_v2(db, enrollment) else 1}

    entry = _current_entry(db, enrollment)
    opened = entry is not None and entry.morning_done
    session = "evening" if opened else "morning"
    # гейт: открыть НОВЫЙ день нельзя, если сегодня уже закрыли день (вечернюю сессию)
    closed_today = _closed_today(db, enrollment.id, today) if today else False
    done_today = closed_today if session == "morning" else False

    language = i18n.resolve_language(enrollment.user)
    week, day, week_view, day_view = _day(db, enrollment.module_code, enrollment.current_week,
                                         enrollment.current_day, language)
    audio = db.execute(
        select(m.AudioAsset).where(m.AudioAsset.module_code == enrollment.module_code,
                                   m.AudioAsset.week_n == enrollment.current_week)
    ).scalars().all()
    # аудио дня по диапазону слота
    slot = {1: "A1", 2: "A1", 3: "A2", 4: "A2", 5: "A3", 6: "A3", 7: "FINAL"}[day.day_n]
    day_audio = next((a for a in audio if a.slot == slot), None)

    texts = db.execute(
        select(m.TextAsset).where(m.TextAsset.module_code == enrollment.module_code,
                                  m.TextAsset.week_n == enrollment.current_week)
    ).scalars().all()
    # текст дня — независимый от аудио список, диапазон дней читается из day_range напрямую
    # (не фиксированный slot, как у аудио): каданс текста и аудио может не совпадать.
    day_text = next((t for t in texts if _day_in_range(day.day_n, t.day_range)), None)

    v2 = week.module.schema_version == content_v2.SCHEMA_VERSION
    extra = _v2_fields(db, week, day, day_text, language) if v2 else {}

    return {
        "schema": week.module.schema_version,
        **extra,
        "status": "active", "done_today": done_today, "session": session,
        "week": enrollment.current_week, "day": day.day_n, "day_title": day_view["title"],
        "week_intro": {"title": week_view["title"], "intro_screen": week_view["intro_screen"],
                       "meaning": week_view["meaning"], "goal": week_view["goal"],
                       "result": week_view["result"], "key_themes": week_view["key_themes"]},
        # маркеры в дневную выдачу НЕ входят: их спрашивают раз в неделю,
        # блоком перед самопроверкой (см. get_markers / selfcheck).
        "focus": day_view["focus"],
        "task": {"text": day_view["task_text"], "subtasks": day_view["task_subtasks"]},
        "quiz": day_view["quiz"],
        "reflection": day_view["reflection"],
        "intent_questions": week_view["intent_questions"],     # W6-спец
        # языко-независимо: код+заголовок практики. Доставку (файл/URL/кэш конкретного языка)
        # канал получает отдельным вызовом GET /audio/{code}/resolve?lang=… по требованию.
        "audio": {"code": day_audio.code, "title": day_audio.title}
                 if day_audio and day_audio.variants else None,
        # v2: сценарий аудио есть, записи ещё нет (#35) — клиент сообщает об этом и пускает дальше
        "audio_pending": {"title": day_audio.title}
                         if v2 and day_audio and not day_audio.variants else None,
        # текстовая медитация — отдельным вызовом GET /text/{code}/resolve?lang=…
        "text": {"code": day_text.code, "title": day_text.title}
                if day_text and day_text.variants else None,
    }


def _v2_fields(db: Session, week: m.ModuleWeek, day: m.ModuleDay,
               day_text: m.TextAsset | None, language: str) -> dict:
    """Поля дня, которых нет в v1: шаги задания, часть текстовой практики, доп. блоки.

    Часть практики: у пары дней `parts` — по части на день («Часть 2 из 2») либо одна
    часть на пару («делить нечего» → во второй день `continues`: «Продолжаем вчерашнюю
    практику»). Клиент сам решает, как показать вчерашнюю часть (свёрнутой по умолчанию),
    поэтому отдаём и её индекс.
    """
    text_part = None
    if day_text is not None and day_text.variants:
        by_lang = {v.language: v for v in day_text.variants}
        variant = by_lang.get(language) or by_lang.get(i18n.DEFAULT_LANGUAGE) \
            or next(iter(by_lang.values()))
        parts = variant.parts or [variant.body]
        days = content_v2.parse_day_range(day_text.day_range) or [day.day_n]
        idx = days.index(day.day_n) if day.day_n in days else 0
        split = len(parts) == len(days) and len(parts) > 1
        text_part = {
            "part": idx + 1 if split else 1,
            "parts_total": len(parts),
            "day_index": idx + 1, "days_total": len(days),
            # одна часть на несколько дней: со второго дня — «продолжаем вчерашнюю»
            "continues": (not split) and idx > 0,
            "previous_part": idx if split and idx > 0 else None,
        }
    blocks = list(day.blocks or [])
    if day.day_n == 1:
        blocks = [b for b in (week.blocks or []) if b.get("at") == "week_start"] + blocks
    if day.day_n == content_v2.DAYS:
        blocks += [b for b in (week.blocks or []) if b.get("at") == "week_end"]
    return {
        "task_steps": day.task_steps or [],
        "text_part": text_part,
        "blocks": blocks,
    }


def _day_in_range(day_n: int, day_range: str) -> bool:
    """"1-2" → дни 1 и 2; "7" → только день 7; "1-7" → вся неделя. Пусто/битое → никогда."""
    day_range = (day_range or "").strip()
    if not day_range:
        return False
    try:
        if "-" in day_range:
            lo, hi = day_range.split("-", 1)
            return int(lo) <= day_n <= int(hi)
        return day_n == int(day_range)
    except ValueError:
        return False


def log_practice(db: Session, enrollment: m.Enrollment, *, kind: str, code: str, title: str | None) -> m.JournalEntry:
    """Необязательная отметка «прослушал аудио» / «прочитал текст» — просто факт в дневник,
    ничего не блокирует и не гейтит закрытие дня (в отличие от task/reflection)."""
    label = "🎧 Прослушано" if kind == "audio" else "📖 Прочитано"
    j = m.JournalEntry(
        user_id=enrollment.user_id, source_type="practice",
        module_code=enrollment.module_code, week_n=enrollment.current_week, day_n=enrollment.current_day,
        text=f"{label}: {title or code}",
    )
    db.add(j)
    db.commit()
    return j


def _reflection_questions(db: Session, enrollment: m.Enrollment, week_n: int, day_n: int) -> list[str]:
    """Тексты 3 вопросов рефлексии этого дня (в языке пользователя) — чтобы записать их
    вместе с ответом в дневник: сам по себе ответ вида «Первая рефлексия текст» без
    вопроса непонятен, на что человек отвечал."""
    week = db.execute(
        select(m.ModuleWeek).where(m.ModuleWeek.module_code == enrollment.module_code,
                                   m.ModuleWeek.n == week_n)
    ).scalar_one_or_none()
    if week is None:
        return []
    day = db.execute(
        select(m.ModuleDay).where(m.ModuleDay.week_id == week.id, m.ModuleDay.day_n == day_n)
    ).scalar_one_or_none()
    if day is None:
        return []
    language = i18n.resolve_language(enrollment.user)
    return i18n.overlay(db, m.ModuleDayTranslation, m.ModuleDayTranslation.day_id, day.id,
                        language, day, ["reflection"])["reflection"] or []


def _sync_journal(db: Session, enrollment: m.Enrollment, week_n: int, day_n: int,
                  reflection: list, task_answer: str | None = None) -> None:
    """Ответ на задание + рефлексии дня → «Мой дневник» (§8, §12.1). Идемпотентно:
    перезаписываем записи этого дня.

    В дневник идут только свободные тексты пользователя: ответ на задание (task) и
    рефлексия (reflection). Маркеры, техстатус, квизы и самопроверка НЕ сохраняются.
    Пустые тексты не создают записей — поэтому авто-прогон тест-режима (пустые ответы)
    дневник не засоряет, а ручной прогон с реальными ответами — наполняет.

    Каждая рефлексия хранится вместе с текстом вопроса, на который она отвечала
    («Вопрос» на отдельной строке над ответом) — иначе в дневнике видно только
    ответ без понимания, о чём он.
    """
    db.execute(
        m.JournalEntry.__table__.delete().where(
            m.JournalEntry.user_id == enrollment.user_id,
            m.JournalEntry.module_code == enrollment.module_code,
            m.JournalEntry.week_n == week_n, m.JournalEntry.day_n == day_n,
            m.JournalEntry.source_type.in_(("reflection", "task")),
        )
    )
    if isinstance(task_answer, str) and task_answer.strip():
        db.add(m.JournalEntry(
            user_id=enrollment.user_id, source_type="task",
            module_code=enrollment.module_code, week_n=week_n, day_n=day_n,
            text=task_answer.strip(),
        ))
    questions = _reflection_questions(db, enrollment, week_n, day_n) if any(
        isinstance(t, str) and t.strip() for t in reflection) else []
    for i, text in enumerate(reflection):
        if isinstance(text, str) and text.strip():
            q = questions[i] if i < len(questions) else None
            entry_text = f"«{q}»\n{text.strip()}" if q else text.strip()
            db.add(m.JournalEntry(
                user_id=enrollment.user_id, source_type="reflection",
                module_code=enrollment.module_code, week_n=week_n, day_n=day_n,
                text=entry_text,
            ))


def _get_or_create_entry(db: Session, enrollment: m.Enrollment):
    w, d = enrollment.current_week, enrollment.current_day
    entry = _current_entry(db, enrollment)
    if entry is None:
        entry = m.DailyEntry(enrollment_id=enrollment.id, week_n=w, day_n=d)
        db.add(entry)
    return entry, w, d


def _advance(enrollment: m.Enrollment, d: int) -> None:
    if d < 7:
        enrollment.current_day = d + 1
    else:
        enrollment.status = "selfcheck_due"   # день 7 пройден → пора самопроверке


def open_day(db: Session, enrollment: m.Enrollment, *,
             entry_date: _date | None = None) -> dict:
    """Утренняя сессия: открыть день (фокус/задание/аудио). Без продвижения.

    Маркеры здесь больше не спрашиваются — они переехали в недельный блок перед
    самопроверкой (см. submit_selfcheck).
    """
    if enrollment.status != "active":
        raise ValueError(f"нельзя открыть день в статусе {enrollment.status}")
    if pending_program_test(db, enrollment) == "entry":
        raise ValueError("сначала входной тест программы")
    entry, w, d = _get_or_create_entry(db, enrollment)
    entry.morning_done = True
    entry.entry_date = entry_date or clock.today_for(enrollment.user)
    db.commit()
    return {"session": "evening", "week": w, "day": d}


def close_day(db: Session, enrollment: m.Enrollment, *, task_status=None, task_answer=None,
              quiz_answer=None, reflection=None, entry_date: _date | None = None) -> dict:
    """Вечерняя сессия: статус задания + (опц.) ответ на задание + квиз + рефлексия
    → продвижение. Маркеры — раз в неделю, см. submit_selfcheck."""
    if enrollment.status != "active":
        raise ValueError(f"нельзя закрыть день в статусе {enrollment.status}")
    if pending_program_test(db, enrollment) == "entry":
        raise ValueError("сначала входной тест программы")
    # Защита от двойного вызова: close_day ПРОДВИГАЕТ день, поэтому повторный запрос
    # (двойной тап, ретрай на плохой сети) иначе промотал бы ДВА дня. Проверять
    # `entry.evening_done` текущего дня недостаточно: после продвижения текущим стал
    # уже следующий, чистый день. Смотрим на календарный факт — закрывали ли день
    # сегодня (в локальной дате пользователя); это тот же гейт, что у `done_today`.
    entry, w, d = _get_or_create_entry(db, enrollment)
    if entry.entry_date is None:
        entry.entry_date = entry_date or clock.today_for(enrollment.user)
    entry.morning_done = True
    entry.task_status = task_status
    entry.task_answer = task_answer
    entry.quiz_answer = quiz_answer
    entry.reflection_answers = reflection or []
    entry.evening_done = True
    _sync_journal(db, enrollment, w, d, reflection or [], task_answer=task_answer)
    _advance(enrollment, d)
    db.commit()
    return {"status": enrollment.status, "week": enrollment.current_week,
            "day": enrollment.current_day}


def complete_day(db: Session, enrollment: m.Enrollment, *, task_status=None,
                 task_answer=None, quiz_answer=None, reflection=None,
                 entry_date: _date | None = None) -> dict:
    """Весь день одним вызовом (тест-режим/авто-прогон): обе сессии сразу + продвижение."""
    if enrollment.status != "active":
        raise ValueError(f"нельзя завершить день в статусе {enrollment.status}")
    entry, w, d = _get_or_create_entry(db, enrollment)
    entry.task_status = task_status
    entry.task_answer = task_answer
    entry.quiz_answer = quiz_answer
    entry.reflection_answers = reflection or []
    entry.entry_date = entry_date or clock.today_for(enrollment.user)
    entry.morning_done = True
    entry.evening_done = True
    _sync_journal(db, enrollment, w, d, reflection or [], task_answer=task_answer)
    _advance(enrollment, d)
    db.commit()
    return {"status": enrollment.status, "week": enrollment.current_week,
            "day": enrollment.current_day}


def _save_week_markers(db: Session, enrollment: m.Enrollment, week_n: int,
                       morning=None, evening=None) -> None:
    """Недельные маркеры → запись последнего дня недели (день 7).

    Отдельной таблицы под них не заводим: DailyEntry.morning_answers/evening_answers уже
    хранят ровно этот формат {idx: choice}, и до перевода на недельный ритм маркеры лежали
    именно там. Меняется только частота записи — раз в неделю вместо семи раз.
    """
    entry = db.execute(
        select(m.DailyEntry).where(m.DailyEntry.enrollment_id == enrollment.id,
                                   m.DailyEntry.week_n == week_n,
                                   m.DailyEntry.day_n == 7)
    ).scalar_one_or_none()
    if entry is None:
        entry = m.DailyEntry(enrollment_id=enrollment.id, week_n=week_n, day_n=7)
        db.add(entry)
    entry.morning_answers = morning or {}
    entry.evening_answers = evening or {}


def submit_selfcheck(db: Session, enrollment: m.Enrollment, answers: dict[int, int], *,
                     morning=None, evening=None) -> dict:
    """Проводит самопроверку недели, затем открывает следующую неделю / завершает модуль.

    `morning`/`evening` — недельные маркеры, которые спрашиваются блоком перед вопросами
    самопроверки. В баллы они не идут (веса только у selfcheck-вопросов); пишутся в запись
    последнего дня недели как срез состояния.
    """
    if enrollment.status != "selfcheck_due":
        raise ValueError(f"самопроверка недоступна в статусе {enrollment.status}")
    week_n = enrollment.current_week
    if is_v2(db, enrollment):
        return _submit_week_questions(db, enrollment, week_n, answers)
    if morning or evening:
        _save_week_markers(db, enrollment, week_n, morning, evening)
    result = scoring.score_week(db, enrollment, week_n, answers)

    if week_n < 6:
        enrollment.current_week = week_n + 1
        enrollment.current_day = 1
        enrollment.status = "active"          # следующая неделя открывается всегда (§10)
    else:
        enrollment.status = "completed"
    db.commit()

    result["next"] = {"status": enrollment.status, "week": enrollment.current_week}
    return result


# ── v2: вопросы недели и тест программы ──────────────────────────────────────

def _submit_week_questions(db: Session, enrollment: m.Enrollment, week_n: int,
                           answers: dict[int, int]) -> dict:
    """v2: 5 вопросов недели — сохранить ответы как есть и открыть следующую неделю.

    Без баллов, зон и текстов-интерпретаций (стандарт VERGE 2.0 §7). Неделя 6 вопросов
    не имеет: после неё — финальный тест программы (submit_program_test).
    """
    if week_n >= content_v2.WEEKS:
        raise ValueError("после недели 6 — финальный тест программы, а не вопросы недели")
    week = scoring._week(db, enrollment.module_code, week_n)
    questions = {q.q_index: q for q in week.selfcheck}
    clean: dict[str, int] = {}
    for qi, oi in answers.items():
        q = questions.get(int(qi))
        if q is None:
            raise ValueError(f"W{week_n}: нет вопроса {qi}")
        if not (0 <= int(oi) < len(q.options)):
            raise ValueError(f"W{week_n} Q{qi}: вариант {oi} вне диапазона")
        clean[str(int(qi))] = int(oi)
    db.add(m.SelfcheckResult(enrollment_id=enrollment.id, week_n=week_n, core_score=0,
                             zone="NONE", triggered_criticals=[], flags={}, answers=clean))
    enrollment.current_week = week_n + 1
    enrollment.current_day = 1
    enrollment.status = "active"
    db.commit()
    return {"zone": None, "user_text": "", "recommendation": "", "critical_texts": [],
            "blocks_progression": False, "saved": True,
            "next": {"status": enrollment.status, "week": enrollment.current_week}}


def get_program_test(db: Session, enrollment: m.Enrollment) -> dict:
    """v2: тест программы, который сейчас ждёт ответа, + блоки «до старта»/«после финиша»."""
    kind = pending_program_test(db, enrollment)
    if kind is None:
        raise ValueError("тест программы сейчас не ожидается")
    mod = db.get(m.Module, enrollment.module_code)
    pt = mod.program_test or {}
    at = "before_start" if kind == "entry" else "after_finish"
    return {
        "kind": kind, "title": pt.get("title"), "intro": pt.get("intro"),
        "scale": pt.get("scale") or [],
        "questions": pt.get("questions") or [],
        "blocks": [b for b in (mod.blocks or []) if b.get("at") == at],
    }


def submit_program_test(db: Session, enrollment: m.Enrollment, answers: dict[str, int]) -> dict:
    """v2: сохранить ответы входного/финального теста. Пропущенные вопросы допустимы —
    человек может не отвечать (стандарт §6: без принуждения); результат не интерпретируется.

    entry → программа начинается (неделя 1, день 1); final → программа завершена.
    """
    kind = pending_program_test(db, enrollment)
    if kind is None:
        raise ValueError("тест программы сейчас не ожидается")
    mod = db.get(m.Module, enrollment.module_code)
    pt = mod.program_test or {}
    ids = {q["id"] for q in pt.get("questions") or []}
    n_options = len(pt.get("scale") or [])
    clean: dict[str, int] = {}
    for qid, oi in (answers or {}).items():
        if qid not in ids:
            raise ValueError(f"нет вопроса {qid}")
        if not (0 <= int(oi) < n_options):
            raise ValueError(f"{qid}: вариант {oi} вне диапазона")
        clean[qid] = int(oi)
    db.add(m.ProgramTestResult(enrollment_id=enrollment.id, kind=kind, answers=clean))
    if kind == "final":
        enrollment.status = "completed"
    db.commit()
    return {"kind": kind, "saved": True,
            "next": {"status": enrollment.status, "week": enrollment.current_week,
                     "day": enrollment.current_day}}
