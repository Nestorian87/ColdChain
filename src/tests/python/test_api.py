import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


@unittest.skipUnless(os.getenv("DATABASE_URL"), "API integration requires the Docker PostgreSQL service")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg.conninfo import make_conninfo

        from coldchain.adapters.postgres import PostgresOracleStorage
        from coldchain.adapters.replay_fixture import DEMO_START, REGISTRY
        from coldchain.adapters.scenario_runner import ReplayScenarios
        from coldchain.adapters.simulated_chain import SimulatedChain
        from coldchain.api.app import create_app
        from coldchain.api.views import ShipmentViews
        from coldchain.shipments.domain import ShipmentRef

        base = os.environ["DATABASE_URL"]
        schema = f"api_test_{uuid4().hex}"
        with psycopg.connect(base) as connection:
            connection.execute(f"CREATE SCHEMA {schema}")

        def cleanup():
            with psycopg.connect(base) as connection:
                connection.execute(f"DROP SCHEMA {schema} CASCADE")
        cls.addClassCleanup(cleanup)

        dsn = make_conninfo(base, options=f"-c search_path={schema}")
        storage = PostgresOracleStorage(dsn)
        chain = SimulatedChain(dsn, lambda: DEMO_START)
        storage.initialize()
        chain.initialize()
        model_dir = Path(os.getenv("COLDCHAIN_TEST_MODEL_DIR", "artifacts/lr3"))
        runner = ReplayScenarios(dsn, storage, model_dir, Path("data/raw/telemetry.csv"))
        first = ShipmentRef(31337, REGISTRY, 1)
        runner.advance(first, 12)
        runner.advance(first, 24)
        views = ShipmentViews(31337, REGISTRY, chain, storage, chain.registered_manifest, model_dir)
        cls.app = create_app(views, runner.advance, "test-session-key")
        cls.client_type = TestClient

    def setUp(self):
        self.client = self.client_type(self.app)
        self.addCleanup(self.client.close)

    def login(self, role="buyer"):
        response = self.client.post("/api/session", json={"role": role})
        self.assertEqual(response.status_code, 200)
        return response

    def test_health(self):
        self.assertEqual(self.client.get("/api/health").json()["chainId"], 31337)

    def test_openapi_documents_proof_upload(self):
        spec = self.client.get("/api/openapi.json").json()
        path = spec["paths"]["/api/shipments/{shipment_id}/proof/verify"]["post"]
        self.assertIn("application/octet-stream", path["requestBody"]["content"])

    def test_anonymous_access_is_denied(self):
        self.assertEqual(self.client.get("/api/shipments").status_code, 401)

    def test_role_session_is_httponly_and_can_be_closed(self):
        result = self.login()
        self.assertIn("HttpOnly", result.headers["set-cookie"])
        self.assertEqual(self.client.get("/api/session").json(), {"role": "buyer"})
        self.assertEqual(self.client.delete("/api/session").status_code, 204)
        self.assertEqual(self.client.get("/api/session").status_code, 401)

    def test_forged_role_is_denied(self):
        token = self.login().cookies["coldchain_session"]
        self.client.cookies.set("coldchain_session", token.replace("buyer", "carrier", 1), domain="testserver.local", path="/")
        self.assertEqual(self.client.get("/api/session").status_code, 401)

    def test_unsupported_role_is_rejected(self):
        self.assertEqual(self.client.post("/api/session", json={"role": "admin"}).status_code, 422)

    def test_buyer_cannot_start_replay(self):
        self.login()
        self.assertEqual(self.client.post("/api/shipments/1/replay/12").status_code, 403)

    def test_list_and_unknown_shipment(self):
        self.login()
        items = self.client.get("/api/shipments").json()
        self.assertEqual([item["shipmentId"] for item in items], ["1", "2"])
        self.assertEqual(self.client.get("/api/shipments/3").status_code, 404)

    def test_confirmed_forecast_has_factors_and_version(self):
        self.login()
        response = self.client.get("/api/shipments/1")
        self.assertEqual(response.status_code, 200)
        value = response.json()
        self.assertEqual(value["packetCount"], 24)
        forecast = value["forecast"]
        self.assertEqual(forecast["status"], "confirmed")
        self.assertIsInstance(forecast["scoreBps"], int)
        self.assertTrue(forecast["modelVersion"])
        self.assertEqual(len(forecast["factors"]), 3)

    def test_confirmed_forecast_survives_missing_explanation_artifacts(self):
        self.login()
        with patch("coldchain.api.views.ModelRelease", side_effect=FileNotFoundError):
            response = self.client.get("/api/shipments/1")
        self.assertEqual(response.status_code, 200)
        forecast = response.json()["forecast"]
        self.assertEqual(forecast["status"], "confirmed")
        self.assertIsInstance(forecast["scoreBps"], int)
        self.assertEqual(forecast["factors"], [])
        self.assertEqual(forecast["detail"], "EXPLANATION_UNAVAILABLE")

    def test_temperature_uses_committed_measurements_and_preserves_gaps(self):
        path = "/api/shipments/1/temperature"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.login()
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual((data["minimumC"], data["maximumC"], data["forecastMinute"]), (2, 8, 720))
        self.assertEqual(len(data["readings"]), 144)
        self.assertIn(None, data["readings"])

    def test_audit_and_transaction_details(self):
        self.login()
        audit = self.client.get("/api/shipments/1/audit").json()
        self.assertEqual(len(audit), 26)
        self.assertTrue(all(event["simulated"] for event in audit))
        forecast = audit[12]
        path = "/api/shipments/1/audit/" + forecast["transactionHash"]
        self.assertEqual(self.client.get(path).json(), forecast)
        self.assertEqual(self.client.get("/api/shipments/1/audit/invalid").status_code, 404)

    def test_original_proof_verifies(self):
        self.login()
        proof = self.client.get("/api/shipments/1/proof")
        self.assertEqual(proof.status_code, 200)
        self.assertIn("attachment", proof.headers["content-disposition"])
        response = self.client.post(
            "/api/shipments/1/proof/verify", content=proof.content,
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(response.json()["packets"], 24)
        self.assertEqual(self.client.post("/api/shipments/1/proof/verify").json()["status"], "verified")

    def test_tampered_and_empty_files_are_rejected(self):
        self.login()
        for body in (b"{}", b""):
            with self.subTest(body=body):
                response = self.client.post(
                    "/api/shipments/1/proof/verify", content=body,
                    headers={"Content-Type": "application/octet-stream"},
                )
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["detail"], "INTEGRITY_MISMATCH")

    def test_carrier_replays_missing_data_scenario(self):
        self.login("carrier")
        self.assertEqual(self.client.get("/api/shipments/2/proof").status_code, 404)
        self.assertEqual(self.client.post("/api/shipments/2/replay/24").status_code, 409)
        result = self.client.post("/api/shipments/2/replay/12")
        self.assertEqual(result.json()["status"], "skipped_insufficient_data")
        first_window = self.client.get("/api/shipments/2").json()
        self.assertEqual(first_window["forecast"]["status"], "skipped_insufficient_data")
        self.assertEqual(first_window["packetCount"], 12)
        temperature = self.client.get("/api/shipments/2/temperature").json()
        self.assertIsNone(temperature["forecastMinute"])
        self.assertEqual(len(temperature["readings"]), 72)
        self.assertEqual(temperature["readings"][10:19], [None] * 9)
        result = self.client.post("/api/shipments/2/replay/24")
        self.assertEqual(result.json()["status"], "confirmed")
        data = self.client.get("/api/shipments/2").json()
        self.assertIsNone(data["forecast"]["scoreBps"])
        self.assertTrue(data["proofHash"])
        self.assertEqual(len(self.client.get("/api/shipments/2/audit").json()), 25)
