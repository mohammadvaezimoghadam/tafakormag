import io
import json
import zipfile
import tempfile
from django.contrib.auth import get_user_model
from django.test import TestCase, Client, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import resolve
from rest_framework.authtoken.models import Token
from apps.ota.models import App, BaseRelease, Patch, PatchArtifact, Release, TelemetryReport
from apps.ota.services import AppService, PatchService, ReleaseService, StoreReleaseService


class OtaLifecycleTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.app = App.objects.create(
            name="Quran Tafakor",
            app_id="quran_tafakor",
            package_name="com.qurantafakor.app",
            is_active=True
        )

    def test_store_update_priority_over_current_patch(self):
        """
        کاربر روی بیلد ۱ است و پچ فعال 1.0.14 را نصب دارد.
        نسخه جدیدتر کافه‌بازار (BaseRelease بیلد ۲) فعال شده است.
        سرور باید به‌جای پچ، پاسخ STORE_UPDATE_REQUIRED (لینک کافه‌بازار) برگرداند!
        """
        base_v1 = BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.0+1",
            build_number=1,
            version_string="1.0.0",
            is_active=False
        )
        Patch.objects.create(
            app=self.app,
            base_release=base_v1,
            version="1.0.14",
            patch_number=14,
            status="active"
        )
        BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.1+2",
            build_number=2,
            version_string="1.0.1",
            channel="stable",
            is_mandatory=True,
            release_notes="آپدیت مهم از کافه‌بازار",
            is_active=True
        )

        res = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.0+1",
            base_build_number=1,
            current_patch_version="1.0.14"
        )

        self.assertEqual(res["status"], "STORE_UPDATE_REQUIRED")
        self.assertEqual(res["store"]["latest_version"], "1.0.1")
        self.assertTrue(res["store"]["is_mandatory"])
        self.assertEqual(res["store"]["message"], "آپدیت مهم از کافه‌بازار")
        self.assertIn("bazaar://", res["store"]["store_url"])

    def test_client_on_latest_build_is_up_to_date_when_no_patch(self):
        """
        کاربر APK بیلد ۲ را نصب کرده است.
        سرور هنوز هیچ پچی برای بیلد ۲ منتشر نکرده است.
        سرور باید وضعیت UP_TO_DATE برگرداند.
        """
        dummy_apk = SimpleUploadedFile("app-release.apk", b"PKtestapkpayload", content_type="application/vnd.android.package-archive")
        ReleaseService.publish_release(
            app_id="quran_tafakor",
            file_obj=dummy_apk,
            version_name="1.0.1",
            version_code=2,
            activate=True
        )

        res = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+2",
            base_build_number=2,
            current_patch_version=""
        )

        self.assertEqual(res["status"], "UP_TO_DATE")

    def test_patch_delivery_when_builds_match(self):
        """
        کاربر روی بیلد ۱ است و پچ قدیمی 1.0.13 دارد.
        پچ جدید 1.0.14 برای بیلد ۱ فعال است و نسخه نصبی جدیدی هم نیامده است.
        سرور باید پچ دارت 1.0.14 را ارسال کند.
        """
        base_v1 = BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.0+1",
            build_number=1,
            version_string="1.0.0",
            is_active=True
        )
        Patch.objects.create(
            app=self.app,
            base_release=base_v1,
            version="1.0.14",
            patch_number=14,
            status="active",
            filename="patch.zip"
        )

        res = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.0+1",
            base_build_number=1,
            current_patch_version="1.0.13"
        )

        self.assertEqual(res["status"], "PATCH_AVAILABLE")
        self.assertEqual(res["update_type"], "patch")
        self.assertEqual(res["patch"]["version"], "1.0.14")

    def test_store_update_fallback_when_no_direct_apk_file(self):
        """
        بیلد ۲ در استور فعال است ولی فایل APK مستقیم در سرور آپلود نشده است.
        سرور باید به درستی STORE_UPDATE_REQUIRED برگرداند.
        """
        BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.1+2",
            build_number=2,
            version_string="1.0.1",
            is_active=True
        )

        res = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.0+1",
            base_build_number=1,
            current_patch_version=""
        )

        self.assertEqual(res["status"], "STORE_UPDATE_REQUIRED")
        self.assertEqual(res["store"]["latest_version"], "1.0.1")

    def test_publish_release_calculates_hashes_beta_only_and_never_touches_store(self):
        """
        بررسی آپلود APK بتا برای کارفرما (فقط beta مجاز است، هش محاسبه می‌شود و Stable را درگیر نمی‌کند)
        """
        payload = b"SampleAPKContentForTestingMd5"
        dummy_apk = SimpleUploadedFile("app-release.apk", payload, content_type="application/vnd.android.package-archive")

        # Stable APK upload must be rejected cleanly
        with self.assertRaises(ValueError):
            ReleaseService.publish_release(
                app_id="quran_tafakor",
                file_obj=dummy_apk,
                version_name="1.0.2",
                version_code=3,
                channel="stable",
                activate=True,
            )

        dummy_apk.seek(0)
        release = ReleaseService.publish_release(
            app_id="quran_tafakor",
            file_obj=dummy_apk,
            version_name="1.0.2",
            version_code=3,
            channel="beta",
            activate=True,
        )

        self.assertEqual(release.size_bytes, len(payload))
        self.assertEqual(release.channel, "beta")
        self.assertTrue(len(release.md5) > 0)
        self.assertTrue(len(release.sha256) > 0)

        # Must NOT pollute BaseRelease (Store / Cafe Bazaar)
        self.assertIsNone(BaseRelease.objects.filter(release_name="1.0.2+3").first())

    def test_reuploading_same_version_code_replaces_cleanly(self):
        """
        اگر توسعه‌دهنده بیلد ۲ بتا را مجدداً آپلود کند،
        سیستم رکورد قبلی را آرشیو و فایل جدید را جایگزین می‌کند.
        """
        apk1 = SimpleUploadedFile("app-release.apk", b"APK_OLD_CONTENT", content_type="application/vnd.android.package-archive")
        r1 = ReleaseService.publish_release(
            app_id="quran_tafakor",
            file_obj=apk1,
            version_name="1.0.1",
            version_code=2,
            channel="beta",
            activate=True
        )

        apk2 = SimpleUploadedFile("app-release.apk", b"APK_NEW_CONTENT_FIXED", content_type="application/vnd.android.package-archive")
        r2 = ReleaseService.publish_release(
            app_id="quran_tafakor",
            file_obj=apk2,
            version_name="1.0.1",
            version_code=2,
            channel="beta",
            activate=True
        )

        r1.refresh_from_db()
        self.assertEqual(r1.status, "archived")
        self.assertEqual(r2.status, "active")
        self.assertEqual(self.app.active_beta_release.id, r2.id)

    def test_http_api_v1_ota_check_endpoint(self):
        """
        تست سطح HTTP اندپوینت POST /api/v1/ota/check/ برای هدایت اختیاری به کافه‌بازار
        """
        BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.1+2",
            build_number=2,
            version_string="1.0.1",
            channel="stable",
            is_mandatory=False,
            is_active=True,
        )

        payload = {
            "app_id": "quran_tafakor",
            "base_release": "1.0.0+1",
            "base_version_name": "1.0.0",
            "base_build_number": 1,
            "abi": "arm64-v8a",
            "current_patch_version": "1.0.14",
            "channel": "stable",
            "device_id": "test_device_123"
        }

        response = self.client.post(
            "/api/v1/ota/check/",
            data=json.dumps(payload),
            content_type="application/json"
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "STORE_UPDATE_REQUIRED")
        self.assertEqual(data["store"]["latest_version"], "1.0.1")
        self.assertFalse(data["store"]["is_mandatory"])

    def test_delete_release_cleans_up_baserelease_and_prevents_fake_store_update(self):
        """
        بررسی باگ گزارش شده:
        اگر کاربر یک نسخه APK (مثلاً بیلد ۲) را آپلود کند و سپس آن را از پنل حذف کند،
        رکورد متناظر BaseRelease باید حذف/غیرفعال شود تا کلاینت‌هایی که روی بیلد ۱ هستند
        به اشتباه با دیالوگ اجباری کافه‌بازار (STORE_UPDATE_REQUIRED) مواجه نشوند.
        """
        # ایجاد بیس اولیه بیلد ۱
        base_v1 = BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.0+1",
            build_number=1,
            version_string="1.0.0",
            is_active=True
        )

        # ۱. آپلود نسخه APK بیلد ۲ در کانال Beta (کارفرما)
        dummy_apk = SimpleUploadedFile("app-release.apk", b"PK test_apk_content", content_type="application/vnd.android.package-archive")
        rel = ReleaseService.publish_release(
            app_id="quran_tafakor",
            file_obj=dummy_apk,
            version_name="1.0.1",
            version_code=2,
            channel="beta",
            activate=True,
            release_notes="نسخه تستی بیلد ۲"
        )

        # اطمینان از ساخت ریلیز بتا بدون تاثیر روی بیس‌ریلیز استور
        self.assertEqual(self.app.active_beta_release.id, rel.id)
        self.assertIsNone(BaseRelease.objects.filter(app=self.app, build_number=2).first())

        # ۲. کاربر ریلیز بتا را حذف می‌کند
        ReleaseService.delete_release(rel.id)

        # اطمینان از پاک شدن ریلیز از دیتابیس
        self.assertIsNone(self.app.active_beta_release)

        # بیس‌ریلیز بیلد ۱ همچنان فعال است
        base_v1.refresh_from_db()
        self.assertTrue(base_v1.is_active)

        # ۳. کلاینت روی بیلد ۱ استعلام می‌گیرد (چه stable و چه beta نباید STORE_UPDATE_REQUIRED ببیند)
        res = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.0+1",
            base_build_number=1,
            current_patch_version=""
        )

        self.assertNotEqual(res["status"], "STORE_UPDATE_REQUIRED")
        self.assertEqual(res["status"], "UP_TO_DATE")


class OtaSecurityAndChannelTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.settings_override = override_settings(
            PATCHES_ROOT=self.temp_dir.name + "/patches",
            RELEASES_ROOT=self.temp_dir.name + "/releases",
            MEDIA_ROOT=self.temp_dir.name + "/media",
            OTA_API_KEY="secret-ota-key-123",
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        User = get_user_model()
        self.admin_user = User.objects.create_superuser(phone="09120000001", password="adminpass123")
        self.normal_user = User.objects.create_user(phone="09120000002", password="userpass123")
        self.admin_token = Token.objects.create(user=self.admin_user)
        self.normal_token = Token.objects.create(user=self.normal_user)

        self.app = App.objects.create(
            name="Quran Tafakor",
            app_id="quran_tafakor",
            package_name="com.qurantafakor.app",
            is_active=True,
        )
        self.base_v7 = BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.1+7",
            build_number=7,
            version_string="1.0.1",
            channel="stable",
            is_active=True,
        )

    def _build_bundle_zip(self, version="1.0.2", channel="beta", base_release="1.0.1+7", is_force=False):
        buf = io.BytesIO()
        manifest = {
            "app_id": "quran_tafakor",
            "version": version,
            "base_release": base_release,
            "channel": channel,
            "is_force": is_force,
            "change_log": f"Patch {version} notes",
        }
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            zf.writestr("arm64-v8a/patch.zip", b"ARM64_PATCH_BYTES_" + version.encode())
            zf.writestr("armeabi-v7a/patch.zip", b"ARM32_PATCH_BYTES_" + version.encode())
            zf.writestr("x86_64/patch.zip", b"X86_64_PATCH_BYTES_" + version.encode())
        buf.seek(0)
        return SimpleUploadedFile(f"patch_bundle_v{version}.zip", buf.read(), content_type="application/zip")

    def test_root_url_is_not_hijacked_by_ota_and_dashboard_lives_under_ota(self):
        from django.urls import Resolver404
        with self.assertRaises(Resolver404):
            resolve("/")

        res_ota_anon = self.client.get("/ota/")
        self.assertEqual(res_ota_anon.status_code, 302)
        self.assertIn("/admin/login/", res_ota_anon["Location"])

        self.client.force_login(self.normal_user)
        res_ota_normal = self.client.get("/ota/")
        self.assertEqual(res_ota_normal.status_code, 403)

        self.client.force_login(self.admin_user)
        res_ota_admin = self.client.get("/ota/")
        self.assertEqual(res_ota_admin.status_code, 200)
        self.assertNotContains(res_ota_admin, "drop-zone")
        self.assertNotContains(res_ota_admin, "apk-drop-zone")
        self.assertNotContains(res_ota_admin, "SQLite")
        self.assertContains(res_ota_admin, "publish_patch.py")
        self.assertContains(res_ota_admin, "upload_apk_release.py")

    def test_dashboard_apis_require_admin_and_enforce_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)

        # Anonymous blocked
        self.assertEqual(csrf_client.get("/ota/api/apps").status_code, 401)
        self.assertEqual(csrf_client.get("/ota/api/patches?app_id=quran_tafakor").status_code, 401)
        self.assertEqual(csrf_client.get("/ota/api/releases?app_id=quran_tafakor").status_code, 401)

        # Non-staff blocked
        csrf_client.force_login(self.normal_user)
        self.assertEqual(csrf_client.get("/ota/api/apps").status_code, 403)

        # Admin without CSRF token cannot POST
        csrf_client.force_login(self.admin_user)
        res_no_csrf = csrf_client.post(
            "/ota/api/apps/update",
            data=json.dumps({"app_id": "quran_tafakor", "name": "New Name"}),
            content_type="application/json",
        )
        self.assertEqual(res_no_csrf.status_code, 403)

        # Admin with CSRF token from /ota/ can update app cleanly
        dash_res = csrf_client.get("/ota/")
        self.assertEqual(dash_res.status_code, 200)
        csrf_token = csrf_client.cookies["csrftoken"].value
        res_ok = csrf_client.post(
            "/ota/api/apps/update",
            data=json.dumps({"app_id": "quran_tafakor", "name": "Quran Updated", "package_name": "com.qurantafakor.app"}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(res_ok.status_code, 200)
        self.assertTrue(res_ok.json()["ok"])
        self.app.refresh_from_db()
        self.assertEqual(self.app.name, "Quran Updated")

    def test_cli_publish_and_upload_require_valid_api_key_or_admin_token(self):
        bundle = self._build_bundle_zip(version="1.0.2", channel="beta")
        # No auth -> 401
        res_no_auth = self.client.post("/api/v1/ota/publish/", {"bundle": bundle, "channel": "beta"})
        self.assertEqual(res_no_auth.status_code, 401)

        # Wrong API key -> 401
        bundle.seek(0)
        res_bad_key = self.client.post(
            "/api/v1/ota/publish/",
            {"bundle": bundle, "channel": "beta"},
            HTTP_X_OTA_API_KEY="wrong-key",
        )
        self.assertEqual(res_bad_key.status_code, 401)

        # Empty configured OTA_API_KEY must fail closed
        bundle.seek(0)
        with override_settings(OTA_API_KEY=""):
            res_empty_cfg = self.client.post(
                "/api/v1/ota/publish/",
                {"bundle": bundle, "channel": "beta"},
                HTTP_X_OTA_API_KEY="",
            )
            self.assertEqual(res_empty_cfg.status_code, 401)

        # Normal user token -> 401
        bundle.seek(0)
        res_norm_tok = self.client.post(
            "/api/v1/ota/publish/",
            {"bundle": bundle, "channel": "beta"},
            HTTP_AUTHORIZATION=f"Token {self.normal_token.key}",
        )
        self.assertEqual(res_norm_tok.status_code, 401)

        # Valid API key -> 200
        bundle.seek(0)
        res_ok = self.client.post(
            "/api/v1/ota/publish/",
            {"bundle": bundle, "channel": "beta"},
            HTTP_X_OTA_API_KEY="secret-ota-key-123",
        )
        self.assertEqual(res_ok.status_code, 200)
        data = res_ok.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["channel"], "beta")
        self.assertEqual(data["version"], "1.0.2")

        # Valid admin DRF token for APK upload -> 200
        apk = SimpleUploadedFile("app.apk", b"PK_BETA_APK", content_type="application/vnd.android.package-archive")
        res_apk = self.client.post(
            "/api/releases/upload",
            {
                "app_id": "quran_tafakor",
                "version_name": "1.0.2",
                "version_code": "8",
                "channel": "beta",
                "file": apk,
            },
            HTTP_AUTHORIZATION=f"Token {self.admin_token.key}",
        )
        self.assertEqual(res_apk.status_code, 200)
        self.assertEqual(res_apk.json()["channel"], "beta")

    def test_patch_artifact_url_uses_patches_prefix_and_serves_file(self):
        bundle = self._build_bundle_zip(version="1.0.2", channel="stable")
        res_pub = self.client.post(
            "/api/v1/ota/publish/",
            {"bundle": bundle, "channel": "stable"},
            HTTP_X_OTA_API_KEY="secret-ota-key-123",
        )
        self.assertEqual(res_pub.status_code, 200)

        # Public check endpoint works without auth
        check_res = self.client.post(
            "/api/v1/ota/check/",
            data=json.dumps({
                "app_id": "quran_tafakor",
                "base_release": "1.0.1+7",
                "base_build_number": 7,
                "abi": "arm64-v8a",
                "current_patch_version": "",
                "channel": "stable",
            }),
            content_type="application/json",
        )
        self.assertEqual(check_res.status_code, 200)
        body = check_res.json()
        self.assertEqual(body["status"], "PATCH_AVAILABLE")
        self.assertEqual(body["patch"]["target_version_code"], 2007)
        download_url = body["patch"]["download_url"]
        self.assertIn("/patches/", download_url)
        self.assertNotIn("/media/", download_url)

        # Verify x86_64 (4000+7) and armeabi-v7a (1000+7) target_version_code offsets
        check_x86 = self.client.post(
            "/api/v1/ota/check/",
            data=json.dumps({
                "app_id": "quran_tafakor",
                "base_release": "1.0.1+7",
                "base_build_number": 7,
                "abi": "x86_64",
                "current_patch_version": "",
                "channel": "stable",
            }),
            content_type="application/json",
        )
        self.assertEqual(check_x86.json()["patch"]["target_version_code"], 4007)
        check_arm32 = self.client.post(
            "/api/v1/ota/check/",
            data=json.dumps({
                "app_id": "quran_tafakor",
                "base_release": "1.0.1+7",
                "base_build_number": 7,
                "abi": "armeabi-v7a",
                "current_patch_version": "",
                "channel": "stable",
            }),
            content_type="application/json",
        )
        self.assertEqual(check_arm32.json()["patch"]["target_version_code"], 1007)

        # Download via relative path works publicly and increments download_count
        rel_path = "/" + download_url.split("://", 1)[1].split("/", 1)[1]
        dl_res = self.client.get(rel_path)
        self.assertEqual(dl_res.status_code, 200)
        self.assertEqual(b"".join(dl_res.streaming_content), b"ARM64_PATCH_BYTES_1.0.2")

        patch = Patch.objects.get(version="1.0.2")
        artifact = PatchArtifact.objects.get(patch=patch, abi="arm64-v8a")
        self.assertEqual(patch.download_count, 1)
        self.assertEqual(artifact.download_count, 1)

    def test_beta_and_stable_channel_isolation_and_promotion(self):
        # 1. Publish stable patch 1.0.2
        PatchService.publish_patch(
            app_id="quran_tafakor",
            file_obj=SimpleUploadedFile("p1.zip", b"STABLE_102"),
            version="1.0.2",
            target_version_code=7,
            channel="stable",
            activate=True,
        )
        # Associate base_release for v1 check
        Patch.objects.filter(version="1.0.2").update(base_release=self.base_v7)

        # 2. Publish beta patch 1.0.3 via bundle (must NOT archive stable 1.0.2!)
        bundle_beta = self._build_bundle_zip(version="1.0.3", channel="beta")
        PatchService.publish_patch_bundle(bundle_beta, channel="beta")

        p_stable = Patch.objects.get(version="1.0.2")
        p_beta = Patch.objects.get(version="1.0.3")
        self.assertEqual(p_stable.status, "active")
        self.assertEqual(p_stable.channel, "stable")
        self.assertEqual(p_beta.status, "active")
        self.assertEqual(p_beta.channel, "beta")

        # Stable client only gets 1.0.2
        res_stable = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            abi="arm64-v8a",
            channel="stable",
        )
        self.assertEqual(res_stable["patch"]["version"], "1.0.2")

        # Beta client gets 1.0.3
        res_beta = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            abi="arm64-v8a",
            channel="beta",
        )
        self.assertEqual(res_beta["patch"]["version"], "1.0.3")

        # 3. Promote beta 1.0.3 to stable
        self.client.force_login(self.admin_user)
        promote_res = self.client.post(
            "/ota/api/patches/promote",
            data=json.dumps({"app_id": "quran_tafakor", "patch_id": p_beta.id}),
            content_type="application/json",
        )
        self.assertEqual(promote_res.status_code, 200)

        p_stable.refresh_from_db()
        p_beta.refresh_from_db()
        self.assertEqual(p_stable.status, "archived")
        self.assertEqual(p_beta.channel, "stable")
        self.assertEqual(p_beta.status, "active")

        # Now stable client gets 1.0.3
        res_stable_after = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            abi="arm64-v8a",
            channel="stable",
        )
        self.assertEqual(res_stable_after["patch"]["version"], "1.0.3")

        # Beta client already on 1.0.3 sees UP_TO_DATE
        res_beta_after = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            abi="arm64-v8a",
            current_patch_version="1.0.3",
            channel="beta",
        )
        self.assertEqual(res_beta_after["status"], "UP_TO_DATE")

    def test_beta_store_release_does_not_affect_stable_until_promoted(self):
        # Register beta Store BaseRelease build 8 while Bazaar stable is build 7
        self.client.force_login(self.admin_user)
        create_res = self.client.post(
            "/ota/api/store_releases",
            data=json.dumps({
                "app_id": "quran_tafakor",
                "version_string": "1.0.2",
                "build_number": 8,
                "channel": "beta",
                "is_mandatory": False,
                "is_active": True,
                "release_notes": "نسخه جدید روی کافه‌بازار",
            }),
            content_type="application/json",
        )
        self.assertEqual(create_res.status_code, 200)
        store_id = create_res.json()["id"]

        # Stable client on build 7 must NOT get beta Store update
        res_stable = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            channel="stable",
        )
        self.assertEqual(res_stable["status"], "UP_TO_DATE")

        # Beta client on build 7 DOES get Cafe Bazaar redirect with custom notes & optional flag
        res_beta = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            channel="beta",
        )
        self.assertEqual(res_beta["status"], "STORE_UPDATE_REQUIRED")
        self.assertEqual(res_beta["store"]["latest_version"], "1.0.2")
        self.assertFalse(res_beta["store"]["is_mandatory"])
        self.assertEqual(res_beta["store"]["message"], "نسخه جدید روی کافه‌بازار")

        # Toggle mandatory
        self.client.post(
            "/ota/api/store_releases/toggle_mandatory",
            data=json.dumps({"store_id": store_id}),
            content_type="application/json",
        )

        # Promote beta Store BaseRelease to stable -> Stable users get Cafe Bazaar dialog!
        # Meanwhile Beta users get direct APK download when a Beta APK (build 9 > 7) is active!
        beta_apk = SimpleUploadedFile("beta_stakeholder.apk", b"PK_BETA_9", content_type="application/vnd.android.package-archive")
        rel_beta = ReleaseService.publish_release(
            app_id="quran_tafakor",
            file_obj=beta_apk,
            version_name="1.0.3",
            version_code=9,
            channel="beta",
            activate=True,
            release_notes="بیلد آزمایشی کارفرما",
        )
        # Promoting direct APK to stable MUST fail (400)
        res_prom_apk = self.client.post(
            "/ota/api/releases/promote",
            data=json.dumps({"app_id": "quran_tafakor", "release_id": rel_beta.id}),
            content_type="application/json",
        )
        self.assertEqual(res_prom_apk.status_code, 400)

        prom_res = self.client.post(
            "/ota/api/store_releases/promote",
            data=json.dumps({"app_id": "quran_tafakor", "store_id": store_id}),
            content_type="application/json",
        )
        self.assertEqual(prom_res.status_code, 200)

        # Stable users ONLY get STORE_UPDATE_REQUIRED (Cafe Bazaar link, NEVER direct APK)
        res_stable_after = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            channel="stable",
        )
        self.assertEqual(res_stable_after["status"], "STORE_UPDATE_REQUIRED")
        self.assertTrue(res_stable_after["store"]["is_mandatory"])

        # Beta users get direct APK download
        res_beta_apk = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            channel="beta",
        )
        self.assertEqual(res_beta_apk["status"], "PATCH_AVAILABLE")
        self.assertEqual(res_beta_apk["update_type"], "native")
        self.assertIn("/releases/quran_tafakor/9/", res_beta_apk["patch"]["download_url"])

    def test_quick_rollback_to_previous_patch_and_simulator_and_notes(self):
        # Create another base release (build 8) with its own patch to verify isolation
        base_v8 = BaseRelease.objects.create(
            app=self.app,
            release_name="1.0.2+8",
            build_number=8,
            version_string="1.0.2",
            channel="stable",
            is_active=False,
        )
        PatchService.publish_patch_bundle(self._build_bundle_zip(version="1.0.2", channel="stable"), channel="stable")
        PatchService.publish_patch_bundle(self._build_bundle_zip(version="1.0.3", channel="stable"), channel="stable")
        PatchService.publish_patch_bundle(
            self._build_bundle_zip(version="1.0.4", channel="stable", base_release="1.0.2+8"),
            channel="stable",
        )

        self.client.force_login(self.admin_user)
        # Update notes & test simulator on build 7 with current patch 1.0.3 -> UP_TO_DATE
        sim_res = self.client.post(
            "/ota/api/simulate",
            data=json.dumps({
                "app_id": "quran_tafakor",
                "channel": "stable",
                "abi": "arm64-v8a",
                "base_build_number": 7,
                "current_patch_version": "1.0.3",
            }),
            content_type="application/json",
        )
        self.assertEqual(sim_res.status_code, 200)
        self.assertEqual(sim_res.json()["response"]["status"], "UP_TO_DATE")

        # Quick rollback build 7 stable from 1.0.3 -> 1.0.2
        rb_res = self.client.post(
            "/ota/api/patches/rollback_previous",
            data=json.dumps({"app_id": "quran_tafakor", "channel": "stable", "target_version_code": 7}),
            content_type="application/json",
        )
        self.assertEqual(rb_res.status_code, 200)
        self.assertEqual(rb_res.json()["version"], "1.0.2")

        # Build 8's active patch (1.0.4) must remain active!
        self.assertEqual(Patch.objects.get(version="1.0.4").status, "active")
        self.assertEqual(Patch.objects.get(version="1.0.2").status, "active")
        self.assertEqual(Patch.objects.get(version="1.0.3").status, "archived")

    def test_emergency_rollback_to_store_version_triggers_client_rollback(self):
        bundle = self._build_bundle_zip(version="1.0.2", channel="stable")
        PatchService.publish_patch_bundle(bundle, channel="stable")

        # Emergency rollback (patch_id=0)
        PatchService.rollback_to_patch("quran_tafakor", 0, channel="stable")

        res = PatchService.check_ota_v1(
            app_id="quran_tafakor",
            base_release="1.0.1+7",
            base_build_number=7,
            current_patch_version="1.0.2",
            channel="stable",
        )
        self.assertTrue(res.get("should_rollback"))
        self.assertEqual(res.get("action"), "rollback")

    def test_telemetry_report_and_summary_and_n1_queries(self):
        # Public report endpoint works without auth
        for evt in ("SUCCESS", "SUCCESS", "MD5_FAILED", "ROLLBACK_TRIGGERED"):
            res = self.client.post(
                "/api/v1/ota/report/",
                data=json.dumps({
                    "app_id": "quran_tafakor",
                    "patch_version": "1.0.2",
                    "event": evt,
                    "duration_ms": 120,
                    "device_id": "dev_1",
                }),
                content_type="application/json",
            )
            self.assertEqual(res.status_code, 200)

        self.client.force_login(self.admin_user)
        tel_res = self.client.get("/ota/api/telemetry?app_id=quran_tafakor")
        self.assertEqual(tel_res.status_code, 200)
        data = tel_res.json()
        self.assertEqual(data["total_reports"], 4)
        self.assertEqual(data["success_count"], 2)
        self.assertEqual(data["failure_count"], 1)
        self.assertEqual(data["rollback_count"], 1)

        # Verify list_apps_summary query count stays constant regardless of number of apps
        for i in range(5):
            App.objects.create(app_id=f"app_{i}", name=f"App {i}", package_name=f"com.test.app{i}")
        with self.assertNumQueries(6):
            summary = AppService.list_apps_summary()
        self.assertEqual(len(summary), 6)

        # Verify zero N+1 in StoreReleaseService.list_store_releases
        for b in range(2, 6):
            BaseRelease.objects.create(
                app=self.app,
                release_name=f"1.0.{b}+{b+10}",
                build_number=b + 10,
                version_string=f"1.0.{b}",
                channel="stable",
            )
        with self.assertNumQueries(1):
            stores = StoreReleaseService.list_store_releases("quran_tafakor")
        self.assertEqual(len(stores), 5)


