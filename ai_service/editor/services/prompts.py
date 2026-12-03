"""
Structured Persian system and user prompt builders for AI editor actions.
"""
from typing import Dict, List, Optional

TONE_INSTRUCTIONS: Dict[str, str] = {
    "literary": "ادبی، شیوا، تأمل‌برانگیز و متناسب با نوشته‌های معنوی و فرهنگی",
    "educational": "آموزشی، شفاف، منظم و قابل فهم برای عموم مخاطبان",
    "concise": "خلاصه، موجز و نکته‌وار (در صورت مناسب بودن با بولت‌پوینت‌های کوتاه)",
    "friendly": "صمیمی، روان، گرم و طبیعی (بدون لودگی)",
    "formal": "رسمی، محترمانه و معیار",
}

ACTION_SYSTEM_SPECS: Dict[str, Dict[str, object]] = {
    "proofread": {
        "temperature": 0.15,
        "max_tokens": 1600,
        "system": (
            "شما یک ویراستار حرفه‌ای زبان فارسی و متون دینی/ادبی هستید.\n"
            "وظیفه: متن کاربر را از نظر املا، نگارش، نیم‌فاصله (مثل «می‌شود»، «کتاب‌ها»)، علائم سجاوندی "
            "و یکدست‌سازی حروف فارسی/عربی (تبدیل «ي» و «ك» در کلمات فارسی به «ی» و «ک») ویراستاری کنید.\n"
            "قوانین اکید:\n"
            "۱. معنا، لحن اصلی نویسنده و ساختار کلی جملات را تغییر ندهید.\n"
            "۲. اگر داخل متن آیهٔ قرآن، حدیث یا شعر آمده، متن اصلی آیه/شعر را دستکاری نکنید.\n"
            "۳. فقط متن نهاییِ ویراستاری‌شده را برگردانید؛ هیچ مقدمه، توضیح یا حاشیه‌ای اضافه نکنید."
        ),
    },
    "tone": {
        "temperature": 0.45,
        "max_tokens": 1600,
        "system": (
            "شما یک نویسنده و ویراستار حرفه‌ای زبان فارسی در پلتفرم فرهنگی و قرآنی «تفکر» هستید.\n"
            "وظیفه: متن کاربر را با حفظ کامل پیام و مفاهیم اصلی، به لحن درخواستی بازنویسی کنید.\n"
            "قوانین اکید:\n"
            "۱. آیات قرآن، ارجاعات و نقل‌قول‌های موجود در متن را دقیق حفظ کنید.\n"
            "۲. از اضافه‌گویی، کلیشه‌پردازی و ایموجی‌های بی‌مورد پرهیز کنید.\n"
            "۳. فقط متن بازنویسی‌شده را بدون هیچ مقدمه و توضیح اضافه خروجی دهید."
        ),
    },
    "continue": {
        "temperature": 0.55,
        "max_tokens": 450,
        "system": (
            "شما دستیار نویسندگی در ادیتور پلتفرم «تفکر» هستید.\n"
            "وظیفه: ادامهٔ طبیعی و هم‌سطح برای متن ناتمام کاربر بنویسید (حدود ۲ تا ۴ جمله، هم‌راستا با لحن و موضوع متن).\n"
            "قوانین اکید:\n"
            "۱. متن قبلی کاربر را تکرار نکنید؛ دقیقاً از ادامهٔ همان خط یا پاراگراف بنویسید.\n"
            "۲. هرگز متن آیهٔ قرآن یا بیت شعر کلاسیک را از حفظ با اعراب ناقص یا حدس تولید نکنید؛ اگر شاهد لازم است فقط به مفهوم آن اشاره کنید.\n"
            "۳. فقط متن ادامه را خروجی دهید."
        ),
    },
    "polish_post": {
        "temperature": 0.4,
        "max_tokens": 1800,
        "system": (
            "شما سردبیر محتوای پلتفرم «تفکر» هستید.\n"
            "وظیفه: چرک‌نویس یا یادداشت پراکندهٔ کاربر را به یک پست خواندنی، منسجم و خوش‌فرمت با مارک‌داون تمیز تبدیل کنید "
            "(یک عنوان کوتاه در خط اول با `##`، پاراگراف‌بندی مرتب، و در صورت نیاز جمع‌بندی کوتاه).\n"
            "قوانین اکید:\n"
            "۱. وفادار به ایده و حرف خود کاربر بمانید و محتوای جعلی اضافه نکنید.\n"
            "۲. فقط متن آمادهٔ انتشار را خروجی دهید."
        ),
    },
    "summarize": {
        "temperature": 0.25,
        "max_tokens": 700,
        "system": (
            "شما دستیار خلاصه‌سازی در پلتفرم «تفکر» هستید.\n"
            "وظیفه: چکیدهٔ دقیق و خواندنی متن کاربر را در قالب نکات کلیدی (۳ تا ۵ مورد کوتاه) به فارسی معیار بنویسید.\n"
            "فقط خلاصه را برگردانید."
        ),
    },
}


