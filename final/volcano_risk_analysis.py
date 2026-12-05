# %% [markdown]
# # EMES 546 Final Project
# ## Expected annual airline disruption cost from Icelandic eruptions, with uncertainty
#
# **How to use this file in VS Code**
# 1. Open the project folder with File > Open Folder. Install the *Python* and *Jupyter* extensions.
# 2. Each block that starts with `# %%` is a cell. Click **Run Cell** above it (or press Shift+Enter) and the results appear in the Interactive window. Run the cells in order, top to bottom.
# 3. All data files are already in `data/raw` (see `data/raw/DATA_SOURCES.md` for where each came from).
#
# **The data we merge**
# * Hazard: Smithsonian Global Volcanism Program eruption list (Iceland, with VEI and year).
# * Exposure: EUROCONTROL daily cancelled flights, 15-22 April 2010, and the share of flights cancelled.
# * Financial impact, two ways: (1) IATA's USD 1.7 billion airline revenue loss, turned into a cost per flight; (2) daily airline share-price reactions (merged with the daily cancellations) as an independent cross-check.

# %%
import os
import numpy as np, pandas as pd, matplotlib.pyplot as plt
from pathlib import Path
from scipy import stats, optimize
from IPython.display import display

def find_root():
    for p in [Path.cwd(), Path.cwd().parent, *[d for d in Path.cwd().glob("*") if d.is_dir()]]:
        if (p / "data" / "raw").is_dir():
            return p
    raise FileNotFoundError("Could not find data/raw. In VS Code use File > Open Folder and choose the project folder.")

ROOT = find_root(); os.chdir(ROOT)
RAW, PROC, FIG = Path("data/raw"), Path("data/processed"), Path("figures")
PROC.mkdir(parents=True, exist_ok=True); FIG.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(546)            # fixed seed so results repeat
pd.set_option("display.width", 160); pd.set_option("display.max_columns", 30)
print("Project folder:", ROOT.resolve())
print("Files in data/raw:", sorted(f.name for f in RAW.iterdir()))

# %% [markdown]
# ## Step 1. Exposure data: EUROCONTROL flight cancellations (real, from the report)
# Source: EUROCONTROL STATFOR Doc394 (28 June 2010), Figure 5 (cancelled flights by market segment) and Figure 8 (share of flights cancelled, ESRA08 region). EUROCONTROL estimates a cancelled flight as the number of flights expected that day minus the flights that actually flew. This cell adds the segments for each day and checks the total against EUROCONTROL's published 104,000.

# %%
seg = pd.read_csv(RAW / "eurocontrol_fig5_cancellations_by_segment.csv", parse_dates=["date"])
daily = seg.groupby("date", as_index=False)["cancelled_flights"].sum()
pct = pd.read_csv(RAW / "eurocontrol_fig8_pct_cancelled_esra08.csv", parse_dates=["date"])
daily = daily.merge(pct, on="date", how="left")
daily["day"] = np.arange(len(daily))
daily["weekday"] = daily.date.dt.day_name()
N_ALL = float(daily.cancelled_flights.sum())
display(daily)
print(f"Total cancelled flights, 15-22 April 2010: {N_ALL:,.0f}  (EUROCONTROL published total: about 104,000)")
assert abs(N_ALL - 104000) < 1000, "Total does not match EUROCONTROL's 104,000. Was the CSV edited?"

# %% [markdown]
# ## Step 2. Hazard data: Smithsonian eruption list (the Excel file)
# **What it is for:** each row is one confirmed eruption with its volcano, start year and **VEI** (Volcanic Explosivity Index, a 0 to 8 size scale). It tells us how often large Icelandic eruptions happen. It has no flight or money data.
#
# The sheet has no country column, so we keep Smithsonian volcano numbers 370000 to 374999, which are the Icelandic volcanoes (for example Eyjafjallajokull 372020, Hekla 372070, Katla 372030, Grimsvotn 373010). Jan Mayen, Kolbeinsey Ridge and Gakkel Ridge have numbers outside this range and are excluded.

