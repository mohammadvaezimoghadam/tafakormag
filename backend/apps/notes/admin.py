import requests
from django import forms
from django.conf import settings
from django.contrib import admin, messages
from .models import (
    Topic, Post, PostReaction, PostComment, BotTask,
    PostEditProposal, PostEditHistory, AIProviderConfig, EditorAIConfig, EditorAIDailyUsage,
)

@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'post_badge', 'telegram_post_badge', 'bale_post_badge', 'created_by', 'created_at', 'telegram_bot_active', 'bale_bot_active')
    search_fields = ('name', 'description', 'post_badge', 'telegram_post_badge', 'bale_post_badge')
    list_filter = ('created_at', 'telegram_bot_active', 'bale_bot_active')

@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = ('id', 'topic', 'author', 'media_type', 'created_at')
    search_fields = ('content',)
    list_filter = ('media_type', 'created_at')

@admin.register(PostReaction)
class PostReactionAdmin(admin.ModelAdmin):
    list_display = ('id', 'post', 'user', 'emoji', 'created_at')
    list_filter = ('emoji', 'created_at')

@admin.register(PostComment)
class PostCommentAdmin(admin.ModelAdmin):
    list_display = ('id', 'post', 'user', 'created_at')
    search_fields = ('content',)
    list_filter = ('created_at',)

@admin.register(BotTask)
class BotTaskAdmin(admin.ModelAdmin):
    list_display = ('id', 'action', 'platform', 'chat_id', 'processed', 'created_at')
    list_filter = ('platform', 'action', 'processed', 'created_at')

@admin.register(PostEditProposal)
class PostEditProposalAdmin(admin.ModelAdmin):
    list_display = ('id', 'post', 'editor', 'status', 'reviewed_by', 'created_at')
    list_filter = ('status', 'created_at')
    search_fields = ('proposed_content', 'original_content', 'reason', 'editor__phone')

@admin.register(PostEditHistory)
class PostEditHistoryAdmin(admin.ModelAdmin):
    list_display = ('id', 'post', 'editor', 'approved_by', 'applied_at')
    list_filter = ('applied_at',)
    search_fields = ('new_content', 'previous_content', 'summary_of_changes', 'editor__phone')


class AIProviderConfigForm(forms.ModelForm):
    class Meta:
        model = AIProviderConfig
        fields = '__all__'
        widgets = {
            'api_key': forms.PasswordInput(render_value=True),
        }


@admin.register(AIProviderConfig)
class AIProviderConfigAdmin(admin.ModelAdmin):
    form = AIProviderConfigForm
    list_display = (
        'id', 'name', 'purpose', 'model_name', 'masked_key_display',
        'priority', 'is_default', 'is_active', 'updated_at',
    )
    list_filter = ('purpose', 'is_active', 'is_default')
    search_fields = ('name', 'model_name', 'base_url')
    list_editable = ('priority', 'is_default', 'is_active')
    actions = ('test_provider_connection',)

    @admin.display(description='کلید API')
    def masked_key_display(self, obj):
        return obj.masked_api_key()

    @admin.action(description='تست اتصال پروایدرهای انتخاب‌شده')
    def test_provider_connection(self, request, queryset):
        for provider in queryset:
            base = (provider.base_url or '').rstrip('/')
            headers = {
                'Content-Type': 'application/json',
                'Authorization': f'Bearer {provider.api_key}',
            }
            try:
                if provider.purpose == AIProviderConfig.PURPOSE_EMBEDDING:
                    url = base if base.endswith('/embeddings') else f'{base}/embeddings'
                    resp = requests.post(
                        url,
                        json={'model': provider.model_name, 'input': ['تست']},
                        headers=headers,
                        timeout=min(provider.timeout_seconds, 15),
                    )
                else:
                    url = base if base.endswith('/chat/completions') else f'{base}/chat/completions'
                    resp = requests.post(
                        url,
                        json={
                            'model': provider.model_name,
                            'messages': [{'role': 'user', 'content': 'سلام. فقط کلمه OK را برگردان.'}],
                            'max_tokens': 10,
                        },
                        headers=headers,
                        timeout=min(provider.timeout_seconds, 15),
                    )
                if resp.status_code < 300:
                    self.message_user(
                        request,
                        f'پروایدر «{provider.name}» با موفقیت متصل شد (HTTP {resp.status_code}).',
                        level=messages.SUCCESS,
                    )
                else:
                    self.message_user(
                        request,
                        f'خطا در اتصال به «{provider.name}»: HTTP {resp.status_code}',
                        level=messages.ERROR,
                    )
            except requests.RequestException as exc:
                self.message_user(
                    request,
                    f'خطای شبکه در اتصال به «{provider.name}»: {exc}',
                    level=messages.ERROR,
                )


@admin.register(EditorAIConfig)
class EditorAIConfigAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'is_enabled', 'is_free_for_all', 'llm_provider', 'embedding_provider',
        'free_daily_limit', 'free_for_all_daily_limit', 'vip_daily_limit', 'updated_at',
    )
    fieldsets = (
        ('وضعیت کلی و دسترسی', {
            'fields': ('is_enabled', 'is_free_for_all', 'plugin_identifier'),
        }),
        ('پروایدرهای هوش مصنوعی (اختیاری - جایگزین .env)', {
            'fields': ('llm_provider', 'embedding_provider'),
        }),
        ('سهمیه روزانه و اکشن‌های VIP', {
            'fields': (
                'free_daily_limit',
                'free_for_all_daily_limit',
                'vip_daily_limit',
                'vip_only_actions',
            ),
        }),
    )
    actions = ('sync_quran_embeddings_in_ai_service',)

    @admin.action(description='همگام‌سازی بردارهای قرآن در سرویس AI با پروایدر فعال')
    def sync_quran_embeddings_in_ai_service(self, request, queryset):
        ai_url = (getattr(settings, 'AI_SERVICE_URL', '') or '').rstrip('/')
        if not ai_url:
            self.message_user(request, 'AI_SERVICE_URL تنظیم نشده است.', level=messages.ERROR)
            return

        from .editor_ai_service import EditorAIGatewayService
        emb_providers = EditorAIGatewayService.get_embedding_provider_configs()
        payload = {'embedding_provider': emb_providers[0]} if emb_providers else {}
        headers = EditorAIGatewayService._get_service_headers()
        try:
            resp = requests.post(
                f'{ai_url}/v1/knowledge/sync-quran/',
                json=payload,
                headers=headers,
                timeout=120,
            )
            if resp.status_code < 300:
                self.message_user(
                    request,
                    f'همگام‌سازی قرآن انجام شد: {resp.json()}',
                    level=messages.SUCCESS,
                )
            else:
                self.message_user(
                    request,
                    f'خطا در همگام‌سازی قرآن: HTTP {resp.status_code}',
                    level=messages.ERROR,
                )
        except requests.RequestException as exc:
            self.message_user(request, f'خطا در ارتباط با ai_service: {exc}', level=messages.ERROR)

    def has_add_permission(self, request):
        return not EditorAIConfig.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EditorAIDailyUsage)
class EditorAIDailyUsageAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'date', 'count', 'updated_at')
    list_filter = ('date',)
    search_fields = ('user__phone',)
    readonly_fields = ('updated_at',)

