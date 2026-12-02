"""
HW4 elevation analysis: elevate every building in the FEMA SFHA to FREEBOARD ft above its
100-yr flood depth, recompute losses for all seven storms, and compare ELT metrics.

Usage:  python hw4_elevation.py [data_folder]        (same folder argument as hw4_main_students.py)
Needs:  hw4_main_students.py, calculate_damage.py, ncbldcls_to_femabldcls.py in the same folder
        (matplotlib optional, for the plot). The risk metrics code is included below.

How elevation is modeled
  The damage model applies the depth-damage curve directly to flood depth (it never uses FFE),
  so the depth is effectively measured from the building's current first floor. Raising a
  building by h ft lowers every storm's depth at that building by h:
        h = (100-yr depth at the building, 0 if it does not flood) + freeboard
        new depth = old depth - h        (no flooding stays no flooding)
  Depths that become negative still go through the curve (negative = water below the floor).
  Only buildings in the SFHA are changed.
"""

import contextlib
import io
import re
import sys

import numpy as np
import pandas as pd


# ------------------------------------------------------------
# Risk metrics from an ELT (self-contained; step method = no interpolation between ELT events)
#   AAL_step  = sum(band probability x loss), band probability = AEP_i - AEP_(i+1)
#   VaR/TVaR  = loss at / average of the worst (1 - alpha) share of probability
# ------------------------------------------------------------
def compute_metrics(
    elt: pd.DataFrame, alpha: float = 0.995, pml_return_period: float = 100
) -> dict:
    q = 1.0 - alpha  # tail probability (0.005)
    e = elt.sort_values("AnnualExceedanceProb", ascending=False)
    loss = e["TotalLoss_USD"].to_numpy(float)  # ascending loss
    aep = e["AnnualExceedanceProb"].to_numpy(float)  # descending probability
    rate = aep - np.r_[aep[1:], 0.0]  # band probability of each event

    # ---------- AAL ----------
    aal_step = float(np.sum(rate * loss))
    l0 = np.r_[0.0, loss]
    p0 = np.r_[1.0, aep]  # anchor curve at (loss 0, prob 1)
    aal_trapz = float(
        np.sum((p0[:-1] + p0[1:]) / 2 * np.diff(l0))
    )  # area under the curve, loss 0 -> largest event

    # ---------- VaR / TVaR, step method ----------
    order = np.argsort(-loss)  # worst event first
    l_top, r_top = loss[order], rate[order]
    cum = np.cumsum(r_top)  # P(loss >= L_k) for the top k events
    k = int(np.argmax(cum > q + 1e-12)) if (cum > q + 1e-12).any() else len(cum) - 1
    var_step = float(l_top[k])
    remaining, acc = q, 0.0  # average of the worst q probability mass
    for l, r in zip(l_top, r_top):
        take = min(r, remaining)
        acc += take * l
        remaining -= take
        if remaining <= 1e-15:
            break
    tvar_step = float(acc / q)

    # ---------- VaR / TVaR, interpolated curve ----------
    p_asc = aep[::-1]  # ascending probability
    l_by_p = loss[::-1]  # loss at each probability (descending)
    var_interp = float(np.interp(q, p_asc, l_by_p))  # flat beyond the largest event
    grid = np.linspace(0, q, 200001)
    lv = np.interp(grid, p_asc, l_by_p)
    tvar_interp = float(np.mean((lv[:-1] + lv[1:]) / 2))

    # ---------- Conservative ELT-point version ----------
    ok = aep <= q + 1e-12  # events at least as rare as the tail
    var_event = float(loss[ok][np.argmax(aep[ok])]) if ok.any() else float(loss.max())

    # ---------- PML ----------
    pml_rp = float(np.interp(1.0 / pml_return_period, p_asc, l_by_p))

    return {
        "AAL_step": aal_step,
        "AAL_trapezoid": aal_trapz,
        "VaR_step": var_step,
        "TVaR_step": tvar_step,
        "VaR_interpolated": var_interp,
        "TVaR_interpolated": tvar_interp,
        "VaR_nearest_event": var_event,
        f"PML_{int(pml_return_period)}yr": pml_rp,
        "PML_largest_event": float(loss.max()),
    }


SFHA_COL = None  # set to the exact column name if auto-detection picks the wrong one
FREEBOARDS = [1, 2]  # ft above the 100-yr flood depth

# Run the main script quietly: this gives us buildings_fema, hazus_bld_long, scenario_cols, etc.
with contextlib.redirect_stdout(io.StringIO()):
    import hw4_main_students as base

b0 = base.buildings_fema
scen = base.scenario_cols
col100 = next(c for c in scen if re.search(r"(?<!\d)100yr", c))


# ------------------------------------------------------------
# 1. Which buildings are in the SFHA?
# ------------------------------------------------------------
def find_sfha_col(df):
    if SFHA_COL:
        return SFHA_COL
    for pat in ("SFHA", "FLD_ZONE", "FLOOD_ZONE", "FLDZONE", "ZONE"):
        for c in df.columns:
            if pat in c.upper() and not c.startswith("Design_"):
                return c
    return None


def in_sfha(s):
    if s.dtype == bool:
        return s
    t = s.astype(str).str.strip().str.upper()
    truthy = t.isin({"T", "TRUE", "Y", "YES", "1", "1.0", "SFHA", "IN"})
    zone = t.str.match(r"^(A|AE|AH|AO|AR|A99|V|VE)\b")  # SFHA flood zone codes
    return truthy | zone


