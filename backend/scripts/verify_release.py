"""Независимая сверка YAML схемы 2 с RELEASE-источником: ни одного потерянного и ни одного добавленного слова (#35).

Не использует разбор из convert_release: источник и YAML сводятся к мешку слов (без разметки, регистра, цифр
и знаков), мешки вычитаются. Остаток — только служебные метки RELEASE («Фокус дня», «Шаг», «День», …),
они перечислены в LABEL_WORDS; всё остальное — потерянный или выдуманный текст.

    cd backend && python -m scripts.verify_release            # все десять
    python -m scripts.verify_release --only ANX --show        # показать остаток слов
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
RELEASES = REPO / "materials" / "releases" / "2026-11-23"

# слова служебных меток RELEASE, которых в YAML быть не должно (метка → поле схемы)
LABEL_WORDS = Counter()


def words(text: str) -> Counter:
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = text.replace("\\", " ")
    toks = re.findall(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*", text.lower())
    return Counter(toks)


def strings_of(node, skip=()):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k in skip and (k != "days" or isinstance(v, str)):
                continue
            yield from strings_of(v, skip)
    elif isinstance(node, list):
        for v in node:
            yield from strings_of(v, skip)


def yaml_words(data: dict) -> Counter:
    skip = {"code", "at", "kind", "days", "id", "scale"}       # технические поля, не текст
    mod = {k: v for k, v in data.items() if k not in ("module", "source", "schema")}
    return words("\n".join(strings_of(mod, skip)))


# метки RELEASE, которые схема выражает полями и порядком, а не текстом
_LABEL_PREFIX = re.compile(
    r"^(?:(?:день|неделя)\s*\d\b[.:·—–-]*|фокус (?:дня|недели)\b[.:]*|вечерняя (?:само)?рефлексия\b[.:]*|"
    r"итоговая (?:вечерняя )?рефлексия\b[.:]*|задани[яе] дня\b[.:]*|(?:шаг|действие)\s*\d+\b[.:)]*|"
    r"(?:текстовая практика|продолжение (?:текстовой )?практики|практика)\s*(?:№\s*)?\d*[.:·—–-]*|"
    r"аудиопрактика(?: недели)?\s*\d*[.:·—–-]*|(?:финальная|заключительная) аудиопрактика[^.]*[.:·—–-]*|"
    r"варианты ответ(?:а|ов)\b[^:]*:?|что будет на (?:этой|первой|следующей) неделе\b[.:]*)\s*", re.I)


def norm_line(raw: str) -> str:
    t = re.sub(r"^\s*#+\s*", "", raw)
    t = t.replace("\\", " ")
    t = _LABEL_PREFIX.sub("", t.strip().strip("*").strip())
    return " ".join(sorted_tokens(t))


def sorted_tokens(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*", text.lower())


def missing_lines(src_text: str, data: dict) -> list[tuple[int, str]]:
    """Строки источника, чьих слов подряд нет в YAML (после снятия служебных меток)."""
    skip = {"code", "at", "kind", "days", "id", "scale"}
    mod = {k: v for k, v in data.items() if k not in ("module", "source", "schema")}
    blob = " ".join(sorted_tokens("\n".join(strings_of(mod, skip))))
    out = []
    src_text = re.sub(r"<!--.*?-->", lambda m: "\n" * m.group(0).count("\n"), src_text, flags=re.S)
    for no, raw in enumerate(src_text.split("\n"), 1):
        n = norm_line(raw)
        if n and n not in blob:
            out.append((no, raw.strip()))
    return out


def compare(code: str, yaml_path: Path, show: bool = False):
    data = yaml.safe_load(yaml_path.read_text(encoding="utf8"))
    src = REPO / data["source"]["file"]
    a, b = words(src.read_text(encoding="utf8")), yaml_words(data)
    lost = a - b          # есть в источнике, нет в YAML
    extra = b - a         # есть в YAML, нет в источнике
    return lost, extra


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--limit", type=int, default=25)
    args = ap.parse_args()
    from scripts.convert_release import out_path, registry_entry
    reg = yaml.safe_load((REPO / "content/programs.yaml").read_text(encoding="utf8"))
    codes = [p["code"] for p in reg["programs"] if p.get("weeks") == 6]
    if args.only:
        codes = [c.strip().upper() for c in args.only.split(",")]
    for code in codes:
        lost, extra = compare(code, out_path(code))
        data = yaml.safe_load(out_path(code).read_text(encoding="utf8"))
        miss = missing_lines((REPO / data["source"]["file"]).read_text(encoding="utf8"), data)
        print(f"{code:8} строк источника без пары в YAML: {len(miss)}")
        for no, t in miss[:args.limit]:
            print(f"     {Path(data['source']['file']).name}:{no}: {t[:110]}")
        print(f"{code:8} потеряно слов: {sum(lost.values()):5}  добавлено слов: {sum(extra.values()):5}")
        if args.show:
            print("   в источнике, нет в YAML:", dict(lost.most_common(40)))
            print("   в YAML, нет в источнике:", dict(extra.most_common(40)))
