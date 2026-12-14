"""Конвертер RELEASE (Markdown) → content/modules/*.yaml схемы 2 (#35).

    cd backend
    python -m scripts.convert_release                 # все десять программ → content/modules/
    python -m scripts.convert_release --only ANX,BURN # выборочно
    python -m scripts.convert_release --check         # ничего не пишет: сверяет YAML в репозитории с исходниками

Правила:
  * тексты переносятся дословно; меняются только оформление (разметка Markdown, номера «1.» / «Шаг 1.»,
    экранирование «1\\.», точка в конце названия шага/варианта шкалы, ЗАГЛАВНЫЕ заголовки недель и дней —
    в обычный регистр);
  * каждая непустая строка исходника должна попасть в YAML либо быть явно отнесена к служебным
    (метка, заголовок, дубль входного теста в финальном). Иначе конвертер падает и называет файл:строку;
  * структура проверяется `app.content_v2.check_module`;
  * ничего не додумывается: чего в RELEASE нет (например, привязки MP3) — в YAML нет.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app import content_v2
from scripts import release_md as R

REPO = Path(__file__).resolve().parents[2]
RELEASES = REPO / "materials" / "releases" / "2026-11-23"
OUT_DIR = REPO / "content" / "modules"
REGISTRY = REPO / "content" / "programs.yaml"
CONTENT_VERSION = "2.0.0"

AGREE5 = ["Совсем нет", "Скорее нет", "Частично", "Скорее да", "Да, уверенно"]
FREQ5 = ["Ни разу", "Редко", "Иногда", "Часто", "Очень часто"]


class ConvertError(Exception):
    pass


@dataclass
class Ctx:
    """Состояние разбора одного файла: журнал строк и список замечаний."""
    file: str
    code: str                                   # канонический код программы (ANX)
    raw_lines: list[R.Line]
    used: dict[int, str] = field(default_factory=dict)       # № строки → роль
    issues: list[str] = field(default_factory=list)          # ошибки (останавливают конвертацию)
    notes: list[str] = field(default_factory=list)           # неоднозначности для отчёта
    scales: dict[str, list[str]] = field(default_factory=dict)

    def mark(self, lines, role: str) -> None:
        for ln in lines if isinstance(lines, (list, tuple)) else [lines]:
            if not ln.blank:
                self.used.setdefault(ln.no, role)

    def mark_no(self, no: int, role: str) -> None:
        self.used.setdefault(no, role)

    def err(self, where: str, msg: str) -> None:
        self.issues.append(f"{Path(self.file).name}:{where}: {msg}")

    def note(self, where: str, msg: str) -> None:
        self.notes.append(f"{Path(self.file).name}:{where}: {msg}")


# ── текстовые помощники ──────────────────────────────────────────────────────

_BULLET = re.compile(r"^\s*(?:(\d+)\s*\\?[.)]|[-•*])\s+(.*)$")
_STEP = re.compile(r"^(?:шаг|действие)\s*(\d+)\s*[.:)]\s*(.*)$", re.I)


def norm_ws(s: str) -> str:
    return re.sub(r"[ \t]+", " ", s.replace("\\.", ".")).strip()


def sentence_case(s: str) -> str:
    """ЗАГЛАВНЫЕ → обычный регистр (только если вся строка заглавными)."""
    letters = [c for c in s if c.isalpha()]
    if len(letters) >= 4 and all(c.isupper() for c in letters):
        low = s.lower()
        return low[:1].upper() + low[1:]
    return s


def plain(raw: str) -> str:
    """Снять разметку Markdown (формат, не содержание): «# », **жирный**, *курсив*, экранирование «\\.»."""
    t = raw.strip()
    t = re.sub(r"^#{1,6}\s+", "", t)
    t = t.replace("\\.", ".").replace("\\*", "*").replace("\\_", "_")
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", t)
    return t.strip()


def para_text(par: list[R.Line]) -> str:
    """Абзац: строки через перевод строки; разметка Markdown снимается, слова не меняются."""
    return "\n".join(plain(ln.raw) for ln in par)


def join_paras(ctx: Ctx, lines: list[R.Line], role: str) -> str:
    ctx.mark(lines, role)
    return "\n\n".join(para_text(p) for p in R.paragraphs(lines))


def strip_dot(s: str) -> str:
    s = s.strip()
    return s[:-1].rstrip() if s.endswith(".") and not s.endswith("..") else s


def unquote(s: str) -> str:
    s = s.strip()
    return s[1:-1].strip() if len(s) > 2 and s[0] == "«" and s[-1] == "»" and "«" not in s[1:-1] else s


def after_label(rest: str) -> str:
    """Название после метки: «№1. «Роли»» / «1. Название» / «· Название» / «. Название» → «Название»."""
    r = rest.strip()
    r = re.sub(r"^№?\s*\d+\s*[.·:—–-]?\s*", "", r)
    r = re.sub(r"^[.·:—–-]+\s*", "", r)
    return unquote(r)


def day_title(s: str) -> str:
    return sentence_case(plain(re.sub(r"^[·\s]+", "", s.strip())))


