from django.conf import settings
from django.db import models
from django.utils import timezone

DEFAULT_VIP_ONLY_AI_ACTIONS = ['tone', 'polish_post', 'enrich_with_quran']


class AIProviderConfig(models.Model):
    """
    Dynamic AI provider, API key, and model registry managed directly from Django Admin
    so admins can add/switch providers and models without editing .env files.
    """
    PURPOSE_LLM = 'llm'
    PURPOSE_EMBEDDING = 'embedding'
    PURPOSE_BOTH = 'both'
    PURPOSE_CHOICES = [
        (PURPOSE_LLM, 'مدل متنی / ویراستاری (LLM)'),
        (PURPOSE_EMBEDDING, 'مدل برداری / جستجوی معنایی (Embedding)'),
        (PURPOSE_BOTH, 'هر دو کاربرد (LLM + Embedding)'),
    ]

    name = models.CharField(
        max_length=120,
        verbose_name='نام نمایشی پروایدر',
        help_text='مثلاً: OpenRouter Free یا AvalAI GPT-4o-mini',
    )
    purpose = models.CharField(
        max_length=20,
        choices=PURPOSE_CHOICES,
        default=PURPOSE_LLM,
        db_index=True,
        verbose_name='کاربرد',
    )
    base_url = models.URLField(
        max_length=300,
        default='https://openrouter.ai/api/v1',
        verbose_name='آدرس پایه API (Base URL)',
        help_text='آدرس OpenAI-compatible مثل https://openrouter.ai/api/v1 یا https://api.avalai.ir/v1',
    )
    api_key = models.CharField(
        max_length=500,
        verbose_name='کلید API (API Key)',
    )
    model_name = models.CharField(
        max_length=200,
        verbose_name='نام مدل اصلی',
        help_text='مثلاً: google/gemma-4-31b-it:free یا openai/text-embedding-3-small',
    )
    fallback_models = models.JSONField(
        default=list,
        blank=True,
        verbose_name='مدل‌های جایگزین (Fallback)',
        help_text='اختیاری - مثال: ["nvidia/nemotron-3.5-lightning:free"]',
    )
    priority = models.PositiveIntegerField(
        default=10,
        db_index=True,
        verbose_name='اولویت (عدد کمتر = اولویت بالاتر)',
    )
    timeout_seconds = models.PositiveIntegerField(
        default=25,
        verbose_name='تایم‌اوت درخواست (ثانیه)',
    )
    is_default = models.BooleanField(
        default=False,
        db_index=True,
        verbose_name='پروایدر پیش‌فرض',
    )
    is_active = models.BooleanField(
        default=True,
        db_index=True,
        verbose_name='فعال',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    CACHE_KEY_PREFIX = 'ai_provider_configs'

    class Meta:
        db_table = 'tafakor_ai_providers'
        verbose_name = 'پروایدر و مدل هوش مصنوعی'
        verbose_name_plural = 'پروایدرها و مدل‌های هوش مصنوعی'
        ordering = ['-is_default', 'priority', 'id']
        indexes = [
            models.Index(fields=['purpose', 'is_active', '-is_default', 'priority']),
        ]

    def __str__(self):
        return f"{self.name} ({self.model_name})"

    def masked_api_key(self) -> str:
        key = (self.api_key or '').strip()
        if len(key) <= 8:
            return '••••'
        return f"{key[:4]}••••{key[-4:]}"

    def to_runtime_dict(self) -> dict:
        return {
            'name': self.name,
            'api_key': self.api_key,
            'base_url': (self.base_url or '').rstrip('/'),
            'model': self.model_name,
            'fallback_models': list(self.fallback_models or []),
            'timeout': self.timeout_seconds,
        }

    def save(self, *args, **kwargs):
        from django.core.cache import cache
        if self.fallback_models is None:
            self.fallback_models = []
        super().save(*args, **kwargs)
        if self.is_default:
            AIProviderConfig.objects.filter(purpose=self.purpose, is_default=True).exclude(pk=self.pk).update(
                is_default=False
            )
        for p in (self.PURPOSE_LLM, self.PURPOSE_EMBEDDING, self.PURPOSE_BOTH):
            cache.delete(f"{self.CACHE_KEY_PREFIX}:{p}")
        cache.delete(EditorAIConfig.CACHE_KEY)

    def delete(self, *args, **kwargs):
        from django.core.cache import cache
        super().delete(*args, **kwargs)
        for p in (self.PURPOSE_LLM, self.PURPOSE_EMBEDDING, self.PURPOSE_BOTH):
            cache.delete(f"{self.CACHE_KEY_PREFIX}:{p}")
        cache.delete(EditorAIConfig.CACHE_KEY)

    @classmethod
    def get_active_runtime_configs(cls, purpose: str) -> list:
        from django.core.cache import cache
        cache_key = f"{cls.CACHE_KEY_PREFIX}:{purpose}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

        allowed_purposes = [purpose, cls.PURPOSE_BOTH] if purpose != cls.PURPOSE_BOTH else [cls.PURPOSE_BOTH]
        configs = [
            obj.to_runtime_dict()
            for obj in cls.objects.filter(
                is_active=True,
                purpose__in=allowed_purposes,
            ).exclude(api_key='').order_by('-is_default', 'priority', 'id')
        ]
        cache.set(cache_key, configs, timeout=300)
        return configs


class EditorAIConfig(models.Model):
    """
    Singleton-style configuration for AI Editor access, free-for-all toggle,
    and daily usage limits managed directly from Django Admin.
    """
    is_enabled = models.BooleanField(
        default=True,
        verbose_name='فعال بودن دستیار هوشمند ادیتور',
    )
    is_free_for_all = models.BooleanField(
        default=False,
        verbose_name='رایگان برای همه کاربران (بدون نیاز به اشتراک)',
        help_text='اگر فعال باشد، همه کاربران لاگین‌شده به تمام قابلیت‌های AI ادیتور دسترسی دارند.',
    )
    plugin_identifier = models.CharField(
        max_length=64,
        default='quran',
        verbose_name='شناسه پلاگین اشتراک VIP',
        help_text='کاربرانی که اشتراک فعال این پلاگین (یا اشتراک all) را دارند دسترسی VIP می‌گیرند.',
    )
    free_daily_limit = models.PositiveIntegerField(
        default=5,
        verbose_name='سقف روزانه کاربران بدون اشتراک',
        help_text='در حالت غیررایگان اعمال می‌شود. عدد 0 یعنی کاربران بدون اشتراک هیچ درخواست رایگانی ندارند.',
    )
    free_for_all_daily_limit = models.PositiveIntegerField(
        default=0,
        verbose_name='سقف روزانه در حالت «رایگان برای همه»',
        help_text='عدد 0 یعنی نامحدود برای همه کاربران.',
    )
    vip_daily_limit = models.PositiveIntegerField(
        default=0,
        verbose_name='سقف روزانه مشترکین VIP',
        help_text='عدد 0 یعنی نامحدود برای کاربران دارای اشتراک فعال.',
    )
    vip_only_actions = models.JSONField(
        default=list,
        blank=True,
        verbose_name='اکشن‌های ویژه اشتراک VIP',
        help_text='مثال: ["tone", "polish_post", "enrich_with_quran"]. در حالت «رایگان برای همه» نادیده گرفته می‌شود.',
    )
    llm_provider = models.ForeignKey(
        AIProviderConfig,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='editor_llm_configs',
        verbose_name='پروایدر اختصاصی LLM ادیتور',
        help_text='اختیاری: اگر خالی باشد، به صورت خودکار از پروایدر پیش‌فرض/اولویت‌دار فعال استفاده می‌شود.',
    )
    embedding_provider = models.ForeignKey(
        AIProviderConfig,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='editor_embedding_configs',
        verbose_name='پروایدر اختصاصی Embedding ادیتور',
        help_text='اختیاری: اگر خالی باشد، به صورت خودکار از پروایدر Embedding فعال استفاده می‌شود.',
    )
    updated_at = models.DateTimeField(auto_now=True)

    CACHE_KEY = 'ai_editor_config_solo'

    class Meta:
        db_table = 'tafakor_ai_editor_configs'
        verbose_name = 'تنظیمات هوش مصنوعی ادیتور'
        verbose_name_plural = 'تنظیمات هوش مصنوعی ادیتور'

    def __str__(self):
        mode = 'رایگان همگانی' if self.is_free_for_all else 'اشتراکی + سهمیه محدود'
        state = 'فعال' if self.is_enabled else 'غیرفعال'
        return f"تنظیمات AI ادیتور ({state} | {mode})"

    def save(self, *args, **kwargs):
        from django.core.cache import cache
        self.pk = 1
        if self.vip_only_actions is None:
            self.vip_only_actions = list(DEFAULT_VIP_ONLY_AI_ACTIONS)
        super().save(*args, **kwargs)
        cache.delete(self.CACHE_KEY)

    def delete(self, *args, **kwargs):
        from django.core.cache import cache
        super().delete(*args, **kwargs)
        cache.delete(self.CACHE_KEY)

    @classmethod
    def get_solo(cls) -> 'EditorAIConfig':
        from django.core.cache import cache
        cached = cache.get(cls.CACHE_KEY)
        if cached is not None:
            return cached
        obj = cls.objects.select_related('llm_provider', 'embedding_provider').filter(pk=1).first()
        if obj is None:
            obj, _ = cls.objects.get_or_create(
                pk=1,
                defaults={'vip_only_actions': list(DEFAULT_VIP_ONLY_AI_ACTIONS)},
            )
        cache.set(cls.CACHE_KEY, obj, timeout=300)
        return obj


class EditorAIDailyUsage(models.Model):
    """Tracks per-user daily AI editor request counts for quota enforcement."""
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='ai_editor_daily_usages',
    )
    date = models.DateField(default=timezone.localdate, db_index=True)
    count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tafakor_ai_editor_daily_usages'
        verbose_name = 'مصرف روزانه AI ادیتور'
        verbose_name_plural = 'مصرف روزانه AI ادیتور'
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'date'],
                name='unique_ai_editor_daily_usage_user_date',
            )
        ]
        indexes = [
            models.Index(fields=['user', 'date']),
        ]

    def __str__(self):
        return f"{self.user.phone} | {self.date} | {self.count}"
