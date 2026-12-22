import io
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.collectors.base import CollectContext  # noqa: E402
from src.collectors.kr_dart import collect_kr_dart, extract_dart_highlights, parse_corp_code_zip  # noqa: E402
from src.collectors.kr_price import (  # noqa: E402
    collect_kr_price,
    parse_naver_frgn_html,
    parse_naver_number,
    parse_naver_quote,
    parse_naver_sise_json,
    parse_naver_trend,
)
from src.collectors.kr_trade import collect_kr_trade, parse_trade_response  # noqa: E402
from src.http_utils import FetchError  # noqa: E402
from src.utils import redact_secrets, safe_url  # noqa: E402

NAVER_BASIC_SAMPLE = {
    "itemCode": "005930",
    "stockName": "삼성전자",
    "closePrice": "177,600",
    "compareToPreviousClosePrice": "-8,000",
    "fluctuationsRatio": "-4.31",
    "marketStatus": "CLOSE",
    "localTradedAt": "2026-12-22T20:13:18+09:00",
    "stockExchangeName": "KOSPI",
}

NAVER_INTEGRATION_SAMPLE = {
    "itemCode": "005930",
    "stockName": "삼성전자",
    "totalInfos": [
        {"code": "lastClosePrice", "key": "전일", "value": "185,600"},
        {"code": "openPrice", "key": "시가", "value": "183,000"},
        {"code": "highPrice", "key": "고가", "value": "185,600"},
        {"code": "lowPrice", "key": "저가", "value": "177,500"},
        {"code": "accumulatedTradingVolume", "key": "거래량", "value": "22,666,617"},
        {"code": "accumulatedTradingValue", "key": "대금", "value": "4조 892억"},
        {"code": "marketValue", "key": "시총", "value": "1,038조 2,991억"},
        {"code": "foreignRate", "key": "외인소진율", "value": "45.59%"},
        {"code": "highPriceOf52Weeks", "key": "52주 최고", "value": "380,000"},
        {"code": "lowPriceOf52Weeks", "key": "52주 최저", "value": "110,400"},
        {"code": "per", "key": "PER", "value": "5.58배", "valueDesc": "2026.09."},
        {"code": "eps", "key": "EPS", "value": "31,809원", "valueDesc": "2026.09."},
        {"code": "pbr", "key": "PBR", "value": "1.91배", "valueDesc": "2026.09."},
        {"code": "bps", "key": "BPS", "value": "92,903원", "valueDesc": "2026.09."},
        {"code": "dividendYieldRatio", "key": "배당수익률", "value": "3.19%", "valueDesc": "2025.12."},
        {"code": "dividend", "key": "주당배당금", "value": "5,913원", "valueDesc": "2025.12."},
    ],
}

NAVER_TREND_SAMPLE = [
    {
        "itemCode": "005930",
        "bizdate": "20261221",
        "foreignerPureBuyQuant": "-1,806,888",
        "foreignerHoldRatio": "45.59%",
        "organPureBuyQuant": "+3,037,842",
        "individualPureBuyQuant": "-1,112,344",
        "closePrice": "186,200",
        "compareToPreviousClosePrice": "8,100",
        "accumulatedTradingVolume": "19,890,148",
    },
    {
        "itemCode": "005930",
        "bizdate": "20261218",
        "foreignerPureBuyQuant": "-388,332",
        "foreignerHoldRatio": "45.61%",
        "organPureBuyQuant": "-315,112",
        "individualPureBuyQuant": "+548,596",
        "closePrice": "177,800",
        "compareToPreviousClosePrice": "-1,200",
        "accumulatedTradingVolume": "19,108,020",
    },
]


def _corp_code_zip_bytes() -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><result>'
        "<list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name><stock_code>005930</stock_code><modify_date>20240101</modify_date></list>"
        "</result>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("CORPCODE.xml", xml)
    return buf.getvalue()


