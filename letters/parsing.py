"""Pure functions: normalise Persian text/dates and parse one Codal search item."""
import re
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import jdatetime

TEHRAN = ZoneInfo("Asia/Tehran")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def norm(s) -> str:
    """Persian/Arabic digits -> ASCII, Arabic ي/ك -> Persian ی/ک, collapse whitespace."""
    s = (s or "").translate(_DIGITS).replace("ي", "ی").replace("ك", "ک")
    return re.sub(r"\s+", " ", s).strip()


def parse_jalali_dt(s: str):
    """'۱۴۰۵/۰۹/۱۲ ۱۴:۱۲:۱۰' -> aware datetime (Asia/Tehran)."""
    d, t = norm(s).split(" ")
    y, m, dd = (int(x) for x in d.split("/"))
    h, mi, se = (int(x) for x in t.split(":"))
    g = jdatetime.datetime(y, m, dd, h, mi, se).togregorian()
    return g.replace(tzinfo=TEHRAN)


def extract_serial(url: str) -> str:
    return parse_qs(urlparse(url or "").query).get("LetterSerial", [""])[0]


_PERIOD = re.compile(r"دوره\s*(\d+)\s*ماهه\s*منتهی\s*به\s*(\d{4}/\d{2}/\d{2})")
_YEAR = re.compile(r"سال\s*مالی\s*منتهی\s*به\s*(\d{4}/\d{2}/\d{2})")
_PAREN = re.compile(r"\(([^()]*)\)")
_NOT_SUBJECT = {"حسابرسیشده", "حسابرسینشده", "اصلاحیه"}
_SUBJECT_PREFIXES = ("شرکت", "صندوق", "بانک", "موسسه", "مؤسسه", "گروه")


def subject_company(title: str) -> str:
    """Statements filed under a parent's symbol but belonging to another company end with «(شرکت X)»."""
    t = norm(title)
    if not t.startswith(("اطلاعات و صورت", "صورت")):
        return ""
    cands = [c.strip() for c in _PAREN.findall(t) if re.sub(r"[\s\u200c]+", "", c) not in _NOT_SUBJECT]
    cands = [c for c in cands if c.startswith(_SUBJECT_PREFIXES)]
    return cands[-1] if cands else ""


def parse_title(title: str) -> dict:
    t = norm(title)
    m = _PERIOD.search(t)
    y = None if m else _YEAR.search(t)
    # Compare with spaces/ZWNJ removed so «حسابرسی‌شده», «حسابرسی شده» and
    # «حسابرسیشده» all match. Negations are checked first: «حسابرسی‌نشده»
    # contains «حسابرسی‌شده»-like text and «غیرتلفیقی» contains «تلفیقی».
    squashed = re.sub(r"[\s\u200c]+", "", t)
    if "حسابرسینشده" in squashed:
        audited = False
    elif "حسابرسیشده" in squashed:
        audited = True
    else:
        audited = None
    # «غیرتلفیقی» alone is standalone; a title naming both scopes still counts
    # as consolidated once the negated occurrences are removed.
    is_consolidated = "تلفیقی" in squashed.replace("غیرتلفیقی", "")
    return {
        "is_amendment": "اصلاحیه" in t,
        "is_consolidated": is_consolidated,
        "is_audited": audited,
        "period_months": int(m.group(1)) if m else (12 if y else None),
        "period_end_jalali": m.group(2) if m else (y.group(1) if y else ""),
        "subject_company": subject_company(title),
    }


def item_to_fields(it: dict) -> dict:
    """Map one element of response['Letters'] to Letter model kwargs."""
    return dict(
        tracing_no=it["TracingNo"],
        serial=extract_serial(it.get("Url", "")),
        symbol=norm(it.get("Symbol")),
        company_name=norm(it.get("CompanyName")),
        title=norm(it.get("Title")),
        letter_code=norm(it.get("LetterCode")),
        published_at=parse_jalali_dt(it["PublishDateTime"]),
        has_html=bool(it.get("HasHtml")),
        has_pdf=bool(it.get("HasPdf")),
        has_excel=bool(it.get("HasExcel")),
        has_attachment=bool(it.get("HasAttachment")),
        url=it.get("Url", ""),
        pdf_url=it.get("PdfUrl", ""),
        excel_url=it.get("ExcelUrl", ""),
        raw=it,
        **parse_title(it.get("Title", "")),
    )
