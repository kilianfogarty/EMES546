"""Translate NC building classes to FEMA HAZUS building classes (port of ncbldcls_to_femabldcls.R)."""
import numpy as np
import pandas as pd


def _norm(s: pd.Series) -> pd.Series:
    """Normalize codes so int/str/float/whitespace/case differences don't break matching."""
    return (s.astype(str).str.strip().str.replace(r"\.0+$", "", regex=True).str.upper())


def _lookup_map(lookup: pd.DataFrame) -> pd.Series:
    """Normalized Code -> Type, keeping the first row per Code."""
    m = pd.Series(lookup["Type"].to_numpy(), index=_norm(lookup["Code"]))
    return m[~m.index.duplicated(keep="first")]


def _apply_lookup(codes: pd.Series, lookup: pd.DataFrame, label: str, suffix_fallback: bool = False) -> pd.Series:
    """Map raw codes to lookup Types.

    suffix_fallback: for codes NOT in the lookup (e.g. foundation 4000-4060, while the
    lookup only has 1xxx-3xxx), reuse the type of the matching 1xxx code with the same
    last three digits (4010 -> 1010). The lookup shows the same suffix = same type
    across its 1xxx/2xxx/3xxx groups. The mapping used is printed so you can verify it.
    """
    m = _lookup_map(lookup)
    key = _norm(codes)
    out = key.map(m)

    if suffix_fallback:
        num = pd.to_numeric(key, errors="coerce")
        alt = (1000 + num % 1000).astype("Int64").astype(str)
        use = ~key.isin(m.index) & (num >= 4000) & alt.isin(m.index)
        out[use] = alt[use].map(m)
        if use.any():
            print(f"[{label}] suffix fallback applied to {use.sum()} rows. Mapping used:")
            used = pd.DataFrame({"raw_code": key[use], "used_code": alt[use], "type": out[use]})
            print(used.drop_duplicates().sort_values("raw_code").to_string(index=False))

    miss = out.isna()
    if miss.any():
        print(f"[{label}] unmatched/NA after lookup: {miss.mean():.1%}. Most common raw codes:")
        print(codes[miss].value_counts(dropna=False).head(8).to_string())
    return out


def ncbldcls_to_femabldcls(buildings, occup_lookup, found_lookup, story_lookup, cols):
    """`cols` is the BUILDING_COLUMNS dict from the main script."""
    bldfema = buildings.copy()

    occcol = cols["OccupancyCode"]
    storycol = cols["BuildingStories"]
    foundcol = cols["FoundationCode"]
    specific_col = cols["SpecificOccupancyCode"]

    # ---- Lookups (R: left_join + overwrite) ----
    # Stories use the ORIGINAL story code, so grab it before anything is overwritten.
    stories = pd.to_numeric(
        _apply_lookup(buildings[storycol], story_lookup, "stories"), errors="coerce"
    ).fillna(1).to_numpy()

    bldfema[occcol] = _apply_lookup(buildings[occcol], occup_lookup, "occupancy")
    bldfema[foundcol] = _apply_lookup(buildings[foundcol], found_lookup, "foundation", suffix_fallback=True)

    # Sanity check: if a code column has a different dtype than the lookup's Code
    # (e.g. int vs str) every row silently becomes NA -> default. Watch these numbers.
    print(f"Occupancy codes with no match (defaulted to RES1): {bldfema[occcol].isna().mean():.1%}")
    print(f"Foundation codes with no match (defaulted to N):   {bldfema[foundcol].isna().mean():.1%}")

    # ---- Defaults ----
    bldfema[occcol] = bldfema[occcol].fillna("RES1")
    bldfema[foundcol] = bldfema[foundcol].fillna("N")

    # ---- Reclassify number of stories ----
    occ = bldfema[occcol].astype(str).to_numpy()
    is_res123 = pd.Series(occ).str.match(r"^RES[123]").to_numpy()
    nonres = ~is_res123            # (called `resmask` in the R code, but it is the NON-RES1/2/3 mask)
    is_res1 = occ == "RES1"
    is_res2 = occ == "RES2"
    is_res3 = pd.Series(occ).str.startswith("RES3").to_numpy()

    story = np.array([str(s) for s in stories], dtype=object)

    # Non-RES1/2/3: H / M / L (later assignments overwrite earlier ones, as in R)
    story[nonres & (stories > 7)] = "H"
    story[nonres & (stories <= 7)] = "M"
    story[nonres & (stories <= 3)] = "L"

    # RES1
    # NOTE: this reproduces the R code exactly. Double-check that "< 3 -> '2'" is what you
    # want (1-story homes get the 2-story curve) against the IDs in the HAZUS lookup table.
    story[is_res1 & (stories < 3)] = "2"
    story[is_res1 & (stories >= 3)] = "3"
    story[is_res1 & (stories == 99)] = "S"

    # RES2
    story[is_res2] = "1"

    # RES3
    story[is_res3] = "5"
    story[is_res3 & (stories <= 4)] = "3"
    story[is_res3 & (stories <= 2)] = "1"

    bldfema[storycol] = story

    # ---- Reclassify foundation: BASEMENT* -> "B", everything else -> "N" ----
    bldfema[foundcol] = np.where(
        bldfema[foundcol].astype(str).str.startswith("BASEMENT"), "B", "N"
    )

    # ---- Build FEMA SpecificOccupId, e.g. RES1 + 2 + N -> "R12N" ----
    # The NC lookup uses "COMM1".."COMM8" but HAZUS IDs are built from "COM1".."COM8"
    # (otherwise COMM1 -> "CM1" instead of "C1"), so shorten it for the ID only.
    occ_s = bldfema[occcol].astype(str).str.replace(r"^COMM", "COM", regex=True)
    prefix = occ_s.str[0] + occ_s.str[3:]
    rel = occ_s.str[:3] == "REL"
    prefix[rel] = "RE" + occ_s[rel].str[3:]

    bldfema[specific_col] = prefix + bldfema[storycol] + bldfema[foundcol]

    return bldfema