def _dart_row(sj_div: str, account_nm: str, amount: str) -> dict:
    # 실제 fnlttSinglAcntAll 응답 행에는 fs_div 필드가 없다 (요청한 구분을 코드가 채워 넣는다).
    return {
        "rcept_no": "20260310000001",
        "reprt_code": "11011",
        "bsns_year": "2025",
        "sj_div": sj_div,
        "sj_nm": "손익계산서" if sj_div == "IS" else "재무상태표",
        "account_id": "ifrs_Revenue",
        "account_nm": account_nm,
        "thstrm_nm": "제54기",
        "thstrm_amount": amount,
        "frmtrm_amount": "1",
        "bfefrmtrm_amount": "1",
        "currency": "KRW",
    }


def _ctx(tmp_path, ticker="005930"):
    b = tmp_path / ticker
    b.mkdir(parents=True, exist_ok=True)
    return CollectContext(
        ticker=ticker,
        market="KR",
        sector="반도체",
        bundle_dir=b,
        now=datetime(2026, 12, 22, tzinfo=timezone.utc),
        trade_api_key="TEST_KEY",
    )


def test_parse_corp_code_zip():
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?><result>'
        "<list><corp_code>00126380</corp_code><corp_name>삼성전자</corp_name><stock_code>005930</stock_code><modify_date>20240101</modify_date></list>"
        "<list><corp_code>00164779</corp_code><corp_name>SK하이닉스</corp_name><stock_code>000660</stock_code><modify_date>20240101</modify_date></list>"
        "<list><corp_code>99999999</corp_code><corp_name>비상장사</corp_name><stock_code> </stock_code><modify_date>20240101</modify_date></list>"
        "</result>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("CORPCODE.xml", xml)
    mapping = parse_corp_code_zip(buf.getvalue())
    assert mapping["005930"]["corp_code"] == "00126380"
    assert mapping["005930"]["corp_name"] == "삼성전자"
    assert mapping["000660"]["corp_name"] == "SK하이닉스"
    assert len(mapping) == 2  # stock_code 없는 비상장사 제외


def test_extract_dart_highlights_prefers_cfs():
    rows = [
        {"fs_div": "OFS", "account_nm": "매출액", "thstrm_amount": "1,000", "thstrm_nm": "제54기", "bsns_year": "2025"},
        {"fs_div": "CFS", "account_nm": "매출액", "thstrm_amount": "300,870,903", "thstrm_nm": "제54기", "bsns_year": "2025"},
        {"fs_div": "CFS", "account_nm": "영업이익", "thstrm_amount": "43,601,000", "thstrm_nm": "제54기", "bsns_year": "2025"},
        {"fs_div": "CFS", "account_nm": "자산총계", "thstrm_amount": "500,000,000", "thstrm_nm": "제54기", "bsns_year": "2025"},
    ]
    hl = extract_dart_highlights(rows)
    by_key = {h["key"]: h for h in hl}
    assert by_key["revenue"]["value"] == 300870903
    assert by_key["revenue"]["fs_div"] == "CFS"
    assert by_key["operating_income"]["value"] == 43601000
    assert "net_income" not in by_key


def test_collect_kr_trade_timeout_is_empty_not_crash(tmp_path):
    ctx = _ctx(tmp_path)

    def fake_fetch(url, params=None, headers=None, timeout=None, session=None):
        raise FetchError("타임아웃(15초): https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList", timeout=True)

    items = collect_kr_trade(
        ctx,
        fetch_json_fn=fake_fetch,
        hs_codes={"005930": {"hs": "8542", "label": "반도체"}},
        timeout=15,
    )
    assert len(items) == 1
    assert items[0].status == "empty"
    assert "타임아웃" in items[0].detail
    assert "15초" in items[0].detail


