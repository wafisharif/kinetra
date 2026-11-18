"""Tests for in-app account deletion (DELETE /auth/account).

Required by App Store Review Guideline 5.1.1(v): an app that offers account
creation must let people delete that account from inside the app. Same
fresh-DB-per-test setup as test_sync.py, since deletion has to clean up
both accounts.py's users table and sync.py's sync_data table (one shared
SQLite file).
"""
import os
import sqlite3
import tempfile
import unittest

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unittest-only")


class AccountDeletionTestCase(unittest.TestCase):
    def setUp(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        os.environ["ACCOUNTS_DB_PATH"] = path
        self.db_path = path

        import importlib
        import accounts as accounts_module
        importlib.reload(accounts_module)
        self.accounts = accounts_module
        self.accounts.init_db()

        import sync as sync_module
        importlib.reload(sync_module)
        self.sync = sync_module
        self.sync.init_sync_db()

        from flask import Flask
        app = Flask(__name__)
        app.register_blueprint(self.accounts.accounts_bp)
        app.register_blueprint(self.sync.sync_bp)
        self.client = app.test_client()

    def tearDown(self):
        try:
            os.remove(self.db_path)
        except OSError:
            pass

    def signup(self, email="delete@example.com", password="correcthorse"):
        resp = self.client.post(
            "/auth/signup",
            json={"name": "Delete Test", "email": email, "password": password},
        )
        data = resp.get_json()
        return data["token"], data["user"]["id"]

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def count_rows(self, table, user_column, user_id):
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {user_column} = ?", (user_id,)
            ).fetchone()[0]
        finally:
            conn.close()

    def push_sample(self, token):
        return self.client.post(
            "/sync",
            json={
                "sessions": [{"id": "s1"}],
                "checkins": [{"id": "c1"}],
                "calibration": {"left": None, "right": None},
            },
            headers=self.auth(token),
        )

    def test_delete_requires_token(self):
        resp = self.client.delete("/auth/account")
        self.assertEqual(resp.status_code, 401)

    def test_delete_rejects_garbage_token(self):
        resp = self.client.delete("/auth/account", headers=self.auth("not-a-real-token"))
        self.assertEqual(resp.status_code, 401)

    def test_delete_removes_account_and_synced_data(self):
        token, user_id = self.signup()
        self.assertEqual(self.push_sample(token).status_code, 200)
        self.assertEqual(self.count_rows("users", "id", user_id), 1)
        self.assertEqual(self.count_rows("sync_data", "user_id", user_id), 1)

        resp = self.client.delete("/auth/account", headers=self.auth(token))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["deleted"])

        self.assertEqual(self.count_rows("users", "id", user_id), 0)
        self.assertEqual(self.count_rows("sync_data", "user_id", user_id), 0)

    def test_deleted_account_cannot_sign_in_or_use_old_token(self):
        token, _ = self.signup(email="gone@example.com")
        self.client.delete("/auth/account", headers=self.auth(token))

        login = self.client.post(
            "/auth/login", json={"email": "gone@example.com", "password": "correcthorse"}
        )
        self.assertEqual(login.status_code, 401)
        self.assertEqual(self.client.get("/auth/me", headers=self.auth(token)).status_code, 401)
        # The old token must not be able to recreate synced data for a
        # deleted account.
        self.assertEqual(self.push_sample(token).status_code, 401)

    def test_deleting_twice_returns_404(self):
        token, _ = self.signup()
        self.assertEqual(self.client.delete("/auth/account", headers=self.auth(token)).status_code, 200)
        self.assertEqual(self.client.delete("/auth/account", headers=self.auth(token)).status_code, 404)

    def test_delete_only_affects_the_signed_in_account(self):
        token_a, id_a = self.signup(email="a@example.com")
        token_b, id_b = self.signup(email="b@example.com")
        self.push_sample(token_a)
        self.push_sample(token_b)

        self.client.delete("/auth/account", headers=self.auth(token_a))

        self.assertEqual(self.count_rows("users", "id", id_b), 1)
        self.assertEqual(self.count_rows("sync_data", "user_id", id_b), 1)
        self.assertEqual(self.client.get("/sync", headers=self.auth(token_b)).status_code, 200)

    def test_email_can_be_reused_after_deletion(self):
        token, _ = self.signup(email="reuse@example.com")
        self.client.delete("/auth/account", headers=self.auth(token))
        resp = self.client.post(
            "/auth/signup",
            json={"name": "New Person", "email": "reuse@example.com", "password": "correcthorse"},
        )
        self.assertEqual(resp.status_code, 201)

    def test_delete_works_without_sync_table(self):
        # A deployment that never registered the sync blueprint has no
        # sync_data table; deletion must still work.
        conn = sqlite3.connect(self.db_path)
        conn.execute("DROP TABLE sync_data")
        conn.commit()
        conn.close()

        token, user_id = self.signup(email="nosync@example.com")
        resp = self.client.delete("/auth/account", headers=self.auth(token))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.count_rows("users", "id", user_id), 0)


if __name__ == "__main__":
    unittest.main()
