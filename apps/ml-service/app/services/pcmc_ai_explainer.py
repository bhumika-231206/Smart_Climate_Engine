"""
PCMC AI Explainer
Generates plain-language decision briefs for each candidate design.
"""


class PCMCAIExplainer:
    """Generates human-readable briefs for design candidates."""

    def explain_candidate(
        self,
        candidate: dict,
        project_type: str,
        location: str,
        budget_crores: float,
        rank: int,
        is_recommended: bool,
    ) -> str:
        cost = candidate.get("estimated_cost_crores", 0)
        headroom = candidate.get("cost_headroom_crores", 0)
        heat = candidate.get("heat_reduction_c", 0)
        traffic = candidate.get("traffic_change_pct", 0)
        carbon = candidate.get("carbon_offset_t_per_yr", 0)
        trees = candidate.get("trees_count", 0)
        flood = candidate.get("flood_risk_change_pct", 0)
        width = candidate.get("road_width_increase_m", 0)
        strip = candidate.get("tree_strip_width_m", 0)
        species = candidate.get("tree_species", "native trees")
        perm = candidate.get("permeable_paving_pct", 0)

        tag = "Recommended" if is_recommended else f"Option {rank}"
        design_title = candidate.get("design_title", f"{project_type.replace('_', ' ').title()} Option {rank}")

        brief = f"{tag} — {design_title} ({location})\n\n"

        if project_type == "road":
            brief += (
                f"Widens the carriageway by +{width:g}m"
                + (f", adds a {strip:g}m green strip of {species} on both shoulders" if strip > 0 else "")
                + (f", and incorporates {perm:g}% permeable paving" if perm > 0 else "")
                + ".\n\n"
            )
        elif project_type == "metro":
            stations = candidate.get("stations", 0)
            length = candidate.get("metro_length_km") or candidate.get("length_km", 3.0)
            align = candidate.get("alignment", "elevated").title()
            brief += f"Implements a {length:.1f} km {align} Metro corridor with {stations} stations, rainwater harvesting, and solar viaduct lighting.\n\n"
        elif project_type == "drainage":
            brief += "Establishes a climate-resilient stormwater drainage corridor engineered to manage monsoon runoff and recharge groundwater.\n\n"
        elif project_type == "park":
            ha = candidate.get("area_hectares", 1.0)
            brief += f"Develops a {ha:g} hectare urban biodiversity sponge park with native shade canopies and infiltration bioswales.\n\n"
        elif project_type == "bridge":
            brief += "Constructs a flood-neutral river/canal crossing with permeable approaches and green canopy buffers.\n\n"
        elif project_type == "water_line":
            brief += "Upgrades trunk water distribution line with permeable trench reinstatement and compensatory tree cover.\n\n"
        else:
            label = project_type.replace("_", " ")
            brief += (
                f"Configures a climate-resilient {label} intervention with "
                + (f"{strip:g}m vegetated {species} buffers, " if strip > 0 else "")
                + f"{perm:g}% permeable surfaces, and stormwater retention integration.\n\n"
            )

        outcomes = []
        if traffic != 0:
            outcomes.append(f"Traffic capacity: +{abs(traffic):g}%")
        if heat > 0:
            outcomes.append(f"Surface cooling: -{heat:.2f}°C ({trees} trees)")
        if carbon > 0:
            outcomes.append(f"Carbon offset: {carbon:.1f} t CO₂/yr")
        if flood < 0:
            outcomes.append(f"Flood risk change: {flood:g}%")
        if perm > 0:
            outcomes.append(f"Permeable surface: {perm:g}%")

        if outcomes:
            brief += "Projected Outcomes: " + " · ".join(outcomes) + ".\n\n"

        brief += f"Estimated Cost: Rs. {cost:.2f} Cr"
        if headroom is not None and headroom >= 0:
            brief += f" (saves Rs. {headroom:.2f} Cr under Rs. {budget_crores:g} Cr sanction)."
        elif headroom is not None and headroom < 0:
            brief += f" (exceeds Rs. {budget_crores:g} Cr sanction by Rs. {abs(headroom):.2f} Cr — consider phasing)."

        pareto = candidate.get("pareto")
        if pareto and pareto["is_optimal"]:
            brief += (
                f"\n\nPareto frontier: one of {pareto['frontier_size']} distinct "
                "non-dominated designs (cost, flood risk, cooling and traffic)."
            )
            if is_recommended:
                brief += " Highest weighted score on this frontier."
            else:
                delta = pareto["deltas_vs_recommended"]
                brief += (
                    " Differences vs recommended design: "
                    f"cost {delta['estimated_cost_crores']:+.2f} Cr; "
                    f"flood risk change {delta['flood_risk_change_pct']:+.1f} percentage points; "
                    f"cooling {delta['heat_reduction_c']:+.2f} °C; "
                    f"traffic change {delta['traffic_change_pct']:+.1f} percentage points."
                )

        return brief

    def generate_summary(self, candidates: list, project_type: str, location: str, budget_crores: float) -> str:
        if not candidates:
            return f"No complete non-dominated designs available for {location} after filtering."
        best = candidates[0]
        frontier_size = best.get("pareto", {}).get("frontier_size", len(candidates))
        return (
            f"Selected {len(candidates)} of {frontier_size} distinct Pareto-optimal designs "
            f"for {location} ({project_type.replace('_', ' ')}). "
            f"The top-ranked option ({best.get('design_title', 'Option 1')}, Rs. {best.get('estimated_cost_crores', 0):.2f} Cr) "
            f"delivers -{best.get('heat_reduction_c', 0):.2f}°C surface cooling, "
            f"{best.get('flood_risk_change_pct', 0):g}% flood risk change, and "
            f"{best.get('carbon_offset_t_per_yr', 0):.1f} t CO₂/yr estimated offset."
        )


_explainer = None


def get_explainer() -> PCMCAIExplainer:
    global _explainer
    if _explainer is None:
        _explainer = PCMCAIExplainer()
    return _explainer
