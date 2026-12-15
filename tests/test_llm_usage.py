"""Unit tests for llm-usage-swiftbar (stdlib unittest, no third-party deps)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from llm_usage import cli, config as config_mod, pngbar, render as render_mod, service
from llm_usage.cache import Cache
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