def test_collect_kr_trade_success_and_parse(tmp_path):
    ctx = _ctx(tmp_path)
    payload = {
        "response": {
            "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
            "body": {"items": {"item": [{"hsSgn": "8542", "expDlr": "1000", "expWgt": "5"}, {"hsSgn": "8542", "expDlr": "2000", "expWgt": "7"}]}},
        }
    }

    def fake_fetch(url, params=None, headers=None, timeout=None, session=None):
        assert params["hsSgn"] == "8542"
        assert params["serviceKey"] == "TEST_KEY"
        return payload

    items = collect_kr_trade(ctx, fetch_json_fn=fake_fetch, hs_codes={"005930": {"hs": "8542", "label": "반도체"}})
    assert items[0].status == "ok"
    assert items[0].records == 2
    assert (ctx.bundle_dir / "trade/trade_exports.csv").exists()
    assert parse_trade_response(payload) == payload["response"]["body"]["items"]["item"]


def test_collect_kr_trade_skipped_without_key_or_mapping(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.trade_api_key = ""
    items = collect_kr_trade(ctx, fetch_json_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("호출되면 안 됨")))
    assert items[0].status == "skipped" and "TRADE_API_KEY" in items[0].detail

    ctx.trade_api_key = "KEY"
    items = collect_kr_trade(ctx, fetch_json_fn=lambda *a, **k: {}, hs_codes={})
    assert items[0].status == "skipped" and "HS" in items[0].detail


