"""Building structural damage from flood depths (port of calculate_damage.R)."""
import numpy as np
import pandas as pd


def interp_ddf(depth, x, y):
    """Linear interpolation of a depth-damage function.
    Below the minimum depth -> 0; above the maximum -> the last DDF value."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = ~np.isnan(x) & ~np.isnan(y)        # R's approx() drops NA pairs; np.interp would not
    x, y = x[ok], y[ok]
    order = np.argsort(x)
    x, y = x[order], y[order]
    depth = np.asarray(depth, dtype=float)
    return np.interp(depth, x, y, left=0.0, right=y[-1])   # NaN depth -> NaN


def calculate_damage(buildings, flood_depths, hazus_bld_long, scenario_prefix="Design_"):
    # Python has no sf geometry here, so st_drop_geometry() is not needed.
    bld = buildings[["X", "BLDG_ID", "BUILD_TYPE", "BLDG_VALUE"]]

    # One row per building per scenario. Drop BLDG_ID from the depths table so the
    # merge doesn't create BLDG_ID_x / BLDG_ID_y (bld already carries it).
    scen_cols = [c for c in flood_depths.columns if c.startswith(scenario_prefix)]
    depth_long = (
        flood_depths[["X"] + scen_cols]
        .melt(id_vars="X", value_vars=scen_cols, var_name="Scenario", value_name="FloodDepth_ft")
        .assign(FloodDepth_ft=lambda d: d["FloodDepth_ft"].round())   # half-to-even, same as R
        .merge(bld, on="X", how="left")
    )

    # Interpolate only unique (building type, depth) combinations.
    curves = {k: g for k, g in hazus_bld_long.groupby("SpecificOccupId")}
    uniq = depth_long[["BUILD_TYPE", "FloodDepth_ft"]].drop_duplicates().copy()
    uniq["PctDamage_Bld"] = np.nan

    for bld_type, idx in uniq.groupby("BUILD_TYPE").groups.items():
        curve = curves.get(bld_type)
        if curve is None:
            print(f"DDFs for building type not found: {bld_type}")
            continue
        uniq.loc[idx, "PctDamage_Bld"] = (
            interp_ddf(uniq.loc[idx, "FloodDepth_ft"], curve["depth_ft"], curve["pct_damage_bld"]) / 100
        )

    damage = depth_long.merge(uniq, on=["BUILD_TYPE", "FloodDepth_ft"], how="left")
    damage["BLDG_VALUE"] = damage["BLDG_VALUE"].where(damage["BLDG_VALUE"] > 0)   # <= 0 -> NA
    damage["USDDamage_Bld"] = damage["BLDG_VALUE"] * damage["PctDamage_Bld"]
    return damage