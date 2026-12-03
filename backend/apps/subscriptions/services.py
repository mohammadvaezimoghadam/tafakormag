import logging
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import SubscriptionPlan, UserSubscription, PurchaseVerificationLog
from .signals import subscription_activated
from .utils import invalidate_user_subscription_cache

logger = logging.getLogger(__name__)

SUPPORTED_MARKETPLACES = {'cafebazaar', 'myket'}


def _build_retry_session() -> requests.Session:
    """تولید نشست HTTP دارای Connection Pool و ریترای خودکار برای وب‌سرویس مارکت‌ها"""
    session = requests.Session()
    retries = Retry(total=2, backoff_factor=0.3, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=retries)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class BazaarVerificationService:
    """
    سرویس اعتبارسنجی توکن‌های خرید و اشتراک با سرور توسعه‌دهندگان کافه‌بازار.
    مجهز به Connection Pooling و مدیریت هوشمند نشست (Session).
    """
    AUTH_URL = "https://pardakht.cafebazaar.ir/devapi/v2/auth/token/"
    BASE_API_URL = "https://pardakht.cafebazaar.ir/devapi/v2/api"

    _session = None
    _cached_access_token = None
    _token_expiry = None

    @classmethod
    def get_session(cls) -> requests.Session:
        """تولید یا بازاستفاده از نشست HTTP دارای Connection Pool"""
        if cls._session is None:
            cls._session = _build_retry_session()
        return cls._session

    @classmethod
    def get_client_credentials(cls) -> tuple[str, str, str, str]:
        """دریافت تنظیمات کافه‌بازار از settings"""
        client_id = getattr(settings, 'BAZAAR_CLIENT_ID', '').strip()
        client_secret = getattr(settings, 'BAZAAR_CLIENT_SECRET', '').strip()
        refresh_token = getattr(settings, 'BAZAAR_REFRESH_TOKEN', '').strip()
        package_name = getattr(settings, 'BAZAAR_PACKAGE_NAME', 'com.qurantafakor.app').strip()
        return client_id, client_secret, refresh_token, package_name

    @classmethod
    def get_access_token(cls) -> str | None:
        """
        دریافت توکن دسترسی معتبر از بازار با مکانیزم رفرش‌توکن و کش حافظه‌ای
        """
        now = timezone.now()
        if cls._cached_access_token and cls._token_expiry and now < cls._token_expiry:
            return cls._cached_access_token

        client_id, client_secret, refresh_token, _ = cls.get_client_credentials()
        if not (client_id and client_secret and refresh_token):
            return None

        session = cls.get_session()
        payload = {
            'grant_type': 'refresh_token',
            'client_id': client_id,
            'client_secret': client_secret,
            'refresh_token': refresh_token,
        }

        try:
            response = session.post(cls.AUTH_URL, data=payload, timeout=5)
            if response.status_code == 200:
                data = response.json()
                token = data.get('access_token')
                expires_in = data.get('expires_in', 3600)
                cls._cached_access_token = token
                cls._token_expiry = now + timedelta(seconds=max(60, expires_in - 120))
                return token
            logger.error(f"Failed to refresh Bazaar access token: status={response.status_code}, body={response.text}")
        except Exception as e:
            logger.exception(f"Exception refreshing Bazaar access token: {e}")

        return None

    @classmethod
    def verify_subscription(
        cls,
        package_name: str,
        sku: str,
        purchase_token: str
    ) -> tuple[bool, dict, str | None]:
        """
        اعتبارسنجی رسمی وضعیت اشتراک در کافه‌بازار.
        خروجی: (is_valid, raw_payload, error_message)
        """
        # حالت توسعه و تست (Sandbox / Mock Token)
        is_mock_token = purchase_token.startswith(('mock_', 'test_', 'demo_', 'dev_'))
        is_sandbox = getattr(settings, 'BAZAAR_SANDBOX', True)

        if is_sandbox and (is_mock_token or not getattr(settings, 'BAZAAR_CLIENT_ID', None)):
            logger.info(f"Simulating Bazaar subscription verification for SKU={sku}, Token={purchase_token[:15]}...")
            mock_payload = {
                "kind": "androidpublisher#subscriptionPurchase",
                "initiationTimestampMsec": int(timezone.now().timestamp() * 1000),
                "autoRenewing": True,
                "mock": True
            }
            return True, mock_payload, None

        access_token = cls.get_access_token()
        if not access_token:
            return False, {}, "اطلاعات وب‌سرویس توسعه‌دهنده کافه‌بازار روی سرور پیکربندی نشده است."

        session = cls.get_session()
        endpoint = f"{cls.BASE_API_URL}/applications/{package_name}/subscriptions/{sku}/purchases/{purchase_token}/"
        params = {'access_token': access_token}
        headers = {
            'Authorization': f"Bearer {access_token}",
            'Accept': 'application/json',
        }

        try:
            response = session.get(endpoint, params=params, headers=headers, timeout=10)
            try:
                data = response.json() if response.text else {}
            except Exception:
                data = {'raw': response.text}

            if response.status_code == 200:
                # اشتراک معتبر است
                return True, data, None

            err_msg = data.get('error_description') or data.get('error') or f"خطای استعلام از بازار ({response.status_code})"
            logger.warning(f"Bazaar verification rejected: status={response.status_code}, data={data}")
            return False, data, str(err_msg)

        except requests.Timeout:
            logger.error("Bazaar verification timed out after 6 seconds.")
            return False, {}, "پاسخی از وب‌سرویس کافه‌بازار دریافت نشد (مهلت زمانی به پایان رسید)."
        except Exception as e:
            logger.exception(f"Unexpected exception during Bazaar verification: {e}")
            return False, {}, f"خطای شبکه در ارتباط با کافه‌بازار: {str(e)}"


