"""미국 재무·시세·배당·밸류에이션 수집 (yfinance)."""

from __future__ import annotations

from typing import Any

from ..config import PRICE_PERIOD_YEARS
from ..models import EMPTY, OK, ItemResult
from ..utils import redact_secrets
from .base import CollectContext

SOURCE = "yfinance"

ITEMS_META = {
    "yf_profile": "기업 프로필 (yfinance info)",
    "yf_valuation": "밸류에이션·멀티플",
    "yf_price_history": "주가 이력 (5년 일봉)",
    "yf_price_summary": "주가 요약 지표 (수익률·변동성·52주)",
    "yf_income_annual": "손익계산서 (연간)",
    "yf_income_quarterly": "손익계산서 (분기)",
    "yf_balance_annual": "재무상태표 (연간)",
    "yf_balance_quarterly": "재무상태표 (분기)",
    "yf_cashflow_annual": "현금흐름표 (연간)",
    "yf_cashflow_quarterly": "현금흐름표 (분기)",
    "yf_dividends": "배당 이력",
    "yf_splits": "주식분할 이력",
}

VALUATION_FIELDS = [
    "marketCap",
    "enterpriseValue",
    "trailingPE",
    "forwardPE",
    "priceToBook",
    "priceToSalesTrailing12Months",
    "enterpriseToEbitda",
    "enterpriseToRevenue",
    "dividendYield",
    "payoutRatio",
    "beta",
    "trailingEps",
    "forwardEps",
    "fiftyTwoWeekHigh",
    "fiftyTwoWeekLow",
    "fiftyDayAverage",
    "twoHundredDayAverage",
    "sharesOutstanding",
    "currentPrice",
    "regularMarketPrice",
    "currency",
    "exchange",
    "quoteType",
    "longName",
    "shortName",
    "sector",
    "industry",
    "country",
    "fullTimeEmployees",
]


def _fail_all(detail: str) -> list[ItemResult]:
    return [
        ItemResult(key=k, label=v, source=SOURCE, status=EMPTY, detail=detail)
        for k, v in ITEMS_META.items()
    ]


def _save_df(df: Any, path, ctx: CollectContext) -> tuple[int, str]:
    """DataFrame 을 CSV 로 저장. (행 수, 오류 메시지) 반환."""
    if df is None:
        return 0, "데이터 없음"
    try:
        if int(len(df)) == 0:
            return 0, "빈 데이터프레임"
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(path, encoding="utf-8-sig")
        return int(len(df)), ""
    except Exception as exc:  # pragma: no cover - 방어적
        return 0, redact_secrets(str(exc))


def compute_price_summary(df: Any) -> dict[str, Any]:
    """일봉 DataFrame(tz-aware DatetimeIndex, Close 등)에서 요약 지표를 계산한다."""
    import pandas as pd  # type: ignore

    out: dict[str, Any] = {}
    if df is None or len(df) == 0:
        return out
    close = df["Close"].dropna()
    if len(close) == 0:
        return out
    last = float(close.iloc[-1])
    out["last_close"] = last
    out["last_date"] = str(close.index[-1].date())
    out["rows"] = int(len(close))
    last_1y = close[close.index >= (close.index[-1] - pd.Timedelta(days=365))]
    if len(last_1y):
        out["high_52w"] = float(last_1y.max())
        out["low_52w"] = float(last_1y.min())

    def _ret(days: int) -> float | None:
        cutoff = close.index[-1] - pd.Timedelta(days=days)
        past = close[close.index >= cutoff]
        if len(past) < 2:
            return None
        try:
            return round((last / float(past.iloc[0]) - 1.0) * 100.0, 2)
        except Exception:  # pragma: no cover
            return None

    out["return_1m_pct"] = _ret(30)
    out["return_3m_pct"] = _ret(91)
    out["return_6m_pct"] = _ret(182)
    out["return_1y_pct"] = _ret(365)
    out["return_3y_pct"] = _ret(365 * 3)
    try:
        ret = close.pct_change().dropna()
        out["volatility_1y_pct"] = round(float(ret.tail(252).std() * (252 ** 0.5) * 100.0), 2) if len(ret) > 5 else None
        cummax = close.cummax()
        dd = close / cummax - 1.0
        out["max_drawdown_pct"] = round(float(dd.min()) * 100.0, 2)
    except Exception:  # pragma: no cover
        pass
    return out