def items_of(lines: list[R.Line]):
    """Разделить блок на элементы списка и «прочие» абзацы → (items, others), все — списки строк Line."""
    items, others = [], []
    for par in R.paragraphs(lines):
        m = _BULLET.match(par[0].raw)
        if m:
            items.append(par)
        else:
            others.append(par)
    return items, others


def item_text(par: list[R.Line]) -> str:
    first = _BULLET.match(par[0].raw)
    parts = [plain(first.group(2))] + [plain(ln.raw) for ln in par[1:]]
    return "\n".join(parts)


# ── тесты и шкалы ────────────────────────────────────────────────────────────

_QUOTED = re.compile(r"«([^«»]+)»")


def scale_name(ctx: Ctx, scale: list[str]) -> str:
    if scale == AGREE5:
        name = "agree5"
    elif scale == FREQ5:
        name = "freq5"
    else:
        known = [k for k, v in ctx.scales.items() if v == scale]
        name = known[0] if known else f"scale{len(ctx.scales) + 1}"
    ctx.scales.setdefault(name, scale)
    return name


_SCALE_LABEL = re.compile(r"^(варианты ответ(?:а|ов)?|ответы на каждый вопрос)(?:\s+для каждого вопроса)?\s*:?\s*(.*)$", re.I)
_SEP = re.compile(r"\s*(?:;|/|·|\|)\s*")


def _inline_scale(text: str) -> list[str]:
    items = [strip_dot(x) for x in _SEP.split(text.strip()) if x.strip()]
    return items if len(items) >= 4 else []


def parse_scored_block(ctx: Ctx, where: str, lines: list[R.Line], *, want: int | None):
    """Тест или вопросы недели → (intro, scale, questions, trailing) по абзацам.

    intro — абзацы до первого пронумерованного вопроса (без метки/пунктов шкалы),
    trailing — абзацы после последнего вопроса. Шкала — одно из: маркированный список; строка
    «Варианты ответа: а / б / в»; метка «Варианты ответа» и короткие строки под ней; ряд «а · б · в»
    под меткой («ОТВЕТЫ НА КАЖДЫЙ ВОПРОС»); слова в кавычках «…» в тексте вступления.
    """
    intro, scale, questions, trailing = [], [], [], []
    seen_q = False
    after_label = False
    for par in R.paragraphs(lines):
        head = par[0]
        txt = head.text.strip()
        ml = _SCALE_LABEL.match(txt)
        if ml and not seen_q:
            ctx.mark(par, "scale_label")
            full = " ".join(ln.text for ln in par)
            tail = full.split(":", 1)[1] if ":" in full else ml.group(2)
            # «Варианты ответа: а; б; в; г; д. Если …, выберите «…».» — после шкалы остаётся текст вступления
            sc_part, _, rest_txt = tail.strip().partition(". ")
            inline = _inline_scale(sc_part if rest_txt else tail)
            if inline:
                scale = inline
                if rest_txt.strip():
                    intro.append([R.Line(head.no, rest_txt.strip(), text=rest_txt.strip())])
            after_label = not inline
            continue
        m = _BULLET.match(head.raw)
        if m and m.group(1):                       # «1. …» — вопрос
            seen_q = True
            after_label = False
            if len(par) > 1 and all(_BULLET.match(ln.raw) for ln in par):
                for ln in par:                      # вопросы без пустых строк между ними
                    mm = _BULLET.match(ln.raw)
                    questions.append((int(mm.group(1)), plain(mm.group(2))))
                    ctx.mark(ln, "test_question")
            else:
                questions.append((int(m.group(1)), item_text(par)))
                ctx.mark(par, "test_question")
        elif m and not seen_q:                      # «- …» / «• …» до вопросов — вариант шкалы
            for ln in par:
                mm = _BULLET.match(ln.raw)
                scale.append(strip_dot(plain(mm.group(2) if mm else ln.raw)))
            ctx.mark(par, "scale")
        elif seen_q:
            trailing.append(par)
        elif after_label and len(par) == 1 and len(txt) <= 25 and not txt.endswith(("…", "?", ":")):
            scale.append(strip_dot(plain(head.raw)))      # голые строки под меткой
            ctx.mark(par, "scale")
        elif after_label and not scale and len(par) == 1 and len(_inline_scale(txt)) >= 4:
            scale = _inline_scale(txt)                      # «Совсем нет · Скорее нет · …»
            ctx.mark(par, "scale")
            after_label = False
        else:
            intro.append(par)
    if not scale:                                   # ряд ≥4 коротких строк без пунктуации подряд
        run = []
        for par in intro:
            t = para_text(par)
            if len(par) == 1 and len(t) <= 25 and not re.search(r"[.?:…!]$", t):
                run.append(par)
            elif len(run) >= 4:
                break
            else:
                run = []
        if len(run) >= 4:
            scale = [para_text(p_) for p_ in run]
            for p_ in run:
                intro.remove(p_)
                ctx.mark(p_, "scale")
    if not scale:
        for par in intro:                           # «… Шкала: а · б · в · г · д.» в конце абзаца вступления
            mm = re.search(r"шкала\s*:\s*(.+)$", " ".join(ln.text for ln in par), re.I)
            if mm and len(_inline_scale(mm.group(1))) >= 4:
                scale = _inline_scale(mm.group(1))
                ctx.note(f"{par[0].no}", f"шкала взята из фразы «Шкала: …» во вступлении: {scale}")
                break
    if not scale:
        for par in intro:                           # шкала в тексте: «Совсем нет», «Скорее нет», …
            q = [strip_dot(x) for x in _QUOTED.findall(" ".join(ln.raw for ln in par))]
            if len(q) >= 4:
                scale = q
                ctx.note(f"{par[0].no}", f"шкала взята из кавычек в тексте вступления: {q}")
                break
    nums = [n for n, _ in questions]
    if nums != list(range(1, len(nums) + 1)):
        ctx.err(where, f"нумерация вопросов {nums}")
    if want is not None and len(questions) != want:
        ctx.err(where, f"вопросов {len(questions)}, ожидалось {want}")
    if len(scale) < 2:
        ctx.err(where, "не найдена шкала ответов")
    return intro, scale, [t for _, t in questions], trailing


