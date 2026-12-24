import itertools
import random
import unittest
from unittest.mock import patch

from app.services.pcmc_ai_explainer import PCMCAIExplainer
from app.services.pcmc_optimizer import _flood_score, _select_pareto_candidates, generate_candidates


class TestParkCandidates(unittest.TestCase):
    def parks(self, **kwargs):
        species = {"id": "banyan", "name": "Banyan", "db_id": "1"}
        with patch("app.services.pcmc_optimizer.load_tree_species_catalog", return_value=[species]):
            return generate_candidates("park", 0, 100, None, **kwargs)

    def test_default_areas(self):
        self.assertEqual(sorted(p["area_hectares"] for p in self.parks()), [1.5, 2.5, 3.5])

    def test_designs_scale_to_site(self):
        for area in (0.75, 2.5, 7.0):
            with self.subTest(area=area):
                parks = self.parks(area_hectares=area)
                sizes = sorted(p["area_hectares"] for p in parks)
                self.assertEqual(len(set(sizes)), 3)
                self.assertEqual(sizes[-1], area)
                for park in parks:
                    size = park["area_hectares"]
                    self.assertTrue(0 < size <= area)
                    self.assertEqual(park["trees_count"], int(size * 140))

    def test_invalid_area(self):
        for area in (0, -1, float("nan"), float("inf")):
            with self.subTest(area=area), self.assertRaisesRegex(ValueError, "area_hectares"):
                self.parks(area_hectares=area)


def design(title, cost, flood, heat, traffic=0, score=0.5):
    return {
        "design_title": title,
        "estimated_cost_crores": cost,
        "flood_risk_change_pct": flood,
        "heat_reduction_c": heat,
        "traffic_change_pct": traffic,
        "score": score,
    }


