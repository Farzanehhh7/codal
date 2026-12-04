# codal-ingest

دریافت افزایشی اطلاعیه‌های کدال (codal.ir) در Django + Celery.

## وضعیت (صادقانه)
- ✅ روی کدال واقعی تأیید شد: sync (۲۰ رکورد/صفحه) و دانلود فایل‌ها.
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

## فایل «Excel» کدال در واقع HTML است
کدال به‌جای `.xlsx` یک سند HTML (Excel Workbook Frameset) می‌دهد؛ پس با `openpyxl` خوانده نمی‌شود. `letters/excel_html.py` جدول‌ها را پارس می‌کند:
- هر جدول در `StatementTable` (ردیف‌های خام + نوع: income / comprehensive / balance / cashflow / equity / explanation / other)
- خطوط عددی چهار جدول اصلی در `StatementLine` (`v1..v3` ستون‌های مقدار، `pct_change` درصد تغییر؛ معنی ستون‌ها در `StatementTable.headers`)

```bash
python manage.py migrate
python manage.py parse_excels --show --limit 3
```
نوع جدول‌ها با عنوان (h3) و در غیاب آن با محتوا تشخیص داده می‌شود؛ روی فایل‌های واقعی با `--show` بررسی کن.

## نکات
- نرخ درخواست پایین نگه دار؛ بعد از 429 یا `IsAttacker=true` متوقف شو.
- کدال معمولاً فقط به IPهای ایران جواب می‌دهد.
- endpointها غیررسمی‌اند و ممکن است تغییر کنند.

## اجرای کامل و خروجی
```bash
python manage.py run_pipeline --pages 3 --limit 20   # sync -> download -> parse (مناسب Task Scheduler)
python manage.py show_metrics --limit 40             # مرور سریع در ترمینال
python manage.py export_metrics --out codal_metrics.xlsx   # Excel: Latest / All / ReadMe
```

## API (فقط‌خواندنی)
```bash
python manage.py runserver        # http://127.0.0.1:8000/api/  (مرورگر: رابط قابل‌مرور DRF)
```
| آدرس | کاربرد |
|---|---|
| `/api/snapshots/` | ارقام کلیدی (میلیون ریال) و شاخص‌ها. فیلتر: `symbol` (با کاما)، `scope=consolidated\|standalone`، `entity_type`، `own=true\|false`، `audited=true\|false`، `period_end`، `period_months`، `latest=true`، `ordering` |
| `/api/letters/` و `/api/letters/<tracing_no>/` | نامه‌ها. فیلتر: `symbol`، `letter_code`، `parsed`، `has_excel`، `amendment`، `q`، `published_from`، `published_to` |
| `/api/letters/<tracing_no>/statements/` | خطوط عددی صورت‌های مالی یک نامه (`kind`، `consolidated`) |
| `/api/symbols/` | نمادها با تعداد نامه و snapshot |
| `/api/health/` | شمارش‌ها و زمان آخرین نامه |

مثال: `/api/snapshots/?symbol=خکاوه&scope=consolidated&latest=true`

- صفحه‌بندی: `page`، `page_size` (حداکثر ۵۰۰). اعداد به‌صورت عدد JSON برمی‌گردند، پول به میلیون ریال.
- `own=true` یعنی صورت مالی خود شرکت (نه زیرمجموعه‌ای که زیر نماد آن منتشر شده).
- `raw` نامه‌ها و ردیف‌های خام جدول‌ها (مثلاً کد ملی اعضای هیئت‌مدیره) از API بیرون داده نمی‌شوند.
- برای محافظت: در `.env` مقدار `CODAL_API_KEY` را بگذار و هدر `X-API-Key` بفرست. برای فرانت روی پورت دیگر، `CORS_ALLOWED_ORIGINS` را تنظیم کن.
- اگر API را روی اینترنت می‌گذاری: `DJANGO_DEBUG=0`، `DJANGO_SECRET_KEY` واقعی و `CODAL_API_KEY` حتماً.
