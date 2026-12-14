"""Дневной flow: фокус+задание → квиз → рефлексии. И недельная самопроверка, которая
начинается с блока маркеров (перекрываются на месте + сводка иконками).

Маркеры спрашиваются РАЗ В НЕДЕЛЮ, перед вопросами самопроверки: 10 одинаковых вопросов
каждый день утомляли и не давали новой информации.

Дневной гейт «1 день/сутки» — здесь (клиент). Бэкенд time-agnostic.

Программы v2 (стандарт VERGE 2.0, `today["schema"] == 2`): задание из шагов, часть
текстовой практики пары дней, авторские блоки; перед неделей 1 и после недели 6 — тест
программы (status `program_test_due`); вопросы недели без маркеров и зон.
"""
from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

from config import AUDIO_DIR

import texts
from api import api
from keyboards import (MARKER_ICONS, MENU_TEXTS, SCALE_ICONS, main_menu_kb, marker_kb,
                       next_kb, options_kb, skip_kb, task_status_kb)
from states import (DayStates, FinalProductStates, PostmoduleStates, ProgramTestStates,
                    SelfcheckStates)
from voice import message_text
from handlers.progress import resolve_eid

router = Router()


# ── построение шагов дня ──────────────────────────────────────────────────────

def _task_text(today: dict) -> str:
    if today.get("task_steps"):                               # v2: задание из шагов
        return texts.task_steps(today["task_steps"])
    task = today["task"]
    txt = task["text"] + ("".join(f"\n• {s}" for s in task.get("subtasks", []))
                          if task.get("subtasks") else "")
    return txt


def _blocks(today: dict, *places: str) -> list[dict]:
    return [{"kind": "info", "text": texts.block(b)}
            for b in today.get("blocks") or [] if b.get("at") in places]


def _build_morning_steps_v2(today: dict) -> list[dict]:
    """v2: блоки начала недели → фокус (+ шаги задания; в день 7 задания нет) → текст → аудио."""
    steps = _blocks(today, "week_start", "before_task")
    combined = f"📌 <b>Фокус дня</b>\n{today['focus']}"
    if today.get("task_steps"):
        combined += (f"\n\n📝 <b>Задание дня</b>\n{_task_text(today)}"
                     "\n\n<i>Занимайтесь днём, а вечером вернитесь закрыть день.</i>")
    steps.append({"kind": "info", "text": combined})
    steps += _blocks(today, "after_task")
    if today.get("text"):
        tx = today["text"]
        tp = today.get("text_part") or {}
        steps.append({"kind": "text", "code": tx["code"], "title": tx.get("title"),
                      "part": tp.get("part") if (tp.get("parts_total") or 1) > 1 else None,
                      "label": texts.text_part_label(tp)})
    if today.get("audio"):
        a = today["audio"]
        steps.append({"kind": "audio", "code": a["code"], "title": a.get("title")})
    steps += _blocks(today, "after_audio")
    return steps


def _build_evening_steps_v2(today: dict) -> list[dict]:
    """v2: статус задания (кроме дня 7) → 2 рефлексии → блоки конца дня/недели."""
    steps: list[dict] = []
    if today.get("task_steps"):
        steps.append({"kind": "focustask",
                      "text": f"📝 <b>Задание дня</b>\n{_task_text(today)}\n\nКак прошло сегодня?"})
    for q in today.get("reflection", []):
        steps.append({"kind": "free_text", "prompt": q})
    steps += _blocks(today, "after_reflection", "week_end")
    return steps


def _build_morning_steps(today: dict) -> list[dict]:
    """Утренняя сессия: открыть день — фокус + показ задания (+ аудио? + текст?)."""
    if today.get("schema") == 2:
        return _build_morning_steps_v2(today)
    steps: list[dict] = []
    for q in today.get("intent_questions") or []:           # W6-спец
        steps.append({"kind": "info", "text": f"🎯 {q}"})
    combined = (f"📌 <b>Фокус дня</b>\n{today['focus']}\n\n📝 <b>Задание дня</b>\n{_task_text(today)}"
                "\n\n<i>Занимайтесь днём, а вечером вернитесь закрыть день.</i>")
    steps.append({"kind": "info", "text": combined})
    # §8.4 — аудио отдельным сообщением: кнопка «Слушать» НЕ убирается при «Далее».
    # Доставка (файл/URL/кэш конкретного языка) резолвится по требованию через api.resolve_audio.
    if today.get("audio"):
        a = today["audio"]
        steps.append({"kind": "audio", "code": a["code"], "title": a.get("title")})
    # текст — независимая от аудио запись (своя смена, свой day_range), поэтому у дня
    # может не быть ни одной, обеих или только одной из них.
    if today.get("text"):
        tx = today["text"]
        steps.append({"kind": "text", "code": tx["code"], "title": tx.get("title")})
    return steps


