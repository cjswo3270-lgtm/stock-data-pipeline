"""Google Drive 업로드 + 구버전 ZIP 정리.

규칙
- 루트 폴더(환경변수 GDRIVE_ROOT_FOLDER_ID) 아래 섹터 폴더(없으면 생성)에 ZIP 업로드.
- 업로드 후 파일 크기·MD5 검증이 끝난 뒤에만 같은 티커의 구버전 ".zip" 파일을 휴지통으로 이동.
- 다른 티커의 ZIP, 위키 문서·HTML·PDF·MD 등 .zip 이 아닌 파일은 절대 건드리지 않는다.
- 64MB 초과 파일은 Drive API 다운로드 제한 경고를 로그/요약에 남긴다.
- 인증 시크릿(GDRIVE_OAUTH_TOKEN_JSON 또는 GDRIVE_SERVICE_ACCOUNT_JSON)이 없으면 조용히 건너뛴다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .packaging import check_large_file_warning
from .summary import append_step_summary
from .utils import md5_file, write_json

FOLDER_MIME = "application/vnd.google-apps.folder"
SCOPES = ["https://www.googleapis.com/auth/drive"]
ZIP_NAME_RE = re.compile(r"^(?P<ticker>.+?)_\d{8}-\d{4}\.zip$", re.IGNORECASE)


class DriveSyncError(RuntimeError):
    pass


@dataclass
class DriveConfig:
    root_folder_id: str
    oauth_token_json: str = ""
    service_account_json: str = ""

    @property
    def has_credentials(self) -> bool:
        return bool(self.oauth_token_json.strip() or self.service_account_json.strip())

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "DriveConfig":
        e = env if env is not None else os.environ
        return cls(
            root_folder_id=(e.get("GDRIVE_ROOT_FOLDER_ID") or "").strip(),
            oauth_token_json=(e.get("GDRIVE_OAUTH_TOKEN_JSON") or "").strip(),
            service_account_json=(e.get("GDRIVE_SERVICE_ACCOUNT_JSON") or "").strip(),
        )


# ---------------------------------------------------------------------------
# 순수 함수 (단위 테스트 대상)
# ---------------------------------------------------------------------------
def is_old_ticker_zip(file: dict[str, Any], ticker: str, new_file_id: str | None = None) -> bool:
    """같은 티커의 구버전 ZIP 인지 판별한다.

    - 확장자가 .zip 이어야 한다 (HTML/PDF/MD 등은 절대 제외)
    - 폴더가 아니어야 한다
    - 휴지통에 이미 있는 파일 제외
    - 새로 업로드한 파일 자신은 제외
    - 파일명이 '{TICKER}' 또는 '{TICKER}_...' / '{TICKER}-...' / '{TICKER}....' 으로 시작해야 한다
      (예: AAPL_20261222-1725.zip 은 포함, AAPL2_... / MSFT_... / AAPL_report.html 은 제외)
    """
    if not isinstance(file, dict):
        return False
    fid = file.get("id")
    if new_file_id and fid == new_file_id:
        return False
    if file.get("trashed"):
        return False
    if (file.get("mimeType") or "") == FOLDER_MIME:
        return False
    name = str(file.get("name") or "")
    if not name.lower().endswith(".zip"):
        return False
    stem = name[:-4].upper()
    t = str(ticker).strip().upper()
    if not t:
        return False
    if stem == t:
        return True
    if len(stem) > len(t) and stem.startswith(t) and stem[len(t)] in ("_", "-", "."):
        return True
    return False


def select_old_zips(files: list[dict[str, Any]], ticker: str, new_file_id: str | None = None) -> list[dict[str, Any]]:
    return [f for f in files if is_old_ticker_zip(f, ticker, new_file_id)]


def verify_uploaded_meta(meta: dict[str, Any], local_size: int, local_md5: str) -> None:
    """업로드 결과의 크기·MD5 가 로컬 파일과 같아야 통과. 다르면 DriveSyncError."""
    problems: list[str] = []
    remote_size = meta.get("size")
    try:
        if remote_size is None or int(remote_size) != int(local_size):
            problems.append(f"파일 크기 불일치 (로컬 {local_size} vs 업로드 {remote_size})")
    except Exception:
        problems.append(f"파일 크기 확인 불가 (원격 값: {remote_size!r})")
    remote_md5 = meta.get("md5Checksum")
    if not remote_md5:
        problems.append("업로드 결과에 md5Checksum 없음")
    elif str(remote_md5).lower() != str(local_md5).lower():
        problems.append(f"MD5 불일치 (로컬 {local_md5} vs 업로드 {remote_md5})")
    if problems:
        raise DriveSyncError("업로드 검증 실패: " + "; ".join(problems))


def ticker_from_zip_name(filename: str) -> str:
    m = ZIP_NAME_RE.match(filename)
    if m:
        return m.group("ticker").upper()
    return filename.split("_", 1)[0].rsplit(".", 1)[0].upper()


def _esc_q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


# ---------------------------------------------------------------------------
# Drive 클라이언트
# ---------------------------------------------------------------------------
def _default_media_factory(path: Path):
    from googleapiclient.http import MediaFileUpload  # type: ignore

    return MediaFileUpload(str(path), mimetype="application/zip", resumable=True)


class DriveSync:
    """Google Drive API v3 서비스 객체를 감싼 업로드/정리 클라이언트."""

    def __init__(self, service: Any, media_factory: Any = None):
        self.service = service
        self.media_factory = media_factory or _default_media_factory

    def list_children(self, parent_id: str) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] = []
        page_token: str | None = None
        q = f"'{_esc_q(parent_id)}' in parents and trashed = false"
        while True:
            kwargs: dict[str, Any] = {
                "q": q,
                "fields": "nextPageToken, files(id,name,mimeType,size,md5Checksum,webViewLink,trashed,parents)",
                "pageSize": 1000,
                "supportsAllDrives": True,
                "includeItemsFromAllDrives": True,
            }
            if page_token:
                kwargs["pageToken"] = page_token
            resp = self.service.files().list(**kwargs).execute()
            files.extend(resp.get("files", []) or [])
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return files

    def ensure_child_folder(self, root_id: str, name: str) -> str:
        """루트 아래 name 폴더를 찾고, 없을 때만 만든다 (중복 생성 방지)."""
        for f in self.list_children(root_id):
            if f.get("name") == name and f.get("mimeType") == FOLDER_MIME:
                return str(f["id"])
        meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [root_id]}
        created = (
            self.service.files()
            .create(body=meta, fields="id,name,webViewLink", supportsAllDrives=True)
            .execute()
        )
        return str(created["id"])

    def upload_file(self, local_path: Path, parent_id: str, ticker: str) -> dict[str, Any]:
        media = self.media_factory(Path(local_path))
        body = {
            "name": Path(local_path).name,
            "parents": [parent_id],
            "appProperties": {"ticker": ticker, "pipeline": "stock-data-pipeline"},
        }
        return (
            self.service.files()
            .create(body=body, media_body=media, fields="id,name,size,md5Checksum,webViewLink,parents", supportsAllDrives=True)
            .execute()
        )

    def trash_file(self, file_id: str) -> dict[str, Any]:
        """휴지통으로 이동 (30일 내 복구 가능, 영구 삭제 아님)."""
        return (
            self.service.files()
            .update(fileId=file_id, body={"trashed": True}, fields="id,name,trashed", supportsAllDrives=True)
            .execute()
        )

    def collect_root_files(self, root_id: str) -> list[dict[str, Any]]:
        """루트 폴더와 그 하위 섹터 폴더들의 파일 목록 (티커당 최신 ZIP 1개 유지용)."""
        top = self.list_children(root_id)
        out = list(top)
        for child in top:
            if child.get("mimeType") == FOLDER_MIME:
                out.extend(self.list_children(str(child["id"])))
        return out

    def sync_zip(self, *, root_id: str, sector: str, ticker: str, zip_path: Path) -> dict[str, Any]:
        zip_path = Path(zip_path)
        local_size = zip_path.stat().st_size
        local_md5 = md5_file(zip_path)

        sector_id = self.ensure_child_folder(root_id, sector)
        uploaded = self.upload_file(zip_path, sector_id, ticker)
        try:
            verify_uploaded_meta(uploaded, local_size, local_md5)
        except DriveSyncError:
            # 검증 실패한 새 업로드는 되돌리고, 기존 ZIP 은 절대 건드리지 않는다.
            try:
                if uploaded.get("id"):
                    self.trash_file(str(uploaded["id"]))
            except Exception:  # pragma: no cover - 방어적
                pass
            raise

        old_files = select_old_zips(self.collect_root_files(root_id), ticker, str(uploaded.get("id")))
        trashed: list[dict[str, Any]] = []
        for f in old_files:
            entry = {"id": f.get("id"), "name": f.get("name")}
            try:
                self.trash_file(str(f["id"]))
                entry["trashed"] = True
            except Exception as exc:  # 하나 실패해도 나머지는 계속
                entry["trashed"] = False
                entry["error"] = str(exc)
            trashed.append(entry)

        warnings: list[str] = []
        warn = check_large_file_warning(local_size, zip_path.name)
        if warn:
            warnings.append(warn)

        file_id = uploaded.get("id")
        return {
            "ticker": ticker,
            "sector": sector,
            "sector_folder_id": sector_id,
            "uploaded": {
                "id": file_id,
                "name": uploaded.get("name") or zip_path.name,
                "size": int(uploaded.get("size") or local_size),
                "md5": uploaded.get("md5Checksum"),
                "webViewLink": uploaded.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view",
            },
            "verified": True,
            "trashed": trashed,
            "warnings": warnings,
        }


# ---------------------------------------------------------------------------
# 인증
# ---------------------------------------------------------------------------
def build_credentials(config: DriveConfig):
    if not config.has_credentials:
        raise DriveSyncError(
            "Google Drive 인증 시크릿이 없습니다 (GDRIVE_OAUTH_TOKEN_JSON 또는 GDRIVE_SERVICE_ACCOUNT_JSON)"
        )
    if config.oauth_token_json:
        try:
            from google.auth.transport.requests import Request  # type: ignore
            from google.oauth2.credentials import Credentials  # type: ignore

            info = json.loads(config.oauth_token_json)
            if not isinstance(info, dict):
                raise ValueError("JSON 객체가 아닙니다")
            info.setdefault("token_uri", "https://oauth2.googleapis.com/token")
            creds = Credentials.from_authorized_user_info(info, scopes=SCOPES)
            if not creds.valid:
                if not getattr(creds, "refresh_token", None):
                    raise DriveSyncError("GDRIVE_OAUTH_TOKEN_JSON 에 refresh_token 이 없습니다")
                creds.refresh(Request())
            return creds
        except DriveSyncError:
            raise
        except Exception as exc:
            raise DriveSyncError(f"GDRIVE_OAUTH_TOKEN_JSON 해석 실패: {exc}") from exc
    try:
        from google.oauth2 import service_account  # type: ignore

        info = json.loads(config.service_account_json)
        return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    except Exception as exc:
        raise DriveSyncError(f"GDRIVE_SERVICE_ACCOUNT_JSON 해석 실패: {exc}") from exc


def build_service(config: DriveConfig):
    try:
        from googleapiclient.discovery import build  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise DriveSyncError(f"google-api-python-client 를 불러올 수 없습니다: {exc}") from exc
    creds = build_credentials(config)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------------------
# 실행 / 요약
# ---------------------------------------------------------------------------
def render_drive_markdown(results: list[dict[str, Any]], errors: list[dict[str, Any]], sector: str) -> str:
    lines = ["## ☁️ Google Drive 업로드 결과", ""]
    if results:
        lines.append("| 티커 | 섹터 | ZIP | 크기 | Drive 링크 | 휴지통으로 보낸 구버전 ZIP |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for r in results:
            up = r.get("uploaded") or {}
            size_mb = (up.get("size") or 0) / (1024 * 1024)
            trashed_names = ", ".join(str(t.get("name")) for t in r.get("trashed", []) if t.get("trashed")) or "없음"
            lines.append(
                f"| `{r.get('ticker')}` | {r.get('sector')} | {up.get('name')} | {size_mb:.2f}MB | "
                f"[열기]({up.get('webViewLink')}) | {trashed_names} |"
            )
        lines.append("")
        for r in results:
            for t in r.get("trashed", []):
                if not t.get("trashed"):
                    lines.append(f"- ⚠️ `{r.get('ticker')}` 구버전 `{t.get('name')}` 휴지통 이동 실패: {t.get('error')}")
            for w in r.get("warnings", []):
                lines.append(f"- {w}")
    if errors:
        lines.append("### ⚠️ Drive 업로드 실패")
        for e in errors:
            lines.append(f"- `{e.get('zip')}`: {e.get('error')}")
    if not results and not errors:
        lines.append("- 업로드할 ZIP이 없습니다.")
    return "\n".join(lines).rstrip() + "\n"


def merge_into_summary(summary_path: Path, results: list[dict[str, Any]], errors: list[dict[str, Any]]) -> None:
    try:
        if not summary_path.exists():
            return
        data = json.loads(summary_path.read_text(encoding="utf-8"))
        data["drive"] = {"uploads": results, "errors": errors}
        write_json(summary_path, data)
    except Exception:  # pragma: no cover - 요약 병합 실패는 치명적이지 않음
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Google Drive ZIP 업로드 + 구버전 ZIP 정리")
    parser.add_argument("--zips-dir", default="dist/zips", help="업로드할 ZIP 디렉토리")
    parser.add_argument("--sector", required=True, help="섹터 폴더 이름 (예: 반도체)")
    parser.add_argument("--summary", default="", help="dist/summary.json 경로 (선택, 결과 병합)")
    parser.add_argument("--root-folder-id", default="", help="루트 폴더 ID (기본: GDRIVE_ROOT_FOLDER_ID)")
    args = parser.parse_args(argv)

    config = DriveConfig.from_env()
    root_id = args.root_folder_id.strip() or config.root_folder_id
    if not root_id or not config.has_credentials:
        msg = "Google Drive 인증 시크릿(GDRIVE_ROOT_FOLDER_ID + GDRIVE_OAUTH_TOKEN_JSON 또는 GDRIVE_SERVICE_ACCOUNT_JSON)이 없어 업로드를 건너뜁니다."
        print(f"[drive] {msg}")
        append_step_summary(f"## ☁️ Google Drive 업로드\n\n- ⏭️ {msg} (Artifacts 는 정상 저장됨)\n", None)
        return 0

    zips = sorted(Path(args.zips_dir).glob("*.zip"))
    if not zips:
        print("[drive] 업로드할 ZIP 이 없습니다.")
        append_step_summary("## ☁️ Google Drive 업로드\n\n- 업로드할 ZIP 없음 (검증 통과한 티커가 없을 수 있음)\n", None)
        return 0

    try:
        service = build_service(config)
    except DriveSyncError as exc:
        print(f"[drive] 인증 실패: {exc}", file=sys.stderr)
        append_step_summary(f"## ☁️ Google Drive 업로드\n\n- ❌ 인증 실패: {exc}\n", None)
        return 1

    client = DriveSync(service)
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for z in zips:
        ticker = ticker_from_zip_name(z.name)
        try:
            res = client.sync_zip(root_id=root_id, sector=args.sector, ticker=ticker, zip_path=z)
            results.append(res)
            up = res["uploaded"]
            print(
                f"[drive] {z.name}: 업로드·검증 완료 · {up['webViewLink']} · "
                f"구버전 ZIP 휴지통 {sum(1 for t in res['trashed'] if t.get('trashed'))}개"
            )
            for w in res.get("warnings", []):
                print(w)
        except Exception as exc:
            errors.append({"zip": z.name, "error": str(exc)})
            print(f"[drive] {z.name}: 실패 — {exc}", file=sys.stderr)

    if args.summary:
        merge_into_summary(Path(args.summary), results, errors)

    md = render_drive_markdown(results, errors, args.sector)
    print("\n" + md)
    append_step_summary(md, None)
    return 1 if errors else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
