"""한국 공시·재무 수집 (금융감독원 OpenDART 무료 API).

DART_API_KEY 가 없으면 모든 항목을 'skipped' 로 돌려주므로 파이프라인은 정상 동작한다.
"""

from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
import zipfile
from datetime import timedelta
from typing import Any, Callable

from ..config import DART_TIMEOUT
from ..http_utils import FetchError, get_bytes as http_get_bytes, get_json as http_get_json
from ..models import EMPTY, OK, SKIPPED, ItemResult
from ..utils import redact_secrets
from .base import CollectContext

SOURCE = "OpenDART"
CORP_CODE_URL = "https://opendart.fss.or.kr/api/corpCode.xml"
FIN_STATEMENT_URL = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
DISCLOSURE_LIST_URL = "https://opendart.fss.or.kr/api/list.json"
# 연결재무제표(CFS) 우선, 없으면(013) 개별재무제표(OFS)로 폴백
FS_DIVS = ("CFS", "OFS")

REPORT_CODES = {
    "11011": "사업보고서",
    "11012": "반기보고서",
    "11013": "1분기보고서",
    "11014": "3분기보고서",
}

ITEMS_META = {
    "dart_company": "OpenDART 기업 코드·개요",
    "dart_financials_annual": "OpenDART 재무제표 (사업보고서)",
    "dart_financials_quarterly": "OpenDART 재무제표 (최근 분기·반기)",
    "dart_disclosures": "OpenDART 최근 공시 목록 (1년)",
}


def parse_corp_code_zip(raw: bytes) -> dict[str, dict[str, str]]:
    """OpenDART corpCode.xml ZIP(bytes) → {stock_code: {corp_code, corp_name}}."""
    out: dict[str, dict[str, str]] = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
        if not names:
            return out
        xml_bytes = zf.read(names[0])
    root = ET.fromstring(xml_bytes)
    for el in root.findall("list"):
        stock_code = (el.findtext("stock_code") or "").strip()
        if not stock_code:
            continue
        out[stock_code] = {
            "corp_code": (el.findtext("corp_code") or "").strip(),
            "corp_name": (el.findtext("corp_name") or "").strip(),
        }
    return out


def flatten_financial_rows(payload: dict[str, Any]) -> list[dict[str, str]]:
    """fnlttSinglAcntAll 응답의 list 를 CSV 로 저장하기 좋은 평탄한 행으로 변환."""
    rows = payload.get("list") or []
    out: list[dict[str, str]] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        out.append(
            {
                "rcept_no": str(r.get("rcept_no", "")),
                "reprt_code": str(r.get("reprt_code", "")),
                "bsns_year": str(r.get("bsns_year", "")),
                "sj_div": str(r.get("sj_div", "")),
                "sj_nm": str(r.get("sj_nm", "")),
                "fs_div": str(r.get("fs_div", "")),
                "account_id": str(r.get("account_id", "")),
                "account_nm": str(r.get("account_nm", "")),
                "thstrm_nm": str(r.get("thstrm_nm", "")),
                "thstrm_amount": str(r.get("thstrm_amount", "")),
                "frmtrm_amount": str(r.get("frmtrm_amount", "")),
                "bfefrmtrm_amount": str(r.get("bfefrmtrm_amount", "")),
                "currency": str(r.get("currency", "")),
            }
        )
    return out


def write_rows_csv(path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames: list[str] = []
    for r in rows:
        for k in r.keys():
            if k not in fieldnames:
                fieldnames.append(k)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)


def _to_float(text: Any) -> float | None:
    if text is None:
        return None
    s = str(text).replace(",", "").strip()
    if not s or s in ("-", "—"):
        return None
    try:
        return float(s)
    except Exception:
        return None


