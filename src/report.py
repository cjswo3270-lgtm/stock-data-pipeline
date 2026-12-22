"""티커별 manifest.json / report.md (사람·클로드가 읽는 한국어 리포트)."""

from __future__ import annotations

from typing import Any

from .models import EMPTY, OK, SKIPPED


def _fmt_num(v: Any) -> str:
    if v is None:
        return "-"
    try:
        f = float(v)
    except Exception:
        return str(v)
    a = abs(f)
    if a >= 1e12:
        return f"{f / 1e12:.2f}조"
    if a >= 1e8:
        return f"{f / 1e8:.2f}억"
    if a >= 1e4:
        return f"{f:,.0f}"
    if a == int(a):
        return f"{int(a):,}"
    return f"{f:,.2f}"


def _fmt_money(v: Any, currency: str = "") -> str:
    """통화별 금액 포맷: USD 는 T/B/M, KRW 는 조/억원."""
    if v is None:
        return "-"
    try:
        f = float(v)
    except Exception:
        return str(v)
    a = abs(f)
    cur = (currency or "").upper()
    if cur == "USD":
        if a >= 1e12:
            return f"${f / 1e12:,.2f}T"
        if a >= 1e9:
            return f"${f / 1e9:,.2f}B"
        if a >= 1e6:
            return f"${f / 1e6:,.2f}M"
        return f"${f:,.2f}"
    if cur == "KRW":
        if a >= 1e12:
            return f"{f / 1e12:,.2f}조원"
        if a >= 1e8:
            return f"{f / 1e8:,.2f}억원"
        return f"{f:,.0f}원"
    return _fmt_num(v)


def _fmt_pct(v: Any) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v):+.2f}%"
    except Exception:
        return str(v)


