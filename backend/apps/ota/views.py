# apps/ota/views.py
from __future__ import annotations

import os
import json
import secrets
import mimetypes
from urllib.parse import quote
from django.conf import settings
from django.http import JsonResponse, HttpResponseForbidden, FileResponse, Http404
from django.middleware.csrf import CsrfViewMiddleware, get_token as get_csrf_token
from django.shortcuts import render, redirect
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator

from .services import AppService, PatchService, SystemService, ReleaseService, StoreReleaseService


def _is_admin_user(user) -> bool:
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def _dummy_csrf_callback(request):
    return None


class AdminPageMixin:
    """الزام ورود مدیر (is_staff / is_superuser) برای صفحات HTML پنل OTA"""

    def dispatch(self, request, *args, **kwargs):
        if not request.user or not request.user.is_authenticated:
            login_url = f"/admin/login/?next={quote(request.get_full_path(), safe='/')}"
            return redirect(login_url)
        if not _is_admin_user(request.user):
            return HttpResponseForbidden("دسترسی به پنل مدیریت OTA فقط برای مدیران مجاز است.")
        return super().dispatch(request, *args, **kwargs)


class AdminAPIMixin:
    """الزام احراز هویت مدیر و اعتبارسنجی CSRF برای APIهای پنل وب OTA"""

    def dispatch(self, request, *args, **kwargs):
        if not request.user or not request.user.is_authenticated:
            return JsonResponse({"ok": False, "error": "احراز هویت مدیر الزامی است."}, status=401)
        if not _is_admin_user(request.user):
            return JsonResponse({"ok": False, "error": "شما دسترسی مدیر به این بخش ندارید."}, status=403)
        return super().dispatch(request, *args, **kwargs)


@method_decorator(csrf_exempt, name='dispatch')
class CliOrAdminUploadMixin:
    """
    احراز هویت اندپوینت‌های آپلود/انتشار CLI:
    1. کلید API در هدر X-OTA-API-Key یا Authorization: Bearer <key>
    2. توکن DRF ادمین در هدر Authorization: Token <key>
    3. سشن مدیر لاگین‌شده با بررسی اجباری CSRF
    """

    def dispatch(self, request, *args, **kwargs):
        configured_key = (getattr(settings, 'OTA_API_KEY', '') or '').strip()
        provided_key = (request.headers.get('X-OTA-API-Key') or '').strip()
        auth_header = (request.headers.get('Authorization') or '').strip()

        if not provided_key and auth_header.lower().startswith('bearer '):
            provided_key = auth_header[7:].strip()

        if provided_key:
            if configured_key and secrets.compare_digest(provided_key, configured_key):
                return super().dispatch(request, *args, **kwargs)
            return JsonResponse({"ok": False, "error": "کلید دسترسی OTA نامعتبر است."}, status=401)

        if auth_header.lower().startswith('token '):
            token_key = auth_header[6:].strip()
            try:
                from rest_framework.authtoken.models import Token
                token = Token.objects.select_related('user').filter(key=token_key).first()
                if token and token.user and token.user.is_active and _is_admin_user(token.user):
                    request.user = token.user
                    return super().dispatch(request, *args, **kwargs)
            except Exception:
                pass
            return JsonResponse({"ok": False, "error": "توکن احراز هویت نامعتبر یا فاقد دسترسی مدیر است."}, status=401)

        if request.user and request.user.is_authenticated:
            if not _is_admin_user(request.user):
                return JsonResponse({"ok": False, "error": "شما دسترسی مدیر به این بخش ندارید."}, status=403)
            csrf_failure = CsrfViewMiddleware(lambda r: None).process_view(request, _dummy_csrf_callback, (), {})
            if csrf_failure is not None:
                return csrf_failure
            return super().dispatch(request, *args, **kwargs)

        return JsonResponse(
            {"ok": False, "error": "احراز هویت الزامی است. هدر X-OTA-API-Key یا توکن مدیر ارسال کنید."},
            status=401,
        )


