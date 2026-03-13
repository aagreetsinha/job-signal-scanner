from __future__ import annotations

import asyncio
import hashlib
import os
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from dotenv import load_dotenv

from config import (
    DEFAULT_MAX_RESULTS_PER_QUERY,
    HUMAN_DELAY_MAX_SECONDS,
    HUMAN_DELAY_MIN_SECONDS,
    LINKEDIN_SEARCH_QUERIES,
    MIN_EXPECTED_LINKEDIN_RESULTS,
    TARGET_ROLE_KEYWORDS,
)

load_dotenv()


def _module_log(message: str) -> None:
    print(f"[LinkedInCollector] {message}")


async def _human_delay() -> None:
    await asyncio.sleep(random.uniform(HUMAN_DELAY_MIN_SECONDS, HUMAN_DELAY_MAX_SECONDS))


def _normalize_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _infer_urgency(text: str) -> str:
    lowered = text.lower()
    if any(term in lowered for term in ("urgent", "asap", "immediately", "actively hiring")):
        return "high"
    if any(term in lowered for term in ("hiring", "looking for", "opening", "role")):
        return "medium"
    return "low"


def _infer_company_name(text: str) -> str | None:
    match = re.search(r"\b(?:at|join|for)\s+([A-Z][A-Za-z0-9&.\- ]{1,40})", text)
    return match.group(1).strip(" .,-") if match else None


def _infer_role_title(text: str) -> str | None:
    lowered = text.lower()
    for keyword in sorted(TARGET_ROLE_KEYWORDS, key=len, reverse=True):
        if keyword in lowered:
            return keyword.title()
    return None


def _stable_post_id(link: str | None, text: str) -> str:
    if link:
        return link
    digest = hashlib.sha256(f"linkedin:{text}".encode("utf-8")).hexdigest()[:20]
    return f"linkedin:{digest}"


async def _page_requires_login(page: Any) -> bool:
    current_url = page.url.lower()
    if any(marker in current_url for marker in ("/login", "/checkpoint", "/authwall", "/uas/login")):
        return True

    body_text = _normalize_text(await page.locator("body").inner_text())
    lowered = body_text.lower()
    return any(
        marker in lowered
        for marker in (
            "sign in",
            "join linkedin",
            "forgot password",
            "let's do a quick security check",
            "verify it's you",
        )
    )


async def _ensure_authenticated(page: Any) -> None:
    await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(3000)
    if await _page_requires_login(page):
        raise RuntimeError("LinkedIn session is not authenticated. Refresh cookies/linkedin_state.json.")


async def _extract_post_created_at(card: Any) -> str | None:
    time_locator = card.locator("time").first
    if await time_locator.count():
        datetime_attr = await time_locator.get_attribute("datetime")
        if datetime_attr:
            return datetime_attr.strip()
        text = _normalize_text(await time_locator.inner_text())
        if text:
            return text
    return None


