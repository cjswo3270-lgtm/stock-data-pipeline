"""미국 공시 원문 수집 (SEC EDGAR 공식 무료 API).

- User-Agent 헤더에 SEC_CONTACT_EMAIL 을 넣어 403 을 방지한다.
- 외국발행인(FPI: 20-F/40-F 제출, 캐나다 등)은 10-K/10-Q 대신 20-F/6-K 를 정상으로 처리한다.
  (문서가 작아도 정상이며, 실패로 보지 않는다.)
- 10-K / 20-F 의 Risk Factors 섹션을 추출한다 (10-K: Item 1A, 20-F: Item 3.D).
"""

from __future__ import annotations

import html as html_lib
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..config import HTTP_TIMEOUT, SEC_MIN_INTERVAL_SECONDS, VERSION
from ..http_utils import FetchError, get_json as http_get_json, get_text as http_get_text
from ..models import EMPTY, OK, SKIPPED, ItemResult
from ..utils import redact_secrets
from .base import CollectContext

SOURCE = "SEC EDGAR"

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

ANNUAL_FORMS = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}
QUARTERLY_FORMS = {"10-Q", "10-Q/A"}
INTERIM_FORMS = {"6-K", "6-K/A"}
FPI_ANNUAL_FORMS = {"20-F", "20-F/A", "40-F", "40-F/A"}

MAX_DOC_CHARS = 3_000_000
MAX_RISK_CHARS = 400_000

ITEMS_META = {
    "sec_company": "SEC 기업 메타데이터 (CIK·SIC·거래소)",
    "sec_recent_filings": "SEC 최근 공시 목록",
    "sec_annual_report": "연차보고서 원문 (10-K / FPI 20-F)",
    "sec_quarterly_report": "분기보고서 원문 (10-Q / FPI 6-K)",
    "sec_risk_factors": "Risk Factors 섹션",
}


def build_user_agent(contact_email: str) -> str:
    contact = (contact_email or "").strip()
    if not contact:
        raise ValueError("SEC_CONTACT_EMAIL 이 설정되지 않았습니다")
    return f"stock-data-pipeline/{VERSION} ({contact})"


@dataclass
class FilingRef:
    form: str
    accession: str
    filing_date: str
    report_date: str
    primary_document: str
    description: str = ""

    @property
    def accession_nodash(self) -> str:
        return self.accession.replace("-", "")

    @property
    def archive_url(self) -> str:
        return ARCHIVE_URL.format(
            cik="{cik}", accession=self.accession_nodash, document=self.primary_document.lstrip("/")
        )


@dataclass
class ReportingProfile:
    """최근 공시로 판별한 보고자 유형."""

    is_fpi: bool
    annual_kind: str  # "10-K" | "20-F"
    annual: FilingRef | None
    quarterly: FilingRef | None
    interim: FilingRef | None


def parse_company_tickers(data: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, dict) and value.get("ticker"):
                try:
                    cik = int(value.get("cik_str"))
                except Exception:
                    continue
                out[str(value["ticker"]).upper()] = {"cik": cik, "title": value.get("title", "")}
    return out


def recent_filings(submissions: dict[str, Any]) -> list[FilingRef]:
    """submissions JSON 의 filings.recent 배열을 FilingRef 목록으로 (최신순)."""
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    accessions = recent.get("accessionNumber") or []
    dates = recent.get("filingDate") or []
    report_dates = recent.get("reportDate") or []
    docs = recent.get("primaryDocument") or []
    descs = recent.get("primaryDocDescription") or []
    n = min(len(forms), len(accessions), len(dates))
    out: list[FilingRef] = []
    for i in range(n):
        out.append(
            FilingRef(
                form=str(forms[i]).strip(),
                accession=str(accessions[i]).strip(),
                filing_date=str(dates[i]).strip(),
                report_date=str(report_dates[i]).strip() if i < len(report_dates) else "",
                primary_document=str(docs[i]).strip() if i < len(docs) else "",
                description=str(descs[i]).strip() if i < len(descs) else "",
            )
        )
    out.sort(key=lambda f: f.filing_date, reverse=True)
    return out


def _latest(filings: list[FilingRef], forms: set[str]) -> FilingRef | None:
    for f in filings:  # latest first
        if f.form.upper() in forms:
            return f
    return None


