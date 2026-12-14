"""Сборка последовательности шагов дня — единый источник истины для всех каналов.

Раньше `day_steps` строил только Telegram-бот (`bot/handlers/flow.py`), а `/today`
отдавал сырой день. Второй клиент (iOS) означал бы вторую реализацию прохождения дня
и неизбежное расхождение. Поэтому последовательность собирается здесь, а каналы её
только рендерят.

Формат шага — структурный, плюс готовый текст для Telegram:

    {kind, ...поля шага..., text?}

`kind` и структурные поля (`focus`, `task`, `options`, `prompt`, …) — то, из чего
клиент строит свой UI. `text` — предрендеренная HTML-строка ровно того вида, что бот
показывал раньше; он берёт её как есть, iOS её игнорирует и верстает по полям. Так
переход бота на этот эндпоинт не меняет ни одной его формулировки.

Виды шагов (порядок = порядок прохождения):
  morning:  info(intent)* → focustask → audio? → text?
  evening:  focustask → quiz? → free_text × 3

Программы схемы v2 (стандарт VERGE 2.0) — `today["schema"] == 2`:
  morning:  info(block)* → focustask (шаги задания; в день 7 — только фокус) → text? → audio?
  evening:  focustask (статус; кроме дня 7) → free_text × 2 → info(block)*
У шага text есть `part`/`parts_total`/`continues`/`previous_part` — часть пары дней.
"""
from __future__ import annotations


def _task_text(task: dict) -> str:
    """Текст задания + подзадачи списком (как в боте)."""
    text = task.get("text") or ""
    subtasks = task.get("subtasks") or []
    return text + "".join(f"\n• {s}" for s in subtasks)


def _morning(today: dict) -> list[dict]:
    steps: list[dict] = []
    for q in today.get("intent_questions") or []:                   # W6-спец
        steps.append({"kind": "info", "role": "intent", "question": q,
                      "text": f"🎯 {q}"})
    task = today.get("task") or {}
    steps.append({
        "kind": "focustask", "role": "morning",
        "focus": today.get("focus"),
        "task": {"text": task.get("text"), "subtasks": task.get("subtasks") or []},
        # в утренней сессии задание только показывается, статус спрашивают вечером
        "asks_status": False,
        "text": (f"📌 <b>Фокус дня</b>\n{today.get('focus')}\n\n"
                 f"📝 <b>Задание дня</b>\n{_task_text(task)}"
                 "\n\n<i>Занимайтесь днём, а вечером вернитесь закрыть день.</i>"),
    })
    audio = today.get("audio")
    if audio:
        steps.append({"kind": "audio", "code": audio.get("code"),
                      "title": audio.get("title")})
    text = today.get("text")
    if text:
        steps.append({"kind": "text", "code": text.get("code"),
                      "title": text.get("title")})
    return steps


def _evening(today: dict) -> list[dict]:
    steps: list[dict] = []
    task = today.get("task") or {}
    steps.append({
        "kind": "focustask", "role": "evening",
        "focus": today.get("focus"),
        "task": {"text": task.get("text"), "subtasks": task.get("subtasks") or []},
        # вечером тот же блок задания, но с вопросом о статусе DONE|PARTIAL|NOT_DONE
        "asks_status": True,
        "status_options": ["DONE", "PARTIAL", "NOT_DONE"],
        "text": (f"📝 <b>Задание дня</b>\n{_task_text(task)}\n\nКак прошло сегодня?"),
    })
    quiz = today.get("quiz") or {}
    if quiz.get("question"):
        steps.append({"kind": "quiz", "question": quiz["question"],
                      "options": quiz.get("options") or [],
                      "text": quiz["question"]})
    for q in today.get("reflection") or []:
        steps.append({"kind": "free_text", "prompt": q, "text": q})
    return steps


def _esc(s: str | None) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _steps_text(steps: list[dict]) -> str:
    out = []
    for i, st in enumerate(steps, start=1):
        head = f"<b>Шаг {i}.</b> " + (f"<b>{_esc(st.get('title'))}</b>\n" if st.get("title") else "")
        out.append(head + _esc(st.get("text")))
    return "\n\n".join(out)


