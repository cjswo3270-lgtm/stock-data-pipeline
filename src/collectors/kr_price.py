"""한국 시세·수급 수집.

우선순위: FinanceDataReader → pykrx → 네이버 금융 폴백.
KRX 서버가 막혀도 네이버 금융 공개 엔드포인트로 계속 진행한다.
"""

from __future__ import annotations

import ast
import csv
import html as html_lib
import json
import re
from datetime import timedelta
from typing import Any, Callable

from ..config import NAVER_HEADERS, NAVER_TIMEOUT, PRICE_PERIOD_YEARS
from ..http_utils import FetchError, get_json as http_get_json, get_text as http_get_text
from ..models import EMPTY, OK, ItemResult
from ..utils import redact_secrets
from .base import CollectContext

SOURCE = "FinanceDataReader/pykrx/Naver"
NAVER_SISE_URL = "https://api.finance.naver.com/siseJson.naver"
# 구 itemSummary.naver 엔드포인트는 빈 본문을 돌려주어, 공개 모바일 API 로 교체한다.
NAVER_MOBILE_BASIC_URL = "https://m.stock.naver.com/api/stock/{ticker}/basic"
NAVER_MOBILE_INTEGRATION_URL = "https://m.stock.naver.com/api/stock/{ticker}/integration"
NAVER_MOBILE_TREND_URL = "https://m.stock.naver.com/api/stock/{ticker}/trend"
NAVER_FRGN_URL = "https://finance.naver.com/item/frgn.naver"

ITEMS_META = {
    "kr_price_history": "주가 이력 (5년 일봉)",
    "kr_quote": "현재 시세·밸류에이션 (네이버 금융)",
    "kr_investor_flows": "외국인·기관 순매매 (수급)",
}


def parse_naver_sise_json(text: str) -> list[dict[str, Any]]:
    """네이버 siseJson.naver 응답(작은따옴표 JSON 유사 텍스트)을 행 목록으로 변환."""
    if not text:
        return []
    s = text.lstrip("\ufeff").strip()
    start = s.find("[")
    end = s.rfind("]")
    if start < 0 or end <= start:
        return []
    s = s[start : end + 1]
    data: Any = None
    try:
        data = json.loads(s.replace("'", '"'))
    except Exception:
        try:
            data = ast.literal_eval(s)
        except Exception:
            return []
    if not isinstance(data, list):
        return []
    rows: list[dict[str, Any]] = []
    for idx, row in enumerate(data):
        if not isinstance(row, list) or len(row) < 5:
            continue
        first = str(row[0]).strip()
        if idx == 0 and not re.fullmatch(r"\d{4}-?\d{2}-?\d{2}", first):
            continue  # 헤더 행
        if not re.fullmatch(r"\d{4}-?\d{2}-?\d{2}", first):
            continue
        def _num(v: Any) -> Any:
            try:
                return float(v)
            except Exception:
                return v
        rows.append(
            {
                "date": first,
                "open": _num(row[1]),
                "high": _num(row[2]),
                "low": _num(row[3]),
                "close": _num(row[4]),
                "volume": _num(row[5]) if len(row) > 5 else None,
            }
        )
    return rows


_UNIT_FACTORS = {
    "조": 1_000_000_000_000,
    "억": 100_000_000,
    "만": 10_000,
    "천": 1_000,
}