def parse_test(ctx: Ctx, sec: R.Section, where: str):
    """Входной/финальный тест → словарь + абзацы после вопросов."""
    intro, scale, questions, trailing = parse_scored_block(ctx, where, sec.lines, want=None)
    ctx.mark_no(sec.start, "label")
    intro_text = "\n\n".join(para_text(p) for p in intro)
    for p in intro:
        ctx.mark(p, "test_intro")
    return {"title": sec.title, "intro": intro_text, "scale": scale, "questions": questions}, trailing


# ── день ────────────────────────────────────────────────────────────────────

def parse_reflection(ctx: Ctx, sec: R.Section, where: str):
    """→ (два вопроса, прочие абзацы). Вопросы — пункты списка либо, если пунктов нет, абзацы."""
    ctx.mark_no(sec.start, "label")
    items, others = items_of(sec.lines)
    if items:
        qs = [item_text(p) for p in items]
        ctx.mark([ln for p in items for ln in p], "reflection")
        extra = others
    else:
        qs = [para_text(p) for p in others]
        ctx.mark([ln for p in others for ln in p], "reflection")
        extra = []
    return qs, extra


def parse_steps(ctx: Ctx, sec: R.Section, where: str):
    """Задание дня → шаги [{title?, text}].

    Если в задании есть метки «Шаг N.» — шагов ровно столько, а нумерованные пункты и маркеры внутри шага
    остаются его текстом. Если меток нет — шаг = пронумерованный пункт. Название шага (title) берётся
    только из отдельной строки-метки (жирной/заголовка): «**Шаг 1. Соберите факты.**»; в строке
    «Шаг 1. Составьте карту. Запишите…» всё — текст шага.
    """
    ctx.mark_no(sec.start, "label")
    pars = R.paragraphs(sec.lines)
    labelled = any(_STEP.match(p[0].text) or re.fullmatch(r"(?:шаг|действие)\s*\d+\s*", p[0].text.strip(), re.I) for p in pars)
    steps: list[dict] = []
    cur = None
    for par in pars:
        mbare = re.fullmatch(r"(?:шаг|действие)\s*\d+\s*", par[0].text.strip(), re.I) if len(par) == 1 else None
        if mbare:
            cur = {"structural": False, "head": "", "body": []}
            steps.append(cur)
            ctx.mark(par, "task_step_label")
            continue
        mstep = _STEP.match(par[0].text)
        if mstep:
            structural = bool(par[0].bold or par[0].level)
            first = plain(mstep.group(2))
            rest = [plain(ln.raw) for ln in par[1:]]
            cur = {"structural": structural, "head": first, "single_line": len(par) == 1,
                   "body": ["\n".join(rest)] if rest else []}
            steps.append(cur)
            ctx.mark(par, "task_step")
            continue
        mb = _BULLET.match(par[0].raw)
        if not labelled and mb and mb.group(1):
            cur = {"structural": False, "head": item_text(par), "body": []}
            steps.append(cur)
            ctx.mark(par, "task_step")
            continue
        if cur is None:
            ctx.err(where, f"абзац задания вне шага (строка {par[0].no}): {par[0].raw[:60]!r}")
            continue
        cur["body"].append(para_text(par))
        ctx.mark(par, "task_step")
    out = []
    for st in steps:
        body = [b for b in st["body"] if b]
        one_line = bool(st["head"]) and st.get("single_line", False)
        short_title = (one_line and len(st["head"]) <= 120 and not st["head"].rstrip().endswith((":", "…"))
                       and not re.search(r"[.!?]\s+\S", st["head"].rstrip().rstrip(".!?")))
        if body and (st["structural"] or short_title):
            out.append({"title": strip_dot(st["head"]), "text": "\n\n".join(body)})
        else:
            out.append({"title": None, "text": "\n\n".join([st["head"]] + body) if st["head"] else "\n\n".join(body)})
    return out


_AUDIO_QUALIFIER = re.compile(r"^(?:(?:недели|курса|программы|всего цикла)\s*\d*|день\s*\d+|\d+)\s*[.:·—–)-]*\s*", re.I)