def _extract_uploaded_file(request, field_names, default_filename: str):
    from django.core.files.base import ContentFile
    for name in field_names:
        if request.FILES.get(name):
            return request.FILES[name]
    try:
        content_len = int(request.META.get('CONTENT_LENGTH') or 0)
        if content_len > 0 and len(request.body) > 0:
            return ContentFile(request.body, name=default_filename)
    except Exception:
        return None
    return None


def _get_param(request, key: str, default=None):
    val = request.POST.get(key)
    if val is None or val == '':
        val = request.GET.get(key, default)
    return val


class DashboardView(AdminPageMixin, View):
    """رندر داشبورد کنترل پنل OTA تحت مسیر /ota/"""

    def get(self, request, *args, **kwargs):
        context = AppService.get_dashboard_context(request.GET.get('app_id'))
        scheme = "https" if request.is_secure() or request.headers.get("x-forwarded-proto") == "https" else "http"
        context.update({
            'public_base_url': f"{scheme}://{request.get_host()}",
            'csrf_token_value': get_csrf_token(request),
            'asset_version': '20261127_3',
        })
        return render(request, "ota/dashboard.html", context)


class StatusAPIView(AdminAPIMixin, View):
    """استعلام وضعیت کلی سیستم OTA برای مدیران"""

    def get(self, request, *args, **kwargs):
        status_data = SystemService.get_status()
        return JsonResponse(status_data)


class TelemetryAPIView(AdminAPIMixin, View):
    """دریافت آمار تله‌متری و رویدادهای اخیر یک اپلیکیشن"""

    def get(self, request, *args, **kwargs):
        app_id = (request.GET.get('app_id') or '').strip()
        if not app_id:
            return JsonResponse({
                "total_reports": 0,
                "success_count": 0,
                "failure_count": 0,
                "rollback_count": 0,
                "success_rate": 0,
                "avg_duration_ms": None,
                "unique_devices": 0,
                "by_version": [],
                "recent_reports": [],
            })
        patch_version = (request.GET.get('patch_version') or '').strip() or None
        event = (request.GET.get('event') or '').strip() or None
        try:
            limit = int(request.GET.get('limit') or 30)
        except (TypeError, ValueError):
            limit = 30
        data = PatchService.get_telemetry_summary(
            app_id,
            limit=limit,
            patch_version=patch_version,
            event=event,
        )
        return JsonResponse(data)


