"""
Cross-sectional momentum backtest: S&P 500, 12-1 signal, sector-capped top N,
with a per-stock stop-loss checked on DAILY closes.

v2 (29 Sep 2026). Replaces v1's monthly `.clip()` stop proxy (archived in
_archive/). v1 floored every bad month at exactly -15%, which can only flatter
Sharpe: it never saw gap-downs, never saw mid-month stop-outs, never whipsawed.

This version walks each holding day by day and compares three variants:
  NO_STOP     hold every name to month-end
  FIXED       exit when close <= entry * (1 - FIXED_STOP_PCT)
  VOL_SCALED  exit when close <= entry * (1 - s), where s = VOL_K x the
              stock's own trailing 1-month volatility, clipped to
              [VOL_FLOOR, VOL_CAP]

After a stop fires, that slot sits in CASH (0% return) until the next monthly
rebalance. No mid-month replacement.

LIVE RULE: VOL_SCALED (switched 29 Sep 2026). FIXED 10% was the pre-committed
default and VOL_SCALED the one pre-named alternative, to be adopted only if it
won by a wide margin. On the first real run (Sep 2023-Jul 2026) it did:
Sharpe 1.74 vs 1.41, max DD -26.6% vs -35.5%, 0 vs 19 whipsaws. A 10% stop sat
inside normal noise for these names. NO_STOP scored best in-sample, but the
sample has no momentum crash; the stop is kept as crash insurance.
Don't re-tune VOL_K / floor / cap to this sample.

Known limitations (don't overclaim these numbers):
  * Survivorship bias: the universe is TODAY's S&P 500 constituents, so names
    that dropped out of the index over the sample are missing.
  * Exit is at the trigger day's close. Live you sell next session, so real
    fills will sometimes be worse (gaps).
  * Drawdown is measured on month-end values; intra-month drawdown is deeper.
  * ~3-4 years of monthly data is a small sample.
"""
import yfinance as yf
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
from datetime import datetime, timedelta

# ============================================================
# CONFIG
# ============================================================
TOP_N = 6                 # live book size
SECTOR_CAP = 2            # max names per GICS sector (live rule)
LOOKBACK_YEARS = 20
MIN_MONTHS_HISTORY = 47   # corporate-action / short-history filter (unchanged)
RISK_FREE_ANNUAL = 0.04

FIXED_STOP_PCT = 0.10     # comparison only (was the live rule until 29 Sep 2026)
VOL_K = 1.5               # LIVE RULE; keep VOL_* in sync with portfolio_monitor.py
VOL_WINDOW_DAYS = 63      # ~3 months of daily returns to estimate vol
VOL_FLOOR = 0.08
VOL_CAP = 0.25

LIVE_VARIANT = "VOL_SCALED"
VARIANTS = ["NO_STOP", "FIXED", "VOL_SCALED"]

print("Step 1: Libraries loaded")

# ============================================================
# UNIVERSE + DATA
# ============================================================
print("Step 2: Fetching S&P 500 universe...")
url = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
sp500 = pd.read_csv(url)
tickers = sp500["Symbol"].str.replace(".", "-", regex=False).tolist()
sector_map = dict(zip(
    sp500["Symbol"].str.replace(".", "-", regex=False),
    sp500["GICS Sector"],
))
print(f"Step 3: Universe ready: {len(tickers)} stocks")

end_date = datetime.today()
start_date = end_date - timedelta(days=365 * LOOKBACK_YEARS)
print(f"Step 4: Downloading {LOOKBACK_YEARS} years of daily closes...")
daily = yf.download(tickers, start=start_date, end=end_date,
                    auto_adjust=True, progress=False)["Close"].sort_index()
print(f"Step 5: Download complete. Shape: {daily.shape}")
if daily.dropna(how="all").empty:
    raise SystemExit("No price data downloaded (network / Yahoo issue). Nothing to backtest.")

monthly_prices = daily.resample("ME").last()
valid = monthly_prices.columns[monthly_prices.notna().sum() >= MIN_MONTHS_HISTORY]
daily = daily[valid]
monthly_prices = monthly_prices[valid]
print(f"Step 5b: After history filter: {len(valid)} stocks")