def _build_evening_steps(today: dict) -> list[dict]:
    """Вечерняя сессия: закрыть день — статус задания + квиз + рефлексия."""
    if today.get("schema") == 2:
        return _build_evening_steps_v2(today)
    steps: list[dict] = []
    steps.append({"kind": "focustask",
                  "text": f"📝 <b>Задание дня</b>\n{_task_text(today)}\n\nКак прошло сегодня?"})
    quiz = today.get("quiz") or {}
    if quiz.get("question"):
        steps.append({"kind": "quiz", "question": quiz["question"], "options": quiz.get("options", [])})
    for q in today.get("reflection", []):
        steps.append({"kind": "free_text", "prompt": q})
    return steps


def _phase_summary(phase: str, answers: dict, opts: dict) -> str:
    """Свернуть блок маркеров фазы в строку иконок-градаций.

    У модулей два стиля вариантов: фиксированная шкала Да/Скорее да/Скорее нет/Нет (BOUND)
    и свободные формулировки (REAL, «есть ощущение движения» / «скорее пауза» / …). Для
    первого берём иконку по подписи, для второго — по позиции в списке: варианты в контенте
    идут от «лучше» к «хуже», поэтому позиция и есть градация. Иначе у половины модулей
    сводка была бы из одних точек.
    """
    head = "☀️ Утро:" if phase == "morning" else "🌙 Вечер:"
    icons = []
    for idx in sorted(opts):
        ci = answers.get(str(idx))
        options = opts[idx]
        if ci is None or ci >= len(options):
            icons.append("·")
            continue
        label = options[ci]
        if label in MARKER_ICONS:
            icons.append(MARKER_ICONS[label])
        else:
            icons.append(SCALE_ICONS[_scale_pos(ci, len(options))])
    return f"{head} {' '.join(icons)}"


def _scale_pos(ci: int, n: int) -> int:
    """Позиция варианта (0 — первый/«лучший») → ступень шкалы 0..4 для SCALE_ICONS,
    где 4 = «полный круг». Один вариант — считаем серединой."""
    if n <= 1:
        return 2
    return 4 - round(ci * 4 / (n - 1))


def _chunk_text(s: str, limit: int = 3500) -> list[str]:
    """Разбить длинный текст практики на сообщения в пределах лимита Telegram (4096)."""
    if len(s) <= limit:
        return [s]
    parts: list[str] = []
    buf: list[str] = []
    length = 0
    for para in s.split("\n\n"):
        if buf and length + len(para) + 2 > limit:
            parts.append("\n\n".join(buf))
            buf, length = [], 0
        buf.append(para)
        length += len(para) + 2
    if buf:
        parts.append("\n\n".join(buf))
    return parts


# ── запуск дня ────────────────────────────────────────────────────────────────

async def show_today(target: Message, state: FSMContext, eid: int, *, force: bool = False):
    data = await state.get_data()
    mode = data.get("mode", "normal")
    today = await api.today(eid)
    st = today["status"]
    if st == "completed" and today.get("schema") == 2:
        # v2: финального продукта и постмодуля нет — тест программы уже пройден
        await target.answer(texts.PROGRAM_COMPLETED_V2, reply_markup=main_menu_kb())
        return
    if st == "program_test_due":
        kind = today.get("kind", "entry")
        await state.update_data(eid=eid)
        await target.answer(
            texts.PROGRAM_TEST_DUE.get(kind, texts.PROGRAM_TEST_DUE["entry"]),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📋 Пройти тест", callback_data="pt_start")]]))
        return
    if st == "completed":
        await target.answer(
            "🏁 Модуль пройден. Спасибо за эту работу с собой.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📜 Собрать личный продукт", callback_data="finalproduct")],
                [InlineKeyboardButton(text="🧭 Смежные направления", callback_data="postmodule")],
                [InlineKeyboardButton(text="🪞 Итог модуля (ИИ)", callback_data="insight")]]))
        return
    if st == "selfcheck_due":
        await target.answer(
            f"Неделя {today['week']} пройдена. Пора подвести итоги.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🧾 Пройти самопроверку", callback_data="sc_start")]]))
        return
    session = today.get("session", "morning")
    if session == "morning":
        if today.get("done_today") and not force:         # день уже закрывали сегодня
            await target.answer(texts.COME_BACK_TOMORROW, reply_markup=main_menu_kb())
            return
        # начало недели — показываем клиентский вводный экран недели (один раз, в день 1)
        if today.get("day") == 1 and today.get("week_intro"):
            await target.answer(texts.week_intro(today["week_intro"]))
        steps = _build_morning_steps(today)
        header = f"🌅 Открываем день. Неделя {today['week']}, день {today['day']}: <b>{today['day_title']}</b>"
    else:
        steps = _build_evening_steps(today)
        header = f"🌇 Закрываем день. Неделя {today['week']}, день {today['day']}: <b>{today['day_title']}</b>"
    await state.update_data(eid=eid, day_session=session, day_steps=steps, day_i=0,
                            day_active=True, day_task_status=None,
                            day_quiz=None, day_reflection=[])
    await state.set_state(DayStates.running)
    await target.answer(header)
    await _render_new(target, state)


