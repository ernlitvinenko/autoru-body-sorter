"""Запуск браузера Playwright с настройками, снижающими шанс капчи."""

from __future__ import annotations

import asyncio
import contextlib
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/141.0.0.0 Safari/537.36"
)

# Убираем самые очевидные следы автоматизации.
_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['ru-RU', 'ru', 'en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = window.chrome || { runtime: {} };
const originalQuery = window.navigator.permissions?.query;
if (originalQuery) {
  window.navigator.permissions.query = (parameters) =>
    parameters.name === 'notifications'
      ? Promise.resolve({ state: Notification.permission })
      : originalQuery(parameters);
}
"""

_CAPTCHA_MARKERS = (
    "Подтвердите, что вы не робот",
    "Доступ ограничен",
    "Ой!",
    "SmartCaptcha",
)


@dataclass(slots=True)
class BrowserConfig:
    headless: bool = True
    profile_dir: Path = field(default_factory=lambda: Path.home() / ".cache" / "auto-ru-photo-parser" / "profile")
    channel: str | None = None
    timeout_ms: int = 45_000
    slow_mo_ms: int = 0
    captcha_wait_s: int = 0
    user_agent: str = DEFAULT_UA


class AutoRuBrowser:
    """Persistent-контекст: cookies (включая пройденную капчу) живут между запусками."""

    def __init__(self, config: BrowserConfig) -> None:
        self.config = config
        self.region_prefix = ""
        self._pw: Playwright | None = None
        self._context: BrowserContext | None = None

    async def __aenter__(self) -> "AutoRuBrowser":
        self.config.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()
        self._context = await self._pw.chromium.launch_persistent_context(
            user_data_dir=str(self.config.profile_dir),
            headless=self.config.headless,
            channel=self.config.channel or None,
            slow_mo=self.config.slow_mo_ms or 0,
            user_agent=self.config.user_agent,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            viewport={"width": 1440, "height": 900},
            screen={"width": 1440, "height": 900},
            device_scale_factor=2,
            java_script_enabled=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-infobars",
                "--lang=ru-RU",
            ],
            extra_http_headers={
                "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
                "Sec-Ch-Ua": '"Chromium";v="141", "Not(A:Brand";v="24", "Google Chrome";v="141"',
                "Sec-Ch-Ua-Platform": '"macOS"',
            },
        )
        await self._context.add_init_script(_STEALTH_JS)
        # Согласие с региональным уведомлением: без него auto.ru отдаёт заглушку.
        await self._context.add_cookies(
            [
                {"name": "autoru_gdpr", "value": "1", "domain": ".auto.ru", "path": "/"},
                {"name": "autoru_gdpr", "value": "1", "domain": "auto.ru", "path": "/"},
            ]
        )
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        with contextlib.suppress(Exception):
            if self._context:
                await self._context.close()
        with contextlib.suppress(Exception):
            if self._pw:
                await self._pw.stop()

    @property
    def context(self) -> BrowserContext:
        if not self._context:
            raise RuntimeError("Браузер не запущен, используйте 'async with AutoRuBrowser(...)'")
        return self._context

    async def new_page(self) -> Page:
        page = await self.context.new_page()
        page.set_default_timeout(self.config.timeout_ms)
        page.set_default_navigation_timeout(self.config.timeout_ms)
        return page

    async def open(self, page: Page, url: str) -> Page:
        """Открывает страницу и ждёт, пока уляжется основная загрузка."""
        await page.goto(self.region_url(url), wait_until="domcontentloaded")
        self._detect_region(page.url)
        await self._pass_region_gate(page)
        await self._pass_captcha(page)
        with contextlib.suppress(Exception):
            await page.wait_for_load_state("networkidle", timeout=15_000)
        return page

    async def discover_region(self, base_url: str) -> None:
        """Узнаёт региональный префикс auto.ru (/moskva/, /spb/, ...).

        Без него регион-редирект теряет query-параметры, и ?page=N не работает.
        """
        page = await self.new_page()
        try:
            await page.goto(base_url, wait_until="domcontentloaded")
            self._detect_region(page.url)
        finally:
            await page.close()

    def _detect_region(self, url: str) -> None:
        match = re.match(r"^/([a-z0-9_-]+)/cars/", urlparse(url).path)
        if match:
            self.region_prefix = "/" + match.group(1)

    def region_url(self, url: str) -> str:
        """Подставляет региональный префикс в путь листинга."""
        if not self.region_prefix:
            return url
        parts = urlparse(url)
        if parts.path.startswith(self.region_prefix + "/"):
            return url
        if parts.path.startswith("/cars/"):
            return urlunparse(parts._replace(path=self.region_prefix + parts.path))
        return url

    async def _pass_region_gate(self, page: Page) -> None:
        """auto.ru вне РФ показывает заглушку с кнопкой «Я согласен»."""
        try:
            body = await page.locator("body").inner_text(timeout=3_000)
        except Exception:
            return
        if "не предназначен для вашего региона" not in body:
            return
        with contextlib.suppress(Exception):
            await page.locator("#confirm-button, a[href*='/gdpr/confirm']").first.click()
            await page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(1.0)

    async def _pass_captcha(self, page: Page) -> None:
        if not await is_captcha(page):
            return

        if self.config.headless and self.config.captcha_wait_s <= 0:
            raise RuntimeError(
                "auto.ru показал капчу (SmartCaptcha). Запустите с флагом --headed: "
                "капча решается один раз вручную, cookies сохраняются в профиле "
                f"({self.config.profile_dir})."
            )

        print("⚠️  Похоже на капчу. Обновите страницу в открытом браузере и решите её.")
        deadline = asyncio.get_running_loop().time() + max(self.config.captcha_wait_s, 120)
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(3)
            if not await is_captcha(page):
                print("✅ Капча пройдена, продолжаю.")
                return
        raise TimeoutError("Капча не была пройдена за отведённое время")


async def is_captcha(page: Page) -> bool:
    try:
        if await page.locator("iframe[src*='captcha'], .SmartCaptcha").count():
            return True
        body = await page.locator("body").inner_text(timeout=5_000)
    except Exception:
        return False
    return any(marker in body for marker in _CAPTCHA_MARKERS[:2])


async def human_pause(min_s: float = 0.6, max_s: float = 1.8) -> None:
    await asyncio.sleep(random.uniform(min_s, max_s))