class TestParetoSelection(unittest.TestCase):
    def test_dominated_candidate_cannot_win_even_with_highest_score(self):
        better = design("Better", 4, -10, 2, 5, 0.1)
        worse = design("Worse", 4, -5, 2, 5, 0.99)
        self.assertEqual(
            [c["design_title"] for c in _select_pareto_candidates([worse, better])],
            ["Better"],
        )

    def test_signed_flood_traffic_and_heat_directions(self):
        good = design("Good", 5, -2, 1, 10)
        worse = [
            design("Adverse flood", 5, 2, 1, 10),
            design("Less cooling", 5, -2, -1, 10),
            design("Less traffic capacity", 5, -2, 1, -10),
            design("Higher cost", 6, -2, 1, 10),
        ]
        self.assertEqual(
            [c["design_title"] for c in _select_pareto_candidates([*worse, good])],
            ["Good"],
        )
        self.assertEqual(_flood_score(5, 10), 0)
        self.assertEqual(_flood_score(-5, 10), 0.5)
        self.assertEqual(_flood_score(-20, 10), 1)

    def test_distinct_conflicting_tradeoffs_and_equal_scores(self):
        low_cost = design("Cheap", 1, -2, 0.2)
        low_flood = design("Flood", 5, -20, 0.4)
        high_heat = design("Heat", 5, -3, 3)
        for permutation in itertools.permutations([low_cost, low_flood, high_heat]):
            result = _select_pareto_candidates(list(permutation))
            self.assertEqual([c["design_title"] for c in result], ["Cheap", "Flood", "Heat"])
            self.assertTrue(all(c["pareto"]["frontier_size"] == 3 for c in result))
            self.assertEqual(result[1]["pareto"]["deltas_vs_recommended"], {
                "estimated_cost_crores": 4,
                "flood_risk_change_pct": -18,
                "heat_reduction_c": 0.2,
                "traffic_change_pct": 0,
            })

    def test_equal_vectors_pick_best_score_then_stable_title(self):
        a = design("A", 5, -1, 2, score=0.4)
        b = design("B", 5, -1, 2, score=0.5)
        c = design("C", 5, -1, 2, score=0.5)
        for permutation in itertools.permutations([a, b, c]):
            result = _select_pareto_candidates(list(permutation))
            self.assertEqual([row["design_title"] for row in result], ["B"])
            self.assertEqual(result[0]["pareto"]["frontier_size"], 1)

    def test_equal_titles_and_scores_use_stable_design_parameters(self):
        a = {**design("Design", 5, -1, 2), "tree_species": "A"}
        b = {**a, "tree_species": "B"}
        self.assertEqual(_select_pareto_candidates([a, b]), _select_pareto_candidates([b, a]))
        self.assertEqual(_select_pareto_candidates([a, b])[0]["tree_species"], "A")

    def test_missing_or_nonfinite_objectives_are_not_certified(self):
        good = design("Complete", 5, -2, 1)
        for field in ("estimated_cost_crores", "flood_risk_change_pct",
                      "heat_reduction_c", "traffic_change_pct"):
            missing = {**good, "design_title": "Missing"}
            del missing[field]
            invalid = [missing]
            for value in (None, float("nan"), float("inf"), -float("inf"), True, "0"):
                invalid.append({**good, field: value, "design_title": "Invalid"})
            with self.subTest(field=field):
                self.assertEqual(_select_pareto_candidates(invalid), [])
                rows = _select_pareto_candidates([*invalid, good])
                self.assertEqual([c["design_title"] for c in rows], ["Complete"])
        self.assertEqual(_select_pareto_candidates([]), [])

    def test_diversity_keeps_best_and_distant_tradeoffs(self):
        # Every point trades cost against cooling. The next two weighted
        # scores cluster near the recommendation; two farther points matter.
        candidates = [
            design("Recommended", 1, -5, 1, score=0.99),
            design("Near 1", 1.1, -5, 1.1, score=0.98),
            design("Near 2", 1.2, -5, 1.2, score=0.97),
            design("Middle", 5, -5, 5, score=0.7),
            design("Extreme", 9, -5, 9, score=0.6),
        ]
        result = _select_pareto_candidates(candidates)
        self.assertEqual([c["design_title"] for c in result], ["Recommended", "Middle", "Extreme"])
        self.assertTrue(all(c["pareto"]["frontier_size"] == 5 for c in result))
        self.assertEqual(result, _select_pareto_candidates(list(reversed(candidates))))
        self.assertTrue(all("pareto" not in c for c in candidates))
        self.assertEqual(_select_pareto_candidates(candidates, limit=0), [])

    def test_frontier_matches_independent_exhaustive_oracle(self):
        rng = random.Random(52)
        for _ in range(40):
            candidates = [
                design(str(i), rng.randrange(1, 10), rng.randrange(-10, 6),
                       rng.randrange(-2, 5), rng.randrange(-5, 10), rng.random())
                for i in range(20)
            ]
            def vector(row):
                return (row["estimated_cost_crores"], row["flood_risk_change_pct"],
                        -row["heat_reduction_c"], -row["traffic_change_pct"])
            expected = set()
            for candidate in candidates:
                a = vector(candidate)
                if not any(
                    all(bv <= av for av, bv in zip(a, b)) and b != a
                    for b in map(vector, candidates)
                ):
                    expected.add(a)
            full_frontier = _select_pareto_candidates(candidates, limit=len(candidates))
            self.assertEqual({vector(c) for c in full_frontier}, expected)
            self.assertEqual(len(full_frontier), len(expected))
            shortlist = _select_pareto_candidates(candidates)
            self.assertEqual(shortlist[0], full_frontier[0])
            self.assertTrue(all(vector(c) in expected for c in shortlist))
            shuffled = candidates[:]
            rng.shuffle(shuffled)
            self.assertEqual(shortlist, _select_pareto_candidates(shuffled))

    def test_explainer_includes_frontier_and_signed_tradeoffs(self):
        rows = _select_pareto_candidates([
            design("Budget", 2, -1, 1, score=0.8),
            design("Flood", 3, -5, 0.5, score=0.7),
        ])
        explainer = PCMCAIExplainer()
        recommended = explainer.explain_candidate(rows[0], "drainage", "Test", 10, 1, True)
        alternative = explainer.explain_candidate(rows[1], "drainage", "Test", 10, 2, False)
        self.assertIn("one of 2 distinct", recommended)
        self.assertIn("Highest weighted score", recommended)
        self.assertIn("cost +1.00 Cr", alternative)
        self.assertIn("flood risk change -4.0 percentage points", alternative)
        self.assertIn("cooling -0.50 °C", alternative)
        self.assertIn("Selected 2 of 2", explainer.generate_summary(rows, "drainage", "Test", 10))
        self.assertNotIn("top-ranked", explainer.generate_summary([], "drainage", "Test", 10))

    def test_all_project_generators_report_frontier_metadata(self):
        species = {"id": "banyan", "name": "Banyan", "db_id": "1",
                   "cost_per_sapling": 2500.0, "canopy_radius_m": 8.0,
                   "co2_kg_yr": 22.0, "heat_factor": 0.8,
                   "suitable_for_roads": True, "suitable_for_metro": True}
        for project in ("road", "metro", "drainage", "park", "bridge", "water_line", "campus"):
            with self.subTest(project=project), patch(
                "app.services.pcmc_optimizer.load_tree_species_catalog", return_value=[species]
            ):
                rows = generate_candidates(project, 2, 500, None)
                self.assertTrue(1 <= len(rows) <= 3)
                self.assertEqual([r["score"] for r in rows],
                                 sorted((r["score"] for r in rows), reverse=True))
                self.assertTrue(all(r["pareto"]["is_optimal"] for r in rows))
                self.assertTrue(all(r["pareto"]["frontier_size"] >= len(rows) for r in rows))
