"""Парсер фотографий объявлений auto.ru с сортировкой по типу кузова."""

from __future__ import annotations

from .body_types import (
    BodyType,
    all_body_types,
    detect,
    filter_segment,
    filterable_body_types,
)
from .cli import main
from .extract import filtered_list_url
from .models import Offer
from .pipeline import RunConfig, run

__all__ = [
    "BodyType",
    "Offer",
    "RunConfig",
    "all_body_types",
    "detect",
    "filter_segment",
    "filterable_body_types",
    "filtered_list_url",
    "main",
    "run",
]

__version__ = "0.1.0"
