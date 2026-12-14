"""Разбор RELEASE-файлов VERGE 2.0 (Markdown) на размеченные блоки — первый слой конвертера (#35).

Файлы десяти программ набраны по-разному: подписи блоков бывают заголовками разных уровней,
жирными строками, строками ЗАГЛАВНЫМИ или обычным текстом («Фокус дня. …»). Здесь строки только
размечаются и группируются; смысл (шаги задания, части практики, вопросы теста) — в convert_release.py.
Текст не правится: каждая строка исходника попадает ровно в один блок либо в явный список «служебных».
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

WEEK_WORDS = {"первая": 1, "вторая": 2, "третья": 3, "четвёртая": 4, "четвертая": 4,
              "пятая": 5, "шестая": 6}

# ключ метки → регулярное выражение по «чистому» тексту строки (нижний регистр, без разметки)
LABELS: list[tuple[str, str]] = [
    ("focus_week", r"^фокус недели\b"),
    ("focus", r"^фокус дня\b"),
    ("practice_cont", r"^продолжение (текстовой )?практики\b"),
    ("practice", r"^(текстовая )?практика\s*(№|\d|\.|:|·|—|–|-|$)"),
    ("task", r"^задани[яе] дня\b"),
    ("reflection", r"^(вечерняя (само)?рефлексия|итоговая (вечерняя )?рефлексия)\b"),
    ("after_audio", r"^после аудио\b"),
    ("audio", r"^((финальная|заключительная) )?аудиопрактика\b"),
    ("week_intro", r"^что будет на (этой|первой|следующей) неделе\b"),
    ("week_questions", r"^(пять итоговых вопросов недели|пять вопросов (недели|в конце недели|по итогам\b.*)|"
                       r"вопросы недели\b.*|итоги? ([\w-]+ )?недели\b.*|недельная самопроверка\b.*)"),
    ("test_entry", r"^(входной тест|стартовый тест|входная самооценка|входная самопроверка|перед началом\.? где я сейчас|"
                   r"перед началом: где я сейчас)"),
    ("test_final", r"^(итоговый тест|финальный тест|итоговая самопроверка|итоговая самооценка|"
                   r"завершение программы\. итоговый тест)"),
    ("about", r"^о программе\b"),
]
LABEL_RES = [(k, re.compile(p, re.I)) for k, p in LABELS]

DAY_RE = re.compile(r"^день\s+(\d)\b[\s.:—–-]*(.*)$", re.I)
WEEK_RE = re.compile(r"^неделя\s+(\d)\b[\s.:—–-]*(.*)$", re.I)
WEEK_WORD_RE = re.compile(r"^.+\s(" + "|".join(WEEK_WORDS) + r")\s+неделя\s*$", re.I)


@dataclass
class Line:
    no: int                 # номер строки в файле (с 1)
    raw: str
    level: int = 0          # уровень заголовка (0 — не заголовок)
    bold: bool = False      # вся строка в **…**
    caps: bool = False      # строка заглавными буквами (PARA)
    text: str = ""          # без разметки
    blank: bool = False


def clean(s: str) -> str:
    """Без решёток, звёздочек и экранирования — для распознавания меток."""
    s = s.strip()
    s = re.sub(r"^#+\s*", "", s)
    s = s.replace("\\.", ".")
    m = re.match(r"^\*\*(.+?)\*\*\s*$", s)
    if m:
        s = m.group(1)
    else:
        m = re.match(r"^\*\*([^*]+?)\*\*\s*(\S.*)$", s)      # «**Фокус дня.** текст»
        if m:
            s = m.group(1).rstrip() + " " + m.group(2)
    s = s.strip().strip("*").strip()
    return s


def read_lines(raw: str) -> list[Line]:
    out = []
    for i, r in enumerate(raw.split("\n"), 1):
        r = r.rstrip("\r")
        if not r.strip():
            out.append(Line(i, r, blank=True))
            continue
        st = r.strip()
        lvl = len(st) - len(st.lstrip("#")) if st.startswith("#") else 0
        body = st.lstrip("#").strip()
        bold = bool(re.match(r"^\*\*[^*].*\*\*$", body)) and body.count("**") == 2
        text = clean(r)
        letters = [c for c in text if c.isalpha()]
        caps = len(letters) >= 4 and all(c.isupper() for c in letters)
        out.append(Line(i, r, lvl, bold, caps, text))
    return out


def label_of(line: Line) -> tuple[str, str] | None:
    """(ключ метки, остаток после метки — название/номер) либо None, если строка — обычный текст."""
    if line.blank:
        return None
    t = line.text
    low = t.lower()
    structural = bool(line.level or line.bold or line.caps)
    for key, rx in LABEL_RES:
        m = rx.match(low)
        if not m:
            continue
        rest = t[m.end():].strip()
        if structural:
            return key, rest
        # обычная строка: метка только если вся строка — метка (+ №N), либо «Фокус дня. текст»
        if key in ("focus",) and re.match(r"^[.:]\s*\S", rest):
            return key, rest
        if not rest or re.fullmatch(r"№?\s*\d+\.?", rest) or low in ("варианты ответа",):
            return key, rest
        return None
    return None


def day_header(line: Line):
    if line.blank or not (line.level or line.bold or line.caps):
        return None
    m = DAY_RE.match(line.text)
    return (int(m.group(1)), m.group(2).strip()) if m else None


def week_header(line: Line):
    if line.blank or not (line.level or line.bold or line.caps):
        return None
    m = WEEK_RE.match(line.text)
    if m:
        return int(m.group(1)), m.group(2).strip()
    m = WEEK_WORD_RE.match(line.text)
    if m and line.level == 1:
        return WEEK_WORDS[m.group(1).lower()], ""
    return None


@dataclass
class Section:
    kind: str                                  # ключ метки либо "lead" (текст до первой метки) / "other"
    title: str                                 # заголовок как в файле (без разметки)
    rest: str                                  # остаток строки метки после названия метки
    start: int                                 # номер строки метки
    lines: list[Line] = field(default_factory=list)


@dataclass
class Day:
    n: int
    title: str
    start: int
    sections: list[Section] = field(default_factory=list)


@dataclass
class Week:
    n: int
    title: str
    start: int
    lead: list[Line] = field(default_factory=list)       # всё до первого дня (вступление недели)
    days: list[Day] = field(default_factory=list)


@dataclass
class Release:
    path: str
    head: list[Line]                                       # всё до первой недели
    weeks: list[Week]
    tail_sections: list[Section] = field(default_factory=list)   # после последнего дня 6 недели


def split(raw: str, path: str = "") -> Release:
    lines = read_lines(raw)
    rel = Release(path, [], [])
    week: Week | None = None
    day: Day | None = None
    sec: Section | None = None

    def sections_of(day_lines: list[Line], day_obj: Day):
        nonlocal sec
        sec = Section("lead", "", "", day_obj.start)
        day_obj.sections.append(sec)

    for ln in lines:
        wk = week_header(ln)
        if wk:
            week = Week(wk[0], wk[1], ln.no)
            rel.weeks.append(week)
            day = None
            sec = None
            continue
        if week is None:
            rel.head.append(ln)
            continue
        dh = day_header(ln)
        if dh:
            day = Day(dh[0], dh[1], ln.no)
            week.days.append(day)
            sec = Section("lead", "", "", ln.no)
            day.sections.append(sec)
            continue
        if day is None:
            week.lead.append(ln)
            continue
        lab = label_of(ln)
        if lab:
            sec = Section(lab[0], ln.text, lab[1], ln.no)
            day.sections.append(sec)
            continue
        if ln.level and ln.level <= 3 and not ln.blank:
            # неизвестный заголовок внутри дня: отдельный раздел, чтобы ничего не потерялось
            sec = Section("other", ln.text, "", ln.no)
            day.sections.append(sec)
            continue
        sec.lines.append(ln)
    return rel


def paragraphs(lines: list[Line]) -> list[list[Line]]:
    """Абзацы: группы подряд идущих непустых строк."""
    out, cur = [], []
    for ln in lines:
        if ln.blank:
            if cur:
                out.append(cur)
                cur = []
        else:
            cur.append(ln)
    if cur:
        out.append(cur)
    return out