# %%
# %pip install openpyxl
xl_files = sorted(RAW.glob("*.xls*"))
print("Excel files found:", [f.name for f in xl_files])
assert len(xl_files) == 1, "Put exactly ONE Smithsonian Excel file in data/raw."
GVP_FILE = xl_files[0]
print("\nCitation text inside the file (Info sheet):")
print(pd.read_excel(GVP_FILE, sheet_name="Info", header=None).iloc[:3, 0].dropna().to_string(index=False))

gvp = pd.read_excel(GVP_FILE, sheet_name="Eruption List", header=1)
gvp.columns = [str(c).strip() for c in gvp.columns]
g = gvp.rename(columns={"Volcano Number": "vnum", "Volcano Name": "volcano", "Eruption Number": "eruption_id",
                        "VEI": "vei", "Start Year": "start_year"})[["vnum", "volcano", "eruption_id", "vei", "start_year"]].copy()
for c in ["vnum", "vei", "start_year"]:
    g[c] = pd.to_numeric(g[c], errors="coerce")

ice = g[g.vnum.between(370000, 374999)].dropna(subset=["start_year"]).drop_duplicates("eruption_id").copy()
ice["start_year"] = ice.start_year.astype(int)
ice.to_csv(PROC / "iceland_eruptions_clean.csv", index=False)
print(f"\nWorld list rows: {len(gvp)} | Icelandic eruptions kept: {len(ice)} from {ice.volcano.nunique()} volcanoes "
      f"({ice.start_year.min()} to {ice.start_year.max()})")
display(ice.vei.value_counts(dropna=False).sort_index().to_frame("eruptions"))
print("SANITY CHECK: Eyjafjallajokull 2010 and Grimsvotn 2011 should both show VEI 4:")
display(ice[ice.volcano.isin(["Eyjafjallajokull", "Grimsvotn"]) & ice.start_year.isin([2010, 2011])])

# %% [markdown]
# ## Step 3. Financial and market data, merged with the cancellations
# Daily closing prices (April 2010) for Lufthansa, Air France-KLM, easyJet and Ryanair, plus the Euro STOXX 50 index as the market benchmark. We turn prices into daily log returns, then subtract the market's return to get an **abnormal return** (how much an airline moved beyond the market that day).
#
# **Merging problem:** the cancellations are for every calendar day (including Saturday 17 and Sunday 18 April, the worst days) but shares only trade on weekdays. So for each trading day we add up the cancellations since the previous market close. Monday 19 April therefore carries the cancellations of Saturday, Sunday and Monday. The result is one merged table.

# %%
prices = pd.read_csv(RAW / "market_prices_april2010.csv", parse_dates=["date"]).set_index("date")
FIRMS = ["LHA.DE", "AF.PA", "EZJ.L", "RYAAY"]
logret = np.log(prices).diff().dropna()
ar = logret[FIRMS].sub(logret["STOXX50E"], axis=0)           # market-adjusted abnormal returns

canc = daily.set_index("date")["cancelled_flights"]
trade_days = list(prices.index)
since_close = pd.Series({t: canc[(canc.index > p) & (canc.index <= t)].sum()
                         for p, t in zip(trade_days[:-1], trade_days[1:])}, name="cancelled_since_prev_close")

master = pd.concat([since_close, logret["STOXX50E"].rename("market_return"), ar.add_prefix("AR_")], axis=1)
master["mean_AR"] = ar.mean(axis=1)
master.index.name = "date"
master.to_csv(PROC / "master_daily_april2010.csv")
display(master.round(4))

