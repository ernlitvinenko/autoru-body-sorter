"""Скачивание фотографий в папки, разложенные по типу кузова."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from pathlib import Path

import httpx

from .extract import normalize_photo_url
from .models import Offer, PhotoTask

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
    ),
    "Accept": "image/jpeg,image/png;q=0.9",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://auto.ru/",
}

IMAGE_EXTENSIONS = (".jpg", ".webp", ".png", ".avif")


class PhotoDownloader:
    def __init__(
        self, output_dir: Path, concurrency: int = 8, timeout_s: float = 30.0, size: str = "orig"
    ) -> None:
        self.output_dir = output_dir
        self.concurrency = max(1, concurrency)
        self.timeout_s = timeout_s
        self.size = size
        self.saved = 0
        self.skipped = 0
        self.failed = 0

    async def download_all(self, tasks: Iterable[PhotoTask]) -> int:
        tasks = list(tasks)
        semaphore = asyncio.Semaphore(self.concurrency)
        limits = httpx.Limits(max_connections=self.concurrency * 2, max_keepalive_connections=self.concurrency)

        async with httpx.AsyncClient(
            headers=HEADERS, timeout=self.timeout_s, limits=limits, follow_redirects=True
        ) as client:

            async def handle(task: PhotoTask) -> None:
                async with semaphore:
                    await self._download_one(client, task)

            await asyncio.gather(*(handle(task) for task in tasks))
        return self.saved

    async def _download_one(self, client: httpx.AsyncClient, task: PhotoTask) -> None:
        base = self._base_path(task)
        if self._already_saved(base):
            self.skipped += 1
            return

        base.parent.mkdir(parents=True, exist_ok=True)
        url = normalize_photo_url(task.url, self.size)
        for attempt in range(3):
            try:
                response = await client.get(url)
                response.raise_for_status()
                if not response.headers.get("content-type", "").startswith("image/"):
                    raise ValueError(f"не картинка: {response.headers.get('content-type')}")
                path = base.with_suffix(_detect_extension(response.content, response.headers.get("content-type")))
                path.write_bytes(response.content)
                self.saved += 1
                return
            except Exception:
                if attempt == 2:
                    self.failed += 1
                    base.with_suffix(".failed").write_text(url, encoding="utf-8")
                else:
                    await asyncio.sleep(0.7 * (attempt + 1))

    def _base_path(self, task: PhotoTask) -> Path:
        # Расширение определяется по содержимому ответа, поэтому путь — без него.
        return (
            self.output_dir
            / task.offer.body_type.slug
            / task.offer.listing_id
            / f"{task.index:02d}"
        )

    @staticmethod
    def _already_saved(base: Path) -> bool:
        return any(
            candidate.exists() and candidate.stat().st_size > 0
            for candidate in (base.with_suffix(ext) for ext in IMAGE_EXTENSIONS)
        )


def _detect_extension(data: bytes, content_type: str | None) -> str:
    """Определяет реальный формат картинки: CDN может отдать webp вместо jpeg."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[4:12] == b"ftypavif":
        return ".avif"
    ctype = (content_type or "").lower()
    for key, ext in (("jpeg", ".jpg"), ("jpg", ".jpg"), ("webp", ".webp"), ("png", ".png"), ("avif", ".avif")):
        if key in ctype:
            return ext
    return ".jpg"


def build_tasks(offers: list[Offer], photos_per_listing: int) -> list[PhotoTask]:
    tasks: list[PhotoTask] = []
    for offer in offers:
        photos = offer.photos[:photos_per_listing] if photos_per_listing > 0 else offer.photos
        for index, url in enumerate(photos, start=1):
            tasks.append(PhotoTask(offer=offer, url=url, index=index))
    return tasks


def write_manifest(output_dir: Path, offers: list[Offer]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "offers.jsonl").open("w", encoding="utf-8") as handle:
        for offer in offers:
            handle.write(json.dumps(offer.to_dict(), ensure_ascii=False) + "\n")

    with (output_dir / "offers.csv").open("w", encoding="utf-8", newline="") as handle:
        handle.write("id,body_type,title,price,photos,url\n")
        for offer in offers:
            handle.write(
                ",".join(
                    [
                        offer.listing_id,
                        offer.body_type.slug,
                        _csv(offer.title),
                        _csv(offer.price or ""),
                        str(len(offer.photos)),
                        offer.url,
                    ]
                )
                + "\n"
            )


def _csv(value: str) -> str:
    text = str(value).replace('"', '""')
    return f'"{text}"' if any(ch in text for ch in ',;"\n') else text
