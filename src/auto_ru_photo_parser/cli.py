"""Командная строка парсера фотографий auto.ru."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from rich.console import Console

from .body_types import all_body_types, detect, filterable_body_types
from .browser import BrowserConfig
from .extract import LIST_URL
from .pipeline import RunConfig, run

console = Console()


def build_parser() -> argparse.ArgumentParser:
    slugs = ", ".join(bt.slug for bt in all_body_types() if bt.slug != "other")
    filtered = ", ".join(bt.slug for bt in filterable_body_types())
    parser = argparse.ArgumentParser(
        prog="auto-ru-photo-parser",
        description=(
            "Скачивает фотографии объявлений auto.ru и раскладывает их по папкам "
            "в соответствии с типом кузова."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"Типы кузова: {slugs}\n"
            f"С собственным фильтром auto.ru: {filtered}\n"
            "Остальные определяются по тексту карточек."
        ),
    )
    parser.add_argument("--url", default=LIST_URL, help=f"стартовый URL списка (по умолчанию {LIST_URL})")
    parser.add_argument("--pages", type=int, default=1, help="сколько страниц листинга обойти (по умолчанию 1)")
    parser.add_argument("--start-page", type=int, default=1, help="с какой страницы начать (по умолчанию 1)")
    parser.add_argument("--max-offers", type=int, default=None, help="остановиться после N объявлений")
    parser.add_argument(
        "-n", "--photos", type=int, default=5, help="сколько фото брать с объявления, 0 — все (по умолчанию 5)"
    )
    parser.add_argument(
        "--body-types",
        default="",
        help=(
            "фильтр по кузову через запятую: slug'и или русские названия "
            "(sedan,универсал) либо 'all'. Каждый кузов собирается отдельным "
            "проходом через фильтр auto.ru"
        ),
    )
    parser.add_argument(
        "--no-filter",
        action="store_true",
        help="не использовать фильтр кузова auto.ru, определять кузов по тексту карточек",
    )
    parser.add_argument(
        "--size",
        default="orig",
        choices=["orig", "1200x900", "1024x768", "800x600", "456x342"],
        help="размер скачиваемых фотографий (по умолчанию максимальный, orig)",
    )
    parser.add_argument("-o", "--output", type=Path, default=Path("data"), help="папка для результата")
    parser.add_argument("--no-gallery", action="store_true", help="не открывать карточки объявлений (быстрее)")
    parser.add_argument("--gallery-workers", type=int, default=3, help="параллельных вкладок для галерей")
    parser.add_argument("--concurrency", type=int, default=8, help="параллельных скачиваний фото")
    parser.add_argument("--headed", action="store_true", help="показать браузер (нужно для капчи)")
    parser.add_argument(
        "--captcha-wait",
        type=int,
        default=0,
        help="сколько секунд ждать ручного решения капчи в --headed режиме",
    )
    parser.add_argument("--channel", default=None, help="канал браузера Playwright, например 'chrome'")
    parser.add_argument("--profile", type=Path, default=None, help="папка persistent-профиля браузера")
    parser.add_argument("--slow-mo", type=int, default=0, help="задержка действий Playwright, мс (для отладки)")
    return parser


def parse_body_types(value: str) -> set[str] | None:
    slugs = {slug.strip().lower() for slug in value.split(",") if slug.strip()}
    if not slugs:
        return None
    if "all" in slugs:
        return {body.slug for body in filterable_body_types()}
    known = {bt.slug for bt in all_body_types()}
    resolved = set()
    for item in slugs:
        if item in known:
            resolved.add(item)
        else:
            body = detect(item)
            if body.slug == "other":
                raise SystemExit(f"Неизвестный тип кузова: {item!r}. См. --help")
            resolved.add(body.slug)
    return resolved


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    browser_config = BrowserConfig(
        headless=not args.headed,
        slow_mo_ms=args.slow_mo,
        channel=args.channel,
        captcha_wait_s=args.captcha_wait,
    )
    if args.profile:
        browser_config.profile_dir = args.profile

    config = RunConfig(
        pages=args.pages,
        start_page=args.start_page,
        max_offers=args.max_offers,
        photos_per_listing=args.photos,
        body_types=parse_body_types(args.body_types),
        output_dir=args.output,
        expand_gallery=not args.no_gallery,
        use_filter=not args.no_filter,
        gallery_workers=args.gallery_workers,
        download_concurrency=args.concurrency,
        photo_size=args.size,
        base_url=args.url,
        browser=browser_config,
    )

    try:
        asyncio.run(run(config))
    except KeyboardInterrupt:
        console.print("\n[yellow]Остановлено пользователем.[/yellow]")
        return 130
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    return 0
