"""Оркестрация: список объявлений → фотографии → сортировка по кузову."""

from __future__ import annotations

import asyncio
import contextlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode, urlparse, urlunparse

from rich.console import Console
from rich.table import Table

from .body_types import detect, filter_segment, group_members, refine_with_filter
from .browser import AutoRuBrowser, BrowserConfig, human_pause
from .download import PhotoDownloader, build_tasks, write_manifest
from .extract import LIST_URL, extract_gallery, extract_listing, filtered_list_url
from .models import Offer

console = Console()


@dataclass(slots=True)
class RunConfig:
    pages: int = 1
    start_page: int = 1
    max_offers: int | None = None
    photos_per_listing: int = 5
    body_types: set[str] | None = None
    output_dir: Path = Path("data")
    expand_gallery: bool = True
    gallery_workers: int = 3
    download_concurrency: int = 8
    photo_size: str = "orig"
    use_filter: bool = True
    base_url: str = LIST_URL
    browser: BrowserConfig = field(default_factory=BrowserConfig)


def page_url(base_url: str, page: int) -> str:
    if page <= 1:
        return base_url
    parts = urlparse(base_url)
    query = dict(pair.split("=", 1) for pair in parts.query.split("&") if "=" in pair)
    query["page"] = str(page)
    return urlunparse(parts._replace(query=urlencode(query)))


async def _scroll_to_load(page) -> None:
    """Докручивает ленту, чтобы подгрузились картинки и ленивые карточки."""
    last_images = -1
    for _ in range(40):
        await page.evaluate("window.scrollBy(0, window.innerHeight * 0.9)")
        await asyncio.sleep(0.35)
        images = await page.evaluate(
            "document.querySelectorAll('[data-seo=\"listing-item\"] img').length"
        )
        at_bottom = await page.evaluate(
            "window.scrollY + window.innerHeight >= document.body.scrollHeight - 400"
        )
        if at_bottom and images == last_images:
            break
        last_images = images
    await asyncio.sleep(0.8)
    await page.evaluate("window.scrollTo(0, 0)")
    await human_pause(0.3, 0.6)


async def _ensure_card_photos(page) -> None:
    """Прокручивает к карточкам без картинок: lazy-загрузка срабатывает по видимости."""
    for _ in range(2):
        missing = await page.evaluate(
            """() => [...document.querySelectorAll('[data-seo="listing-item"]')]
                .map((card, index) => (card.querySelector('img') ? -1 : index))
                .filter((index) => index >= 0)"""
        )
        if not missing:
            return
        cards = page.locator('[data-seo="listing-item"]')
        for index in missing:
            with contextlib.suppress(Exception):
                await cards.nth(index).scroll_into_view_if_needed(timeout=3_000)
                await asyncio.sleep(0.5)
    await page.evaluate("window.scrollTo(0, 0)")
    await human_pause(0.3, 0.6)


async def collect_offers(browser: AutoRuBrowser, config: RunConfig) -> list[Offer]:
    if config.body_types and config.use_filter:
        return await collect_offers_filtered(browser, config)
    return await collect_offers_plain(browser, config)


async def _collect_page(browser: AutoRuBrowser, url: str) -> list[Offer]:
    page = await browser.new_page()
    try:
        await browser.open(page, url)
        try:
            await page.wait_for_selector(
                '[data-seo="listing-item"], a[href*="/sale/"]', timeout=20_000
            )
        except Exception:
            console.print("[yellow]⚠ Карточки не появились сразу, пробую разобрать как есть[/yellow]")

        await _scroll_to_load(page)
        await _ensure_card_photos(page)
        return await extract_listing(page)
    finally:
        await page.close()


async def collect_offers_filtered(browser: AutoRuBrowser, config: RunConfig) -> list[Offer]:
    """Обходит листинг отдельно по каждому выбранному кузову через фильтр auto.ru.

    Фильтр задаётся SEO-сегментом пути (/cars/all/body-sedan/), поэтому тип
    кузова объявления берётся из самого фильтра, а не угадывается по тексту.
    """
    offers: list[Offer] = []
    seen: set[str] = set()

    for body_type in (detect(slug) for slug in sorted(config.body_types or [])):
        segment = filter_segment(body_type.slug)
        if not segment:
            continue

        for page_number in range(config.start_page, config.start_page + config.pages):
            url = page_url(filtered_list_url(config.base_url, segment), page_number)
            console.print(
                f"[cyan]→ {body_type.title} (стр. {page_number}):[/cyan] {url}"
            )
            page_offers = await _collect_page(browser, url)
            fresh = [offer for offer in page_offers if offer.listing_id not in seen]
            for offer in fresh:
                seen.add(offer.listing_id)
                # Фильтр задаёт группу, точный кузов уточняем по тексту карточки.
                offer.body_type = refine_with_filter(body_type.slug, offer.body_type.slug)
            offers.extend(fresh)
            console.print(f"  найдено объявлений: [bold]{len(fresh)}[/bold] (всего {len(offers)})")

            if config.max_offers and len(offers) >= config.max_offers:
                return offers[: config.max_offers]
            if not fresh:
                console.print("[yellow]Пустая страница — по этому кузову дальше не иду.[/yellow]")
                break
            await human_pause(1.0, 2.5)

    fallback = [slug for slug in sorted(config.body_types or []) if not filter_segment(slug)]
    if fallback:
        titles = ", ".join(detect(slug).title for slug in fallback)
        console.print(
            f"[yellow]⚠ У auto.ru нет фильтра для: {titles}. "
            "Ищу их по тексту карточек в общем листинге.[/yellow]"
        )
        wanted = set(fallback)
        for offer in await collect_offers_plain(browser, config):
            if offer.listing_id in seen or offer.body_type.slug not in wanted:
                continue
            seen.add(offer.listing_id)
            offers.append(offer)

    return offers


