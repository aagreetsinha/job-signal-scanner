from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from config import (
    AGENCY_BUCKET_KEYWORDS,
    B2B_BUCKET_KEYWORDS,
    B2C_BUCKET_KEYWORDS,
    CONTRACT_BUCKET_KEYWORDS,
    LEGACY_SHEET_COLUMNS,
    SHEET_COLUMNS,
)

load_dotenv()

META_WORKSHEET_TITLE = "_scanner_meta"
META_COLUMNS = ["post_id", "post_url", "opportunity_key"]


def _module_log(message: str) -> None:
    print(f"[SheetsWriter] {message}")


def _truncate_post_text(text: str | None, limit: int = 500) -> str:
    normalized = (text or "").strip()
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 3].rstrip() + "..."


def _load_service_account_config() -> dict[str, Any] | None:
    json_payload = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if json_payload:
        json_path = Path(json_payload).expanduser()
        if json_path.exists():
            json_payload = json_path.read_text(encoding="utf-8")
        try:
            payload = json.loads(json_payload)
        except json.JSONDecodeError as exc:
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON.") from exc
        private_key = payload.get("private_key")
        if isinstance(private_key, str):
            payload["private_key"] = private_key.replace("\\n", "\n")
        return payload
    return None


def _build_dedupe_keys(lead: dict[str, Any]) -> set[str]:
    keys = set()
    post_id = str(lead.get("post_id", "") or "").strip()
    post_url = str(lead.get("post_url", "") or "").strip()
    opportunity_key = _build_opportunity_key(lead)
    if post_id:
        keys.add(post_id)
    if post_url:
        keys.add(post_url)
    if opportunity_key:
        keys.add(opportunity_key)
    return keys


def _row_values_from_lead(lead: dict[str, Any]) -> dict[str, Any]:
    primary_bucket = _classify_primary_bucket(lead).upper()
    engagement_type = _classify_engagement_type(lead).upper()
    work_mode = _classify_work_mode(lead).upper()
    geo_priority = _classify_geo_priority(lead).upper()
    return {
        "Date Found": lead.get("date_found", ""),
        "Source": lead.get("source", ""),
        "Company Name": lead.get("company_name", ""),
        "Role Title": lead.get("role_title", ""),
        "Poster Name": lead.get("poster_name", ""),
        "Poster Type": lead.get("poster_type", ""),
        "Poster Profile URL": lead.get("poster_profile_url", ""),
        "Post URL": lead.get("post_url", ""),
        "Confidence Score": lead.get("confidence_score", ""),
        "Urgency": lead.get("urgency", ""),
        "Post Text (500 char truncated)": _truncate_post_text(str(lead.get("post_text", "") or "")),
        "Primary Bucket": primary_bucket,
        "Engagement Type": engagement_type,
        "Work Mode": work_mode,
        "Geo Priority": geo_priority,
        "Status": lead.get("status", "new"),
        "Post Created At": lead.get("post_created_at", ""),
        "Match Reason": lead.get("match_reason", ""),
    }


def _build_haystack(lead: dict[str, Any]) -> str:
    return " ".join(
        str(lead.get(field, "") or "")
        for field in ("post_text", "role_title", "company_name", "work_mode", "engagement_type")
    ).lower()


def _classify_primary_bucket(lead: dict[str, Any]) -> str:
    haystack = _build_haystack(lead)
    if any(term in haystack for term in AGENCY_BUCKET_KEYWORDS):
        return "agency"
    if any(term in haystack for term in B2B_BUCKET_KEYWORDS):
        return "b2b"
    if any(term in haystack for term in B2C_BUCKET_KEYWORDS):
        return "b2c"
    return "other"


def _classify_engagement_type(lead: dict[str, Any]) -> str:
    haystack = _build_haystack(lead)
    if "freelance" in haystack or "fractional" in haystack:
        return "freelance"
    if any(term in haystack for term in CONTRACT_BUCKET_KEYWORDS):
        return "contract"
    if any(term in haystack for term in ("full time", "full-time", "permanent")):
        return "full_time"
    return "unknown"


def _classify_work_mode(lead: dict[str, Any]) -> str:
    haystack = _build_haystack(lead)
    if any(term in haystack for term in ("hybrid",)):
        return "hybrid"
    if any(term in haystack for term in ("remote", "work from home", "wfh")):
        return "remote"
    if any(term in haystack for term in ("onsite", "on-site", "in office", "in-office")):
        return "onsite"
    return "unknown"


def _classify_geo_priority(lead: dict[str, Any]) -> str:
    haystack = _build_haystack(lead)
    if any(term in haystack for term in ("india", "bangalore", "bengaluru", "blr")):
        return "india_first"
    if "remote" in haystack:
        return "global_remote"
    return "other"