async def resume_if_active(target: Message, state: FSMContext) -> bool:
    """Если день начат, но прерван (ушли в меню/ИИ) — вернуть на текущий шаг."""
    data = await state.get_data()
    if data.get("day_active") and data.get("day_steps"):
        await state.set_state(DayStates.running)
        await target.answer("↩️ Продолжаем день — вот текущий шаг:")
        await _render_new(target, state)
        return True
    return False


@router.callback_query(F.data == "resume_day")
async def cb_resume_day(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    if not await resume_if_active(cb.message, state):
        await cb.message.answer("Активного дня нет. Откройте «📅 Сегодня».")


@router.message(F.text == "⏭ Пропустить ожидание")
async def cmd_skip_wait(msg: Message, state: FSMContext):
    """Пропустить ожидание: сразу открыть вечернюю часть или следующий день (без гейта).
    Пункт главного меню (не кнопка под сообщением) — чтобы не нажималось рефлекторно
    сразу после закрытия дня, доступно всем режимам."""
    await state.set_state(None)
    eid = await resolve_eid(msg.from_user.id, state)
    if not eid:
        await msg.answer("Активной программы нет. Откройте «📅 Сегодня».")
        return
    await show_today(msg, state, eid, force=True)


async def _render_new(target: Message, state: FSMContext):
    """Отрисовать текущий шаг НОВЫМ сообщением (начало блока / некарточный шаг)."""
    data = await state.get_data()
    step = data["day_steps"][data["day_i"]]
    k = step["kind"]
    if k == "quiz":
        await target.answer(f"❓ {step['question']}", reply_markup=options_kb(step["options"], "qz"))
    elif k == "focustask":
        await target.answer(step["text"], reply_markup=task_status_kb())
    elif k == "info":
        await target.answer(step["text"], reply_markup=next_kb())
    elif k == "audio":
        # аудио-шаг: кнопка «Слушать» + «Отметить» + «Далее»; при «Далее» разметку НЕ убираем,
        # чтобы кнопка «Слушать» осталась в чате и запись не «пропадала»
        title = step.get("title") or "Аудио-практика"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎧 Слушать аудио дня", callback_data="daudio")],
            [InlineKeyboardButton(text="✅ Отметить как прослушано", callback_data="daudio_mark")],
            [InlineKeyboardButton(text="Далее ▶️", callback_data="daudio_next")]])
        await target.answer(f"🎧 <b>{title}</b>\nАудио-практика дня — можно слушать в любой момент.",
                            reply_markup=kb)
    elif k == "text":
        # текст — независимая от аудио практика: тело живёт в БД, файла нет, поэтому
        # показываем сразу (в отличие от аудио, где сначала показывается кнопка «Слушать»).
        title = step.get("title") or "Текстовая практика"
        try:
            info = await api.resolve_text(step["code"], "ru")
            body = (info.get("body") or "").strip()
            # v2: только сегодняшняя часть пары дней (вчерашняя осталась выше в чате)
            parts = info.get("parts") or []
            if step.get("part") and 0 < step["part"] <= len(parts):
                body = parts[step["part"] - 1].strip()
        except Exception:
            body = ""
        if step.get("label"):
            title = f"{title} · {step['label']}"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Отметить как прочитано", callback_data="dtext_read")],
            [InlineKeyboardButton(text="Далее ▶️", callback_data="dtext_next")]])
        if not body:
            await target.answer(f"📖 <b>{title}</b>\n\nТекст пока недоступен.", reply_markup=kb)
            return
        parts = _chunk_text(f"📖 <b>{title}</b>\n\n{body}")
        for part in parts[:-1]:
            await target.answer(part)
        await target.answer(parts[-1], reply_markup=kb)
    elif k == "free_text":
        await target.answer(f"✍️ {step['prompt']}\n\n<i>Ответьте текстом или надиктуйте голосовым 🎤</i>",
                            reply_markup=skip_kb())


async def _next_new(target: Message, state: FSMContext):
    """Перейти к следующему шагу новым сообщением (или завершить день)."""
    data = await state.get_data()
    i = data["day_i"] + 1
    if i >= len(data["day_steps"]):
        await _finish_day(target, state)
        return
    await state.update_data(day_i=i)
    await _render_new(target, state)


