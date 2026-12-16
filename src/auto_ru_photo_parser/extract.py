"""Извлечение объявлений и ссылок на фотографии со страниц auto.ru.

Текущий листинг auto.ru (desktop-search / «universal» вёрстка) рендерится
на сервере: карточки лежат прямо в DOM, у каждой — мини-карусель из
нескольких фотографий. Дополнительно пробуем прочитать состояние
приложения (__INITIAL_STATE__ и т.п.), если оно когда-нибудь вернётся
в разметку — код это переживёт.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse, urlunparse

from playwright.async_api import Page

from .body_types import detect
from .models import Offer

LIST_URL = "https://auto.ru/cars/all/"

PHOTO_HOSTS = ("avatars.avto.ru", "avatars.mds.yandex.net", "img.auto.ru", "photo.auto.ru")

_FILTER_PATH_RE = re.compile(r"/body-[a-z0-9_]+/?$")


def filtered_list_url(base_url: str, segment: str) -> str:
    """Ссылка на листинг с фильтром кузова: /cars/all/body-sedan/."""
    parts = urlparse(base_url)
    path = _FILTER_PATH_RE.sub("/", parts.path).rstrip("/")
    path = f"{path}/{segment}/"
    return urlunparse(parts._replace(path=path, query=""))

# ---------------------------------------------------------------------------
# JS: сбор карточек из DOM
# ---------------------------------------------------------------------------
COLLECT_DOM_JS = r"""
() => {
  const PHOTO_RE = /avatars\.(avto|mds)\.yandex|avatars\.avto\.ru|img\.auto\.ru|photo\.auto\.ru/;
  const isPhoto = (url) => typeof url === 'string' && PHOTO_RE.test(url);

  const unique = (items) => [...new Set(items)];

  const cardText = (node) => {
    const text = node.innerText || '';
    return text.split('\n').map((line) => line.replace(/\u00a0/g, ' ').trim()).filter(Boolean);
  };

  const imageUrls = (card) => {
    const urls = [];
    for (const img of card.querySelectorAll('img')) {
      const src = img.currentSrc || img.src || '';
      if (isPhoto(src)) urls.push(src);
      const srcset = img.getAttribute('srcset') || '';
      for (const part of srcset.split(',')) {
        const url = part.trim().split(/\s+/)[0];
        if (isPhoto(url)) urls.push(url);
      }
      const dataSrc = img.getAttribute('data-src');
      if (isPhoto(dataSrc)) urls.push(dataSrc);
    }
    return unique(urls);
  };

  const cards = [...document.querySelectorAll('[data-seo="listing-item"]')];
  const collected = new Map();

  const process = (card) => {
    const link = card.querySelector('a[href*="/sale/"]');
    if (!link) return;
    const href = link.href;
    const lines = cardText(card);
    const specs = [...card.querySelectorAll('[class*="ListingItemUniversalSpecs__spec"]')]
      .map((node) => node.innerText.replace(/\u00a0/g, ' ').trim())
      .filter(Boolean);
    const title = card.querySelector('.ListingItemTitle__link, .ListingItemTitle a')?.innerText?.trim()
      || card.querySelector('h3')?.innerText?.trim()
      || '';
    const data = {
      href,
      title,
      lines,
      specs,
      images: imageUrls(card),
    };
    const existing = collected.get(href);
    if (!existing) {
      collected.set(href, data);
    } else {
      existing.images = unique([...existing.images, ...data.images]);
      existing.lines = existing.lines.length ? existing.lines : lines;
      existing.specs = existing.specs.length ? existing.specs : specs;
      existing.title = existing.title || title;
    }
  };

  for (const card of cards) process(card);

  if (!collected.size) {
    // Резервный путь: поднимаемся от ссылок на объявления к их карточкам.
    for (const link of document.querySelectorAll('a[href*="/sale/"]')) {
      let node = link;
      for (let i = 0; i < 5 && node && node.parentElement; i += 1) {
        node = node.parentElement;
        if (node.querySelector && node.querySelector('img') && (node.innerText || '').length > 60) {
          process(node);
          break;
        }
      }
    }
  }

  return [...collected.values()];
}
"""

# ---------------------------------------------------------------------------
# JS: состояние приложения (если присутствует)
# ---------------------------------------------------------------------------
COLLECT_STATE_JS = r"""
() => {
  const results = [];
  const seen = new Set();
  let visited = 0;
  const LIMIT = 200000;

  const keyOf = (o) => o.id ?? o.offer_id ?? o.sale_id ?? o.listing_id ?? null;

  const pushString = (arr, v) => {
    if (typeof v === 'string' && /^(\/\/|https?:)/.test(v)) arr.push(v);
  };

  const collectImage = (arr, img) => {
    if (!img) return;
    if (typeof img === 'string') return pushString(arr, img);
    pushString(arr, img.base_url);
    pushString(arr, img.baseUrl);
    pushString(arr, img.url);
    pushString(arr, img.src);
    if (img.sizes && typeof img.sizes === 'object') {
      for (const value of Object.values(img.sizes)) {
        if (typeof value === 'string') pushString(arr, value);
        else if (value && typeof value === 'object') {
          pushString(arr, value.url);
          pushString(arr, value.base_url);
        }
      }
    }
  };

  const walk = (node, depth) => {
    if (!node || typeof node !== 'object' || visited > LIMIT || depth > 20) return;
    visited += 1;
    if (Array.isArray(node)) {
      for (const item of node) walk(item, depth + 1);
      return;
    }
    const vi = node.vehicle_info || node.vehicleInfo;
    const tp = (vi && (vi.tech_param || vi.techParam)) || node.tech_param || node.techParam;
    const id = keyOf(node);
    if (tp && id && !seen.has(String(id))) {
      const arr = [];
      if (Array.isArray(node.images)) node.images.forEach((img) => collectImage(arr, img));
      collectImage(arr, node.image);
      if (arr.length) {
        seen.add(String(id));
        const info = node.price_info || node.priceInfo || {};
        results.push({
          id: String(id),
          url: node.url || node.offer_url || node.share_url || null,
          title: tp.human_name || [tp.mark, tp.model].filter(Boolean).join(' ') || node.title || null,
          body: tp.body_type || tp.bodyType || node.body_type || null,
          price: (info && (info.price || info.offer_price)) || node.price || null,
          images: [...new Set(arr)].slice(0, 40),
        });
      }
    }
    for (const value of Object.values(node)) walk(value, depth + 1);
  };

  for (const key of ['__INITIAL_STATE__', '__NEXT_DATA__', '__PRELOADED_STATE__']) {
    try {
      if (window[key]) walk(window[key], 0);
    } catch (e) { /* игнорируем битые ветки состояния */ }
  }
  return results;
}
"""

# ---------------------------------------------------------------------------
# JS: галерея на странице объявления
# ---------------------------------------------------------------------------
COLLECT_GALLERY_JS = r"""
() => {
  const urls = new Set();
  const PHOTO_RE = /avatars\.(avto|mds)\.yandex|avatars\.avto\.ru|img\.auto\.ru|photo\.auto\.ru/;

  const addFromDom = (root) => {
    for (const img of root.querySelectorAll('img')) {
      const src = img.currentSrc || img.src || img.dataset.src || '';
      if (PHOTO_RE.test(src)) urls.add(src);
      const srcset = img.getAttribute('srcset') || '';
      for (const part of srcset.split(',')) {
        const url = part.trim().split(/\s+/)[0];
        if (PHOTO_RE.test(url)) urls.add(url);
      }
    }
  };

  for (const selector of [
    '[data-ftid="bulletin-media"]',
    '.ImageGallery',
    '[class*="gallery"]',
    '[class*="Gallery"]',
    'main',
  ]) {
    const root = document.querySelector(selector);
    if (root) addFromDom(root);
  }

  const state = window.__INITIAL_STATE__;
  const walk = (value) => {
    if (!value) return;
    if (typeof value === 'string') {
      if (PHOTO_RE.test(value)) urls.add(value);
      return;
    }
    if (Array.isArray(value)) { value.forEach(walk); return; }
    if (typeof value === 'object') {
      if (value.sizes && typeof value.sizes === 'object') {
        for (const size of Object.values(value.sizes)) {
          if (typeof size === 'string') walk(size);
          else if (size && typeof size === 'object') walk(size.url || size.base_url);
        }
      }
      for (const key of ['url', 'base_url', 'baseUrl', 'src']) {
        if (typeof value[key] === 'string') walk(value[key]);
      }
    }
  };
  walk(state?.offer?.images);
  walk(state?.offer?.image);
  walk(state?.offer?.photo);

  return [...urls];
}
"""

_SIZE_SUFFIX_RE = re.compile(r"^(orig|full|large|medium|small|\d+x\d+|2x|3x)$", re.IGNORECASE)
_URL_ID_RE = re.compile(r"/sale/[^/]+/[^/]+/(\d+)(?:[-/]|$)")
_ANY_ID_RE = re.compile(r"(\d{6,})")

# Годы, пробег и прочие числа не должны попадать в идентификатор.
_TITLE_NOISE = re.compile(r"^(ещё\s+\d+\s+фото|комплектация|•|.+фото)$", re.IGNORECASE)


def normalize_photo_url(url: str, size: str = "orig") -> str:
    """Приводит ссылку к абсолютному виду и максимальному размеру.

    Формат Яндекс.Аватаров: .../get-autoru-vos/hash/1200x900 — последний
    сегмент это размер, поэтому меняем его на «orig» (полный кадр).
    """
    if not url:
        return ""
    url = url.strip().split("?", 1)[0]
    if url.startswith("//"):
        url = "https:" + url
    head, _, tail = url.rpartition("/")
    if head and _SIZE_SUFFIX_RE.match(tail):
        url = f"{head}/{size}"
    return url


def photo_key(url: str) -> str:
    """Идентификатор самой картинки: путь без размера."""
    return url.rpartition("/")[0] if _SIZE_SUFFIX_RE.match(url.rpartition("/")[2]) else url


def body_hint_from_specs(specs: list[str]) -> str | None:
    for spec in specs:
        body = detect(spec)
        if body.slug != "other":
            return spec
    return None


def listing_id_from_url(url: str) -> str | None:
    path = urlparse(url).path
    match = _URL_ID_RE.search(path)
    if match:
        return match.group(1)
    match = _ANY_ID_RE.search(path)
    return match.group(1) if match else None


def title_from_card(card: dict) -> str:
    title = (card.get("title") or "").strip()
    if title:
        return title
    for line in card.get("lines") or []:
        if _TITLE_NOISE.match(line):
            continue
        if detect(line).slug != "other":
            continue
        if "₽" in line or line in {"Белый", "Чёрный", "Серебристый"}:
            continue
        return line
    return "Без названия"


def _absolute(url: str | None, base: str = LIST_URL) -> str:
    return urljoin(base, url) if url else ""


async def collect_state_offers(page: Page) -> list[dict]:
    try:
        return await page.evaluate(COLLECT_STATE_JS)
    except Exception:
        return []


async def collect_dom_cards(page: Page) -> list[dict]:
    try:
        return await page.evaluate(COLLECT_DOM_JS)
    except Exception:
        return []


async def extract_listing(page: Page) -> list[Offer]:
    """Собирает объявления со страницы списка, объединяя DOM и JSON-состояние."""
    dom_cards = await collect_dom_cards(page)
    state_offers = await collect_state_offers(page)

    dom_by_id: dict[str, dict] = {}
    for card in dom_cards:
        listing_id = listing_id_from_url(card.get("href", ""))
        if listing_id and listing_id not in dom_by_id:
            dom_by_id[listing_id] = card

    offers: list[Offer] = []
    seen: set[str] = set()

    for raw in state_offers:
        listing_id = str(raw.get("id"))
        if not listing_id or listing_id in seen:
            continue
        seen.add(listing_id)
        card = dom_by_id.get(listing_id, {})

        body = detect(
            raw.get("body"),
            body_hint_from_specs(card.get("specs") or []),
            *(card.get("specs") or []),
            card.get("text"),
        )
        photos = _unique_photos([*(raw.get("images") or []), *(card.get("images") or [])])

        offers.append(
            Offer(
                listing_id=listing_id,
                url=_absolute(raw.get("url") or card.get("href")),
                title=(raw.get("title") or title_from_card(card)).strip(),
                body_type=body,
                price=_format_price(raw.get("price")) or _price_from_lines(card.get("lines") or []),
                photos=photos,
            )
        )

    for listing_id, card in dom_by_id.items():
        if listing_id in seen:
            continue
        seen.add(listing_id)
        photos = _unique_photos(card.get("images") or [])
        specs = card.get("specs") or []
        offers.append(
            Offer(
                listing_id=listing_id,
                url=_absolute(card.get("href")),
                title=title_from_card(card),
                body_type=detect(body_hint_from_specs(specs), *specs, *(card.get("lines") or [])),
                price=_price_from_lines(card.get("lines") or []),
                photos=photos,
            )
        )

    return offers


async def extract_gallery(page: Page, limit: int) -> list[str]:
    try:
        raw_urls = await page.evaluate(COLLECT_GALLERY_JS)
    except Exception:
        raw_urls = []
    return _unique_photos(raw_urls)[:limit]


def _unique_photos(urls: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for url in urls:
        normalized = normalize_photo_url(url)
        if not normalized or not _is_photo(normalized):
            continue
        key = photo_key(normalized)
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def _is_photo(url: str) -> bool:
    return any(host in url for host in PHOTO_HOSTS)


def _price_from_lines(lines: list[str]) -> str | None:
    for line in lines:
        if "₽" in line and any(ch.isdigit() for ch in line):
            return line.replace("\u00a0", " ").strip()
    return None


def _format_price(price: object) -> str | None:
    if price is None:
        return None
    if isinstance(price, dict):
        price = price.get("price") or price.get("value") or price.get("amount")
    if price is None:
        return None
    text = str(price)
    if text.isdigit():
        return f"{int(text):,}".replace(",", " ") + " ₽"
    return text
