# Strategy — BTC Ledger: Trade 14 Assets, Keep the Most BTC

The score is final BTC × (1 − worst drawdown), so this bot treats drawdown
control as worth as much as return: it would rather finish with a modest gain
and a shallow dip than a larger gain bought with a deep one.

## What trades

Only ETH, SOL and RAY are actually recorded (quoted against BTC in 15-minute
candles), so those are the only assets the bot can hold. BTC itself is the
cash: doing nothing is a position, and the bot sits in BTC whenever no asset
is trending.

## Entries

For each asset the bot keeps the recent closes and compares two simple
averages — a fast one over the last 12 closes (3 hours) and a slow one over
the last 48 closes (12 hours), compared as exact integers. It buys an asset
only when all of these hold:

- the fast average is above the slow average,
- the current close is above the slow average,
- the close is at least 0.6% higher than it was 12 candles (3 hours) ago,
- the bot holds fewer than two positions, and
- the equity brake (below) is off and the asset is not in its post-exit
  cooldown.

Each entry spends 50% of total holdings — comfortably above the 20% minimum
trade. On the practice window, 60% scored worse than 50%: the extra size
deepened the worst drawdown more than the extra return was worth, which is
exactly the trade the score formula prices.

## Exits

A position is sold in full (100%) when the fast average crosses back under
the slow average, or the close falls 1% under the slow average: the trend
that justified the entry is gone, and the score punishes riding a loser
down far more than it rewards hoping for a recovery. A shallow dip through
the slow average alone does not exit — an earlier version of this bot exited
there, and the practice window's chop taxed it 42 trades of fees for a
losing score. After an exit the asset sits out 8 of its own candles before
it can re-enter, which keeps sideways chop from taxing the account 0.3% a
side on every wiggle.

## The equity brake

The bot tracks its own balance and positions with the same integer rules the
replay uses (spend = floor(E × pct / 100) at decision time, fills at the next
candle's open with the 0.3% fee), so its picture of total holdings matches
the replay's. If total holdings fall more than 7% below their running peak,
the brake trips: every position is sold and no new entry is taken until the
equity recovers to within 2% of the peak or about a day of steps passes. The
brake's job is to cap the drawdown term of the score near single digits even
when all three assets fall together.

## Practice window (Dec 1–4, graded locally with the kit's own grader)

- This bot: score 0.99677 BTC — final 1.02484 BTC, worst drawdown 2.74%,
  7 trades, fees 0.012 BTC.
- House momentum baseline: score 0.62089 — final 0.78797 BTC, drawdown
  21.20%, 440 trades. Chasing every candle is how an account dies here.
- Holding scores 1.0 on paper but makes no trade, so it ranks below every
  trading entry and takes no prize; this bot clears the trade bar with
  room to spare while keeping 99.7% of the hold score's value.

The tuning direction throughout was the same: fewer, stronger entries and
shallower exits. Every loosening tried (faster averages, exits on the
slow average, momentum under +0.6%, size over 50%) scored worse.

## Determinism

No randomness, no clock, no network, no floats in any money or signal
comparison. The same candle stream produces the same decisions on every run.
