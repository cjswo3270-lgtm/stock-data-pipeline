import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.drive_sync import (  # noqa: E402
    FOLDER_MIME,
    DriveSync,
    DriveSyncError,
    is_old_ticker_zip,
    select_old_zips,
    ticker_from_zip_name,
    verify_uploaded_meta,
)


def test_select_old_zips_only_same_ticker_old_zip():
    """같은 티커의 구버전 .zip 만 선택 — 다른 티커·HTML·PDF·MD·폴더·신규 ZIP 제외."""
    files = [
        {"id": "new", "name": "AAPL_20261222-1700.zip", "mimeType": "application/zip", "trashed": False},
        {"id": "old1", "name": "AAPL_20261201-0900.zip", "mimeType": "application/zip", "trashed": False},
        {"id": "old2", "name": "AAPL_2026-11-01.zip", "mimeType": "application/zip", "trashed": False},
        {"id": "old3", "name": "aapl_20261001-0800.ZIP", "mimeType": "application/zip", "trashed": False},
        {"id": "already_trashed", "name": "AAPL_20260901-0800.zip", "mimeType": "application/zip", "trashed": True},
        {"id": "other_ticker", "name": "MSFT_20261201-0900.zip", "mimeType": "application/zip", "trashed": False},
        {"id": "prefix_trap", "name": "AAPL2_20261201-0900.zip", "mimeType": "application/zip", "trashed": False},
        {"id": "html", "name": "AAPL_report.html", "mimeType": "text/html", "trashed": False},
        {"id": "pdf", "name": "AAPL_2026.pdf", "mimeType": "application/pdf", "trashed": False},
        {"id": "md", "name": "AAPL.md", "mimeType": "text/markdown", "trashed": False},
        {"id": "wiki_html", "name": "AAPL.html", "mimeType": "text/html", "trashed": False},
        {"id": "folder", "name": "AAPL.zip", "mimeType": FOLDER_MIME, "trashed": False},
        {"id": "doc_zip_named_html", "name": "AAPL_doc.html.zip.txt", "mimeType": "text/plain", "trashed": False},
    ]
    old = select_old_zips(files, "AAPL", new_file_id="new")
    ids = sorted(f["id"] for f in old)
    assert ids == ["old1", "old2", "old3"]

    # 새 파일 id 가 없어도 새 파일은 이름이 같으면 후보에 들어간다 (id 로 제외)
    assert is_old_ticker_zip({"id": "x", "name": "AAPL.zip", "trashed": False}, "AAPL") is True
    assert is_old_ticker_zip({"id": "x", "name": "MSFT_20260101-0900.zip"}, "AAPL") is False
    assert is_old_ticker_zip({"id": "x", "name": "AAPL_report.pdf"}, "AAPL") is False


def test_ticker_from_zip_name():
    assert ticker_from_zip_name("AAPL_20261222-1700.zip") == "AAPL"
    assert ticker_from_zip_name("BRK.B_20261222-1700.zip") == "BRK.B"
    assert ticker_from_zip_name("005930_20261222-1700.zip") == "005930"


def test_verify_uploaded_meta():
    verify_uploaded_meta({"size": "100", "md5Checksum": "ABC"}, 100, "abc")  # 정상 (대소문자 무시)
    for bad in (
        {"size": "99", "md5Checksum": "abc"},
        {"size": "100", "md5Checksum": "def"},
        {"size": "100"},
        {"size": None, "md5Checksum": "abc"},
    ):
        try:
            verify_uploaded_meta(bad, 100, "abc")
            assert False, f"실패해야 함: {bad}"
        except DriveSyncError:
            pass


# ---------------------------------------------------------------------------
# Fake Drive service 로 sync_zip 흐름 검증 (검증 후에만 구버전 휴지통)
# ---------------------------------------------------------------------------
class _Req:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class _FakeFiles:
    def __init__(self, store):
        self.store = store

    def list(self, **kwargs):
        q = kwargs.get("q", "")
        parent = q.split("'")[1] if "'" in q else ""

        def run():
            items = [
                dict(f)
                for f in self.store["files"]
                if parent in (f.get("parents") or []) and not f.get("trashed")
            ]
            return {"files": items}

        return _Req(run)

    def create(self, body=None, media_body=None, **kwargs):
        def run():
            fid = f"file{len(self.store['files']) + 1}"
            if (body or {}).get("mimeType") == FOLDER_MIME:
                rec = {
                    "id": fid,
                    "name": body["name"],
                    "mimeType": FOLDER_MIME,
                    "parents": list(body.get("parents") or []),
                    "trashed": False,
                }
                self.store["files"].append(rec)
                return {"id": fid, "name": rec["name"]}
            data = media_body.data
            rec = {
                "id": fid,
                "name": body["name"],
                "mimeType": "application/zip",
                "parents": list(body.get("parents") or []),
                "trashed": False,
                "size": str(len(data)),
                "md5Checksum": hashlib.md5(data).hexdigest(),
                "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
            }
            if self.store.get("corrupt_md5"):
                rec["md5Checksum"] = "0" * 32
            self.store["files"].append(rec)
            return dict(rec)

        return _Req(run)

    def update(self, fileId=None, body=None, **kwargs):
        def run():
            for f in self.store["files"]:
                if f["id"] == fileId:
                    if (body or {}).get("trashed") is not None:
                        f["trashed"] = bool(body["trashed"])
                    return {"id": fid, "name": f["name"], "trashed": f.get("trashed")}
            raise KeyError(fileId)

        return _Req(run)