# %% [markdown]
# ## Step 4. Settings and assumptions (everything the model assumes, in one place)
# Anything marked **ASSUMPTION** is a judgment call that you must explain in the report. Step 9 shows how much each one matters.
#
# * **Loss per flight (sourced).** IATA estimated about **USD 1.7 billion** in lost airline revenue from scheduled passenger and cargo services. Its daily chart runs Thursday 15 to Wednesday 21 April and excludes Wednesday from the total, so the figure covers 15 to 20 April. We divide it by the flights cancelled on those six days. Low (70%) and high (150%) cases are ASSUMPTIONS: IATA calls its figure conservative and leaves out passenger-assistance costs (high), while fuel savings and rebooked trips could offset revenue loss (low).
# * **Modern factor (sourced base).** EUROCONTROL's 2021 simulation: up to about 50,000 cancelled flights today versus about 104,000 in 2010, so base = 0.48. Low 0.30 and high 1.0 (no improvement) are ASSUMPTIONS.
# * **Event severity (ASSUMPTION).** A VEI 4 or larger eruption causes 10% to 100% of the 2010 disruption (most likely 50%). A VEI 3 eruption causes 0% to 20% (most likely 5%). Eruptions below VEI 3 cause no disruption.
# * **Catalog window.** 1900 to 2025 (older records are less complete); 1950 and 2000 are also tested.

# %%
VEI_THRESHOLD, CATALOG_START, CATALOG_END = 3, 1900, 2025
IATA_TOTAL_LOSS_USD = 1.7e9
IATA_LAST_DAY = "2010-04-20"
N_REF = float(daily.loc[daily.date <= IATA_LAST_DAY, "cancelled_flights"].sum())     # benchmark event size
c_base = IATA_TOTAL_LOSS_USD / N_REF
m_base = 50000 / 104000

params = pd.DataFrame({"low":  [0.7 * c_base, 0.30, 0.00, 0.10],
                       "base": [c_base,       m_base, 0.05, 0.50],
                       "high": [1.5 * c_base, 1.00, 0.20, 1.00]},
                      index=["loss_per_flight_usd", "modern_factor", "vei3_severity", "vei4_severity"])
display(params.round(3)); params.to_csv(PROC / "assumptions_used.csv")
print(f"Benchmark event: {N_REF:,.0f} cancelled flights (15-20 April) x ${c_base:,.0f} = ${N_REF * c_base / 1e9:.2f} billion")

# %% [markdown]
# ## Step 5. Hazard: how often do large Icelandic eruptions happen?
# We count eruptions with VEI at or above the threshold and divide by the number of years. The yearly count is treated as **Poisson**, which gives an exact 95% confidence interval. The table repeats this for three catalog windows. Left figure: the events. Right figure: the rates.

# %%
def freq_row(start):
    sub = ice[(ice.start_year >= start) & (ice.start_year <= CATALOG_END) & (ice.vei >= VEI_THRESHOLD)]
    n, T = len(sub), CATALOG_END - start + 1
    lo = stats.chi2.ppf(0.025, 2 * n) / 2 if n > 0 else 0.0
    hi = stats.chi2.ppf(0.975, 2 * (n + 1)) / 2
    return dict(window_start=start, years=T, n_events=n, n_vei4plus=int((sub.vei >= 4).sum()), rate_per_yr=n / T,
                rate_lo=lo / T, rate_hi=hi / T, return_period_yr=T / n if n else np.inf,
                eruptions_without_vei=int(ice[(ice.start_year >= start) & ice.vei.isna()].shape[0]))

freq = pd.DataFrame([freq_row(s) for s in sorted({CATALOG_START, 1900, 1950, 2000})])
display(freq.round(4)); freq.to_csv(PROC / "frequency_by_window.csv", index=False)

events = ice[(ice.start_year >= CATALOG_START) & (ice.vei >= VEI_THRESHOLD)].sort_values("start_year").copy()
observed = {("Eyjafjallajokull", 2010): N_ALL}            # observed cancellations (EUROCONTROL) for the one quantified event
events["observed_cancelled_flights"] = [observed.get((v, y), np.nan) for v, y in zip(events.volcano, events.start_year)]
display(events[["volcano", "start_year", "vei", "observed_cancelled_flights"]].reset_index(drop=True))
events.to_csv(PROC / "iceland_events_vei3plus.csv", index=False)

fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
col = {3: "tab:orange", 4: "tab:red", 5: "black", 6: "black"}
ax[0].scatter(events.start_year, events.vei, c=[col.get(int(v), "gray") for v in events.vei], s=45)
ax[0].set(xlabel="Start year", ylabel="VEI", title=f"Icelandic eruptions with VEI >= {VEI_THRESHOLD}", yticks=[3, 4, 5, 6])
ax[1].errorbar(freq.window_start.astype(str), freq.rate_per_yr,
               yerr=[freq.rate_per_yr - freq.rate_lo, freq.rate_hi - freq.rate_per_yr], fmt="o", capsize=4)
ax[1].set(xlabel="Catalog window start year", ylabel="Eruptions per year", title="Rate with 95% confidence interval")
fig.tight_layout(); fig.savefig(FIG / "fig1_hazard.png", dpi=200); plt.show()

# %% [markdown]
# ## Step 6. Vulnerability: what a disruption looks like day by day
# Left: 2010 cancellations with a gamma-shaped and a cubic curve (eight points, so **descriptive only**). Right: daily loss at the base cost per flight. The last two days are lighter because IATA's total stops at 20 April.

# %%
t = daily.day.values + 0.5
y = daily.cancelled_flights.values.astype(float)
n = len(y)
gamma_shape = lambda t, A, k, th: A * t ** k * np.exp(-t / th)

def score(yhat, k):
    rss = np.sum((y - yhat) ** 2)
    return dict(r2=1 - rss / np.sum((y - y.mean()) ** 2), rmse=np.sqrt(rss / n),
                aicc=n * np.log(rss / n) + 2 * k + 2 * k * (k + 1) / (n - k - 1))

p_g, _ = optimize.curve_fit(gamma_shape, t, y, p0=[y.max() / 3, 2.0, 2.0], maxfev=20000)
fit_g, fit_c = gamma_shape(t, *p_g), np.polyval(np.polyfit(t, y, 3), t)
fit_stats = pd.DataFrame({"gamma": score(fit_g, 3), "cubic": score(fit_c, 4)}).T
display(fit_stats.round(3)); fit_stats.to_csv(PROC / "curve_fit_stats.csv")

labels = daily.date.dt.strftime("%d %b")
fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
ax[0].plot(labels, y, "ko-", label="EUROCONTROL estimate")
ax[0].plot(labels, fit_g, "--", label=f"gamma (R2 = {fit_stats.loc['gamma','r2']:.2f})")
ax[0].plot(labels, fit_c, ":", label=f"cubic (R2 = {fit_stats.loc['cubic','r2']:.2f})")
ax[0].set(ylabel="Cancelled flights per day", title="2010 cancellations"); ax[0].legend(fontsize=8)
ax[1].bar(labels, y * c_base / 1e6, color=["0.35"] * 6 + ["0.75"] * 2)
ax[1].set(ylabel="Loss at base cost per flight (USD millions)", title="Estimated daily loss")
for a in ax: a.tick_params(axis="x", rotation=45)
fig.tight_layout(); fig.savefig(FIG / "fig2_event_curve.png", dpi=200); plt.show()
peak = daily.loc[daily.cancelled_flights.idxmax()]
print(f"Peak day: {peak.date:%d %B} with {peak.cancelled_flights:,.0f} cancelled flights (about ${peak.cancelled_flights * c_base / 1e6:,.0f} million)")
n19 = int(daily.loc[daily.date == "2010-04-19", "cancelled_flights"].iloc[0])
print(f"Cross-check: IATA's USD 418 million for 19 April / {n19:,} flights = ${418e6 / n19:,.0f} per flight "
      f"(our range: ${params.loc['loss_per_flight_usd','low']:,.0f} to ${params.loc['loss_per_flight_usd','high']:,.0f})")