def _md_escape(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def render_report(meta: dict[str, Any], items: list[Any], validation: dict[str, Any], facts: dict[str, Any]) -> str:
    """티커 번들용 한국어 Markdown 리포트."""
    lines: list[str] = []
    name = facts.get("name") or meta.get("ticker")
    lines.append(f"# {meta.get('ticker')} — {name} ({meta.get('market')} · {meta.get('sector')})")
    lines.append("")
    lines.append(f"- 생성 시각: `{meta.get('generated_at', '')}`")
    lines.append(f"- 파이프라인 버전: `{meta.get('pipeline_version', '')}`")
    lines.append(f"- 최소 데이터 검증: {'✅ 통과' if validation.get('ok') else '⛔ 제외'}")
    if not validation.get("ok"):
        for r in validation.get("reasons", []):
            lines.append(f"  - {r}")
    lines.append("")

    # 1. 수집 요약
    ok = sum(1 for i in items if i.status == OK)
    empty = sum(1 for i in items if i.status == EMPTY)
    skipped = sum(1 for i in items if i.status == SKIPPED)
    total = ok + empty
    pct = (ok / total * 100.0) if total else 0.0
    lines.append("## 1. 수집 요약")
    lines.append("")
    lines.append(f"**수집 성공/빈 항목 비율: {ok}/{total} ({pct:.1f}%)** — 빈 항목 {empty}개 · 건너뜀 {skipped}개")
    lines.append("")
    lines.append("| 항목 key | 항목 | 출처 | 상태 | 건수 | 파일/메모 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    status_kr = {OK: "✅", EMPTY: "❌ 빈 항목", SKIPPED: "⏭️ 건너뜀"}
    for it in items:
        note = "; ".join(it.files) if it.files else (it.detail or "")
        detail = _md_escape(it.detail)
        lines.append(
            f"| `{it.key}` | {_md_escape(it.label)} | {_md_escape(it.source)} | {status_kr.get(it.status, it.status)} | "
            f"{it.records} | {_md_escape(note)}{(' — ' + detail) if detail and it.files else ''} |"
        )
    lines.append("")

    # 2. 기업 개요
    lines.append("## 2. 기업 개요")
    lines.append("")
    lines.append(f"- 이름: {name}")
    if facts.get("exchange"):
        lines.append(f"- 거래소: {facts.get('exchange')}")
    if facts.get("currency"):
        lines.append(f"- 통화: {facts.get('currency')}")
    if facts.get("industry"):
        lines.append(f"- 업종: {facts.get('industry')}")
    sec = facts.get("sec") or {}
    if sec:
        lines.append(f"- SEC CIK: {sec.get('cik')} · 연차보고서: {sec.get('annual_form', '')} {sec.get('annual_filing_date', '')}")
        if sec.get("is_fpi"):
            lines.append("- 보고자 유형: **FPI(외국발행인)** — 10-K/10-Q 대신 20-F 제출 (정상)")
    dart = facts.get("dart") or {}
    if dart:
        lines.append(f"- OpenDART corp_code: {dart.get('corp_code')} ({dart.get('corp_name', '')})")
    if facts.get("business_summary"):
        lines.append("")
        summary_text = str(facts["business_summary"]).strip().replace("\n", " ")
        if len(summary_text) > 1500:
            summary_text = summary_text[:1500].rstrip() + " …"
        lines.append("> " + summary_text)
    lines.append("")

    currency = str(facts.get("currency") or ("KRW" if facts.get("dart") else ""))

    # 3. 시세·밸류에이션
    ps = facts.get("price_summary") or {}
    val = facts.get("valuation") or {}
    if ps or val:
        lines.append("## 3. 시세·밸류에이션")
        lines.append("")
        if ps:
            lines.append("| 지표 | 값 |")
            lines.append("| --- | --- |")
            lines.append(f"| 마지막 종가 ({ps.get('last_date', '-')}) | {_fmt_money(ps.get('last_close'), currency)} |")
            lines.append(f"| 52주 고가 / 저가 | {_fmt_money(ps.get('high_52w'), currency)} / {_fmt_money(ps.get('low_52w'), currency)} |")
            lines.append(f"| 수익률 1개월 / 3개월 / 6개월 | {_fmt_pct(ps.get('return_1m_pct'))} / {_fmt_pct(ps.get('return_3m_pct'))} / {_fmt_pct(ps.get('return_6m_pct'))} |")
            lines.append(f"| 수익률 1년 / 3년 | {_fmt_pct(ps.get('return_1y_pct'))} / {_fmt_pct(ps.get('return_3y_pct'))} |")
            if ps.get("volatility_1y_pct") is not None:
                lines.append(f"| 변동성(연환산, 1년) | {ps.get('volatility_1y_pct')}% |")
            if ps.get("max_drawdown_pct") is not None:
                lines.append(f"| 최대 낙폭 | {ps.get('max_drawdown_pct')}% |")
            lines.append("")
        if val:
            keys = [
                ("marketCap", "시가총액", True),
                ("enterpriseValue", "기업가치(EV)", True),
                ("trailingPE", "PER (TTM)", False),
                ("forwardPE", "선행 PER", False),
                ("priceToBook", "PBR", False),
                ("priceToSalesTrailing12Months", "PSR", False),
                ("enterpriseToEbitda", "EV/EBITDA", False),
                ("dividendYield", "배당수익률", False),
                ("beta", "베타", False),
                ("trailingEps", "EPS (TTM)", False),
                ("per", "PER (네이버)", False),
                ("eps", "EPS (네이버)", False),
                ("pbr", "PBR (네이버)", False),
                ("marketValue", "시가총액 (네이버)", True),
                ("high52", "52주 고가 (네이버)", True),
                ("low52", "52주 저가 (네이버)", True),
            ]
            shown = [(label, val.get(k), is_money) for k, label, is_money in keys if val.get(k) is not None]
            if shown:
                lines.append("| 밸류에이션 | 값 |")
                lines.append("| --- | --- |")
                for label, v, is_money in shown:
                    lines.append(f"| {label} | {_fmt_money(v, currency) if is_money else _fmt_num(v)} |")
                lines.append("")

    # 4. 재무 하이라이트
    hl = facts.get("financial_highlights") or []
    if hl:
        lines.append("## 4. 재무 하이라이트")
        lines.append("")
        if isinstance(hl[0], dict) and "period" in hl[0] and ("key" not in hl[0]):
            money = lambda v: _fmt_money(v, currency)  # noqa: E731
            lines.append("| 기간 | 매출 | 영업이익 | 순이익 | EPS(희석) | 자산총계 | 자본총계 | 영업현금흐름 | FCF |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            for r in hl:
                lines.append(
                    f"| {r.get('period')} | {money(r.get('revenue'))} | {money(r.get('operating_income'))} | "
                    f"{money(r.get('net_income'))} | {_fmt_num(r.get('eps_diluted'))} | {money(r.get('total_assets'))} | "
                    f"{money(r.get('total_equity'))} | {money(r.get('operating_cash_flow'))} | {money(r.get('free_cash_flow'))} |"
                )
        else:
            lines.append("| 계정 | 값 | 구분 |")
            lines.append("| --- | --- | --- |")
            for r in hl:
                unit = str(r.get("unit") or "")
                lines.append(
                    f"| {r.get('account_nm', r.get('key'))} | {_fmt_money(r.get('value'), unit)} | {r.get('period', '')} ({r.get('fs_div', '')}) |"
                )
        lines.append("")

    # 5. 공시·원문
    lines.append("## 5. 공시·원문 파일")
    lines.append("")
    showed_source = False
    if sec:
        if sec.get("annual_url"):
            lines.append(f"- 연차보고서 원문: {sec.get('annual_url')}")
            showed_source = True
        if sec.get("risk_factors_chars"):
            lines.append(f"- Risk Factors: `sec/risk_factors.txt` ({sec.get('risk_factors_chars'):,}자)")
            showed_source = True
    if dart.get("disclosures_count") is not None:
        lines.append(f"- OpenDART 최근 1년 공시: {dart.get('disclosures_count')}건 (`kr/dart_disclosures.csv`)")
        showed_source = True
    if facts.get("trade"):
        t = facts["trade"]
        lines.append(f"- 관세청 수출입 (HS {t.get('hs')} {t.get('label', '')}): {t.get('rows')}행 (`trade/trade_exports.csv`)")
        showed_source = True
    if not showed_source:
        lines.append("- 수집된 공시·원문 파일 없음 (미국: `SEC_CONTACT_EMAIL`, 한국: `DART_API_KEY` Secret 설정 확인)")
    lines.append("")
    lines.append("전체 파일 목록은 같은 ZIP 안의 `manifest.json` 을 참고하세요.")
    lines.append("")

    # 6. 한계·주의
    lines.append("## 6. 데이터 한계·주의")
    lines.append("")
    if empty:
        lines.append("- 아래 항목은 403·타임아웃·데이터 없음으로 비어 있습니다. 나머지 항목으로 분석하되 해당 항목은 근거에서 제외하세요:")
        for it in items:
            if it.status == EMPTY:
                lines.append(f"  - `{it.key}` {it.label}: {it.detail}")
    else:
        lines.append("- 빈 항목 없이 모두 수집되었습니다.")
    if skipped:
        lines.append("- 건너뜀(선택 항목·키 미설정·해당 없음):")
        for it in items:
            if it.status == SKIPPED:
                lines.append(f"  - `{it.key}` {it.label}: {it.detail}")
    lines.append("- 모든 데이터는 공개 무료 소스에서 수집한 참고 자료이며 투자 조언이 아닙니다. 수치는 원문과 대조해 확인하세요.")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"
