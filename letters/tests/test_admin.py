from django.contrib.auth import get_user_model
from django.test import TestCase


class AdminTests(TestCase):
    def test_changelists_load_and_are_read_only(self):
        user = get_user_model().objects.create_superuser("root", "r@example.com", "pw")
        self.client.force_login(user)
        for model in ("letter", "financialsnapshot", "statementtable", "statementline"):
            self.assertEqual(self.client.get(f"/admin/letters/{model}/").status_code, 200, model)
            self.assertEqual(self.client.get(f"/admin/letters/{model}/add/").status_code, 403, model)