async def _finish_day(target: Message, state: FSMContext):
    data = await state.get_data()
    mode = data.get("mode", "normal")
    eid = data["eid"]
    await state.update_data(day_active=False)            # день больше не в процессе
    if data.get("day_session") == "morning":
        await api.open_day(eid)
        await state.set_state(None)
        # утро закрыто — предлагаем подождать вечера; пропуск ожидания — в главном меню,
        # не отдельной кнопкой тут (чтобы не нажималось рефлекторно сразу после действия).
        # reply_markup здесь же — чтобы Telegram точно обновил клавиатуру снизу новой кнопкой.
        await target.answer(texts.DAY_OPENED, reply_markup=main_menu_kb())
        return
    # вечер — закрываем день
    res = await api.close_day(
        eid, task_status=data["day_task_status"],
        quiz_answer=data["day_quiz"], reflection=data["day_reflection"],
    )
    await state.set_state(None)
    status = res.get("status")
    if status == "selfcheck_due":
        await show_today(target, state, eid)
    else:
        # день закрыт — подождать завтра; пропуск ожидания — в главном меню (reply_markup
        # здесь же, чтобы Telegram точно обновил клавиатуру снизу новой кнопкой)
        await target.answer(texts.DAY_DONE, reply_markup=main_menu_kb())


# ── квиз ──────────────────────────────────────────────────────────────────────

@router.callback_query(DayStates.running, F.data.startswith("qz:"))
async def cb_quiz(cb: CallbackQuery, state: FSMContext):
    idx = int(cb.data.split(":")[1])
    data = await state.get_data()
    step = data["day_steps"][data["day_i"]]
    chosen = step["options"][idx] if idx < len(step["options"]) else str(idx)
    await state.update_data(day_quiz=chosen)
    await cb.answer()
    await cb.message.edit_text(f"❓ {step['question']}\n✔️ <i>{chosen}</i>")
    await _next_new(cb.message, state)


# ── фокус+задание (статус) и info ──────────────────────────────────────────────

@router.callback_query(DayStates.running, F.data.startswith("task:"))
async def cb_task(cb: CallbackQuery, state: FSMContext):
    status = cb.data.split(":")[1]
    await state.update_data(day_task_status=status)
    label = {"DONE": "✅ Сделано", "PARTIAL": "◻️ Частично", "NOT_DONE": "✖️ Не сделано"}.get(status, status)
    data = await state.get_data()
    await cb.answer()
    await cb.message.edit_text(data["day_steps"][data["day_i"]]["text"] + f"\n\n<b>{label}</b>")
    await _next_new(cb.message, state)


@router.callback_query(DayStates.running, F.data == "daudio")
async def cb_audio(cb: CallbackQuery, state: FSMContext):
    """Прислать аудио-практику дня. Кнопки на сообщении НЕ трогаем — можно переслушать.

    Доставка через backend `resolve_audio` (§ аудио: многоязычность, каналы, storage-agnostic):
    язык пока всегда 'ru' (переключатель языка — отдельная будущая фича, интейк/данные уже
    поддерживают User.preferred_language, бот пока его не спрашивает). Резолвер сам фолбэкнет
    на ru, если запрошенного языка ещё нет. Если публичный URL уже настроен (домен/S3) —
    отдаём Telegram сразу ссылку (он сам скачает); иначе — локальный файл с общего volume.
    Кэш file_id пишем в backend (переживает рестарт бота/контейнера), не в FSM.
    """
    data = await state.get_data()
    step = data["day_steps"][data["day_i"]]
    if step.get("kind") != "audio":
        await cb.answer()
        return
    await cb.answer("Отправляю аудио…")
    title = step.get("title") or "Аудио-практика"
    try:
        info = await api.resolve_audio(step["code"], "ru")
    except Exception:
        await cb.message.answer("🎧 Аудио пока недоступно для этого дня.")
        return
    tg_id = (info.get("cached") or {}).get("telegram")
    if tg_id:
        await cb.message.answer_audio(tg_id, title=title)
        return
    if info.get("url"):
        sent = await cb.message.answer_audio(info["url"], title=title)
    else:
        path = AUDIO_DIR / info["storage_key"] if info.get("storage_key") else None
        if not path or not path.is_file():
            await cb.message.answer("🎧 Аудио пока недоступно для этого дня.")
            return
        sent = await cb.message.answer_audio(FSInputFile(path), title=title)
    if sent.audio and sent.audio.file_id:
        try:
            await api.cache_audio(step["code"], info["language"], "telegram", sent.audio.file_id)
        except Exception:
            pass  # кэш — не критично; при сбое просто отправим файл снова в следующий раз


@router.callback_query(DayStates.running, F.data == "daudio_next")
async def cb_audio_next(cb: CallbackQuery, state: FSMContext):
    """«Далее» с аудио-шага: НЕ убираем кнопки (аудио остаётся доступным), просто дальше."""
    await cb.answer()
    await _next_new(cb.message, state)


