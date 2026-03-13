from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def _log(message: str) -> None:
    print(f"[SessionBootstrap] {message}")


def _resolve_path(value: str) -> Path:
    return Path(value).expanduser().resolve()


def _default_arc_executable() -> Path:
    return Path("/Applications/Arc.app/Contents/MacOS/Arc")


def _default_arc_user_data_dir() -> Path:
    return Path("~/Library/Application Support/Arc").expanduser().resolve()


async def _wait_for_enter(prompt: str) -> None:
    await asyncio.to_thread(input, prompt)


async def _open_context(playwright: Any, browser_name: str, arc_executable: Path, arc_user_data_dir: Path):
    if browser_name == "arc":
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=str(arc_user_data_dir),
            executable_path=str(arc_executable),
            headless=False,
        )
        page = context.pages[0] if context.pages else await context.new_page()
        return context, page, True

    browser = await playwright.chromium.launch(headless=False)
    context = await browser.new_context()
    page = await context.new_page()
    return context, page, False


async def _close_context(context: Any, launched_persistent: bool) -> None:
    await context.close()
    if launched_persistent:
        await asyncio.sleep(1)


async def _capture_linkedin(
    playwright: Any,
    browser_name: str,
    arc_executable: Path,
    arc_user_data_dir: Path,
    output_path: Path,
) -> None:
    context, page, launched_persistent = await _open_context(
        playwright,
        browser_name,
        arc_executable,
        arc_user_data_dir,
    )

    try:
        _log("Opening LinkedIn login flow.")
        await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
        _log("Use the opened browser window to confirm the LinkedIn session.")
        await _wait_for_enter("After LinkedIn looks logged in, press Enter here to save the session...")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        await context.storage_state(path=str(output_path))
        _log(f"Saved LinkedIn storage state to {output_path}")
    finally:
        await _close_context(context, launched_persistent)


async def _capture_twitter(
    playwright: Any,
    browser_name: str,
    arc_executable: Path,
    arc_user_data_dir: Path,
    twitter_path: Path,
    twikit_path: Path,
) -> None:
    context, page, launched_persistent = await _open_context(
        playwright,
        browser_name,
        arc_executable,
        arc_user_data_dir,
    )

    try:
        _log("Opening X/Twitter login flow.")
        await page.goto("https://x.com/i/flow/login", wait_until="domcontentloaded")
        _log("Use the opened browser window to confirm the X/Twitter session.")
        await _wait_for_enter("After X/Twitter looks logged in, press Enter here to save cookies...")

        cookies = await context.cookies()
        twitter_path.parent.mkdir(parents=True, exist_ok=True)
        twitter_path.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
        _log(f"Saved Twitter cookies to {twitter_path}")

        if twikit_path != twitter_path:
            twikit_path.parent.mkdir(parents=True, exist_ok=True)
            twikit_path.write_text(json.dumps(cookies, indent=2), encoding="utf-8")
            _log(f"Saved twikit fallback cookies to {twikit_path}")
    finally:
        await _close_context(context, launched_persistent)


async def _main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Capture LinkedIn and X/Twitter authenticated sessions for the job signal scanner."
    )
    parser.add_argument(
        "--target",
        choices=("all", "linkedin", "twitter"),
        default="all",
        help="Which session(s) to capture.",
    )
    parser.add_argument(
        "--browser",
        choices=("chromium", "arc"),
        default="chromium",
        help="Browser to use for capture. Arc reuses your existing Arc profile.",
    )
    args = parser.parse_args()

    linkedin_path = _resolve_path(
        os.getenv("LINKEDIN_STORAGE_STATE_FILE", "cookies/linkedin_state.json")
    )
    twitter_path = _resolve_path(
        os.getenv("TWITTER_COOKIES_FILE", "cookies/twitter_cookies.json")
    )
    twikit_path = _resolve_path(
        os.getenv("TWIKIT_COOKIES_FILE", "cookies/twikit_cookies.json")
    )
    arc_executable = _resolve_path(
        os.getenv("ARC_EXECUTABLE_PATH", str(_default_arc_executable()))
    )
    arc_user_data_dir = _resolve_path(
        os.getenv("ARC_USER_DATA_DIR", str(_default_arc_user_data_dir()))
    )

    if args.browser == "arc":
        if not arc_executable.exists():
            raise SystemExit(f"Arc executable not found at {arc_executable}")
        if not arc_user_data_dir.exists():
            raise SystemExit(f"Arc user data dir not found at {arc_user_data_dir}")
        _log(f"Using Arc executable at {arc_executable}")
        _log(f"Using Arc user data dir at {arc_user_data_dir}")

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise SystemExit(
            "Playwright is not installed. Run `pip install -r requirements.txt --break-system-packages` "
            "and `playwright install chromium` first."
        ) from exc

    async with async_playwright() as playwright:
        if args.target in ("all", "linkedin"):
            await _capture_linkedin(
                playwright,
                args.browser,
                arc_executable,
                arc_user_data_dir,
                linkedin_path,
            )
        if args.target in ("all", "twitter"):
            await _capture_twitter(
                playwright,
                args.browser,
                arc_executable,
                arc_user_data_dir,
                twitter_path,
                twikit_path,
            )

    _log("Session bootstrap complete.")


if __name__ == "__main__":
    asyncio.run(_main())
