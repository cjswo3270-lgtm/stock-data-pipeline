"""공용 유틸리티: 안전한 JSON 직렬화, 파일 쓰기, 해시, 비밀값 마스킹."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .config import SECRET_QUERY_PARAMS


def sanitize_json(obj: Any) -> Any:
    """NaN/Infinity, numpy/pandas 타입, 날짜, Path 등을 JSON 안전 형태로 변환."""
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {str(k): sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [sanitize_json(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "item") and callable(getattr(obj, "item")):
        try:
            return sanitize_json(obj.item())
        except Exception:  # pragma: no cover - 방어적
            pass
    if hasattr(obj, "isoformat") and callable(getattr(obj, "isoformat")):
        try:
            return obj.isoformat()
        except Exception:  # pragma: no cover - 방어적
            pass
    if hasattr(obj, "tolist") and callable(getattr(obj, "tolist")):
        try:
            return sanitize_json(obj.tolist())
        except Exception:  # pragma: no cover - 방어적
            pass
    return str(obj)


def json_dumps_safe(obj: Any, *, indent: int = 2) -> str:
    return json.dumps(sanitize_json(obj), ensure_ascii=False, indent=indent)


def write_json(path: Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_dumps_safe(obj) + "\n", encoding="utf-8")
    return path


def write_text(path: Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_url(url: str) -> str:
    """쿼리스트링(API 키 포함 가능)을 제거한 URL."""
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}{parts.path}"
    except Exception:  # pragma: no cover - 방어적
        return "(url)"


_SECRET_RE = re.compile(
    r"(?i)(" + "|".join(re.escape(p) for p in SECRET_QUERY_PARAMS) + r")(\s*[=:]\s*)([^&\s\"'<>]+)"
)


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """에러 메시지 등에 섞여 나올 수 있는 API 키/토큰을 마스킹한다."""
    if text is None:
        return ""
    out = str(text)
    for secret in extra_secrets or []:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "***")
    out = _SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", out)
    return out