@router.callback_query(DayStates.running, F.data == "daudio_mark")
async def cb_audio_mark(cb: CallbackQuery, state: FSMContext):
    """Отметить аудио-практику прослушанной — пишется в дневник (как и текст)."""
    data = await state.get_data()
    step = data["day_steps"][data["day_i"]]
    if step.get("kind") != "audio":
        await cb.answer()
        return
    try:
        await api.log_practice(data["eid"], kind="audio", code=step["code"], title=step.get("title"))
    except Exception:
        await cb.answer("Не получилось отметить, попробуйте ещё раз")
        return
    await cb.answer("Отмечено ✅")
    await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎧 Слушать аудио дня", callback_data="daudio")],
        [InlineKeyboardButton(text="Далее ▶️", callback_data="daudio_next")]]))


@router.callback_query(DayStates.running, F.data == "dtext_read")
async def cb_text_read(cb: CallbackQuery, state: FSMContext):
    """Отметить текстовую практику прочитанной — пишется в дневник (как и аудио)."""
    data = await state.get_data()
    step = data["day_steps"][data["day_i"]]
    if step.get("kind") != "text":
        await cb.answer()
        return
    try:
        await api.log_practice(data["eid"], kind="text", code=step["code"], title=step.get("title"))
    except Exception:
        await cb.answer("Не получилось отметить, попробуйте ещё раз")
        return
    await cb.answer("Отмечено ✅")
    # кнопку «отметить» убираем — осталось только «Далее»
    await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Далее ▶️", callback_data="dtext_next")]]))


@router.callback_query(DayStates.running, F.data == "dtext_next")
async def cb_text_next(cb: CallbackQuery, state: FSMContext):
    """«Далее» с текстового шага: как и аудио — кнопки до этого НЕ убираем, можно перечитать."""
    await cb.answer()
    await _next_new(cb.message, state)


@router.callback_query(DayStates.running, F.data == "dnext")
async def cb_next(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=None)
    await _next_new(cb.message, state)


# ── рефлексии (свободный текст / голос) ────────────────────────────────────────