class MyketVerificationService:
    """
    سرویس اعتبارسنجی توکن‌های خرید درون‌برنامه‌ای با سرور توسعه‌دهندگان مایکت.
    محصولات مایکت از نوع مصرف‌شدنی (Consumable) هستند و پس از تایید، تاریخ انقضا توسط بک‌اند محاسبه می‌شود.
    """
    BASE_API_URL = "https://developer.myket.ir/api"

    _session = None

    @classmethod
    def get_session(cls) -> requests.Session:
        """تولید یا بازاستفاده از نشست HTTP دارای Connection Pool"""
        if cls._session is None:
            cls._session = _build_retry_session()
        return cls._session

    @classmethod
    def verify_purchase(
        cls,
        package_name: str,
        sku: str,
        purchase_token: str,
    ) -> tuple[bool, dict, str | None]:
        """
        اعتبارسنجی رسمی خرید محصول مصرف‌شدنی در وب‌سرویس مایکت.
        خروجی: (is_valid, raw_payload, error_message)
        """
        is_mock_token = purchase_token.startswith(('mock_', 'test_', 'demo_', 'dev_'))
        is_sandbox = getattr(settings, 'MYKET_SANDBOX', True)
        access_token = getattr(settings, 'MYKET_ACCESS_TOKEN', '').strip()

        if is_sandbox and (is_mock_token or not access_token):
            logger.info(f"Simulating Myket purchase verification for SKU={sku}, Token={purchase_token[:15]}...")
            mock_payload = {
                "kind": "androidpublisher#productPurchase",
                "purchaseTime": int(timezone.now().timestamp() * 1000),
                "developerPayload": "",
                "purchaseState": 0,
                "consumptionState": 0,
                "mock": True,
            }
            return True, mock_payload, None

        if not access_token:
            return False, {}, "توکن دسترسی وب‌سرویس توسعه‌دهنده مایکت روی سرور پیکربندی نشده است."

        endpoint = (
            f"{cls.BASE_API_URL}/applications/{package_name}"
            f"/purchases/products/{sku}/tokens/{purchase_token}"
        )
        headers = {
            'X-Access-Token': access_token,
            'Accept': 'application/json',
        }

        try:
            response = cls.get_session().get(endpoint, headers=headers, timeout=10)
            try:
                data = response.json() if response.text else {}
            except Exception:
                data = {'raw': response.text}

            if response.status_code == 200:
                if data.get('purchaseState') == 0:
                    return True, data, None
                logger.warning(f"Myket verification returned non-purchased state: {data}")
                return False, data, "وضعیت خرید در مایکت نامعتبر یا لغو شده است."

            err_msg = (
                data.get('message')
                or data.get('error_description')
                or data.get('error')
                or f"خطای استعلام از مایکت ({response.status_code})"
            )
            logger.warning(f"Myket verification rejected: status={response.status_code}, data={data}")
            return False, data, str(err_msg)

        except requests.Timeout:
            logger.error("Myket verification timed out after 10 seconds.")
            return False, {}, "پاسخی از وب‌سرویس مایکت دریافت نشد (مهلت زمانی به پایان رسید)."
        except Exception as e:
            logger.exception(f"Unexpected exception during Myket verification: {e}")
            return False, {}, f"خطای شبکه در ارتباط با مایکت: {str(e)}"


