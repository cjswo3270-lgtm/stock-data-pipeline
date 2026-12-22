"""한국 수출입 (선택): 공공데이터포털 관세청 HS 품목별 수출입실적 API.

- TRADE_API_KEY 가 없거나 HS 코드 매핑이 없으면 'skipped' (선택 항목).
- 타임아웃(15초)·오류는 예외를 삼키고 'empty' 로 기록해 전체 배치를 죽이지 않는다.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, Callable
from urllib.parse import unquote

from ..config import HS_CODES_PATH, TRADE_API_TIMEOUT
from ..http_utils import FetchError, get_json as http_get_json
from ..models import EMPTY, OK, SKIPPED, ItemResult
from ..utils import redact_secrets
from .base import CollectContext
from .kr_dart import write_rows_csv

SOURCE = "관세청 공공데이터포털"
TRADE_URL = "https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"


def load_hs_codes(path=None) -> dict[str, dict[str, str]]:
    import json as _json
    from pathlib import Path

    p = Path(path) if path else HS_CODES_PATH
    try:
        data = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, dict[str, str]] = {}
    for k, v in (data or {}).items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and v.get("hs"):
            out[str(k)] = {"hs": str(v["hs"]), "label": str(v.get("label", ""))}
        elif isinstance(v, str):
            out[str(k)] = {"hs": v, "label": ""}
    return out


def parse_trade_response(data: Any) -> list[dict[str, Any]]:
    """관세청 JSON 응답에서 item 목록을 꺼낸다."""
    if not isinstance(data, dict):
        return []
    body = None
    if "response" in data and isinstance(data["response"], dict):
        resp = data["response"]
        header = resp.get("header") or {}
        code = str(header.get("resultCode", ""))
        if code and code not in ("00", "0"):
            return []
        body = resp.get("body")
    elif "Itemtrade" in data:
        body = data["Itemtrade"]
    elif "body" in data:
        body = data["body"]
    if not isinstance(body, dict):
        return []
    items = body.get("items")
    if isinstance(items, dict):
        item = items.get("item")
        if isinstance(item, list):
            return [x for x in item if isinstance(x, dict)]
        if isinstance(item, dict):
            return [item]
    if isinstance(items, list):
        return [x for x in items if isinstance(x, dict)]
    return []


def collect_kr_trade(
    ctx: CollectContext,
    *,
    fetch_json_fn: Callable[..., Any] | None = None,
    hs_codes: dict[str, dict[str, str]] | None = None,
    timeout: int = TRADE_API_TIMEOUT,
) -> list[ItemResult]:
    key = (ctx.trade_api_key or "").strip()
    if not key:
        return [
            ItemResult(
                "kr_trade_exports",
                "관세청 HS 품목별 수출입 (선택)",
                SOURCE,
                SKIPPED,
                detail="TRADE_API_KEY 미설정 (선택 항목)",
            )
        ]

    mapping = hs_codes if hs_codes is not None else load_hs_codes()
    entry = mapping.get(ctx.ticker)
    if not entry:
        return [
            ItemResult(
                "kr_trade_exports",
                "관세청 HS 품목별 수출입 (선택)",
                SOURCE,
                SKIPPED,
                detail="config/hs_codes.json 에 HS 코드 매핑 없음 (선택 항목)",
            )
        ]

    fetch_json = fetch_json_fn or http_get_json
    hs = entry["hs"]
    end = ctx.now
    start = end - timedelta(days=365)
    params = {
        "serviceKey": unquote(key),  # data.go.kr 키는 URL 인코딩 형태로 발급 → 이중 인코딩 방지
        "strtYymm": start.strftime("%Y%m"),
        "endYymm": end.strftime("%Y%m"),
        "hsSgn": hs,
        "crrntTp": "1",  # 1: 수출
        "pageNo": "1",
        "numOfRows": "100",
        "type": "json",
    }
    try:
        data = fetch_json(TRADE_URL, params=params, timeout=timeout)
    except FetchError as exc:
        if exc.timeout:
            detail = f"타임아웃({timeout}초) — 관세청 API 응답 없음 (다음 실행에서 재시도)"
        else:
            detail = redact_secrets(str(exc))
        return [ItemResult("kr_trade_exports", "관세청 HS 품목별 수출입 (선택)", SOURCE, EMPTY, detail=detail)]
    except TimeoutError:
        return [
            ItemResult(
                "kr_trade_exports",
                "관세청 HS 품목별 수출입 (선택)",
                SOURCE,
                EMPTY,
                detail=f"타임아웃({timeout}초) — 관세청 API 응답 없음 (다음 실행에서 재시도)",
            )
        ]
    except Exception as exc:
        return [
            ItemResult(
                "kr_trade_exports",
                "관세청 HS 품목별 수출입 (선택)",
                SOURCE,
                EMPTY,
                detail=redact_secrets(str(exc)),
            )
        ]

    rows = parse_trade_response(data)
    if not rows:
        return [
            ItemResult(
                "kr_trade_exports",
                "관세청 HS 품목별 수출입 (선택)",
                SOURCE,
                EMPTY,
                detail=f"응답에 수출입 실적 없음 (HS {hs})",
            )
        ]
    saved = ctx.write_json("trade/trade_exports.json", rows)
    write_rows_csv(ctx.bundle_dir / "trade/trade_exports.csv", rows)
    ctx.facts["trade"] = {"hs": hs, "label": entry.get("label", ""), "rows": len(rows)}
    return [
        ItemResult(
            "kr_trade_exports",
            "관세청 HS 품목별 수출입 (선택)",
            SOURCE,
            OK,
            records=len(rows),
            files=[ctx.rel(saved), "trade/trade_exports.csv"],
            detail=f"HS {hs} {entry.get('label', '')} · {len(rows)}행",
        )
    ]