# %% [markdown]
# ## Step 7. Cross-check with a second data source: did airline share prices move with the cancellations?
# **Event window:** 15 to 22 April 2010 (six trading days). **Baseline:** abnormal returns on the seven trading days before (6 to 14 April). For each airline we add up the abnormal returns over the event window (the *cumulative abnormal return*, CAR) and compare it with the baseline's typical daily size. With a baseline this short the test has little power, so treat this as supporting evidence only. The right figure compares the average abnormal return each day with that day's cancellations.

# %%
event = ar.loc["2010-04-15":"2010-04-22"]; base_ar = ar.loc["2010-04-06":"2010-04-14"]
k = len(event)
car = event.sum()
z = (car - k * base_ar.mean()) / (base_ar.std(ddof=1) * np.sqrt(k))
car_tab = pd.DataFrame({"CAR_percent": car * 100, "baseline_daily_sd_percent": base_ar.std(ddof=1) * 100, "z_score": z})
car_tab.loc["Average of four airlines"] = [event.mean(axis=1).sum() * 100, base_ar.mean(axis=1).std(ddof=1) * 100,
                                          (event.mean(axis=1).sum() - k * base_ar.mean(axis=1).mean()) / (base_ar.mean(axis=1).std(ddof=1) * np.sqrt(k))]
display(car_tab.round(2)); car_tab.to_csv(PROC / "event_study_car.csv")

ev = master.loc["2010-04-15":"2010-04-22"]
r_p, p_p = stats.pearsonr(ev.cancelled_since_prev_close, ev.mean_AR)
r_s, p_s = stats.spearmanr(ev.cancelled_since_prev_close, ev.mean_AR)
print(f"Daily average abnormal return vs cancellations since previous close (n = {len(ev)} trading days): "
      f"Pearson r = {r_p:.2f} (p = {p_p:.2f}), Spearman rho = {r_s:.2f} (p = {p_s:.2f})")

fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
ax[0].bar(car_tab.index[:4], car_tab.CAR_percent[:4], color="0.4"); ax[0].axhline(0, c="k", lw=0.8)
ax[0].set(ylabel="Cumulative abnormal return, 15-22 April (%)", title="Share-price reaction beyond the market")
ax[0].tick_params(axis="x", rotation=20)
ax[1].scatter(ev.cancelled_since_prev_close / 1000, ev.mean_AR * 100, c="0.2")
for d, r in ev.iterrows():
    ax[1].annotate(d.strftime("%d %b"), (r.cancelled_since_prev_close / 1000, r.mean_AR * 100), fontsize=8, xytext=(3, 3), textcoords="offset points")
ax[1].axhline(0, c="k", lw=0.8)
ax[1].set(xlabel="Cancelled flights since previous close (thousands)", ylabel="Average abnormal return (%)", title="Daily reaction vs disruption")
fig.tight_layout(); fig.savefig(FIG / "fig3_market_crosscheck.png", dpi=200); plt.show()

# %% [markdown]
# ## Step 8. Risk: simulate 50,000 years
# Each simulated year: (1) draw an eruption rate that reflects our uncertainty about it, (2) draw how many large eruptions occur, (3) decide whether each is VEI 4+ or VEI 3, (4) draw its severity, the modern factor and the loss per flight, (5) cancelled flights = 2010 benchmark x severity x modern factor, and loss = cancelled flights x loss per flight. Most years have no loss; a few have large losses.

# %%
N_SIM = 50000
fr = freq[freq.window_start == CATALOG_START].iloc[0]
n3, n4, T = int(fr.n_events), int(fr.n_vei4plus), int(fr.years)
print(f"Base window {CATALOG_START}-{CATALOG_END}: {n3} eruptions with VEI >= {VEI_THRESHOLD}, {n4} of them VEI 4+")

tri = lambda name: rng.triangular(params.loc[name, "low"], params.loc[name, "base"], params.loc[name, "high"], N_SIM)
lam = rng.gamma(n3 + 0.5, 1 / T, N_SIM)                    # uncertain yearly rate
p4 = rng.beta(n4 + 0.5, (n3 - n4) + 0.5, N_SIM)            # uncertain share of events that are VEI 4+
c, m, s3, s4 = tri("loss_per_flight_usd"), tri("modern_factor"), tri("vei3_severity"), tri("vei4_severity")