@router.callback_query(DayStates.running, F.data == "dskip")
async def cb_skip(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if data["day_steps"][data["day_i"]]["kind"] != "free_text":
        await cb.answer()
        return
    refl = data["day_reflection"]
    refl.append("")
    await state.update_data(day_reflection=refl)
    await cb.answer("Пропущено")
    await cb.message.edit_reply_markup(reply_markup=None)
    await _next_new(cb.message, state)


@router.message(DayStates.running)
async def msg_free_text(msg: Message, state: FSMContext):
    if msg.text in MENU_TEXTS:                            # кнопка меню — выходим из дня, пропускаем дальше
        await state.set_state(None)
        raise SkipHandler()
    data = await state.get_data()
    if data["day_steps"][data["day_i"]]["kind"] != "free_text":
        return
    if msg.text == "/skip":
        text = ""
    else:
        text = await message_text(msg)                   # голос → Whisper, иначе текст
        if text is None:
            return
    refl = data["day_reflection"]
    refl.append(text)
    await state.update_data(day_reflection=refl)
    await _next_new(msg, state)


# ── недельная самопроверка ────────────────────────────────────────────────────

@router.callback_query(F.data == "sc_start")
async def cb_selfcheck_start(cb: CallbackQuery, state: FSMContext):
    """Итоги недели: сначала блок маркеров (10 вопросов о состоянии — раз в неделю,
    а не каждый день), затем вопросы самопроверки с весами."""
    data = await state.get_data()
    eid = data.get("eid")
    payload = await api.selfcheck_questions(eid)
    markers = [{"phase": "morning", **mk} for mk in payload.get("morning_markers") or []]
    markers += [{"phase": "evening", **mk} for mk in payload.get("evening_markers") or []]
    await state.update_data(
        sc_questions=payload["questions"], sc_idx=0, sc_answers={},
        sc_markers=markers, sc_mk_i=0, sc_morning={}, sc_evening={},
        sc_mopts={mk["idx"]: mk["options"] for mk in markers if mk["phase"] == "morning"},
        sc_eopts={mk["idx"]: mk["options"] for mk in markers if mk["phase"] == "evening"},
        sc_v2=payload.get("schema") == 2, sc_title=payload.get("title"), sc_intro=payload.get("intro"))
    await state.set_state(SelfcheckStates.answering)
    await cb.answer()
    if markers:
        await cb.message.answer("🧾 Итоги недели. Сначала — как прошла неделя по ощущениям.")
        await _sc_ask_marker(cb.message, state, 0)
        return
    await _sc_ask_first_question(cb.message, state)


async def _sc_ask_marker(target: Message, state: FSMContext, i: int):
    data = await state.get_data()
    mk = data["sc_markers"][i]
    emoji = "☀️" if mk["phase"] == "morning" else "🌙"
    await target.answer(f"{emoji} {mk['question']}", reply_markup=marker_kb(mk["options"], "scmk"))


async def _sc_ask_first_question(target: Message, state: FSMContext):
    data = await state.get_data()
    qs = data["sc_questions"]
    if not qs:
        # у модуля пока нет недельной самопроверки (например, контент ещё не добавлен) —
        # завершаем сразу после маркеров, без обращения к qs[0].
        await _sc_finish(target, state, {})
        return
    if data.get("sc_v2"):
        intro = data.get("sc_title") or "Вопросы недели"
        if data.get("sc_intro"):
            intro += f"\n{data['sc_intro']}"
        await target.answer(f"🧾 <b>{intro}</b>\n<i>Без оценок и выводов — ответы просто "
                            "сохраняются. Любой вопрос можно пропустить.</i>")
    sent = await target.answer(f"🧾 {_sc_head(data)} — вопрос 1/{len(qs)}\n\n{qs[0]['question']}",
                               reply_markup=_sc_kb(data, qs[0]["options"]))
    await state.update_data(sc_msg_id=sent.message_id)


def _sc_head(data: dict) -> str:
    return "Вопросы недели" if data.get("sc_v2") else "Итоги недели"


def _sc_kb(data: dict, options: list[str]) -> InlineKeyboardMarkup:
    """v1 — варианты; v2 — плюс «Пропустить» (ответ не обязателен, стандарт §6)."""
    kb = options_kb(options, "sc")
    if data.get("sc_v2"):
        kb.inline_keyboard.append([InlineKeyboardButton(text="⏭ Пропустить", callback_data="sc:skip")])
    return kb


async def _sc_finish(target: Message, state: FSMContext, answers: dict[str, int]):
    data = await state.get_data()
    if not data.get("sc_v2"):
        await target.answer("🧾 Подвожу итоги недели…")
    res = await api.selfcheck(data["eid"], {int(k): v for k, v in answers.items()},
                              morning=data.get("sc_morning"), evening=data.get("sc_evening"))
    await state.set_state(None)
    if data.get("sc_v2"):
        # v2: без разбора ИИ — стандарт запрещает автоматические интерпретации (§7)
        await target.answer(texts.selfcheck_result(res), reply_markup=main_menu_kb())
        return
    await target.answer(
        texts.selfcheck_result(res),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🪞 Разбор недели (ИИ)", callback_data="week_insight")]]))


@router.callback_query(SelfcheckStates.answering, F.data.startswith("scmk:"))
async def cb_sc_marker(cb: CallbackQuery, state: FSMContext):
    """Недельные маркеры: вопросы перекрываются на месте, в конце блока фазы — сводка иконками."""
    choice = int(cb.data.split(":")[1])
    data = await state.get_data()
    i = data["sc_mk_i"]
    markers = data["sc_markers"]
    mk = markers[i]
    phase = mk["phase"]
    key = "sc_" + phase
    answers = data[key]
    answers[str(mk["idx"])] = choice
    await state.update_data(**{key: answers})
    await cb.answer()

    nxt = markers[i + 1] if i + 1 < len(markers) else None
    if nxt and nxt["phase"] == phase:
        await state.update_data(sc_mk_i=i + 1)
        emoji = "☀️" if phase == "morning" else "🌙"
        await cb.message.edit_text(f"{emoji} {nxt['question']}",
                                   reply_markup=marker_kb(nxt["options"], "scmk"))
        return
    # конец блока фазы — замораживаем карточку в сводку иконками
    opts = data["sc_mopts"] if phase == "morning" else data["sc_eopts"]
    await cb.message.edit_text(_phase_summary(phase, answers, opts))
    if nxt:
        await state.update_data(sc_mk_i=i + 1)
        await _sc_ask_marker(cb.message, state, i + 1)
        return
    await _sc_ask_first_question(cb.message, state)


@router.callback_query(SelfcheckStates.answering, F.data.startswith("sc:"))
async def cb_sc_answer(cb: CallbackQuery, state: FSMContext):
    raw = cb.data.split(":")[1]
    data = await state.get_data()
    qs, i = data["sc_questions"], data["sc_idx"]
    answers = data["sc_answers"]
    if raw != "skip":                                  # v2: вопрос можно пропустить
        answers[str(qs[i]["q"])] = int(raw)
    await cb.answer()
    if i + 1 < len(qs):
        # следующий вопрос самопроверки перекрывает текущий (как в онбординге)
        await state.update_data(sc_idx=i + 1, sc_answers=answers)
        await cb.message.edit_text(f"🧾 {_sc_head(data)} — вопрос {i + 2}/{len(qs)}\n\n{qs[i + 1]['question']}",
                                   reply_markup=_sc_kb(data, qs[i + 1]["options"]))
        return
    await _sc_finish(cb.message, state, answers)


# ── v2: тест программы (входной / финальный) ─────────────────────────────────

@router.callback_query(F.data == "pt_start")
async def cb_program_test_start(cb: CallbackQuery, state: FSMContext):
    """Входной (перед неделей 1) или финальный (после недели 6) тест. Самоотчёт без
    баллов и выводов, вопросы можно пропускать; блоки автора — до старта / после финиша."""
    data = await state.get_data()
    eid = data.get("eid") or await resolve_eid(cb.from_user.id, state)
    await cb.answer()
    if not eid:
        return
    test = await api.program_test(eid)
    await state.update_data(eid=eid, pt=test, pt_i=0, pt_answers={})
    await state.set_state(ProgramTestStates.answering)
    head = f"📋 <b>{test.get('title') or 'Тест программы'}</b>"
    if test.get("intro"):
        head += f"\n{test['intro']}"
    await cb.message.answer(f"{head}\n\n{texts.PROGRAM_TEST_NOTE}")
    if test["kind"] == "entry":
        for b in test.get("blocks") or []:
            await cb.message.answer(texts.block(b))
    if not test.get("questions"):
        await _pt_finish(cb.message, state)
        return
    await _pt_ask(cb.message, state, edit=False)


def _pt_kb(scale: list[str]) -> InlineKeyboardMarkup:
    kb = options_kb(scale, "pt")
    kb.inline_keyboard.append([InlineKeyboardButton(text="⏭ Пропустить", callback_data="pt:skip")])
    return kb


async def _pt_ask(target: Message, state: FSMContext, *, edit: bool):
    data = await state.get_data()
    test, i = data["pt"], data["pt_i"]
    qs = test["questions"]
    text = f"📋 Вопрос {i + 1}/{len(qs)}\n\n{qs[i]['text']}"
    if edit:
        await target.edit_text(text, reply_markup=_pt_kb(test["scale"]))
    else:
        await target.answer(text, reply_markup=_pt_kb(test["scale"]))


@router.callback_query(ProgramTestStates.answering, F.data.startswith("pt:"))
async def cb_program_test_answer(cb: CallbackQuery, state: FSMContext):
    raw = cb.data.split(":")[1]
    data = await state.get_data()
    test, i, answers = data["pt"], data["pt_i"], data["pt_answers"]
    if raw != "skip":
        answers[test["questions"][i]["id"]] = int(raw)
    await cb.answer()
    if i + 1 < len(test["questions"]):
        await state.update_data(pt_i=i + 1, pt_answers=answers)
        await _pt_ask(cb.message, state, edit=True)
        return
    await state.update_data(pt_answers=answers)
    await cb.message.edit_reply_markup(reply_markup=None)
    await _pt_finish(cb.message, state)


async def _pt_finish(target: Message, state: FSMContext):
    data = await state.get_data()
    test = data["pt"]
    await api.submit_program_test(data["eid"], data.get("pt_answers") or {})
    await state.set_state(None)
    kind = test["kind"]
    await target.answer(texts.PROGRAM_TEST_DONE[kind], reply_markup=main_menu_kb())
    if kind == "final":
        for b in test.get("blocks") or []:
            await target.answer(texts.block(b))
        return
    await show_today(target, state, data["eid"])


@router.callback_query(F.data == "week_insight")
async def cb_week_insight(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    eid = data.get("eid")
    if not eid:
        await cb.answer("Нет активной программы", show_alert=True)
        return
    await cb.answer("Собираю разбор…")
    r = await api.week_insight(eid)
    await cb.message.answer(r["text"])


@router.callback_query(F.data.startswith("module_insight:"))
async def cb_module_insight(cb: CallbackQuery, state: FSMContext):
    eid = int(cb.data.split(":", 1)[1])
    await cb.answer("Собираю разбор модуля…")
    r = await api.insight(eid)
    await cb.message.answer(r["text"])


# ── постмодуль: смежные направления (§15) ─────────────────────────────────────

@router.callback_query(F.data == "postmodule")
async def cb_postmodule_start(cb: CallbackQuery, state: FSMContext):
    """После завершения модуля: REAL — тест 21 вопрос; BOUND — сразу маршрут по флагам."""
    data = await state.get_data()
    eid = data.get("eid")
    if not eid:
        await cb.answer("Нет активной программы", show_alert=True)
        return
    await cb.answer()
    payload = await api.postmodule_questions(eid)
    kind = payload.get("kind")

    if kind == "flags":                                   # BOUND — вопросов нет
        res = await api.postmodule(eid)
        await cb.message.answer(texts.postmodule_result(res))
        return
    if kind != "test":                                    # none — у модуля нет постмодуля
        await cb.message.answer("Для этой программы смежные направления не предусмотрены.")
        return

    # REAL — разворачиваем 7 тем × 3 вопроса в линейный список, помним тег каждого
    flat = []
    for t in payload["topics"]:
        for q in t["questions"]:
            flat.append({"tag": t["tag"], "question": q["question"], "options": q["options"]})
    await state.update_data(pm_flat=flat, pm_idx=0, pm_answers={})
    await state.set_state(PostmoduleStates.answering)
    q0 = flat[0]
    await cb.message.answer(
        "🧭 <b>Смежные направления</b>\nНесколько вопросов, чтобы подсказать, какая тема "
        "может быть близка следующей. Это не отменяет пройденное — только ориентир.\n\n"
        f"Вопрос 1/{len(flat)}\n\n{q0['question']}",
        reply_markup=options_kb(q0["options"], "pm"))


@router.callback_query(PostmoduleStates.answering, F.data.startswith("pm:"))
async def cb_pm_answer(cb: CallbackQuery, state: FSMContext):
    idx = int(cb.data.split(":")[1])
    data = await state.get_data()
    flat, i = data["pm_flat"], data["pm_idx"]
    answers = data["pm_answers"]                            # {tag: [i,i,i]}
    tag = flat[i]["tag"]
    answers.setdefault(tag, []).append(idx)
    await cb.answer()
    if i + 1 < len(flat):
        await state.update_data(pm_idx=i + 1, pm_answers=answers)
        nq = flat[i + 1]
        await cb.message.edit_text(f"🧭 Смежные направления — вопрос {i + 2}/{len(flat)}\n\n{nq['question']}",
                                   reply_markup=options_kb(nq["options"], "pm"))
        return
    await cb.message.edit_text("🧭 Собираю ориентир…")
    res = await api.postmodule(data["eid"], answers)
    await state.set_state(None)
    await cb.message.answer(texts.postmodule_result(res))


# ── финальный личный продукт (§14) ────────────────────────────────────────────

async def _fp_show_section(target: Message, state: FSMContext):
    """Показать текущую секцию продукта (заголовок + подсказка) и ждать ответ/пропуск."""
    data = await state.get_data()
    secs, i = data["fp_sections"], data["fp_idx"]
    sec = secs[i].strip()
    await target.answer(
        f"📜 <b>{data['fp_title']}</b>  ({i + 1}/{len(secs)})\n\n{sec}\n\n"
        "<i>Ответьте текстом, надиктуйте голосом 🎤 или пропустите.</i>",
        reply_markup=skip_kb())


@router.callback_query(F.data == "finalproduct")
async def cb_finalproduct_start(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    eid = data.get("eid")
    if not eid:
        await cb.answer("Нет активной программы", show_alert=True)
        return
    await cb.answer()
    tpl = await api.final_product_template(eid)
    if not tpl.get("exists") or not tpl.get("sections"):
        await cb.message.answer("Для этой программы личный продукт не предусмотрен.")
        return
    await state.update_data(fp_title=tpl["title"], fp_sections=tpl["sections"],
                            fp_idx=0, fp_answers=[])
    await state.set_state(FinalProductStates.filling)
    await cb.message.answer(
        f"📜 <b>{tpl['title']}</b>\nСоберём ваш личный итог модуля — по одному пункту. "
        "Это ваши слова, а не теория; любой пункт можно пропустить и вернуться позже.")
    await _fp_show_section(cb.message, state)


@router.callback_query(FinalProductStates.filling, F.data == "dskip")
async def cb_fp_skip(cb: CallbackQuery, state: FSMContext):
    await cb.answer("Пропущено")
    await cb.message.edit_reply_markup(reply_markup=None)
    await _fp_advance(cb.message, state, "")


@router.message(FinalProductStates.filling)
async def msg_fp_fill(msg: Message, state: FSMContext):
    if msg.text in MENU_TEXTS:                            # кнопка меню — выходим из сбора
        await state.set_state(None)
        raise SkipHandler()
    if msg.text == "/skip":
        text = ""
    else:
        text = await message_text(msg)                   # голос → Whisper, иначе текст
        if text is None:
            return
    await _fp_advance(msg, state, text)


async def _fp_advance(target: Message, state: FSMContext, answer: str):
    data = await state.get_data()
    answers = data["fp_answers"]
    answers.append(answer)
    i = data["fp_idx"] + 1
    if i < len(data["fp_sections"]):
        await state.update_data(fp_idx=i, fp_answers=answers)
        await _fp_show_section(target, state)
        return
    # все секции пройдены — сохранить (instance + дневник) и показать собранное
    await state.update_data(fp_answers=answers)
    res = await api.final_product_save(data["eid"], answers)
    await state.set_state(None)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📎 Скачать как файл (.md)", callback_data=f"achfile:{data['eid']}")],
        [InlineKeyboardButton(text="🪞 Разбор всего модуля (ИИ)", callback_data=f"module_insight:{data['eid']}")]])
    await target.answer(
        "✅ Готово! Ваш личный итог сохранён в «🏆 Личные достижения» "
        "(раздел «🧭 Мой путь»).\n\n" + res["text"], reply_markup=kb)
