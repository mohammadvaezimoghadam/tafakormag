from __future__ import annotations
import json
import hashlib
# apps/ota/services.py

import os
import socket
import logging
from typing import Optional, Dict, Any, List
from django.conf import settings
from django.db import transaction
from django.db.models import Avg, Count, F, Prefetch, Q
from django.core.files.uploadedfile import UploadedFile

from .models import App, Patch, Release, BaseRelease, PatchArtifact, TelemetryReport
from .version_utils import validate_new_patch_version, compare_versions

logger = logging.getLogger("ota.services")


def normalize_channel(channel: Optional[str], strict: bool = False) -> str:
    """نرمال‌سازی نام کانال انتشار ('stable' یا 'beta')"""
    val = str(channel or '').strip().lower()
    if not val:
        return 'stable'
    if val in ('stable', 'beta'):
        return val
    if strict:
        raise ValueError("کانال انتشار نامعتبر است. مقادیر مجاز: stable یا beta")
    return 'stable'


def suggest_next_patch_version(app: Optional[App]) -> str:
    """پیشنهاد خودکار شماره نسخه بعدی پچ بر اساس آخرین نسخه ثبت‌شده"""
    if not app:
        return "1.0.1"
    versions = list(app.patches.values_list('version', flat=True))
    if not versions:
        return "1.0.1"
    latest = versions[0]
    for v in versions[1:]:
        if compare_versions(v, latest) > 0:
            latest = v
    parts = [p for p in str(latest).strip().split('.') if p.isdigit()]
    if len(parts) >= 3:
        parts[-1] = str(int(parts[-1]) + 1)
        return '.'.join(parts)
    return "1.0.2"


class AppService:
    """لایه سرویس مدیریت اپلیکیشن‌های فلاتر"""

    @staticmethod
    def list_apps_summary() -> List[Dict[str, Any]]:
        """دریافت لیست اپلیکیشن‌ها بدون کوئری N+1 همراه با وضعیت پچ و کافه‌بازار"""
        apps = (
            App.objects.all()
            .annotate(
                total_patches_count=Count('patches', distinct=True),
                total_store_releases_count=Count('base_releases', distinct=True),
            )
            .prefetch_related(
                Prefetch(
                    'patches',
                    queryset=Patch.objects.filter(status='active', channel='stable').order_by('-id'),
                    to_attr='prefetched_stable_patches',
                ),
                Prefetch(
                    'patches',
                    queryset=Patch.objects.filter(status='active', channel='beta').order_by('-id'),
                    to_attr='prefetched_beta_patches',
                ),
                Prefetch(
                    'base_releases',
                    queryset=BaseRelease.objects.filter(is_active=True, channel='stable').order_by('-build_number', '-id'),
                    to_attr='prefetched_stable_stores',
                ),
                Prefetch(
                    'base_releases',
                    queryset=BaseRelease.objects.filter(is_active=True, channel='beta').order_by('-build_number', '-id'),
                    to_attr='prefetched_beta_stores',
                ),
            )
            .order_by('id')
        )
        result = []
        for a in apps:
            stable_p = a.prefetched_stable_patches[0] if a.prefetched_stable_patches else None
            beta_p = a.prefetched_beta_patches[0] if a.prefetched_beta_patches else None
            stable_s = a.prefetched_stable_stores[0] if a.prefetched_stable_stores else None
            beta_s = a.prefetched_beta_stores[0] if a.prefetched_beta_stores else None
            result.append({
                "id": a.id,
                "app_id": a.app_id,
                "name": a.name,
                "package_name": a.package_name,
                "platform": a.platform,
                "description": a.description,
                "is_active": a.is_active,
                "total_patches": a.total_patches_count,
                "total_store_releases": a.total_store_releases_count,
                "icon_url": a.icon_url,
                "active_version": stable_p.version if stable_p else None,
                "active_is_force": stable_p.is_force if stable_p else False,
                "active_beta_version": beta_p.version if beta_p else None,
                "active_beta_is_force": beta_p.is_force if beta_p else False,
                "active_store_version": stable_s.version_string if stable_s else None,
                "active_store_build": stable_s.build_number if stable_s else None,
                "active_store_mandatory": stable_s.is_mandatory if stable_s else False,
                "active_beta_store_version": beta_s.version_string if beta_s else None,
                "active_beta_store_build": beta_s.build_number if beta_s else None,
                "active_beta_store_mandatory": beta_s.is_mandatory if beta_s else False,
                "created_at": a.created_at.strftime("%Y-%m-%d %H:%M:%S") if a.created_at else "",
            })
        return result


    @staticmethod
    def get_app_by_id(app_id: str) -> Optional[App]:
        return App.objects.filter(Q(app_id=app_id) | Q(package_name=app_id)).first()

    @staticmethod
    def get_dashboard_context(app_id: Optional[str] = None) -> Dict[str, Any]:
        """تجمیع داده‌های صفحه داشبورد در لایه سرویس بدون منطق دیتابیسی در View"""
        apps_list = AppService.list_apps_summary()
        current_app = None
        if app_id:
            current_app = AppService.get_app_by_id(app_id.strip())
        if not current_app and apps_list:
            current_app = AppService.get_app_by_id(apps_list[0]['app_id'])
        if not current_app:
            current_app = App.objects.first()

        active_stable_patch = current_app.active_stable_patch if current_app else None
        active_beta_patch = current_app.active_beta_patch if current_app else None
        recent_patches = current_app.patches.all().order_by('-id')[:5] if current_app else []
        active_stable_store = (
            BaseRelease.objects.filter(app=current_app, is_active=True, channel='stable')
            .order_by('-build_number', '-id')
            .first()
            if current_app else None
        )
        active_beta_store = (
            BaseRelease.objects.filter(app=current_app, is_active=True, channel='beta')
            .order_by('-build_number', '-id')
            .first()
            if current_app else None
        )
        telemetry_summary = (
            PatchService.get_telemetry_summary(current_app.app_id)
            if current_app
            else {
                "total_reports": 0,
                "success_count": 0,
                "failure_count": 0,
                "rollback_count": 0,
                "success_rate": 0,
                "avg_duration_ms": None,
                "unique_devices": 0,
                "by_version": [],
                "recent_reports": [],
            }
        )

        return {
            'current_app': current_app,
            'active_patch': active_stable_patch,
            'active_stable_patch': active_stable_patch,
            'active_beta_patch': active_beta_patch,
            'recent_patches': recent_patches,
            'active_stable_store': active_stable_store,
            'active_beta_store': active_beta_store,
            'apps_list': apps_list,
            'telemetry_summary': telemetry_summary,
            'suggested_next_version': suggest_next_patch_version(current_app),
        }

    @staticmethod
    def create_app(
        app_id: str,
        name: str,
        package_name: str,
        description: str = "",
        platform: str = "all",
        icon_file = None,
        extra_metadata: Optional[Dict[str, Any]] = None
    ) -> App:
        """ثبت اپلیکیشن جدید با اعتبارسنجی یکتایی شناسه و آپلود اختیاری آیکون"""
        app_id = app_id.strip()
        if App.objects.filter(app_id=app_id).exists():
            raise ValueError(f"اپلیکیشنی با شناسه '{app_id}' قبلاً ثبت شده است.")

        app = App(
            app_id=app_id,
            name=name.strip(),
            package_name=package_name.strip(),
            description=description.strip(),
            platform=platform,
            extra_metadata=extra_metadata or {}
        )
        if icon_file:
            app.icon = icon_file
        app.save()
        logger.info(f"Created new Flutter App: {app.app_id} ({app.name})")
        return app

    @staticmethod
    def update_app(
        app_id: str,
        name: Optional[str] = None,
        package_name: Optional[str] = None,
        description: Optional[str] = None,
        platform: Optional[str] = None,
        icon_file = None,
        extra_metadata: Optional[Dict[str, Any]] = None
    ) -> App:
        """ویرایش مشخصات اپلیکیشن ثبت‌شده و به‌روزرسانی آیکون"""
        app = App.objects.filter(app_id=app_id.strip()).first()
        if not app:
            raise ValueError(f"اپلیکیشنی با شناسه '{app_id}' یافت نشد.")

        if name is not None and name.strip():
            app.name = name.strip()
        if package_name is not None and package_name.strip():
            app.package_name = package_name.strip()
        if description is not None:
            app.description = description.strip()
        if platform is not None:
            app.platform = platform
        if icon_file:
            app.icon = icon_file
        if extra_metadata is not None:
            app.extra_metadata = extra_metadata
        app.save()
        logger.info(f"Updated Flutter App: {app.app_id} ({app.name})")
        return app

    @staticmethod
    def delete_app(app_id: str) -> bool:
        """حذف کامل یک اپلیکیشن همراه با تمامی پچ‌ها، ریلیزهای APK و فایل‌های ذخیره شده روی دیسک"""
        app = App.objects.filter(app_id=app_id.strip()).first()
        if not app:
            raise ValueError(f"اپلیکیشنی با شناسه '{app_id}' یافت نشد.")

        # ۱. حذف فیزیکی پوشه پچ‌های این اپلیکیشن
        patches_root = str(getattr(settings, 'PATCHES_ROOT', getattr(settings, 'MEDIA_ROOT', 'patches')))
        patch_dir = os.path.join(patches_root, app.app_id)
        if os.path.exists(patch_dir):
            try:
                import shutil
                shutil.rmtree(patch_dir)
            except Exception as e:
                logger.warning(f"Could not remove patch directory {patch_dir}: {e}")

        # ۲. حذف فیزیکی پوشه فایل‌های نصبی APK این اپلیکیشن
        releases_root = str(getattr(settings, 'RELEASES_ROOT', 'releases'))
        release_dir = os.path.join(releases_root, app.app_id)
        if os.path.exists(release_dir):
            try:
                import shutil
                shutil.rmtree(release_dir)
            except Exception as e:
                logger.warning(f"Could not remove release directory {release_dir}: {e}")

        app_name = app.name
        app.delete()
        logger.info(f"Deleted Flutter App: {app_id} ({app_name}) and all its artifacts.")
        return True