def audio_title_from_label(rest: str) -> str:
    """Название аудио из остатка метки: «недели 2. Автор…» → «Автор…»; «программы. «Книга»» → «Книга»;
    «1. Точка» → «Точка»; «ВСЕГО ЦИКЛА» → '' (название тогда первая строка тела)."""
    r = rest.strip()
    q = _QUOTED.search(r)
    if q:
        return q.group(1).strip()
    prev = None
    while prev != r:
        prev = r
        r = _AUDIO_QUALIFIER.sub("", r, count=1).lstrip("·—–-. ").strip()
    return unquote(plain(r))


def split_audio(ctx: Ctx, sec: R.Section):
    """Аудио-раздел → (title, script, extra[(title, lines)]).

    Название — остаток метки («— «ДОМ…»»), либо первая строка тела, если она похожа на заголовок
    («Аудиопрактика недели: «Дом»», «#### «Моя карта»», «**Название**»). Внутри сценария жирные строки /
    заголовки после названия начинают отдельные блоки (завершение недели, рефлексия, следующая глава).
    """
    ctx.mark_no(sec.start, "label")
    body = list(sec.lines)
    title = ""
    rest = audio_title_from_label(sec.rest or "")
    first = next((ln for ln in body if not ln.blank), None)
    if rest:
        title = rest
    elif first is not None:
        t = first.text
        m = re.match(r"^аудиопрактика недели\s*:\s*(.+)$", t, re.I)
        if m:
            title = unquote(m.group(1).strip())
            ctx.mark(first, "audio_title")
            body = [ln for ln in body if ln is not first]
        elif (first.level or first.bold or first.caps or (t.startswith("«") and t.endswith("»") and len(t) < 90)):
            title = unquote(plain(t))
            ctx.mark(first, "audio_title")
            body = [ln for ln in body if ln is not first]
    title = sentence_case(title)
    main, extras, cur = [], [], None
    for ln in body:
        if not ln.blank and (ln.level or ln.bold) and main and any(not x.blank for x in main) \
                and (classify_extra(ln.text) or re.search(r"рефлексия|интеграция недели", ln.text, re.I)):
            cur = (ln.text, [])
            extras.append(cur)
            ctx.mark_no(ln.no, "label")
            continue
        (cur[1] if cur else main).append(ln)
    script = join_paras(ctx, main, "audio_script")
    return title, script, extras


# ── блоки: куда относить «прочие» разделы ───────────────────────────────────

# (шаблон заголовка, уровень, kind, at). Всё, что не подошло, — ошибка: решение о месте блока
# принимает человек, а не конвертер.
EXTRA_RULES = [
    (r"короткое завершение недели", "day", "week_wrap", "after_audio"),
    (r"готовая памятка", "day", "memo", "before_task"),
    (r"интеграция недели", "day", "week_integration", "after_audio"),
    (r"моя следующая глава", "day", "extra", "after_audio"),
    (r"когда стоит обратиться за помощью", "program", "help", "after_finish"),
    (r"напутствие|после программы|завершение программы|несколько слов после завершения", "program", "outro", "after_finish"),
]


def classify_extra(title: str):
    low = title.lower()
    for rx, level, kind, at in EXTRA_RULES:
        if re.search(rx, low):
            return level, kind, at
    return None


def make_block(ctx: Ctx, kind: str, title: str, lines: list[R.Line], at: str, role="block") -> dict:
    text = join_paras(ctx, lines, role)
    return {"kind": kind, "title": sentence_case(title.strip()) if title else None, "text": text, "at": at}


@dataclass
class DayOut:
    day: dict
    week_blocks: list[dict] = field(default_factory=list)
    program_blocks: list[dict] = field(default_factory=list)
    practice: tuple | None = None                # (kind 'new'|'cont', title, text, part_title)
    audio: dict | None = None
    wq: dict | None = None
    final_test: tuple | None = None              # (test dict, trailing paragraphs)