class AppsAPIView(AdminAPIMixin, View):
    """دریافت لیست اپلیکیشن‌ها و ثبت اپ جدید"""

    def get(self, request, *args, **kwargs):
        apps = AppService.list_apps_summary()
        return JsonResponse(apps, safe=False)

    def post(self, request, *args, **kwargs):
        try:
            if request.content_type and 'multipart/form-data' in request.content_type:
                app_id = request.POST.get('app_id', '').strip()
                name = request.POST.get('name', '').strip()
                package_name = request.POST.get('package_name', '').strip()
                description = request.POST.get('description', '').strip()
                platform = request.POST.get('platform', 'all').strip()
                icon_file = request.FILES.get('icon')
            else:
                body = json.loads(request.body.decode('utf-8')) if request.body else {}
                app_id = body.get('app_id', '').strip()
                name = body.get('name', '').strip()
                package_name = body.get('package_name', '').strip()
                description = body.get('description', '').strip()
                platform = body.get('platform', 'all').strip()
                icon_file = None

            if not app_id or not name or not package_name:
                return JsonResponse({"ok": False, "error": "تمامی فیلدهای الزامی را پر کنید."}, status=400)

            app = AppService.create_app(
                app_id=app_id,
                name=name,
                package_name=package_name,
                description=description,
                platform=platform,
                icon_file=icon_file
            )
            return JsonResponse({"ok": True, "app_id": app.app_id, "icon_url": app.icon_url})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)

    def delete(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8')) if request.body else {}
            app_id = (body.get('app_id') or request.GET.get('app_id') or '').strip()
            if not app_id:
                return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) الزامی است."}, status=400)
            AppService.delete_app(app_id)
            return JsonResponse({"ok": True, "message": f"برنامه '{app_id}' با موفقیت حذف گردید."})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class UpdateAppAPIView(AdminAPIMixin, View):
    """ویرایش اطلاعات و آیکون یک اپلیکیشن"""

    def post(self, request, *args, **kwargs):
        try:
            if request.content_type and 'multipart/form-data' in request.content_type:
                app_id = request.POST.get('app_id', '').strip()
                name = request.POST.get('name')
                package_name = request.POST.get('package_name')
                description = request.POST.get('description')
                platform = request.POST.get('platform')
                icon_file = request.FILES.get('icon')
            else:
                body = json.loads(request.body.decode('utf-8')) if request.body else {}
                app_id = body.get('app_id', '').strip()
                name = body.get('name')
                package_name = body.get('package_name')
                description = body.get('description')
                platform = body.get('platform')
                icon_file = None

            if not app_id:
                return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) الزامی است."}, status=400)

            app = AppService.update_app(
                app_id=app_id,
                name=name,
                package_name=package_name,
                description=description,
                platform=platform,
                icon_file=icon_file
            )
            return JsonResponse({
                "ok": True,
                "app_id": app.app_id,
                "name": app.name,
                "icon_url": app.icon_url,
                "message": f"اطلاعات برنامه '{app.name}' با موفقیت به‌روزرسانی شد."
            })
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class DeleteAppAPIView(AdminAPIMixin, View):
    """حذف کامل یک اپلیکیشن"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8')) if request.body else {}
            app_id = (body.get('app_id') or request.POST.get('app_id') or request.GET.get('app_id') or '').strip()
            if not app_id:
                return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) الزامی است."}, status=400)
            AppService.delete_app(app_id)
            return JsonResponse({"ok": True, "message": f"برنامه '{app_id}' با موفقیت حذف گردید."})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class PatchesAPIView(AdminAPIMixin, View):
    """دریافت تاریخچه پچ‌های یک اپلیکیشن"""

    def get(self, request, *args, **kwargs):
        app_id = request.GET.get('app_id')
        if not app_id:
            return JsonResponse([], safe=False)
        patches = PatchService.get_patches_for_app(app_id.strip())
        return JsonResponse(patches, safe=False)


class UploadPatchAPIView(CliOrAdminUploadMixin, View):
    """آپلود و انتشار باینری پچ جدید (CLI / مدیر)"""

    def post(self, request, *args, **kwargs):
        app_id = str(_get_param(request, 'app_id', '')).strip()
        version = str(_get_param(request, 'version', '')).strip()
        if not app_id or not version:
            return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) و شماره نسخه پچ الزامی هستند."}, status=400)

        filename = _get_param(request, 'filename', 'patch.zip')
        file_obj = _extract_uploaded_file(request, ('file', 'patch'), filename)
        if not file_obj:
            return JsonResponse({"ok": False, "error": "هیچ فایل پچی ارسال نشده است."}, status=400)

        try:
            patch = PatchService.publish_patch(
                app_id=app_id,
                file_obj=file_obj,
                version=version,
                target_version_code=int(_get_param(request, 'target_version_code', 1)),
                target_abi=str(_get_param(request, 'target_abi', 'multi')).strip(),
                channel=str(_get_param(request, 'channel', 'stable')).strip(),
                is_force=_get_param(request, 'is_force', '0') in ['1', 'true', True],
                activate=_get_param(request, 'activate', '1') in ['1', 'true', True],
                release_notes=_get_param(request, 'notes', ''),
            )
            return JsonResponse({
                "ok": True,
                "patch_id": patch.id,
                "version": patch.version,
                "channel": patch.channel,
                "size_bytes": patch.size_bytes,
                "md5": patch.md5,
            })
        except ValueError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=500)


class ActivatePatchAPIView(AdminAPIMixin, View):
    """فعال‌سازی، رول‌بک ایمن به یک نسخه یا بازگشت به نسخه خام استور"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            app_id = body.get('app_id')
            patch_id = int(body.get('patch_id', 0))
            channel = body.get('channel')

            if not app_id:
                return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) الزامی است."}, status=400)

            res = PatchService.rollback_to_patch(app_id, patch_id, channel=channel)
            return JsonResponse(res)
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class RollbackPreviousPatchAPIView(AdminAPIMixin, View):
    """بازگشت یک پله به عقب به پچ آرشیوشده قبلی همان کانال"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            app_id = (body.get('app_id') or '').strip()
            channel = (body.get('channel') or 'stable').strip()
            target_vc = body.get('target_version_code')
            if not app_id:
                return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) الزامی است."}, status=400)
            res = PatchService.rollback_to_previous_patch(
                app_id=app_id,
                channel=channel,
                target_version_code=int(target_vc) if target_vc else None,
            )
            return JsonResponse(res)
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class UpdatePatchNotesAPIView(AdminAPIMixin, View):
    """ویرایش یادداشت تغییرات یک پچ"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            patch_id = int(body.get('patch_id', 0))
            release_notes = body.get('release_notes', '')
            patch = PatchService.update_patch_notes(patch_id, release_notes)
            return JsonResponse({"ok": True, "patch_id": patch.id, "release_notes": patch.release_notes})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class SetPatchStatusAPIView(AdminAPIMixin, View):
    """تغییر وضعیت پچ (فعال / آرشیو / غیرفعال)"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            patch_id = int(body.get('patch_id', 0))
            status = body.get('status', '')
            patch = PatchService.set_patch_status(patch_id, status)
            return JsonResponse({"ok": True, "patch_id": patch.id, "status": patch.status})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class PromotePatchAPIView(AdminAPIMixin, View):
    """ارتقای پچ از Beta به Stable"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            app_id = (body.get('app_id') or '').strip()
            patch_id = int(body.get('patch_id', 0))
            if not app_id or patch_id <= 0:
                return JsonResponse({"ok": False, "error": "app_id و patch_id معتبر الزامی است."}, status=400)

            patch = PatchService.promote_patch_to_stable(app_id, patch_id)
            return JsonResponse({"ok": True, "patch_id": patch.id, "version": patch.version, "channel": patch.channel})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class ToggleForceAPIView(AdminAPIMixin, View):
    """تغییر وضعیت سیاست اجباری بودن پچ"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            patch_id = int(body.get('patch_id', 0))
            is_force = PatchService.toggle_force_policy(patch_id)
            return JsonResponse({"ok": True, "is_force": is_force})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class DeletePatchAPIView(AdminAPIMixin, View):
    """حذف دائم پچ و فایل آن"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            patch_id = int(body.get('patch_id', 0))
            PatchService.delete_patch(patch_id)
            return JsonResponse({"ok": True})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class CheckUpdateAPIView(View):
    """اندپوینت عمومی استعلام به‌روزرسانی برای کلاینت‌های فلاتر (Legacy GET /check)"""

    def get(self, request, *args, **kwargs):
        raw_app_id = (
            request.GET.get('app_id') or
            request.GET.get('package_name') or
            request.GET.get('id')
        )
        if not raw_app_id or not str(raw_app_id).strip():
            return JsonResponse({
                "ok": False,
                "has_update": False,
                "error": "شناسه برنامه (app_id یا package_name) الزامی است."
            }, status=400)

        app_id = str(raw_app_id).strip()
        version_code = (
            request.GET.get('app_version_code') or
            request.GET.get('version_code') or
            request.GET.get('build_number')
        )
        current_patch = (
            request.GET.get('current_patch') or
            request.GET.get('patch_version') or
            request.GET.get('current_version')
        )
        abi = request.GET.get('abi')
        channel = request.GET.get('channel') or 'stable'

        host = request.get_host()
        scheme = "https" if request.is_secure() or request.headers.get("x-forwarded-proto") == "https" else "http"

        update_info = PatchService.check_update(
            app_id=app_id,
            version_code=version_code,
            current_patch=current_patch,
            abi=abi,
            channel=channel,
            host=host,
            scheme=scheme
        )
        return JsonResponse(update_info)


