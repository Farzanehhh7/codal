from rest_framework.test import APITestCase

from letters.models import StatementTable
from letters.tests.test_api import letter

IDS = ("1234567890", "10100835286", "4324338401")


class TablesEndpointTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        l = cls.l = letter(301, "نمونه", "2026-12-01T10:00:00Z")
        mk = StatementTable.objects.create
        mk(letter=l, order=0, kind="income", heading="صورت سود و زیان", rows=[["شرح", "دوره"], ["درآمد", "1,000"]])
        mk(letter=l, order=1, kind="other", rows=[["شرح", "سال مالی 1405/06/31"], ["مبلغ فروش", "2,951,065"]])
        mk(letter=l, order=2, kind="board", rows=[["نام", "کد ملی"], ["علی", IDS[0]]])
        mk(letter=l, order=3, kind="other", rows=[["نام", "شمارۀ ثبت / کد ملی"], ["شرکت", IDS[1]]])
        mk(letter=l, order=4, kind="other", rows=[["نام", "شناسه"], ["الف", IDS[2]]])   # bare 10-digit id, no header hint
        mk(letter=l, order=5, kind="explanation", rows=[["متن توضیح"]])

    def get(self, params=None, no=301):
        return self.client.get(f"/api/letters/{no}/tables/", params or {}, format="json")

    def test_returns_safe_tables_and_withholds_personal_ones(self):
        r = self.get()
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual([t["order"] for t in body["tables"]], [0, 1, 5])
        self.assertEqual(body["withheld_tables"], 3)
        self.assertEqual(body["unit"]["rials_per_unit"], 1_000_000)
        text = r.content.decode("utf-8")
        for i in IDS:
            self.assertNotIn(i, text)
        self.assertEqual(body["tables"][1]["rows"][1], ["مبلغ فروش", "2,951,065"])

    def test_filters(self):
        self.assertEqual([t["order"] for t in self.get({"kind": "other"}).json()["tables"]], [1])
        self.assertEqual([t["order"] for t in self.get({"kind": "income,explanation"}).json()["tables"]], [0, 5])
        self.assertEqual([t["order"] for t in self.get({"order": "1"}).json()["tables"]], [1])
        self.assertEqual(self.get({"kind": "bogus"}).status_code, 400)
        self.assertEqual(self.get({"order": "x"}).status_code, 400)

    def test_board_is_never_returned_even_when_asked(self):
        body = self.get({"kind": "board"}).json()
        self.assertEqual(body["tables"], [])
        self.assertEqual(body["withheld_tables"], 1)

    def test_rows_false_gives_headings_only(self):
        t = self.get({"rows": "false"}).json()["tables"][1]
        self.assertNotIn("rows", t)
        self.assertEqual(t["row_count"], 2)

    def test_unknown_letter_is_404(self):
        self.assertEqual(self.get(no=999999).status_code, 404)