def build_day(ctx: Ctx, wn: int, day: R.Day) -> DayOut:
    where = f"W{wn}D{day.n} (стр. {day.start})"
    ctx.mark_no(day.start, "day_header")
    focus_secs = [s for s in day.sections if s.kind == "focus"]
    out_day: dict = {"d": day.n, "title": day_title(day.title)}
    blocks: list[dict] = []
    out = DayOut(out_day)

    # стартовые «lead»-строки до первой метки (в норме пусты)
    for sec in day.sections:
        if sec.kind == "lead" and any(not ln.blank for ln in sec.lines):
            blocks.append(make_block(ctx, "day_intro", "", sec.lines, "before_task"))
            ctx.note(f"{sec.start}", f"W{wn}D{day.n}: текст до метки «Фокус дня» вынесен в блок before_task")

    if len(focus_secs) != 1:
        ctx.err(where, f"меток «Фокус дня» {len(focus_secs)}")
    for sec in focus_secs:
        ctx.mark_no(sec.start, "label")
        inline = re.sub(r"^[\s.:—–-]+", "", sec.rest).strip()
        pars = R.paragraphs(sec.lines)
        if inline:
            out_day["focus"] = inline
            extra = pars
        elif pars:
            out_day["focus"] = para_text(pars[0])
            ctx.mark(pars[0], "focus")
            extra = pars[1:]
        else:
            ctx.err(where, "пустой фокус дня")
            extra = []
        if extra:
            blocks.append(make_block(ctx, "day_intro", "", [ln for p in extra for ln in p] if False else
                                     [ln for i, p in enumerate(extra) for ln in (p + ([R.Line(0, "", blank=True)] if i < len(extra) - 1 else []))],
                                     "before_task"))
            ctx.note(f"{extra[0][0].no}", f"W{wn}D{day.n}: абзацы после фокуса дня вынесены в блок before_task")

    for sec in day.sections:
        k = sec.kind
        if k in ("lead", "focus"):
            continue
        sw = f"W{wn}D{day.n} (стр. {sec.start})"
        if k in ("practice", "practice_cont"):
            ctx.mark_no(sec.start, "label")
            label = R.clean(sec.title) if False else sec.title
            title = after_label(sec.rest)
            text = join_paras(ctx, sec.lines, "practice")
            if out.practice is not None:
                ctx.err(sw, "две текстовые практики в одном дне")
            out.practice = (k, title or None, text, sec.title)
        elif k == "task":
            if day.n == content_v2.DAYS:
                blocks.append(make_block(ctx, "after_audio", sec.title, sec.lines, "after_audio"))
                ctx.mark_no(sec.start, "label")
                ctx.note(f"{sec.start}", f"W{wn}D7: «{sec.title}» в день 7 — блок after_audio (задания в день 7 нет по стандарту)")
            else:
                out_day["task"] = {"steps": parse_steps(ctx, sec, sw)}
        elif k == "reflection":
            qs, extra = parse_reflection(ctx, sec, sw)
            out_day["reflection"] = qs
            if extra:
                blocks.append(make_block(ctx, "reflection_note", "", [ln for p in extra for ln in p], "after_reflection"))
        elif k == "after_audio":
            ctx.mark_no(sec.start, "label")
            blocks.append(make_block(ctx, "after_audio", sec.title, sec.lines, "after_audio"))
        elif k == "audio":
            title, script, extras = split_audio(ctx, sec)
            if out.audio is not None and not out.audio["script"]:
                ctx.note(f"{sec.start}", f"W{wn}: две подряд метки аудио, пустая метка «{out.audio['_label']}» объединена со сценарием")
            if out.audio is None or not out.audio["script"]:
                out.audio = {"title": title or "", "script": script, "_label": sec.title}
            elif script:
                ctx.err(sw, "два аудио-сценария в одном дне")
            for etitle, elines in extras:
                if re.search(r"рефлексия", etitle, re.I):
                    qs, extra = parse_reflection(ctx, R.Section("reflection", etitle, "", 0, elines), sw)
                    out_day["reflection"] = qs
                    if extra:
                        blocks.append(make_block(ctx, "reflection_note", "", [ln for p in extra for ln in p], "after_reflection"))
                    continue
                cls = classify_extra(etitle)
                if cls is None:
                    ctx.err(sw, f"внутри аудио неизвестный блок «{etitle}» — задайте место в EXTRA_RULES")
                    continue
                level, kind, at = cls
                blk = make_block(ctx, kind, etitle, elines, at)
                (out.week_blocks if level == "week" else blocks).append(blk)
        elif k == "week_questions":
            ctx.mark_no(sec.start, "label")
            intro, scale, qs, trailing = parse_scored_block(ctx, sw, sec.lines, want=content_v2.WEEK_QUESTIONS)
            for p in intro:
                ctx.mark(p, "wq_intro")
            out.wq = {"title": sentence_case(sec.title), "intro": "\n\n".join(para_text(p) for p in intro),
                      "scale": scale_name(ctx, scale), "questions": qs}
            if trailing:
                out.week_blocks.append(make_block(ctx, "week_questions_note", "", [ln for p in trailing for ln in p], "week_end"))
        elif k == "test_final":
            test, trailing = parse_test(ctx, sec, sw)
            out.final_test = (test, trailing)
        elif k == "other":
            cls = classify_extra(sec.title)
            if cls is None:
                ctx.err(sw, f"неизвестный раздел «{sec.title}» — задайте место в EXTRA_RULES")
                continue
            level, kind, at = cls
            ctx.mark_no(sec.start, "label")
            blk = make_block(ctx, kind, sec.title, sec.lines, at)
            (out.program_blocks if level == "program" else out.week_blocks if level == "week" else blocks).append(blk)
        else:
            ctx.err(sw, f"неожиданный раздел {k} «{sec.title}»")

    if blocks:
        out_day["blocks"] = blocks
    return out


# ── голова файла: паспорт, доп. блоки программы, входной тест ───────────────

HEAD_BLOCK_RULES = [
    (r"безопасност", "safety"),
    (r"маршрут|шесть недель|содержание|темы шести недель", "route"),
    (r"как (устроена работа|проходит программа|проходить программу)", "howto"),
    (r"темы следующих программ", "next_programs"),
]
_ABOUT = re.compile(r"^(о программе|перед началом программы)\b", re.I)


