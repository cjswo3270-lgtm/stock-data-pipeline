"""미국 보조 데이터 (선택): FMP 무료 티어.

FMP_API_KEY 가 없으면 모든 항목을 'skipped' 로 돌려주므로 파이프라인은 정상 동작한다.
무료 티어는 하루 250콜 제한이 있어 티커당 3콜만 사용한다.
"""

from __future__ import annotations

from typing import Any, Callable

from ..config import FMP_API_TIMEOUT
from ..http_utils import FetchError, get_json as http_get_json
from ..models import EMPTY, OK, SKIPPED, ItemResult
from ..utils import redact_secrets
from .base import CollectContext

SOURCE = "FMP (선택)"
BASE = "https://financialmodelingprep.com/api/v3"

ITEMS_META = {
    "fmp_profile": "FMP 기업 프로필 (선택)",
    "fmp_quote": "FMP 시세 스냅샷 (선택)",
    "fmp_ratios": "FMP TTM 재무비율 (선택)",
}


def collect_us_fmp(
    ctx: CollectContext,
    *,
    fetch_json_fn: Callable[..., Any] | None = None,
) -> list[ItemResult]:
    if not (ctx.fmp_api_key or "").strip():
        return [
            ItemResult(key=k, label=v, source=SOURCE, status=SKIPPED, detail="FMP_API_KEY 미설정 (선택 항목 — 없어도 정상)")
            for k, v in ITEMS_META.items()
        ]

    fetch_json = fetch_json_fn or http_get_json
    timeout = FMP_API_TIMEOUT
    key = ctx.fmp_api_key.strip()
    ticker = ctx.ticker
    items: list[ItemResult] = []

    endpoints = [
        ("fmp_profile", "profile", f"us/fmp_profile.json"),
        ("fmp_quote", "quote", f"us/fmp_quote.json"),
        ("fmp_ratios", "ratios-ttm", f"us/fmp_ratios_ttm.json"),
    ]
    for item_key, endpoint, relpath in endpoints:
        url = f"{BASE}/{endpoint}/{ticker}"
        try:
            data = fetch_json(url, params={"apikey": key}, timeout=timeout)
        except FetchError as exc:
            detail = str(exc)
            if exc.status_code in (401, 403):
                detail = f"HTTP {exc.status_code}: FMP_API_KEY 오류 또는 엔드포인트 권한 없음 (무료 티어 제한)"
            elif exc.status_code == 429:
                detail = "HTTP 429: FMP 무료 티어 일일 250콜 한도 초과"
            items.append(ItemResult(item_key, ITEMS_META[item_key], SOURCE, EMPTY, detail=redact_secrets(detail)))
            continue
        except Exception as exc:
            items.append(
                ItemResult(item_key, ITEMS_META[item_key], SOURCE, EMPTY, detail=redact_secrets(str(exc)))
            )
            continue

        if isinstance(data, list) and data:
            saved = ctx.write_json(relpath, data)
            items.append(
                ItemResult(item_key, ITEMS_META[item_key], SOURCE, OK, records=len(data), files=[ctx.rel(saved)])
            )
        elif isinstance(data, dict) and data and not data.get("Error Message"):
            saved = ctx.write_json(relpath, data)
            items.append(ItemResult(item_key, ITEMS_META[item_key], SOURCE, OK, records=1, files=[ctx.rel(saved)]))
        else:
            detail = "FMP 응답 비어 있음"
            if isinstance(data, dict) and data.get("Error Message"):
                detail = f"FMP 오류: {redact_secrets(str(data.get('Error Message')))}"
            items.append(ItemResult(item_key, ITEMS_META[item_key], SOURCE, EMPTY, detail=detail))

    return items
