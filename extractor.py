"""Playwright-driven page loading and batch extraction."""

from __future__ import annotations

import asyncio
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable

import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from parsers import parse_project_html, parse_project_page
from utils import describe_exception, is_allowed_propertyfinder_url, is_transient_error, maybe_sleep


ProgressCallback = Callable[[int, int, str], None]
StatusCallback = Callable[[str, str, str], None]
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/134.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
}


@dataclass(slots=True)
class ExtractionOptions:
    convert_prices_numeric: bool = False
    convert_sqft_numeric: bool = False
    leave_missing_blank: bool = True
    join_multi_value_fields: bool = True
    timeout_ms: int = 30_000
    polite_delay_seconds: float = 1.25
    retry_count: int = 1
    headless: bool = True


class PropertyFinderExtractor:
    """Thin extraction layer that can later be swapped for an API client."""

    def __init__(self, options: ExtractionOptions | None = None) -> None:
        self.options = options or ExtractionOptions()

    def extract_many(
        self,
        urls: list[str],
        *,
        progress_callback: ProgressCallback | None = None,
        status_callback: StatusCallback | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        results: list[dict[str, Any]] = []
        failures: list[dict[str, str]] = []

        for index, url in enumerate(urls, start=1):
            if progress_callback:
                progress_callback(index - 1, len(urls), url)
            if status_callback:
                status_callback(url, "running", "Loading page")

            if not is_allowed_propertyfinder_url(url):
                message = "Skipped: only authorized Property Finder UAE new-project URLs are allowed."
                failures.append({"url": url, "error": message})
                if status_callback:
                    status_callback(url, "failed", message)
                continue

            try:
                record = self._extract_one_with_fallback(url, None)
                results.append(record)
                if status_callback:
                    status_callback(url, "success", "Extracted")
            except Exception as exc:  # noqa: BLE001
                message = describe_exception(exc)
                failures.append({"url": url, "error": message})
                if status_callback:
                    status_callback(url, "failed", message)

            if progress_callback:
                progress_callback(index, len(urls), url)
            maybe_sleep(self.options.polite_delay_seconds)

        return results, failures

    def extract_one(self, url: str) -> dict[str, Any]:
        if not is_allowed_propertyfinder_url(url):
            raise ValueError("Only authorized Property Finder UAE new-project URLs are allowed.")

        return self._extract_one_with_fallback(url, None)

    def _extract_one_with_fallback(self, url: str, context: Any | None) -> dict[str, Any]:
        try:
            return self._extract_single_via_http(url)
        except Exception:
            if context is None:
                with _playwright_session() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=self.options.headless)
                        context = browser.new_context()
                    except Exception as exc:  # noqa: BLE001
                        raise RuntimeError(f"Failed to initialize browser: {describe_exception(exc)}") from exc
                    try:
                        return self._extract_single_with_retry(context, url)
                    finally:
                        _close_quietly(context)
                        _close_quietly(browser)

            return self._extract_single_with_retry(context, url)

    def _extract_single_via_http(self, url: str) -> dict[str, Any]:
        response = requests.get(url, headers=REQUEST_HEADERS, timeout=self.options.timeout_ms / 1000)
        response.raise_for_status()
        return parse_project_html(
            response.text,
            url,
            convert_prices_numeric=self.options.convert_prices_numeric,
            convert_sqft_numeric=self.options.convert_sqft_numeric,
        )

    def _extract_single_with_retry(self, context: Any, url: str) -> dict[str, Any]:
        last_error: Exception | None = None
        attempts = self.options.retry_count + 1

        for attempt in range(1, attempts + 1):
            page = context.new_page()
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=self.options.timeout_ms)
                if response is not None and response.status >= 400:
                    raise ValueError(f"Source returned HTTP {response.status} for {url}")
                try:
                    page.wait_for_load_state("networkidle", timeout=5_000)
                except PlaywrightTimeoutError:
                    pass
                page.wait_for_timeout(1_250)
                return parse_project_page(
                    page,
                    url,
                    convert_prices_numeric=self.options.convert_prices_numeric,
                    convert_sqft_numeric=self.options.convert_sqft_numeric,
                )
            except (PlaywrightTimeoutError, PlaywrightError, ValueError) as exc:
                last_error = exc
                if attempt >= attempts or not is_transient_error(str(exc)):
                    break
                maybe_sleep(1.5)
            finally:
                _close_quietly(page)

        if last_error is None:
            raise RuntimeError(f"Failed to extract {url}")
        raise RuntimeError(f"Failed to extract {url}: {describe_exception(last_error)}") from last_error


def _close_quietly(resource: Any | None) -> None:
    if resource is None:
        return

    close = getattr(resource, "close", None)
    if not callable(close):
        return

    try:
        close()
    except Exception:  # noqa: BLE001
        return


@contextmanager
def _playwright_session() -> Any:
    original_policy: Any | None = None
    policy_changed = False

    if sys.platform == "win32":
        proactor_policy = getattr(asyncio, "WindowsProactorEventLoopPolicy", None)
        if proactor_policy is not None:
            original_policy = asyncio.get_event_loop_policy()
            if not isinstance(original_policy, proactor_policy):
                asyncio.set_event_loop_policy(proactor_policy())
                policy_changed = True

    try:
        with sync_playwright() as playwright:
            yield playwright
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Failed to initialize Playwright: {describe_exception(exc)}") from exc
    finally:
        if policy_changed and original_policy is not None:
            asyncio.set_event_loop_policy(original_policy)