def build_head(ctx: Ctx, rel: R.Release):
    head = rel.head
    idx_test = next((i for i, ln in enumerate(head) if R.label_of(ln) and R.label_of(ln)[0] == "test_entry"), None)
    if idx_test is None:
        raise ConvertError(f"{Path(ctx.file).name}: во вступлении нет входного теста")
    idx_about = next((i for i, ln in enumerate(head[:idx_test]) if not ln.blank and _ABOUT.match(ln.text)), None)
    if idx_about is None:
        raise ConvertError(f"{Path(ctx.file).name}: во вступлении нет «О программе»")

    meta = [ln for ln in head[:idx_about] if not ln.blank]
    ctx.mark(meta, "head_meta")
    ctx.note(f"{meta[0].no}-{meta[-1].no}",
             "титульные строки («" + " | ".join(plain(ln.raw) for ln in meta) + "») в YAML не переносятся: "
             "название берётся из content/programs.yaml")

    # разделы между «О программе» и тестом: по заголовкам (level ≥ 1, короткая строка)
    sections: list[tuple[R.Line, list[R.Line]]] = []
    for ln in head[idx_about:idx_test]:
        if not ln.blank and ln.level and len(ln.text) < 80 and sections is not None:
            sections.append((ln, []))
        elif sections:
            sections[-1][1].append(ln)
        else:
            sections.append((ln, []))
    first_head, first_lines = sections[0]
    ctx.mark_no(first_head.no, "label")
    about = join_paras(ctx, first_lines, "passport")
    passport = {"intro": about}
    blocks = []
    for hln, lines in sections[1:]:
        ctx.mark_no(hln.no, "label")
        kind = next((k for rx, k in HEAD_BLOCK_RULES if re.search(rx, hln.text, re.I)), None)
        if kind is None:
            ctx.err(f"{hln.no}", f"неизвестный раздел вступления «{hln.text}» — задайте вид в HEAD_BLOCK_RULES")
            continue
        blocks.append(make_block(ctx, kind, plain(hln.raw), lines, "before_start"))

    # входной тест: до первого заголовка после его начала (кроме подзаголовка сразу под названием)
    tl = head[idx_test]
    ctx.mark_no(tl.no, "label")
    body, rest_head = [], []
    seen_content = False
    for ln in head[idx_test + 1:]:
        if not ln.blank and ln.level and seen_content:
            rest_head.append(ln)
            continue
        if rest_head:
            rest_head.append(ln)
            continue
        if not ln.blank:
            if ln.level and not seen_content:
                body.append(ln)          # подзаголовок под названием теста — первая строка вступления
                seen_content = False
                continue
            seen_content = True
        body.append(ln)
    # подзаголовок и тестовые строки: подзаголовок превращаем в обычную строку вступления
    for ln in body:
        if ln.level:
            ctx.note(f"{ln.no}", f"подзаголовок «{ln.text}» под названием входного теста оставлен первой строкой вступления теста")
            ln.level = 0
    entry, trailing = parse_test_lines(ctx, tl, body)
    if trailing:
        blocks.append(make_block(ctx, "test_note", "", [ln for p in trailing for ln in p], "before_start"))
        ctx.note(f"{trailing[0][0].no}", "текст стоит после вопросов входного теста; у теста нет места «после вопросов», "
                 "поэтому он вынесен блоком before_start (показывается перед тестом)")
    if rest_head:
        # хвост вступления после теста («Как проходить программу»): блок программы before_start
        hl = next(ln for ln in rest_head if not ln.blank)
        ctx.mark_no(hl.no, "label")
        kind = next((k for rx, k in HEAD_BLOCK_RULES if re.search(rx, hl.text, re.I)), None)
        if kind is None:
            ctx.err(f"{hl.no}", f"неизвестный раздел после теста «{hl.text}»")
        else:
            blocks.append(make_block(ctx, kind, plain(hl.raw), rest_head[rest_head.index(hl) + 1:], "before_start"))
            ctx.note(f"{hl.no}", f"раздел «{hl.text}» стоит после входного теста; перенесён в блоки before_start")
    return passport, blocks, entry


def parse_test_lines(ctx: Ctx, title_line: R.Line, body: list[R.Line]):
    sec = R.Section("test_entry", title_line.text, "", title_line.no, body)
    return parse_test(ctx, sec, f"входной тест (стр. {title_line.no})")


# ── неделя ──────────────────────────────────────────────────────────────────

_WEEK_PURE_LABEL = re.compile(r"^(что будет на (этой|первой|следующей) неделе|фокус недели|verge)\s*[.:]?$", re.I)