# 12-1 momentum: at month-end t, score = P[t-1] / P[t-12] - 1 (skips month t)
momentum = monthly_prices.shift(1).pct_change(periods=11, fill_method=None)

# trailing 1-month vol, estimated from daily returns
daily_ret = daily.pct_change(fill_method=None)
vol_1m = daily_ret.rolling(VOL_WINDOW_DAYS).std() * np.sqrt(21)
print("Step 6: Signal and volatility computed")


# ============================================================
# HELPERS
# ============================================================
def pick_sector_capped(scores, n, cap):
    """Highest scores first, skipping a name once its sector has `cap` names."""
    picked, counts = [], {}
    for stock in scores.sort_values(ascending=False).index:
        sec = sector_map.get(stock)
        if sec is None or counts.get(sec, 0) >= cap:
            continue
        picked.append(stock)
        counts[sec] = counts.get(sec, 0) + 1
        if len(picked) == n:
            break
    return picked


def vol_stop_pct(stock, asof):
    v = vol_1m.loc[:asof, stock].dropna()
    if v.empty:
        return FIXED_STOP_PCT
    return float(np.clip(VOL_K * v.iloc[-1], VOL_FLOOR, VOL_CAP))


def simulate_stop(ratio, stop_pct):
    """ratio = daily close / entry over the holding month.
    Returns (holding-month return, stop date or None). After a stop the
    slot is cash, so the return is frozen at the trigger-day close."""
    hit = ratio <= 1 - stop_pct
    if hit.any():
        d = hit.idxmax()           # first True
        return ratio.loc[d] - 1, d
    return ratio.iloc[-1] - 1, None


def metrics(r):
    rf = RISK_FREE_ANNUAL / 12
    cum = (1 + r).cumprod()
    return {
        "Ann. return": cum.iloc[-1] ** (12 / len(r)) - 1,
        "Ann. Sharpe": (r.mean() - rf) / r.std() * np.sqrt(12),
        "Max DD (month-end)": ((cum - cum.cummax()) / cum.cummax()).min(),
        "Worst month": r.min(),
        "Best month": r.max(),
    }


# ============================================================
# BACKTEST
# ============================================================
month_ends = monthly_prices.index
current_month_end = pd.Timestamp(datetime.today().date()) + pd.offsets.MonthEnd(0)

rows, bottom_rows = [], []
for i in range(len(month_ends) - 1):
    t, t_next = month_ends[i], month_ends[i + 1]
    if t_next >= current_month_end:       # holding month not finished yet
        break
    scores = momentum.loc[t].dropna()
    if scores.empty:
        continue

    picks = pick_sector_capped(scores, TOP_N, SECTOR_CAP)
    entry_row = daily.loc[:t].iloc[-1]    # last close on/before month-end
    path = daily.loc[(daily.index > t) & (daily.index <= t_next)]

    for stock in picks:
        entry = entry_row[stock]
        p = path[stock].ffill().dropna()
        if pd.isna(entry) or p.empty:
            continue
        ratio = p / entry
        vstop = vol_stop_pct(stock, t)
        r_fixed, d_fixed = simulate_stop(ratio, FIXED_STOP_PCT)
        r_vol, d_vol = simulate_stop(ratio, vstop)
        rows.append({
            "date": t, "stock": stock, "sector": sector_map.get(stock),
            "NO_STOP": ratio.iloc[-1] - 1,
            "FIXED": r_fixed, "FIXED_hit": d_fixed is not None,
            "VOL_SCALED": r_vol, "VOL_hit": d_vol is not None,
            "vol_stop_pct": vstop,
        })

    # reference benchmark kept from v1: bottom-N by momentum, no stop, no cap
    bottom = scores.sort_values().index[:TOP_N]
    fwd = monthly_prices.loc[t_next, bottom] / monthly_prices.loc[t, bottom] - 1
    bottom_rows.append({"date": t, "bottom": fwd.mean()})

trades = pd.DataFrame(rows)
bottom_ret = pd.DataFrame(bottom_rows).set_index("date")["bottom"]
port = trades.groupby("date")[VARIANTS].mean()
print(f"Step 7: Backtest complete: {len(port)} holding months, {len(trades)} position-months")

# ============================================================
# RESULTS
# ============================================================
table = pd.DataFrame({v: metrics(port[v]) for v in VARIANTS})
for v in VARIANTS:
    table.loc["Hit rate vs bottom-N", v] = (port[v] > bottom_ret.reindex(port.index)).mean()