class SubscriptionService:
    """
    سرویس جامع مدیریت مالی، تمدید اشتراک و جلوگیری از تقلب
    """

    @classmethod
    def verify_and_activate(
        cls,
        user,
        sku: str,
        purchase_token: str,
        marketplace: str = 'cafebazaar',
        package_name: str = None
    ) -> tuple[UserSubscription, PurchaseVerificationLog]:
        """
        اعتبارسنجی اتمیک و ضد Replay Attack برای فعال‌سازی یا تمدید اشتراک کاربر
        """
        if not user or not user.is_authenticated:
            raise ValidationError({'user': 'کاربر باید لاگین کرده باشد.'})

        sku = (sku or '').strip()
        purchase_token = (purchase_token or '').strip()
        marketplace = (marketplace or 'cafebazaar').strip().lower()

        if not sku or not purchase_token:
            raise ValidationError({'detail': 'ارسال شناسه محصول (SKU) و توکن خرید الزامی است.'})

        if marketplace not in SUPPORTED_MARKETPLACES:
            raise ValidationError({'marketplace': f"فروشگاه '{marketplace}' پشتیبانی نمی‌شود."})

        # یافتن پلن مورد ادعا
        try:
            plan = SubscriptionPlan.objects.get(sku=sku, is_active=True)
        except SubscriptionPlan.DoesNotExist:
            raise ValidationError({'sku': f"طرح اشتراکی معتبر با شناسه '{sku}' یافت نشد."})

        default_pkg_setting = 'MYKET_PACKAGE_NAME' if marketplace == 'myket' else 'BAZAAR_PACKAGE_NAME'
        effective_package = (package_name or '').strip() or getattr(settings, default_pkg_setting, 'com.qurantafakor.app')

        # ۱. بررسی امنیتی اولیه روی لاگ قبلی (Replay Attack و تفاوت فروشگاه/پلن)
        existing_log = PurchaseVerificationLog.objects.filter(
            purchase_token=purchase_token
        ).first()
        was_verified = bool(existing_log and existing_log.is_verified)
        prev_payload = (existing_log.bazaar_payload or {}) if existing_log else {}
        prev_valid_ms = prev_payload.get('validUntilTimestampMsec')

        if was_verified:
            if existing_log.sku != sku:
                raise ValidationError({
                    'purchase_token': 'این توکن خرید قبلاً برای پلن دیگری ثبت شده است.'
                })
            if marketplace == 'myket':
                if existing_log.user_id != user.id:
                    raise ValidationError({
                        'purchase_token': 'این توکن خرید قبلاً توسط کاربر دیگری در سامانه ثبت و استفاده شده است.'
                    })
                existing_sub = UserSubscription.objects.filter(
                    user=user,
                    plugin_identifier=plan.plugin_identifier,
                ).order_by('-expires_at').first()
                if existing_sub:
                    return existing_sub, existing_log

        # ۲. استعلام زنده و رسمی از وب‌سرویس فروشگاه مربوطه (کافه‌بازار یا مایکت)
        if marketplace == 'myket':
            is_valid, payload, error_msg = MyketVerificationService.verify_purchase(
                package_name=effective_package,
                sku=sku,
                purchase_token=purchase_token,
            )
            default_verify_error = 'تایید خرید در وب‌سرویس مایکت ناموفق بود.'
        else:
            is_valid, payload, error_msg = BazaarVerificationService.verify_subscription(
                package_name=effective_package,
                sku=sku,
                purchase_token=purchase_token
            )
            default_verify_error = 'تایید خرید در وب‌سرویس کافه‌بازار ناموفق بود.'

        new_valid_ms = payload.get('validUntilTimestampMsec')
        is_cross_user_verified = bool(was_verified and existing_log.user_id != user.id)
        is_real_bazaar_renewal_or_upgrade = bool(
            is_valid
            and marketplace == 'cafebazaar'
            and not payload.get('mock')
            and (
                prev_payload.get('mock')
                or (
                    isinstance(new_valid_ms, (int, float))
                    and isinstance(prev_valid_ms, (int, float))
                    and new_valid_ms > prev_valid_ms
                )
            )
        )

        # جلوگیری از انتقال/سوءاستفاده توکن کاربر دیگر در صورتی که پرداخت جدید واقعی در کافه‌بازار رخ نداده باشد
        if is_cross_user_verified and not is_real_bazaar_renewal_or_upgrade:
            raise ValidationError({
                'purchase_token': 'این توکن خرید قبلاً توسط کاربر دیگری در سامانه ثبت و استفاده شده است.'
            })

        # ۳. ثبت یا به‌روزرسانی گزارش شفاف در لاگ‌های وریفای (امکان تلاش مجدد در صورت خطای موقت قبلی)
        verification_log, _ = PurchaseVerificationLog.objects.update_or_create(
            purchase_token=purchase_token,
            defaults={
                'user': user,
                'plan': plan,
                'sku': sku,
                'marketplace': marketplace,
                'is_verified': is_valid,
                'bazaar_payload': payload,
                'verification_error': error_msg or '',
            }
        )

        if not is_valid:
            raise ValidationError({
                'detail': error_msg or default_verify_error
            })

        with transaction.atomic():
            # ۴. قفل ردیف و تمدید هوشمند مدت زمان اشتراک کاربر
            now = timezone.now()
            current_active_sub = UserSubscription.objects.select_for_update().filter(
                user=user,
                plugin_identifier=plan.plugin_identifier,
                status='active',
                expires_at__gt=now
            ).order_by('-expires_at').first()

            is_renewal = bool(current_active_sub)

            # محاسبه تاریخ انقضا با اولویت پاسخ رسمی کافه‌بازار (برای پشتیبانی از تست‌های ۵ دقیقه‌ای بازار)
            bazaar_msec = payload.get('validUntilTimestampMsec')
            bazaar_expiry = None
            if not payload.get('mock') and bazaar_msec and isinstance(bazaar_msec, (int, float)) and bazaar_msec > 0:
                from datetime import datetime, timezone as py_tz
                bazaar_expiry = datetime.fromtimestamp(bazaar_msec / 1000, tz=py_tz.utc)

            same_token_extended = bool(
                was_verified
                and not payload.get('mock')
                and not prev_payload.get('mock')
                and isinstance(new_valid_ms, (int, float))
                and isinstance(prev_valid_ms, (int, float))
                and new_valid_ms > prev_valid_ms
            )
            same_token_unchanged = bool(
                was_verified
                and not is_cross_user_verified
                and marketplace == 'cafebazaar'
                and not payload.get('mock')
                and not prev_payload.get('mock')
                and isinstance(new_valid_ms, (int, float))
                and isinstance(prev_valid_ms, (int, float))
                and new_valid_ms <= prev_valid_ms
            )

            if current_active_sub:
                if same_token_unchanged and bazaar_expiry:
                    # بازیابی یا تکرار همان توکن بدون پرداخت جدید: عدم افزودن روز تکراری و عدم کاهش اعتبار
                    new_expiry = max(current_active_sub.expires_at, bazaar_expiry)
                elif same_token_extended:
                    # تمدید مجدد همان توکن در کافه‌بازار: افزودن دقیق اختلاف زمانی پرداخت جدید
                    added_delta = timedelta(milliseconds=(new_valid_ms - prev_valid_ms))
                    new_expiry = max(now, current_active_sub.expires_at) + added_delta
                elif bazaar_expiry:
                    # خرید جدید متوالی با پلن/توکن جدید در کافه‌بازار: جمع شدن دوره خرید جدید به انتهای اشتراک فعلی
                    init_ms = payload.get('initiationTimestampMsec')
                    if isinstance(init_ms, (int, float)) and bazaar_msec > init_ms:
                        bazaar_span = timedelta(milliseconds=(bazaar_msec - init_ms))
                    else:
                        bazaar_span = max(timedelta(0), bazaar_expiry - now)
                    new_expiry = max(now, current_active_sub.expires_at) + bazaar_span
                else:
                    base_time = max(now, current_active_sub.expires_at)
                    new_expiry = base_time + timedelta(days=plan.duration_days)

                current_active_sub.expires_at = new_expiry
                current_active_sub.plan = plan
                current_active_sub.source = marketplace
                current_active_sub.status = 'active' if new_expiry > now else 'expired'
                current_active_sub.save(update_fields=['expires_at', 'plan', 'source', 'status', 'updated_at'])
                user_sub = current_active_sub
            else:
                if is_cross_user_verified and same_token_extended:
                    # تغییر حساب کاربری و پرداخت واقعی جدید روی همان توکن: فقط مدت پرداخت جدید اعطا می‌شود
                    new_expiry = now + timedelta(milliseconds=(new_valid_ms - prev_valid_ms))
                elif bazaar_expiry:
                    new_expiry = bazaar_expiry
                else:
                    new_expiry = now + timedelta(days=plan.duration_days)

                sub_status = 'active' if new_expiry > now else 'expired'
                user_sub = UserSubscription.objects.create(
                    user=user,
                    plugin_identifier=plan.plugin_identifier,
                    plan=plan,
                    status=sub_status,
                    starts_at=now,
                    expires_at=new_expiry,
                    source=marketplace
                )

            # ۵. باطل‌سازی آنی کش دسترسی کاربر در رم
            invalidate_user_subscription_cache(user.id, plan.plugin_identifier)

            # ۶. شلیک سیگنال برای پیامدها (ارسال پیامک، بات و رویدادها)
            try:
                subscription_activated.send(
                    sender=UserSubscription,
                    user=user,
                    user_subscription=user_sub,
                    plugin_identifier=plan.plugin_identifier,
                    plan=plan,
                    is_renewal=is_renewal
                )
            except Exception as e:
                logger.error(f"Error firing subscription_activated signal: {e}")

            return user_sub, verification_log

