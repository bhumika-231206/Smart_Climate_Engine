import sys
import types
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

try:
    import langgraph  # noqa: F401
except ImportError:
    _stub = types.ModuleType("app.services.pcmc_langgraph_workflow")
    _stub.run_pipeline = MagicMock()
    sys.modules.setdefault("app.services.pcmc_langgraph_workflow", _stub)

from app.api.routes.pcmc_infra import router

_app = FastAPI()
_app.include_router(router)
_client = TestClient(_app)

_SPECIES = [
    {
        "id": "banyan",
        "name": "Banyan",
        "db_id": "1",
        "species_name": "Banyan",
        "local_name": "Vad",
        "cost_per_sapling": 2500.0,
        "canopy_radius_m": 8.0,
        "heat_factor": 0.8,
        "co2_kg_yr": 22.0,
        "water_lt_day": 15.0,
        "suitable_for_roads": True,
        "suitable_for_metro": True,
        "native_to_maharashtra": True,
    }
]


class TestSimulateCandidates(unittest.TestCase):
    def _post(self, payload: dict):
        explainer = MagicMock()
        explainer.explain_candidate.return_value = "test brief"
        with (
            patch("app.services.pcmc_optimizer.load_tree_species_catalog", return_value=_SPECIES),
            patch("app.api.routes.pcmc_infra.load_tree_species_catalog", return_value=_SPECIES, create=True),
            patch("app.api.routes.pcmc_infra.get_explainer", return_value=explainer),
        ):
            return _client.post("/api/v1/infra/simulate", json=payload)

    def test_invalid_park_areas_return_422(self):
        for bad_area in (0, -1, "NaN", "Infinity", True, False, "abc"):
            with self.subTest(area_hectares=bad_area):
                resp = self._post({"project_type": "park", "length_km": 0, "area_hectares": bad_area})
                self.assertEqual(resp.status_code, 422)

    def test_valid_park_areas_succeed(self):
        for area in (0.75, 2.5, 7):
            with self.subTest(area_hectares=area):
                resp = self._post({"project_type": "park", "length_km": 0, "area_hectares": area})
                self.assertEqual(resp.status_code, 200)
                candidates = resp.json()["data"]["candidates"]
                self.assertEqual(max(c["area_hectares"] for c in candidates), float(area))

    def test_omitted_park_area_uses_defaults(self):
        resp = self._post({"project_type": "park", "length_km": 0})
        self.assertEqual(resp.status_code, 200)
        candidates = resp.json()["data"]["candidates"]
        self.assertEqual(sorted(c["area_hectares"] for c in candidates), [1.5, 2.5, 3.5])

    def test_road_request_preserves_existing_behavior(self):
        resp = self._post({"project_type": "road", "length_km": 2.0})
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(resp.json()["data"]["count"], 0)

    def test_drainage_excludes_dominated_design_and_reports_tradeoffs(self):
        # Real optimizer and explainer; only the database catalog is substituted.
        with patch("app.services.pcmc_optimizer.load_tree_species_catalog", return_value=_SPECIES):
            resp = _client.post("/api/v1/infra/simulate", json={"project_type": "drainage", "length_km": 2.0})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        candidates = data["candidates"]
        self.assertEqual(data["count"], 2)
        self.assertEqual(len(candidates), 2)
        self.assertNotIn("Smart Telemetry Hybrid Drainage Network",
                         [c["design_title"] for c in candidates])
        self.assertTrue(candidates[0]["is_recommended"])
        self.assertIn("Pareto frontier", candidates[0]["brief"])
        self.assertIn("Differences vs recommended design", candidates[1]["brief"])
        for candidate in candidates:
            self.assertTrue(candidate["pareto"]["is_optimal"])
            self.assertEqual(candidate["pareto"]["frontier_size"], 2)
            deltas = candidate["pareto"]["deltas_vs_recommended"]
            self.assertEqual(set(deltas), {"estimated_cost_crores", "flood_risk_change_pct",
                                           "heat_reduction_c", "traffic_change_pct"})
            for field, delta in deltas.items():
                self.assertAlmostEqual(delta, candidate[field] - candidates[0][field])