async def collect_offers_plain(browser: AutoRuBrowser, config: RunConfig) -> list[Offer]:
    offers: list[Offer] = []
    seen: set[str] = set()

    for page_number in range(config.start_page, config.start_page + config.pages):
        url = page_url(config.base_url, page_number)
        console.print(f"[cyan]→ Страница {page_number}:[/cyan] {url}")

        page_offers = await _collect_page(browser, url)

        fresh = [offer for offer in page_offers if offer.listing_id not in seen]
        for offer in fresh:
            seen.add(offer.listing_id)
        offers.extend(fresh)
        console.print(f"  найдено объявлений: [bold]{len(fresh)}[/bold] (всего {len(offers)})")

        if config.max_offers and len(offers) >= config.max_offers:
            offers = offers[: config.max_offers]
            break
        if not fresh:
            console.print("[yellow]Пустая страница — дальше не иду.[/yellow]")
            break
        await human_pause(1.0, 2.5)

    return offers


def filter_offers(offers: list[Offer], config: RunConfig) -> list[Offer]:
    if not config.body_types:
        return offers
    wanted: set[str] = set()
    for slug in config.body_types:
        wanted |= group_members(slug.strip().lower())
    return [offer for offer in offers if offer.body_type.slug in wanted]


async def expand_galleries(browser: AutoRuBrowser, offers: list[Offer], config: RunConfig) -> None:
    """Догружает фотографии из галереи карточки объявления (а не только обложку)."""
    targets = [
        offer
        for offer in offers
        if offer.url
        and config.photos_per_listing > 0
        and len(offer.photos) < config.photos_per_listing
    ]
    if not targets:
        return

    queue: asyncio.Queue[Offer] = asyncio.Queue()
    for offer in targets:
        queue.put_nowait(offer)

    progress = {"done": 0}
    total = len(targets)
    console.print(f"[cyan]→ Догружаю галереи:[/cyan] {total} объявлений, воркеров {config.gallery_workers}")

    async def worker() -> None:
        page = await browser.new_page()
        try:
            while True:
                try:
                    offer = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                try:
                    await browser.open(page, offer.url)
                    photos = await extract_gallery(page, config.photos_per_listing)
                    if len(photos) > len(offer.photos):
                        offer.photos = photos
                except Exception as exc:  # объявление могло быть снято
                    console.print(f"  [yellow]⚠ {offer.url}: {exc}[/yellow]")
                finally:
                    queue.task_done()
                    progress["done"] += 1
                await human_pause(0.5, 1.4)
        finally:
            await page.close()

    await asyncio.gather(*(worker() for _ in range(max(1, config.gallery_workers))))
    console.print(f"  галереи обработаны: {progress['done']}/{total}")


async def run(config: RunConfig) -> list[Offer]:
    async with AutoRuBrowser(config.browser) as browser:
        if config.start_page > 1:
            await browser.discover_region(config.base_url)
        offers = await collect_offers(browser, config)
        offers = filter_offers(offers, config)
        console.print(f"[bold]К работе принято объявлений:[/bold] {len(offers)}")
        if not offers:
            console.print("[yellow]Ничего не найдено. Возможно, нужен --headed для прохождения капчи.[/yellow]")
            return []

        if config.expand_gallery:
            await expand_galleries(browser, offers, config)

    tasks = build_tasks(offers, config.photos_per_listing)
    console.print(f"[cyan]→ Скачиваю фотографии:[/cyan] {len(tasks)} шт. → {config.output_dir}")

    downloader = PhotoDownloader(
        config.output_dir, concurrency=config.download_concurrency, size=config.photo_size
    )
    await downloader.download_all(tasks)
    write_manifest(config.output_dir, offers)

    print_summary(offers, config, downloader)
    return offers


def print_summary(offers: list[Offer], config: RunConfig, downloader: PhotoDownloader) -> None:
    counter = Counter(offer.body_type for offer in offers)
    table = Table(title="Сортировка по типу кузова")
    table.add_column("Тип кузова")
    table.add_column("Slug (папка)")
    table.add_column("Объявлений", justify="right")
    table.add_column("Фото", justify="right")
    for body_type, count in counter.most_common():
        photos = sum(min(len(o.photos), config.photos_per_listing or len(o.photos)) for o in offers if o.body_type == body_type)
        table.add_row(body_type.title, body_type.slug, str(count), str(photos))
    console.print(table)
    console.print(
        f"Скачано: [green]{downloader.saved}[/green], "
        f"пропущено (уже были): {downloader.skipped}, ошибок: [red]{downloader.failed}[/red]"
    )
    console.print(f"Результат: [bold]{config.output_dir}[/bold] (offers.csv, offers.jsonl)")