def _normalize_fingerprint_part(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _build_opportunity_key(lead: dict[str, Any]) -> str:
    company = _normalize_fingerprint_part(lead.get("company_name"))
    role = _normalize_fingerprint_part(lead.get("role_title"))
    if not company or not role:
        return ""
    work_mode = _classify_work_mode(lead)
    engagement_type = _classify_engagement_type(lead)
    digest = hashlib.sha256(
        f"{company}|{role}|{work_mode}|{engagement_type}".encode("utf-8")
    ).hexdigest()[:24]
    return f"opp:{digest}"


def _open_spreadsheet_sync():
    import gspread

    service_account_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE")
    service_account_json = _load_service_account_config()
    if service_account_json:
        client = gspread.service_account_from_dict(service_account_json)
    elif service_account_file:
        client = gspread.service_account(filename=service_account_file)
    else:
        raise RuntimeError(
            "Set GOOGLE_SERVICE_ACCOUNT_FILE or GOOGLE_SERVICE_ACCOUNT_JSON before writing to Google Sheets."
        )

    sheet_id = os.getenv("GOOGLE_SHEET_ID")
    sheet_name = os.getenv("GOOGLE_SHEET_NAME")

    if sheet_id:
        return client.open_by_key(sheet_id)
    elif sheet_name:
        return client.open(sheet_name)
    else:
        raise RuntimeError("Set GOOGLE_SHEET_ID or GOOGLE_SHEET_NAME before writing to Google Sheets.")


def _build_records(header: list[str], body: list[list[str]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for row in body:
        padded = row + [""] * max(len(header) - len(row), 0)
        records.append(dict(zip(header, padded)))
    return records


def _open_or_create_worksheet_sync(
    spreadsheet: Any,
    worksheet_name: str,
    columns: list[str],
    *,
    required_columns: list[str] | None = None,
    allow_header_migration: bool = False,
):
    import gspread

    try:
        worksheet = spreadsheet.worksheet(worksheet_name)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title=worksheet_name, rows=1000, cols=len(columns))

    values = worksheet.get_all_values()
    if not values:
        worksheet.append_row(columns, value_input_option="USER_ENTERED")
        return worksheet, columns, []

    header = [str(value or "").strip() for value in values[0]]
    body = values[1:]
    if allow_header_migration and header != columns:
        worksheet.resize(rows=max(len(values), 1), cols=len(columns))
        end_column = _sheet_column_letter(len(columns))
        worksheet.update(f"A1:{end_column}1", [columns])
        header = columns
    elif required_columns:
        missing = [column for column in required_columns if column not in header]
        if missing:
            raise RuntimeError(
                f"Worksheet `{worksheet_name}` is missing required columns: {', '.join(missing)}"
            )
    return worksheet, header, _build_records(header, body)


def _sheet_column_letter(index: int) -> str:
    result = ""
    current = index
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        result = chr(ord("A") + remainder) + result
    return result


def _prepare_sheet_sync() -> tuple[Any, list[str], list[dict[str, Any]], Any, list[str], list[dict[str, Any]]]:
    spreadsheet = _open_spreadsheet_sync()
    worksheet_name = os.getenv("GOOGLE_WORKSHEET_NAME", "Sheet1")
    required_main_columns = list(dict.fromkeys(LEGACY_SHEET_COLUMNS))
    worksheet, header, records = _open_or_create_worksheet_sync(
        spreadsheet,
        worksheet_name,
        SHEET_COLUMNS,
        required_columns=required_main_columns,
    )
    meta_worksheet, meta_header, meta_records = _open_or_create_worksheet_sync(
        spreadsheet,
        META_WORKSHEET_TITLE,
        META_COLUMNS,
        required_columns=META_COLUMNS,
        allow_header_migration=True,
    )
    return worksheet, header, records, meta_worksheet, meta_header, meta_records


def _existing_dedupe_keys(records: list[dict[str, Any]], meta_records: list[dict[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for record in records:
        post_url = str(record.get("Post URL", "") or "").strip()
        if post_url:
            keys.add(post_url)
        legacy_lead = {
            "company_name": record.get("Company Name", ""),
            "role_title": record.get("Role Title", ""),
            "post_text": record.get("Post Text (500 char truncated)", ""),
            "work_mode": record.get("Work Mode", ""),
            "engagement_type": record.get("Engagement Type", ""),
        }
        opportunity_key = _build_opportunity_key(legacy_lead)
        if opportunity_key:
            keys.add(opportunity_key)
    for record in meta_records:
        for column in META_COLUMNS:
            value = str(record.get(column, "") or "").strip()
            if value:
                keys.add(value)
    return keys


def _append_rows_sync(worksheet: Any, rows: list[list[Any]]) -> None:
    if rows:
        worksheet.append_rows(rows, value_input_option="USER_ENTERED")


def _ordered_row(header: list[str], lead: dict[str, Any]) -> list[Any]:
    values = _row_values_from_lead(lead)
    return [values.get(column, "") for column in header]


def _ordered_meta_row(header: list[str], lead: dict[str, Any]) -> list[str]:
    values = {
        "post_id": str(lead.get("post_id", "") or "").strip(),
        "post_url": str(lead.get("post_url", "") or "").strip(),
        "opportunity_key": _build_opportunity_key(lead),
    }
    return [values.get(column, "") for column in header]


async def write_leads_to_sheet(leads: list[dict[str, Any]]) -> int:
    if not leads:
        _module_log("No leads supplied for sheet write.")
        return 0

    try:
        (
            worksheet,
            header,
            records,
            meta_worksheet,
            meta_header,
            meta_records,
        ) = await asyncio.to_thread(_prepare_sheet_sync)
    except Exception as exc:
        _module_log(f"Could not prepare Google Sheets client: {exc}")
        return 0

    existing_keys = _existing_dedupe_keys(records, meta_records)

    new_rows: list[list[Any]] = []
    meta_rows: list[list[str]] = []
    appended = 0
    for lead in leads:
        dedupe_keys = _build_dedupe_keys(lead)
        if dedupe_keys and dedupe_keys.intersection(existing_keys):
            continue
        row = _ordered_row(header, lead)
        new_rows.append(row)
        meta_rows.append(_ordered_meta_row(meta_header, lead))
        existing_keys.update(dedupe_keys)
        appended += 1

    await asyncio.to_thread(_append_rows_sync, worksheet, new_rows)
    await asyncio.to_thread(_append_rows_sync, meta_worksheet, meta_rows)
    _module_log(f"Appended {appended} new rows to Google Sheets.")
    return appended
