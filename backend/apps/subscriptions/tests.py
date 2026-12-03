from datetime import timedelta
from unittest.mock import MagicMock, patch
from django.test import override_settings
from django.utils import timezone
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status

from apps.subscriptions.models import SubscriptionPlan, UserSubscription, PurchaseVerificationLog
from apps.subscriptions.utils import has_active_subscription, invalidate_user_subscription_cache

User = get_user_model()


@override_settings(BAZAAR_SANDBOX=True, BAZAAR_CLIENT_ID='')
class SubscriptionSystemTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            phone='09123456789',
            password='testpassword123'
        )
        self.user2 = User.objects.create_user(
            phone='09987654321',
            password='testpassword123'
        )

        # ایجاد پلن‌های تستی
        self.plan_1m = SubscriptionPlan.objects.create(
            plugin_identifier='quran',
            sku='sub_vip_1m',
            title='اشتراک ۱ ماهه قرآن',
            duration_days=30,
            price=390000,
            is_active=True
        )
        self.plan_3m = SubscriptionPlan.objects.create(
            plugin_identifier='quran',
            sku='sub_vip_3m',
            title='اشتراک ۳ ماهه قرآن',
            duration_days=90,
            price=890000,
            is_active=True
        )

        invalidate_user_subscription_cache(self.user.id)
        invalidate_user_subscription_cache(self.user2.id)

    def test_get_subscription_plans(self):
        """تست اندپوینت دریافت لیست پلن‌ها"""
        url = '/api/subscriptions/plans/?plugin=quran'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]['sku'], 'sub_vip_1m')
        self.assertEqual(data[0]['price_toman'], 39000)

    def test_verify_purchase_success(self):
        """تست خرید موفق اشتراک با توکن تستی"""
        self.client.force_authenticate(user=self.user)
        url = '/api/subscriptions/verify/'
        payload = {
            'sku': 'sub_vip_1m',
            'purchase_token': 'mock_token_abc_123',
            'marketplace': 'cafebazaar',
        }
        response = self.client.post(url, data=payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertTrue(data['subscription']['has_active_subscription'])
        self.assertEqual(data['subscription']['remaining_days'], 30)

        # بررسی در دیتابیس
        self.assertTrue(has_active_subscription(self.user, 'quran'))
        self.assertFalse(has_active_subscription(self.user2, 'quran'))
        self.assertTrue(PurchaseVerificationLog.objects.filter(purchase_token='mock_token_abc_123', is_verified=True).exists())

    def test_replay_attack_prevention(self):
        """تست جلوگیری قطعی از سوءاستفاده از توکن تکراری"""
        self.client.force_authenticate(user=self.user)
        url = '/api/subscriptions/verify/'
        payload = {
            'sku': 'sub_vip_1m',
            'purchase_token': 'mock_token_single_use_999',
        }
        # بار اول موفق
        res1 = self.client.post(url, data=payload, format='json')
        self.assertEqual(res1.status_code, status.HTTP_200_OK)

        # بار دوم با همان توکن توسط کاربر دیگر
        self.client.force_authenticate(user=self.user2)
        res2 = self.client.post(url, data=payload, format='json')
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('purchase_token', str(res2.json()))

    def test_subscription_renewal_extends_duration(self):
        """تست تمدید هوشمند: افزودن روزهای جدید به انتهای اعتبار قبلی"""
        self.client.force_authenticate(user=self.user)
        url = '/api/subscriptions/verify/'

        # خرید پلن ۱ ماهه (۳۰ روز)
        self.client.post(url, data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_token_step_1'}, format='json')

        # خرید پلن ۳ ماهه بلافاصله پس از آن (۹۰ روز دیگر)
        res = self.client.post(url, data={'sku': 'sub_vip_3m', 'purchase_token': 'mock_token_step_2'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()

        # مجموع اعتبار باید حدود ۱۲۰ روز باشد
        self.assertGreaterEqual(data['subscription']['remaining_days'], 119)

    def test_verify_quarterly_plan_grants_90_days_in_sandbox(self):
        """تست اعطای دقیق ۹۰ روز برای پلن ۳ ماهه در حالت شبیه‌سازی"""
        self.client.force_authenticate(user=self.user)
        res = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_3m', 'purchase_token': 'mock_token_quarterly_90'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.json()['subscription']['remaining_days'], 90)

    def test_user_subscription_status_endpoint(self):
        """تست استعلام وضعیت اشتراک کاربر جاری"""
        self.client.force_authenticate(user=self.user)
        url = '/api/subscriptions/my-status/?plugin=quran'

        # قبل از خرید: فاقد اشتراک
        res_before = self.client.get(url)
        self.assertEqual(res_before.status_code, status.HTTP_200_OK)
        self.assertFalse(res_before.json()['has_active_subscription'])

        # بعد از خرید
        self.client.post('/api/subscriptions/verify/', data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_token_status_test'}, format='json')
        res_after = self.client.get(url)
        self.assertEqual(res_after.status_code, status.HTTP_200_OK)
        self.assertTrue(res_after.json()['has_active_subscription'])
        self.assertEqual(res_after.json()['plan_title'], 'اشتراک ۱ ماهه قرآن')


    def test_expired_subscription_is_not_valid(self):
        """تست وضعیت اشتراک منقضی شده: پایان مهلت اشتراک"""
        self.client.force_authenticate(user=self.user)
        UserSubscription.objects.create(
            user=self.user,
            plugin_identifier='quran',
            plan=self.plan_1m,
            status='active',
            starts_at=timezone.now() - timedelta(days=31),
            expires_at=timezone.now() - timedelta(minutes=1),
            source='cafebazaar'
        )
        invalidate_user_subscription_cache(self.user.id, 'quran')
        
        self.assertFalse(has_active_subscription(self.user, 'quran'))
        
        url = '/api/subscriptions/my-status/?plugin=quran'
        res = self.client.get(url)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(res.json()['has_active_subscription'])
        self.assertEqual(res.json()['remaining_days'], 0)

    def test_staff_user_has_automatic_access(self):
        """تست دسترسی خودکار مدیران و کارمندان به تمام امکانات ویژه بدون نیاز به خرید"""
        self.user.is_staff = True
        self.user.save()
        self.assertTrue(has_active_subscription(self.user, 'quran'))
        self.assertTrue(has_active_subscription(self.user, 'golshan_raz'))

    def test_plugin_isolation(self):
        """تست ایزوله‌سازی افزونه‌ها: اشتراک قرآن نباید دسترسی پلاگین دیگر را باز کند"""
        self.client.force_authenticate(user=self.user)
        self.client.post('/api/subscriptions/verify/', data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_token_iso'}, format='json')
        
        self.assertTrue(has_active_subscription(self.user, 'quran'))
        self.assertFalse(has_active_subscription(self.user, 'golshan_raz'))

    def test_unauthenticated_user_cannot_verify(self):
        """تست رد درخواست تایید خرید برای کاربران مهمان"""
        url = '/api/subscriptions/verify/'
        res = self.client.post(url, data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_guest'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_invalid_sku_rejected(self):
        """تست رد درخواست خرید برای SKUهای تعریف‌نشده در سیستم"""
        self.client.force_authenticate(user=self.user)
        url = '/api/subscriptions/verify/'
        res = self.client.post(url, data={'sku': 'non_existent_sku', 'purchase_token': 'mock_tok_inv'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('sku', str(res.json()))

    def test_all_plugin_subscription_grants_access_to_all(self):
        """تست اشتراک جامع: باز شدن دسترسی تمام پلاگین‌ها با یک خرید مشترک"""
        plan_all = SubscriptionPlan.objects.create(
            plugin_identifier='all',
            sku='sub_vip_all_1m',
            title='اشتراک طلایی تمام افزونه‌ها',
            duration_days=30,
            price=990000,
            is_active=True
        )
        self.client.force_authenticate(user=self.user)
        res = self.client.post('/api/subscriptions/verify/', data={'sku': 'sub_vip_all_1m', 'purchase_token': 'mock_tok_all'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        
        self.assertTrue(has_active_subscription(self.user, 'quran'))
        self.assertTrue(has_active_subscription(self.user, 'golshan_raz'))
        self.assertTrue(has_active_subscription(self.user, 'hafez'))

    @override_settings(
        MYKET_SANDBOX=False,
        MYKET_ACCESS_TOKEN='test_myket_access_token',
        MYKET_PACKAGE_NAME='com.qurantafakor.app',
    )
    @patch('apps.subscriptions.services.MyketVerificationService.get_session')
    def test_myket_verify_purchase_success(self, mock_get_session):
        """تست وریفای موفق خرید مایکت با ارسال X-Access-Token و ثبت source=myket"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"purchaseState": 0}'
        mock_response.json.return_value = {
            'kind': 'androidpublisher#productPurchase',
            'purchaseTime': 1710000000000,
            'developerPayload': 'tafakor_sub_vip_1m',
            'purchaseState': 0,
            'consumptionState': 0,
        }
        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_get_session.return_value = mock_session

        self.client.force_authenticate(user=self.user)
        res = self.client.post(
            '/api/subscriptions/verify/',
            data={
                'sku': 'sub_vip_1m',
                'purchase_token': 'myket_real_token_001',
                'marketplace': 'myket',
                'package_name': 'com.qurantafakor.app',
            },
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['subscription']['remaining_days'], 30)

        mock_session.get.assert_called_once_with(
            'https://developer.myket.ir/api/applications/com.qurantafakor.app/purchases/products/sub_vip_1m/tokens/myket_real_token_001',
            headers={
                'X-Access-Token': 'test_myket_access_token',
                'Accept': 'application/json',
            },
            timeout=10,
        )

        sub = UserSubscription.objects.get(user=self.user, plugin_identifier='quran')
        self.assertEqual(sub.source, 'myket')
        log = PurchaseVerificationLog.objects.get(purchase_token='myket_real_token_001')
        self.assertEqual(log.marketplace, 'myket')
        self.assertTrue(log.is_verified)

    @override_settings(
        MYKET_SANDBOX=False,
        MYKET_ACCESS_TOKEN='test_myket_access_token',
    )
    @patch('apps.subscriptions.services.MyketVerificationService.get_session')
    def test_myket_canceled_purchase_state_rejected(self, mock_get_session):
        """تست رد خرید لغوشده در مایکت (purchaseState != 0)"""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = '{"purchaseState": 1}'
        mock_response.json.return_value = {'purchaseState': 1}
        mock_session = MagicMock()
        mock_session.get.return_value = mock_response
        mock_get_session.return_value = mock_session

        self.client.force_authenticate(user=self.user)
        res = self.client.post(
            '/api/subscriptions/verify/',
            data={
                'sku': 'sub_vip_1m',
                'purchase_token': 'myket_canceled_tok_001',
                'marketplace': 'myket',
            },
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(has_active_subscription(self.user, 'quran'))

    @override_settings(MYKET_SANDBOX=True)
    def test_myket_same_token_retry_is_idempotent_and_renewal_extends(self):
        """تست جلوگیری از تمدید تکراری یک توکن مایکت و تمدید با توکن جدید"""
        self.client.force_authenticate(user=self.user)
        url = '/api/subscriptions/verify/'

        res1 = self.client.post(
            url,
            data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_myket_tok_1', 'marketplace': 'myket'},
            format='json',
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        first_expiry = res1.json()['subscription']['expires_at']

        # ارسال مجدد همان توکن توسط همان کاربر نباید ۳۰ روز اضافه کند
        res_retry = self.client.post(
            url,
            data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_myket_tok_1', 'marketplace': 'myket'},
            format='json',
        )
        self.assertEqual(res_retry.status_code, status.HTTP_200_OK)
        self.assertEqual(res_retry.json()['subscription']['expires_at'], first_expiry)

        # خرید بعدی با توکن جدید باید ۹۰ روز به انتهای اشتراک فعلی اضافه کند
        res2 = self.client.post(
            url,
            data={'sku': 'sub_vip_3m', 'purchase_token': 'mock_myket_tok_2', 'marketplace': 'myket'},
            format='json',
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(res2.json()['subscription']['remaining_days'], 119)

    @override_settings(MYKET_SANDBOX=True)
    def test_myket_replay_attack_and_unsupported_marketplace_rejected(self):
        """تست جلوگیری از سوءاستفاده توکن مایکت توسط کاربر دیگر و رد فروشگاه نامعتبر"""
        self.client.force_authenticate(user=self.user)
        res1 = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_myket_replay', 'marketplace': 'myket'},
            format='json',
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)

        self.client.force_authenticate(user=self.user2)
        res2 = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_myket_replay', 'marketplace': 'myket'},
            format='json',
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)

        res_bad_store = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'mock_bad_store', 'marketplace': 'unknown'},
            format='json',
        )
        self.assertEqual(res_bad_store.status_code, status.HTTP_400_BAD_REQUEST)

    @patch('apps.subscriptions.services.BazaarVerificationService.verify_subscription')
    def test_bazaar_sequential_plans_stack_days(self, mock_verify):
        """تست خرید پشت‌سرهم کافه‌بازار: خرید ۱ ماهه پس از ۳ ماهه نباید اعتبار را به ۳۰ روز کاهش دهد"""
        now_ms = int(timezone.now().timestamp() * 1000)
        day_ms = 86400 * 1000

        mock_verify.return_value = (
            True,
            {
                'kind': 'androidpublisher#subscriptionPurchase',
                'initiationTimestampMsec': now_ms,
                'validUntilTimestampMsec': now_ms + 90 * day_ms,
                'autoRenewing': True,
            },
            None,
        )
        self.client.force_authenticate(user=self.user)
        res1 = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_3m', 'purchase_token': 'baz_tok_3m_1'},
            format='json',
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(res1.json()['subscription']['remaining_days'], 89)

        # کاربر بلافاصله پلن ۱ ماهه می‌خرد؛ بازار فقط ۳۰ روز بازه جدید برمی‌گرداند ولی مجموع باید حدود ۱۲۰ روز شود
        mock_verify.return_value = (
            True,
            {
                'kind': 'androidpublisher#subscriptionPurchase',
                'initiationTimestampMsec': now_ms,
                'validUntilTimestampMsec': now_ms + 30 * day_ms,
                'autoRenewing': True,
            },
            None,
        )
        res2 = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'baz_tok_1m_2'},
            format='json',
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(res2.json()['subscription']['remaining_days'], 119)

    @patch('apps.subscriptions.services.BazaarVerificationService.verify_subscription')
    def test_bazaar_same_token_renewal_and_cross_user_guard(self, mock_verify):
        """تست تمدید روی همان توکن بازار + جلوگیری از کپی رایگان توسط کاربر دیگر ولی پذیرش پرداخت جدید"""
        now_ms = int(timezone.now().timestamp() * 1000)
        day_ms = 86400 * 1000
        first_valid = now_ms + 30 * day_ms
        renewed_valid = now_ms + 60 * day_ms

        mock_verify.return_value = (
            True,
            {
                'kind': 'androidpublisher#subscriptionPurchase',
                'initiationTimestampMsec': now_ms,
                'validUntilTimestampMsec': first_valid,
                'autoRenewing': True,
                'linkedSubscriptionToken': 'shared_baz_tok',
            },
            None,
        )
        self.client.force_authenticate(user=self.user)
        res1 = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'shared_baz_tok'},
            format='json',
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        exp1 = res1.json()['subscription']['expires_at']

        # تکرار بدون تغییر validUntil توسط همان کاربر: بدون اضافه کردن روز تکراری
        res_same_retry = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'shared_baz_tok'},
            format='json',
        )
        self.assertEqual(res_same_retry.status_code, status.HTTP_200_OK)
        self.assertEqual(res_same_retry.json()['subscription']['expires_at'], exp1)

        # کاربر دوم با همان توکن و بدون پرداخت جدید باید مسدود شود
        self.client.force_authenticate(user=self.user2)
        res_theft = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'shared_baz_tok'},
            format='json',
        )
        self.assertEqual(res_theft.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(has_active_subscription(self.user2, 'quran'))

        # اگر کاربر دوم واقعاً پرداخت جدید انجام دهد و بازار validUntil را ۳۰ روز جلوتر ببرد، فقط همان ۳۰ روز جدید ثبت می‌شود
        mock_verify.return_value = (
            True,
            {
                'kind': 'androidpublisher#subscriptionPurchase',
                'initiationTimestampMsec': now_ms,
                'validUntilTimestampMsec': renewed_valid,
                'autoRenewing': True,
                'linkedSubscriptionToken': 'shared_baz_tok',
            },
            None,
        )
        res_real_renew = self.client.post(
            '/api/subscriptions/verify/',
            data={'sku': 'sub_vip_1m', 'purchase_token': 'shared_baz_tok'},
            format='json',
        )
        self.assertEqual(res_real_renew.status_code, status.HTTP_200_OK)
        self.assertEqual(res_real_renew.json()['subscription']['remaining_days'], 30)
