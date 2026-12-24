"""
PCMC Multi-Objective Optimizer
Generates Pareto-optimal design candidates calibrated with infrastructure.tree_species from PostgreSQL.
"""
import json
import math
from typing import Any, Dict, List, Optional
from app.db import query_all
from .pcmc_estimator import get_estimator


def load_tree_species_catalog() -> List[Dict[str, Any]]:
    """Fetch tree species catalog from PostgreSQL infrastructure.tree_species."""
    rows = query_all(
        """
        SELECT
            id::text AS db_id,
            species_name,
            local_name,
            cost_per_sapling_inr::float AS cost_per_sapling,
            mature_canopy_radius_m::float AS canopy_radius_m,
            heat_reduction_factor::float AS heat_factor,
            co2_sequestration_kg_per_yr::float AS co2_kg_yr,
            water_requirement_lt_per_day::float AS water_lt_day,
            suitable_for_roads,
            suitable_for_metro,
            native_to_maharashtra
        FROM infrastructure.tree_species
        ORDER BY heat_reduction_factor DESC
        """
    )
    catalog = []
    for r in rows:
        short_name = (r.get("local_name") or r["species_name"]).split("/")[0].strip()
        slug = short_name.lower().replace(" ", "_")
        catalog.append(
            {
                "id": slug,
                "db_id": r["db_id"],
                "name": short_name,
                "scientific_name": r["species_name"],
                "local_name": r["local_name"],
                "cost_per_sapling": r["cost_per_sapling"],
                "canopy_radius_m": r["canopy_radius_m"],
                "heat_factor": r["heat_factor"],
                "co2_kg_yr": r["co2_kg_yr"],
                "water_lt_day": r["water_lt_day"],
                "suitable_for_roads": r["suitable_for_roads"],
                "suitable_for_metro": r["suitable_for_metro"],
                "native_to_maharashtra": r["native_to_maharashtra"],
            }
        )
    return catalog


def _find_species(catalog: List[Dict[str, Any]], query: Optional[str]) -> Dict[str, Any]:
    if not catalog:
        raise RuntimeError("No tree species rows found in infrastructure.tree_species")
    if query:
        q = query.lower().strip()
        for sp in catalog:
            if q == sp["id"] or q in sp["name"].lower() or q in (sp.get("scientific_name") or "").lower():
                return sp
    return catalog[0]


# Compare engineering estimates directly, not the normalized priority scores.
# Multipliers convert each field to a minimization objective.
_PARETO_OBJECTIVES = (
    ("estimated_cost_crores", 1),
    ("flood_risk_change_pct", 1),  # negative = reduction; positive = adverse impact
    ("heat_reduction_c", -1),
    ("traffic_change_pct", -1),
)


def _objective_vector(candidate: dict) -> Optional[tuple]:
    values = []
    for field, direction in _PARETO_OBJECTIVES:
        value = candidate.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None
        values.append(direction * value)
    return tuple(values)


def _dominates(a: tuple, b: tuple) -> bool:
    return all(x <= y for x, y in zip(a, b)) and any(x < y for x, y in zip(a, b))


def _ranking_key(candidate: dict) -> tuple:
    score = candidate.get("score")
    if not isinstance(score, (int, float)) or not math.isfinite(score):
        score = -math.inf
    # Stable ties even when the same designs arrive in a different order.
    return (-score, str(candidate.get("design_title", "")), json.dumps(candidate, sort_keys=True))


