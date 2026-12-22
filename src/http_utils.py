"""HTTP 요청 헬퍼.

- 모든 요청에 타임아웃을 적용한다.
- 에러 메시지에는 쿼리스트링(API 키)을 남기지 않는다.
"""

from __future__ import annotations

from typing import Any

from .config import HTTP_TIMEOUT
from .utils import redact_secrets, safe_url
from .utils import redact_secrets  # noqa: F401  (재노출)

try:  # requests 는 requirements.txt 에 포함되지만, 테스트 환경 대비 방어
    import requests  # type: ignore
except Exception:  # pragma: no cover
    requests = None  # type: ignore


class FetchError(RuntimeError):
    """수집 실패(HTTP 오류, 네트워크 오류, 파싱 오류)."""

    def __init__(self, message: str, *, status_code: int | None = None, timeout: bool = False):
        super().__init__(redact_secrets(message))
        self.status_code = status_code
        self.timeout = timeout


def default_timeout() -> int:
    return HTTP_TIMEOUT


def _session_or_default(session: Any = None):
    if session is not None:
        return session
    if requests is None:  # pragma: no cover
        raise FetchError("requests 라이브러리가 설치되어 있지 않습니다")
    return requests


def get_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int | float = HTTP_TIMEOUT,
    session: Any = None,
    encoding: str | None = None,
) -> str:
    sess = _session_or_default(session)
    try:
        resp = sess.get(url, headers=headers, params=params, timeout=timeout)
    except Exception as exc:  # requests.Timeout 포함
        is_timeout = exc.__class__.__name__.lower().startswith("timeout") or "Timeout" in exc.__class__.__name__
        msg = f"타임아웃({timeout}초): {safe_url(url)}" if is_timeout else f"요청 실패: {safe_url(url)} ({exc.__class__.__name__})"
        raise FetchError(msg, timeout=is_timeout) from exc
    status = getattr(resp, "status_code", 200)
    if status >= 400:
        raise FetchError(
            f"HTTP {status}: {safe_url(url)}",
            status_code=int(status),
        )
    if encoding:
        try:
            resp.encoding = encoding
        except Exception:  # pragma: no cover
            pass
    text = resp.text
    if text is None:
        raise FetchError(f"빈 응답: {safe_url(url)}")
    return text


def get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int | float = HTTP_TIMEOUT,
    session: Any = None,
) -> Any:
    text = get_text(url, headers=headers, params=params, timeout=timeout, session=session)
    import json

    try:
        return json.loads(text)
    except Exception as exc:
        raise FetchError(f"JSON 파싱 실패: {safe_url(url)}") from exc


def get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: int | float = HTTP_TIMEOUT,
    session: Any = None,
) -> bytes:
    sess = _session_or_default(session)
    try:
        resp = sess.get(url, headers=headers, params=params, timeout=timeout)
    except Exception as exc:
        is_timeout = "Timeout" in exc.__class__.__name__
        msg = f"타임아웃({timeout}초): {safe_url(url)}" if is_timeout else f"요청 실패: {safe_url(url)} ({exc.__class__.__name__})"
        raise FetchError(msg, timeout=is_timeout) from exc
    status = getattr(resp, "status_code", 200)
    if status >= 400:
        raise FetchError(f"HTTP {status}: {safe_url(url)}", status_code=int(status))
    content = getattr(resp, "content", None)
    if content is None:
        raise FetchError(f"빈 응답: {safe_url(url)}")
    return content