def _block_step(b: dict) -> dict:
    title = b.get("title")
    return {"kind": "info", "role": "block", "block_kind": b.get("kind"), "at": b.get("at"),
            "title": title, "body": b.get("text"),
            "text": (f"<b>{_esc(title)}</b>\n" if title else "") + _esc(b.get("text"))}


def _text_label(tp: dict | None) -> str | None:
    """Подпись части практики — та же, что показывает iOS (ключи String Catalog там свои)."""
    if not tp:
        return None
    if tp.get("continues"):
        return "Продолжаем вчерашнюю практику"
    if tp.get("parts_total", 1) > 1:
        return f"Часть {tp['part']} из {tp['parts_total']}"
    return None


def _morning_v2(today: dict) -> list[dict]:
    blocks = today.get("blocks") or []
    steps = [_block_step(b) for b in blocks if b.get("at") in ("week_start", "before_task")]
    task_steps = today.get("task_steps") or []
    focus = today.get("focus")
    text = f"📌 <b>Фокус дня</b>\n{_esc(focus)}"
    if task_steps:
        text += f"\n\n📝 <b>Задание дня</b>\n{_steps_text(task_steps)}" \
                "\n\n<i>Занимайтесь днём, а вечером вернитесь закрыть день.</i>"
    steps.append({
        "kind": "focustask", "role": "morning", "focus": focus,
        "task": {"text": None, "subtasks": [s.get("text") for s in task_steps], "steps": task_steps},
        "asks_status": False, "text": text,
    })
    steps += [_block_step(b) for b in blocks if b.get("at") == "after_task"]
    t = today.get("text")
    if t:
        tp = today.get("text_part") or {}
        steps.append({"kind": "text", "code": t.get("code"), "title": t.get("title"),
                      "part": tp.get("part"), "parts_total": tp.get("parts_total"),
                      "continues": tp.get("continues", False),
                      "previous_part": tp.get("previous_part"),
                      "label": _text_label(tp)})
    a = today.get("audio")
    if a:
        steps.append({"kind": "audio", "code": a.get("code"), "title": a.get("title")})
    elif today.get("audio_pending"):
        # записи нет: шаг без кода и `available: false` — клиент покажет заметку, день не блокируется
        steps.append({"kind": "audio", "code": None, "available": False,
                      "title": today["audio_pending"].get("title")})
    steps += [_block_step(b) for b in blocks if b.get("at") == "after_audio"]
    return steps


def _evening_v2(today: dict) -> list[dict]:
    steps: list[dict] = []
    task_steps = today.get("task_steps") or []
    if task_steps:
        steps.append({
            "kind": "focustask", "role": "evening", "focus": today.get("focus"),
            "task": {"text": None, "subtasks": [s.get("text") for s in task_steps], "steps": task_steps},
            "asks_status": True, "status_options": ["DONE", "PARTIAL", "NOT_DONE"],
            "text": f"📝 <b>Задание дня</b>\n{_steps_text(task_steps)}\n\nКак прошло сегодня?",
        })
    for q in today.get("reflection") or []:
        steps.append({"kind": "free_text", "prompt": q, "text": q})
    blocks = today.get("blocks") or []
    steps += [_block_step(b) for b in blocks if b.get("at") in ("after_reflection", "week_end")]
    return steps


def build(today: dict) -> dict:
    """Сырой день (`progression.get_today`) → день + готовые шаги.

    Нетерминальные статусы (`completed`, `selfcheck_due`) шагов не имеют: там канал
    показывает свой экран, а не проход по дню. Возвращаем их как есть, со пустым
    `steps`, чтобы клиенту хватило одного запроса и одной ветки по `status`.
    """
    status = today.get("status")
    if status != "active":
        return {**today, "steps": [], "session": None}

    session = today.get("session", "morning")
    if today.get("schema") == 2:
        steps = _morning_v2(today) if session == "morning" else _evening_v2(today)
    else:
        steps = _morning(today) if session == "morning" else _evening(today)
    return {**today, "steps": steps}