def _pick_highlights(income_df: Any, balance_df: Any, cash_df: Any) -> list[dict[str, Any]]:
    """손익계산서/재무상태표/현금흐름표에서 주요 계정을 뽑아 기간별 요약을 만든다."""
    if income_df is None or len(getattr(income_df, "columns", [])) == 0:
        return []

    def _find(df: Any, names: list[str], period: Any) -> Any:
        if df is None or df.empty:
            return None
        idx = {str(i).strip().lower(): i for i in df.index}
        for n in names:
            key = n.strip().lower()
            if key in idx:
                try:
                    v = df.loc[idx[key], period]
                    if v is None:
                        return None
                    v = float(v)
                    import math

                    if math.isnan(v) or math.isinf(v):
                        return None
                    return v
                except Exception:
                    return None
        return None

    periods = list(income_df.columns)[:6]
    highlights: list[dict[str, Any]] = []
    for period in periods:
        row = {
            "period": str(period)[:10],
            "revenue": _find(income_df, ["Total Revenue", "Operating Revenue"], period),
            "operating_income": _find(income_df, ["Operating Income", "EBIT", "Operating Income Or Expenses"], period),
            "net_income": _find(
                income_df,
                ["Net Income", "Net Income Common Stockholders", "Net Income Continuous Operations", "Net Income From Continuing Operation Net Minority Interest"],
                period,
            ),
            "eps_diluted": _find(income_df, ["Diluted EPS", "Basic EPS"], period),
            "total_assets": _find(balance_df, ["Total Assets"], period),
            "total_equity": _find(balance_df, ["Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"], period),
            "operating_cash_flow": _find(cash_df, ["Operating Cash Flow", "Total Cash From Operating Activities"], period),
            "free_cash_flow": _find(cash_df, ["Free Cash Flow"], period),
        }
        if any(v is not None for k, v in row.items() if k != "period"):
            highlights.append(row)
    return highlights


