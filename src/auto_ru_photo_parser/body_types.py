"""Нормализация типов кузова.

auto.ru отдаёт тип кузова по-разному в зависимости от источника данных:
русским словом в тексте карточки ("седан") или английским enum в JSON
("SEDAN"). Всё сводим к стабильному slug'у и человекочитаемому названию —
именно по slug'у раскладываются фотографии по папкам.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# slug -> (название, [варианты написания])
_CANONICAL: dict[str, tuple[str, tuple[str, ...]]] = {
    "sedan": ("Седан", ("седан", "sedan")),
    "hatchback": ("Хэтчбек", ("хэтчбек", "хетчбэк", "хетчбек", "hatchback")),
    "liftback": ("Лифтбек", ("лифтбек", "liftback")),
    "wagon": ("Универсал", ("универсал", "wagon", "estate")),
    "suv": ("Внедорожник", ("внедорожник", "suv", "джип", "allroad")),
    "crossover": ("Кроссовер", ("кроссовер", "crossover")),
    "coupe": ("Купе", ("купе", "coupe")),
    "minivan": ("Минивэн", ("минивэн", "минивен", "minivan", "mpv")),
    "pickup": ("Пикап", ("пикап", "pickup")),
    "cabriolet": ("Кабриолет", ("кабриолет", "cabriolet", "convertible")),
    "roadster": ("Родстер", ("родстер", "roadster")),
    "van": ("Фургон", ("фургон", "van")),
    "minibus": ("Микроавтобус", ("микроавтобус", "minibus")),
    "limousine": ("Лимузин", ("лимузин", "limousine", "limo")),
    "other": ("Другое", ()),
}

# Длинные/специфичные варианты проверяем раньше коротких, чтобы
# "кроссовер" не превратился в "внедорожник" по общему корню.
_LOOKUP: list[tuple[str, str]] = sorted(
    (
        (variant.lower(), slug)
        for slug, (_name, variants) in _CANONICAL.items()
        for variant in variants
    ),
    key=lambda item: len(item[0]),
    reverse=True,
)

_WORD_RE = re.compile(r"[a-zа-яё]+", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class BodyType:
    slug: str
    title: str

    def __str__(self) -> str:
        return self.title


def detect(*candidates: str | None) -> BodyType:
    """Определяет тип кузова по любому количеству текстовых подсказок.

    Подсказки проверяются по очереди: сначала точное совпадение целого
    значения, затем вхождение отдельного слова, затем подстрока.
    """
    for candidate in candidates:
        if not candidate:
            continue
        text = str(candidate).strip().lower()
        if not text:
            continue
        if text in _CANONICAL:
            return _make(text)

        words = _WORD_RE.findall(text)
        for variant, slug in _LOOKUP:
            if " " in variant:
                if variant in text:
                    return _make(slug)
                continue
            if variant in words:
                return _make(slug)
        for variant, slug in _LOOKUP:
            if len(variant) >= 4 and variant in text:
                return _make(slug)
    return _make("other")


def _make(slug: str) -> BodyType:
    title = _CANONICAL[slug][0]
    return BodyType(slug=slug, title=title)


def all_body_types() -> list[BodyType]:
    return [_make(slug) for slug in _CANONICAL]


# SEO-сегменты фильтра auto.ru «Кузов»: /cars/all/<segment>/
# (auto.ru раскладывает кузова в такие URL-сегменты, включая группы вроде
# «Хэтчбек 3 дв.» → body-hatchback_3_doors).
AUTORU_FILTER_PATHS: dict[str, str] = {
    "sedan": "body-sedan",
    "hatchback": "body-hatchback",
    "liftback": "body-liftback",
    "wagon": "body-wagon",
    "suv": "body-allroad",  # «Внедорожник»: сюда же попадают кроссоверы
    "crossover": "body-allroad",
    "coupe": "body-coupe",
    "minivan": "body-minivan",
    "pickup": "body-pickup",
    "cabriolet": "body-cabrio",
    "van": "body-van",
    "limousine": "body-limousine",
}


def filter_segment(slug: str) -> str | None:
    """URL-сегмент фильтра кузова для auto.ru (None — своего фильтра нет)."""
    return AUTORU_FILTER_PATHS.get(slug)


# Фильтр auto.ru — это группа: например «Хэтчбек» включает лифтбеки,
# «Кабриолет» — родстеры. Внутри группы уточняем кузов по тексту карточки,
# но не даём тексту увести объявление в постороннюю группу.
FILTER_GROUPS: dict[str, set[str]] = {
    "hatchback": {"hatchback", "liftback"},
    "cabriolet": {"cabriolet", "roadster"},
    "suv": {"suv", "crossover"},
}

# Обратное соответствие: какой фильтр включает данный кузов.
FILTER_KEY: dict[str, str] = {
    "crossover": "suv",
    "liftback": "hatchback",
    "roadster": "cabriolet",
}


def refine_with_filter(filter_slug: str, detected_slug: str) -> BodyType:
    """Уточняет кузов внутри группы фильтра, иначе возвращает кузов фильтра."""
    key = FILTER_KEY.get(filter_slug, filter_slug)
    allowed = FILTER_GROUPS.get(key, {key}) | {filter_slug}
    if detected_slug in allowed:
        return _make(detected_slug)
    return _make(filter_slug)


def group_members(slug: str) -> set[str]:
    """Все кузова, которые покрывает фильтр (сам кузов + уточнения группы)."""
    key = FILTER_KEY.get(slug, slug)
    return FILTER_GROUPS.get(key, {key}) | {slug}


def filterable_body_types() -> list[BodyType]:
    """Кузова, у которых есть свой фильтр (без дублей вроде suv/crossover)."""
    seen_segments: set[str] = set()
    result: list[BodyType] = []
    for slug, segment in AUTORU_FILTER_PATHS.items():
        if segment in seen_segments:
            continue
        seen_segments.add(segment)
        result.append(_make(slug))
    return result
