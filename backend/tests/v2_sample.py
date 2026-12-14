"""Минимальная полная программа схемы v2 для тестов (#34, #36)."""
from __future__ import annotations

AGREE = ["Совсем нет", "Скорее нет", "Частично", "Скорее да", "Да, уверенно"]


def sample(code: str = "TESTV2") -> dict:
    """Минимальная, но полная программа v2: 6 недель × 7 дней, пары текстовых практик."""
    weeks, texts, audio = [], [], []
    for n in range(1, 7):
        days = []
        for d in range(1, 8):
            day = {"d": d, "title": f"День {d}", "focus": f"Фокус W{n}D{d}",
                   "reflection": [f"Вопрос 1 W{n}D{d}?", f"Вопрос 2 W{n}D{d}?"]}
            if d < 7:
                day["task"] = {"steps": [{"title": "Вспомните случай", "text": f"Шаг 1 W{n}D{d}"},
                                         {"text": f"Шаг 2 W{n}D{d}"}]}
            days.append(day)
        week = {"n": n, "title": f"Неделя {n}", "intro": f"Что будет на неделе {n}", "days": days}
        if n < 6:
            week["week_questions"] = {"title": "Пять вопросов недели", "scale": "agree5",
                                      "questions": [f"Утверждение {i} недели {n}" for i in range(1, 6)]}
        weeks.append(week)
        for k, (lo, hi) in enumerate([(1, 2), (3, 4), (5, 6)], start=1):
            t = {"code": f"TEXT_{code}_W{n}_T{k}", "week": n, "days": f"{lo}-{hi}",
                 "title": f"Практика {k}"}
            if k == 3:
                t["text"] = f"Одна часть на два дня W{n}"          # «делить нечего»
            else:
                t["parts"] = [f"Часть 1 W{n}T{k}", f"Часть 2 W{n}T{k}"]
            texts.append(t)
        audio.append({"code": f"AUDIO_{code}_W{n}", "week": n, "days": "7",
                      "title": f"Аудио недели {n}", "script": "Устройтесь удобно.\n[пауза 5 сек]"})
    return {
        "schema": 2,
        "module": {"code": code, "name": "Тестовая программа", "content_version": "2.0.0"},
        "source": {"release": "2026-11-23", "file": "materials/releases/x.md", "sha256": "0" * 64},
        "passport": {"intro": "О программе"},
        "scales": {"agree5": AGREE, "freq5": ["Ни разу", "Редко", "Иногда", "Часто", "Очень часто"]},
        "program_test": {"title": "Входной тест", "scale": "freq5",
                         "questions": [{"id": f"T{i}", "text": f"Вопрос {i}"} for i in range(1, 11)]},
        "blocks": [{"kind": "safety", "title": "Важное о безопасности", "text": "…", "at": "before_start"}],
        "weeks": weeks, "text_map": texts, "audio_map": audio,
    }
