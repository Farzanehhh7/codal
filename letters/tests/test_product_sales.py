from decimal import Decimal

from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from letters.models import StatementTable
from letters.product_sales import extract_product_sales, is_product_sales_table
from letters.tests.test_api import letter

E = ""
# Real table of a 6-month letter (دابور), rows as stored after the rowspan fix: 22 columns everywhere.
PRODUCT_ROWS = [
    ["نوع کالا", "واحد", "ظرفیت عملی", "مبانی و مرجع قیمت گذاری", "دوره 6 ماهه منتهی به 1404/06/31", E, "سال مالی منتهی به 1404/12/29", E, E, E, E, E, "دوره 6 ماهه منتهی به 1405/06/31", E, E, E, E, E, "برآورد دوره 6 ماهه منتهی به 1405/12/29", E, E, E],
    [E, E, E, E, "تعداد فروش", "مبلغ فروش", "تعداد تولید", "تعداد فروش", "نرخ فروش", "مبلغ فروش", "مبلغ بهای تمام شده", "سود ناخالص", "تعداد تولید", "تعداد فروش", "نرخ فروش", "مبلغ فروش", "مبلغ بهای تمام شده", "سود ناخالص", "تعداد تولید", "تعداد فروش", "نرخ فروش", "مبلغ فروش"],
    ["فروش داخلی:"] + [E] * 21,
    ["گروه شیاف", "هزار عدد", "171,000", "سایر", "67,536", "2,777,846", "121,410", "114,644", "43,129,671", "4,944,558", "(1,800,038)", "3,144,520", "40,524", "44,041", "126,853,977", "5,586,776", "(669,942)", "4,916,834", "49,133", "34,111", "140,336", "4,787"],
    ["گروه محصولات دامی", "هزار عدد", "5,000", "سایر", "1,879", "1,304,906", "3,128", "3,150", "730,892,381", "2,302,311", "(1,674,871)", "627,440", "1,250", "1,399", "2,166,433,881", "3,030,841", "(20,665)", "3,010,176", "2,016", "1,777", "1,231,851", "2,189"],
    ["گروه نازال اسپری", "هزار عدد", "4,800", "سایر", "87,434", "53,510", "396", "87,586", "1,358,779", "119,010", "(129,161)", "(10,151)", "162", "83", "467,590,361", "38,810", "(2,678)", "36,132", "774", "300,000", "417", "125"],
    ["گروه قرص و دراژه و کپسول", "هزار عدد", "1,500,000", "سایر", "458,289", "4,471,045", "982,648", "898,183", "11,463,937", "10,296,713", "(3,861,906)", "6,434,807", "549,397", "479,415", "27,828,781", "13,341,535", "(9,250,395)", "4,091,140", "393,562", "248,778", "31,486", "7,833"],
    ["گروه آمپول", "هزار عدد", "43,000", "سایر", "26,374", "7,645,422", "49,557", "46,834", "254,900,158", "11,937,994", "(5,959,830)", "5,978,164", "25,370", "23,121", "574,594,092", "13,285,190", "(419,416)", "12,865,774", "20,723", "14,798", "567,712", "8,401"],
    ["گروه پماد و کرم و ژل", "هزار عدد", "10,000", "سایر", "2,850", "936,784", "5,442", "5,223", "415,000,191", "2,167,546", "(971,596)", "1,195,950", "2,269", "1,897", "944,400,105", "1,791,527", "(37,511)", "1,754,016", "1,279", "1,052", "704,373", "741"],
    ["جمع فروش داخلی", E, E, E, "644,362", "17,189,513", "1,162,581", "1,155,620", E, "31,768,132", "(14,397,402)", "17,370,730", "618,972", "549,956", E, "37,074,679", "(10,400,607)", "26,674,072", "467,487", "600,516", E, "24,076"],
    ["فروش صادراتی:"] + [E] * 21,
    ["گروه آمپول", "هزار عدد", "0", "سایر", "1,389", "260,244", "3,183", "3,185", "190,668,132", "607,278", "(383,251)", "224,027", "1,940", "1,940", "251,644,845", "488,191", "(32,072)", "456,119", "4,607", "23,036", "59,205,287", "1,363,853"],
    ["گروه شیاف", "هزار عدد", "0", "سایر", "1,457", "77,659", "1,714", "1,714", "56,894,982", "97,518", "(25,412)", "72,106", "2,422", "2,422", "91,727,911", "222,165", "(40,040)", "182,125", "1,030", "515,080", "113,817", "58,625"],
    ["گروه پماد و کرم و ژل", "هزار عدد", "0", "سایر", "670", "208,136", "1,242", "1,242", "338,366,345", "420,251", "(221,743)", "198,508", "112", "112", "758,026,786", "84,899", "(1,852)", "83,047", "852", "426", "745,248,826", "317,476"],
    ["گروه قرص و دراژه و کپسول", "هزار عدد", "0", "سایر", "167,465", "817,106", "209,469", "240,654", "4,346,236", "1,045,939", "(823,234)", "222,705", "17,319", "17,319", "8,219,066", "142,346", "(120,682)", "21,664", "119,079", "59,539", "19,309,427", "1,149,664"],
    ["گروه نازال اسپری", "هزار عدد", "0", "سایر", "0", "0", "103", "103", "385,660,194", "39,723", "(33,595)", "6,128", "0", E, "0", E, "0", "0", "79", "40", "853,675,000", "34,147"],
    ["گروه محصولات دامی", "هزار عدد", "0", "سایر", "0", "0", "0", "0", "0", "0", "0", "0", "0", E, "0", E, "0", "0", "3", "1", "3,224,000,000", "3,224"],
    ["جمع فروش صادراتی", E, E, E, "170,981", "1,363,145", "215,711", "246,898", E, "2,210,709", "(1,487,235)", "723,474", "21,793", "21,793", E, "937,601", "(194,646)", "742,955", "125,650", "598,122", E, "2,926,989"],
    ["درآمد ارائه خدمات:"] + [E] * 21,
    ["برگشت از فروش و جابجایی", E, "0", E, "6,072", "(55,294)", "0", "10,419", "(11,203,474)", "(116,729)", "0", "(116,729)", "0", "410", "(1,050,085,366)", "(430,535)", "0", "(430,535)", "0", "0", "0", "0"],
    ["جمع درآمد ارائه خدمات", E, E, E, "6,072", "(55,294)", "0", "10,419", E, "(116,729)", "0", "(116,729)", "0", "410", E, "(430,535)", "0", "(430,535)", "0", "0", E, "0"],
    ["سایر", E, E, E, E, "(1,189,014)", "0", E, E, E, "0", "0", "0", E, E, "(2,065,663)", "0", "0", "0", E, E, E],
    ["جمع", E, E, E, "821,415", "17,308,350", "1,378,292", "1,412,937", E, "33,862,112", "(15,884,637)", "17,977,475", "640,765", "572,159", E, "35,516,082", "(10,595,253)", "26,986,492", "593,137", "1,198,638", E, "2,951,065"],
]


