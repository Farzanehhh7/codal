from decimal import Decimal

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from letters.models import FinancialSnapshot, Letter, StatementLine, StatementTable


def letter(no, symbol, published, code="ن-10", subject="", parsed=True, title="t", company="شرکت نمونه"):
    return Letter.objects.create(
        tracing_no=no, symbol=symbol, company_name=company, title=title, letter_code=code,
        published_at=published, raw={"secret": "do-not-expose"}, url=f"/Reports/Decision.aspx?LetterSerial=x{no}",
        subject_company=subject, parsed_at=timezone.now() if parsed else None, unit_text="میلیون ریال",
        unit_rials=1_000_000, unit_source="file", has_excel=True,
        excel_url=f"https://excel.codal.ir/service/Excel/GetAll/x{no}/0",
    )


def snap(l, consolidated, revenue, entity="operating", **kw):
    return FinancialSnapshot.objects.create(
        letter=l, is_consolidated=consolidated, symbol=l.symbol, published_at=l.published_at,
        period_months=6, period_end_jalali="1405/06/31", entity_type=entity,
        subject_company=l.subject_company, revenue=Decimal(revenue), net_income=Decimal(revenue) / 10,
        gross_margin=Decimal("0.4"), current_audited=kw.pop("current_audited", True), **kw,
    )


class ApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.l1 = letter(101, "خکاوه", "2026-12-01T10:00:00Z", company="سایپا دیزل")
        cls.l2 = letter(102, "خکاوه", "2026-12-03T10:00:00Z", company="سایپا دیزل")   # newer, same key
        cls.l3 = letter(103, "ونور همدانیان", "2026-12-02T10:00:00Z", company="سرمایه گذاری نور همدانیان", title="صورت مالی")
        cls.l4 = letter(104, "فسپا", "2026-12-02T12:00:00Z", subject="شرکت نوردولوله", code="ن-45", parsed=False)
        snap(cls.l1, True, 1000)
        snap(cls.l1, False, 900)
        snap(cls.l2, True, 1100)
        snap(cls.l3, False, 0, entity="other", current_audited=False)
        snap(cls.l4, False, 500)
        t = StatementTable.objects.create(letter=cls.l2, order=0, kind="income", is_consolidated=True,
                                          heading="صورت سود و زیان تلفیقی", headers=["شرح", "دوره"], audit=["audited"], rows=[])
        StatementLine.objects.create(table=t, letter=cls.l2, kind="income", is_consolidated=True, order=0,
                                     section="", label="درآمدهای عملیاتی", label_key="k", v1=Decimal(1100), v2=Decimal(1000), pct_change=Decimal(10))
        StatementTable.objects.create(letter=cls.l2, order=1, kind="board", rows=[["نام", "کد ملی"], ["علی", "1234567890"]])

    def get(self, url, **params):
        return self.client.get(url, params, format="json")

    # ---- snapshots
    def test_snapshot_list_shape_and_numbers(self):
        r = self.get("/api/snapshots/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["count"], 5)
        row = r.json()["results"][0]
        self.assertIsInstance(row["revenue"], (int, float))     # numbers, not strings
        self.assertEqual(row["unit"], "million_rial")
        self.assertIn(row["scope"], ("consolidated", "standalone"))
        self.assertNotIn("raw", row)

    def test_symbol_filter_normalises_arabic_letters(self):
        r = self.get("/api/snapshots/", symbol="ونور همدانيان")      # Arabic ي in the query
        self.assertEqual(r.data["count"], 1)
        self.assertEqual(r.json()["results"][0]["symbol"], "ونور همدانیان")

    def test_multiple_symbols(self):
        self.assertEqual(self.get("/api/snapshots/", symbol="خکاوه,فسپا").data["count"], 4)

    def test_latest_dedupes(self):
        r = self.get("/api/snapshots/", symbol="خکاوه", scope="consolidated", latest="true")
        self.assertEqual(r.data["count"], 1)
        self.assertEqual(r.json()["results"][0]["tracing_no"], 102)

    def test_scope_own_audited_entity_filters(self):
        self.assertEqual(self.get("/api/snapshots/", scope="standalone").data["count"], 3)
        self.assertEqual(self.get("/api/snapshots/", own="false").data["count"], 1)
        self.assertEqual(self.get("/api/snapshots/", own="true").data["count"], 4)
        self.assertEqual(self.get("/api/snapshots/", audited="false").data["count"], 1)
        self.assertEqual(self.get("/api/snapshots/", entity_type="other").data["count"], 1)
        self.assertEqual(self.get("/api/snapshots/", period_end="1405/06/31", period_months=6).data["count"], 5)

    def test_ordering_and_invalid_ordering(self):
        r = self.get("/api/snapshots/", ordering="-revenue")
        revenues = [x["revenue"] for x in r.json()["results"]]
        self.assertEqual(revenues, sorted(revenues, reverse=True))
        bad = self.get("/api/snapshots/", ordering="raw")
        self.assertEqual(bad.status_code, 400)

    def test_bad_params_are_400(self):
        self.assertEqual(self.get("/api/snapshots/", scope="x").status_code, 400)
        self.assertEqual(self.get("/api/snapshots/", own="maybe").status_code, 400)
        self.assertEqual(self.get("/api/snapshots/", period_months="six").status_code, 400)

    def test_pagination(self):
        r = self.get("/api/snapshots/", page_size=2)
        self.assertEqual(len(r.data["results"]), 2)
        self.assertIsNotNone(r.data["next"])
        self.assertEqual(self.get("/api/snapshots/", page_size=2, page=3).data["results"].__len__(), 1)

    # ---- letters
    def test_letters_filters(self):
        self.assertEqual(self.get("/api/letters/", symbol="خکاوه").data["count"], 2)
        self.assertEqual(self.get("/api/letters/", letter_code="ن-۴۵").data["count"], 1)    # Persian digits accepted
        self.assertEqual(self.get("/api/letters/", parsed="false").data["count"], 1)
        self.assertEqual(self.get("/api/letters/", q="صورت").data["count"], 1)
        self.assertEqual(self.get("/api/letters/", published_from="2026-12-03").data["count"], 1)
        self.assertEqual(self.get("/api/letters/", published_to="2026-12-01").data["count"], 1)
        self.assertEqual(self.get("/api/letters/", published_from="soon").status_code, 400)

    def test_letter_detail_hides_raw(self):
        r = self.get("/api/letters/102/")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["tracing_no"], 102)
        self.assertTrue(body["parsed"])
        self.assertTrue(body["codal_url"].startswith("https://www.codal.ir/Reports/"))
        self.assertNotIn("raw", body)
        self.assertEqual(self.get("/api/letters/999999/").status_code, 404)

    def test_statements_endpoint_exposes_numeric_tables_only(self):
        r = self.get("/api/letters/102/statements/")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual([t["kind"] for t in body["tables"]], ["income"])      # board table is not exposed
        self.assertNotIn("1234567890", r.content.decode("utf-8"))
        self.assertEqual(body["unit"]["rials_per_unit"], 1_000_000)
        line = body["tables"][0]["lines"][0]
        self.assertEqual((line["label"], line["v1"], line["pct_change"]), ("درآمدهای عملیاتی", 1100.0, 10.0))
        self.assertEqual(self.get("/api/letters/102/statements/", kind="balance").json()["tables"], [])
        self.assertEqual(self.get("/api/letters/102/statements/", consolidated="false").json()["tables"], [])

    # ---- symbols / health
    def test_symbols_and_health(self):
        r = self.get("/api/symbols/")
        by = {x["symbol"]: x for x in r.json()["results"]}
        self.assertEqual(by["خکاوه"]["letters"], 2)
        self.assertEqual(by["خکاوه"]["snapshots"], 3)
        self.assertEqual(by["فسپا"]["parsed_letters"], 0)
        self.assertEqual(self.get("/api/symbols/", q="فس").data["count"], 1)
        h = self.get("/api/health/").json()
        self.assertEqual((h["letters"], h["parsed_letters"], h["snapshots"]), (4, 3, 5))

    # ---- access
    def test_read_only(self):
        self.assertEqual(self.client.post("/api/snapshots/", {}, format="json").status_code, 405)
        self.assertEqual(self.client.delete("/api/letters/102/").status_code, 405)

    @override_settings(CODAL_API_KEY="s3cret")
    def test_api_key_required_when_configured(self):
        self.assertEqual(self.get("/api/health/").status_code, 403)
        self.assertEqual(self.client.get("/api/health/", HTTP_X_API_KEY="wrong").status_code, 403)
        self.assertEqual(self.client.get("/api/health/", HTTP_X_API_KEY="s3cret").status_code, 200)


class RootRedirectTests(APITestCase):
    def test_root_redirects_to_api(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/api/")
