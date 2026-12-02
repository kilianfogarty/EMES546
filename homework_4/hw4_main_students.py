"""
HW4: building structural flood losses from NC building data, flood depths,
and FEMA HAZUS riverine depth-damage functions. (Port of HW4_main_students.R)

Usage:  python hw4_main_students.py [path/to/data_folder]
The data folder should contain designstorm_deps_at_build.csv and the lookup CSVs
(either directly in it, or in a LOOKUP_TABLES/ subfolder).
"""

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from calculate_damage import calculate_damage
from ncbldcls_to_femabldcls import ncbldcls_to_femabldcls

# ------------------------------------------------------------
# 1. USER INPUTS  (no setwd needed: pass the folder or run from it)
# ------------------------------------------------------------
DATA_DIR = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
# Flat layout supported: use LOOKUP_TABLES/ if it exists, otherwise the same folder as the data
LUT_DIR = (
    DATA_DIR / "LOOKUP_TABLES" if (DATA_DIR / "LOOKUP_TABLES").is_dir() else DATA_DIR
)

buildings = pd.read_csv(DATA_DIR / "designstorm_deps_at_build.csv")

# Zero depth -> NaN so the DDFs don't give damage where there is no flooding.
scenario_cols = [c for c in buildings.columns if c.startswith("Design_")]
assert len(scenario_cols) == 7, f"Expected 7 Design_* columns, found {scenario_cols}"
buildings[scenario_cols] = buildings[scenario_cols].replace(0, np.nan)

hazus_bld_file = LUT_DIR / "Building_DDF_Riverine_LUT_Hazus4p0.csv"
found_lookup_file = LUT_DIR / "FOUND_LOOKUP.csv"
occup_lookup_file = LUT_DIR / "OCCUP_LOOKUP.csv"
story_lookup_file = LUT_DIR / "STORY_LOOKUP_JAB.csv"

# FEMA DDF depths: -4 through +24 ft at 1-ft increments
ddf_depths = list(range(-4, 25))

# ------------------------------------------------------------
# 2. READ LOOKUP TABLES
# ------------------------------------------------------------
found_lookup = pd.read_csv(found_lookup_file)
occup_lookup = pd.read_csv(occup_lookup_file)
story_lookup = pd.read_csv(story_lookup_file)

occup_lookup["Type"] = occup_lookup["Type"].replace("NOT_PROVIDED", np.nan)
story_lookup["Type"] = story_lookup["Type"].replace(
    ["NOT PROVIDED", "NOT APPLICABLE"], np.nan
)

# ------------------------------------------------------------
# 3. BUILDING COLUMN DEFINITIONS
# ------------------------------------------------------------
BUILDING_COLUMNS = {
    "FFE": "FFE",
    "HAG": "LIDAR_HAG",
    "OccupancyCode": "OCCUP_TYPE",
    "SpecificOccupancyCode": "BUILD_TYPE",
    "FoundationCode": "FOUND_TYPE",
    "BuildingStories": "NUM_STORY",
    "BuildingValue": "BLDG_VALUE",
    "UniqueID": "BLDG_ID",
}

# ------------------------------------------------------------
# 4. RECLASSIFY NC BUILDING CODES TO FEMA HAZUS CODES
# ------------------------------------------------------------
buildings_fema = ncbldcls_to_femabldcls(
    buildings, occup_lookup, found_lookup, story_lookup, BUILDING_COLUMNS
)

# ------------------------------------------------------------
# 5. LOAD FEMA HAZUS DEPTH-DAMAGE CURVES (wide -> long)
# ------------------------------------------------------------
DDF_COLUMNS = ["SpecificOccupId", "m4", "m3", "m2", "m1"] + [f"p{i}" for i in range(25)]

hazus_bld = pd.read_csv(hazus_bld_file)[DDF_COLUMNS]

depth_lookup = dict(
    zip(DDF_COLUMNS[1:], ddf_depths)
)  # m4..m1 = -4..-1, p0..p24 = 0..24
hazus_bld_long = hazus_bld.melt(
    id_vars="SpecificOccupId", var_name="depth_code", value_name="pct_damage_bld"
)
hazus_bld_long["depth_ft"] = hazus_bld_long["depth_code"].map(depth_lookup)

# ------------------------------------------------------------
# 6. (interpolation lives in calculate_damage.interp_ddf)
# ------------------------------------------------------------