def detect_reporting_profile(submissions: dict[str, Any]) -> ReportingProfile:
    """10-K/10-Q 보고사와 20-F/40-F(FPI) 보고사를 구분한다."""
    filings = recent_filings(submissions)
    annual = _latest(filings, ANNUAL_FORMS)
    quarterly = _latest(filings, QUARTERLY_FORMS)
    interim = _latest(filings, INTERIM_FORMS)
    is_fpi = bool(annual and annual.form.upper() in FPI_ANNUAL_FORMS)
    if annual is None:
        # 최근 목록에 연차보고서가 없을 때: 20-F/40-F 이력이 있거나, 10-K 없이 6-K 만 있으면 FPI 로 본다.
        has_fpi = any(f.form.upper() in FPI_ANNUAL_FORMS for f in filings)
        has_10k = any(f.form.upper() in {"10-K", "10-K/A"} for f in filings)
        is_fpi = has_fpi or (not has_10k and any(f.form.upper() in INTERIM_FORMS for f in filings))
    annual_kind = "20-F" if is_fpi else "10-K"
    return ReportingProfile(
        is_fpi=is_fpi,
        annual_kind=annual_kind,
        annual=annual,
        quarterly=quarterly,
        interim=interim,
    )


# ---------------------------------------------------------------------------
# HTML -> 텍스트 / Risk Factors 섹션 추출
# ---------------------------------------------------------------------------
_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_BLOCK_END_RE = re.compile(r"(?i)</(p|div|tr|li|h[1-6]|table|section|article)\s*>|<br\s*/?>")
_TAG_RE = re.compile(r"(?s)<[^>]+>")


def html_to_text(html: str) -> str:
    text = _SCRIPT_STYLE_RE.sub(" ", html or "")
    text = _BLOCK_END_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = html_lib.unescape(text)
    text = text.replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def _find_section(
    text: str,
    start_patterns: list[str],
    end_patterns: list[str],
    *,
    max_chars: int = MAX_RISK_CHARS,
) -> str | None:
    """여러 번 나오는 제목(목차 + 본문) 중 가장 긴 섹션을 고른다.

    10-K/20-F 앞부분의 목차(Table of Contents)에 같은 제목이 먼저 나와도,
    본문의 실제 섹션(길이가 긴 것)을 선택하기 위함이다.
    """
    best: str | None = None
    compiled_ends = [re.compile(p) for p in end_patterns]
    for pat in start_patterns:
        for m in re.finditer(pat, text):
            tail = text[m.start() :]
            end_pos = None
            for rx in compiled_ends:
                em = rx.search(tail, pos=len(m.group(0)))
                if em and (end_pos is None or em.start() < end_pos):
                    end_pos = em.start()
            section = (tail[:end_pos] if end_pos else tail).strip()
            if not section:
                continue
            if best is None or len(section) > len(best):
                best = section
    if best is None:
        return None
    if len(best) > max_chars:
        best = best[:max_chars] + "\n\n… (이하 생략 — 원문 전체는 연차보고서 파일 참고)"
    return best


_RISK_START_10K = [
    r"(?im)^[ \t]*item[ \t]*1a[ \t]*[\.\-–—:]?[ \t]*risk[ \t]*factors[^\n]*",
]
_RISK_END_10K = [
    r"(?im)^[ \t]*item[ \t]*1b\b",
    r"(?im)^[ \t]*item[ \t]*1c\b",
    r"(?im)^[ \t]*item[ \t]*2[ \t]*[\.\-–—:]",
    r"(?im)^[ \t]*item[ \t]*2\b[ \t]*[\.\-–—:]*[ \t]*properties",
]
_RISK_START_20F = [
    r"(?im)^[ \t]*(?:item[ \t]*)?3[ \t]*[\.\-]?[ \t]*d[ \t]*[\.\-–—:]?[ \t]*risk[ \t]*factors[^\n]*",
]
_RISK_END_20F = [
    r"(?im)^[ \t]*item[ \t]*3[ \t]*[\.\-]?[ \t]*e\b",
    r"(?im)^[ \t]*item[ \t]*3[ \t]*[\.\-]?[ \t]*f\b",
    r"(?im)^[ \t]*item[ \t]*4[ \t]*[\.\-–—:]*[ \t]*information[ \t]*on[ \t]*the[ \t]*company[^\n]*",
    r"(?im)^[ \t]*item[ \t]*4\b[ \t]*[\.\-–—:]",
]