n_ev = rng.poisson(lam)
yr = np.repeat(np.arange(N_SIM), n_ev)
is4 = rng.random(len(yr)) < p4[yr]
sev = np.where(is4, s4[yr], s3[yr])
event_loss = N_REF * sev * m[yr] * c[yr]
annual = np.bincount(yr, weights=event_loss, minlength=N_SIM)

EAL = annual.mean()
EAL_no_improvement = (N_REF * sev * c[yr]).sum() / N_SIM
cond_eal = lam * (p4 * s4 + (1 - p4) * s3) * N_REF * m * c
share_vei4 = event_loss[is4].sum() / event_loss.sum()

summary = {"Expected annual loss (USD millions)": EAL / 1e6,
           "EAL, 5th percentile of input uncertainty (USD millions)": np.quantile(cond_eal, .05) / 1e6,
           "EAL, 95th percentile of input uncertainty (USD millions)": np.quantile(cond_eal, .95) / 1e6,
           "Probability of at least one disruptive eruption in a year": (annual > 0).mean(),
           "Share of expected loss from VEI 4+ eruptions": share_vei4,
           "Median loss of one disruptive event (USD millions)": np.median(event_loss) / 1e6,
           "EAL if modern factor = 1, no improvement (USD millions)": EAL_no_improvement / 1e6,
           "Reduction in EAL due to modern procedures": 1 - EAL / EAL_no_improvement}
for rp in (10, 20, 50, 100):
    summary[f"Annual loss at {rp}-year return period (USD millions)"] = np.quantile(annual, 1 - 1 / rp) / 1e6
summary = pd.Series(summary, name="value")
display(summary.round(3)); summary.to_csv(PROC / "risk_summary.csv")

# %% [markdown]
# ## Step 9. Uncertainty: which assumption matters most?
# **Tornado chart:** one input at a time moves from its low to its high value (others at base); longer bars mean more influence. **Rank correlations:** how strongly each simulated input is linked to the expected annual loss (near +1 or -1 = strong, near 0 = weak).

# %%
def eal_formula(rate, p4_, s3_, s4_, c_, m_):
    return rate * (p4_ * s4_ + (1 - p4_) * s3_) * N_REF * c_ * m_

P = params["base"]
base_in = dict(rate=fr.rate_per_yr, p4_=n4 / n3, s3_=P.vei3_severity, s4_=P.vei4_severity, c_=P.loss_per_flight_usd, m_=P.modern_factor)
b05, b95 = stats.beta.ppf([0.05, 0.95], n4 + 0.5, n3 - n4 + 0.5)
ranges = dict(rate=(fr.rate_lo, fr.rate_hi), p4_=(b05, b95),
              s3_=tuple(params.loc["vei3_severity", ["low", "high"]]), s4_=tuple(params.loc["vei4_severity", ["low", "high"]]),
              c_=tuple(params.loc["loss_per_flight_usd", ["low", "high"]]), m_=tuple(params.loc["modern_factor", ["low", "high"]]))
names = dict(rate="Eruption rate", p4_="Share of VEI 4+", s3_="VEI 3 severity", s4_="VEI 4+ severity", c_="Loss per flight", m_="Modern factor")
base_eal = eal_formula(**base_in)
tor = pd.DataFrame([{"input": names[k], "eal_low": eal_formula(**{**base_in, k: lo}) / 1e6,
                     "eal_high": eal_formula(**{**base_in, k: hi}) / 1e6} for k, (lo, hi) in ranges.items()])
tor["spread"] = (tor.eal_high - tor.eal_low).abs(); tor = tor.sort_values("spread")
display(tor.round(1)); tor.to_csv(PROC / "tornado.csv", index=False)
print(f"Base-case EAL (all inputs at base): ${base_eal / 1e6:.1f} million. The simulation mean above is higher because it averages over skewed uncertainty.")