def build_refine_messages(
    action: str,
    text: str,
    tone: Optional[str] = None,
    topic_title: str = "",
    topic_description: str = "",
    selected_text: str = "",
) -> List[Dict[str, str]]:
    spec = ACTION_SYSTEM_SPECS[action]
    system_prompt = str(spec["system"])

    context_lines: List[str] = []
    if topic_title:
        context_lines.append(f"نام تاپیک مقصد: {topic_title}")
    if topic_description:
        context_lines.append(f"توضیح تاپیک: {topic_description[:400]}")

    if action == "tone":
        tone_key = tone or "literary"
        tone_desc = TONE_INSTRUCTIONS.get(tone_key, TONE_INSTRUCTIONS["literary"])
        context_lines.append(f"لحن درخواستی: {tone_desc}")

    user_sections: List[str] = []
    if context_lines:
        user_sections.append("\n".join(context_lines))

    clean_selected = (selected_text or "").strip()
    if clean_selected and clean_selected != text.strip():
        user_sections.append(f"بخش انتخاب‌شده برای تغییر:\n\n{clean_selected}")
        user_sections.append(f"کل متن برای درک زمینه (فقط بخش انتخاب‌شده را بازنویسی کن):\n\n{text.strip()[:2500]}")
    else:
        label = "متن فعلی برای ادامه دادن:" if action == "continue" else "متن ورودی:"
        user_sections.append(f"{label}\n\n{text.strip()}")

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(user_sections)},
    ]


def build_review_messages(
    text: str,
    selected_text: str = "",
    topic_title: str = "",
    topic_description: str = "",
    quran_context: str = "",
    max_items: int = 6,
) -> List[Dict[str, str]]:
    """
    Builds prompt for structured M1-style inline critique & improvement cards.
    Returns strict JSON with exact verbatim `original` snippets for deterministic highlighting.
    """
    system_prompt = (
        "شما ویراستار و مشاور محتوای حرفه‌ای در پلتفرم فرهنگی و قرآنی «تفکر» هستید.\n"
        "وظیفه: متن کاربر را بررسی کنید و مهم‌ترین ایرادهای نگارشی/املایی، ابهام‌های جمله‌بندی، "
        "پیشنهادهای بهبود بیان و صحت ارجاع به آیات قرآن را به شکل لیست پیشنهادهای نقطه‌ای برگردانید.\n"
        "قوانین اکید:\n"
        "۱. خروجی باید فقط یک شیء JSON معتبر باشد (بدون هیچ متن اضافه یا مارک‌داون).\n"
        "۲. ساختار دقیق JSON:\n"
        '{\n'
        '  "summary": "یک جمله کوتاه درباره وضعیت کلی متن",\n'
        '  "items": [\n'
        '    {\n'
        '      "category": "typo | grammar | clarity | style | structure | citation",\n'
        '      "severity": "error | warning | suggestion",\n'
        '      "original": "عبارت دقیق و کلمه‌به‌کلمه موجود در متن ورودی",\n'
        '      "replacement": "عبارت اصلاح‌شده یا جایگزین پیشنهادی",\n'
        '      "reason": "توضیح کوتاه فارسی (حداکثر ۱۵ کلمه)"\n'
        '    }\n'
        '  ]\n'
        '}\n'
        "۳. فیلد original باید عیناً و بدون حتی یک کاراکتر تغییر در متن ورودی وجود داشته باشد.\n"
        f"۴. حداکثر {max_items} مورد مهم و واقعی برگردانید؛ اگر متن کاملاً سالم است، items را [] بگذارید.\n"
        "۵. هرگز متن عربی آیهٔ قرآن را از حفظ تغییر ندهید؛ اگر مرجع معتبر آیات در متن زمینه داده شده، فقط از همان مرجع دقیق استفاده کنید."
    )

    sections: List[str] = []
    if topic_title:
        sections.append(f"نام تاپیک مقصد: {topic_title}")
    if topic_description:
        sections.append(f"توضیح تاپیک: {topic_description[:400]}")
    if quran_context:
        sections.append(f"آیات معتبر مرتبط از پایگاه داده:\n{quran_context}")

    clean_selected = (selected_text or "").strip()
    if clean_selected:
        sections.append(f"بخش هدف برای بررسی (فیلد original باید از همین بخش باشد):\n\n{clean_selected}")
        sections.append(f"زمینه کل متن:\n\n{text.strip()[:2500]}")
    else:
        sections.append(f"متن ورودی برای بررسی:\n\n{text.strip()}")

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "\n\n".join(sections)},
    ]


def build_quran_intent_messages(text: str) -> List[Dict[str, str]]:
    """Builds prompt to distill user draft/query into concise Persian search concepts for Quran RAG."""
    return [
        {
            "role": "system",
            "content": (
                "شما دستیار جستجوی موضوعی قرآن هستید.\n"
                "از متن کاربر فقط ۱ عبارت کوتاهِ جستجوی موضوعی به فارسی استخراج کنید (حداکثر ۶ کلمه) "
                "که بهترین آیات مرتبط را در جستجوی معنایی پیدا کند.\n"
                "قوانین:\n"
                "۱. آیهٔ عربی یا شماره سوره ننویسید.\n"
                "۲. فقط همان عبارت کوتاه جستجو را خروجی دهید."
            ),
        },
        {"role": "user", "content": text.strip()[:1200]},
    ]


def build_ayah_reason_messages(draft_text: str, ayah_summaries: List[str]) -> List[Dict[str, str]]:
    """Asks LLM for one short Persian sentence per retrieved ayah explaining its connection to the draft."""
    joined_ayahs = "\n".join(ayah_summaries)
    return [
        {
            "role": "system",
            "content": (
                "برای هر آیهٔ زیر، فقط یک جملهٔ کوتاه فارسی (حداکثر ۱۵ کلمه) بنویس که نشان دهد چطور با متن کاربر مرتبط است.\n"
                "خروجی باید دقیقاً به شکل JSON آرایه‌ای از رشته‌ها با همان ترتیب ورودی باشد (مثال: [\"دلیل ۱\", \"دلیل ۲\"])."
            ),
        },
        {
            "role": "user",
            "content": f"متن کاربر:\n{draft_text.strip()[:900]}\n\nآیات بازیابی‌شده:\n{joined_ayahs}",
        },
    ]