class DownloadPatchView(View):
    """دانلود مستقیم و استریمی فایل باینری پچ (عمومی برای کلاینت‌ها)"""

    def get(self, request, rel_path, *args, **kwargs):
        full_path = PatchService.resolve_patch_download(rel_path)
        if not full_path:
            raise Http404("فایل پچ یافت نشد.")

        content_type, _ = mimetypes.guess_type(full_path)
        response = FileResponse(open(full_path, 'rb'), content_type=content_type or 'application/octet-stream')
        response['Content-Length'] = os.path.getsize(full_path)
        response['Content-Disposition'] = f'attachment; filename="{os.path.basename(full_path)}"'
        return response


class DownloadReleaseView(View):
    """دانلود مستقیم و استریمی فایل باینری نصبی نیتیو (APK) (عمومی برای کلاینت‌ها)"""

    def get(self, request, rel_path, *args, **kwargs):
        full_path = ReleaseService.resolve_release_download(rel_path)
        if not full_path:
            raise Http404("فایل نصبی یافت نشد.")

        content_type, _ = mimetypes.guess_type(full_path)
        response = FileResponse(open(full_path, 'rb'), content_type=content_type or 'application/vnd.android.package-archive')
        response['Content-Length'] = os.path.getsize(full_path)
        response['Content-Disposition'] = f'attachment; filename="{os.path.basename(full_path)}"'
        return response