def build_week(ctx: Ctx, wk: R.Week) -> dict:
    ctx.mark_no(wk.start, "week_header")
    title = wk.title
    lead = list(wk.lead)
    if not title:
        h = next((ln for ln in lead if not ln.blank and ln.level == 2), None)
        if h is None:
            ctx.err(f"W{wk.n}", "нет названия недели")
        else:
            title = h.text
            ctx.mark_no(h.no, "week_title")
    title = unquote(plain(day_title(title)))
    keep = []
    for ln in lead:
        if ln.blank:
            keep.append(ln)
            continue
        if ln.no in ctx.used or _WEEK_PURE_LABEL.match(ln.text.strip()):
            ctx.mark_no(ln.no, "label")
            continue
        keep.append(ln)
    intro = join_paras(ctx, keep, "week_intro")
    week = {"n": wk.n, "title": title}
    if intro:
        week["intro"] = intro
    else:
        ctx.note(f"{wk.start}", f"у недели {wk.n} нет вступления")
    return week


# ── программа целиком ───────────────────────────────────────────────────────

def source_file(code: str) -> Path:
    import yaml as _y
    reg = _y.safe_load(REGISTRY.read_text(encoding="utf8"))
    key = next(p["release"] for p in reg["programs"] if p["code"] == code)
    found = sorted(RELEASES.glob(f"{key}_RELEASE_*.md"))
    if len(found) != 1:
        raise ConvertError(f"{code}: ожидается один файл {key}_RELEASE_*.md, найдено {len(found)}")
    return found[0]


def registry_entry(code: str) -> dict:
    import yaml as _y
    reg = _y.safe_load(REGISTRY.read_text(encoding="utf8"))
    return next(p for p in reg["programs"] if p["code"] == code)


