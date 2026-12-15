"""Qoder CN (qodercn) subscription usage provider.

Reads the locally persisted Qoder CN login state, asks the official usage
endpoint for the current quota, and maps the response into a UsageSnapshot.

The access token never leaves this module: it is decrypted in memory, used for
one HTTPS request to openapi.qoder.com.cn, and never logged or cached.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..models import ProviderError, QuotaWindow, UsageSnapshot

PROVIDER_ID = "qodercn"
PROVIDER_NAME = "Qoder CN"
SHORT_NAME = "Qoder"
ICON = "bolt.fill"
APP_NAME = "Qoder CN"

OPENAPI_BASE = "https://openapi.qoder.com.cn"
USAGE_PATH = "/sash/api/v2/me/usage"
USAGE_PAGE_URL = "https://qoder.cn/account/usage?client=qoder&sourceType=IDE"

KEYCHAIN_SERVICE = "Qoder CN App Safe Storage"
KEYCHAIN_ACCOUNT = "Qoder CN App Key"

SECURITY_BIN = "/usr/bin/security"
OPENSSL_BIN = "/usr/bin/openssl"

ERROR_HINT = "请确认已打开并登录 Qoder CN；首次读取时需在系统钥匙串弹窗中允许访问。"

USER_TYPES = {
    "free": "免费版",
    "trial": "试用版",
    "pro": "Pro",
    "pro+": "Pro+",
    "ultra": "Ultra",
    "team": "团队版",
    "teams": "团队版",
    "enterprise": "企业版",
}


# ---------------------------------------------------------------------------
# Local credential access
# ---------------------------------------------------------------------------


def find_auth_file() -> Optional[Path]:
    override = os.environ.get("QODERCN_AUTH_FILE")
    if override:
        path = Path(override).expanduser()
        return path if path.is_file() else None

    support = Path.home() / "Library" / "Application Support"
    candidates: List[Path] = []
    for pattern in ("com.qodercn.app.*/auth.v1.dat", "com.qodercn.app/auth.v1.dat"):
        candidates.extend(p for p in support.glob(pattern) if p.is_file())
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def keychain_secret() -> str:
    service = os.environ.get("QODERCN_KEYCHAIN_SERVICE", KEYCHAIN_SERVICE)
    account = os.environ.get("QODERCN_KEYCHAIN_ACCOUNT", KEYCHAIN_ACCOUNT)
    try:
        proc = subprocess.run(
            [SECURITY_BIN, "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        raise ProviderError("读取系统钥匙串超时，请在弹窗中允许访问 Qoder CN 凭据")
    except OSError:
        raise ProviderError("无法调用系统钥匙串工具读取 Qoder CN 凭据")

    secret = proc.stdout.strip()
    if proc.returncode != 0 or not secret:
        raise ProviderError("无法读取 Qoder CN 登录凭据，请在钥匙串中允许访问后重试")
    return secret


def decrypt_auth_blob(blob: bytes, secret: str) -> Dict[str, Any]:
    """Decrypt Electron safeStorage data (macOS: v10 + AES-128-CBC)."""
    if not blob.startswith(b"v10"):
        raise ProviderError("Qoder CN 登录信息格式已变化，暂时无法读取")

    key = hashlib.pbkdf2_hmac("sha1", secret.encode("utf-8"), b"saltysalt", 1003, 16)
    try:
        proc = subprocess.run(
            [
                OPENSSL_BIN,
                "enc",
                "-d",
                "-aes-128-cbc",
                "-K",
                key.hex(),
                "-iv",
                (b" " * 16).hex(),
            ],
            input=blob[3:],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ProviderError("无法解密 Qoder CN 登录信息")

    if proc.returncode != 0:
        raise ProviderError("无法解密 Qoder CN 登录信息，请尝试重新登录 Qoder CN")

    try:
        data = json.loads(proc.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProviderError("Qoder CN 登录信息已损坏，请尝试重新登录")

    if not isinstance(data, dict) or data.get("schemaVersion") != 1 or not isinstance(data.get("token"), str):
        raise ProviderError("Qoder CN 登录信息无效，请尝试重新登录")
    return data


def load_auth() -> Dict[str, Any]:
    auth_file = find_auth_file()
    if auth_file is None:
        raise ProviderError("未找到 Qoder CN 登录信息，请先打开并登录 Qoder CN")
    try:
        blob = auth_file.read_bytes()
    except OSError:
        raise ProviderError("无法读取 Qoder CN 登录信息")
    return decrypt_auth_blob(blob, keychain_secret())


# ---------------------------------------------------------------------------
# API request
# ---------------------------------------------------------------------------


def request_usage(token: str, base_url: Optional[str] = None, timeout: float = 12.0) -> Dict[str, Any]:
    base = (base_url or os.environ.get("QODERCN_OPENAPI_BASE") or OPENAPI_BASE).rstrip("/")
    request = urllib.request.Request(
        base + USAGE_PATH,
        headers={
            "Accept": "application/json",
            "Authorization": "Bearer " + token,
            "Cosy-ClientType": "10",
            "User-Agent": "Qoder",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ProviderError("Qoder CN 登录状态已失效，请打开 Qoder CN 重新登录")
        raise ProviderError(f"Qoder CN 用量接口返回 HTTP {exc.code}")
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise ProviderError("请求 Qoder CN 用量超时，请检查网络")
        raise ProviderError("网络请求失败，请检查网络连接")
    except (TimeoutError, socket.timeout):
        raise ProviderError("请求 Qoder CN 用量超时，请检查网络")
    except OSError:
        raise ProviderError("网络请求失败，请检查网络连接")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProviderError("Qoder CN 返回了无法识别的数据")
    if not isinstance(payload, dict):
        raise ProviderError("Qoder CN 返回了无法识别的数据")
    return payload


# ---------------------------------------------------------------------------
# Response mapping
# ---------------------------------------------------------------------------


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return float(value)


def _parse_expiry(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _ms_to_datetime(value: Any) -> Optional[datetime]:
    number = _num(value)
    if number is None or number <= 0:
        return None
    seconds = number / 1000.0 if number > 1e11 else number
    try:
        return datetime.fromtimestamp(seconds).astimezone()
    except (OverflowError, OSError, ValueError):
        return None


def _to_window(key: str, label: str, raw: Any) -> Optional[QuotaWindow]:
    if not isinstance(raw, dict):
        return None

    used = _num(raw.get("used"))
    total = _num(raw.get("total"))
    if total is None:
        total = _num(raw.get("cap"))
    remaining = _num(raw.get("remaining"))
    percentage = _num(raw.get("percentage"))

    if total is None and used is not None and remaining is not None:
        total = used + remaining
    if used is None and total is not None and remaining is not None:
        used = max(0.0, total - remaining)
    if remaining is None and total is not None and used is not None:
        remaining = max(0.0, total - used)

    if used is None and total is None and percentage is None:
        return None

    available = raw.get("available") if isinstance(raw.get("available"), bool) else None
    unit = raw.get("unit") if isinstance(raw.get("unit"), str) and raw.get("unit") else "credits"
    return QuotaWindow(
        key=key,
        label=label,
        used=used,
        total=total,
        remaining=remaining,
        percentage=percentage,
        unit=unit,
        available=available,
    )


def map_usage(payload: Dict[str, Any], now: Optional[datetime] = None) -> UsageSnapshot:
    now = (now or datetime.now()).astimezone()

    def base_snapshot(**kwargs: Any) -> UsageSnapshot:
        return UsageSnapshot(
            provider_id=PROVIDER_ID,
            provider_name=PROVIDER_NAME,
            short_name=SHORT_NAME,
            icon=ICON,
            fetched_at=now,
            **kwargs,
        )

    mode = payload.get("displayMode")
    if mode == "enterprise":
        enterprise = payload.get("enterpriseUsage")
        enterprise = enterprise if isinstance(enterprise, dict) else {}
        url = enterprise.get("detailUrl") if isinstance(enterprise.get("detailUrl"), str) else None
        return base_snapshot(
            plan="企业版",
            plan_code="enterprise",
            windows=[],
            reset_at=None,
            detail_url=url,
            notice="企业账户用量请在管理后台查看",
        )

    usage = payload.get("qoderUsage")
    if mode != "qoder" or not isinstance(usage, dict):
        raise ProviderError("Qoder CN 返回了无法识别的用量数据")

    plan_code = usage.get("userType") if isinstance(usage.get("userType"), str) else None
    plan = USER_TYPES.get(plan_code or "", plan_code or "未知套餐")

    ranked: List[QuotaWindow] = []
    for key, label in (("userQuota", "套餐额度"), ("orgResourcePackage", "组织额度包"), ("addOnQuota", "加量包")):
        window = _to_window(key, label, usage.get(key))
        if window is not None:
            ranked.append(window)

    dedicated_windows: List[QuotaWindow] = []
    dedicated = usage.get("dedicatedResourcePackages")
    if isinstance(dedicated, list):
        for index, raw in enumerate(dedicated):
            label = "专属资源包" if len(dedicated) == 1 else f"专属资源包 {index + 1}"
            window = _to_window("dedicated", label, raw)
            if window is not None:
                dedicated_windows.append(window)

    # Prefer a window with a computable share; keep the rest as secondary rows.
    ranked.sort(key=lambda w: (w.used_ratio is None, 0 if w.used_ratio and w.used_ratio > 0 else 1))
    windows = ranked + dedicated_windows

    if not windows:
        total_percentage = _num(usage.get("totalUsagePercentage"))
        if total_percentage is not None and 0 <= total_percentage <= 1:
            windows = [QuotaWindow(key="total", label="总用量", percentage=total_percentage)]

    reset_at = _ms_to_datetime(usage.get("expiresAt")) or _ms_to_datetime(usage.get("refreshAt"))
    exhausted = usage.get("isQuotaExceeded") is True

    return base_snapshot(
        plan=plan,
        plan_code=plan_code,
        windows=windows,
        reset_at=reset_at,
        exhausted=exhausted,
        notice="额度已用尽，请升级套餐或等待重置" if exhausted else None,
    )


# ---------------------------------------------------------------------------
# Provider entry point
# ---------------------------------------------------------------------------


class QoderCNProvider:
    id = PROVIDER_ID
    name = PROVIDER_NAME
    short_name = SHORT_NAME
    icon = ICON
    app_name = APP_NAME
    usage_url = USAGE_PAGE_URL
    error_hint = ERROR_HINT

    def fetch(self, now: Optional[datetime] = None) -> UsageSnapshot:
        now = (now or datetime.now()).astimezone()
        auth = load_auth()

        expires_at = _parse_expiry(auth.get("expiresAt"))
        if expires_at is not None and expires_at <= datetime.now(timezone.utc):
            raise ProviderError("Qoder CN 登录状态已过期，请打开 Qoder CN 重新登录")

        payload = request_usage(auth["token"])
        return map_usage(payload, now=now)