def _select_pareto_candidates(candidates: List[dict], limit: int = 3) -> List[dict]:
    """Select distinct nondominated objective vectors, then diversify the shortlist.

    Incomplete/non-finite objective rows cannot be certified as Pareto-optimal.
    Equal vectors represent the same trade-off; keep the best-ranked design.
    """
    if limit <= 0:
        return []

    by_vector = {}
    for candidate in candidates:
        vector = _objective_vector(candidate)
        if vector is None:
            continue
        previous = by_vector.get(vector)
        if previous is None or _ranking_key(candidate) < _ranking_key(previous):
            by_vector[vector] = candidate

    frontier = [
        (vector, candidate)
        for vector, candidate in by_vector.items()
        if not any(_dominates(other, vector) for other in by_vector)
    ]
    if not frontier:
        return []

    frontier.sort(key=lambda item: _ranking_key(item[1]))
    # The highest weighted score remains the recommendation. Fill the remaining
    # slots by maximin distance over normalized objectives to expose trade-offs.
    dimensions = list(zip(*(vector for vector, _ in frontier)))
    ranges = [max(values) - min(values) for values in dimensions]

    def distance(a: tuple, b: tuple) -> float:
        return sum(((x - y) / span) ** 2 for x, y, span in zip(a, b, ranges) if span)

    selected = [frontier[0]]
    remaining = frontier[1:]
    while remaining and len(selected) < limit:
        # remaining is in weighted-rank order: max() keeps the first on ties.
        best = max(remaining, key=lambda item: min(distance(item[0], vector) for vector, _ in selected))
        selected.append(best)
        remaining.remove(best)

    selected.sort(key=lambda item: _ranking_key(item[1]))
    recommended = selected[0][1]
    return [
        {
            **candidate,
            "pareto": {
                "is_optimal": True,
                "frontier_size": len(frontier),
                "deltas_vs_recommended": {
                    field: round(candidate[field] - recommended[field], 6)
                    for field, _ in _PARETO_OBJECTIVES
                },
            },
        }
        for _, candidate in selected
    ]


def _flood_score(change_pct: float, scale: float) -> float:
    """Flood risk increases must not earn a positive mitigation score."""
    return max(0.0, min(1.0, -change_pct / scale))


