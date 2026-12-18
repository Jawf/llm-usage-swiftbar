"""Unit tests for llm-usage-swiftbar (stdlib unittest, no third-party deps)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from llm_usage import cli, config as config_mod, local_stats, pngbar, render as render_mod, service
from llm_usage.cache import Cache
from llm_usage.local_stats import DailyUsage, LocalStats, ModelTokenUsage, TokenTotals
from llm_usage.models import ProviderError, QuotaWindow, UsageSnapshot
from llm_usage.providers import qodercn

FIXED_NOW = datetime(2026, 12, 15, 16, 0).astimezone()
RESET_AT = datetime(2027, 1, 10, 0, 0).astimezone()
OK_SEQ = "\x1b[32m"
WARN_SEQ = "\x1b[38;5;172m"
CRITICAL_SEQ = "\x1b[31m"


def colored_title(value, suffix="", seq=OK_SEQ):
    return f"Qoder {seq}{value}\x1b[39m{suffix} | sfimage=bolt.fill ansi=true"


def sample_payload(**usage_overrides):
    usage = {
        "userType": "enterprise",
        "usageType": "orgResourcePackage",
        "expiresAt": 1799510400000,
        "refreshAt": 1799510400000,
        "totalUsagePercentage": 0.4454,
        "isQuotaExceeded": False,
        "userQuota": None,
        "addOnQuota": None,
        "orgResourcePackage": {
            "total": None,
            "cap": 10000,
            "used": 4454,
            "remaining": 5546,
            "percentage": 0.4454,
            "available": True,
            "unit": "credits",
        },
        "dedicatedResourcePackages": [],
    }
    usage.update(usage_overrides)
    return {"displayMode": "qoder", "qoderUsage": usage}


def make_snapshot(**overrides):
    base = dict(
        provider_id="qodercn",
        provider_name="Qoder CN",
        short_name="Qoder",
        icon="bolt.fill",
        plan="企业版",
        plan_code="enterprise",
        windows=[
            QuotaWindow(
                key="orgResourcePackage",
                label="组织额度包",
                used=4454,
                total=10000,
                remaining=5546,
                percentage=0.4454,
                unit="credits",
            )
        ],
        reset_at=RESET_AT,
        fetched_at=FIXED_NOW,
    )
    base.update(overrides)
    return UsageSnapshot(**base)


class MapUsageTests(unittest.TestCase):
    def test_enterprise_org_package_primary_window(self):
        snap = qodercn.map_usage(sample_payload(), now=FIXED_NOW)
        self.assertEqual(snap.provider_id, "qodercn")
        self.assertEqual(snap.plan, "企业版")
        primary = snap.primary_window
        self.assertIsNotNone(primary)
        self.assertEqual(primary.key, "orgResourcePackage")
        self.assertEqual(primary.label, "组织额度包")
        self.assertEqual(primary.used, 4454)
        self.assertEqual(primary.total, 10000)
        self.assertEqual(primary.remaining, 5546)
        self.assertAlmostEqual(primary.used_ratio, 0.4454)
        self.assertFalse(snap.exhausted)
        self.assertIsNotNone(snap.reset_at)
        expected_date = datetime.fromtimestamp(1799510400).astimezone().strftime("%Y-%m-%d")
        self.assertEqual(snap.reset_at.astimezone().strftime("%Y-%m-%d"), expected_date)

    def test_pro_user_quota_preferred_over_addon(self):
        payload = sample_payload(
            userType="pro",
            userQuota={"total": 1000, "used": 250, "remaining": 750, "percentage": 0.25},
            orgResourcePackage=None,
            addOnQuota={"total": 500, "used": 100, "remaining": 400, "percentage": 0.2},
        )
        snap = qodercn.map_usage(payload, now=FIXED_NOW)
        self.assertEqual(snap.plan, "Pro")
        self.assertEqual([w.key for w in snap.windows], ["userQuota", "addOnQuota"])
        self.assertEqual(snap.primary_window.label, "套餐额度")
        self.assertAlmostEqual(snap.primary_window.used_ratio, 0.25)
        secondary = snap.windows[1]
        self.assertEqual(secondary.label, "加量包")
        self.assertEqual(secondary.used, 100)

    def test_missing_fields_are_derived(self):
        payload = sample_payload(
            userType="free",
            orgResourcePackage={"total": 200, "used": 50},  # no remaining
            expiresAt=None,
            refreshAt=1799510400000,
        )
        snap = qodercn.map_usage(payload, now=FIXED_NOW)
        window = snap.primary_window
        self.assertEqual(snap.plan, "免费版")
        self.assertEqual(window.remaining, 150)
        self.assertAlmostEqual(window.used_ratio, 0.25)
        self.assertIsNotNone(snap.reset_at)

    def test_percentage_only_fallback(self):
        payload = sample_payload(
            userQuota=None,
            orgResourcePackage=None,
            addOnQuota=None,
            totalUsagePercentage=0.6,
        )
        snap = qodercn.map_usage(payload, now=FIXED_NOW)
        self.assertEqual(len(snap.windows), 1)
        self.assertEqual(snap.windows[0].key, "total")
        self.assertAlmostEqual(snap.primary_window.used_ratio, 0.6)

    def test_exhausted_flag_sets_notice(self):
        payload = sample_payload(isQuotaExceeded=True)
        snap = qodercn.map_usage(payload, now=FIXED_NOW)
        self.assertTrue(snap.exhausted)
        self.assertIn("已用尽", snap.notice)

    def test_dedicated_packages_are_listed_after_ranked_windows(self):
        payload = sample_payload(
            dedicatedResourcePackages=[
                {"total": 100, "used": 10, "remaining": 90, "percentage": 0.1},
                {"total": 200, "used": 20, "remaining": 180, "percentage": 0.1},
            ]
        )
        snap = qodercn.map_usage(payload, now=FIXED_NOW)
        labels = [w.label for w in snap.windows]
        self.assertEqual(labels, ["组织额度包", "专属资源包 1", "专属资源包 2"])

    def test_enterprise_display_mode(self):
        payload = {"displayMode": "enterprise", "enterpriseUsage": {"detailUrl": "https://example.test/admin"}}
        snap = qodercn.map_usage(payload, now=FIXED_NOW)
        self.assertEqual(snap.plan, "企业版")
        self.assertEqual(snap.windows, [])
        self.assertEqual(snap.detail_url, "https://example.test/admin")
        self.assertIn("管理后台", snap.notice)

    def test_unrecognized_payload_raises(self):
        with self.assertRaises(ProviderError):
            qodercn.map_usage({"displayMode": "qoder"})
        with self.assertRaises(ProviderError):
            qodercn.map_usage({"displayMode": "weird", "qoderUsage": {}})


class AuthDecryptTests(unittest.TestCase):
    def _encrypt(self, payload: dict, secret: str) -> bytes:
        key = hashlib.pbkdf2_hmac("sha1", secret.encode("utf-8"), b"saltysalt", 1003, 16).hex()
        proc = subprocess.run(
            [
                qodercn.OPENSSL_BIN,
                "enc",
                "-aes-128-cbc",
                "-K",
                key,
                "-iv",
                (b" " * 16).hex(),
            ],
            input=json.dumps(payload).encode("utf-8"),
            capture_output=True,
            check=True,
        )
        return b"v10" + proc.stdout

    @unittest.skipUnless(os.path.exists(qodercn.OPENSSL_BIN), "openssl not available")
    def test_decrypt_roundtrip(self):
        payload = {"schemaVersion": 1, "token": "unit-test-token", "expiresAt": "2027-01-06T13:14:07Z"}
        blob = self._encrypt(payload, "test-secret")
        self.assertEqual(qodercn.decrypt_auth_blob(blob, "test-secret"), payload)

    def test_bad_prefix_rejected(self):
        with self.assertRaises(ProviderError):
            qodercn.decrypt_auth_blob(b"v11-not-supported", "secret")

    @unittest.skipUnless(os.path.exists(qodercn.OPENSSL_BIN), "openssl not available")
    def test_invalid_payload_rejected(self):
        blob = self._encrypt({"schemaVersion": 2, "token": "x"}, "secret")
        with self.assertRaises(ProviderError):
            qodercn.decrypt_auth_blob(blob, "secret")

    @unittest.skipUnless(os.path.exists(qodercn.OPENSSL_BIN), "openssl not available")
    def test_wrong_secret_rejected(self):
        blob = self._encrypt({"schemaVersion": 1, "token": "x"}, "right-secret")
        with self.assertRaises(ProviderError):
            qodercn.decrypt_auth_blob(blob, "wrong-secret")


class PngBarTests(unittest.TestCase):
    def test_png_header_and_dimensions(self):
        png = pngbar.render_bar_png(0.4454, "light", "ok", width=40, height=10, supersample=2)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", png[16:24])
        self.assertEqual((width, height), (40, 10))

    def test_edges_and_severity_palettes(self):
        for ratio in (0.0, 0.001, 0.5, 1.0):
            for variant in ("light", "dark"):
                for severity in ("ok", "warn", "critical"):
                    png = pngbar.render_bar_png(ratio, variant, severity, width=16, height=6, supersample=2)
                    self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(pngbar.severity_for(0.1), "ok")
        self.assertEqual(pngbar.severity_for(0.59), "ok")
        self.assertEqual(pngbar.severity_for(0.6), "warn")
        self.assertEqual(pngbar.severity_for(0.79), "warn")
        self.assertEqual(pngbar.severity_for(0.8), "critical")
        self.assertEqual(pngbar.severity_for(0.95), "critical")

    def test_bar_images_base64_roundtrip(self):
        light_b64, dark_b64 = pngbar.bar_images_b64(0.5, "ok")
        self.assertTrue(base64.b64decode(light_b64).startswith(b"\x89PNG"))
        self.assertTrue(base64.b64decode(dark_b64).startswith(b"\x89PNG"))
        self.assertNotEqual(light_b64, dark_b64)


class CacheAndServiceTests(unittest.TestCase):
    class FakeProvider:
        id = "fake"
        name = "Fake CN"
        short_name = "Fake"
        icon = "bolt.fill"
        error_hint = "请检查登录"
        app_name = "Fake App"
        usage_url = "https://example.test/usage"

        def __init__(self):
            self.calls = 0
            self.fail = False

        def fetch(self, now=None):
            self.calls += 1
            if self.fail:
                raise ProviderError("网络请求失败，请检查网络连接")
            return make_snapshot(
                provider_id=self.id,
                provider_name=self.name,
                short_name=self.short_name,
                fetched_at=now or FIXED_NOW,
            )

    def test_cache_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            self.assertIsNone(cache.load("qodercn"))
            snap = make_snapshot()
            cache.save(snap)
            loaded = cache.load("qodercn")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.to_dict(), snap.to_dict())
            self.assertEqual(oct(os.stat(Path(tmp) / "qodercn.json").st_mode & 0o777), "0o600")

    def test_cache_ignores_corrupted_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            (Path(tmp) / "qodercn.json").write_text("{broken", encoding="utf-8")
            self.assertIsNone(cache.load("qodercn"))

    def test_ttl_reuses_recent_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            provider = self.FakeProvider()
            first = service.collect_provider(provider, cache, FIXED_NOW)
            self.assertEqual(provider.calls, 1)
            self.assertEqual(first.snapshot.source, "live")
            second = service.collect_provider(provider, cache, FIXED_NOW + timedelta(seconds=10))
            self.assertEqual(provider.calls, 1)
            self.assertEqual(second.snapshot.source, "live")
            service.collect_provider(provider, cache, FIXED_NOW + timedelta(seconds=60))
            self.assertEqual(provider.calls, 2)

    def test_failure_falls_back_to_stale_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            provider = self.FakeProvider()
            service.collect_provider(provider, cache, FIXED_NOW)
            provider.fail = True
            result = service.collect_provider(provider, cache, FIXED_NOW + timedelta(minutes=5))
            self.assertIsNone(result.error)
            self.assertIsNotNone(result.snapshot)
            self.assertEqual(result.snapshot.source, "cache")
            self.assertIn("缓存数据", result.snapshot.warning)
            self.assertEqual(result.snapshot.fetched_at, FIXED_NOW)

    def test_failure_without_cache_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            provider = self.FakeProvider()
            provider.fail = True
            result = service.collect_provider(provider, cache, FIXED_NOW)
            self.assertIsNone(result.snapshot)
            self.assertEqual(result.error, "网络请求失败，请检查网络连接")
            self.assertEqual(result.hint, "请检查登录")
            self.assertEqual(result.app_name, "Fake App")


class RenderTests(unittest.TestCase):
    def _result(self, **overrides):
        snap = make_snapshot(**overrides)
        return service._result(qodercn.QoderCNProvider(), snapshot=snap)

    def test_title_and_body_layout(self):
        output = render_mod.render(
            [self._result()],
            config={"title_mode": "used_percent"},
            launcher="/tmp/llm-usage.1m.sh",
            interval="1m",
            now=FIXED_NOW,
        )
        lines = output.splitlines()
        self.assertEqual(lines[0], colored_title("45%"))
        self.assertEqual(lines[1], "---")
        joined = "\n".join(lines)
        self.assertIn("**Qoder CN** | md=true size=15 sfimage=bolt.fill", joined)
        self.assertIn("企业版 · 组织额度包 | size=12", joined)
        self.assertIn("**44.5%** 已使用 | md=true size=22", joined)
        self.assertIn('badge="4,454 / 10,000"', joined)
        self.assertIn("剩余 5,546 额度", joined)
        self.assertIn("额度重置 2027-01-10 · 26 天后", joined)
        self.assertIn("更新于 16:00", joined)
        self.assertIn("badge=实时", joined)
        self.assertIn("立即刷新 | size=13 sfimage=arrow.clockwise refresh=true", joined)
        self.assertIn("--1 分钟 | checked=true", joined)
        self.assertIn("--5 分钟 | bash=/tmp/llm-usage.1m.sh param1=interval param2=5m terminal=false", joined)
        self.assertIn("--已用百分比 | checked=true", joined)
        self.assertIn("param1=config param2=title_mode param3=icon terminal=false refresh=true", joined)
        self.assertIn("打开 Qoder CN", joined)
        self.assertIn("href=https://qoder.cn/account/usage?client=qoder&sourceType=IDE", joined)

    def test_progress_bar_image_line_is_valid(self):
        output = render_mod.render([self._result()], launcher="/tmp/p.sh", now=FIXED_NOW)
        image_line = next(line for line in output.splitlines() if line.startswith(" | image="))
        self.assertTrue(image_line.startswith(" | image="))
        self.assertIn("width=300 height=10", image_line)
        image_value = image_line.split("image=", 1)[1].split(" ", 1)[0]
        light_b64, dark_b64 = image_value.split(",")
        self.assertTrue(base64.b64decode(light_b64).startswith(b"\x89PNG"))
        self.assertTrue(base64.b64decode(dark_b64).startswith(b"\x89PNG"))

    def test_title_modes(self):
        result = self._result()
        cases = {
            "used_percent": colored_title("45%"),
            "used_percent_quota": colored_title("45%", " · 4.5k/10k"),
            "remaining_percent": colored_title("余55%"),
            "remaining": ":bolt.fill: Qoder 余5.5k",
        }
        for mode, expected in cases.items():
            header = render_mod.render([result], config={"title_mode": mode}, now=FIXED_NOW).splitlines()[0]
            self.assertEqual(header, expected)
        header = render_mod.render([result], config={"title_mode": "icon"}, now=FIXED_NOW).splitlines()[0]
        self.assertEqual(header, " | sfimage=bolt.fill")

    def test_title_percentage_color_follows_severity(self):
        warn = self._result(
            windows=[QuotaWindow(key="org", label="组织额度包", used=700, total=1000, remaining=300, percentage=0.7)]
        )
        header = render_mod.render([warn], config={"title_mode": "used_percent"}, now=FIXED_NOW).splitlines()[0]
        self.assertEqual(header, colored_title("70%", seq=WARN_SEQ))

        critical = self._result(
            windows=[QuotaWindow(key="org", label="组织额度包", used=850, total=1000, remaining=150, percentage=0.85)]
        )
        header = render_mod.render([critical], config={"title_mode": "used_percent"}, now=FIXED_NOW).splitlines()[0]
        self.assertEqual(header, colored_title("85%", seq=CRITICAL_SEQ))
        # Only the percentage is ANSI-colored; no inline :symbol: in that case.
        self.assertNotIn(":bolt.fill:", header)
        self.assertIn("sfimage=bolt.fill", header)
        self.assertIn("ansi=true", header)
        self.assertNotIn("color=", header)

    def test_error_state_renders_title_and_hint(self):
        result = service._result(qodercn.QoderCNProvider(), error="Qoder CN 登录状态已过期，请打开 Qoder CN 重新登录")
        output = render_mod.render([result], launcher="/tmp/p.sh", now=FIXED_NOW)
        lines = output.splitlines()
        self.assertEqual(lines[0], ":bolt.fill: Qoder --")
        self.assertIn("无法读取用量：Qoder CN 登录状态已过期", output)
        self.assertIn(qodercn.ERROR_HINT, output)
        self.assertIn("refresh=true", output)

    def test_cached_snapshot_shows_warning_and_badge(self):
        result = self._result(
            source="cache",
            warning="实时更新失败，显示 15:58 的缓存数据",
        )
        output = render_mod.render([result], now=FIXED_NOW)
        self.assertIn("实时更新失败，显示 15:58 的缓存数据", output)
        self.assertIn("badge=缓存", output)

    def test_secondary_windows_and_enterprise_notice(self):
        windows = [
            QuotaWindow(key="userQuota", label="套餐额度", used=250, total=1000, remaining=750, percentage=0.25),
            QuotaWindow(key="addOnQuota", label="加量包", used=100, total=500, remaining=400, percentage=0.2),
        ]
        result = self._result(windows=windows)
        output = render_mod.render([result], now=FIXED_NOW)
        self.assertIn("加量包 | size=13", output)
        self.assertIn('badge="100 / 500 · 20%"', output)

        enterprise = service._result(
            qodercn.QoderCNProvider(),
            snapshot=make_snapshot(
                windows=[],
                reset_at=None,
                detail_url="https://example.test/admin",
                notice="企业账户用量请在管理后台查看",
            ),
        )
        output = render_mod.render([enterprise], now=FIXED_NOW)
        self.assertEqual(output.splitlines()[0], ":bolt.fill: Qoder --")
        self.assertIn("企业账户用量请在管理后台查看", output)
        self.assertIn("href=https://example.test/admin", output)

    def test_exhausted_state(self):
        result = self._result(
            windows=[QuotaWindow(key="org", label="组织额度包", used=10000, total=10000, remaining=0, percentage=1.0)],
            exhausted=True,
            notice="额度已用尽，请升级套餐或等待重置",
        )
        output = render_mod.render([result], config={"title_mode": "used_percent"}, now=FIXED_NOW)
        self.assertEqual(output.splitlines()[0], colored_title("100%", seq=CRITICAL_SEQ))
        self.assertIn("**100%** 已使用", output)
        self.assertIn("color=#B05E63,#E39A9A", output)
        self.assertIn("剩余 0 额度", output)
        self.assertIn("额度已用尽", output)

    def test_multiple_providers_render_with_separator(self):
        first = self._result()
        second = service._result(qodercn.QoderCNProvider(), snapshot=make_snapshot(provider_id="other"))
        second.short_name = "Other"
        output = render_mod.render([first, second], now=FIXED_NOW)
        self.assertEqual(output.splitlines()[0], colored_title("45%"))
        self.assertGreaterEqual(output.splitlines().count("---"), 3)
        self.assertEqual(output.count("**Qoder CN**"), 2)


class LocalStatsTests(unittest.TestCase):
    def _make_qoder_db(self, path, rows):
        con = sqlite3.connect(path)
        try:
            con.execute("CREATE TABLE chat_sessions (session_id TEXT PRIMARY KEY, model TEXT)")
            con.execute(
                "CREATE TABLE chat_session_messages ("
                "session_id TEXT, message_id TEXT, sequence INTEGER, "
                "created_at INTEGER, turn_total_tokens INTEGER, "
                "PRIMARY KEY(session_id, message_id, sequence))"
            )
            for index, (session_id, model, when, tokens) in enumerate(rows):
                con.execute(
                    "INSERT OR IGNORE INTO chat_sessions(session_id, model) VALUES (?, ?)",
                    (session_id, model),
                )
                con.execute(
                    "INSERT INTO chat_session_messages"
                    "(session_id, message_id, sequence, created_at, turn_total_tokens) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (session_id, f"assistant:{index}", 0, int(when.timestamp() * 1000), tokens),
                )
            con.commit()
        finally:
            con.close()

    def _iso_utc(self, local_dt):
        return local_dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def test_qoder_local_stats_windows_and_model_labels(self):
        day = lambda n, hour=10, minute=0: FIXED_NOW.replace(hour=hour, minute=minute, second=0, microsecond=0) - timedelta(days=n)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "main.sqlite"
            self._make_qoder_db(
                db,
                [
                    ("s1", "dfmodel", day(0, 0, 5), 100),
                    ("s1", "dfmodel", day(1, 23, 55), 200),
                    ("s1", "dfmodel", day(6), 400),
                    ("s1", "dfmodel", day(7), 800),
                    ("s1", "dfmodel", day(13), 1600),
                    ("s1", "dfmodel", day(14), 3200),
                    ("s2", "jmodel", day(2), 50),
                ],
            )
            stats = local_stats.collect_local_stats(
                now=FIXED_NOW,
                qoder_db=db,
                claude_dir=Path(tmp) / "no-claude",
            )
            self.assertEqual(stats.warnings, [])
            by_id = {m.model_id: m for m in stats.models}
            deepseek = by_id["dfmodel"]
            self.assertEqual(deepseek.model, "DeepSeek-Flash")
            self.assertEqual(deepseek.source_id, "qodercn-local")
            self.assertEqual(deepseek.window("today").total, 100)
            self.assertEqual(deepseek.window("today").count, 1)
            self.assertEqual(deepseek.window("7d").total, 700)
            self.assertEqual(deepseek.window("7d").count, 3)
            self.assertEqual(deepseek.window("14d").total, 3100)
            self.assertEqual(deepseek.window("14d").count, 5)
            self.assertFalse(deepseek.window("14d").has_breakdown)
            step = by_id["jmodel"]
            self.assertEqual(step.model, "Step-5")
            self.assertEqual(step.window("today").total, 0)
            self.assertEqual(step.window("7d").total, 50)
            self.assertEqual(step.window("14d").total, 50)
            self.assertEqual(stats.models[0].model, "DeepSeek-Flash")
            qoder_daily = [entry for entry in stats.daily if entry.source_id == "qodercn-local"]
            self.assertEqual(len(qoder_daily), 6)
            self.assertEqual(sum(entry.total for entry in qoder_daily), 3150)
            self.assertEqual(qoder_daily[0].date, day(13).date().isoformat())
            self.assertEqual(qoder_daily[-1].date, day(0).date().isoformat())

    def test_claude_stats_dedupe_across_lines_and_files(self):
        day = lambda n: FIXED_NOW.replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=n)
        with tempfile.TemporaryDirectory() as tmp:
            projects = Path(tmp) / "projects"
            (projects / "a").mkdir(parents=True)
            records_a = [
                {"type": "assistant", "timestamp": self._iso_utc(day(0)),
                 "message": {"id": "m1", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 10, "output_tokens": 5,
                     "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000}}},
                # streaming duplicate of m1 in same file
                {"type": "assistant", "timestamp": self._iso_utc(day(0)),
                 "message": {"id": "m1", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 10, "output_tokens": 5,
                     "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000}}},
                {"type": "assistant", "timestamp": self._iso_utc(day(1)),
                 "message": {"id": "m2", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 1, "output_tokens": 2,
                     "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4}}},
                {"type": "assistant", "timestamp": self._iso_utc(day(6)),
                 "message": {"id": "m3", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 100, "output_tokens": 0,
                     "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}},
                {"type": "assistant", "timestamp": self._iso_utc(day(7)),
                 "message": {"id": "m4", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 1000, "output_tokens": 0,
                     "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}},
                {"type": "assistant", "timestamp": self._iso_utc(day(14)),
                 "message": {"id": "m5", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 9999, "output_tokens": 0,
                     "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}},
                {"type": "assistant", "timestamp": self._iso_utc(day(0)),
                 "message": {"id": "syn", "model": "<synthetic>", "usage": {
                     "input_tokens": 0, "output_tokens": 0}}},
                {"type": "user", "timestamp": self._iso_utc(day(0)),
                 "message": {"id": "u1", "usage": {"input_tokens": 99}}},
            ]
            (projects / "a" / "one.jsonl").write_text(
                "\n".join(json.dumps(r) for r in records_a) + "\nnot json\n",
                encoding="utf-8",
            )
            # m1 duplicated in another project file: still counted once globally.
            records_b = [
                {"type": "assistant", "timestamp": self._iso_utc(day(0)),
                 "message": {"id": "m1", "model": "claude-opus-5.5", "usage": {
                     "input_tokens": 10, "output_tokens": 5,
                     "cache_creation_input_tokens": 100, "cache_read_input_tokens": 1000}}},
            ]
            (projects / "b").mkdir()
            (projects / "b" / "two.jsonl").write_text(
                "\n".join(json.dumps(r) for r in records_b) + "\n",
                encoding="utf-8",
            )
            stats = local_stats.collect_local_stats(
                now=FIXED_NOW,
                qoder_db=Path(tmp) / "missing.sqlite",
                claude_dir=projects,
            )
            self.assertEqual(stats.warnings, [])
            self.assertEqual(len(stats.models), 1)
            model = stats.models[0]
            self.assertEqual(model.model, "claude-opus-5.5")
            self.assertEqual(model.source_id, "claude-code")
            today = model.window("today")
            self.assertEqual(today.total, 1115)
            self.assertEqual(today.input, 10)
            self.assertEqual(today.output, 5)
            self.assertEqual(today.cache_write, 100)
            self.assertEqual(today.cache_read, 1000)
            self.assertEqual(today.input + today.output + today.cache == today.total, True)
            self.assertEqual(today.count, 1)
            self.assertTrue(today.has_breakdown)
            self.assertEqual(model.window("7d").total, 1115 + 10 + 100)
            self.assertEqual(model.window("7d").count, 3)
            self.assertEqual(model.window("14d").total, 1115 + 10 + 100 + 1000)
            self.assertEqual(model.window("14d").count, 4)
            self.assertEqual(
                [(entry.date, entry.source_id, entry.total, entry.count) for entry in stats.daily],
                [
                    (day(7).date().isoformat(), "claude-code", 1000, 1),
                    (day(6).date().isoformat(), "claude-code", 100, 1),
                    (day(1).date().isoformat(), "claude-code", 10, 1),
                    (FIXED_NOW.date().isoformat(), "claude-code", 1115, 1),
                ],
            )

    def test_local_stats_cache_roundtrip_and_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Cache(Path(tmp))
            stats = LocalStats(
                generated_at=FIXED_NOW,
                models=[
                    ModelTokenUsage(
                        model_id="dfmodel",
                        model="DeepSeek-Flash",
                        source_id="qodercn-local",
                        source_name="Qoder CN",
                        windows={
                            "today": TokenTotals(total=10, count=1),
                            "7d": TokenTotals(total=20, count=2),
                            "14d": TokenTotals(total=30, count=3),
                        },
                    )
                ],
                daily=[
                    DailyUsage(
                        date=FIXED_NOW.date().isoformat(),
                        source_id="qodercn-local",
                        source_name="Qoder CN",
                        total=10,
                        count=1,
                    )
                ],
                warnings=[],
            )
            cache.save_local_stats(stats)
            path = Path(tmp) / "local_stats.json"
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            loaded = cache.load_local_stats()
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.models[0].window("14d").total, 30)
            self.assertEqual(loaded.models[0].model, "DeepSeek-Flash")
            self.assertEqual(len(loaded.daily), 1)
            self.assertEqual(loaded.daily[0].total, 10)
            legacy = LocalStats.from_dict(
                {"generated_at": FIXED_NOW.isoformat(), "models": []}
            )
            self.assertEqual(legacy.daily, [])

            with mock.patch.object(service.local_stats_mod, "collect_local_stats") as collector:
                fresh = service.collect_local_stats(cache, FIXED_NOW + timedelta(seconds=5), ttl=20)
                collector.assert_not_called()
                self.assertEqual(fresh.models[0].window("7d").count, 2)

            refreshed = LocalStats(generated_at=FIXED_NOW + timedelta(seconds=30), models=[])
            with mock.patch.object(service.local_stats_mod, "collect_local_stats", return_value=refreshed) as collector:
                got = service.collect_local_stats(cache, FIXED_NOW + timedelta(seconds=30), ttl=20)
                collector.assert_called_once()
                self.assertEqual(got.models, [])

            path.write_text("{broken", encoding="utf-8")
            self.assertIsNone(cache.load_local_stats())

    def test_render_local_stats_section(self):
        stats = LocalStats(
            generated_at=FIXED_NOW,
            models=[
                ModelTokenUsage(
                    model_id="dfmodel",
                    model="DeepSeek-Flash",
                    source_id="qodercn-local",
                    source_name="Qoder CN",
                    windows={
                        "today": TokenTotals(total=1_681_833, count=1),
                        "7d": TokenTotals(total=300_212_573, count=103),
                        "14d": TokenTotals(total=300_212_573, count=103),
                    },
                ),
                ModelTokenUsage(
                    model_id="claude-opus-5.5",
                    model="claude-opus-5.5",
                    source_id="claude-code",
                    source_name="Claude Code",
                    windows={
                        "today": TokenTotals(total=0, count=0, has_breakdown=True),
                        "7d": TokenTotals(total=20_710_242, count=127, has_breakdown=True),
                        "14d": TokenTotals(
                            total=598_057_224,
                            input=10_127_042,
                            output=1_557_006,
                            cache_write=292_590_743,
                            cache_read=293_782_433,
                            count=1695,
                            has_breakdown=True,
                        ),
                    },
                ),
            ],
            daily=[
                DailyUsage(
                    date=(FIXED_NOW - timedelta(days=2)).date().isoformat(),
                    source_id="claude-code",
                    source_name="Claude Code",
                    total=50_000_000,
                    count=10,
                ),
                DailyUsage(
                    date=FIXED_NOW.date().isoformat(),
                    source_id="qodercn-local",
                    source_name="Qoder CN",
                    total=1_681_833,
                    count=1,
                ),
            ],
            warnings=["Claude Code 本地 Token 记录读取失败"],
        )
        output = render_mod.render([], local_stats=stats, now=FIXED_NOW)
        lines = output.splitlines()
        self.assertEqual(lines[0], "LLM 用量 --")
        joined = "\n".join(lines)
        self.assertIn("**本地 Token 用量**", joined)
        self.assertIn("近14天每日 Token（青绿 Qoder CN · 杏橘 Claude Code，左旧右新）", joined)
        chart_line = next(item for item in lines if " image=" in item)
        self.assertIn("width=300 height=95", chart_line)
        light_b64, dark_b64 = chart_line.split("image=", 1)[1].split(" ", 1)[0].split(",")
        for encoded in (light_b64, dark_b64):
            png = base64.b64decode(encoded)
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(struct.unpack(">II", png[16:24]), (600, 190))
        self.assertIn('DeepSeek-Flash · Qoder CN | size=13 badge="近14天 300.2M"', joined)
        self.assertIn("今日 1.7M · 近7天 300.2M · 近14天 300.2M（103 轮）", joined)
        self.assertIn('claude-opus-5.5 · Claude Code | size=13 badge="近14天 598.1M"', joined)
        self.assertIn("今日 -- · 近7天 20.7M · 近14天 598.1M（1,695 条响应）", joined)
        self.assertIn("近14天：输入 10.1M · 输出 1.6M · 缓存 586.4M", joined)
        self.assertIn("Claude Code 本地 Token 记录读取失败", joined)
        self.assertIn("立即刷新", joined)

    def test_cli_json_includes_local_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "main.sqlite"
            self._make_qoder_db(
                db,
                [("s1", "dfmodel", datetime.now().astimezone(), 1234)],
            )
            env = {
                "LLM_USAGE_CONFIG_DIR": tmp,
                "LLM_USAGE_CACHE_DIR": tmp + "/cache",
                "LLM_USAGE_QODER_DB": str(db),
                "LLM_USAGE_CLAUDE_DIR": tmp + "/no-claude",
                "LLM_USAGE_PLUGIN_PATH": "/tmp/llm-usage.1m.sh",
            }
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env), mock.patch.object(cli, "get_providers", return_value=[]):
                with mock.patch("sys.stdout", buf):
                    rc = cli.main(["--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["providers"], [])
            models = payload["local_stats"]["models"]
            self.assertEqual(len(models), 1)
            self.assertEqual(models[0]["model"], "DeepSeek-Flash")
            self.assertEqual(models[0]["windows"]["today"]["total"], 1234)
            daily = payload["local_stats"]["daily"]
            self.assertEqual(len(daily), 1)
            self.assertEqual(daily[0]["source_id"], "qodercn-local")
            self.assertEqual(daily[0]["total"], 1234)

    def test_daily_chart_series_and_png(self):
        end = FIXED_NOW.date()
        stats = LocalStats(
            generated_at=FIXED_NOW,
            daily=[
                DailyUsage(
                    date=(end - timedelta(days=14)).isoformat(),
                    source_id="claude-code",
                    source_name="Claude Code",
                    total=999,
                ),
                DailyUsage(
                    date=(end - timedelta(days=1)).isoformat(),
                    source_id="claude-code",
                    source_name="Claude Code",
                    total=40,
                ),
                DailyUsage(
                    date=end.isoformat(),
                    source_id="qodercn-local",
                    source_name="Qoder CN",
                    total=30,
                ),
                DailyUsage(
                    date=end.isoformat(),
                    source_id="claude-code",
                    source_name="Claude Code",
                    total=20,
                ),
            ],
        )
        chart = render_mod._daily_chart_data(stats)
        self.assertIsNotNone(chart)
        caption, labels, series = chart
        self.assertIn("青绿 Qoder CN", caption)
        self.assertIn("杏橘 Claude Code", caption)
        self.assertEqual(len(labels), 14)
        self.assertEqual(labels[-1], end.strftime("%d"))
        self.assertEqual(list(series), ["qodercn-local", "claude-code"])
        self.assertEqual(series["qodercn-local"][-1], 30)
        self.assertEqual(series["claude-code"][-1], 20)
        self.assertEqual(series["claude-code"][-2], 40)
        self.assertEqual(sum(series["claude-code"]), 60)

        png = pngbar.render_daily_chart_png(
            labels,
            [((111, 175, 150), series["qodercn-local"]), ((216, 158, 122), series["claude-code"])],
            "light",
            width=280,
            height=100,
        )
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        width, height, pixels = self._decode_png(png)
        self.assertEqual((width, height), (280, 100))
        self.assertIn(bytes((111, 175, 150, 255)), pixels)
        self.assertIn(bytes((216, 158, 122, 255)), pixels)
        self.assertIn(b"\x00\x00\x00\x00", pixels)

        light_b64, dark_b64 = pngbar.chart_images_b64(
            ["05", "06"],
            {"qodercn-local": [10, 20], "unknown-source": [5, 15]},
            width=240,
            height=90,
        )
        self.assertTrue(base64.b64decode(light_b64).startswith(b"\x89PNG"))
        self.assertTrue(base64.b64decode(dark_b64).startswith(b"\x89PNG"))
        self.assertNotEqual(light_b64, dark_b64)
        empty = pngbar.render_daily_chart_png([], [], width=240, height=90)
        self.assertEqual(self._decode_png(empty)[:2], (1, 1))

    def _decode_png(self, png):
        offset = 8
        idat = b""
        width = height = 0
        while offset < len(png):
            length = struct.unpack(">I", png[offset : offset + 4])[0]
            tag = png[offset + 4 : offset + 8]
            data = png[offset + 8 : offset + 8 + length]
            if tag == b"IHDR":
                width, height = struct.unpack(">II", data[:8])
            elif tag == b"IDAT":
                idat += data
            offset += length + 12
        raw = zlib.decompress(idat)
        stride = width * 4 + 1
        pixels = bytearray()
        for y in range(height):
            row = raw[y * stride : (y + 1) * stride]
            self.assertEqual(row[0], 0)
            pixels.extend(row[1:])
        return width, height, bytes(pixels)


class ConfigAndCliTests(unittest.TestCase):
    def test_config_roundtrip_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LLM_USAGE_CONFIG_DIR": tmp}):
                self.assertEqual(config_mod.load_config()["title_mode"], "used_percent")
                self.assertTrue(config_mod.set_title_mode("icon"))
                self.assertEqual(config_mod.load_config()["title_mode"], "icon")
                self.assertFalse(config_mod.set_title_mode("bogus"))
                self.assertEqual(config_mod.load_config()["title_mode"], "icon")
                (Path(tmp) / "config.json").write_text("not json", encoding="utf-8")
                self.assertEqual(config_mod.load_config()["title_mode"], "used_percent")

    def test_detect_interval(self):
        self.assertEqual(cli.detect_interval("/x/llm-usage.5m.sh"), "5m")
        self.assertEqual(cli.detect_interval("/x/llm-usage.30s.sh"), "30s")
        self.assertEqual(cli.detect_interval("/x/something-else.sh"), "1m")
        self.assertEqual(cli.detect_interval(""), "1m")

    def test_cli_json_and_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "LLM_USAGE_CONFIG_DIR": tmp,
                "LLM_USAGE_CACHE_DIR": tmp + "/cache",
                "LLM_USAGE_PLUGIN_PATH": "/tmp/llm-usage.1m.sh",
            }
            with mock.patch.dict(os.environ, env):
                self.assertEqual(cli.main(["config", "title_mode", "remaining"]), 0)
                self.assertEqual(config_mod.load_config()["title_mode"], "remaining")
                self.assertEqual(cli.main(["config", "title_mode", "nope"]), 2)

    def test_swiftbar_metadata_in_launcher(self):
        template = (PROJECT_ROOT / "plugin" / "llm-usage.1m.sh").read_text(encoding="utf-8")
        self.assertIn("<swiftbar.refreshOnOpen>true</swiftbar.refreshOnOpen>", template)
        self.assertIn("<swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>", template)
        self.assertIn("__PROJECT_DIR__", template)


if __name__ == "__main__":
    unittest.main()