def collect_us_yfinance(ctx: CollectContext) -> list[ItemResult]:
    try:
        import yfinance as yf  # type: ignore
    except Exception as exc:
        return _fail_all(f"yfinance 를 불러올 수 없습니다: {redact_secrets(str(exc))}")

    ticker = ctx.ticker
    items: list[ItemResult] = []
    t = yf.Ticker(ticker)

    # --- 1. info (profile + valuation) -------------------------------------
    info: dict[str, Any] = {}
    info_err = ""
    try:
        raw_info = t.info or {}
        if isinstance(raw_info, dict):
            info = raw_info
    except Exception as exc:
        info_err = redact_secrets(str(exc))

    profile_ok = bool(
        info
        and any(info.get(k) for k in ("longName", "shortName", "symbol", "marketCap", "sector"))
    )
    if profile_ok:
        trimmed = dict(info)
        summary = trimmed.get("longBusinessSummary")
        if isinstance(summary, str) and len(summary) > 4000:
            trimmed["longBusinessSummary"] = summary[:4000] + " …"
        p = ctx.write_json("us/yf_info.json", trimmed)
        ctx.facts.update(
            {
                "name": info.get("longName") or info.get("shortName") or ticker,
                "market": "US",
                "exchange": info.get("exchange", ""),
                "currency": info.get("currency", "USD"),
                "industry": info.get("industry", ""),
                "business_summary": trimmed.get("longBusinessSummary", ""),
            }
        )
        items.append(
            ItemResult(
                "yf_profile",
                ITEMS_META["yf_profile"],
                SOURCE,
                OK,
                records=1,
                files=[ctx.rel(p)],
                detail=f"{info.get('longName', ticker)} · {info.get('sector', '')}/{info.get('industry', '')}",
            )
        )
    else:
        items.append(
            ItemResult(
                "yf_profile",
                ITEMS_META["yf_profile"],
                SOURCE,
                EMPTY,
                detail=info_err or "yfinance info 응답 없음 (상장폐지·오타 티커 가능)",
            )
        )

    # --- 2. valuation ------------------------------------------------------
    if info:
        valuation = {k: info.get(k) for k in VALUATION_FIELDS if info.get(k) is not None}
        valuation["trailingPegRatio"] = info.get("trailingPegRatio")
        valuation["priceToCashflow"] = info.get("priceToCashflow") or info.get("priceToOperatingCashFlowsRatio")
        if valuation:
            p = ctx.write_json("us/yf_valuation.json", valuation)
            ctx.facts["valuation"] = valuation
            items.append(
                ItemResult("yf_valuation", ITEMS_META["yf_valuation"], SOURCE, OK, records=len(valuation), files=[ctx.rel(p)])
            )
        else:
            items.append(ItemResult("yf_valuation", ITEMS_META["yf_valuation"], SOURCE, EMPTY, detail="밸류에이션 필드 없음"))
    else:
        items.append(ItemResult("yf_valuation", ITEMS_META["yf_valuation"], SOURCE, EMPTY, detail="info 없음"))

    # --- 3. price history + summary ----------------------------------------
    hist = None
    hist_err = ""
    try:
        hist = t.history(period=f"{PRICE_PERIOD_YEARS}y", interval="1d", auto_adjust=True)
    except Exception as exc:
        hist_err = redact_secrets(str(exc))
    rows, err = _save_df(hist, ctx.bundle_dir / f"prices/us_{ticker}_{PRICE_PERIOD_YEARS}y.csv", ctx)
    if rows > 0:
        items.append(
            ItemResult(
                "yf_price_history",
                ITEMS_META["yf_price_history"],
                SOURCE,
                OK,
                records=rows,
                files=[f"prices/us_{ticker}_{PRICE_PERIOD_YEARS}y.csv"],
            )
        )
        try:
            ps = compute_price_summary(hist)
            if ps:
                p = ctx.write_json("us/price_summary.json", ps)
                ctx.facts["price_summary"] = ps
                items.append(
                    ItemResult("yf_price_summary", ITEMS_META["yf_price_summary"], SOURCE, OK, records=len(ps), files=[ctx.rel(p)])
                )
            else:
                items.append(ItemResult("yf_price_summary", ITEMS_META["yf_price_summary"], SOURCE, EMPTY, detail="요약 계산 불가"))
        except Exception as exc:  # pragma: no cover - 방어적
            items.append(
                ItemResult("yf_price_summary", ITEMS_META["yf_price_summary"], SOURCE, EMPTY, detail=redact_secrets(str(exc)))
            )
    else:
        items.append(
            ItemResult(
                "yf_price_history",
                ITEMS_META["yf_price_history"],
                SOURCE,
                EMPTY,
                detail=hist_err or err or "가격 이력 없음 (상장폐지·오타 티커 가능)",
            )
        )
        items.append(ItemResult("yf_price_summary", ITEMS_META["yf_price_summary"], SOURCE, EMPTY, detail="가격 이력 없음"))

    # --- 4. financial statements -------------------------------------------
    statement_specs = [
        ("yf_income_annual", "income_stmt", "us/fin_income_annual.csv", "annual"),
        ("yf_income_quarterly", "quarterly_income_stmt", "us/fin_income_quarterly.csv", "quarterly"),
        ("yf_balance_annual", "balance_sheet", "us/fin_balance_annual.csv", "annual"),
        ("yf_balance_quarterly", "quarterly_balance_sheet", "us/fin_balance_quarterly.csv", "quarterly"),
        ("yf_cashflow_annual", "cashflow", "us/fin_cashflow_annual.csv", "annual"),
        ("yf_cashflow_quarterly", "quarterly_cashflow", "us/fin_cashflow_quarterly.csv", "quarterly"),
    ]
    dfs: dict[str, Any] = {}
    for key, attr, relpath, _freq in statement_specs:
        df = None
        err = ""
        try:
            df = getattr(t, attr, None)
            if df is None:
                alt = {"income_stmt": "financials", "balance_sheet": "balancesheet", "cashflow": "cashflow"}.get(attr)
                if alt:
                    df = getattr(t, alt, None)
        except Exception as exc:
            err = redact_secrets(str(exc))
        dfs[key] = df
        n, save_err = _save_df(df, ctx.bundle_dir / relpath, ctx)
        if n > 0:
            items.append(ItemResult(key, ITEMS_META[key], SOURCE, OK, records=n, files=[relpath]))
        else:
            items.append(
                ItemResult(key, ITEMS_META[key], SOURCE, EMPTY, detail=err or save_err or "재무제표 데이터 없음")
            )

    try:
        highlights = _pick_highlights(
            dfs.get("yf_income_annual"), dfs.get("yf_balance_annual"), dfs.get("yf_cashflow_annual")
        )
        if highlights:
            ctx.facts["financial_highlights"] = highlights
    except Exception:  # pragma: no cover - 방어적
        pass

    # --- 5. dividends / splits ---------------------------------------------
    for key, attr, relpath in (
        ("yf_dividends", "dividends", "us/dividends.csv"),
        ("yf_splits", "splits", "us/splits.csv"),
    ):
        err = ""
        series = None
        try:
            series = getattr(t, attr, None)
        except Exception as exc:
            err = redact_secrets(str(exc))
        try:
            if series is not None and len(series) > 0:
                p = ctx.bundle_dir / relpath
                p.parent.mkdir(parents=True, exist_ok=True)
                series.to_frame(name=attr).to_csv(p, encoding="utf-8-sig")
                n = int(len(series))
                items.append(ItemResult(key, ITEMS_META[key], SOURCE, OK, records=n, files=[relpath]))
            elif err:
                items.append(ItemResult(key, ITEMS_META[key], SOURCE, EMPTY, detail=err))
            else:
                # 배당/분할 이력이 없는 종목은 정상(빈 이력)으로 처리
                items.append(
                    ItemResult(key, ITEMS_META[key], SOURCE, OK, records=0, detail="이력 없음 (정상 — 배당/분할 없음)")
                )
        except Exception as exc:  # pragma: no cover
            items.append(ItemResult(key, ITEMS_META[key], SOURCE, EMPTY, detail=redact_secrets(str(exc))))

    return items