n_fixed = int(trades["FIXED_hit"].sum())
n_vol = int(trades["VOL_hit"].sum())
whip_fixed = int((trades["FIXED_hit"] & (trades["NO_STOP"] > 0)).sum())
whip_vol = int((trades["VOL_hit"] & (trades["NO_STOP"] > 0)).sum())

pd.set_option("display.float_format", lambda x: f"{x:,.4f}")
print(f"\n===== TOP {TOP_N}, SECTOR CAP {SECTOR_CAP}, DAILY-CHECKED STOPS =====")
print(f"Sample: {port.index.min():%b %Y} to {port.index.max():%b %Y} ({len(port)} months)")
print(table.to_string())
print(f"\nStops fired  | FIXED {FIXED_STOP_PCT:.0%}: {n_fixed} of {len(trades)} position-months "
      f"({whip_fixed} whipsaws: stopped out, then finished the month above entry)")
print(f"             | VOL_SCALED (k={VOL_K}, {VOL_FLOOR:.0%}-{VOL_CAP:.0%}): {n_vol} "
      f"({whip_vol} whipsaws); median stop distance {trades['vol_stop_pct'].median():.1%}")
if len(port) < 36:
    print("NOTE: fewer than 36 months in sample; treat Sharpe differences as noise.")
print("NOTE: survivorship bias (today's constituents) likely flatters all three variants.")

port.join(bottom_ret).to_csv("backtest_monthly_returns.csv")
trades.to_csv("backtest_positions.csv", index=False)
print("Saved backtest_monthly_returns.csv and backtest_positions.csv")

# ============================================================
# NEXT REBALANCE: SIGNAL + STOP LEVELS
# ============================================================
latest_date = month_ends[-1]
latest_scores = momentum.loc[latest_date].dropna()
latest_picks = pick_sector_capped(latest_scores, TOP_N, SECTOR_CAP)
last_close = daily.iloc[-1]

print(f"\n===== SIGNAL: SECTOR-CAPPED TOP {TOP_N} (signal month {latest_date:%B %Y}) =====")
print(f"Live rule: {LIVE_VARIANT} stop = {VOL_K} x 1-month vol, clipped {VOL_FLOOR:.0%}-{VOL_CAP:.0%}; "
      "daily close; cash until next rebalance")
print(f"{'#':>4} | {'Ticker':6} | {'Sector':26} | {'12-1 mom':>9} | {'Last':>9} | {'Stop %':>6} | {'Stop @ last':>11}")
ranks = latest_scores.rank(ascending=False)
for s in latest_picks:
    px = last_close[s]
    sp = vol_stop_pct(s, daily.index[-1])
    print(f"{int(ranks[s]):4d} | {s:6} | {str(sector_map.get(s))[:26]:26} | "
          f"{latest_scores[s]:9.2%} | {px:9.2f} | {sp:6.1%} | {px * (1 - sp):11.2f}")
print("(Real stop = your FILL price x (1 - Stop %). After you trade, update positions.json "
      "with the fills; portfolio_monitor.py freezes each name's Stop % on its first run.)")

# ============================================================
# CHART
# ============================================================
fig, ax = plt.subplots(figsize=(12, 6))
styles = {"NO_STOP": ("#4D9DFF", "--"), "FIXED": ("#00C897", "-"), "VOL_SCALED": ("#F5A623", "-")}
for v in VARIANTS:
    c, ls = styles[v]
    ax.plot(port.index, (1 + port[v]).cumprod(), color=c, linestyle=ls, linewidth=2.2, label=v)
ax.set_title(f"Momentum top {TOP_N} (sector-capped): stop-loss variants, daily-checked",
             fontsize=13, fontweight="bold", pad=15)
ax.set_xlabel("Date")
ax.set_ylabel("Portfolio value ($1 invested)")
ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.1f}x"))
ax.legend()
ax.grid(True, alpha=0.3)
plt.tight_layout()
plt.savefig("momentum_chart_stop_variants.png", dpi=150, bbox_inches="tight")
if __name__ == "__main__" and plt.get_backend().lower() != "agg":
    plt.show()
print("\nDone.")