sfha_col = find_sfha_col(b0)
if sfha_col is None:
    print("Could not find an SFHA / flood zone column. The first 16 columns are:")
    print(list(b0.columns[:16]))
    print("Set SFHA_COL at the top of hw4_elevation.py to the right one and re-run.")
    sys.exit(1)

mask = in_sfha(b0[sfha_col])
print(f"SFHA column used: '{sfha_col}'. Values (top 10):")
print(b0[sfha_col].value_counts(dropna=False).head(10).to_string())
print(f"\nBuildings treated as inside the SFHA: {int(mask.sum())} of {len(b0)}")
print(
    f"  ...of which flooded in the 100-yr storm: {int(b0.loc[mask, col100].notna().sum())}"
)
print(
    "CHECK that these counts and values make sense. If not, set SFHA_COL / adjust in_sfha().\n"
)


# ------------------------------------------------------------
# 2. Recompute losses for original and elevated cases
# ------------------------------------------------------------
def make_elt(dmg):
    totals = dmg.groupby("Scenario")["USDDamage_Bld"].sum()
    elt = pd.DataFrame({"Scenario": totals.index, "TotalLoss_USD": totals.values})
    elt["ReturnPeriod_yr"] = elt["Scenario"].map(
        lambda s: int(re.search(r"\d+", s).group())
    )
    elt["AnnualExceedanceProb"] = 1 / elt["ReturnPeriod_yr"]
    return elt.sort_values("ReturnPeriod_yr").reset_index(drop=True)


def run_case(freeboard):
    b = b0.copy()
    if freeboard is not None:
        h = b[col100].fillna(0) + freeboard  # ft of elevation per building
        for c in scen:
            b.loc[mask, c] = (b[c] - h)[mask]  # NaN (no flooding) stays NaN
    with contextlib.redirect_stdout(io.StringIO()):
        dmg = base.calculate_damage(b, b[["X", "BLDG_ID"] + scen], base.hazus_bld_long)
    return make_elt(dmg)


cases = {"Original": None}
cases.update({f"Elevated +{f} ft": f for f in FREEBOARDS})
elts = {name: run_case(f) for name, f in cases.items()}

# Sanity check: the 'Original' case must reproduce the main script's ELT
assert np.allclose(elts["Original"]["TotalLoss_USD"], base.elt["TotalLoss_USD"]), (
    "Original ELT mismatch"
)

# ------------------------------------------------------------
# 3. Compare
# ------------------------------------------------------------
names = list(cases)
orig = names[0]

loss_tbl = pd.DataFrame({"ReturnPeriod_yr": elts[orig]["ReturnPeriod_yr"]})
for n in names:
    loss_tbl[f"{n} ($M)"] = elts[n]["TotalLoss_USD"] / 1e6
for n in names[1:]:
    loss_tbl[f"{n} reduction ($M)"] = loss_tbl[f"{orig} ($M)"] - loss_tbl[f"{n} ($M)"]
    loss_tbl[f"{n} reduction (%)"] = (
        100 * loss_tbl[f"{n} reduction ($M)"] / loss_tbl[f"{orig} ($M)"]
    )
print("(a) Total loss per design storm")
print(loss_tbl.round(2).to_string(index=False))

mets = {n: compute_metrics(elts[n]) for n in names}
keys = ["AAL_step", "AAL_trapezoid", "VaR_step", "TVaR_step", "PML_largest_event"]
met_tbl = pd.DataFrame({"Metric": keys})
for n in names:
    met_tbl[f"{n} ($M)"] = [mets[n][k] / 1e6 for k in keys]
for n in names[1:]:
    met_tbl[f"{n} change (%)"] = [
        100 * (mets[n][k] - mets[orig][k]) / mets[orig][k] for k in keys
    ]
print("\n(b, c) AAL, VaR 99.5%, TVaR 99.5%, PML")
print(met_tbl.round(2).to_string(index=False))

print("\nELT for each case (USD millions)")
for n in names:
    e = elts[n].assign(TotalLoss_Millions=lambda d: d["TotalLoss_USD"] / 1e6)
    print(f"\n{n}")
    print(
        e[["Scenario", "ReturnPeriod_yr", "AnnualExceedanceProb", "TotalLoss_Millions"]]
        .round(3)
        .to_string(index=False)
    )

# ------------------------------------------------------------
# 4. Plot: exceedance curves for each case, with VaR 99.5% lines
# ------------------------------------------------------------
try:
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 5.5))
    for i, n in enumerate(names):
        e = elts[n].sort_values("AnnualExceedanceProb", ascending=False)
        x = np.r_[0.0, e["TotalLoss_USD"].to_numpy() / 1e6]
        y = np.r_[1.0, e["AnnualExceedanceProb"].to_numpy()]
        (line,) = ax.plot(x, y, "-o", label=n)
        ax.axvline(
            mets[n]["VaR_step"] / 1e6, color=line.get_color(), linestyle="--", alpha=0.7
        )
    ax.set_yscale("log")
    ax.set_xlabel("Total structural loss (USD millions)")
    ax.set_ylabel("Annual exceedance probability")
    ax.set_title("Loss exceedance curves, original vs. elevated (dashed = VaR 99.5%)")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(base.DATA_DIR / "elevation_curves.png", dpi=200)
    print("Saved elevation_curves.png")
except ImportError:
    print("matplotlib not installed: skipped the plot (pip install matplotlib)")