def extract_risk_factors(text: str, *, is_fpi: bool = False, form: str = "") -> str | None:
    """연차보고서 텍스트에서 Risk Factors 섹션만 뽑는다.

    - 10-K: Item 1A. Risk Factors ~ Item 1B/2
    - 20-F: Item 3.D. Risk Factors ~ Item 3.E/F 또는 Item 4
    """
    if not text:
        return None
    form_upper = (form or "").upper()
    order: list[tuple[list[str], list[str]]] = []
    if is_fpi or "20-F" in form_upper or "40-F" in form_upper:
        order.append((_RISK_START_20F, _RISK_END_20F))
    order.append((_RISK_START_10K, _RISK_END_10K))
    if not (is_fpi or "20-F" in form_upper or "40-F" in form_upper):
        order.append((_RISK_START_20F, _RISK_END_20F))
    for starts, ends in order:
        section = _find_section(text, starts, ends)
        if section:
            return section
    return None


# ---------------------------------------------------------------------------
# 수집기
# ---------------------------------------------------------------------------
def _all_skipped(detail: str) -> list[ItemResult]:
    return [
        ItemResult(key=k, label=v, source=SOURCE, status=SKIPPED, detail=detail)
        for k, v in ITEMS_META.items()
    ]


def _all_empty(detail: str) -> list[ItemResult]:
    return [ItemResult(key=k, label=v, source=SOURCE, status=EMPTY, detail=detail) for k, v in ITEMS_META.items()]


