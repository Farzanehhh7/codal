# codal-ingest

دریافت افزایشی اطلاعیه‌های کدال (codal.ir) در Django + Celery.

## وضعیت (صادقانه)
- ✅ تست‌شده با داده‌ی نمونه: پارس تاریخ شمسی، نرمال‌سازی ارقام فارسی، پارس عنوان (اصلاحیه/تلفیقی/حسابرسی)، ذخیره‌ی بدون تکرار، منطق توقف sync.
- ⚠️ **تست‌نشده روی کدال واقعی:** `letters/client.py` (آدرس و پارامترهای درخواست) و دانلود Excel. باید روی سیستم خودت (IP ایران) امتحان بشه.
  آدرس/پارامترها رو با تب Network مرورگر مقایسه کن و در صورت فرق، `.env` (`CODAL_SEARCH_URL`) و `DEFAULT_PARAMS` رو اصلاح کن.

## راه‌اندازی
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py test                 # باید ۱۰ تست سبز بشه
```

## قدم‌های پیشنهادی
1. آفلاین: `python manage.py import_json letters/fixtures/sample_page.json` (۵ رکورد؛ بار دوم باید ۰ جدید باشه)
2. یک صفحه از کدال واقعی: `python manage.py sync_codal --pages 1` (باید ۲۰ رکورد بیاد)
3. `python manage.py createsuperuser` و بررسی رکوردها در `/admin/`
4. فقط بعد از اینکه موارد بالا درست بود، Celery:
```bash
celery -A config worker -l info
celery -A config beat -l info
```

## ساختار
- `letters/parsing.py` — توابع خالص (تاریخ، ارقام، عنوان)
- `letters/client.py` — کلاینت با فاصله‌ی حداقل بین درخواست‌ها، تشخیص 429 و `IsAttacker`
- `letters/services.py` — ذخیره‌ی idempotent و sync
- `letters/tasks.py` — تسک‌های Celery (sync هر ۵ دقیقه، دانلود Excel برای `ن-10/ن-30/ن-31`)
- `letters/models.py` — مدل `Letter` (+ فیلد `raw` برای پارس مجدد)

## قدم بعد
پارس فایل‌های Excel صورت‌های مالی به جدول اقلام (سود و زیان، ترازنامه، جریان نقد) — ساختار شیت‌ها لازم است.

## نکات
- نرخ درخواست پایین نگه دار؛ بعد از 429 یا `IsAttacker=true` متوقف شو.
- کدال معمولاً فقط به IPهای ایران جواب می‌دهد.
- endpointها غیررسمی‌اند و ممکن است تغییر کنند.
