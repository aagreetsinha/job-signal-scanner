from __future__ import annotations

import asyncio

from dotenv import load_dotenv

from collectors.linkedin_collector import collect_linkedin_posts
from collectors.twitter_collector import collect_twitter_posts
from filters.intent_filter import claude_filter_batch, heuristic_filter_batch, pre_filter
from storage.sheets_writer import write_leads_to_sheet

load_dotenv()


def _module_log(message: str) -> None:
    print(f"[Main] {message}")


async def run() -> int:
    _module_log("Starting job signal scan.")
    twitter_task = asyncio.create_task(collect_twitter_posts())
    linkedin_task = asyncio.create_task(collect_linkedin_posts())

    collected_groups = await asyncio.gather(twitter_task, linkedin_task, return_exceptions=True)

    leads = []
    for source_name, result in zip(("twitter", "linkedin"), collected_groups):
        if isinstance(result, Exception):
            _module_log(f"{source_name.capitalize()} collection failed: {result}")
            continue
        leads.extend(result)

    _module_log(f"Collected {len(leads)} raw leads.")
    leads = pre_filter(leads)
    prefiltered_leads = list(leads)

    try:
        leads = await claude_filter_batch(leads)
    except Exception as exc:
        _module_log(f"Claude filtering failed: {exc}")
        leads = heuristic_filter_batch(prefiltered_leads)
        _module_log(f"Recovered with heuristic filtering. Approved={len(leads)}")

    try:
        written = await write_leads_to_sheet(leads)
    except Exception as exc:
        _module_log(f"Google Sheets write failed: {exc}")
        written = 0

    _module_log(f"Scanner completed. Approved={len(leads)} Written={written}")
    return written


if __name__ == "__main__":
    asyncio.run(run())