async def _extract_cards(page: Any, max_results: int) -> list[dict[str, Any]]:
    cards = page.locator("main article, div.feed-shared-update-v2, div.occludable-update")
    count = min(await cards.count(), max_results)
    results: list[dict[str, Any]] = []

    for index in range(count):
        card = cards.nth(index)
        text = _normalize_text(await card.inner_text())
        if not text:
            continue

        link = None
        for selector in ('a[href*="/posts/"]', 'a[href*="/feed/update/"]', 'a[href*="/jobs/view/"]'):
            locator = card.locator(selector).first
            if await locator.count():
                href = await locator.get_attribute("href")
                if href:
                    link = href if href.startswith("http") else f"https://www.linkedin.com{href}"
                    break

        profile_link = None
        profile_locator = card.locator('a[href*="/in/"], a[href*="/company/"]').first
        if await profile_locator.count():
            href = await profile_locator.get_attribute("href")
            if href:
                profile_link = href if href.startswith("http") else f"https://www.linkedin.com{href}"

        poster_name = None
        for selector in ('a[href*="/in/"] span[aria-hidden="true"]', 'a[href*="/company/"] span[aria-hidden="true"]'):
            name_locator = card.locator(selector).first
            if await name_locator.count():
                poster_name = _normalize_text(await name_locator.inner_text())
                if poster_name:
                    break

        poster_type = "unknown"
        lowered_text = text.lower()
        if any(term in lowered_text for term in ("founder", "co-founder", "ceo")):
            poster_type = "founder"
        elif any(term in lowered_text for term in ("hiring manager", "head of design", "design lead")):
            poster_type = "hiring_manager"
        elif any(term in lowered_text for term in ("recruiter", "talent", "hr")):
            poster_type = "recruiter"

        results.append(
            {
                "post_id": _stable_post_id(link, text),
                "date_found": datetime.now(timezone.utc).isoformat(),
                "post_created_at": await _extract_post_created_at(card),
                "source": "linkedin",
                "company_name": _infer_company_name(text),
                "role_title": _infer_role_title(text),
                "poster_name": poster_name,
                "poster_type": poster_type,
                "poster_profile_url": profile_link,
                "post_url": link,
                "confidence_score": 0.0,
                "urgency": _infer_urgency(text),
                "post_text": text,
                "match_reason": "",
                "opportunity_key": "",
                "status": "new",
            }
        )
    return results


async def _wait_for_search_state(page: Any) -> None:
    articles = page.locator("main article, div.feed-shared-update-v2, div.occludable-update")
    empty_state = page.locator("text=No results found")
    await page.wait_for_timeout(4000)
    if await articles.count():
        return
    if await empty_state.count():
        return
    if await _page_requires_login(page):
        raise RuntimeError("LinkedIn search redirected away from authenticated content.")
    raise RuntimeError("LinkedIn search page did not render expected result containers.")


async def collect_linkedin_posts(max_results_per_query: int | None = None) -> list[dict[str, Any]]:
    max_results = max_results_per_query or int(
        os.getenv("MAX_RESULTS_PER_QUERY", DEFAULT_MAX_RESULTS_PER_QUERY)
    )
    state_file = os.getenv("LINKEDIN_STORAGE_STATE_FILE", "cookies/linkedin_state.json")

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        _module_log("Playwright is not installed; skipping LinkedIn collection.")
        return []

    if not Path(state_file).exists():
        _module_log(f"Storage state file `{state_file}` not found; skipping LinkedIn collection.")
        return []

    headless = os.getenv("HEADLESS_BROWSER", "true").lower() != "false"
    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    _module_log(f"Starting LinkedIn collection with storage state `{state_file}`.")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context(storage_state=state_file)
        page = await context.new_page()

        try:
            await _ensure_authenticated(page)
            for query in LINKEDIN_SEARCH_QUERIES:
                search_url = (
                    "https://www.linkedin.com/search/results/content/"
                    "?datePosted=%22past-month%22"
                    "&sortBy=%22date_posted%22"
                    f"&keywords={quote_plus(query)}"
                    "&origin=GLOBAL_SEARCH_HEADER"
                )
                _module_log(f"Searching LinkedIn: {query}")
                try:
                    await page.goto(search_url, wait_until="domcontentloaded", timeout=60000)
                    await _wait_for_search_state(page)
                    cards = await _extract_cards(page, max_results)
                    for card in cards:
                        if card["post_id"] in seen_ids:
                            continue
                        seen_ids.add(card["post_id"])
                        results.append(card)
                except Exception as exc:
                    _module_log(f"LinkedIn query failed for `{query}`: {exc}")
                await _human_delay()
        finally:
            await context.close()
            await browser.close()

    if len(results) < MIN_EXPECTED_LINKEDIN_RESULTS:
        raise RuntimeError(
            "LinkedIn collection completed with fewer results than expected. "
            "Check auth state, selectors, or source freshness."
        )

    _module_log(f"Collected {len(results)} LinkedIn posts.")
    return results