class ReleasesAPIView(AdminAPIMixin, View):
    """دریافت تاریخچه نسخه‌های نصبی نیتیو یک اپلیکیشن"""

    def get(self, request, *args, **kwargs):
        app_id = request.GET.get('app_id')
        if not app_id:
            return JsonResponse([], safe=False)
        releases = ReleaseService.list_releases_for_app(app_id.strip())
        return JsonResponse(releases, safe=False)


class UploadReleaseAPIView(CliOrAdminUploadMixin, View):
    """آپلود و انتشار فایل نصبی نیتیو جدید (APK) توسط CLI یا مدیر"""

    def post(self, request, *args, **kwargs):
        app_id = str(_get_param(request, 'app_id', '')).strip()
        version_name = str(_get_param(request, 'version_name', '')).strip()
        version_code = _get_param(request, 'version_code')
        if not app_id or not version_name or not version_code:
            return JsonResponse(
                {"ok": False, "error": "app_id، version_name و version_code الزامی هستند."},
                status=400,
            )

        filename = _get_param(request, 'filename', 'app-release.apk')
        file_obj = _extract_uploaded_file(request, ('file', 'apk'), filename)
        if not file_obj:
            return JsonResponse({"ok": False, "error": "هیچ فایل نصبی (APK) ارسال نشده است."}, status=400)

        try:
            release = ReleaseService.publish_release(
                app_id=app_id,
                file_obj=file_obj,
                version_name=version_name,
                version_code=int(version_code),
                channel=str(_get_param(request, 'channel', 'stable')).strip(),
                is_force=_get_param(request, 'is_force', '0') in ['1', 'true', True],
                activate=_get_param(request, 'activate', '1') in ['1', 'true', True],
                release_notes=_get_param(request, 'notes', ''),
            )
            return JsonResponse({
                "ok": True,
                "release_id": release.id,
                "version_name": release.version_name,
                "version_code": release.version_code,
                "channel": release.channel,
                "size_bytes": release.size_bytes,
                "md5": release.md5,
            })
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class ActivateReleaseAPIView(AdminAPIMixin, View):
    """فعال‌سازی یا رول‌بک نسخه نصبی نیتیو"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            app_id = body.get('app_id')
            release_id = int(body.get('release_id', 0))
            channel = body.get('channel')

            if not app_id:
                return JsonResponse({"ok": False, "error": "شناسه برنامه (app_id) الزامی است."}, status=400)

            ReleaseService.rollback_to_release(app_id, release_id, channel=channel)
            return JsonResponse({"ok": True})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class PromoteReleaseAPIView(AdminAPIMixin, View):
    """ارتقای نسخه APK از Beta به Stable"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            app_id = (body.get('app_id') or '').strip()
            release_id = int(body.get('release_id', 0))
            if not app_id or release_id <= 0:
                return JsonResponse({"ok": False, "error": "app_id و release_id معتبر الزامی است."}, status=400)

            release = ReleaseService.promote_release_to_stable(app_id, release_id)
            return JsonResponse({
                "ok": True,
                "release_id": release.id,
                "version_name": release.version_name,
                "version_code": release.version_code,
                "channel": release.channel,
            })
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class ToggleForceReleaseAPIView(AdminAPIMixin, View):
    """تغییر سیاست ارتقای اجباری نسخه نصبی"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            release_id = int(body.get('release_id', 0))
            is_force = ReleaseService.toggle_force_release(release_id)
            return JsonResponse({"ok": True, "is_force": is_force})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class DeleteReleaseAPIView(AdminAPIMixin, View):
    """حذف دائم نسخه نصبی نیتیو و فایل باینری آن"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            release_id = int(body.get('release_id', 0))
            ReleaseService.delete_release(release_id)
            return JsonResponse({"ok": True})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


