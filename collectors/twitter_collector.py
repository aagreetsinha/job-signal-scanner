from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from config import (
    DEFAULT_MAX_RESULTS_PER_QUERY,
    HUMAN_DELAY_MAX_SECONDS,
    HUMAN_DELAY_MIN_SECONDS,
    TWITTER_FALLBACK_QUERIES,
    TARGET_ROLE_KEYWORDS,
    TWITTER_SEARCH_QUERIES,
)

load_dotenv()


def _module_log(message: str) -> None:
    print(f"[TwitterCollector] {message}")


async def _human_delay() -> None:
    await asyncio.sleep(random.uniform(HUMAN_DELAY_MIN_SECONDS, HUMAN_DELAY_MAX_SECONDS))


def _safe_getattr(obj: Any, *names: str) -> Any:
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return None


def _normalize_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _infer_role_title(text: str) -> str | None:
    lowered = text.lower()
    for keyword in sorted(TARGET_ROLE_KEYWORDS, key=len, reverse=True):
        if keyword in lowered:
            return keyword.title()
    return None


def _infer_company_name(text: str) -> str | None:
    patterns = [
        r"\b(?:at|join|joining|for)\s+([A-Z][A-Za-z0-9&.\- ]{1,40})",
        r"\b([A-Z][A-Za-z0-9&.\- ]{1,40})\s+is hiring\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1).strip(" .,-")
    return None


def _infer_poster_type(text: str, bio: str = "") -> str:
    lowered = f"{text} {bio}".lower()
    if any(term in lowered for term in ("founder", "co-founder", "ceo")):
        return "founder"
    if any(term in lowered for term in ("hiring manager", "head of design", "design lead", "lead designer")):
        return "hiring_manager"
    if any(term in lowered for term in ("recruiter", "talent", "sourcer")):
        return "recruiter"
    if any(term in lowered for term in ("human resources", "people ops", "hr")):
        return "hr"
    return "unknown"


def _infer_urgency(text: str) -> str:
    lowered = text.lower()
    if any(term in lowered for term in ("urgent", "asap", "immediately", "actively hiring")):
        return "high"
    if any(term in lowered for term in ("hiring", "looking for", "opening", "role")):
        return "medium"
    return "low"


def _stable_post_id(source_client: str, tweet_id: str, post_url: str | None, post_text: str) -> str:
    if tweet_id:
        return tweet_id
    if post_url:
        return post_url
    digest = hashlib.sha256(f"{source_client}:{post_text}".encode("utf-8")).hexdigest()[:20]
    return f"{source_client}:{digest}"


def _tweet_url(username: str | None, tweet_id: str | None) -> str | None:
    if username and tweet_id:
        return f"https://x.com/{username}/status/{tweet_id}"
    return None


def _isoformat_or_none(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def _normalize_tweet(tweet: Any, source_client: str) -> dict[str, Any]:
    found_at = datetime.now(timezone.utc).isoformat()
    user = _safe_getattr(tweet, "user", "author") or {}
    user_username = _safe_getattr(user, "username", "screen_name")
    user_name = _safe_getattr(user, "name")
    user_description = _safe_getattr(user, "description")
    if isinstance(user, dict):
        user_username = user_username or user.get("username")
        user_name = user_name or user.get("name")
        user_description = user_description or user.get("description")

    username = _normalize_text(user_username)
    full_name = _normalize_text(user_name)
    user_bio = _normalize_text(user_description)

    tweet_id = str(
        _safe_getattr(tweet, "id", "id_str")
        or getattr(tweet, "rest_id", None)
        or ""
    ).strip()
    post_text = _normalize_text(
        _safe_getattr(tweet, "rawContent", "full_text", "text")
        or getattr(tweet, "note_text", None)
    )
    post_url = _safe_getattr(tweet, "url") or _tweet_url(username or None, tweet_id or None)

    created_at = _safe_getattr(tweet, "created_at", "date")
    post_created_at = _isoformat_or_none(created_at)

    normalized = {
        "post_id": _stable_post_id(source_client, tweet_id, post_url, post_text),
        "date_found": found_at,
        "post_created_at": post_created_at,
        "source": "twitter",
        "company_name": _infer_company_name(post_text),
        "role_title": _infer_role_title(post_text),
        "poster_name": full_name or username or "Unknown",
        "poster_type": _infer_poster_type(post_text, user_bio),
        "poster_profile_url": f"https://x.com/{username}" if username else None,
        "post_url": post_url,
        "confidence_score": 0.0,
        "urgency": _infer_urgency(post_text),
        "post_text": post_text,
        "match_reason": "",
        "opportunity_key": "",
        "status": "new",
    }
    return normalized


async def _configure_twscrape_pool(pool: Any) -> None:
    cookie_file = os.getenv("TWITTER_COOKIES_FILE", "cookies/twitter_cookies.json")
    cookie_json = os.getenv("TWITTER_COOKIES_JSON")

    cookie_payload: Any = None
    if cookie_json:
        try:
            cookie_payload = json.loads(cookie_json)
        except json.JSONDecodeError:
            _module_log("Could not parse TWITTER_COOKIES_JSON; continuing with existing twscrape pool config.")
    elif Path(cookie_file).exists():
        try:
            cookie_payload = json.loads(Path(cookie_file).read_text())
        except json.JSONDecodeError:
            _module_log(f"Cookie file {cookie_file} is not valid JSON; continuing with existing twscrape pool config.")

    if cookie_payload is None:
        return

    for method_name in ("import_cookies", "load_cookies", "add_cookies", "add_account_from_cookies"):
        method = getattr(pool, method_name, None)
        if method is None:
            continue
        for args in ((cookie_payload,), (cookie_file,), ("default", cookie_payload), ("default", cookie_file)):
            try:
                result = method(*args)
                if asyncio.iscoroutine(result):
                    await result
                _module_log(f"Configured twscrape pool with `{method_name}`.")
                return
            except Exception:
                continue


async def _collect_with_twscrape(max_results_per_query: int) -> list[dict[str, Any]]:
    try:
        from twscrape import API  # type: ignore
    except ImportError as exc:
        raise RuntimeError("twscrape is not installed") from exc

    pool = None
    api: Any
    db_file = os.getenv("TWITTER_ACCOUNTS_DB", "cookies/twscrape_accounts.db")

    accounts_pool_cls = None
    try:
        from twscrape import AccountsPool  # type: ignore

        accounts_pool_cls = AccountsPool
    except ImportError:
        accounts_pool_cls = None

    if accounts_pool_cls is not None:
        try:
            pool = accounts_pool_cls(db_file=db_file)
        except TypeError:
            pool = accounts_pool_cls()
        await _configure_twscrape_pool(pool)
        if hasattr(pool, "accounts_info"):
            try:
                info = pool.accounts_info()
                accounts_info = await info if asyncio.iscoroutine(info) else info
                if not accounts_info:
                    raise RuntimeError("No twscrape accounts configured in accounts pool.")
            except RuntimeError:
                raise
            except Exception:
                pass
        api = API(pool)
    else:
        api = API()

    search = getattr(api, "search", None)
    if search is None:
        raise RuntimeError("Installed twscrape package does not expose API.search().")

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for query in TWITTER_SEARCH_QUERIES:
        _module_log(f"Searching via twscrape: {query}")
        try:
            count = 0
            async for tweet in search(query, limit=max_results_per_query):
                normalized = _normalize_tweet(tweet, "twscrape")
                if normalized["post_id"] in seen_ids:
                    continue
                seen_ids.add(normalized["post_id"])
                results.append(normalized)
                count += 1
                if count >= max_results_per_query:
                    break
        except Exception as exc:
            _module_log(f"twscrape query failed for `{query}`: {exc}")
        await _human_delay()

    return results


async def _load_twikit_cookies(client: Any, cookie_file: str) -> bool:
    if not Path(cookie_file).exists():
        return False

    try:
        raw_payload = json.loads(Path(cookie_file).read_text())
    except json.JSONDecodeError as exc:
        _module_log(f"Could not parse twikit cookie file `{cookie_file}`: {exc}")
        return False

    cookie_payload = raw_payload
    if isinstance(raw_payload, list):
        cookie_payload = {
            str(item.get("name", "") or "").strip(): item.get("value", "")
            for item in raw_payload
            if isinstance(item, dict) and item.get("name")
        }
    if not isinstance(cookie_payload, dict) or not cookie_payload:
        _module_log(f"Twikit cookie file `{cookie_file}` does not contain a usable cookie payload.")
        return False

    for method_name in ("load_cookies", "set_cookies"):
        method = getattr(client, method_name, None)
        if method is None:
            continue
        try:
            if method_name == "load_cookies" and isinstance(raw_payload, dict):
                result = method(cookie_file)
            else:
                result = method(cookie_payload)
            if asyncio.iscoroutine(result):
                await result
            _module_log(f"Loaded twikit cookies from {cookie_file}.")
            return True
        except Exception as exc:
            _module_log(f"Could not load twikit cookies with `{method_name}`: {exc}")
    return False


async def _login_twikit(client: Any) -> None:
    credentials = {
        "auth_info_1": os.getenv("TWITTER_USERNAME"),
        "auth_info_2": os.getenv("TWITTER_EMAIL"),
        "password": os.getenv("TWITTER_PASSWORD"),
    }
    if not credentials["auth_info_1"] or not credentials["password"]:
        raise RuntimeError("TWIKIT fallback requires cookie file or TWITTER_USERNAME/TWITTER_PASSWORD.")

    login = getattr(client, "login", None)
    if login is None:
        raise RuntimeError("Installed twikit package does not expose Client.login().")

    result = login(**credentials)
    if asyncio.iscoroutine(result):
        await result


async def _collect_with_twikit(max_results_per_query: int) -> list[dict[str, Any]]:
    try:
        from twikit import Client  # type: ignore
    except ImportError as exc:
        raise RuntimeError("twikit is not installed") from exc

    try:
        client = Client(language="en-US")
    except TypeError:
        client = Client("en-US")
    cookie_file = os.getenv("TWIKIT_COOKIES_FILE", "cookies/twikit_cookies.json")
    cookies_loaded = await _load_twikit_cookies(client, cookie_file)
    if not cookies_loaded:
        await _login_twikit(client)

    search_tweet = getattr(client, "search_tweet", None) or getattr(client, "search_tweets", None)
    if search_tweet is None:
        raise RuntimeError("Installed twikit package does not expose search_tweet/search_tweets.")

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for query in TWITTER_FALLBACK_QUERIES:
        _module_log(f"Searching via twikit fallback: {query}")
        try:
            response = search_tweet(query, "Latest", count=max_results_per_query)
            tweets = await response if asyncio.iscoroutine(response) else response
            for tweet in list(tweets)[:max_results_per_query]:
                normalized = _normalize_tweet(tweet, "twikit")
                if normalized["post_id"] in seen_ids:
                    continue
                seen_ids.add(normalized["post_id"])
                results.append(normalized)
        except Exception as exc:
            _module_log(f"twikit query failed for `{query}`: {exc}")
        await _human_delay()

    return results


async def collect_twitter_posts(max_results_per_query: int | None = None) -> list[dict[str, Any]]:
    max_results = max_results_per_query or int(
        os.getenv("MAX_RESULTS_PER_QUERY", DEFAULT_MAX_RESULTS_PER_QUERY)
    )
    _module_log(f"Starting Twitter collection with max_results_per_query={max_results}.")

    should_try_twscrape = os.getenv("USE_TWSCRAPE", "auto").lower()
    if should_try_twscrape in ("1", "true", "yes", "auto"):
        try:
            results = await _collect_with_twscrape(max_results)
            _module_log(f"Collected {len(results)} Twitter posts via twscrape.")
            if not results:
                _module_log("Twitter source returned zero posts via twscrape. Verify cookies/accounts if this persists.")
            return results
        except Exception as exc:
            _module_log(f"Primary twscrape collector failed: {exc}")
    else:
        _module_log("Skipping twscrape because USE_TWSCRAPE disables it.")

    try:
        results = await _collect_with_twikit(max_results)
        _module_log(f"Collected {len(results)} Twitter posts via twikit fallback.")
        if not results:
            _module_log("Twitter source returned zero posts via twikit fallback.")
        return results
    except Exception as exc:
        _module_log(f"Fallback twikit collector failed: {exc}")
        return []


async def _main() -> None:
    posts = await collect_twitter_posts()
    _module_log(f"Finished with {len(posts)} normalized posts.")
    for post in posts[:5]:
        print(json.dumps(post, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(_main())