def pick(res, **want):
    return [r for r in res["rows"] if all(r[k] == v for k, v in want.items())]


class ProductSalesParserTests(SimpleTestCase):
    def setUp(self):
        self.res = extract_product_sales(PRODUCT_ROWS)

    def test_periods_come_from_the_headers(self):
        p = self.res["periods"]
        self.assertEqual([x["months"] for x in p], [6, 12, 6, 6])
        self.assertEqual([x["is_forecast"] for x in p], [False, False, False, True])
        self.assertEqual(p[3]["period_end"], "1405/12/29")

    def test_forecast_product_row(self):
        (row,) = pick(self.res, kind="product", channel="domestic", name="گروه شیاف", is_forecast=True)
        self.assertEqual((row["quantity_produced"], row["quantity_sold"], row["rate"], row["sales"]),
                         (Decimal(49133), Decimal(34111), Decimal(140336), Decimal(4787)))
        self.assertIsNone(row["cogs"])
        self.assertEqual((row["unit"], row["capacity"], row["pricing_basis"]), ("هزار عدد", Decimal(171000), "سایر"))

    def test_actual_period_row_has_cost_and_gross_profit(self):
        (row,) = pick(self.res, kind="product", channel="domestic", name="گروه شیاف", period_end="1405/06/31")
        self.assertEqual((row["sales"], row["cogs"], row["gross_profit"]), (Decimal(5586776), Decimal(-669942), Decimal(4916834)))
        self.assertEqual((row["months"], row["is_forecast"]), (6, False))

    def test_channels_and_totals(self):
        self.assertEqual({r["channel"] for r in self.res["rows"] if r["kind"] == "product"}, {"domestic", "export", "services"})
        self.assertEqual(len(pick(self.res, kind="channel_total", is_forecast=True)), 3)
        (grand,) = pick(self.res, kind="grand_total", is_forecast=True)
        self.assertEqual(grand["sales"], Decimal(2951065))
        (other,) = pick(self.res, kind="other", period_end="1405/06/31")
        self.assertEqual((other["name"], other["sales"]), ("سایر", Decimal(-2065663)))

    def test_every_printed_sales_total_matches_its_rows(self):
        sales = [c for c in self.res["checks"] if c["metric"] == "sales"]
        self.assertEqual(len(sales), 4 * 4)        # 3 channels + the grand total, for each of the 4 periods
        self.assertTrue(all(c["matches"] for c in sales), [c for c in sales if not c["matches"]])

    def test_cost_and_gross_profit_totals_match_their_rows(self):
        checks = self.res["checks"]
        for metric in ("cogs", "gross_profit"):
            rows = [c for c in checks if c["metric"] == metric]
            self.assertEqual(len(rows), 4 * 2, metric)     # 4 scopes, the two periods that print cost figures
            self.assertTrue(all(c["matches"] for c in rows), [c for c in rows if not c["matches"]])
        self.assertEqual(len(checks), 16 + 16 + 8)

    def test_grand_total_gross_profit_does_not_equal_sales_plus_cogs_when_other_row_has_sales(self):
        # 1405/06/31: the «سایر» row carries sales of -2,065,663 but no cost, so the printed gross profit
        # (26,986,492) is 2,065,663 above sales + cogs (24,920,829), the figure of the income statement.
        bad = [c for c in self.res["checks"] if not c["matches"]]
        self.assertEqual([(c["scope"], c["metric"], c["period_end"]) for c in bad], [("all", "gross_profit_identity", "1405/06/31")])
        self.assertEqual(bad[0]["sum_of_rows"], Decimal(24920829))
        self.assertEqual(bad[0]["reported_total"] - bad[0]["sum_of_rows"], Decimal(2065663))

    def test_suspect_forecast_rates_are_flagged(self):
        flagged = {(r["channel"], r["name"]) for r in self.res["rows"] if r["suspect_rate"]}
        self.assertIn(("domestic", "گروه شیاف"), flagged)
        self.assertIn(("domestic", "گروه آمپول"), flagged)
        self.assertIn(("export", "گروه شیاف"), flagged)
        self.assertNotIn(("export", "گروه پماد و کرم و ژل"), flagged)      # ratio ~0.98
        (row,) = pick(self.res, kind="product", channel="domestic", name="گروه شیاف", is_forecast=True)
        self.assertAlmostEqual(row["rate_ratio_vs_last_actual"], 140336 / 126853977, places=5)
        # only forecast rows are judged
        self.assertFalse(any(r["suspect_rate"] for r in self.res["rows"] if not r["is_forecast"]))

    def test_other_tables_return_none(self):
        self.assertFalse(is_product_sales_table([["شرح", "سال"], ["مبلغ فروش", "1"]]))
        self.assertIsNone(extract_product_sales([["شرح", "سال"], ["مبلغ فروش", "1"], ["x", "y"]]))
        self.assertIsNone(extract_product_sales([]))
        # the three-column «sales_stats» layout of monthly reports has no «مبلغ فروش» sub-header
        self.assertIsNone(extract_product_sales([["نوع گروه یا محصول", "واحد", "واقعی"], ["کامیونت", "دستگاه", "118"], ["x", "y", "1"]]))

    def test_annual_letter_with_three_groups(self):
        rows = [
            ["نوع کالا", "واحد", E, "سال مالی منتهی به 1404/06/31", E, "سال مالی منتهی به 1405/06/31", E, "برآورد دوره 12 ماهه منتهی به 1406/06/31", E],
            [E, E, E, "تعداد فروش", "مبلغ فروش", "تعداد فروش", "مبلغ فروش", "تعداد فروش", "مبلغ فروش"],
            ["فروش داخلی:"] + [E] * 8,
            ["الف", "عدد", E, "10", "100", "20", "200", "30", "300"],
            ["جمع فروش داخلی", E, E, "10", "100", "20", "200", "30", "300"],
            ["جمع", E, E, "10", "100", "20", "200", "30", "300"],
        ]
        res = extract_product_sales(rows)
        self.assertEqual([p["months"] for p in res["periods"]], [12, 12, 12])
        self.assertEqual(len(pick(res, kind="product")), 3)
        self.assertTrue(all(c["matches"] for c in res["checks"]))

    def test_mismatching_total_is_reported(self):
        def failures(rows):
            return {(c["scope"], c["metric"], c["is_forecast"]) for c in extract_product_sales(rows)["checks"] if not c["matches"]}
        rows = [r[:] for r in PRODUCT_ROWS]
        rows[9][21] = "99,999"                              # tamper with the forecast domestic total
        self.assertEqual(failures(rows) - failures(PRODUCT_ROWS), {("domestic", "sales", True), ("all", "sales", True)})


class ProductsEndpointTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        l = cls.l = letter(401, "نمونه", "2026-12-01T10:00:00Z")
        StatementTable.objects.create(letter=l, order=0, kind="income", rows=[["شرح", "دوره"], ["درآمد", "1,000"]])
        StatementTable.objects.create(letter=l, order=1, kind="other", rows=PRODUCT_ROWS)
        cls.empty = letter(402, "بدون", "2026-12-01T10:00:00Z")

    def get(self, no=401, **params):
        return self.client.get(f"/api/letters/{no}/products/", params, format="json")

    def test_returns_numbers_not_strings(self):
        r = self.get()
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["found"])
        self.assertEqual(body["unit"]["rials_per_unit"], 1_000_000)
        self.assertEqual(len(body["periods"]), 4)
        row = [x for x in body["rows"] if x["name"] == "گروه شیاف" and x["channel"] == "domestic" and x["is_forecast"]][0]
        self.assertEqual((row["sales"], row["rate"], row["quantity_sold"]), (4787.0, 140336.0, 34111.0))
        self.assertTrue(row["suspect_rate"])
        bad = [c for c in body["checks"] if not c["matches"]]
        self.assertEqual([(c["scope"], c["metric"]) for c in bad], [("all", "gross_profit_identity")])

    def test_filters(self):
        rows = self.get(kind="grand_total", forecast="true").json()["rows"]
        self.assertEqual([(x["name"], x["sales"]) for x in rows], [("جمع", 2951065.0)])
        rows = self.get(channel="export", kind="product", forecast="false", period_end="1405/06/31").json()["rows"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(self.get(kind="bogus").status_code, 400)
        self.assertEqual(self.get(forecast="maybe").status_code, 400)

    def test_letter_without_the_table(self):
        body = self.get(no=402).json()
        self.assertFalse(body["found"])
        self.assertEqual((body["rows"], body["periods"], body["checks"]), ([], [], []))

    def test_unknown_letter_is_404(self):
        self.assertEqual(self.get(no=999999).status_code, 404)