def test_collect_kr_dart_prefers_cfs(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.dart_api_key = "DARTKEY"
    fin_calls = []

    def fake_bytes(url, params=None, headers=None, timeout=None, session=None):
        assert url.endswith("/api/corpCode.xml")
        return _corp_code_zip_bytes()

    def fake_json(url, params=None, headers=None, timeout=None, session=None):
        if url.endswith("/api/list.json"):
            return {"status": "000", "message": "정상", "list": []}
        assert url == "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
        fin_calls.append(dict(params))
        if params["fs_div"] == "CFS":
            return {
                "status": "000",
                "message": "정상",
                "list": [
                    _dart_row("IS", "매출액", "300,870,903"),
                    _dart_row("IS", "영업이익", "43,601,000"),
                ],
            }
        raise AssertionError("CFS 가 성공하면 OFS 를 호출하면 안 됩니다")

    items = collect_kr_dart(ctx, fetch_bytes_fn=fake_bytes, fetch_json_fn=fake_json)
    by_key = {i.key: i for i in items}
    assert by_key["dart_financials_annual"].status == "ok"
    assert by_key["dart_financials_annual"].detail.endswith("· CFS")
    assert by_key["dart_financials_quarterly"].status == "ok"
    assert fin_calls and all(c["fs_div"] == "CFS" for c in fin_calls)
    assert fin_calls[0]["bsns_year"] == "2025" and fin_calls[0]["reprt_code"] == "11011"
    assert fin_calls[0]["corp_code"] == "00126380" and fin_calls[0]["crtfc_key"] == "DARTKEY"
    annual_csv = (ctx.bundle_dir / "kr/dart_financials_annual.csv").read_text(encoding="utf-8-sig")
    assert ",CFS," in annual_csv
    assert ctx.facts["dart"]["annual_fs_div"] == "CFS"


def test_collect_kr_dart_falls_back_to_ofs_on_013(tmp_path):
    ctx = _ctx(tmp_path)
    ctx.dart_api_key = "DARTKEY"
    fin_calls = []

    def fake_bytes(url, params=None, headers=None, timeout=None, session=None):
        return _corp_code_zip_bytes()

    def fake_json(url, params=None, headers=None, timeout=None, session=None):
        if url.endswith("/api/list.json"):
            return {
                "status": "000",
                "message": "정상",
                "list": [
                    {
                        "corp_name": "삼성전자",
                        "report_nm": "사업보고서",
                        "rcept_no": "20260310000001",
                        "rcept_dt": "20260310",
                        "flr_nm": "삼성전자",
                        "corp_cls": "Y",
                    }
                ],
            }
        assert url == "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
        fin_calls.append(dict(params))
        if params["fs_div"] == "CFS":
            return {"status": "013", "message": "조회된 데이타가 없습니다."}
        return {
            "status": "000",
            "message": "정상",
            "list": [
                _dart_row("IS", "매출액", "300,870,903"),
                _dart_row("IS", "영업이익", "43,601,000"),
                _dart_row("BS", "자산총계", "500,000,000"),
            ],
        }

    items = collect_kr_dart(ctx, fetch_bytes_fn=fake_bytes, fetch_json_fn=fake_json)
    by_key = {i.key: i for i in items}
    assert by_key["dart_company"].status == "ok"
    assert by_key["dart_financials_annual"].status == "ok"
    assert "OFS" in by_key["dart_financials_annual"].detail
    assert by_key["dart_financials_quarterly"].status == "ok"
    assert by_key["dart_disclosures"].status == "ok"
    # 기간별로 CFS 먼저 → 013 → OFS 폴백 순서
    assert fin_calls[0]["fs_div"] == "CFS" and fin_calls[1]["fs_div"] == "OFS"
    assert fin_calls[0]["bsns_year"] == "2025" and fin_calls[0]["reprt_code"] == "11011"
    annual_csv = (ctx.bundle_dir / "kr/dart_financials_annual.csv").read_text(encoding="utf-8-sig")
    assert "fs_div" in annual_csv and ",OFS," in annual_csv
    hl = {h["key"]: h for h in ctx.facts["financial_highlights"]}
    assert hl["revenue"]["value"] == 300870903
    assert hl["operating_income"]["value"] == 43601000
    assert hl["revenue"]["fs_div"] == "OFS"


def test_parse_naver_number():
    assert parse_naver_number("1,038조 2,991억") == 1038 * 10**12 + 2991 * 10**8
    assert parse_naver_number("+3,037,842") == 3037842.0
    assert parse_naver_number("-1,806,888") == -1806888.0
    assert parse_naver_number("5.58배") == 5.58
    assert parse_naver_number("45.59%") == 45.59
    assert parse_naver_number("31,809원") == 31809.0
    assert parse_naver_number("-") is None
    assert parse_naver_number(None) is None


def test_parse_naver_quote_from_mobile_api():
    quote = parse_naver_quote(NAVER_BASIC_SAMPLE, NAVER_INTEGRATION_SAMPLE)
    assert quote["itemCode"] == "005930"
    assert quote["stockName"] == "삼성전자"
    assert quote["exchange"] == "KOSPI"
    assert quote["closePrice"] == 177600.0
    assert quote["change"] == -8000.0
    assert quote["changePct"] == -4.31
    assert quote["volume"] == 22666617.0
    assert quote["marketValue"] == 1038 * 10**12 + 2991 * 10**8
    assert quote["foreignerHoldRatio"] == 45.59
    assert quote["high52"] == 380000.0
    assert quote["low52"] == 110400.0
    assert quote["per"] == 5.58
    assert quote["eps"] == 31809.0
    assert quote["pbr"] == 1.91
    assert quote["bps"] == 92903.0
    assert quote["dividendYield"] == 3.19
    assert parse_naver_quote(None, None) == {}


def test_parse_naver_trend():
    rows = parse_naver_trend(NAVER_TREND_SAMPLE)
    assert len(rows) == 2
    assert rows[0]["date"] == "2026-12-21"
    assert rows[0]["close"] == 186200.0
    assert rows[0]["change"] == 8100.0
    assert rows[0]["change_pct"] == round(8100 / (186200 - 8100) * 100, 2)
    assert rows[0]["foreign_net"] == -1806888.0
    assert rows[0]["inst_net"] == 3037842.0
    assert rows[0]["individual_net"] == -1112344.0
    assert rows[0]["foreign_hold_pct"] == 45.59
    assert parse_naver_trend("not a list") == []
    assert parse_naver_trend([{"bizdate": "bad"}]) == []


def test_collect_kr_price_quote_and_flows_from_naver_mobile(tmp_path, monkeypatch):
    import src.collectors.kr_price as kp

    monkeypatch.setattr(kp, "_fdr_history", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("fdr 없음")))
    monkeypatch.setattr(kp, "_pykrx_history", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("pykrx 없음")))

    ctx = _ctx(tmp_path)
    sise_text = (
        "\ufeff[['날짜', '시가', '고가', '저가', '종가', '거래량', '외국인소진율'],\n"
        "['20261219', 172000, 173000, 171500, 172800, 12345678, 55.1],\n"
        "['20261222', 172900, 173500, 172500, 173100, 10000000, 55.2]]"
    )
    seen = []

    def fake_text(url, params=None, headers=None, timeout=None, encoding=None, session=None):
        if "siseJson" in url:
            return sise_text
        raise AssertionError(f"예상치 못한 텍스트 요청: {url}")

    def fake_json(url, params=None, headers=None, timeout=None, session=None):
        seen.append(url)
        if url.endswith("/basic"):
            return NAVER_BASIC_SAMPLE
        if url.endswith("/integration"):
            return NAVER_INTEGRATION_SAMPLE
        if url.endswith("/trend"):
            return NAVER_TREND_SAMPLE
        raise AssertionError(f"예상치 못한 JSON 요청: {url}")

    items = kp.collect_kr_price(ctx, fetch_json_fn=fake_json, fetch_text_fn=fake_text)
    by_key = {i.key: i for i in items}
    assert by_key["kr_price_history"].status == "ok"
    assert by_key["kr_quote"].status == "ok"
    assert by_key["kr_investor_flows"].status == "ok"
    assert by_key["kr_investor_flows"].records == len(NAVER_TREND_SAMPLE)
    assert any(u.endswith("/api/stock/005930/basic") for u in seen)
    assert any(u.endswith("/api/stock/005930/integration") for u in seen)
    assert any(u.endswith("/api/stock/005930/trend") for u in seen)
    quote = json.loads((ctx.bundle_dir / "kr/naver_quote.json").read_text(encoding="utf-8"))
    assert quote["closePrice"] == 177600.0
    assert quote["per"] == 5.58
    assert ctx.facts["valuation"]["eps"] == 31809.0
    assert ctx.facts["currency"] == "KRW"
    assert ctx.facts["name"] == "삼성전자"
    flows_text = (ctx.bundle_dir / "kr/investor_flows.csv").read_text(encoding="utf-8-sig")
    assert "foreign_net" in flows_text and "2026-12-21" in flows_text


