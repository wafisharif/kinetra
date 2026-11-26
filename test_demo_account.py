"""Tests for the env-configured App Review demo account (accounts.py).

The demo account has to survive the free-tier host wiping its disk and the
reviewer deleting it, so it's (re)created from DEMO_ACCOUNT_EMAIL /
DEMO_ACCOUNT_PASSWORD at startup and on login. These tests use a throwaway
password, never the real one.
"""
import importlib
import os
import tempfile
import unittest

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unittest-only")

DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo-password-123"


class DemoAccountTestCase(unittest.TestCase):
    def setUp(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        self.db_path = path
        self._saved_env = {k: os.environ.get(k) for k in ("ACCOUNTS_DB_PATH", "DEMO_ACCOUNT_EMAIL", "DEMO_ACCOUNT_PASSWORD")}
        os.environ["ACCOUNTS_DB_PATH"] = path

    def tearDown(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        try:
            os.remove(self.db_path)
        except OSError:
            pass
        # Leave the module in its no-demo state for whichever test file runs next.
        import accounts
        importlib.reload(accounts)

    def load(self, email=DEMO_EMAIL, password=DEMO_PASSWORD):
        if email is None:
            os.environ.pop("DEMO_ACCOUNT_EMAIL", None)
        else:
            os.environ["DEMO_ACCOUNT_EMAIL"] = email
        if password is None:
            os.environ.pop("DEMO_ACCOUNT_PASSWORD", None)
        else:
            os.environ["DEMO_ACCOUNT_PASSWORD"] = password

        import accounts
        importlib.reload(accounts)
        self.accounts = accounts
        accounts.init_db()

        from flask import Flask
        app = Flask(__name__)
        app.register_blueprint(accounts.accounts_bp)
        self.client = app.test_client()

    def login(self, email=DEMO_EMAIL, password=DEMO_PASSWORD):
        return self.client.post("/auth/login", json={"email": email, "password": password})

    def test_demo_account_exists_after_startup(self):
        self.load()
        resp = self.login()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["user"]["email"], DEMO_EMAIL)

    def test_login_is_case_insensitive_for_demo_email(self):
        self.load()
        self.assertEqual(self.login(email="DEMO@Example.com").status_code, 200)

    def test_wrong_password_still_rejected(self):
        self.load()
        self.assertEqual(self.login(password="not-the-password").status_code, 401)

    def test_demo_account_recreated_after_wipe(self):
        self.load()
        import sqlite3
        conn = sqlite3.connect(self.db_path)
        conn.execute("DELETE FROM users")
        conn.commit()
        conn.close()
        self.assertEqual(self.login().status_code, 200)

    def test_demo_account_recreated_after_reviewer_deletes_it(self):
        self.load()
        token = self.login().get_json()["token"]
        resp = self.client.delete("/auth/account", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.login().status_code, 200)

    def test_password_reset_to_configured_value_if_changed(self):
        self.load(password="old-password-123")
        self.load(password=DEMO_PASSWORD)  # same DB file, new configured password
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.login(password="old-password-123").status_code, 401)

    def test_no_env_means_no_demo_account(self):
        self.load(email=None, password=None)
        self.assertEqual(self.login().status_code, 401)

    def test_invalid_config_does_not_crash_startup(self):
        self.load(password="short")  # below the 8-char minimum
        self.assertEqual(self.login(password="short").status_code, 401)
        # Normal signups still work.
        resp = self.client.post(
            "/auth/signup",
            json={"name": "Someone", "email": "someone@example.com", "password": "correcthorse"},
        )
        self.assertEqual(resp.status_code, 201)

    def test_login_for_other_emails_never_creates_demo_account(self):
        self.load()
        import sqlite3
        conn = sqlite3.connect(self.db_path)
        conn.execute("DELETE FROM users")
        conn.commit()
        conn.close()
        self.client.post("/auth/login", json={"email": "other@example.com", "password": "whatever123"})
        conn = sqlite3.connect(self.db_path)
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        conn.close()
        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