@method_decorator(csrf_exempt, name='dispatch')
class OtaCheckV1APIView(View):
    """
    اندپوینت عمومی استعلام OTA کلاینت
    POST /api/v1/ota/check/
    """

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
        except Exception:
            body = request.POST.dict()

        app_id = (body.get('app_id') or body.get('package_name') or 'quran_tafakor').strip()
        base_release = body.get('base_release')
        base_version_name = body.get('base_version_name')
        base_build_number = body.get('base_build_number')
        abi = body.get('abi')
        current_patch_version = body.get('current_patch_version')
        channel = body.get('channel') or 'stable'
        device_id = body.get('device_id')

        host = request.get_host()
        scheme = "https" if request.is_secure() or request.headers.get("x-forwarded-proto") == "https" else "http"

        res_data = PatchService.check_ota_v1(
            app_id=app_id,
            base_release=base_release,
            base_version_name=base_version_name,
            base_build_number=base_build_number,
            abi=abi,
            current_patch_version=current_patch_version,
            channel=channel,
            device_id=device_id,
            host=host,
            scheme=scheme
        )
        return JsonResponse(res_data)


@method_decorator(csrf_exempt, name='dispatch')
class OtaReportV1APIView(View):
    """
    اندپوینت عمومی ثبت رویداد و تله‌متری کلاینت OTA
    POST /api/v1/ota/report/
    """

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
        except Exception:
            body = request.POST.dict()

        app_id = body.get('app_id') or 'quran_tafakor'
        patch_version = body.get('patch_version') or ''
        event = body.get('event') or 'UNKNOWN'
        duration_ms = body.get('duration_ms')
        device_id = body.get('device_id')

        try:
            PatchService.record_telemetry(
                app_id=app_id,
                patch_version=patch_version,
                event=event,
                duration_ms=int(duration_ms) if duration_ms is not None else None,
                device_id=device_id
            )
            return JsonResponse({"ok": True})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=500)