def extract_dart_highlights(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """재무제표 평탄화 행에서 주요 계정(매출·영업이익·순이익·자산·부채·자본)을 뽑는다."""
    wanted = {
        "revenue": ("매출액", "수익(매출액)", "영업수익", "매출"),
        "operating_income": ("영업이익", "영업이익(손실)"),
        "net_income": ("당기순이익", "당기순이익(손실)", "분기순이익", "분기순이익(손실)", "반기순이익", "반기순이익(손실)"),
        "total_assets": ("자산총계",),
        "total_liabilities": ("부채총계",),
        "total_equity": ("자본총계",),
    }
    if not rows:
        return []
    # 연결(CFS) 우선, 없으면 별도(OFS)
    fs_div = "CFS" if any(str(r.get("fs_div", "")).upper() == "CFS" for r in rows) else "OFS"
    scoped = [r for r in rows if str(r.get("fs_div", "")).upper() == fs_div] or rows
    out: list[dict[str, Any]] = []
    for key, names in wanted.items():
        for r in scoped:
            nm = str(r.get("account_nm", "")).replace(" ", "")
            if nm in [n.replace(" ", "") for n in names]:
                out.append(
                    {
                        "key": key,
                        "account_nm": nm,
                        "period": str(r.get("thstrm_nm", "") or r.get("bsns_year", "")),
                        "value": _to_float(r.get("thstrm_amount")),
                        "unit": "KRW",
                        "fs_div": fs_div,
                    }
                )
                break
    return out


def _try_financial_periods(year: int, codes: list[str]) -> list[tuple[int, str]]:
    return [(year, c) for c in codes]


def collect_kr_dart(
    ctx: CollectContext,
    *,
    fetch_bytes_fn: Callable[..., bytes] | None = None,
    fetch_json_fn: Callable[..., Any] | None = None,
) -> list[ItemResult]:
    key = (ctx.dart_api_key or "").strip()
    if not key:
        return [
            ItemResult(key=k, label=v, source=SOURCE, status=SKIPPED, detail="DART_API_KEY 미설정 (한국 공시·재무 수집 생략)")
            for k, v in ITEMS_META.items()
        ]

    fetch_bytes = fetch_bytes_fn or http_get_bytes
    fetch_json = fetch_json_fn or http_get_json
    timeout = DART_TIMEOUT
    ticker = ctx.ticker
    items: list[ItemResult] = []

    # --- 1. corp_code 매핑 --------------------------------------------------
    try:
        corp_map = ctx.cache.get("dart_corp_codes")
        if corp_map is None:
            raw = fetch_bytes(CORP_CODE_URL, params={"crtfc_key": key}, timeout=timeout)
            corp_map = parse_corp_code_zip(raw)
            ctx.cache["dart_corp_codes"] = corp_map
    except Exception as exc:
        detail = redact_secrets(str(exc))
        return [ItemResult(key=k, label=v, source=SOURCE, status=EMPTY, detail=f"corpCode 조회 실패: {detail}") for k, v in ITEMS_META.items()]

    company = corp_map.get(ticker)
    if not company:
        detail = f"OpenDART corp_code 매핑에서 종목코드 {ticker} 없음 (비상장·오타·CODED 여부 확인)"
        return [ItemResult(key=k, label=v, source=SOURCE, status=EMPTY, detail=detail) for k, v in ITEMS_META.items()]

    corp_code = company["corp_code"]
    corp_name = company["corp_name"]
    saved = ctx.write_json(
        "kr/dart_company.json",
        {"ticker": ticker, "corp_code": corp_code, "corp_name": corp_name, "source": SOURCE},
    )
    ctx.facts["name"] = corp_name
    ctx.facts["dart"] = {"corp_code": corp_code, "corp_name": corp_name}
    items.append(
        ItemResult("dart_company", ITEMS_META["dart_company"], SOURCE, OK, records=1, files=[ctx.rel(saved)], detail=f"{corp_name} ({corp_code})")
    )

    # --- 2. 재무제표 (사업보고서) -----------------------------------------
    def _get_financials(periods: list[tuple[int, str]]) -> tuple[dict[str, Any] | None, tuple[int, str] | None, str]:
        last_err = ""
        for year, code in periods:
            for fs_div in FS_DIVS:
                params = {
                    "crtfc_key": key,
                    "corp_code": corp_code,
                    "bsns_year": str(year),
                    "reprt_code": code,
                    "fs_div": fs_div,
                }
                try:
                    data = fetch_json(FIN_STATEMENT_URL, params=params, timeout=timeout)
                except Exception as exc:
                    last_err = redact_secrets(str(exc))
                    continue
                status = str(data.get("status", ""))
                rows = data.get("list") or []
                if status == "000" and rows:
                    # fnlttSinglAcntAll 응답 행에는 fs_div 가 없으므로, 요청에 쓴 구분(CFS/OFS)을 채워 넣는다.
                    for row in rows:
                        if isinstance(row, dict) and not row.get("fs_div"):
                            row["fs_div"] = fs_div
                    return data, (year, code), ""
                last_err = f"OpenDART status={status} {data.get('message', '')}".strip()
                if status == "013" or (status == "000" and not rows):
                    # 해당 fs_div 에 데이터 없음 → 다음 fs_div(OFS) 폴백 (OFS 도 없으면 다음 기간)
                    continue
                # 인증·요청 제한 등 다른 오류는 같은 기간의 다른 fs_div 도 무의미 → 다음 기간으로
                break
        return None, None, last_err or "재무제표 데이터 없음"

    year = ctx.now.year
    annual_periods = [(year - 1, "11011"), (year - 2, "11011")]
    data, hit, err = _get_financials(annual_periods)
    if data and hit:
        saved_json = ctx.write_json("kr/dart_financials_annual.json", data)
        rows = flatten_financial_rows(data)
        write_rows_csv(ctx.bundle_dir / "kr/dart_financials_annual.csv", rows)
        hl = extract_dart_highlights(rows)
        if hl:
            ctx.facts["financial_highlights"] = hl
        fs_div_used = str(rows[0].get("fs_div", "") or "")
        ctx.facts.setdefault("dart", {})["annual_year"] = hit[0]
        if fs_div_used:
            ctx.facts["dart"]["annual_fs_div"] = fs_div_used
        items.append(
            ItemResult(
                "dart_financials_annual",
                ITEMS_META["dart_financials_annual"],
                SOURCE,
                OK,
                records=len(rows),
                files=[ctx.rel(saved_json), "kr/dart_financials_annual.csv"],
                detail=f"{hit[0]}년 {REPORT_CODES.get(hit[1], hit[1])} · {len(rows)}행" + (f" · {fs_div_used}" if fs_div_used else ""),
            )
        )
    else:
        items.append(ItemResult("dart_financials_annual", ITEMS_META["dart_financials_annual"], SOURCE, EMPTY, detail=err))

    quarterly_periods = [
        (year, "11014"),
        (year, "11012"),
        (year, "11013"),
        (year - 1, "11014"),
        (year - 1, "11012"),
        (year - 1, "11013"),
    ]
    data_q, hit_q, err_q = _get_financials(quarterly_periods)
    if data_q and hit_q:
        saved_json = ctx.write_json("kr/dart_financials_quarterly.json", data_q)
        rows_q = flatten_financial_rows(data_q)
        write_rows_csv(ctx.bundle_dir / "kr/dart_financials_quarterly.csv", rows_q)
        if "financial_highlights" not in ctx.facts:
            hl_q = extract_dart_highlights(rows_q)
            if hl_q:
                ctx.facts["financial_highlights"] = hl_q
        fs_div_used_q = str(rows_q[0].get("fs_div", "") or "")
        ctx.facts.setdefault("dart", {})["quarterly_period"] = f"{hit_q[0]} {REPORT_CODES.get(hit_q[1], hit_q[1])}"
        if fs_div_used_q:
            ctx.facts["dart"]["quarterly_fs_div"] = fs_div_used_q
        items.append(
            ItemResult(
                "dart_financials_quarterly",
                ITEMS_META["dart_financials_quarterly"],
                SOURCE,
                OK,
                records=len(rows_q),
                files=[ctx.rel(saved_json), "kr/dart_financials_quarterly.csv"],
                detail=f"{hit_q[0]}년 {REPORT_CODES.get(hit_q[1], hit_q[1])} · {len(rows_q)}행" + (f" · {fs_div_used_q}" if fs_div_used_q else ""),
            )
        )
    else:
        items.append(ItemResult("dart_financials_quarterly", ITEMS_META["dart_financials_quarterly"], SOURCE, EMPTY, detail=err_q))

    # --- 3. 최근 공시 목록 --------------------------------------------------
    end_de = ctx.now.strftime("%Y%m%d")
    bgn_de = (ctx.now - timedelta(days=365)).strftime("%Y%m%d")
    try:
        payload = fetch_json(
            DISCLOSURE_LIST_URL,
            params={
                "crtfc_key": key,
                "corp_code": corp_code,
                "bgn_de": bgn_de,
                "end_de": end_de,
                "page_count": "50",
                "sort": "date",
                "sort_mrt": "desc",
            },
            timeout=timeout,
        )
        status = str(payload.get("status", ""))
        rows = payload.get("list") or []
        if status == "000" and rows:
            disclosures = [
                {
                    "corp_name": r.get("corp_name", ""),
                    "report_nm": r.get("report_nm", ""),
                    "rcept_no": r.get("rcept_no", ""),
                    "rcept_dt": r.get("rcept_dt", ""),
                    "flr_nm": r.get("flr_nm", ""),
                    "corp_cls": r.get("corp_cls", ""),
                    "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={r.get('rcept_no', '')}",
                }
                for r in rows
            ]
            saved = ctx.write_json("kr/dart_disclosures.json", disclosures)
            write_rows_csv(ctx.bundle_dir / "kr/dart_disclosures.csv", disclosures)
            ctx.facts.setdefault("dart", {})["disclosures_count"] = len(disclosures)
            items.append(
                ItemResult(
                    "dart_disclosures",
                    ITEMS_META["dart_disclosures"],
                    SOURCE,
                    OK,
                    records=len(disclosures),
                    files=[ctx.rel(saved), "kr/dart_disclosures.csv"],
                    detail=f"최근 1년 공시 {len(disclosures)}건",
                )
            )
        else:
            items.append(
                ItemResult(
                    "dart_disclosures",
                    ITEMS_META["dart_disclosures"],
                    SOURCE,
                    EMPTY,
                    detail=f"최근 1년 공시 목록 없음 (status={status})",
                )
            )
    except Exception as exc:
        items.append(
            ItemResult("dart_disclosures", ITEMS_META["dart_disclosures"], SOURCE, EMPTY, detail=redact_secrets(str(exc)))
        )

    return items
