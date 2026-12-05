# BTC Ledger bot: trend-following with an equity drawdown brake.
#
# The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way:
#   In:  {"asset":"ETH","t":<ms>,"open":"...","high":"...","low":"...","close":"...","volume":"0"}
#        Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit.
#   Out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}, N whole 20..100.
# An order decided on an asset's line fills at the open of that asset's next candle
# (t + 15 min); if the asset has no candle at the next step the order is rejected.
#
# The idea, in one paragraph: the score is final BTC times (1 - worst drawdown), so
# drawdown control is worth as much as return. The bot only holds an asset while its
# price trends up (fast average above slow average and the close above the slow
# average), sizes each entry at 50% of total holdings, holds at most two assets at
# once, exits an asset as soon as its close falls back under its slow average, and
# runs an equity brake: if total holdings fall more than 7% under their peak it
# sells everything and stays flat until the equity recovers or a full day passes.
# All money math is exact integer math in pBTC, mirroring the replay's own rules
# (spend = floor(E * pct / 100) at decision time, 0.3% fee at the fill), so the
# bot's picture of its balance and positions matches the replay's. No randomness,
# no clock, no network: the same candles give the same decisions twice.
#
# Run: python3 -P -s /bot/main.py, lines on stdin until EOF, one answer per line.

import json
import sys

STEP_MS = 15 * 60_000
FEE_NUM, FEE_DEN = 9970, 10000  # a fill keeps 99.7% (0.3% fee)

FAST_N = 12       # fast average: 12 closes = 3 hours
SLOW_N = 48       # slow average: 48 closes = 12 hours
MOM_N = 12        # momentum lookback: 12 closes = 3 hours
MOM_MIN_NUM, MOM_MIN_DEN = 1006, 1000  # entry needs momentum of at least +0.6%
BUY_PCT = 50      # each entry spends 50% of total holdings
MAX_POSITIONS = 2
COOLDOWN = 8      # candles after an exit before the same asset may re-enter
BRAKE_DD_PCT = 7  # equity brake trips at a 7% drawdown from the peak
BRAKE_RECOVER_PCT = 2  # brake releases when equity is back within 2% of the peak
BRAKE_MAX_LINES = 96   # ... or after 96 lines (about a day of steps) regardless

START_BTC = 1_000_000_000_000  # 1 BTC in pBTC

HOLD = {"action": "hold"}


class Asset:
    """One asset's view: price history, position, and the order still waiting to fill."""

    def __init__(self):
        self.closes = []          # int closes in pBTC, oldest first
        self.qty = 0              # int, 10^-12 units of the asset
        self.pending = None       # None or (side, t_decided, spend_or_qty)
        self.cooldown = 0         # lines of this asset to sit out after an exit


class Book:
    """The whole portfolio, tracked with the replay's own integer rules."""

    def __init__(self):
        self.btc = START_BTC
        self.assets = {}
        self.peak = START_BTC
        self.brake = False
        self.brake_lines = 0

    def asset(self, name):
        a = self.assets.get(name)
        if a is None:
            a = self.assets[name] = Asset()
        return a

    def equity(self):
        """Total holdings E: BTC balance plus positions at their latest closes."""
        e = self.btc
        for a in self.assets.values():
            if a.qty and a.closes:
                e += a.qty * a.closes[-1] // 10**12
        return e

    def settle(self, a, t, open_):
        """Apply the pending order if this candle is the very next step: it fills at
        this candle's open. A gap means the replay rejected it; either way it clears."""
        p = a.pending
        if p is None:
            return
        a.pending = None
        if t != p[1] + STEP_MS:
            return
        side, _, amount = p
        if side == "buy":
            spend = amount
            qty = (spend * FEE_NUM // FEE_DEN) * 10**12 // open_
            if qty > 0 and spend <= self.btc:
                self.btc -= spend
                a.qty += qty
        else:
            qty = min(amount, a.qty)
            if qty > 0:
                proceeds = (qty * open_ // 10**12) * FEE_NUM // FEE_DEN
                self.btc += proceeds
                a.qty -= qty
                if a.qty == 0:
                    a.cooldown = COOLDOWN

    def decide(self, name, t, open_, close):
        a = self.asset(name)
        self.settle(a, t, open_)
        a.closes.append(close)
        if a.cooldown:
            a.cooldown -= 1

        e = self.equity()
        if e > self.peak:
            self.peak = e
        # Equity brake: trip on a deep drawdown, release on recovery or timeout.
        if not self.brake and e * 100 < self.peak * (100 - BRAKE_DD_PCT):
            self.brake = True
            self.brake_lines = 0
        if self.brake:
            self.brake_lines += 1
            if e * 100 >= self.peak * (100 - BRAKE_RECOVER_PCT) or self.brake_lines > BRAKE_MAX_LINES:
                self.brake = False

        if len(a.closes) < SLOW_N + 1:
            return HOLD
        fast = sum(a.closes[-FAST_N:])
        slow = sum(a.closes[-SLOW_N:])
        # fast average above slow average, compared without floats:
        trend_up = fast * SLOW_N > slow * FAST_N and close * SLOW_N > slow
        # The trend counts as broken on a fast/slow cross down, or on a hard
        # stop 1% under the slow average — a shallow dip through the average
        # alone no longer throws the position out (v1 exited there and the
        # practice window's chop taxed it 42 trades of fees).
        trend_broken = fast * SLOW_N < slow * FAST_N or close * SLOW_N * 100 < slow * 99

        if a.qty > 0:
            if self.brake or trend_broken:
                amount = a.qty  # sell 100 below computes from E; cap at the position
                sell_qty = (e * 100 // 100) * 10**12 // close
                a.pending = ("sell", t, min(sell_qty, amount))
                return {"action": "sell", "pct": 100}
            return HOLD

        if self.brake or a.cooldown or a.pending is not None:
            return HOLD
        held = sum(1 for x in self.assets.values() if x.qty > 0)
        if held >= MAX_POSITIONS:
            return HOLD
        mom_up = close * MOM_MIN_DEN >= a.closes[-MOM_N - 1] * MOM_MIN_NUM
        if trend_up and mom_up:
            spend = e * BUY_PCT // 100
            if spend > 0 and spend <= self.btc:
                a.pending = ("buy", t, spend)
                return {"action": "buy", "pct": BUY_PCT}
        return HOLD


BOOK = Book()


def decide_line(line):
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    open_, close = c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
            and isinstance(close, str) and close.isascii() and close.isdigit()):
        return HOLD
    if len(open_) > 20 or len(close) > 20:
        return HOLD
    return BOOK.decide(asset, t, int(open_), int(close))


def main():
    out = sys.stdout
    for line in sys.stdin:
        if line.strip():
            out.write(json.dumps(decide_line(line)) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