# ------------------------------------------------------------
# 7. CALCULATE DAMAGE FOR ALL SCENARIOS
# ------------------------------------------------------------
flood_depths = buildings_fema[
    ["X", "BLDG_ID"] + scenario_cols
]  # scenario names filled in

damages = calculate_damage(
    buildings=buildings_fema,
    flood_depths=flood_depths,
    hazus_bld_long=hazus_bld_long,
)

# ------------------------------------------------------------
# DIAGNOSTIC: building types with no DDF get NaN damage and are silently dropped from totals
# ------------------------------------------------------------
missing = sorted(set(buildings_fema["BUILD_TYPE"]) - set(hazus_bld["SpecificOccupId"]))
if missing:
    print("\nBuild types with no HAZUS curve:", missing)
    print("Their mapped occupancy / stories / foundation values:")
    print(
        buildings_fema[buildings_fema["BUILD_TYPE"].isin(missing)][
            ["OCCUP_TYPE", "NUM_STORY", "FOUND_TYPE", "BUILD_TYPE"]
        ]
        .value_counts()
        .head(15)
        .to_string()
    )
    print(
        "Buildings affected:",
        buildings_fema["BUILD_TYPE"].isin(missing).sum(),
        "of",
        len(buildings_fema),
    )
print("Example HAZUS IDs:", list(hazus_bld["SpecificOccupId"].unique()[:40]))
print("Unique mapped occupancies:", sorted(buildings_fema["OCCUP_TYPE"].unique()))

# ------------------------------------------------------------
# 8. SCENARIO TOTALS + START OF THE ELT
# ------------------------------------------------------------
totals = damages.groupby("Scenario")["USDDamage_Bld"].sum()

# Return period = first number in the scenario name (check this matches your column names!)
rp = {s: int(re.search(r"\d+", s).group()) for s in scenario_cols}

elt = (
    pd.DataFrame({"Scenario": totals.index, "TotalLoss_USD": totals.values})
    .assign(ReturnPeriod_yr=lambda d: d["Scenario"].map(rp))
    .assign(AnnualExceedanceProb=lambda d: 1 / d["ReturnPeriod_yr"])
    .sort_values("ReturnPeriod_yr")
    .reset_index(drop=True)
)
# Incremental annual rate: the event stands for the band between its exceedance probability
# and that of the next larger event (the largest event keeps its own 1/T). These rates sum
# to the 2-yr AEP and are what you multiply by loss for a discrete AAL sum.
elt["AnnualRate_Incremental"] = elt["AnnualExceedanceProb"] - elt[
    "AnnualExceedanceProb"
].shift(-1).fillna(0)

elt.to_csv(DATA_DIR / "ELT.csv", index=False)
print(elt.to_string(index=False))

# Are losses driven by residential buildings? (occupancy is already FEMA-style, e.g. RES1, COM1)
occ = buildings_fema[["X", BUILDING_COLUMNS["OccupancyCode"]]].rename(
    columns={BUILDING_COLUMNS["OccupancyCode"]: "Occupancy"}
)
by_occ = (
    damages.merge(occ, on="X", how="left")
    .assign(Residential=lambda d: d["Occupancy"].astype(str).str.startswith("RES"))
    .pivot_table(
        index="Scenario", columns="Residential", values="USDDamage_Bld", aggfunc="sum"
    )
)
by_occ["Residential_share"] = by_occ[True] / (by_occ[True] + by_occ[False])
print(by_occ.to_string())

# Which occupancy types drive the loss? (all scenarios, share of total dollars)
loss_by_type = (
    damages.merge(occ, on="X", how="left")
    .groupby(["Scenario", "Occupancy"])["USDDamage_Bld"]
    .sum()
    .unstack("Occupancy")
)
share = loss_by_type.div(loss_by_type.sum(axis=1), axis=0)
print("\nShare of total loss by occupancy type:")
print((share * 100).round(1).to_string())

# Count-based view: how many buildings are flooded, and what fraction are residential
flooded = damages.dropna(subset=["FloodDepth_ft"]).merge(occ, on="X", how="left")
flooded["Residential"] = flooded["Occupancy"].astype(str).str.startswith("RES")
print("\nShare of flooded buildings that are residential:")
print(flooded.groupby("Scenario")["Residential"].mean().round(3).to_string())