class _FakeService:
    def __init__(self, store):
        self._files = _FakeFiles(store)

    def files(self):
        return self._files


class _FakeMedia:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()


def _make_store():
    return {
        "corrupt_md5": False,
        "files": [
            {"id": "root", "name": "주식자료", "mimeType": FOLDER_MIME, "parents": [], "trashed": False},
            {"id": "sec_semi", "name": "반도체", "mimeType": FOLDER_MIME, "parents": ["root"], "trashed": False},
            {"id": "sec_def", "name": "방산", "mimeType": FOLDER_MIME, "parents": ["root"], "trashed": False},
            {"id": "old_semi_1", "name": "AAPL_20261201-0900.zip", "mimeType": "application/zip", "parents": ["sec_semi"], "trashed": False},
            {"id": "old_semi_2", "name": "AAPL_20261101-0900.zip", "mimeType": "application/zip", "parents": ["sec_semi"], "trashed": False},
            {"id": "old_defense", "name": "AAPL_20261001-0900.zip", "mimeType": "application/zip", "parents": ["sec_def"], "trashed": False},
            {"id": "other_ticker", "name": "MSFT_20261201-0900.zip", "mimeType": "application/zip", "parents": ["sec_semi"], "trashed": False},
            {"id": "keep_html", "name": "AAPL_wiki.html", "mimeType": "text/html", "parents": ["sec_semi"], "trashed": False},
            {"id": "keep_pdf", "name": "AAPL_report.pdf", "mimeType": "application/pdf", "parents": ["sec_semi"], "trashed": False},
            {"id": "keep_md", "name": "AAPL.md", "mimeType": "text/markdown", "parents": ["sec_semi"], "trashed": False},
        ],
    }


def test_sync_zip_uploads_verifies_then_trashes_only_old_ticker_zips(tmp_path):
    zip_path = tmp_path / "AAPL_20261222-1700.zip"
    zip_path.write_bytes(b"PK\x03\x04 fake zip content")

    store = _make_store()
    client = DriveSync(_FakeService(store), media_factory=_FakeMedia)
    res = client.sync_zip(root_id="root", sector="반도체", ticker="AAPL", zip_path=zip_path)

    assert res["verified"] is True
    assert res["sector_folder_id"] == "sec_semi"
    assert res["uploaded"]["name"] == "AAPL_20261222-1700.zip"

    by_id = {f["id"]: f for f in store["files"]}
    # 같은 티커 구버전 zip 만 휴지통으로 (섹터가 달라도 동일 티커면 정리)
    assert by_id["old_semi_1"]["trashed"] is True
    assert by_id["old_semi_2"]["trashed"] is True
    assert by_id["old_defense"]["trashed"] is True
    # 다른 티커 zip / HTML / PDF / MD 는 절대 건드리지 않음
    assert by_id["other_ticker"]["trashed"] is False
    assert by_id["keep_html"]["trashed"] is False
    assert by_id["keep_pdf"]["trashed"] is False
    assert by_id["keep_md"]["trashed"] is False
    # 새 ZIP 은 휴지통 아님
    new_file = [f for f in store["files"] if f["name"] == "AAPL_20261222-1700.zip"][0]
    assert new_file["trashed"] is False
    # 기존 섹터 폴더는 재사용 (중복 생성 안 함)
    assert sum(1 for f in store["files"] if f.get("mimeType") == FOLDER_MIME and f.get("name") == "반도체") == 1
    assert len(res["trashed"]) == 3


def test_sync_zip_does_not_trash_old_when_verification_fails(tmp_path):
    zip_path = tmp_path / "AAPL_20261222-1700.zip"
    zip_path.write_bytes(b"PK\x03\x04 fake zip content")
    store = _make_store()
    store["corrupt_md5"] = True
    client = DriveSync(_FakeService(store), media_factory=_FakeMedia)
    try:
        client.sync_zip(root_id="root", sector="반도체", ticker="AAPL", zip_path=zip_path)
        assert False, "MD5 불일치면 DriveSyncError 여야 함"
    except DriveSyncError as exc:
        assert "MD5 불일치" in str(exc)

    by_id = {f["id"]: f for f in store["files"]}
    # 구버전 ZIP 들은 그대로 유지
    assert by_id["old_semi_1"]["trashed"] is False
    assert by_id["old_semi_2"]["trashed"] is False
    assert by_id["old_defense"]["trashed"] is False
    # 검증 실패한 새 업로드는 휴지통으로 되돌림
    bad = [f for f in store["files"] if f["name"] == "AAPL_20261222-1700.zip" and f.get("mimeType") == "application/zip"]
    assert len(bad) == 1 and bad[0]["trashed"] is True


def test_sync_zip_creates_missing_sector_folder(tmp_path):
    zip_path = tmp_path / "005930_20261222-1700.zip"
    zip_path.write_bytes(b"PK\x03\x04 korean zip")
    store = _make_store()
    client = DriveSync(_FakeService(store), media_factory=_FakeMedia)
    res = client.sync_zip(root_id="root", sector="바이오", ticker="005930", zip_path=zip_path)
    folders = [f for f in store["files"] if f.get("mimeType") == FOLDER_MIME and f.get("name") == "바이오"]
    assert len(folders) == 1
    assert res["sector_folder_id"] == folders[0]["id"]