def collect_us_sec(
    ctx: CollectContext,
    *,
    fetch_json_fn: Callable[..., Any] | None = None,
    fetch_text_fn: Callable[..., str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[ItemResult]:
    fetch_json = fetch_json_fn or http_get_json
    fetch_text = fetch_text_fn or http_get_text

    if not (ctx.sec_contact_email or "").strip():
        return _all_skipped("SEC_CONTACT_EMAIL 미설정 → SEC EDGAR 호출 생략 (이메일 Secret 등록 후 수집)")

    try:
        headers = {"User-Agent": build_user_agent(ctx.sec_contact_email), "Accept-Encoding": "gzip, deflate"}
    except ValueError as exc:  # pragma: no cover - 위에서 이미 검사
        return _all_skipped(str(exc))

    timeout = ctx.http_timeout or HTTP_TIMEOUT
    items: list[ItemResult] = []
    ticker = ctx.ticker

    # --- 1. 티커 -> CIK ----------------------------------------------------
    try:
        tickers_map = ctx.cache.get("sec_company_tickers")
        if tickers_map is None:
            raw = fetch_json(TICKERS_URL, headers=headers, timeout=timeout)
            tickers_map = parse_company_tickers(raw)
            ctx.cache["sec_company_tickers"] = tickers_map
        sleep_fn(SEC_MIN_INTERVAL_SECONDS)
    except Exception as exc:
        return _all_empty(f"SEC 티커 목록 조회 실패: {redact_secrets(str(exc))}")

    entry = tickers_map.get(ticker.upper())
    if not entry:
        # yfinance 표기(BRK-B)와 SEC 표기(BRK-B)가 다를 수 있어 '.'/' ' 변형도 시도한다.
        for alt in (ticker.upper().replace(".", "-"), ticker.upper().replace("-", ".")):
            entry = tickers_map.get(alt)
            if entry:
                break
    if not entry:
        return _all_empty(f"SEC EDGAR 티커 목록에서 CIK를 찾지 못함 ({ticker}) — 비상장·오타·외국 전용 티커 가능")

    cik = int(entry["cik"])

    # --- 2. submissions ----------------------------------------------------
    try:
        submissions = fetch_json(SUBMISSIONS_URL.format(cik=cik), headers=headers, timeout=timeout)
        sleep_fn(SEC_MIN_INTERVAL_SECONDS)
    except Exception as exc:
        detail = redact_secrets(str(exc))
        if "403" in detail:
            detail = "HTTP 403: SEC EDGAR 접근 거부 — SEC_CONTACT_EMAIL(User-Agent) 값을 확인하세요"
        return _all_empty(f"SEC submissions 조회 실패: {detail}")

    p = ctx.write_json("sec/submissions.json", submissions)
    company = {
        "cik": cik,
        "name": submissions.get("name", entry.get("title", "")),
        "tickers": submissions.get("tickers", []),
        "exchanges": submissions.get("exchanges", []),
        "sic": submissions.get("sic", ""),
        "sicDescription": submissions.get("sicDescription", ""),
        "entityType": submissions.get("entityType", ""),
        "fiscalYearEnd": submissions.get("fiscalYearEnd", ""),
        "stateOfIncorporation": submissions.get("stateOfIncorporation", ""),
        "category": submissions.get("category", ""),
        "formerlyNames": (submissions.get("formerNames") or [])[:5],
        "sec_url": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type=&dateb=&owner=include&count=40",
    }
    p2 = ctx.write_json("sec/company.json", company)
    items.append(
        ItemResult(
            "sec_company",
            ITEMS_META["sec_company"],
            SOURCE,
            OK,
            records=1,
            files=[ctx.rel(p), ctx.rel(p2)],
            detail=f"CIK {cik:010d} · {company['name']} · SIC {company['sic']} {company['sicDescription']}",
        )
    )

    filings = recent_filings(submissions)
    if filings:
        recent_payload = [
            {
                "form": f.form,
                "filingDate": f.filing_date,
                "reportDate": f.report_date,
                "accessionNumber": f.accession,
                "primaryDocument": f.primary_document,
                "description": f.description,
                "url": (
                    f"https://www.sec.gov/Archives/edgar/data/{cik}/{f.accession_nodash}/" + f.primary_document
                    if f.primary_document
                    else f"https://www.sec.gov/Archives/edgar/data/{cik}/{f.accession_nodash}/"
                ),
            }
            for f in filings[:30]
        ]
        p3 = ctx.write_json("sec/recent_filings.json", recent_payload)
        items.append(
            ItemResult(
                "sec_recent_filings",
                ITEMS_META["sec_recent_filings"],
                SOURCE,
                OK,
                records=len(recent_payload),
                files=[ctx.rel(p3)],
            )
        )
    else:
        items.append(
            ItemResult("sec_recent_filings", ITEMS_META["sec_recent_filings"], SOURCE, EMPTY, detail="최근 공시 목록 비어 있음")
        )

    profile = detect_reporting_profile(submissions)
    sec_facts: dict[str, Any] = {
        "cik": cik,
        "company_name": company["name"],
        "is_fpi": profile.is_fpi,
        "annual_form": profile.annual.form if profile.annual else "",
        "annual_filing_date": profile.annual.filing_date if profile.annual else "",
    }
    ctx.facts["sec"] = sec_facts

    def _fetch_document(filing: FilingRef, relpath_prefix: str, label: str, key: str) -> ItemResult:
        if not filing.primary_document:
            return ItemResult(key, label, SOURCE, EMPTY, detail=f"{filing.form} {filing.filing_date}: primaryDocument 정보 없음")
        url = ARCHIVE_URL.format(cik=cik, accession=filing.accession_nodash, document=filing.primary_document.lstrip("/"))
        try:
            raw_text = fetch_text(url, headers=headers, timeout=timeout)
            sleep_fn(SEC_MIN_INTERVAL_SECONDS)
        except Exception as exc:
            return ItemResult(key, label, SOURCE, EMPTY, detail=redact_secrets(str(exc)))
        plain = html_to_text(raw_text)
        truncated = False
        if len(plain) > MAX_DOC_CHARS:
            plain = plain[:MAX_DOC_CHARS]
            truncated = True
        relpath = f"{relpath_prefix}/{filing.form.replace('/', '-')}_{filing.filing_date}.txt"
        saved = ctx.write_text(relpath, plain)
        return ItemResult(
            key,
            label,
            SOURCE,
            OK,
            records=len(plain),
            files=[ctx.rel(saved)],
            detail=f"{filing.form} {filing.filing_date} · 원문 {len(plain):,}자" + (" (용량 제한으로 일부 생략)" if truncated else ""),
            meta={"url": url, "truncated": truncated},
        )

    annual_plain = ""
    # --- 3. 연차보고서 (10-K 또는 FPI 20-F) --------------------------------
    if profile.annual is not None:
        annual_item = _fetch_document(profile.annual, "sec/annual", ITEMS_META["sec_annual_report"], "sec_annual_report")
        if profile.is_fpi:
            note = f"FPI: {profile.annual.form} 제출 (10-K 없음은 정상)"
            annual_item.detail = f"{note} · {annual_item.detail}" if annual_item.detail else note
            annual_item.meta["is_fpi"] = True
        items.append(annual_item)
        if annual_item.status == OK and annual_item.files:
            try:
                annual_plain = (ctx.bundle_dir / annual_item.files[0]).read_text(encoding="utf-8")
            except Exception:  # pragma: no cover
                annual_plain = ""
        ctx.write_json(
            "sec/annual_meta.json",
            {
                "form": profile.annual.form,
                "filingDate": profile.annual.filing_date,
                "reportDate": profile.annual.report_date,
                "accessionNumber": profile.annual.accession,
                "primaryDocument": profile.annual.primary_document,
                "is_fpi": profile.is_fpi,
                "archive_url": ARCHIVE_URL.format(
                    cik=cik, accession=profile.annual.accession_nodash, document=profile.annual.primary_document.lstrip("/")
                ),
                "text_chars": len(annual_plain),
            },
        )
        sec_facts["annual_url"] = ARCHIVE_URL.format(
            cik=cik, accession=profile.annual.accession_nodash, document=profile.annual.primary_document.lstrip("/")
        )
    else:
        items.append(
            ItemResult(
                "sec_annual_report",
                ITEMS_META["sec_annual_report"],
                SOURCE,
                EMPTY,
                detail="최근 공시 목록에 10-K/20-F 연차보고서 없음",
            )
        )

    # --- 4. 분기/중간 보고서 ----------------------------------------------
    if profile.is_fpi:
        if profile.interim is not None:
            q_item = _fetch_document(profile.interim, "sec/quarterly", ITEMS_META["sec_quarterly_report"], "sec_quarterly_report")
            if q_item.status == OK:
                q_item.detail = f"FPI: 10-Q 대신 {profile.interim.form} 임시보고 (정상) · {q_item.detail}"
            items.append(q_item)
        else:
            items.append(
                ItemResult(
                    "sec_quarterly_report",
                    ITEMS_META["sec_quarterly_report"],
                    SOURCE,
                    SKIPPED,
                    detail=f"FPI({profile.annual.form if profile.annual else '20-F'} 제출사): 10-Q 없음 — 정상 처리",
                )
            )
    elif profile.quarterly is not None:
        q_item = _fetch_document(profile.quarterly, "sec/quarterly", ITEMS_META["sec_quarterly_report"], "sec_quarterly_report")
        items.append(q_item)
    else:
        items.append(
            ItemResult(
                "sec_quarterly_report",
                ITEMS_META["sec_quarterly_report"],
                SOURCE,
                EMPTY,
                detail="최근 공시 목록에 10-Q 없음",
            )
        )

    # --- 5. Risk Factors ---------------------------------------------------
    is_fpi = profile.is_fpi
    form_str = profile.annual.form if profile.annual else ("20-F" if is_fpi else "10-K")
    rf = extract_risk_factors(annual_plain, is_fpi=is_fpi, form=form_str) if annual_plain else None
    if rf:
        saved = ctx.write_text("sec/risk_factors.txt", rf)
        note = "20-F Item 3.D" if is_fpi else "10-K Item 1A"
        items.append(
            ItemResult(
                "sec_risk_factors",
                ITEMS_META["sec_risk_factors"],
                SOURCE,
                OK,
                records=len(rf),
                files=[ctx.rel(saved)],
                detail=f"{note}에서 추출 · {len(rf):,}자",
            )
        )
        sec_facts["risk_factors_chars"] = len(rf)
    else:
        reason = "연차보고서 원문이 없어 추출 불가" if not annual_plain else "Risk Factors 섹션을 찾지 못함 (원문 형식 차이 가능)"
        items.append(ItemResult("sec_risk_factors", ITEMS_META["sec_risk_factors"], SOURCE, EMPTY, detail=reason))

    ctx.facts["sec"] = sec_facts
    return items
