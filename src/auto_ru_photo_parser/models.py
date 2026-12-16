"""Модели данных парсера."""

from __future__ import annotations

from dataclasses import dataclass, field

from .body_types import BodyType


@dataclass(slots=True)
class Offer:
    """Одно объявление с карточки списка."""

    listing_id: str
    url: str
    title: str
    body_type: BodyType
    price: str | None = None
    photos: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.listing_id,
            "url": self.url,
            "title": self.title,
            "body_type": self.body_type.slug,
            "body_type_title": self.body_type.title,
            "price": self.price,
            "photos": self.photos,
        }


@dataclass(slots=True)
class PhotoTask:
    """Фотография, ожидающая скачивания."""

    offer: Offer
    url: str
    index: int