class StoreReleasesAPIView(AdminAPIMixin, View):
    """لیست و ثبت/ویرایش نسخه‌های کافه‌بازار (BaseRelease)"""

    def get(self, request, *args, **kwargs):
        app_id = (request.GET.get('app_id') or '').strip()
        if not app_id:
            return JsonResponse([], safe=False)
        return JsonResponse(StoreReleaseService.list_store_releases(app_id), safe=False)

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8')) if request.body else {}
            app_id = (body.get('app_id') or '').strip()
            store_id = body.get('id')
            br = StoreReleaseService.save_store_release(
                app_id=app_id,
                version_string=body.get('version_string', ''),
                build_number=body.get('build_number', 0),
                channel=body.get('channel', 'beta'),
                is_mandatory=bool(body.get('is_mandatory', False)),
                is_active=bool(body.get('is_active', True)),
                release_notes=body.get('release_notes', ''),
                store_url=body.get('store_url', ''),
                store_web_url=body.get('store_web_url', ''),
                store_id=int(store_id) if store_id else None,
            )
            return JsonResponse({
                "ok": True,
                "id": br.id,
                "release_name": br.release_name,
                "version_string": br.version_string,
                "build_number": br.build_number,
                "channel": br.channel,
                "is_mandatory": br.is_mandatory,
                "is_active": br.is_active,
            })
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class PromoteStoreReleaseAPIView(AdminAPIMixin, View):
    """تأیید و انتقال اعلان کافه‌بازار از Beta به Stable"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            app_id = (body.get('app_id') or '').strip()
            store_id = int(body.get('store_id', 0))
            if not app_id or store_id <= 0:
                return JsonResponse({"ok": False, "error": "app_id و store_id معتبر الزامی است."}, status=400)
            br = StoreReleaseService.promote_to_stable(app_id, store_id)
            return JsonResponse({"ok": True, "id": br.id, "release_name": br.release_name, "channel": br.channel})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class ToggleStoreReleaseActiveAPIView(AdminAPIMixin, View):
    """فعال یا غیرفعال‌سازی یک نسخه استور کافه‌بازار"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            store_id = int(body.get('store_id', 0))
            is_active = StoreReleaseService.toggle_active(store_id)
            return JsonResponse({"ok": True, "is_active": is_active})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class ToggleStoreReleaseMandatoryAPIView(AdminAPIMixin, View):
    """تغییر وضعیت اجباری یا اختیاری بودن آپدیت کافه‌بازار"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            store_id = int(body.get('store_id', 0))
            is_mandatory = StoreReleaseService.toggle_mandatory(store_id)
            return JsonResponse({"ok": True, "is_mandatory": is_mandatory})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class DeleteStoreReleaseAPIView(AdminAPIMixin, View):
    """حذف نسخه استور کافه‌بازار (در صورت نداشتن پچ متصل)"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8'))
            store_id = int(body.get('store_id', 0))
            StoreReleaseService.delete_store_release(store_id)
            return JsonResponse({"ok": True})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class SimulateCheckAPIView(AdminAPIMixin, View):
    """شبیه‌ساز زنده استعلام کلاینت OTA برای آزمایش سناریوها از داخل پنل"""

    def post(self, request, *args, **kwargs):
        try:
            body = json.loads(request.body.decode('utf-8')) if request.body else {}
            app_id = (body.get('app_id') or 'quran_tafakor').strip()
            abi = (body.get('abi') or 'arm64-v8a').strip()
            channel = (body.get('channel') or 'stable').strip()
            base_build_number = body.get('base_build_number')
            base_release = (body.get('base_release') or '').strip() or None
            current_patch_version = (body.get('current_patch_version') or '').strip()

            host = request.get_host()
            scheme = "https" if request.is_secure() or request.headers.get("x-forwarded-proto") == "https" else "http"
            res = PatchService.check_ota_v1(
                app_id=app_id,
                base_release=base_release,
                base_build_number=int(base_build_number) if base_build_number not in (None, '') else None,
                abi=abi,
                current_patch_version=current_patch_version,
                channel=channel,
                host=host,
                scheme=scheme,
            )
            return JsonResponse({"ok": True, "request": body, "response": res})
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)


class OtaPublishV1APIView(CliOrAdminUploadMixin, View):
    """
    اندپوینت انتشار اتوماتیک بسته پچ چندمعماری (CLI Tool Publish)
    POST /api/v1/ota/publish/
    """

    def post(self, request, *args, **kwargs):
        file_obj = request.FILES.get('file') or request.FILES.get('bundle')
        channel = request.POST.get('channel')
        raw_force = request.POST.get('is_force')
        is_force = None
        if raw_force is not None and str(raw_force).strip() != '':
            is_force = str(raw_force).strip().lower() in ('1', 'true', 'yes')

        if not file_obj:
            return JsonResponse({"ok": False, "error": "فایل بسته پچ (patch_bundle.zip) یافت نشد."}, status=400)

        try:
            patch = PatchService.publish_patch_bundle(file_obj, channel=channel, is_force=is_force)
            artifacts_info = [
                {"abi": a.abi, "md5": a.md5, "size_bytes": a.file_size}
                for a in patch.artifacts.all()
            ]
            return JsonResponse({
                "ok": True,
                "patch_id": patch.id,
                "version": patch.version,
                "channel": patch.channel,
                "is_force": patch.is_force,
                "base_release": patch.base_release.release_name if patch.base_release else None,
                "artifacts": artifacts_info
            })
        except ValueError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=400)
        except Exception as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=500)
