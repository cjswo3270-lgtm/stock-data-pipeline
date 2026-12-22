import io
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.collectors.base import CollectContext  # noqa: E402
from src.collectors.kr_dart import extract_dart_highlights, parse_corp_code_zip  # noqa: E402
from src.collectors.kr_price import parse_naver_frgn_html, parse_naver_sise_json  # noqa: E402
from src.collectors.kr_trade import collect_kr_trade, parse_trade_response  # noqa: E402
from src.http_utils import FetchError  # noqa: E402
from src.utils import redact_secrets, safe_url  # noqa: E402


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