class PatchService:
    """لایه سرویس مدیریت نسخه‌های پچ، استعلام OTA، انتشار و رول‌بک ایمن"""

    @staticmethod
    def get_patches_for_app(app_id: str) -> List[Dict[str, Any]]:
        """دریافت تمام پچ‌های یک اپلیکیشن به ترتیب جدیدترین بدون کوئری N+1"""
        patches = (
            Patch.objects.filter(app__app_id=app_id)
            .select_related('app', 'base_release')
            .prefetch_related('artifacts')
            .order_by('-id')
        )

        # تجمیع تله‌متری در یک کوئری واحد
        telemetry_rows = (
            TelemetryReport.objects.filter(app_id=app_id)
            .values('patch_version', 'event')
            .annotate(cnt=Count('id'))
        )
        telemetry_by_ver: Dict[str, Dict[str, int]] = {}
        for row in telemetry_rows:
            ver = row['patch_version']
            evt = (row['event'] or '').upper()
            bucket = telemetry_by_ver.setdefault(ver, {'success': 0, 'failed': 0, 'rollback': 0})
            if evt == 'SUCCESS':
                bucket['success'] += row['cnt']
            elif evt == 'ROLLBACK_TRIGGERED':
                bucket['rollback'] += row['cnt']
            elif 'FAIL' in evt or 'ERROR' in evt:
                bucket['failed'] += row['cnt']

        result = []
        for p in patches:
            artifacts = [
                {
                    "abi": a.abi,
                    "file_size": a.file_size,
                    "download_count": a.download_count,
                    "md5": a.md5,
                }
                for a in p.artifacts.all()
            ]
            t_stats = telemetry_by_ver.get(p.version, {'success': 0, 'failed': 0, 'rollback': 0})
            result.append({
                "id": p.id,
                "app_id": p.app.app_id,
                "version": p.version,
                "channel": p.channel,
                "base_release": p.base_release.release_name if p.base_release else None,
                "target_version_code": p.target_version_code,
                "target_abi": getattr(p, 'target_abi', 'multi'),
                "target_abi_display": p.get_target_abi_display() if hasattr(p, 'get_target_abi_display') else 'همه دستگاه‌ها (Multi)',
                "status": p.status,
                "is_active": 1 if p.is_active else 0,
                "is_force": 1 if p.is_force else 0,
                "canary_percentage": p.canary_percentage,
                "filename": p.filename,
                "size_bytes": p.size_bytes,
                "formatted_size": p.formatted_size,
                "md5": p.md5,
                "sha256": p.sha256,
                "release_notes": p.release_notes,
                "download_count": getattr(p, 'download_count', 0),
                "artifacts": artifacts,
                "telemetry": t_stats,
                "created_at": p.created_at.strftime("%Y-%m-%d %H:%M:%S") if p.created_at else "",
            })
        return result

    @staticmethod
    def check_update(
        app_id: str,
        version_code: Optional[int] = None,
        current_patch: Optional[str] = None,
        abi: Optional[str] = None,
        channel: Optional[str] = "stable",
        host: Optional[str] = None,
        scheme: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        بررسی یکپارچه و هوشمند استعلام کلاینت فلاتر (Legacy GET /check):
        - اولویت اول: بررسی نیاز به ارتقای نیتیو با فایل نصبی کامل (APK)
        - اولویت دوم: در صورت به‌روز بودن بیلد نیتیو، بررسی پچ دارت (OTA)
        """
        app = App.objects.filter(Q(app_id=app_id) | Q(package_name=app_id), is_active=True).first()
        if not app:
            return {
                "has_update": False,
                "message": f"اپلیکیشن با شناسه یا پکیج '{app_id}' یافت نشد یا غیرفعال است."
            }

        effective_channel = normalize_channel(channel)
        allowed_channels = ['beta', 'stable'] if effective_channel == 'beta' else ['stable']
        server_host = host or "localhost:8080"
        url_scheme = scheme or "http"

        client_vc = None
        if version_code is not None:
            try:
                client_vc = int(version_code)
            except (ValueError, TypeError):
                pass

        # اولویت ۱: هدایت به استور کافه‌بازار در صورت قدیمی بودن بیلد پایه (حذف دانلود مستقیم APK)
        latest_base = (
            BaseRelease.objects.filter(app=app, is_active=True, channel__in=allowed_channels)
            .order_by('-build_number', 'channel', '-id')
            .first()
        )
        if latest_base and client_vc is not None and client_vc < latest_base.build_number:
            default_msg = f"نسخه جدید قرآن ({latest_base.version_string}) در کافه‌بازار منتشر شده است. لطفاً برنامه را به‌روزرسانی کنید."
            return {
                "has_update": True,
                "status": "STORE_UPDATE_REQUIRED",
                "update_type": "store",
                "channel": latest_base.channel,
                "store": {
                    "latest_version": latest_base.version_string,
                    "store_url": latest_base.store_url,
                    "web_url": latest_base.store_web_url,
                    "is_mandatory": bool(latest_base.is_mandatory),
                    "message": (latest_base.release_notes or "").strip() or default_msg,
                },
            }

        # اولویت ۲: استعلام پچ دارت (OTA Hot Update)
        active_patch = None
        client_abi = (abi or '').strip().lower() if abi else None
        patch_qs = app.patches.filter(status='active', channel__in=allowed_channels)

        # ۱. استعلام بر اساس کد بیلد و معماری دقیق کلاینت
        if client_vc is not None and client_abi:
            active_patch = patch_qs.filter(target_version_code=client_vc, target_abi=client_abi).order_by('-id').first()
            if not active_patch:
                active_patch = patch_qs.filter(target_version_code=client_vc, target_abi='multi').order_by('-id').first()

        # ۲. استعلام فقط بر اساس کد بیلد
        if not active_patch and client_vc is not None:
            active_patch = patch_qs.filter(target_version_code=client_vc).order_by('-id').first()

        # ۳. پچ پیش‌فرض فعال برنامه در کانال مجاز
        if not active_patch:
            active_patch = patch_qs.order_by('-id').first()

        if not active_patch:
            # اگر پچ فعالی در سرور وجود ندارد ولی کلاینت پچ نصب کرده دارد (رول‌بک به نسخه پایه)
            if current_patch:
                return {
                    "has_update": True,
                    "action": "rollback",
                    "should_rollback": True,
                    "message": "پچ‌های فعال آرشیو شده‌اند؛ بازگشت به نسخه پایه."
                }
            return {
                "has_update": False,
                "message": "کلاینت به آخرین نسخه مجهز است و پچ فعال یا فایل نصبی جدیدی وجود ندارد."
            }

        # بررسی سازگاری شماره ساخت نیتیو با پچ
        if client_vc is not None and active_patch.target_version_code:
            if client_vc != active_patch.target_version_code:
                return {
                    "has_update": False,
                    "message": f"پچ جاری مخصوص بیلد نیتیو {active_patch.target_version_code} است (بیلد کلاینت: {client_vc})."
                }

        # بررسی تطابق با پچ جاری کلاینت
        if current_patch:
            curr_clean = str(current_patch).strip()
            if curr_clean == active_patch.version:
                return {
                    "has_update": False,
                    "message": "کلاینت هم‌اکنون به آخرین نسخه پچ مجهز است.",
                    "current_version": curr_clean,
                    "release_notes": active_patch.release_notes
                }

        patch_download_url = f"{url_scheme}://{server_host}/patches/{app.app_id}/{active_patch.version}/{active_patch.filename}"
        return {
            "has_update": True,
            "update_type": "patch",
            "channel": active_patch.channel,
            "app_id": app.app_id,
            "version": active_patch.version,
            "target_version_code": active_patch.target_version_code,
            "target_abi": getattr(active_patch, 'target_abi', 'multi'),
            "download_url": patch_download_url,
            "is_force": active_patch.is_force,
            "size_bytes": active_patch.size_bytes,
            "formatted_size": active_patch.formatted_size,
            "md5": active_patch.md5,
            "sha256": active_patch.sha256,
            "release_notes": active_patch.release_notes,
            "created_at": active_patch.created_at.strftime("%Y-%m-%d %H:%M:%S") if active_patch.created_at else ""
        }


    @staticmethod
    def publish_patch(
        app_id: str,
        file_obj: UploadedFile | Any,
        version: str,
        target_version_code: int = 1,
        target_abi: str = "multi",
        channel: str = "stable",
        is_force: bool = False,
        activate: bool = True,
        release_notes: str = "",
        extra_metadata: Optional[Dict[str, Any]] = None
    ) -> Patch:
        """بارگذاری و انتشار امن پچ جدید با ثبت اندازه، هش و متادیتا"""
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        effective_channel = normalize_channel(channel, strict=True)
        version = version.strip()
        if not version:
            raise ValueError("شماره نسخه پچ نمی‌تواند خالی باشد.")

        # اعتبارسنجی بزرگ‌تر بودن نسخه پچ جدید نسبت به نسخه‌های قبلی همین اپلیکیشن
        validate_new_patch_version(app, version)

        target_vc = int(target_version_code)
        linked_base = BaseRelease.objects.filter(app=app, build_number=target_vc).order_by('-id').first()

        with transaction.atomic():
            # در صورت انتشار به عنوان پچ فعال، فقط پچ‌های قبلی همین کانال و بیلد را آرشیو کن
            if activate:
                archive_qs = Patch.objects.filter(app=app, channel=effective_channel, status='active')
                if linked_base:
                    archive_qs = archive_qs.filter(
                        Q(base_release=linked_base) | Q(base_release__isnull=True, target_version_code=target_vc)
                    )
                else:
                    archive_qs = archive_qs.filter(target_version_code=target_vc)
                archive_qs.update(status='archived')

            # تشخیص یا تنظیم معماری هدف
            filename_lower = (file_obj.name if hasattr(file_obj, 'name') else '').lower()
            effective_abi = (target_abi or 'multi').strip().lower()
            if effective_abi == 'multi' and filename_lower:
                if 'x86_64' in filename_lower or 'emulator' in filename_lower:
                    effective_abi = 'x86_64'
                elif 'arm64' in filename_lower:
                    effective_abi = 'arm64-v8a'
                elif 'armeabi' in filename_lower:
                    effective_abi = 'armeabi-v7a'

            patch = Patch(
                app=app,
                base_release=linked_base,
                version=version,
                channel=effective_channel,
                target_version_code=target_vc,
                target_abi=effective_abi,
                status='active' if activate else 'archived',
                is_force=is_force,
                release_notes=release_notes.strip(),
                extra_metadata=extra_metadata or {}
            )
            patch.file = file_obj
            patch.filename = os.path.basename(file_obj.name) if hasattr(file_obj, 'name') else 'patch.zip'
            patch.save()

            logger.info(f"Published Patch #{patch.id} (v{version}, {effective_channel}) for app {app.app_id}. Status: {patch.status}")
            return patch

    @staticmethod
    def promote_patch_to_stable(app_id: str, patch_id: int) -> Patch:
        """ارتقای پچ از کانال Beta به کانال Stable و آرشیو پچ پایدار قبلی"""
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        patch = Patch.objects.filter(id=patch_id, app=app).first()
        if not patch:
            raise ValueError(f"پچ شماره #{patch_id} برای اپلیکیشن '{app_id}' یافت نشد.")

        with transaction.atomic():
            qs = Patch.objects.filter(app=app, channel='stable', status='active')
            if patch.base_release:
                qs = qs.filter(
                    Q(base_release=patch.base_release)
                    | Q(base_release__isnull=True, target_version_code=patch.base_release.build_number)
                )
            elif patch.target_version_code:
                qs = qs.filter(
                    Q(target_version_code=patch.target_version_code)
                    | Q(base_release__build_number=patch.target_version_code)
                )
            qs.exclude(id=patch.id).update(status='archived')

            patch.channel = 'stable'
            patch.status = 'active'
            patch.save(update_fields=['channel', 'status', 'updated_at'])

        logger.info(f"Promoted Patch #{patch.id} (v{patch.version}) for app {app_id} to stable.")
        return patch

    @staticmethod
    def rollback_to_patch(app_id: str, patch_id: int, channel: Optional[str] = None) -> Dict[str, Any]:
        """رول‌بک اختصاصی و امن به یک نسخه مشخص یا بازگشت به نسخه خام استور"""
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        # اگر patch_id برابر 0 باشد، پچ‌های فعال (در کانال مشخص یا همه کانال‌ها) را آرشیو می‌کند
        if patch_id == 0:
            ch_clean = str(channel or '').strip().lower()
            with transaction.atomic():
                qs = Patch.objects.filter(app=app, status='active')
                if ch_clean in ('stable', 'beta'):
                    qs = qs.filter(channel=ch_clean)
                archived_versions = list(qs.values_list('version', flat=True))
                qs.update(status='archived')
            logger.info(f"Reverted app '{app_id}' (channel={channel or 'all'}) from {archived_versions}.")
            if ch_clean == 'beta':
                has_stable_fallback = Patch.objects.filter(app=app, channel='stable', status='active').exists()
                msg = (
                    "پچ‌های فعال Beta لغو شدند؛ تسترها با کانال Stable همگام می‌شوند."
                    if has_stable_fallback
                    else "پچ‌های فعال Beta لغو شدند؛ تسترها به نسخه خام استور برمی‌گردند."
                )
            else:
                msg = "پچ‌های فعال آرشیو شدند؛ کلاینت‌ها به نسخه خام استور بازگردانده می‌شوند."
            return {"ok": True, "mode": "store_rollback", "archived_versions": archived_versions, "message": msg}

        patch = Patch.objects.filter(id=patch_id, app=app).first()
        if not patch:
            raise ValueError(f"پچ شماره #{patch_id} برای اپلیکیشن '{app_id}' یافت نشد.")

        with transaction.atomic():
            patch.activate_and_rollback()
        logger.info(f"Safely rolled back/activated app '{app_id}' to patch #{patch_id} (v{patch.version}, {patch.channel}).")
        return {
            "ok": True,
            "mode": "patch_rollback",
            "patch_id": patch.id,
            "version": patch.version,
            "channel": patch.channel,
            "message": f"پچ v{patch.version} در کانال {patch.channel} فعال شد.",
        }

    @staticmethod
    def rollback_to_previous_patch(
        app_id: str,
        channel: str = "stable",
        target_version_code: Optional[int] = None,
    ) -> Dict[str, Any]:
        """بازگشت یک مرحله به عقب (فعال‌سازی جدیدترین پچ آرشیوشده قبلی همین کانال و بیلد)"""
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        effective_channel = normalize_channel(channel, strict=True)
        active_qs = Patch.objects.filter(app=app, channel=effective_channel, status='active')
        if target_version_code:
            active_qs = active_qs.filter(
                Q(base_release__build_number=target_version_code) | Q(target_version_code=target_version_code)
            )
        active_patch = active_qs.order_by('-id').first()
        if not active_patch:
            raise ValueError(f"هیچ پچ فعالی در کانال {effective_channel} برای رول‌بک یافت نشد.")

        prev_qs = Patch.objects.filter(app=app, channel=effective_channel, status='archived').exclude(id=active_patch.id)
        effective_vc = target_version_code or (
            active_patch.base_release.build_number if active_patch.base_release else active_patch.target_version_code
        )
        if active_patch.base_release:
            prev_qs = prev_qs.filter(
                Q(base_release=active_patch.base_release)
                | Q(base_release__isnull=True, target_version_code=effective_vc)
            )
        elif effective_vc:
            prev_qs = prev_qs.filter(target_version_code=effective_vc)

        previous_patch = prev_qs.order_by('-id').first()
        if not previous_patch:
            raise ValueError(
                f"نسخه آرشیو قبلی قابل بازگشت برای بیلد {effective_vc} در کانال {effective_channel} وجود ندارد؛ می‌توانید از «بازگشت به نسخه خام استور» استفاده کنید."
            )

        from_ver = active_patch.version
        with transaction.atomic():
            previous_patch.activate_and_rollback()

        logger.info(
            f"Quick rollback app '{app_id}' ({effective_channel}): v{from_ver} -> v{previous_patch.version}"
        )
        return {
            "ok": True,
            "rolled_back_from": from_ver,
            "patch_id": previous_patch.id,
            "version": previous_patch.version,
            "channel": effective_channel,
            "message": f"کانال {effective_channel} از v{from_ver} به پچ قبلی v{previous_patch.version} بازگردانده شد.",
        }

    @staticmethod
    def update_patch_notes(patch_id: int, release_notes: str) -> Patch:
        """ویرایش یادداشت تغییرات یک پچ"""
        patch = Patch.objects.filter(id=patch_id).first()
        if not patch:
            raise ValueError(f"پچ شماره #{patch_id} یافت نشد.")
        clean_notes = (release_notes or "").strip()
        patch.release_notes = clean_notes
        patch.change_log = clean_notes
        patch.save(update_fields=['release_notes', 'change_log', 'updated_at'])
        return patch

    @staticmethod
    def set_patch_status(patch_id: int, status: str) -> Patch:
        """تغییر وضعیت پچ (active / archived / disabled)"""
        patch = Patch.objects.filter(id=patch_id).first()
        if not patch:
            raise ValueError(f"پچ شماره #{patch_id} یافت نشد.")
        clean_status = (status or '').strip().lower()
        if clean_status not in ('active', 'archived', 'disabled'):
            raise ValueError("وضعیت نامعتبر است. مقادیر مجاز: active, archived, disabled")
        if clean_status == 'active':
            with transaction.atomic():
                patch.activate_and_rollback()
        else:
            patch.status = clean_status
            patch.save(update_fields=['status', 'updated_at'])
        return patch

    @staticmethod
    def toggle_force_policy(patch_id: int) -> bool:
        """تغییر سیاست اجباری / اختیاری پچ"""
        patch = Patch.objects.filter(id=patch_id).first()
        if not patch:
            raise ValueError(f"پچ شماره #{patch_id} یافت نشد.")

        patch.is_force = not patch.is_force
        patch.save(update_fields=['is_force', 'updated_at'])
        logger.info(f"Toggled force policy for patch #{patch_id} to {patch.is_force}")
        return patch.is_force

    @staticmethod
    def delete_patch(patch_id: int) -> bool:
        """حذف فیزیکی فایل باینری از دیسک و رکورد از پایگاه داده"""
        patch = Patch.objects.filter(id=patch_id).first()
        if not patch:
            raise ValueError(f"پچ شماره #{patch_id} یافت نشد.")

        # حذف فایل از دیسک
        try:
            if patch.file and os.path.exists(patch.file.path):
                file_dir = os.path.dirname(patch.file.path)
                os.remove(patch.file.path)
                if os.path.exists(file_dir) and not os.listdir(file_dir):
                    os.rmdir(file_dir)
        except Exception as e:
            logger.warning(f"Could not remove patch file from disk: {e}")

        patch_version = patch.version
        app_id = patch.app.app_id
        patch.delete()
        logger.info(f"Deleted patch #{patch_id} (v{patch_version}) for app {app_id}.")
        return True


    @staticmethod
    def check_ota_v1(
        app_id: str,
        base_release: Optional[str] = None,
        base_version_name: Optional[str] = None,
        base_build_number: Optional[int] = None,
        abi: Optional[str] = None,
        current_patch_version: Optional[str] = None,
        channel: Optional[str] = "stable",
        device_id: Optional[str] = None,
        host: Optional[str] = None,
        scheme: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        پیاده‌سازی استاندارد استعلام نسخه بر اساس معماری Shorebird-Grade (POST /api/v1/ota/check/)
        - بررسی ایزوله‌سازی Base Release
        - هدایت خودکار به استور در صورت قدیمی بودن بیلد (STORE_UPDATE_REQUIRED)
        - توزیع پچ هماهنگ با معماری پردازنده (Multi-ABI Architecture)
        """
        server_host = host or "localhost:8080"
        url_scheme = scheme or "http"
        effective_channel = normalize_channel(channel)
        allowed_channels = ['beta', 'stable'] if effective_channel == 'beta' else ['stable']
        app = App.objects.filter(Q(app_id=app_id) | Q(package_name=app_id), is_active=True).first()

        # استخراج شماره ساخت
        build_num = None
        if base_build_number is not None:
            try:
                build_num = int(base_build_number)
            except (ValueError, TypeError):
                pass

        # ۱. یافتن یا مطابقت Base Release (ایزوله به ازای همین اپلیکیشن)
        base_rel = None
        if base_release:
            base_rel = BaseRelease.objects.filter(app=app, release_name=base_release.strip()).first() if app else BaseRelease.objects.filter(release_name=base_release.strip()).first()
        if not base_rel and build_num is not None:
            base_rel = BaseRelease.objects.filter(app=app, build_number=build_num).first() if app else BaseRelease.objects.filter(build_number=build_num).first()

        # ۲. اولویت اول: بررسی وجود نسخه جدیدتر در کافه‌بازار (Store Update — بدون دانلود مستقیم APK)
        if app:
            latest_base = (
                BaseRelease.objects.filter(app=app, is_active=True, channel__in=allowed_channels)
                .order_by('-build_number', 'channel', '-id')
                .first()
            )
        else:
            latest_base = (
                BaseRelease.objects.filter(is_active=True, channel__in=allowed_channels)
                .order_by('-build_number', 'channel', '-id')
                .first()
            )

        if build_num is not None and latest_base is not None and build_num < latest_base.build_number:
            logger.info(f"[OTA/v1] Client on older build ({build_num} < {latest_base.build_number}, channel={effective_channel}). Triggering Cafe Bazaar store update.")
            default_msg = f"نسخه جدید قرآن ({latest_base.version_string}) در کافه‌بازار منتشر شده است. لطفاً برنامه را به‌روزرسانی کنید."
            return {
                "status": "STORE_UPDATE_REQUIRED",
                "store": {
                    "latest_version": latest_base.version_string,
                    "store_url": latest_base.store_url,
                    "web_url": latest_base.store_web_url,
                    "is_mandatory": bool(latest_base.is_mandatory),
                    "message": (latest_base.release_notes or "").strip() or default_msg,
                }
            }

        # ۳. اولویت دوم: بررسی پچ سازگار با این Base Release و کانال کلاینت
        query = Q(status='active', channel__in=allowed_channels)

        patches_qs = Patch.objects.none()
        if app and base_rel:
            patches_qs = app.patches.filter(
                query & (Q(base_release=base_rel) | Q(base_release__isnull=True, target_version_code=base_rel.build_number))
            ).prefetch_related('artifacts').order_by('-id')
        elif base_rel:
            patches_qs = base_rel.patches.filter(query).prefetch_related('artifacts').order_by('-id')
        elif app and build_num is not None:
            patches_qs = app.patches.filter(query, target_version_code=build_num).prefetch_related('artifacts').order_by('-id')

        candidate_patches = list(patches_qs)
        active_patch = None
        if candidate_patches:
            active_patch = candidate_patches[0]
            for cand in candidate_patches[1:]:
                cmp_val = compare_versions(cand.version, active_patch.version)
                if cmp_val > 0 or (cmp_val == 0 and cand.channel == 'beta' and active_patch.channel != 'beta'):
                    active_patch = cand

        # در صورت نبود پچ فعال برای این بیلد:
        if not active_patch:
            if current_patch_version and str(current_patch_version).strip():
                return {
                    "status": "ROLLBACK",
                    "action": "rollback",
                    "should_rollback": True,
                    "message": "پچ‌های فعال آرشیو شده‌اند؛ بازگشت به نسخه پایه استور."
                }
            return {
                "status": "UP_TO_DATE",
                "message": "اپلیکیشن شما به‌روز است."
            }

        # ۴. بررسی تطابق با پچ نصب شده فعلی
        if current_patch_version:
            curr_clean = str(current_patch_version).strip()
            if curr_clean == active_patch.version.strip():
                return {
                    "status": "UP_TO_DATE",
                    "message": "اپلیکیشن شما مجهز به آخرین پچ است."
                }

        # ۵. انتخاب فایل هماهنگ با پردازنده کلاینت (ABI)
        client_abi = (abi or '').strip().lower()
        artifact = None
        prefetched_artifacts = list(active_patch.artifacts.all())
        if prefetched_artifacts:
            if client_abi:
                artifact = next((a for a in prefetched_artifacts if a.abi == client_abi), None)
            if not artifact:
                artifact = next((a for a in prefetched_artifacts if a.abi == 'multi'), None) or prefetched_artifacts[0]

        if artifact and artifact.file:
            patches_prefix = str(getattr(settings, 'PATCHES_URL', '/patches/'))
            if not patches_prefix.startswith('/'):
                patches_prefix = '/' + patches_prefix
            if not patches_prefix.endswith('/'):
                patches_prefix += '/'
            download_url = f"{url_scheme}://{server_host}{patches_prefix}{artifact.file.name.lstrip('/')}"
            md5_val = artifact.md5
            size_val = artifact.file_size
        else:
            download_url = f"{url_scheme}://{server_host}/patches/{app.app_id if app else 'app'}/{active_patch.version}/{active_patch.filename}"
            md5_val = active_patch.md5
            size_val = active_patch.size_bytes

        # محاسبه دقیق target_version_code بر اساس معماری پردازنده کلاینت و شماره بیلد نیتیو
        effective_build = build_num or (base_rel.build_number if base_rel else 1)
        abi_offsets = {
            'armeabi-v7a': 1000,
            'arm64-v8a': 2000,
            'x86_64': 4000,
        }
        if client_abi in abi_offsets:
            offset = abi_offsets[client_abi]
            target_vc = offset + effective_build if effective_build < 1000 else effective_build
        else:
            target_vc = active_patch.target_version_code or effective_build

        return {
            "status": "PATCH_AVAILABLE",
            "update_type": "patch",
            "channel": active_patch.channel,
            "has_update": True,
            "patch": {
                "version": active_patch.version,
                "download_url": download_url,
                "target_version_code": target_vc,
                "target_abi": client_abi or getattr(active_patch, 'target_abi', 'multi'),
                "md5": md5_val,
                "size_bytes": size_val,
                "is_mandatory": active_patch.is_mandatory or active_patch.is_force,
                "is_force": active_patch.is_mandatory or active_patch.is_force,
                "change_log": active_patch.change_log or active_patch.release_notes or f"به‌روزرسانی پچ نسخه {active_patch.version}",
                "release_notes": active_patch.release_notes or active_patch.change_log or f"به‌روزرسانی پچ نسخه {active_patch.version}",
                "update_type": "patch",
                "channel": active_patch.channel,
            }
        }

    @staticmethod
    def publish_patch_bundle(file_obj, channel: Optional[str] = None, is_force: Optional[bool] = None) -> Patch:
        """
        پردازش خودکار فایل پکیج زیپ چندمعماری (Zero-Input Multi-ABI Upload)
        - استخراج manifest.json
        - ثبت BaseRelease و Patch
        - تفکیک خودکار و ذخیره فایل‌های arm64-v8a و armeabi-v7a و x86_64
        - محاسبه هش MD5 هر فایل به صورت خودکار
        """
        import zipfile
        from django.core.files.base import ContentFile

        if not zipfile.is_zipfile(file_obj):
            raise ValueError("فایل ارسالی یک فایل زیپ معتبر نیست.")

        file_obj.seek(0)
        with zipfile.ZipFile(file_obj, 'r') as zf:
            namelist = zf.namelist()
            manifest = {}
            if 'manifest.json' in namelist:
                with zf.open('manifest.json') as mf:
                    manifest = json.loads(mf.read().decode('utf-8'))

            app_id = manifest.get('app_id', 'quran_tafakor')
            version = str(manifest.get('version', '1.0.1')).strip()
            base_rel_name = str(manifest.get('base_release', '1.0.0+1')).strip()
            change_log = str(manifest.get('change_log', '') or '')
            raw_channel = (channel or '').strip() or manifest.get('channel') or 'stable'
            patch_channel = normalize_channel(raw_channel, strict=True)
            effective_force = bool(is_force) if is_force is not None else bool(manifest.get('is_force', False))

            # استخراج شماره ساخت
            build_num = 1
            version_str = "1.0.0"
            if '+' in base_rel_name:
                parts = base_rel_name.split('+')
                version_str = parts[0]
                try:
                    build_num = int(parts[1])
                except ValueError:
                    pass

            with transaction.atomic():
                app, _ = App.objects.get_or_create(
                    app_id=app_id,
                    defaults={"name": "قرآن و تفکر", "package_name": "com.qurantafakor.app"}
                )

                base_rel, _ = BaseRelease.objects.get_or_create(
                    release_name=base_rel_name,
                    defaults={
                        "app": app,
                        "build_number": build_num,
                        "version_string": version_str,
                        "channel": patch_channel,
                        "is_active": True
                    }
                )

                # آرشیو پچ‌های قبلی همین کانال و بیس (بدون دست زدن به کانال دیگر)
                Patch.objects.filter(
                    app=app, channel=patch_channel, status='active'
                ).filter(
                    Q(base_release=base_rel) | Q(base_release__isnull=True, target_version_code=build_num)
                ).update(status='archived')

                existing_patch = Patch.objects.filter(app=app, base_release=base_rel, version=version).first()
                if existing_patch and existing_patch.channel == 'stable' and patch_channel == 'beta':
                    raise ValueError(
                        f"نسخه پچ v{version} قبلاً در کانال Stable منتشر شده است؛ برای تست در Beta شماره نسخه جدیدتری انتخاب کنید."
                    )

                patch, _ = Patch.objects.get_or_create(
                    app=app,
                    base_release=base_rel,
                    version=version,
                    defaults={
                        "channel": patch_channel,
                        "status": "active",
                        "is_force": effective_force,
                        "is_mandatory": effective_force,
                        "change_log": change_log,
                        "release_notes": change_log,
                        "target_version_code": build_num,
                        "target_abi": "multi"
                    }
                )
                patch.status = 'active'
                patch.channel = patch_channel
                patch.is_force = effective_force
                patch.is_mandatory = effective_force
                patch.target_abi = 'multi'
                patch.target_version_code = build_num
                patch.change_log = change_log
                patch.release_notes = change_log
                patch.save()

                # بررسی و استخراج فایل‌های هر معماری
                primary_artifact = None
                abis = ['arm64-v8a', 'armeabi-v7a', 'x86_64']
                for abi in abis:
                    candidate_names = [f"{abi}/patch.zip", f"{abi}/libapp.so", f"{abi}.zip"]
                    matched_name = None
                    for c in candidate_names:
                        if c in namelist:
                            matched_name = c
                            break

                    if matched_name:
                        file_bytes = zf.read(matched_name)
                        hasher = hashlib.md5()
                        hasher.update(file_bytes)
                        md5_val = hasher.hexdigest()
                        size_val = len(file_bytes)

                        artifact, _ = PatchArtifact.objects.get_or_create(
                            patch=patch,
                            abi=abi,
                            defaults={"md5": md5_val, "file_size": size_val}
                        )
                        artifact.file.save(os.path.basename(matched_name), ContentFile(file_bytes), save=False)
                        artifact.md5 = md5_val
                        artifact.file_size = size_val
                        artifact.save()
                        if not primary_artifact or abi == 'arm64-v8a':
                            primary_artifact = artifact
                        logger.info(f"[OTA/Publish] Stored artifact {abi}: size={size_val}, md5={md5_val}")

                if primary_artifact and primary_artifact.file:
                    patch.file = primary_artifact.file
                    patch.filename = os.path.basename(primary_artifact.file.name)
                    patch.md5 = primary_artifact.md5
                    patch.size_bytes = primary_artifact.file_size
                    patch.save(update_fields=['file', 'filename', 'md5', 'size_bytes'])

                return patch

    @staticmethod
    def record_telemetry(app_id: str, patch_version: str, event: str, duration_ms: Optional[int] = None, device_id: Optional[str] = None):
        """ثبت گزارش رویداد تله‌متری OTA"""
        return TelemetryReport.objects.create(
            app_id=app_id,
            patch_version=patch_version,
            event=event,
            duration_ms=duration_ms,
            device_id=device_id or ""
        )

    @staticmethod
    def get_telemetry_summary(
        app_id: str,
        limit: int = 30,
        patch_version: Optional[str] = None,
        event: Optional[str] = None,
    ) -> Dict[str, Any]:
        """گزارش تجمیعی تله‌متری، نرخ موفقیت و فیلتر رویدادهای یک اپلیکیشن"""
        base_qs = TelemetryReport.objects.filter(app_id=app_id)
        agg = base_qs.aggregate(
            total_reports=Count('id'),
            success_count=Count('id', filter=Q(event='SUCCESS')),
            failure_count=Count('id', filter=Q(event__icontains='FAIL') | Q(event__icontains='ERROR')),
            rollback_count=Count('id', filter=Q(event='ROLLBACK_TRIGGERED')),
            avg_duration_ms=Avg('duration_ms', filter=Q(event='SUCCESS', duration_ms__isnull=False)),
            unique_devices=Count('device_id', distinct=True, filter=~Q(device_id='')),
        )
        total_cnt = agg["total_reports"] or 0
        success_cnt = agg["success_count"] or 0
        failure_cnt = agg["failure_count"] or 0
        rollback_cnt = agg["rollback_count"] or 0
        success_rate = round((success_cnt / total_cnt) * 100, 1) if total_cnt > 0 else 0.0
        avg_dur = round(agg["avg_duration_ms"]) if agg["avg_duration_ms"] is not None else None

        by_version_rows = (
            base_qs.values('patch_version')
            .annotate(
                total=Count('id'),
                success=Count('id', filter=Q(event='SUCCESS')),
                failed=Count('id', filter=Q(event__icontains='FAIL') | Q(event__icontains='ERROR')),
                rollback=Count('id', filter=Q(event='ROLLBACK_TRIGGERED')),
                avg_ms=Avg('duration_ms', filter=Q(event='SUCCESS', duration_ms__isnull=False)),
            )
            .order_by('-total')[:12]
        )
        by_version = []
        for row in by_version_rows:
            t = row['total'] or 0
            s = row['success'] or 0
            by_version.append({
                "patch_version": row['patch_version'] or '-',
                "total": t,
                "success": s,
                "failed": row['failed'] or 0,
                "rollback": row['rollback'] or 0,
                "success_rate": round((s / t) * 100, 1) if t > 0 else 0.0,
                "avg_duration_ms": round(row['avg_ms']) if row['avg_ms'] is not None else None,
            })

        filtered_qs = base_qs
        if patch_version and str(patch_version).strip() and str(patch_version).strip() != 'all':
            filtered_qs = filtered_qs.filter(patch_version=str(patch_version).strip())
        if event and str(event).strip() and str(event).strip() != 'all':
            evt_clean = str(event).strip().upper()
            if evt_clean == 'FAILED':
                filtered_qs = filtered_qs.filter(Q(event__icontains='FAIL') | Q(event__icontains='ERROR'))
            else:
                filtered_qs = filtered_qs.filter(event=evt_clean)

        recent = [
            {
                "id": r.id,
                "patch_version": r.patch_version,
                "event": r.event,
                "duration_ms": r.duration_ms,
                "device_id": r.device_id,
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
            }
            for r in filtered_qs.order_by('-created_at')[:max(1, min(limit, 100))]
        ]
        return {
            "total_reports": total_cnt,
            "success_count": success_cnt,
            "failure_count": failure_cnt,
            "rollback_count": rollback_cnt,
            "success_rate": success_rate,
            "avg_duration_ms": avg_dur,
            "unique_devices": agg["unique_devices"] or 0,
            "by_version": by_version,
            "recent_reports": recent,
        }

    @staticmethod
    def resolve_patch_download(rel_path: str) -> Optional[str]:
        """اعتبارسنجی مسیر فایل پچ و ثبت افزایش شمارنده دانلود"""
        patches_root = os.path.abspath(str(getattr(settings, 'PATCHES_ROOT', getattr(settings, 'MEDIA_ROOT', settings.BASE_DIR / 'patches'))))
        full_path = os.path.abspath(os.path.normpath(os.path.join(patches_root, rel_path)))

        try:
            is_inside = os.path.commonpath([patches_root, full_path]) == patches_root
        except ValueError:
            is_inside = False

        if not is_inside or not os.path.isfile(full_path):
            return None

        try:
            parts = rel_path.strip('/').split('/')
            if len(parts) >= 2:
                Patch.objects.filter(app__app_id=parts[0], version=parts[1]).update(download_count=F('download_count') + 1)
            if len(parts) >= 4:
                PatchArtifact.objects.filter(
                    patch__app__app_id=parts[0],
                    patch__version=parts[1],
                    abi=parts[2],
                ).update(download_count=F('download_count') + 1)
        except Exception:
            pass

        return full_path


class SystemService:
    """اطلاعات سلامت سرور، پورت‌ها و آدرس‌های شناسایی‌شده شبکه"""

    @staticmethod
    def get_status() -> Dict[str, Any]:
        ips = []
        try:
            hostname = socket.gethostname()
            for ip in socket.gethostbyname_ex(hostname)[2]:
                if not ip.startswith("127.") and not ip.startswith("169.254."):
                    ips.append(ip)
        except Exception:
            pass

        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
            s.close()
            if primary not in ips and not primary.startswith("127."):
                ips.append(primary)
        except Exception:
            pass

        return {
            "port": getattr(settings, "PORT", 8080),
            "ips": ips or ["127.0.0.1"],
            "total_apps": App.objects.count(),
            "total_patches": Patch.objects.count(),
            "total_releases": Release.objects.count()
        }


class StoreReleaseService:
    """مدیریت نسخه‌های استور / کافه‌بازار (BaseRelease) بدون فایل APK"""

    @staticmethod
    def _serialize(br: BaseRelease, patches_count: int = 0) -> Dict[str, Any]:
        return {
            "id": br.id,
            "app_id": br.app.app_id if br.app else "",
            "release_name": br.release_name,
            "version_string": br.version_string,
            "build_number": br.build_number,
            "channel": br.channel,
            "is_active": 1 if br.is_active else 0,
            "is_mandatory": 1 if br.is_mandatory else 0,
            "release_notes": br.release_notes or "",
            "store_url": br.store_url,
            "store_web_url": br.store_web_url,
            "patches_count": patches_count,
            "created_at": br.created_at.strftime("%Y-%m-%d %H:%M:%S") if br.created_at else "",
        }

    @staticmethod
    def list_store_releases(app_id: str) -> List[Dict[str, Any]]:
        qs = (
            BaseRelease.objects.filter(app__app_id=app_id)
            .select_related('app')
            .annotate(patches_count=Count('patches', distinct=True))
            .order_by('-build_number', '-id')
        )
        return [StoreReleaseService._serialize(br, br.patches_count) for br in qs]

    @staticmethod
    def save_store_release(
        app_id: str,
        version_string: str,
        build_number: int,
        channel: str = "beta",
        is_mandatory: bool = False,
        is_active: bool = True,
        release_notes: str = "",
        store_url: str = "",
        store_web_url: str = "",
        store_id: Optional[int] = None,
    ) -> BaseRelease:
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        effective_channel = normalize_channel(channel, strict=True)
        ver_str = (version_string or "").strip()
        if not ver_str:
            raise ValueError("نام نسخه نمایشی (مثلاً 1.0.2) الزامی است.")
        try:
            bn = int(build_number)
            if bn <= 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("شماره بیلد پایه باید یک عدد صحیح مثبت باشد.")

        default_bazaar = f"bazaar://details?id={app.package_name}"
        default_web = f"https://cafebazaar.ir/app/{app.package_name}"
        eff_store_url = (store_url or "").strip() or default_bazaar
        eff_web_url = (store_web_url or "").strip() or default_web
        eff_notes = (release_notes or "").strip()
        release_name = f"{ver_str}+{bn}"

        with transaction.atomic():
            if store_id:
                br = BaseRelease.objects.filter(id=store_id, app=app).first()
                if not br:
                    raise ValueError(f"نسخه استور #{store_id} یافت نشد.")
                conflict = BaseRelease.objects.filter(release_name=release_name).exclude(id=br.id).first()
                if conflict:
                    raise ValueError(f"نسخه با شناسه '{release_name}' قبلاً ثبت شده است.")
                br.release_name = release_name
                br.version_string = ver_str
                br.build_number = bn
                br.channel = effective_channel
                br.is_mandatory = bool(is_mandatory)
                br.is_active = bool(is_active)
                br.release_notes = eff_notes
                br.store_url = eff_store_url
                br.store_web_url = eff_web_url
                br.save()
            else:
                br, _ = BaseRelease.objects.update_or_create(
                    release_name=release_name,
                    defaults={
                        "app": app,
                        "version_string": ver_str,
                        "build_number": bn,
                        "channel": effective_channel,
                        "is_mandatory": bool(is_mandatory),
                        "is_active": bool(is_active),
                        "release_notes": eff_notes,
                        "store_url": eff_store_url,
                        "store_web_url": eff_web_url,
                    },
                )

            if br.is_active:
                BaseRelease.objects.filter(app=app, channel=effective_channel).exclude(id=br.id).update(is_active=False)

        logger.info(f"Saved Store BaseRelease #{br.id} ({br.release_name}, {br.channel}, mandatory={br.is_mandatory}).")
        return br

    @staticmethod
    def promote_to_stable(app_id: str, store_id: int) -> BaseRelease:
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")
        br = BaseRelease.objects.filter(id=store_id, app=app).first()
        if not br:
            raise ValueError(f"نسخه استور #{store_id} یافت نشد.")
        with transaction.atomic():
            br.channel = 'stable'
            br.is_active = True
            br.save(update_fields=['channel', 'is_active'])
            BaseRelease.objects.filter(app=app, channel='stable').exclude(id=br.id).update(is_active=False)
        logger.info(f"Promoted Store BaseRelease #{br.id} ({br.release_name}) to stable.")
        return br

    @staticmethod
    def toggle_active(store_id: int) -> bool:
        br = BaseRelease.objects.filter(id=store_id).select_related('app').first()
        if not br:
            raise ValueError(f"نسخه استور #{store_id} یافت نشد.")
        with transaction.atomic():
            br.is_active = not br.is_active
            br.save(update_fields=['is_active'])
            if br.is_active and br.app:
                BaseRelease.objects.filter(app=br.app, channel=br.channel).exclude(id=br.id).update(is_active=False)
        return br.is_active

    @staticmethod
    def toggle_mandatory(store_id: int) -> bool:
        br = BaseRelease.objects.filter(id=store_id).first()
        if not br:
            raise ValueError(f"نسخه استور #{store_id} یافت نشد.")
        br.is_mandatory = not br.is_mandatory
        br.save(update_fields=['is_mandatory'])
        return br.is_mandatory

    @staticmethod
    def delete_store_release(store_id: int) -> bool:
        br = BaseRelease.objects.filter(id=store_id).first()
        if not br:
            raise ValueError(f"نسخه استور #{store_id} یافت نشد.")
        if br.patches.exists():
            raise ValueError("این نسخه پایه دارای پچ‌های متصل است؛ برای عدم هدایت کاربران، کافی است وضعیت آن را غیرفعال کنید.")
        br.delete()
        return True


class ReleaseService:
    """لایه سرویس مدیریت نسخه‌های نصبی نیتیو (فایل‌های کامل APK)"""

    @staticmethod
    def list_releases_for_app(app_id: str) -> List[Dict[str, Any]]:
        releases = Release.objects.filter(app__app_id=app_id).select_related('app').order_by('-version_code', '-id')
        result = []
        for r in releases:
            download_url = f"/releases/{r.app.app_id}/{r.version_code}/{r.filename}" if r.filename else ""
            result.append({
                "id": r.id,
                "app_id": r.app.app_id,
                "version_name": r.version_name,
                "version_code": r.version_code,
                "channel": r.channel,
                "status": r.status,
                "is_active": 1 if r.is_active else 0,
                "is_force": 1 if r.is_force else 0,
                "filename": r.filename,
                "download_url": download_url,
                "size_bytes": r.size_bytes,
                "formatted_size": r.formatted_size,
                "download_count": r.download_count,
                "md5": r.md5,
                "sha256": r.sha256,
                "release_notes": r.release_notes,
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
            })
        return result

    @staticmethod
    def publish_release(
        app_id: str,
        file_obj: UploadedFile | Any,
        version_name: str,
        version_code: int,
        channel: str = "stable",
        is_force: bool = False,
        activate: bool = True,
        release_notes: str = "",
        extra_metadata: Optional[Dict[str, Any]] = None
    ) -> Release:
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        effective_channel = normalize_channel(channel, strict=True)
        version_name = version_name.strip()
        if not version_name:
            raise ValueError("نام نسخه (version_name) نمی‌تواند خالی باشد.")

        try:
            vc = int(version_code)
            if vc <= 0:
                raise ValueError("کد بیلد نیتیو باید یک عدد مثبت باشد.")
        except (TypeError, ValueError):
            raise ValueError("کد بیلد نیتیو (version_code) باید یک عدد معتبر باشد.")

        # اعتبارسنجی بزرگ‌تر بودن version_code نسبت به نسخه‌های قبلی همین کانال
        existing = Release.objects.filter(app=app, channel=effective_channel, version_code__gt=vc)
        if existing.exists():
            max_vc = max(r.version_code for r in existing)
            raise ValueError(
                f"کد بیلد نیتیو جدید ({vc}) نمی‌تواند کمتر از بالاترین نسخه ثبت‌شده در کانال {effective_channel} ({max_vc}) باشد."
            )

        with transaction.atomic():
            if activate:
                Release.objects.filter(app=app, channel=effective_channel, status='active').update(status='archived')

            # در صورتی که نسخه‌ای با همین شماره بیلد و کانال قبلاً ثبت شده باشد آرشیو می‌شود
            Release.objects.filter(app=app, channel=effective_channel, version_code=vc).update(status='archived')

            release = Release(
                app=app,
                version_name=version_name,
                version_code=vc,
                channel=effective_channel,
                status='active' if activate else 'archived',
                is_force=is_force,
                release_notes=release_notes.strip(),
                extra_metadata=extra_metadata or {}
            )
            release.file = file_obj
            release.filename = os.path.basename(file_obj.name) if hasattr(file_obj, 'name') else 'app-release.apk'
            release.save()

            # همگام‌سازی با BaseRelease فقط در همان کانال
            base_rel_name = f"{version_name}+{vc}"
            base_rel, _ = BaseRelease.objects.update_or_create(
                release_name=base_rel_name,
                defaults={
                    'app': app,
                    'build_number': vc,
                    'version_string': version_name,
                    'channel': effective_channel,
                    'is_active': activate
                }
            )
            if activate:
                BaseRelease.objects.filter(app=app, channel=effective_channel).exclude(id=base_rel.id).update(is_active=False)

            logger.info(f"Published Native Release #{release.id} (v{version_name}, Build {vc}, {effective_channel}) for app {app.app_id}.")
            return release

    @staticmethod
    def promote_release_to_stable(app_id: str, release_id: int) -> Release:
        """ارتقای نسخه APK از کانال Beta به کانال Stable"""
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        release = Release.objects.filter(id=release_id, app=app).first()
        if not release:
            raise ValueError(f"نسخه شماره #{release_id} یافت نشد.")

        with transaction.atomic():
            Release.objects.filter(app=app, channel='stable', status='active').exclude(id=release.id).update(status='archived')
            release.channel = 'stable'
            release.status = 'active'
            release.save(update_fields=['channel', 'status', 'updated_at'])

            base_rel_name = f"{release.version_name}+{release.version_code}"
            base_rel, _ = BaseRelease.objects.update_or_create(
                release_name=base_rel_name,
                defaults={
                    'app': app,
                    'build_number': release.version_code,
                    'version_string': release.version_name,
                    'channel': 'stable',
                    'is_active': True
                }
            )
            BaseRelease.objects.filter(app=app, channel='stable').exclude(id=base_rel.id).update(is_active=False)

        logger.info(f"Promoted Native Release #{release.id} (Build {release.version_code}) for app '{app_id}' to stable.")
        return release

    @staticmethod
    def rollback_to_release(app_id: str, release_id: int, channel: Optional[str] = None) -> bool:
        app = App.objects.filter(app_id=app_id).first()
        if not app:
            raise ValueError(f"اپلیکیشن '{app_id}' یافت نشد.")

        if release_id == 0:
            with transaction.atomic():
                qs = Release.objects.filter(app=app, status='active')
                base_qs = BaseRelease.objects.filter(app=app)
                ch = str(channel).strip().lower() if channel else ''
                if ch in ('stable', 'beta'):
                    qs = qs.filter(channel=ch)
                    base_qs = base_qs.filter(channel=ch)
                    release_vcs = list(Release.objects.filter(app=app, channel=ch).values_list('version_code', flat=True))
                else:
                    release_vcs = list(Release.objects.filter(app=app).values_list('version_code', flat=True))

                qs.update(status='archived')
                base_qs.update(is_active=False)

                if ch != 'beta':
                    store_base = (
                        BaseRelease.objects.filter(app=app, channel='stable')
                        .exclude(build_number__in=release_vcs)
                        .order_by('-build_number', '-id')
                        .first()
                    )
                    if store_base:
                        store_base.is_active = True
                        store_base.save(update_fields=['is_active'])
            logger.info(f"Deactivated active native releases (channel={channel or 'all'}) for app '{app_id}'.")
            return True

        release = Release.objects.filter(id=release_id, app=app).first()
        if not release:
            raise ValueError(f"نسخه شماره #{release_id} یافت نشد.")

        with transaction.atomic():
            release.activate_and_rollback()
            base_rel_name = f"{release.version_name}+{release.version_code}"
            base_rel, _ = BaseRelease.objects.update_or_create(
                release_name=base_rel_name,
                defaults={
                    'app': app,
                    'build_number': release.version_code,
                    'version_string': release.version_name,
                    'channel': release.channel,
                    'is_active': True
                }
            )
            BaseRelease.objects.filter(app=app, channel=release.channel).exclude(id=base_rel.id).update(is_active=False)

        logger.info(f"Activated native release #{release_id} (Build {release.version_code}, {release.channel}) for app '{app_id}'.")
        return True

    @staticmethod
    def toggle_force_release(release_id: int) -> bool:
        release = Release.objects.filter(id=release_id).first()
        if not release:
            raise ValueError(f"نسخه شماره #{release_id} یافت نشد.")

        release.is_force = not release.is_force
        release.save(update_fields=['is_force', 'updated_at'])
        logger.info(f"Toggled force policy for release #{release_id} to {release.is_force}")
        return release.is_force

    @staticmethod
    def delete_release(release_id: int) -> bool:
        release = Release.objects.filter(id=release_id).first()
        if not release:
            raise ValueError(f"نسخه شماره #{release_id} یافت نشد.")

        app = release.app
        vc = release.version_code
        rel_channel = release.channel
        rel_ver = f"{release.version_name} (Build {vc})"
        app_id = app.app_id

        with transaction.atomic():
            # ۱. حذف فایل باینری از دیسک
            try:
                if release.file and os.path.exists(release.file.path):
                    file_dir = os.path.dirname(release.file.path)
                    os.remove(release.file.path)
                    if os.path.exists(file_dir) and not os.listdir(file_dir):
                        os.rmdir(file_dir)
            except Exception as e:
                logger.warning(f"Could not remove release file from disk: {e}")

            # ۲. حذف رکورد ریلیز از دیتابیس
            release.delete()

            # ۳. همگام‌سازی و پاکسازی BaseRelease متناظر در همین کانال
            base_rel = BaseRelease.objects.filter(app=app, build_number=vc).first()
            if base_rel:
                if not base_rel.patches.exists() and not Release.objects.filter(app=app, version_code=vc).exists():
                    base_rel.delete()
                else:
                    base_rel.is_active = False
                    base_rel.save(update_fields=['is_active'])

            # ۴. در صورت وجود نسخه قبلی در همین کانال، بالاترین نسخه پیشین را فعال کن
            prev_release = Release.objects.filter(app=app, channel=rel_channel).order_by('-version_code', '-id').first()
            if prev_release:
                prev_release.status = 'active'
                prev_release.save(update_fields=['status', 'updated_at'])
                BaseRelease.objects.filter(app=app, build_number=prev_release.version_code).update(is_active=True, channel=rel_channel)
                BaseRelease.objects.filter(app=app, channel=rel_channel).exclude(build_number=prev_release.version_code).update(is_active=False)
            else:
                if rel_channel == 'stable':
                    remaining_base = BaseRelease.objects.filter(app=app, channel='stable').order_by('-build_number').first()
                    if remaining_base:
                        remaining_base.is_active = True
                        remaining_base.save(update_fields=['is_active'])
                        BaseRelease.objects.filter(app=app, channel='stable').exclude(id=remaining_base.id).update(is_active=False)

        logger.info(f"Deleted native release #{release_id} ({rel_ver}, {rel_channel}) for app {app_id} and synchronized BaseRelease.")
        return True

    @staticmethod
    def resolve_release_download(rel_path: str) -> Optional[str]:
        """اعتبارسنجی مسیر فایل APK و ثبت افزایش شمارنده دانلود"""
        releases_root = os.path.abspath(str(getattr(settings, 'RELEASES_ROOT', settings.BASE_DIR / 'releases')))
        full_path = os.path.abspath(os.path.normpath(os.path.join(releases_root, rel_path)))

        try:
            is_inside = os.path.commonpath([releases_root, full_path]) == releases_root
        except ValueError:
            is_inside = False

        if not is_inside or not os.path.isfile(full_path):
            return None

        try:
            parts = rel_path.strip('/').split('/')
            if len(parts) >= 2:
                Release.objects.filter(app__app_id=parts[0], version_code=int(parts[1])).update(download_count=F('download_count') + 1)
        except Exception:
            pass

        return full_path