def generate_candidates(
    project_type: str,
    length_km: float,
    budget_crores: float,
    deadline_months: Optional[int],
    priority_flood: float = 0.25,
    priority_heat: float = 0.25,
    priority_traffic: float = 0.25,
    priority_cost: float = 0.25,
    green_infra_requested: bool = True,
    road_width_target_m: Optional[float] = None,
    tree_strip_width_m: Optional[float] = None,
    permeable_paving_pct: Optional[float] = None,
    tree_species: Optional[str] = None,
    area_hectares: Optional[float] = None,
    spatial_form: str = "corridor",
) -> List[dict]:
    """
    Generate up to three distinct Pareto-optimal designs, ranked by weighted score.
    """
    if project_type == "park" and area_hectares is not None:
        if not math.isfinite(area_hectares) or area_hectares <= 0:
            raise ValueError("area_hectares must be a positive finite number")

    estimator = get_estimator()
    catalog = load_tree_species_catalog()
    candidates: List[dict] = []

    if project_type == "road":
        width_options = [2.0, 4.0, 6.0] if not road_width_target_m else [float(road_width_target_m)]
        if tree_strip_width_m is not None:
            strip_options = [float(tree_strip_width_m)]
        else:
            strip_options = [1.5, 2.0, 3.0] if green_infra_requested else [0.0]

        if permeable_paving_pct is not None:
            perm_options = [float(permeable_paving_pct)]
        else:
            perm_options = [20.0, 35.0, 50.0]

        road_species = [s for s in catalog if s.get("suitable_for_roads")] or catalog
        selected_sp = _find_species(road_species, tree_species) if tree_species else None

        for w in width_options:
            for strip in strip_options:
                for perm in perm_options:
                    sp = selected_sp or (road_species[0] if strip >= 2.5 else road_species[min(1, len(road_species) - 1)])
                    result = estimator.estimate_road(
                        length_km=length_km,
                        width_increase_m=w,
                        tree_strip_width_m=strip,
                        tree_cost_per_sapling=sp["cost_per_sapling"],
                        mature_canopy_radius_m=sp["canopy_radius_m"],
                        co2_kg_per_yr=sp["co2_kg_yr"],
                        heat_reduction_factor=sp["heat_factor"],
                        permeable_paving_pct=perm,
                        budget_crores=budget_crores,
                    )

                    if budget_crores and result["estimated_cost_crores"] > budget_crores * 1.15 and len(width_options) > 1:
                        continue

                    cost_norm = max(0.0, 1.0 - result["estimated_cost_crores"] / max(1.0, budget_crores))
                    heat_norm = min(1.0, result["heat_reduction_c"] / 2.4)
                    traffic_norm = min(1.0, result["traffic_change_pct"] / 48.0)
                    flood_norm = _flood_score(result["flood_risk_change_pct"], 10.0)

                    score = round(
                        priority_cost * cost_norm
                        + priority_heat * heat_norm
                        + priority_traffic * traffic_norm
                        + priority_flood * flood_norm,
                        3,
                    )

                    title_parts = []
                    if perm >= 35 and strip >= 2.5:
                        title_parts.append("Integrated Climate-Resilient Corridor")
                    elif sp.get("native_to_maharashtra"):
                        title_parts.append(f"Native {sp['name']} Eco-Corridor")
                    else:
                        title_parts.append(f"Balanced +{w:g}m Carriageway Design")

                    candidates.append(
                        {
                            "design_title": title_parts[0],
                            "road_width_increase_m": w,
                            "tree_strip_width_m": strip,
                            "tree_species": sp["name"],
                            "tree_species_id": sp["db_id"],
                            "permeable_paving_pct": perm,
                            "score": score,
                            "cost_score": round(cost_norm, 3),
                            "heat_score": round(heat_norm, 3),
                            "traffic_score": round(traffic_norm, 3),
                            "flood_score": round(flood_norm, 3),
                            **result,
                        }
                    )

    elif project_type == "metro":
        phased_len = min(length_km, max(1.5, round((budget_crores * 0.9) / 135.0, 1))) if budget_crores else length_km
        configs = [
            {
                "name": "Climate-Resilient Green Metro Corridor",
                "len": phased_len,
                "stations": max(2, int(phased_len * 0.8)),
                "type": "elevated",
                "green_surcharge": 6.0,
            },
            {
                "name": "Phase-1 Core Corridor (Budget Optimized)",
                "len": phased_len,
                "stations": max(2, int(phased_len * 0.8)),
                "type": "elevated",
            },
            {
                "name": "Full Corridor Elevated Alignment",
                "len": length_km,
                "stations": max(2, int(length_km * 0.8)),
                "type": "elevated",
            },
        ]
        sp = _find_species(catalog, tree_species)
        for cfg in configs:
            res = estimator.estimate_metro(
                length_km=cfg["len"],
                stations=cfg["stations"],
                alignment=cfg["type"],
                budget_crores=budget_crores,
            )
            if cfg.get("green_surcharge"):
                res["estimated_cost_crores"] = round(res["estimated_cost_crores"] + cfg["green_surcharge"], 2)
                res["heat_reduction_c"] = round(res["heat_reduction_c"] + 0.35, 2)
                res["trees_count"] += 220
                res["carbon_offset_t_per_yr"] = round(res["carbon_offset_t_per_yr"] + 32.0, 1)
                if res.get("cost_headroom_crores") is not None:
                    res["cost_headroom_crores"] = round(res["cost_headroom_crores"] - cfg["green_surcharge"], 2)

            cost_norm = max(0.0, 1.0 - res["estimated_cost_crores"] / max(1.0, budget_crores * 1.2))
            heat_norm = min(1.0, res["heat_reduction_c"] / 1.2)
            traffic_norm = min(1.0, res["traffic_change_pct"] / 40.0)
            flood_norm = _flood_score(res["flood_risk_change_pct"], 10.0)
            score = round(
                priority_cost * cost_norm + priority_traffic * traffic_norm + priority_heat * heat_norm + priority_flood * flood_norm,
                3,
            )
            candidates.append(
                {
                    "design_title": cfg["name"],
                    "stations": cfg["stations"],
                    "metro_length_km": cfg["len"],
                    "tree_species": sp["name"],
                    "tree_species_id": sp["db_id"],
                    "permeable_paving_pct": permeable_paving_pct or 15.0,
                    "score": score,
                    "cost_score": round(cost_norm, 3),
                    "heat_score": round(heat_norm, 3),
                    "traffic_score": round(traffic_norm, 3),
                    "flood_score": round(flood_norm, 3),
                    **res,
                }
            )

    elif project_type == "drainage":
        sp = _find_species(catalog, tree_species or "bamboo")
        specs = [
            {
                "title": "Nature-Based Bioswales & Sponge Retention",
                "rate": 1.6,
                "heat": 0.85,
                "trees": int(length_km * 120),
                "flood": -38.0,
                "perm": 40.0,
                "strip": 2.0,
            },
            {
                "title": "Smart Telemetry Hybrid Drainage Network",
                "rate": 2.4,
                "heat": 0.45,
                "trees": int(length_km * 60),
                "flood": -35.0,
                "perm": 25.0,
                "strip": 1.0,
            },
            {
                "title": "Reinforced Concrete Box Culvert Canal",
                "rate": 3.4,
                "heat": 0.05,
                "trees": 0,
                "flood": -42.0,
                "perm": 0.0,
                "strip": 0.0,
            },
        ]
        for s in specs:
            c = estimator.estimate_drainage(length_km, budget_crores)
            cost_cr = round(length_km * s["rate"], 2)
            c["estimated_cost_crores"] = cost_cr
            c["heat_reduction_c"] = s["heat"]
            c["trees_count"] = s["trees"]
            c["carbon_offset_t_per_yr"] = round(s["trees"] * sp["co2_kg_yr"] / 1000.0, 1)
            c["flood_risk_change_pct"] = s["flood"]
            c["cost_headroom_crores"] = round(budget_crores - cost_cr, 2) if budget_crores else None

            cost_norm = max(0.0, 1.0 - cost_cr / max(1.0, budget_crores))
            heat_norm = min(1.0, s["heat"] / 1.5)
            flood_norm = _flood_score(s["flood"], 45.0)
            score = round(priority_cost * cost_norm + priority_heat * heat_norm + priority_flood * flood_norm + priority_traffic * 0.5, 3)

            candidates.append(
                {
                    "design_title": s["title"],
                    "tree_species": sp["name"] if s["trees"] > 0 else "None",
                    "tree_species_id": sp["db_id"] if s["trees"] > 0 else None,
                    "tree_strip_width_m": s["strip"],
                    "permeable_paving_pct": s["perm"],
                    "score": score,
                    "cost_score": round(cost_norm, 3),
                    "heat_score": round(heat_norm, 3),
                    "traffic_score": 0.5,
                    "flood_score": round(flood_norm, 3),
                    **c,
                }
            )

    elif project_type == "park":
        sp = _find_species(catalog, tree_species or "banyan")
        designs = [
            (1.5, "Compact Neighborhood Biodiversity Park"),
            (2.5, "Integrated Sponge & Canopy Park"),
            (3.5, "Regional Ecological Retention Oasis"),
        ]
        for default_ha, label in designs:
            ha = default_ha if area_hectares is None else area_hectares * (default_ha / 3.5)
            result = estimator.estimate_park(ha, budget_crores)
            if budget_crores and result["estimated_cost_crores"] > budget_crores * 1.2:
                continue
            heat_norm = min(1.0, result["heat_reduction_c"] / 2.5)
            cost_norm = max(0.0, 1.0 - result["estimated_cost_crores"] / max(1.0, budget_crores))
            flood_norm = _flood_score(result["flood_risk_change_pct"], 20.0)
            score = round(priority_heat * heat_norm + priority_cost * cost_norm + priority_flood * flood_norm + priority_traffic * 0.4, 3)
            candidates.append(
                {
                    "design_title": f"{ha:g} Ha {label}",
                    "area_hectares": ha,
                    "tree_species": sp["name"],
                    "tree_species_id": sp["db_id"],
                    "permeable_paving_pct": 70.0,
                    "score": score,
                    "cost_score": round(cost_norm, 3),
                    "heat_score": round(heat_norm, 3),
                    "traffic_score": 0.4,
                    "flood_score": round(flood_norm, 3),
                    **result,
                }
            )

    elif project_type == "bridge":
        sp = _find_species(catalog, tree_species or "ashoka")
        for label, perm, strip in [
            ("Green-Approach Permeable Bridge", 30.0, 2.0),
            ("Standard Reinforced Span + Canopy", 15.0, 1.0),
            ("Minimal Footprint River Crossing", 5.0, 0.5),
        ]:
            res = estimator.estimate_bridge(length_km, perm, strip, budget_crores)
            cost_norm = max(0.0, 1.0 - res["estimated_cost_crores"] / max(1.0, budget_crores))
            heat_norm = min(1.0, res["heat_reduction_c"] / 1.5)
            traffic_norm = min(1.0, res["traffic_change_pct"] / 40.0)
            flood_norm = _flood_score(res["flood_risk_change_pct"], 10.0)
            score = round(priority_cost * cost_norm + priority_heat * heat_norm + priority_traffic * traffic_norm + priority_flood * flood_norm, 3)
            candidates.append(
                {
                    "design_title": label,
                    "tree_species": sp["name"],
                    "tree_species_id": sp["db_id"],
                    "tree_strip_width_m": strip,
                    "score": score,
                    **res,
                }
            )

    elif project_type == "water_line":
        sp = _find_species(catalog, tree_species or "neem")
        for label, perm, strip in [
            ("Permeable Reinstatement & Green Trench", 40.0, 1.5),
            ("Standard Interlocking Paver Restoration", 20.0, 1.0),
            ("Rapid Utility Conduit Replacement", 10.0, 0.0),
        ]:
            res = estimator.estimate_water_line(length_km, perm, strip, budget_crores)
            cost_norm = max(0.0, 1.0 - res["estimated_cost_crores"] / max(1.0, budget_crores))
            heat_norm = min(1.0, res["heat_reduction_c"] / 1.5)
            flood_norm = _flood_score(res["flood_risk_change_pct"], 10.0)
            score = round(priority_cost * cost_norm + priority_heat * heat_norm + priority_flood * flood_norm + priority_traffic * 0.5, 3)
            candidates.append(
                {
                    "design_title": label,
                    "tree_species": sp["name"] if res["trees_count"] > 0 else "None",
                    "tree_species_id": sp["db_id"] if res["trees_count"] > 0 else None,
                    "tree_strip_width_m": strip,
                    "score": score,
                    **res,
                }
            )

    else:
        # Broad approach for any infrastructure/campus/corridor/ecological/custom project
        sp = _find_species(catalog, tree_species)
        inferred_form = (
            "site"
            if project_type in ("campus", "ecological") or spatial_form == "site"
            else "corridor"
        )
        eff_area = float(area_hectares or 2.5)
        base_strip = float(tree_strip_width_m) if tree_strip_width_m is not None else (2.0 if green_infra_requested else 0.0)
        base_perm = float(permeable_paving_pct) if permeable_paving_pct is not None else 25.0

        variants = [
            {
                "title": "Climate-Resilient Integrated Design",
                "strip": max(base_strip, 2.5) if green_infra_requested else base_strip,
                "perm": min(60.0, max(base_perm, 35.0)),
                "intensity": 1.0,
            },
            {
                "title": "Balanced Standard & Green Retrofit",
                "strip": base_strip,
                "perm": base_perm,
                "intensity": 0.9,
            },
            {
                "title": "Cost-Optimized Phased Implementation",
                "strip": max(1.0, base_strip * 0.75) if base_strip > 0 else 0.0,
                "perm": max(15.0, base_perm * 0.8),
                "intensity": 0.7,
            },
        ]

        for v in variants:
            res = estimator.estimate_general(
                spatial_form=inferred_form,
                length_km=length_km,
                area_hectares=eff_area,
                tree_strip_width_m=v["strip"],
                tree_cost_per_sapling=sp["cost_per_sapling"],
                mature_canopy_radius_m=sp["canopy_radius_m"],
                co2_kg_per_yr=sp["co2_kg_yr"],
                heat_reduction_factor=sp["heat_factor"],
                permeable_paving_pct=v["perm"],
                capex_intensity=v["intensity"],
                budget_crores=budget_crores,
            )
            cost_norm = max(0.0, 1.0 - res["estimated_cost_crores"] / max(1.0, budget_crores))
            heat_norm = min(1.0, res["heat_reduction_c"] / 2.4)
            traffic_norm = min(1.0, res["traffic_change_pct"] / 30.0)
            flood_norm = _flood_score(res["flood_risk_change_pct"], 15.0)
            score = round(
                priority_cost * cost_norm
                + priority_heat * heat_norm
                + priority_traffic * traffic_norm
                + priority_flood * flood_norm,
                3,
            )
            candidates.append(
                {
                    "design_title": v["title"],
                    "tree_species": sp["name"] if res["trees_count"] > 0 else "None",
                    "tree_species_id": sp["db_id"] if res["trees_count"] > 0 else None,
                    "tree_strip_width_m": v["strip"],
                    "permeable_paving_pct": v["perm"],
                    "area_hectares": eff_area if inferred_form == "site" else None,
                    "score": score,
                    "cost_score": round(cost_norm, 3),
                    "heat_score": round(heat_norm, 3),
                    "traffic_score": round(traffic_norm, 3),
                    "flood_score": round(flood_norm, 3),
                    **res,
                }
            )

    return _select_pareto_candidates(candidates)