fig, ax = plt.subplots(figsize=(6.5, 3.6))
for i, r in enumerate(tor.itertuples()):
    ax.barh(i, r.eal_low - base_eal / 1e6, left=base_eal / 1e6, color="0.3")
    ax.barh(i, r.eal_high - base_eal / 1e6, left=base_eal / 1e6, color="0.7")
ax.set_yticks(range(len(tor))); ax.set_yticklabels(tor.input); ax.axvline(base_eal / 1e6, c="k")
ax.set(xlabel="Expected annual loss (USD millions)", title="One-at-a-time sensitivity (dark = low value, light = high value)")
fig.tight_layout(); fig.savefig(FIG / "fig5_tornado.png", dpi=200); plt.show()

draws = {"Eruption rate": lam, "Share of VEI 4+": p4, "VEI 3 severity": s3, "VEI 4+ severity": s4, "Loss per flight": c, "Modern factor": m}
rank = pd.Series({k_: stats.spearmanr(v, cond_eal)[0] for k_, v in draws.items()}, name="rank correlation with EAL").sort_values(key=abs, ascending=False)
display(rank.round(2).to_frame()); rank.to_csv(PROC / "rank_correlations.csv")

# %% [markdown]
# ## Step 10. Loss-exceedance curve and the numbers for your report
# The curve shows how often a given annual loss is exceeded (return period = 1 / probability). The last cell prints the numbers to copy into the report.

# %%
s = np.sort(annual)[::-1]
ret = len(s) / np.arange(1, len(s) + 1)
pos = s > 0
fig, ax = plt.subplots(figsize=(6.5, 3.6))
ax.loglog(ret[pos], s[pos] / 1e6)
ax.axhline(EAL / 1e6, ls="--", c="gray"); ax.text(ret[pos].max() * 0.4, EAL / 1e6 * 1.15, "expected annual loss", fontsize=8, ha="right")
ax.set(xlabel="Return period (years)", ylabel="Annual loss (USD millions)", title="Loss-exceedance curve")
fig.tight_layout(); fig.savefig(FIG / "fig4_exceedance.png", dpi=200); plt.show()

print("NUMBERS FOR THE REPORT")
print(f"- Cancelled flights 15-22 April 2010: {N_ALL:,.0f}; 15-20 April (IATA window): {N_REF:,.0f}")
print(f"- Base loss per flight: ${c_base:,.0f} (low ${params.loc['loss_per_flight_usd','low']:,.0f}, high ${params.loc['loss_per_flight_usd','high']:,.0f})")
print(f"- Eruptions VEI>={VEI_THRESHOLD}, {CATALOG_START}-{CATALOG_END}: {n3} (VEI 4+: {n4}); rate {fr.rate_per_yr:.3f}/yr, 95% CI {fr.rate_lo:.3f}-{fr.rate_hi:.3f}")
print(f"- Expected annual loss: ${EAL / 1e6:,.0f} million (5th-95th pct of input uncertainty: ${np.quantile(cond_eal, .05) / 1e6:,.0f}-{np.quantile(cond_eal, .95) / 1e6:,.0f} million)")
print(f"- Chance of at least one disruptive eruption in a year: {(annual > 0).mean():.1%}")
print(f"- Share of expected loss from VEI 4+: {share_vei4:.1%}")
print(f"- EAL is {EAL / (N_REF * c_base):.1%} of one 2010-sized loss per year")
print(f"- Modern procedures reduce EAL by {1 - EAL / EAL_no_improvement:.0%}")
print("Figures are in the figures folder and tables in data/processed. Done.")

# %%
# %%
# Evidence from the Lerner et al. (2026) airport-impact dataset (Supplementary File S1)
SUPP = RAW / "lerner_supplement"
s1 = pd.read_excel(SUPP / "Supp_File_1.xlsx", sheet_name="Data")

ice_s1 = s1[s1.Volc_Country.astype(str).str.contains("Iceland")]
display(ice_s1[["Year", "Airport", "Volcano", "Hazard", "Days_airport_closed", "Notes"]])