def test_parse_naver_sise_json():
    text = (
        "\ufeff[['날짜', '시가', '고가', '저가', '종가', '거래량', '외국인소진율'],\n"
        "['20261219', 72000, 73000, 71500, 72800, 12345678, 55.1],\n"
        "['20261222', 72900, 73500, 72500, 73100, 10000000, 55.2]]"
    )
    rows = parse_naver_sise_json(text)
    assert len(rows) == 2
    assert rows[0]["date"] == "20261219" and rows[0]["close"] == 72800.0
    assert rows[1]["high"] == 73500.0
    assert parse_naver_sise_json("not json") == []


def test_parse_naver_frgn_html():
    html = (
        "<table><tr><td>날짜</td><td>종가</td><td>전일비</td><td>등락률</td><td>거래량</td><td>기관 순매매량</td><td>외국인 순매매량</td><td>보유주수</td><td>보유율</td></tr>"
        "<tr><td>2026.12.22</td><td>73,100</td><td>200</td><td>+0.27%</td><td>10,000,000</td><td>-12,345</td><td>+5,678</td><td>100,000,000</td><td>55.20%</td></tr></table>"
    )
    rows = parse_naver_frgn_html(html)
    assert len(rows) == 1
    assert rows[0]["close"] == 73100
    assert rows[0]["foreign_net"] == 5678


def test_redact_secrets_and_safe_url():
    msg = "HTTP 403 https://opendart.fss.or.kr/api/financialStatement.json?crtfc_key=SECRET123&bsns_year=2025"
    red = redact_secrets(msg)
    assert "SECRET123" not in red and "crtfc_key=***" in red
    red2 = redact_secrets("failed apikey=ABCDEF and serviceKey=XYZ999", extra_secrets=["mytoken"])
    assert "ABCDEF" not in red2 and "XYZ999" not in red2
    assert redact_secrets("token mytoken", extra_secrets=["mytoken"]) == "token ***"
    assert safe_url("https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList?serviceKey=SECRET") == "https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList"
