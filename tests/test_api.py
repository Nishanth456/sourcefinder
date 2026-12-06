"""API contract tests for Reality Check Engine FastAPI routes."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from reality_check.main import create_app
from reality_check.settings import Settings


class ApiTests(unittest.TestCase):
    def test_health_and_run_creation_preserves_exact_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            cfg = Settings(
                google_api_key="",
                tinyfish_api_key="",
                database_url=f"sqlite:///{db_path.as_posix()}",
                tinyfish_auto_start_proxy=False,
            )
            app = create_app(cfg)
            with TestClient(app) as client:
                health = client.get("/api/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json(), {"status": "ok"})

                missing = client.get("/api/research-runs/doesnotexist")
                self.assertEqual(missing.status_code, 404)

                exact_claim = "Banglore is the next silicon valley"
                created = client.post(
                    "/api/research-runs",
                    json={"original_claim": exact_claim, "research_mode": "deep"},
                )
                self.assertEqual(created.status_code, 202)
                body = created.json()
                self.assertEqual(body["original_claim"], exact_claim)

                run_id = body["run_id"]
                fetched = client.get(f"/api/research-runs/{run_id}")
                self.assertEqual(fetched.status_code, 200)
                self.assertEqual(fetched.json()["original_claim"], exact_claim)
                self.assertEqual(fetched.json()["research_mode"], "deep")


if __name__ == "__main__":
    unittest.main()
