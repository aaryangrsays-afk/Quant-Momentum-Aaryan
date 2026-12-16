# Quantitative Momentum Strategy

> A cross-sectional momentum strategy on the S&P 500, built from scratch by a
> Year 2 Computer Science & Business student at NTU. It runs live with real
> money on Interactive Brokers, rebalances monthly, and is monitored daily by
> an automated GitHub Actions job.

---

## Overview

The project started from first principles (pulling prices, computing returns,
building a signal) and grew through several rounds of backtesting, bug
fixing and live deployment.

The main finding so far: momentum does show up cross-sectionally in US large
caps, but results are very sensitive to market regime, data quality and
implementation details. Most of the useful lessons came from running it live,
not from the backtest.

---

## Strategy (live version)

| Rule | Setting |
|---|---|
| Universe | S&P 500 constituents (~500 stocks) |
| Signal | 12-1 month momentum: return from t-12 to t-1, skipping the latest month to avoid short-term reversal (Jegadeesh & Titman, 1993) |
| Selection | Rank all stocks each month; hold the top **6** |
| Sector cap | Max **2** names per GICS sector |
| Weighting | Equal weight |
| Rebalance | Monthly, first trading day |
| Risk overlay | Per-stock volatility-scaled stop: clip(1.5 × 1-month vol, 8%, 25%) below entry, frozen at entry. On a stop, sell next session and hold cash until the next rebalance |
| Data checks | Extreme scores (>200%) are verified manually before trading; corporate actions (reverse splits, spin-offs) are screened out |

Six names is a capital constraint of a small personal account, not the
optimal portfolio size. See the strategy note at the top of the trading log.

The stop-loss stays in the live rules on purpose, as an out-of-sample test.
The point-in-time backtest says it costs return; live trading through the
July 2027 rebalance will show whether that holds. It will then be dropped
unless it clearly limited single-name losses.

---

## Backtest Results

**Live configuration** (top 6, sector-capped, stops checked on daily closes), Sep 2023 to Jul 2026:

| Metric | Vol-scaled stop (live rule) | Fixed 10% stop |
|---|---|---|
| Annualised Sharpe | 1.74 | 1.41 |
| Max drawdown (month-end) | -26.6% | -35.5% |
| Whipsaws | 0 | 19 |

The stop rule was chosen before testing and has not been re-tuned to this
sample. See the robustness check below: over a longer, point-in-time sample
the stop did not pay for itself.

**Original research version** (top 25, equal weight, no sector cap):

| Metric | Value |
|---|---|
| Annualised Sharpe | 1.76 |
| Avg monthly return, top 25 / bottom 25 | 4.76% / 0.91% |
| Max drawdown | -17.96% |
| Hit rate | 66.67% |

Both tables above are short-window, in-sample backtests on today's S&P 500
list, so they carry survivorship bias and should be read as optimistic.

### Robustness check: point-in-time universe, 2007-2026

research/quant_momentum_pit.py re-runs the live rules over 227 months using
**point-in-time index membership** (only stocks actually in the index each
month), **15bp per-side trading costs**, and **stops filled at the next day's
open**, including the 2008, 2009, 2020 and 2022 crash windows.

| | Today's constituents | Point-in-time |
|---|---|---|
| Annualised Sharpe | 0.96 | 0.30 |

- **Survivorship bias was worth ~29 percentage points of annualised return.**
  Much of the headline backtest came from only testing stocks that survived.
- **The volatility-scaled stop didn't help.** Versus holding through the
  month, it reduced return and deepened max drawdown: stops filled through
  their trigger on gap-downs, and stopped-out names often re-qualified at
  higher prices the next month.
- Remaining limitation: free data has no prices for most delisted companies,
  so some survivorship bias is still left in the point-in-time result.

---

## Key Findings

- **A signal bug that looked like a strategy.** Early versions ranked on
  1-month returns instead of the standard 12-1 month lookback. Fixing the
  signal improved every metric and became the production version.
  research/legacy_backtest_1m.py keeps the original for reference.
- **Overlapping windows inflate R².** A first regression showed R² ≈ 0.90.
  With non-overlapping monthly returns it fell to ≈ 0.0003: no predictive
  power. Momentum works better as a cross-sectional ranking than as a
  return forecast for single stocks.
- **ML didn't help at this data size.** A Random Forest on 1/3/6/12-month
  momentum features gave a negative test R² (-0.06), worse than predicting
  the mean. With this few observations, the problem was data, not the model.
- **Corporate actions corrupt signals silently.** DuPont's reverse split
  (scored +184%) and the SanDisk spin-off from Western Digital (scored
  +5,197%) both reached the top of the ranking before being caught and
  excluded.
- **Implementation details matter in live trading.** A 0.0007-share "ghost"
  position, fractional-share sell sizing and stop fills that gap through the
  stop level are all documented in the trading log.

---

## Live Deployment

- **Broker:** Interactive Brokers, small real-money account (~USD 250 at launch)
- **Monitoring:** scripts/portfolio_monitor.py runs on **GitHub Actions**
  every US trading day (07:00 SGT, after the US close). It prices each
  position, emails a daily report, alerts on any >3% daily move, and flags
  any stop-loss breach. Newly frozen stop levels are committed back to
  live/positions.json.
- **Record keeping:** every rebalance, fill price, stop exit, realised P&L
  and mistake is logged in [live/trading_log.md](live/trading_log.md).

Current positions are in [live/positions.json](live/positions.json).

---

## Project Structure

~~~
Quant-Momentum-Aaryan/
├── src/
│   └── quant_momentum.py          # Live signal generation + backtest
├── research/
│   ├── quant_momentum_pit.py      # Point-in-time robustness backtest (costs, next-open stops, crash windows)
│   └── legacy_backtest_1m.py      # Original 1-month-signal backtest (kept for reference)
├── scripts/
│   └── portfolio_monitor.py       # Daily monitor: pricing, alerts, vol-scaled stops, email
├── live/
│   ├── positions.json             # Current live positions and frozen stop levels
│   └── trading_log.md             # Full rebalance and decision history
├── .github/workflows/
│   └── portfolio-monitor.yml      # Scheduled GitHub Actions job
├── Research_Journal.md            # Running research notes
└── requirements.txt
~~~

---

## How to Run

~~~bash
pip install -r requirements.txt

# Current signal and backtest for the live rules
python src/quant_momentum.py

# 20-year point-in-time robustness check (slow: downloads ~1,000 tickers)
python research/quant_momentum_pit.py

# Monitor (needs GMAIL_APP_PASSWORD set to send email)
python scripts/portfolio_monitor.py
~~~

---

## Next Steps

- Multi-factor model adding value (book-to-market) and quality (gross
  profitability) to momentum (Fama & French, 1992; Novy-Marx, 2013)
- Monthly benchmark tracking against SPY
- Better automated corporate-action detection

---

## Tech Stack

Python, pandas, NumPy, scikit-learn, yfinance, matplotlib, GitHub Actions, smtplib

---

## References

- Jegadeesh, N. and Titman, S. (1993). Returns to buying winners and selling
  losers: Implications for stock market efficiency. *Journal of Finance*.
- Fama, E. and French, K. (1992). The cross-section of expected stock returns.
  *Journal of Finance*.
- Novy-Marx, R. (2013). The other side of value: The gross profitability
  premium. *Journal of Financial Economics*.
- Asness, C., Moskowitz, T. and Pedersen, L. (2013). Value and momentum
  everywhere. *Journal of Finance*.