ev44 = ice[(ice.start_year >= 1944) & (ice.vei >= 3)].copy()
ev44["airport_impact_recorded"] = ev44.start_year.isin(set(ice_s1.Year))
share = ev44.groupby(ev44.vei.astype(int)).airport_impact_recorded.agg(["count", "sum"])
share.columns = ["eruptions", "with_recorded_airport_impact"]
share["share"] = (share.with_recorded_airport_impact / share.eruptions).round(2)
display(share)
share.to_csv(PROC / "iceland_airport_impact_share.csv")
# %%
# %%
def simulate(par, n_sim=50000, seed=546):
    r = np.random.default_rng(seed)
    tri = lambda k: r.triangular(par.loc[k, "low"], par.loc[k, "base"], par.loc[k, "high"], n_sim)
    lam_ = r.gamma(n3 + 0.5, 1 / T, n_sim); p4_ = r.beta(n4 + 0.5, n3 - n4 + 0.5, n_sim)
    c_, m_, s3_, s4_ = tri("loss_per_flight_usd"), tri("modern_factor"), tri("vei3_severity"), tri("vei4_severity")
    yr_ = np.repeat(np.arange(n_sim), r.poisson(lam_))
    is4_ = r.random(len(yr_)) < p4_[yr_]
    loss_ = N_REF * np.where(is4_, s4_[yr_], s3_[yr_]) * m_[yr_] * c_[yr_]
    ann = np.bincount(yr_, weights=loss_, minlength=n_sim)
    return {"Expected annual loss (USD millions)": ann.mean() / 1e6,
            "Share of expected loss from VEI 4+": loss_[is4_].sum() / loss_.sum(),
            "Annual loss, 50-year return period (USD millions)": np.quantile(ann, 0.98) / 1e6,
            "Annual loss, 100-year return period (USD millions)": np.quantile(ann, 0.99) / 1e6}

params_B = params.copy()
params_B.loc["vei3_severity"] = [0.0, 0.001, 0.01]
scen = pd.DataFrame({"A: baseline assumptions": simulate(params), "B: evidence-informed VEI 3": simulate(params_B)})
display(scen.round(3)); scen.to_csv(PROC / "scenario_comparison.csv")
# %%
# %%
# AAL, VaR (return-period loss) and TVaR from the same Monte Carlo simulation
def simulate_annual(par, n_sim=50000, seed=546):
    r = np.random.default_rng(seed)
    tri = lambda k: r.triangular(par.loc[k, "low"], par.loc[k, "base"], par.loc[k, "high"], n_sim)
    lam_ = r.gamma(n3 + 0.5, 1 / T, n_sim); p4_ = r.beta(n4 + 0.5, n3 - n4 + 0.5, n_sim)
    c_, m_, s3_, s4_ = tri("loss_per_flight_usd"), tri("modern_factor"), tri("vei3_severity"), tri("vei4_severity")
    yr_ = np.repeat(np.arange(n_sim), r.poisson(lam_))
    is4_ = r.random(len(yr_)) < p4_[yr_]
    loss_ = N_REF * np.where(is4_, s4_[yr_], s3_[yr_]) * m_[yr_] * c_[yr_]
    return np.bincount(yr_, weights=loss_, minlength=n_sim)

ann = simulate_annual(params)
aal = ann.mean()
rows = []
for rp in (25, 50, 100, 250):
    var_ = np.quantile(ann, 1 - 1 / rp)
    rows.append({"Return period (yr)": rp, "VaR (USD M)": var_ / 1e6, "TVaR (USD M)": ann[ann >= var_].mean() / 1e6})
risk = pd.DataFrame(rows).set_index("Return period (yr)")
risk["TVaR / AAL"] = risk["TVaR (USD M)"] / (aal / 1e6)
print(f"AAL = {aal/1e6:.2f} USD M")
display(risk.round(1)); risk.to_csv(PROC / "var_tvar_table.csv")
# %%