def parse_naver_number(value: Any) -> float | None:
    """'1,038조 2,991억' / '31,809원' / '5.58배' / '45.59%' / '-1,806,888' → float."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s or s in ("-", "—", "N/A", "null"):
        return None
    neg = s.startswith("-") or s.startswith("−")
    s = s.replace(",", "").replace("+", "").replace("−", "-")
    if any(unit in s for unit in _UNIT_FACTORS):
        total = 0.0
        matched = False
        for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(조|억|만|천)", s):
            total += float(m.group(1)) * _UNIT_FACTORS[m.group(2)]
            matched = True
        if matched:
            return -total if neg else total
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        v = float(m.group(0))
    except Exception:
        return None
    return -abs(v) if neg and v > 0 else v


def parse_naver_quote(basic: Any = None, integration: Any = None) -> dict[str, Any]:
    """네이버 모바일 시세(basic) + 밸류에이션(integration) 응답을 하나의 요약 dict 로 합친다."""
    out: dict[str, Any] = {}
    if isinstance(basic, dict):
        if basic.get("itemCode"):
            out["itemCode"] = str(basic["itemCode"])
        if basic.get("stockName"):
            out["stockName"] = str(basic["stockName"])
        if basic.get("stockExchangeName"):
            out["exchange"] = str(basic["stockExchangeName"])
        if basic.get("marketStatus"):
            out["marketStatus"] = str(basic["marketStatus"])
        if basic.get("localTradedAt"):
            out["localTradedAt"] = str(basic["localTradedAt"])
        for src, dst in (
            ("closePrice", "closePrice"),
            ("compareToPreviousClosePrice", "change"),
            ("fluctuationsRatio", "changePct"),
        ):
            v = parse_naver_number(basic.get(src))
            if v is not None:
                out[dst] = v
    if isinstance(integration, dict):
        mapping = {
            "lastClosePrice": "prevClose",
            "openPrice": "open",
            "highPrice": "high",
            "lowPrice": "low",
            "accumulatedTradingVolume": "volume",
            "accumulatedTradingValue": "tradingValue",
            "marketValue": "marketValue",
            "foreignRate": "foreignerHoldRatio",
            "highPriceOf52Weeks": "high52",
            "lowPriceOf52Weeks": "low52",
            "per": "per",
            "eps": "eps",
            "cnsPer": "forwardPer",
            "cnsEps": "forwardEps",
            "pbr": "pbr",
            "bps": "bps",
            "dividendYieldRatio": "dividendYield",
            "dividend": "dividend",
        }
        for info in integration.get("totalInfos") or []:
            if not isinstance(info, dict):
                continue
            key = mapping.get(str(info.get("code") or ""))
            if not key:
                continue
            v = parse_naver_number(info.get("value"))
            if v is not None:
                out[key] = v
        if not out.get("stockName") and integration.get("stockName"):
            out["stockName"] = str(integration["stockName"])
        if not out.get("itemCode") and integration.get("itemCode"):
            out["itemCode"] = str(integration["itemCode"])
    return out


def parse_naver_trend(data: Any) -> list[dict[str, Any]]:
    """네이버 모바일 수급(trend) 응답(일별 목록)을 CSV 행으로 변환한다."""
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for r in data:
        if not isinstance(r, dict):
            continue
        bizdate = str(r.get("bizdate") or "").strip()
        if not re.fullmatch(r"\d{8}", bizdate):
            continue
        close = parse_naver_number(r.get("closePrice"))
        change = parse_naver_number(r.get("compareToPreviousClosePrice"))
        change_pct: float | None = None
        if close is not None and change is not None:
            prev = close - change
            if prev > 0:
                change_pct = round(change / prev * 100.0, 2)
        out.append(
            {
                "date": f"{bizdate[:4]}-{bizdate[4:6]}-{bizdate[6:]}",
                "close": close,
                "change": change,
                "change_pct": change_pct,
                "volume": parse_naver_number(r.get("accumulatedTradingVolume")),
                "inst_net": parse_naver_number(r.get("organPureBuyQuant")),
                "foreign_net": parse_naver_number(r.get("foreignerPureBuyQuant")),
                "individual_net": parse_naver_number(r.get("individualPureBuyQuant")),
                "foreign_hold_pct": parse_naver_number(r.get("foreignerHoldRatio")),
            }
        )
    return out


def parse_naver_frgn_html(html_text: str) -> list[dict[str, Any]]:
    """네이버 금융 외국인·기관 순매매 페이지(HTML)에서 일별 수급 표를 파싱."""
    if not html_text:
        return []
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, flags=re.S | re.I)
    out: list[dict[str, Any]] = []
    for row in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S | re.I)
        cleaned = [html_lib.unescape(re.sub(r"<[^>]+>", "", c)).replace("\xa0", " ").strip() for c in cells]
        cleaned = [c for c in cleaned if c]
        if len(cleaned) < 7:
            continue
        if not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", cleaned[0]):
            continue
        def _num(v: str) -> Any:
            v2 = v.replace(",", "").replace("+", "").strip()
            try:
                return float(v2) if "." in v2 else int(v2)
            except Exception:
                return v
        out.append(
            {
                "date": cleaned[0],
                "close": _num(cleaned[1]),
                "change": cleaned[2],
                "change_pct": cleaned[3],
                "volume": _num(cleaned[4]),
                "inst_net": _num(cleaned[5]),
                "foreign_net": _num(cleaned[6]),
                "foreign_hold_shares": _num(cleaned[7]) if len(cleaned) > 7 else None,
                "foreign_hold_pct": _num(cleaned[8]) if len(cleaned) > 8 else None,
            }
        )
    return out


def _write_rows_csv(path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    fieldnames: list[str] = []
    for r in rows:
        for k in r.keys():
            if k not in fieldnames:
                fieldnames.append(k)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _fdr_history(ticker: str, start, end) -> tuple[Any, str]:
    import FinanceDataReader as fdr  # type: ignore

    df = fdr.DataReader(ticker, start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    return df, "FinanceDataReader"


def _pykrx_history(ticker: str, start, end) -> tuple[Any, str]:
    from pykrx import stock as krx_stock  # type: ignore

    df = krx_stock.get_market_ohlcv(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), ticker)
    return df, "pykrx"


def _df_to_rows(df: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if df is None or len(df) == 0:
        return rows
    cols = [str(c) for c in df.columns]
    for idx, values in df.iterrows():
        row: dict[str, Any] = {"date": str(idx)[:10]}
        for c, v in zip(cols, values.tolist() if hasattr(values, "tolist") else list(values)):
            row[c] = v
        rows.append(row)
    return rows


_SOURCE_LABEL = "FinanceDataReader/pykrx/Naver"


def collect_kr_price(
    ctx: CollectContext,
    *,
    fetch_json_fn: Callable[..., Any] | None = None,
    fetch_text_fn: Callable[..., str] | None = None,
) -> list[ItemResult]:
    fetch_json = fetch_json_fn or http_get_json
    fetch_text = fetch_text_fn or http_get_text
    ticker = ctx.ticker
    end = ctx.now
    start = end - timedelta(days=365 * PRICE_PERIOD_YEARS + 7)
    items: list[ItemResult] = []

    # --- 1. 주가 이력 ------------------------------------------------------
    price_rel = f"prices/kr_{ticker}_{PRICE_PERIOD_YEARS}y.csv"
    price_rows: list[dict[str, Any]] = []
    price_source = ""
    errors: list[str] = []

    for name, fn in (("FinanceDataReader", _fdr_history), ("pykrx", _pykrx_history)):
        try:
            df, src = fn(ticker, start, end)
            rows = _df_to_rows(df)
            if rows:
                price_rows = rows
                price_source = src
                break
            errors.append(f"{name}: 빈 데이터")
        except Exception as exc:
            errors.append(f"{name}: {exc.__class__.__name__} {redact_secrets(str(exc))[:160]}")

    if not price_rows:
        # 네이버 금융 폴백
        try:
            text = fetch_text(
                NAVER_SISE_URL,
                params={
                    "symbol": ticker,
                    "requestType": "1",
                    "startTime": start.strftime("%Y%m%d"),
                    "endTime": end.strftime("%Y%m%d"),
                    "timeframe": "day",
                },
                headers=NAVER_HEADERS,
                timeout=NAVER_TIMEOUT,
            )
            rows = parse_naver_sise_json(text)
            if rows:
                price_rows = rows
                price_source = "Naver Finance (KRX 폴백)"
            else:
                errors.append("Naver siseJson: 빈 데이터")
        except Exception as exc:
            errors.append(f"Naver siseJson: {redact_secrets(str(exc))[:160]}")

    if price_rows:
        _write_rows_csv(ctx.bundle_dir / price_rel, price_rows)
        items.append(
            ItemResult(
                "kr_price_history",
                ITEMS_META["kr_price_history"],
                _SOURCE_LABEL,
                OK,
                records=len(price_rows),
                files=[price_rel],
                detail=f"출처: {price_source} · {len(price_rows)}행",
                meta={"source": price_source},
            )
        )
        ctx.facts["price_summary"] = _price_summary_from_rows(price_rows)
    else:
        items.append(
            ItemResult(
                "kr_price_history",
                ITEMS_META["kr_price_history"],
                _SOURCE_LABEL,
                EMPTY,
                detail="모든 시세 소스 실패 — " + " | ".join(errors),
            )
        )

    # --- 2. 현재 시세·밸류 ------------------------------------------------
    quote_errors: list[str] = []
    basic_data: Any = None
    integration_data: Any = None
    for label, url in (
        ("basic", NAVER_MOBILE_BASIC_URL.format(ticker=ticker)),
        ("integration", NAVER_MOBILE_INTEGRATION_URL.format(ticker=ticker)),
    ):
        try:
            data = fetch_json(url, headers=NAVER_HEADERS, timeout=NAVER_TIMEOUT)
            if label == "basic":
                basic_data = data
            else:
                integration_data = data
        except Exception as exc:
            quote_errors.append(f"Naver {label}: {redact_secrets(str(exc))[:160]}")
    summary = parse_naver_quote(basic_data, integration_data)
    if summary:
        saved = ctx.write_json("kr/naver_quote.json", summary)
        ctx.facts["valuation"] = summary
        ctx.facts.setdefault("currency", "KRW")
        if not ctx.facts.get("name") and summary.get("stockName"):
            ctx.facts["name"] = summary["stockName"]
        if summary.get("exchange"):
            ctx.facts.setdefault("exchange", summary["exchange"])
        detail = "네이버 모바일 시세·밸류에이션"
        if summary.get("closePrice") is not None:
            detail += f" · 종가 {int(summary['closePrice']):,}원"
        if summary.get("per") is not None:
            detail += f" · PER {summary['per']}"
        items.append(
            ItemResult(
                "kr_quote",
                ITEMS_META["kr_quote"],
                "Naver Finance",
                OK,
                records=len(summary),
                files=[ctx.rel(saved)],
                detail=detail,
            )
        )
    else:
        detail = "응답 비어 있음"
        if quote_errors:
            detail += " — " + " | ".join(quote_errors)
        items.append(ItemResult("kr_quote", ITEMS_META["kr_quote"], "Naver Finance", EMPTY, detail=detail))

    # --- 3. 외국인·기관 수급 ----------------------------------------------
    flows_rows: list[dict[str, Any]] = []
    flows_source = ""
    flow_errors: list[str] = []
    try:
        from pykrx import stock as krx_stock  # type: ignore

        fn = getattr(krx_stock, "get_market_net_purchases_of_equities", None)
        if fn is not None:
            df = fn(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), ticker)
            flows_rows = _df_to_rows(df)
            if flows_rows:
                flows_source = "pykrx"
        else:
            flow_errors.append("pykrx: get_market_net_purchases_of_equities 없음")
    except Exception as exc:
        flow_errors.append(f"pykrx: {exc.__class__.__name__} {redact_secrets(str(exc))[:160]}")

    if not flows_rows:
        try:
            trend_data = fetch_json(
                NAVER_MOBILE_TREND_URL.format(ticker=ticker),
                params={"pageSize": "60"},
                headers=NAVER_HEADERS,
                timeout=NAVER_TIMEOUT,
            )
            flows_rows = parse_naver_trend(trend_data)
            if flows_rows:
                flows_source = "Naver Finance 모바일 (폴백)"
            else:
                flow_errors.append("Naver trend: 파싱된 행 없음")
        except Exception as exc:
            flow_errors.append(f"Naver trend: {redact_secrets(str(exc))[:160]}")

    if not flows_rows:
        try:
            html_text = fetch_text(
                NAVER_FRGN_URL,
                params={"code": ticker, "page": "1"},
                headers=NAVER_HEADERS,
                timeout=NAVER_TIMEOUT,
                encoding="euc-kr",
            )
            flows_rows = parse_naver_frgn_html(html_text)
            if flows_rows:
                flows_source = "Naver Finance (폴백)"
            else:
                flow_errors.append("Naver frgn: 파싱된 행 없음")
        except Exception as exc:
            flow_errors.append(f"Naver frgn: {redact_secrets(str(exc))[:160]}")

    if flows_rows:
        rel = "kr/investor_flows.csv"
        _write_rows_csv(ctx.bundle_dir / rel, flows_rows)
        items.append(
            ItemResult(
                "kr_investor_flows",
                ITEMS_META["kr_investor_flows"],
                _SOURCE_LABEL,
                OK,
                records=len(flows_rows),
                files=[rel],
                detail=f"출처: {flows_source} · {len(flows_rows)}행",
                meta={"source": flows_source},
            )
        )
    else:
        items.append(
            ItemResult(
                "kr_investor_flows",
                ITEMS_META["kr_investor_flows"],
                _SOURCE_LABEL,
                EMPTY,
                detail="수급 데이터 없음 — " + " | ".join(flow_errors),
            )
        )

    return items


def _price_summary_from_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """행 목록에서 마지막 종가·52주 고저·기간 수익률을 계산 (외부 라이브러리 없이)."""
    points: list[tuple[str, float]] = []
    for r in rows:
        try:
            close = r.get("close", r.get("Close"))
            close = float(close)
            if close > 0:
                points.append((str(r.get("date", "")), close))
        except Exception:
            continue
    if not points:
        return {}
    last_date, last_close = points[-1]
    out: dict[str, Any] = {"last_close": last_close, "last_date": last_date, "rows": len(points)}
    last_252 = [c for _, c in points[-252:]]
    out["high_52w"] = max(last_252)
    out["low_52w"] = min(last_252)

    def _ret(n: int) -> float | None:
        if len(points) <= n:
            return None
        base = points[-1 - n][1]
        if not base:
            return None
        return round((last_close / base - 1.0) * 100.0, 2)

    out["return_1m_pct"] = _ret(21)
    out["return_3m_pct"] = _ret(63)
    out["return_6m_pct"] = _ret(126)
    out["return_1y_pct"] = _ret(252)
    out["return_3y_pct"] = _ret(756)
    return out
