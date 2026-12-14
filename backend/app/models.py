"""SQLAlchemy-модели Mental Club по docs/mental-architecture.md §3, §12.

Смысловые сущности разделены (норматив §19): не один универсальный content_block.
JSON-колонки работают и в PostgreSQL, и в SQLite (для локальной проверки/тестов).
"""
from __future__ import annotations

from datetime import datetime, date

from sqlalchemy import (
    String, Text, Integer, Boolean, ForeignKey, JSON, DateTime, Date, UniqueConstraint, func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# КОНТЕНТ МОДУЛЯ (статика, версионируется; загрузка из content/modules/*.yaml)
# ─────────────────────────────────────────────────────────────────────────────

class Module(Base):
    __tablename__ = "modules"
    code: Mapped[str] = mapped_column(String(16), primary_key=True)          # REAL, BOUND, ...
    name: Mapped[str] = mapped_column(String(255))
    subtitle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_version: Mapped[str] = mapped_column(String(32))
    final_product_kind: Mapped[str] = mapped_column(String(32))              # protocol|map|...
    postmodule_kind: Mapped[str] = mapped_column(String(16))                 # test|flags|none
    passport: Mapped[dict] = mapped_column(JSON)
    # схема контента: 1 — исходный формат (квиз, 3 рефлексии, самопроверка с зонами, маркеры),
    # 2 — стандарт VERGE 2.0 (задание из шагов, 2 рефлексии, 5 вопросов недели, тест программы).
    # Формат v2 описан в content/SCHEMA-v2.md.
    schema_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    source: Mapped[dict | None] = mapped_column(JSON, nullable=True)          # v2: {file, sha256, release}
    program_test: Mapped[dict | None] = mapped_column(JSON, nullable=True)    # v2: входной = финальный тест
    blocks: Mapped[list | None] = mapped_column(JSON, nullable=True)          # v2: доп. блоки программы
    # Версии одной программы (#35): code — внутренний id записи (ANX_V1, ANX), program_code —
    # канонический код из content/programs.yaml, который видят клиенты. Запись, на которой
    # начато прохождение, не заменяется: новая версия контента — отдельная запись.
    program_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # отдаётся ли эта запись новым записям на программу и показывается ли в каталоге (ровно одна
    # на программу; выставляет загрузчик по реестру, см. app/programs.py)
    serves_new: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")

    weeks: Mapped[list["ModuleWeek"]] = relationship(back_populates="module", cascade="all, delete-orphan")
    markers: Mapped[list["Marker"]] = relationship(cascade="all, delete-orphan")
    audio: Mapped[list["AudioAsset"]] = relationship(cascade="all, delete-orphan")
    texts: Mapped[list["TextAsset"]] = relationship(cascade="all, delete-orphan")
    final_product: Mapped["FinalProductTemplate"] = relationship(cascade="all, delete-orphan", uselist=False)
    postmodule: Mapped["PostmoduleConfig"] = relationship(cascade="all, delete-orphan", uselist=False)


class ModuleTranslation(Base):
    """Перевод name/subtitle/passport на не-ru язык (§ мультиязычность). ru всегда берётся
    из Module напрямую — здесь строк с language='ru' не бывает."""
    __tablename__ = "module_translations"
    __table_args__ = (UniqueConstraint("module_code", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subtitle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    passport: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ModuleWeek(Base):
    __tablename__ = "module_weeks"
    __table_args__ = (UniqueConstraint("module_code", "n"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"))
    n: Mapped[int] = mapped_column(Integer)                                  # 1..6
    title: Mapped[str] = mapped_column(String(255))
    intro_screen: Mapped[str] = mapped_column(Text)
    meaning: Mapped[str] = mapped_column(Text)
    goal: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text)
    key_themes: Mapped[list] = mapped_column(JSON, default=list)
    intent_questions: Mapped[list] = mapped_column(JSON, default=list)       # W6-спец
    blocks: Mapped[list | None] = mapped_column(JSON, nullable=True)          # v2: доп. блоки недели

    module: Mapped["Module"] = relationship(back_populates="weeks")
    days: Mapped[list["ModuleDay"]] = relationship(cascade="all, delete-orphan")
    selfcheck: Mapped[list["SelfcheckQuestion"]] = relationship(cascade="all, delete-orphan")
    zones: Mapped[list["ZoneInterp"]] = relationship(cascade="all, delete-orphan")
    critical_triggers: Mapped[list["CriticalTrigger"]] = relationship(cascade="all, delete-orphan")


class ModuleWeekTranslation(Base):
    __tablename__ = "module_week_translations"
    __table_args__ = (UniqueConstraint("week_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("module_weeks.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    intro_screen: Mapped[str | None] = mapped_column(Text, nullable=True)
    meaning: Mapped[str | None] = mapped_column(Text, nullable=True)
    goal: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_themes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    intent_questions: Mapped[list | None] = mapped_column(JSON, nullable=True)


class ModuleDay(Base):
    __tablename__ = "module_days"
    __table_args__ = (UniqueConstraint("week_id", "day_n"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("module_weeks.id"))
    day_n: Mapped[int] = mapped_column(Integer)                              # 1..7
    title: Mapped[str] = mapped_column(String(255))
    focus: Mapped[str] = mapped_column(Text)                                 # §8.1
    task_text: Mapped[str] = mapped_column(Text)                             # §8.2 (практика)
    task_subtasks: Mapped[list] = mapped_column(JSON, default=list)
    quiz: Mapped[dict] = mapped_column(JSON)                                 # §8.5 {kind,question,options,...}
    reflection: Mapped[list] = mapped_column(JSON, default=list)             # §8.6 (v1: 3 вопроса, v2: 2)
    task_steps: Mapped[list | None] = mapped_column(JSON, nullable=True)      # v2: [{title, text}] × 2
    blocks: Mapped[list | None] = mapped_column(JSON, nullable=True)          # v2: доп. блоки дня


class ModuleDayTranslation(Base):
    """Перевод title/focus/task/quiz-текста/reflection. Числовые/структурные поля квиза
    (kind, correct, saves_free_text) в переводе не хранятся — они языко-независимы."""
    __tablename__ = "module_day_translations"
    __table_args__ = (UniqueConstraint("day_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    day_id: Mapped[int] = mapped_column(ForeignKey("module_days.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    focus: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_subtasks: Mapped[list | None] = mapped_column(JSON, nullable=True)
    quiz: Mapped[dict | None] = mapped_column(JSON, nullable=True)           # {question, options: [str,...]}
    reflection: Mapped[list | None] = mapped_column(JSON, nullable=True)


class Marker(Base):
    """5 утренних + 5 вечерних, константы модуля. Не в дневник, без весов (§5)."""
    __tablename__ = "markers"
    __table_args__ = (UniqueConstraint("module_code", "phase", "idx"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"))
    phase: Mapped[str] = mapped_column(String(8))                            # morning|evening
    idx: Mapped[int] = mapped_column(Integer)                                # 1..5
    question: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON)


class MarkerTranslation(Base):
    __tablename__ = "marker_translations"
    __table_args__ = (UniqueConstraint("marker_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    marker_id: Mapped[int] = mapped_column(ForeignKey("markers.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    question: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[list | None] = mapped_column(JSON, nullable=True)        # [str, ...] по тем же индексам


class AudioAsset(Base):
    """Практика-«слот» программы (неделя+слот) — языко-независимая часть учебного плана.
    Сами файлы/язык/доставка — в дочерних AudioVariant (§ аудио: многоязычность, каналы)."""
    __tablename__ = "audio_assets"
    __table_args__ = (UniqueConstraint("code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"))
    week_n: Mapped[int] = mapped_column(Integer)
    slot: Mapped[str] = mapped_column(String(8))                             # A1|A2|A3|FINAL
    code: Mapped[str] = mapped_column(String(64))                            # AUDIO_{MOD}_W{n}_{slot}
    day_range: Mapped[str] = mapped_column(String(16))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    theme: Mapped[str | None] = mapped_column(Text, nullable=True)
    # v2: авторский сценарий для записи (с ремарками [пауза N сек]) — пользователю не показывается
    script: Mapped[str | None] = mapped_column(Text, nullable=True)

    variants: Mapped[list["AudioVariant"]] = relationship(cascade="all, delete-orphan",
                                                          back_populates="audio_asset")


class AudioVariant(Base):
    """Одна языковая запись практики: где лежит файл + кэш ID доставки по каналам.

    storage_key — относительный путь/ключ, НЕ привязан к конкретному хранилищу (диск сейчас,
    S3-совместимое хранилище потом — меняется только то, как storage_key превращается в URL,
    см. app.services.audio). channel_cache — {"telegram": "<file_id>", "whatsapp": "<media_id>"}:
    у каждого канала свой механизм кэширования после первой отправки (Telegram file_id и WhatsApp
    media_id — разные вещи, ни одна не переносится на другой канал).
    """
    __tablename__ = "audio_variants"
    __table_args__ = (UniqueConstraint("audio_asset_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    audio_asset_id: Mapped[int] = mapped_column(ForeignKey("audio_assets.id"))
    language: Mapped[str] = mapped_column(String(8))                        # ru|en|uk…
    storage_key: Mapped[str] = mapped_column(String(255))                   # напр. AUDIO_BOUND_W1_A2_ru.mp3
    mime: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_sec: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channel_cache: Mapped[dict] = mapped_column(JSON, default=dict)

    audio_asset: Mapped["AudioAsset"] = relationship(back_populates="variants")


class TextAsset(Base):
    """Текстовая практика-«слот» программы — независимый от AudioAsset список: у одного
    дня может быть аудио, текст, оба или ничего (§ смена парадигмы, текст не привязан
    к тем же недельным слокам/дням, что аудио). day_range задаёт дни недели, в которые
    практика показывается ("1-2", "7", "1-7" — парсится напрямую, см. progression.get_today,
    в отличие от аудио, где диапазон — просто метаданные, а выбор идёт по фиксированному
    slot'у). Сам текст — в дочерних TextVariant (один на язык), без файлов: текст лежит
    прямо в content/modules/*.yaml, как task_text/focus и прочий контент дня."""
    __tablename__ = "text_assets"
    __table_args__ = (UniqueConstraint("code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"))
    week_n: Mapped[int] = mapped_column(Integer)
    slot: Mapped[str] = mapped_column(String(8))                              # T1|T2|T3|FINAL (метка, не используется для выбора)
    code: Mapped[str] = mapped_column(String(64))                             # TEXT_{MOD}_W{n}_{slot}
    day_range: Mapped[str] = mapped_column(String(16))                        # "1-2"|"7"|"1-7" — реальный ключ выбора
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    theme: Mapped[str | None] = mapped_column(Text, nullable=True)

    variants: Mapped[list["TextVariant"]] = relationship(cascade="all, delete-orphan",
                                                         back_populates="text_asset")


class TextVariant(Base):
    """Одна языковая запись текстовой практики — сам текст медитации для чтения."""
    __tablename__ = "text_variants"
    __table_args__ = (UniqueConstraint("text_asset_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    text_asset_id: Mapped[int] = mapped_column(ForeignKey("text_assets.id"))
    language: Mapped[str] = mapped_column(String(8))                          # ru|en|uk…
    body: Mapped[str] = mapped_column(Text)
    # v2: текст по дням диапазона day_range (["часть дня 1", "часть дня 2"]); body = части целиком.
    # Одна часть на диапазон из двух дней — «делить нечего», второй день продолжает ту же практику.
    parts: Mapped[list | None] = mapped_column(JSON, nullable=True)

    text_asset: Mapped["TextAsset"] = relationship(back_populates="variants")


class SelfcheckQuestion(Base):
    __tablename__ = "selfcheck_questions"
    __table_args__ = (UniqueConstraint("week_id", "q_index"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("module_weeks.id"))
    q_index: Mapped[int] = mapped_column(Integer)                            # 1..10
    kind: Mapped[str] = mapped_column(String(8))                             # core|flag (v1) | survey (v2)
    tag: Mapped[str | None] = mapped_column(String(16), nullable=True)       # ANX|SELF|... для flag
    question: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON)                              # [{text, weight|flag_weight, critical?}]


class SelfcheckQuestionTranslation(Base):
    """Только текст (question, option_texts по индексам варианта) — weight/flag_weight/critical
    остаются на базовой ru-строке и никогда не подменяются переводом (корректность подсчёта)."""
    __tablename__ = "selfcheck_question_translations"
    __table_args__ = (UniqueConstraint("question_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("selfcheck_questions.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    question: Mapped[str | None] = mapped_column(Text, nullable=True)
    option_texts: Mapped[list | None] = mapped_column(JSON, nullable=True)   # [str, ...]


class ZoneInterp(Base):
    __tablename__ = "zone_interps"
    __table_args__ = (UniqueConstraint("week_id", "zone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("module_weeks.id"))
    zone: Mapped[str] = mapped_column(String(8))                            # GREEN|YELLOW|RED
    score_min: Mapped[int] = mapped_column(Integer)
    score_max: Mapped[int] = mapped_column(Integer)
    sys_action: Mapped[str] = mapped_column(String(32))
    meaning: Mapped[str] = mapped_column(Text)
    user_text: Mapped[str] = mapped_column(Text)
    recommendation: Mapped[str] = mapped_column(Text)


class ZoneInterpTranslation(Base):
    __tablename__ = "zone_interp_translations"
    __table_args__ = (UniqueConstraint("zone_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone_interps.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    meaning: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommendation: Mapped[str | None] = mapped_column(Text, nullable=True)


class CriticalTrigger(Base):
    __tablename__ = "critical_triggers"
    id: Mapped[int] = mapped_column(primary_key=True)
    week_id: Mapped[int] = mapped_column(ForeignKey("module_weeks.id"))
    condition: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON, default=list)         # legacy: тексты вариантов (fallback)
    refs: Mapped[list] = mapped_column(JSON, default=list)           # [{q, opt}] — точные ссылки на варианты
    min_hits: Mapped[int] = mapped_column(Integer, default=1)        # сколько refs должно совпасть для срабатывания
    additional_text: Mapped[str] = mapped_column(Text)


class CriticalTriggerTranslation(Base):
    """Только additional_text. Matching-логика (condition/options/refs) языко-независима —
    fallback-матч по тексту варианта (когда refs не заданы) продолжает сверяться с ru-текстом."""
    __tablename__ = "critical_trigger_translations"
    __table_args__ = (UniqueConstraint("trigger_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    trigger_id: Mapped[int] = mapped_column(ForeignKey("critical_triggers.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    additional_text: Mapped[str | None] = mapped_column(Text, nullable=True)


class FinalProductTemplate(Base):
    __tablename__ = "final_product_templates"
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"), primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    sections: Mapped[list] = mapped_column(JSON)


class FinalProductTemplateTranslation(Base):
    __tablename__ = "final_product_template_translations"
    __table_args__ = (UniqueConstraint("module_code", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("final_product_templates.module_code", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sections: Mapped[list | None] = mapped_column(JSON, nullable=True)


class PostmoduleConfig(Base):
    __tablename__ = "postmodule_config"
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))                            # test|flags|none
    config: Mapped[dict] = mapped_column(JSON)                               # rule/tags/adjacent_focus_texts | topics


class PostmoduleConfigTranslation(Base):
    """config хранит только текстовые поля той же формы, что и базовый config (имена тем,
    вопросы/варианты как текст, adjacent_focus_texts) — веса вариантов сюда не попадают,
    run_test/run_flags всегда считают по базовому PostmoduleConfig.config."""
    __tablename__ = "postmodule_config_translations"
    __table_args__ = (UniqueConstraint("module_code", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("postmodule_config.module_code", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)


# ─────────────────────────────────────────────────────────────────────────────
# ВХОДНАЯ САМООЦЕНКА — слой D (§12). Загрузка из content/intake.yaml
# ─────────────────────────────────────────────────────────────────────────────

class IntakeConfig(Base):
    __tablename__ = "intake_config"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    version: Mapped[str] = mapped_column(String(32))
    client_intro: Mapped[str] = mapped_column(Text)
    start_button: Mapped[str] = mapped_column(String(64))
    reference_period: Mapped[str] = mapped_column(String(64))
    answer_scale: Mapped[list] = mapped_column(JSON)                         # [{value,label}]
    thresholds: Mapped[list] = mapped_column(JSON)
    soft_threshold: Mapped[int] = mapped_column(Integer)
    soft_no_leading: Mapped[str] = mapped_column(Text)
    tie_priority: Mapped[list] = mapped_column(JSON)                         # [код...]
    no_show: Mapped[list] = mapped_column(JSON)
    must_include: Mapped[str] = mapped_column(Text)


class IntakeConfigTranslation(Base):
    __tablename__ = "intake_config_translations"
    __table_args__ = (UniqueConstraint("config_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    config_id: Mapped[int] = mapped_column(ForeignKey("intake_config.id", ondelete="CASCADE"), default=1)
    language: Mapped[str] = mapped_column(String(8))
    client_intro: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_button: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_period: Mapped[str | None] = mapped_column(String(64), nullable=True)
    soft_no_leading: Mapped[str | None] = mapped_column(Text, nullable=True)
    must_include: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntakeDirection(Base):
    __tablename__ = "intake_directions"
    code: Mapped[str] = mapped_column(String(16), primary_key=True)          # = тег = код модуля
    name_short: Mapped[str] = mapped_column(String(255))
    name_leading: Mapped[str] = mapped_column(String(255))
    purpose: Mapped[str] = mapped_column(Text)
    questions: Mapped[list] = mapped_column(JSON)                            # [n,n,n]
    tie_priority: Mapped[int] = mapped_column(Integer)
    module_code: Mapped[str | None] = mapped_column(ForeignKey("modules.code"), nullable=True)


class IntakeDirectionTranslation(Base):
    __tablename__ = "intake_direction_translations"
    __table_args__ = (UniqueConstraint("direction_code", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    direction_code: Mapped[str] = mapped_column(ForeignKey("intake_directions.code", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    name_short: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name_leading: Mapped[str | None] = mapped_column(String(255), nullable=True)
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntakeQuestion(Base):
    __tablename__ = "intake_questions"
    n: Mapped[int] = mapped_column(Integer, primary_key=True)                # 1..30
    direction_code: Mapped[str] = mapped_column(ForeignKey("intake_directions.code"))
    text: Mapped[str] = mapped_column(Text)


class IntakeQuestionTranslation(Base):
    __tablename__ = "intake_question_translations"
    __table_args__ = (UniqueConstraint("question_n", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    question_n: Mapped[int] = mapped_column(ForeignKey("intake_questions.n", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    text: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntakeInterp(Base):
    __tablename__ = "intake_interps"
    __table_args__ = (UniqueConstraint("direction_code", "slot"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    direction_code: Mapped[str] = mapped_column(ForeignKey("intake_directions.code"))
    slot: Mapped[str] = mapped_column(String(16))                           # leading|focus1|focus2
    client_text: Mapped[str] = mapped_column(Text)


class IntakeInterpTranslation(Base):
    __tablename__ = "intake_interp_translations"
    __table_args__ = (UniqueConstraint("interp_id", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    interp_id: Mapped[int] = mapped_column(ForeignKey("intake_interps.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    client_text: Mapped[str | None] = mapped_column(Text, nullable=True)


class IntakeStaticText(Base):
    __tablename__ = "intake_static_texts"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)           # pre_result|result_template|outro
    text: Mapped[str] = mapped_column(Text)


class IntakeStaticTextTranslation(Base):
    __tablename__ = "intake_static_text_translations"
    __table_args__ = (UniqueConstraint("static_key", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    static_key: Mapped[str] = mapped_column(ForeignKey("intake_static_texts.key", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(8))
    text: Mapped[str | None] = mapped_column(Text, nullable=True)


# ─────────────────────────────────────────────────────────────────────────────
# IDENTITY — multi-provider пользователь (telegram|ios|whatsapp)
# ─────────────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    preferred_language: Mapped[str] = mapped_column(String(8), default="ru")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # ежедневные напоминания: утро / день(обед) / вечер (время — в таймзоне пользователя).
    # ВЕЧЕР исторически хранится в reminder_hour/minute + last_reminded_date.
    reminder_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    reminder_morning_hour: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    reminder_morning_minute: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reminder_afternoon_hour: Mapped[int] = mapped_column(Integer, default=14, server_default="14")
    reminder_afternoon_minute: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reminder_hour: Mapped[int] = mapped_column(Integer, default=20, server_default="20")       # вечер
    reminder_minute: Mapped[int] = mapped_column(Integer, default=0, server_default="0")        # вечер
    last_morning_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_afternoon_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_reminded_date: Mapped[date | None] = mapped_column(Date, nullable=True)                # вечер

    identities: Mapped[list["UserIdentity"]] = relationship(back_populates="user",
                                                            cascade="all, delete-orphan")


class UserIdentity(Base):
    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "provider_user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String(16))            # telegram|ios|whatsapp
    provider_user_id: Mapped[str] = mapped_column(String(64))

    user: Mapped["User"] = relationship(back_populates="identities")


# ─────────────────────────────────────────────────────────────────────────────
# СОСТОЯНИЕ ПОЛЬЗОВАТЕЛЯ (runtime)
# ─────────────────────────────────────────────────────────────────────────────

class Enrollment(Base):
    __tablename__ = "enrollments"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    module_code: Mapped[str] = mapped_column(ForeignKey("modules.code"))
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    current_week: Mapped[int] = mapped_column(Integer, default=1)
    current_day: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="active")        # active|selfcheck_due|completed
    mode: Mapped[str] = mapped_column(String(8), default="normal")           # normal|test (перемотка)

    user: Mapped["User"] = relationship()


class DailyEntry(Base):
    __tablename__ = "daily_entries"
    __table_args__ = (UniqueConstraint("enrollment_id", "week_n", "day_n"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"))
    week_n: Mapped[int] = mapped_column(Integer)
    day_n: Mapped[int] = mapped_column(Integer)
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    morning_answers: Mapped[dict] = mapped_column(JSON, default=dict)
    task_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # DONE|PARTIAL|NOT_DONE
    task_answer: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    quiz_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    evening_answers: Mapped[dict] = mapped_column(JSON, default=dict)
    reflection_answers: Mapped[list] = mapped_column(JSON, default=list)
    # день из двух сессий: утро (открыть) и вечер (закрыть)
    morning_done: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    evening_done: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class SelfcheckResult(Base):
    __tablename__ = "selfcheck_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"))
    week_n: Mapped[int] = mapped_column(Integer)
    core_score: Mapped[int] = mapped_column(Integer)
    zone: Mapped[str] = mapped_column(String(8))
    triggered_criticals: Mapped[list] = mapped_column(JSON, default=list)
    flags: Mapped[dict] = mapped_column(JSON, default=dict)                  # {tag: weight}
    answers: Mapped[dict | None] = mapped_column(JSON, nullable=True)        # {q_index: вариант} — v2 хранит ответы


class ProgramTestResult(Base):
    """v2: ответы на тест программы — входной (перед неделей 1) и финальный (после недели 6).

    Тексты вопросов одинаковы (Module.program_test), поэтому результат — только ответы по id
    вопроса. Никаких баллов и интерпретаций: стандарт VERGE 2.0 §7 запрещает автоматические
    выводы, а в дневник тесты не попадают.
    """
    __tablename__ = "program_test_results"
    __table_args__ = (UniqueConstraint("enrollment_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))                             # entry|final
    answers: Mapped[dict] = mapped_column(JSON, default=dict)                # {question_id: индекс варианта}
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class FlagAccumulator(Base):
    __tablename__ = "flag_accumulator"
    __table_args__ = (UniqueConstraint("enrollment_id", "tag"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"))
    tag: Mapped[str] = mapped_column(String(16))
    total_weight: Mapped[int] = mapped_column(Integer, default=0)
    weeks_hit: Mapped[int] = mapped_column(Integer, default=0)


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(16))                     # task|reflection|final_product|note|practice
    module_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    week_n: Mapped[int | None] = mapped_column(Integer, nullable=True)
    day_n: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class FinalProductInstance(Base):
    __tablename__ = "final_product_instances"
    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"))
    saved_content: Mapped[dict] = mapped_column(JSON)


class PostmoduleResult(Base):
    __tablename__ = "postmodule_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    enrollment_id: Mapped[int] = mapped_column(ForeignKey("enrollments.id"))
    topic_scores: Mapped[dict] = mapped_column(JSON)
    recommended_modules: Mapped[list] = mapped_column(JSON)


class IntakeResult(Base):
    __tablename__ = "intake_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    scores: Mapped[dict] = mapped_column(JSON)                               # {code: 0..12}
    leading: Mapped[str] = mapped_column(String(16))
    focus1: Mapped[str | None] = mapped_column(String(16), nullable=True)
    focus2: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_soft: Mapped[bool] = mapped_column(Boolean, default=False)
    chosen_module_code: Mapped[str | None] = mapped_column(String(16), nullable=True)


# ─────────────────────────────────────────────────────────────────────────────
# АВТОРИЗАЦИЯ МОБИЛЬНОГО КЛИЕНТА (§3.1 RIDGE-IOS-PROMPT)
# ─────────────────────────────────────────────────────────────────────────────

class LinkCode(Base):
    """6-значный код для склейки каналов: бот выдаёт, приложение предъявляет.

    Нужен, чтобы человек в Telegram/WhatsApp и в iOS был ОДНИМ пользователем.
    Код одноразовый и короткоживущий; выдаётся каналом, где личность уже известна.
    """
    __tablename__ = "link_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    code: Mapped[str] = mapped_column(String(16), index=True)
    provider: Mapped[str] = mapped_column(String(16))            # чей канал выдал код
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DeviceToken(Base):
    """APNs device token устройства. Один пользователь — много устройств."""
    __tablename__ = "device_tokens"
    __table_args__ = (UniqueConstraint("token"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token: Mapped[str] = mapped_column(String(255))
    platform: Mapped[str] = mapped_column(String(16), default="ios")
    # sandbox-токены нельзя слать в prod-шлюз и наоборот — помним, откуда пришёл
    sandbox: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