def convert(code: str):
    """→ (данные YAML, Ctx). Бросает ConvertError, если остались ошибки."""
    path = source_file(code)
    raw = path.read_text(encoding="utf8")
    rel = R.split(raw, str(path))
    ctx = Ctx(file=str(path), code=code, raw_lines=R.read_lines(raw))
    row = code                                  # код записи v2 = код программы (SCHEMA-v2)
    entry_reg = registry_entry(code)

    passport, prog_blocks, entry = build_head(ctx, rel)
    weeks, text_map, audio_map, finals = [], [], [], []
    outro_blocks: list[dict] = []
    for wk in rel.weeks:
        week = build_week(ctx, wk)
        week_blocks: list[dict] = []
        days = []
        pend = None                                # незакрытая «новая» практика
        practices: list[dict] = []                 # [{d, kind, title, text, label_line}]
        for day in wk.days:
            out = build_day(ctx, wk.n, day)
            days.append(out.day)
            week_blocks += out.week_blocks
            outro_blocks += out.program_blocks
            if out.practice:
                practices.append({"d": day.n, "kind": out.practice[0], "title": out.practice[1],
                                  "text": out.practice[2], "label": out.practice[3]})
            if out.audio:
                a = out.audio
                audio_map.append({"code": f"AUDIO_{row}_W{wk.n}", "week": wk.n, "days": "7",
                                  "title": a["title"] or f"Аудиопрактика недели {wk.n}", "script": a["script"]})
                if not a["title"]:
                    ctx.note(f"W{wk.n}D7", "у аудио нет названия в исходнике — подставлено «Аудиопрактика недели N»")
            if out.wq:
                week["week_questions"] = out.wq
            if out.final_test:
                finals.append(out.final_test)
        # практики недели → text_map (пары дней: новая + продолжение)
        i = 0
        while i < len(practices):
            p = practices[i]
            nxt = practices[i + 1] if i + 1 < len(practices) else None
            if p["kind"] == "practice" and nxt and nxt["kind"] == "practice_cont" and nxt["d"] == p["d"] + 1:
                if nxt["title"] and nxt["title"] != p["title"]:
                    ctx.note(f"W{wk.n}D{nxt['d']}", f"название продолжения «{nxt['title']}» отличается от названия практики «{p['title']}»; "
                             "в YAML — название первой части")
                text_map.append({"code": f"TEXT_{row}_W{wk.n}_T{(p['d'] + 1) // 2}", "week": wk.n,
                                 "days": f"{p['d']}-{nxt['d']}", "title": p["title"] or "",
                                 "parts": [p["text"], nxt["text"]]})
                i += 2
                continue
            if p["kind"] == "practice_cont":
                ctx.err(f"W{wk.n}D{p['d']}", "продолжение практики без начала в предыдущий день")
            text_map.append({"code": f"TEXT_{row}_W{wk.n}_T{p['d']}", "week": wk.n, "days": str(p["d"]),
                             "title": p["title"] or "", "text": p["text"]})
            i += 1
        week["days"] = days
        if week_blocks:
            week["blocks"] = week_blocks
        weeks.append(week)

    # финальный тест
    final_blocks: list[dict] = []
    if len(finals) != 1:
        ctx.err("W6D7", f"финальных тестов {len(finals)}")
    else:
        ftest, ftrail = finals[0]
        diff = []
        if [q for q in ftest["questions"]] != entry["questions"]:
            diff.append("вопросы")
        if ftest["scale"] != entry["scale"]:
            diff.append("шкала")
        if diff:
            ctx.note("W6D7", f"финальный тест отличается от входного: {', '.join(diff)} — стандарт требует «входной = финальный»")
        if ftest["intro"] != entry["intro"]:
            ctx.note("W6D7", "вступление финального теста отличается от входного; в YAML — вступление входного "
                     f"(финальное: {ftest['intro'][:80]!r}…)")
        if ftest["title"] != entry["title"]:
            ctx.note("W6D7", f"название финального теста «{ftest['title']}» ≠ входного «{entry['title']}»")
        if ftrail:
            first = ftrail[0]
            if len(first) == 1 and classify_extra(first[0].text):
                level, kind, at = classify_extra(first[0].text)
                final_blocks.append(make_block(ctx, kind, plain(first[0].raw),
                                         [ln for p in ftrail[1:] for ln in p + [R.Line(0, "", blank=True)]], at))
                ctx.mark_no(first[0].no, "label")
            else:
                ctx.err(f"{first[0].no}", "после вопросов финального теста есть текст — укажите место")

    scale_key = scale_name(ctx, entry["scale"])
    program_test = {"title": entry["title"], "intro": entry["intro"], "scale": scale_key,
                    "questions": [{"id": f"T{i}", "text": t} for i, t in enumerate(entry["questions"], 1)]}
    blocks = prog_blocks + outro_blocks + final_blocks

    data = {
        "schema": 2,
        "module": {"code": row, "name": entry_reg["name"], "subtitle": None, "content_version": CONTENT_VERSION},
        "source": {"release": RELEASES.name, "file": str(path.relative_to(REPO)),
                   "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
        "passport": passport,
        "scales": dict(ctx.scales),
        "program_test": program_test,
    }
    if blocks:
        data["blocks"] = blocks
    data["weeks"] = weeks
    data["text_map"] = text_map
    data["audio_map"] = audio_map

    # ledger: каждая непустая строка исходника учтена
    for ln in ctx.raw_lines:
        if ln.blank or ln.no in ctx.used:
            continue
        if ln.raw.lstrip().startswith("<!--"):
            ctx.mark_no(ln.no, "comment")
            continue
        ctx.err(f"{ln.no}", f"строка не попала в YAML: {ln.raw.strip()[:80]!r}")
    for msg in content_v2.check_module(data):
        ctx.issues.append(f"{Path(ctx.file).name}: схема: {msg}")
    return data, ctx


# ── запись YAML ─────────────────────────────────────────────────────────────

class _Dumper(yaml.SafeDumper):
    pass


def _str_repr(dumper, value):
    if "\n" in value:
        return dumper.represent_scalar("tag:yaml.org,2002:str", value.rstrip("\n"), style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", value)


_Dumper.add_representer(str, _str_repr)


def dump_yaml(data: dict) -> str:
    head = ("# Сгенерировано: python -m scripts.convert_release (backend/). Руками не править: правки текста — в RELEASE-файле\n"
            "# и повторная конвертация, иначе `--check` покажет расхождение.\n")
    return head + yaml.dump(data, Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=100000)


def out_path(code: str) -> Path:
    return OUT_DIR / f"{code.lower()}.yaml"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="коды через запятую (ANX,BURN…); по умолчанию все десять")
    ap.add_argument("--check", action="store_true", help="не писать: сверить YAML в репозитории с результатом конвертации")
    ap.add_argument("--limit", type=int, default=15, help="сколько ошибок печатать на файл")
    ap.add_argument("--notes", action="store_true", help="печатать неоднозначности (файл:строка)")
    args = ap.parse_args(argv)
    import yaml as _y
    reg = _y.safe_load(REGISTRY.read_text(encoding="utf8"))
    codes = [p["code"] for p in reg["programs"] if p.get("weeks") == 6]
    if args.only:
        want = [c.strip().upper() for c in args.only.split(",")]
        unknown = [c for c in want if c not in codes]
        if unknown:
            print(f"неизвестные коды: {unknown}", file=sys.stderr)
            return 2
        codes = want
    bad = 0
    for code in codes:
        try:
            data, ctx = convert(code)
        except ConvertError as e:
            print(f"✗ {code}: {e}")
            bad += 1
            continue
        days = sum(len(w["days"]) for w in data["weeks"])
        status = "✓" if not ctx.issues else "✗"
        print(f"{status} {code:8} {data['module']['code']:9} недель {len(data['weeks'])}, дней {days}, практик {len(data['text_map'])}, "
              f"аудио {len(data['audio_map'])}, блоков программы {len(data.get('blocks', []))}, "
              f"тест {len(data['program_test']['questions'])} вопр., заметок {len(ctx.notes)}")
        for msg in ctx.issues[:args.limit]:
            print("    ОШИБКА", msg)
        if len(ctx.issues) > args.limit:
            print(f"    … и ещё {len(ctx.issues) - args.limit} ошибок")
        if args.notes:
            for msg in ctx.notes:
                print("    заметка", msg)
        if ctx.issues:
            bad += 1
            continue
        text = dump_yaml(data)
        path = out_path(code)
        if args.check:
            if not path.exists() or path.read_text(encoding="utf8") != text:
                print(f"    РАСХОЖДЕНИЕ: {path.relative_to(REPO)} не совпадает с конвертацией")
                bad += 1
        else:
            path.write_text(text, encoding="utf8")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
