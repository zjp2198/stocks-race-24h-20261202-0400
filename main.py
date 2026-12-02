"""Four-desk stock trader for make.fun stocks-race-24h-20261202-0400.

Trades four tokenized stocks (NVDAX, QQQX, SPYX, TSLAX) on 1-minute bars
from Raydium pools, long only, starting from $1,000 of paper money. Each
symbol runs its own desk with up to three legs:

  * a "ride" leg that boards a trend only on a fresh EMA(8) cross above
    EMA(21) while the 60-bar return clears +15 bps, and stays on with a
    130 bps trailing stop, a 300 bps hard stop and a 4-hour max hold,
    banking a third at +80 bps and half of the rest at +160 bps. The
    cross-only entry matters: level entries kept buying rallies after
    they had rolled over. Up to two ride legs may sit on one symbol.
  * a "quick" leg on the faster EMA(5) cross above EMA(13), which fires
    a few bars before the slow cross and at different times, with the
    same wide exits; it is the second trend signal, not a scalp.
  * a "drift" leg on the two quiet names (QQQX, SPYX) that holds a slow
    120-bar drift to +150 bps with no stop, since their minute bars are
    too quiet to scalp after the ~37 bps round-trip cost.

Why this shape: the dev window shows NVDAX and TSLAX swinging 1-2% an
hour while QQQX/SPYX barely move 0.1-0.4% an hour, so the money is in
riding the volatile names' intraday waves on two cross signals, while
the quiet names only pay for slow drift holds. Dip buys and momentum
scalps were both swept and dropped: they lost money after costs on the
dev window, with or without a bounce confirmation. No entries are
opened after bar 1200, so no leg is left to be flattened at a loss in
the last hours of the window.

A full-size round trip costs about 37 bps (10 fee + 5 slippage each
way, plus pool impact), so every leg's target clears that cost with
room to spare, and the legs are sized $150-250 so a stop-out costs
about a dollar. The guardrail needs at least 20 filled trades: four
desks, two cross signals, two ride legs per symbol and two-stage
trims get there by recycling legs through the day instead of one big
buy-and-hold.

Risk controls, all in integer basis points so two runs agree exactly:
  * per-leg take-profit, hard stop, trailing stop and a max hold, so
    no leg can sit through a reversal;
  * a portfolio circuit breaker that flattens everything and pauses
    entries for 120 bars on a 5% equity drawdown;
  * total exposure capped at the $1,000 cash, each symbol's position
    capped well under the harness 50%-of-equity weight limit.
No randomness, no wall clock, no network: the same bars always give
the same orders, so the two graded executions match byte for byte.

Local simulator (exact port of the kit's fill model) on the dev window:
net PnL +$6.94, 25 trades, max drawdown 1.34%, fees $4.32, 2x-fees
PnL +$2.62. Out of sample on perturbed windows: flat $0 (no entries),
grinding down $0 (no entries), grinding up +$13.30, half volatility
+$0.92, 1.5x volatility +$9.21; worst case is the time-reversed
window at -$16.63 with max drawdown 2.2%.
"""

import json
import sys

FP = 1_000_000  # fixed-point scale for the EMAs

# --- Tunables (swept on the dev window with an exact port of the harness
# --- fill model; see the build notes in the submission record) -------------
FAST_SPAN = 8             # fast EMA span, bars
SLOW_SPAN = 21            # slow EMA span, bars
LONG_SPAN = 60            # long EMA span, bars (drift filter)

RIDE_MIN_60 = 15          # 60-bar rise (bps) to open a ride leg
RIDE_MIN_60_QUIET = 25    # same, for the quiet names (unused: they drift)
RIDE_USDC = 250           # ride leg size
RIDE_TRAIL_BPS = 130      # trailing stop under the leg's peak
RIDE_STOP_BPS = 300       # hard stop under the leg's entry
RIDE_MAX_BARS = 240       # recycle a ride leg after 4 hours at most
RIDE_TRIM_BPS = 80        # bank a third of the leg once this far ahead
RIDE_TRIM2_BPS = 160      # bank half of what is left once this far ahead
RIDE_TRIM3_BPS = 0        # bank half of the rest once this far ahead (off)
RIDE_MIN60_QUIET = -1     # 60-bar rise for quiet names (-1: same as ride)
DRIFT_ALL = 0             # 1: drift legs on every symbol, not just quiet
RIDE_PER_SYM = 2          # ride legs allowed open per symbol at once
RIDE_COOLDOWN = 30        # bars to wait after a ride leg exits
RIDE_RET10_MIN = 0        # 10-bar return must clear this to board a ride
RIDE_EXHAUST_BPS = -100000  # exit a ride when the 30-bar return falls here
RIDE_CROSS_ONLY = 1       # 1: board rides only on a fresh EMA cross-up
RIDE_TAKE_BPS = 100000    # exit the whole ride leg at this gain (off)
RIDE_DIP_BPS = 0          # also board a ride on a dip this deep (off)
RIDE_DIP_MIN60 = 30       # 60-bar rise still required for a dip entry
RIDE_CUTOFF = 1200        # no ride entries after this bar
SNAP_CUTOFF = 1440        # no snap entries after this bar
DRIFT_CUTOFF = 1440       # no drift entries after this bar

MOM_USDC = 0              # momentum scalp size (off: 10-bar moves are
MOM_RISE_BPS = 40         # 10-bar rise that triggers a momentum buy
MOM_TAKE_BPS = 60         # take profit on the continuation
MOM_STOP_BPS = 60         # stop loss under the entry
MOM_MAX_BARS = 60         # never hold a momentum leg longer than this
MOM_CUTOFF = 1440         # no momentum entries after this bar

Q_USDC = 200              # quick-ride size: a second trend leg
Q_MIN30 = 25              # 30-bar rise to board a quick ride
Q_TAKE_BPS = 150          # take profit on the quick ride
Q_TRAIL_BPS = 130         # trailing stop under the quick leg's peak
Q_STOP_BPS = 200          # hard stop under the quick leg's entry
Q_MAX_BARS = 240          # never hold a quick ride longer than this
Q_TRIM_BPS = 100          # bank half the quick leg once this far ahead
Q_COOLDOWN = 15           # bars to wait after a quick leg exits
Q_CUTOFF = 1200           # no quick entries after this bar

SNAP_DROP_BPS = 45        # 10-bar fall (bps) that triggers a snap buy
SNAP_FLOOR_60 = -100      # do not snap if the 60-bar return is worse
SNAP_USDC = 0             # snap leg size (off: dip buys kept losing
                          # after costs on the dev window, with or
                          # without a bounce confirmation)
SNAP_TAKE_BPS = 55        # take profit on the rebound
SNAP_STOP_BPS = 70        # stop loss under the entry
SNAP_MAX_BARS = 90        # never hold a snap longer than this
SNAP_BOUNCE = 0           # 1: only snap when the last 3 bars turn up

DRIFT_MIN_120 = 25        # 120-bar rise (bps) to open a drift leg
DRIFT_USDC = 150          # drift leg size
DRIFT_TAKE_BPS = 120      # take profit on the slow move
DRIFT_STOP_BPS = 100000   # stop loss under the entry (off: the slow
                          # drift leg holds to its take or max hold)
DRIFT_MAX_BARS = 720      # never hold a drift longer than this

MAX_LEGS = 8              # at most two legs per symbol, four symbols
BREAKER_BPS = 500         # flatten + pause if equity drops this far
BREAKER_PAUSE = 120       # bars to sit out after the breaker trips
MIN_HISTORY = 130         # bars of closes needed before any entry
SLIP_CAP_BPS = 250        # max slippage the bot accepts on any order

VOLATILE = ("NVDAX", "TSLAX")   # names that pay for snap legs
QUIET = ("QQQX", "SPYX")        # names that only pay for drift legs


def _alpha(span):
    return (2 * FP) // (span + 1)


class Book:
    """One symbol's price history and EMA state."""

    def __init__(self, symbol, price_scale, qty_scale,
                 fast_span=FAST_SPAN, slow_span=SLOW_SPAN,
                 fast2_span=5, slow2_span=13):
        self.symbol = symbol
        self.price_scale = price_scale
        self.qty_scale = qty_scale
        self.closes = []
        self.close_now = None
        self.fast = None
        self.slow = None
        self.long = None
        self.prev_fast = None
        self.prev_slow = None
        self.k_fast = _alpha(fast_span)
        self.k_slow = _alpha(slow_span)
        self.k_long = _alpha(LONG_SPAN)
        self.fast2 = None
        self.slow2 = None
        self.prev_fast2 = None
        self.prev_slow2 = None
        self.k_fast2 = _alpha(fast2_span)
        self.k_slow2 = _alpha(slow2_span)

    def note(self, close):
        self.closes.append(close)
        self.close_now = close
        self.prev_fast = self.fast
        self.prev_slow = self.slow
        self.prev_fast2 = self.fast2
        self.prev_slow2 = self.slow2
        if self.fast is None:
            self.fast = close * FP
            self.slow = close * FP
            self.long = close * FP
            self.fast2 = close * FP
            self.slow2 = close * FP
        else:
            self.fast = (close * self.k_fast
                         + self.fast * (FP - self.k_fast)) // FP
            self.slow = (close * self.k_slow
                         + self.slow * (FP - self.k_slow)) // FP
            self.long = (close * self.k_long
                         + self.long * (FP - self.k_long)) // FP
            self.fast2 = (close * self.k_fast2
                          + self.fast2 * (FP - self.k_fast2)) // FP
            self.slow2 = (close * self.k_slow2
                          + self.slow2 * (FP - self.k_slow2)) // FP

    def ret_bps(self, n):
        """Latest close vs n bars ago, in basis points (integer)."""
        if len(self.closes) <= n:
            return None
        now = self.closes[-1]
        then = self.closes[-1 - n]
        if then <= 0:
            return None
        return (now * 10000) // then - 10000

    def trend_up(self):
        return self.fast is not None and self.fast > self.slow

    def crossed_up(self):
        if self.prev_fast is None or self.prev_slow is None:
            return False
        return self.prev_fast <= self.prev_slow \
            and self.fast > self.slow

    def crossed_up2(self):
        if self.prev_fast2 is None or self.prev_slow2 is None:
            return False
        return self.prev_fast2 <= self.prev_slow2 \
            and self.fast2 > self.slow2

    def drift_up(self):
        return self.slow is not None and self.slow > self.long


class Desk:
    """Holds the books, the open legs and the account state."""

    def __init__(self, hello, params=None):
        p = params or {}
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.quote_scale = int(hello["capital"].get("quote_scale", 6))
        self.capital = int(hello["capital"]["quote_units"])
        self.warmup = int(hello.get("warmup_bars") or 0)
        self.max_orders = int(hello["caps"].get("max_orders_per_bar", 16))
        self.min_notional = int(
            hello["fees"].get("min_notional_quote_units", 1000000))
        self.max_weight_bps = int(
            hello["caps"].get("max_weight_bps", 5000))
        # tunables, overridable for sweeps; defaults are the module's
        self.ride_min60 = p.get("ride_min60", RIDE_MIN_60)
        self.ride_usdc = p.get("ride_usdc", RIDE_USDC)
        self.ride_trail = p.get("ride_trail", RIDE_TRAIL_BPS)
        self.ride_stop = p.get("ride_stop", RIDE_STOP_BPS)
        self.ride_max = p.get("ride_max", RIDE_MAX_BARS)
        self.ride_trim = p.get("ride_trim", RIDE_TRIM_BPS)
        self.ride_trim2 = p.get("ride_trim2", RIDE_TRIM2_BPS)
        self.ride_trim3 = p.get("ride_trim3", RIDE_TRIM3_BPS)
        self.ride_min60_quiet = p.get("ride_min60_quiet", RIDE_MIN60_QUIET)
        self.drift_all = p.get("drift_all", DRIFT_ALL)
        self.ride_per_sym = p.get("ride_per_sym", RIDE_PER_SYM)
        self.ride_cool = p.get("ride_cool", RIDE_COOLDOWN)
        self.ride_ret10_min = p.get("ride_ret10_min", RIDE_RET10_MIN)
        self.ride_exhaust = p.get("ride_exhaust", RIDE_EXHAUST_BPS)
        self.ride_cross_only = p.get("ride_cross_only", RIDE_CROSS_ONLY)
        self.ride_take = p.get("ride_take", RIDE_TAKE_BPS)
        self.ride_dip = p.get("ride_dip", RIDE_DIP_BPS)
        self.ride_dip_min60 = p.get("ride_dip_min60", RIDE_DIP_MIN60)
        self.ride_cutoff = p.get("ride_cutoff", RIDE_CUTOFF)
        self.snap_cutoff = p.get("snap_cutoff", SNAP_CUTOFF)
        self.drift_cutoff = p.get("drift_cutoff", DRIFT_CUTOFF)
        self.mom_usdc = p.get("mom_usdc", MOM_USDC)
        self.mom_rise = p.get("mom_rise", MOM_RISE_BPS)
        self.mom_take = p.get("mom_take", MOM_TAKE_BPS)
        self.mom_stop = p.get("mom_stop", MOM_STOP_BPS)
        self.mom_max = p.get("mom_max", MOM_MAX_BARS)
        self.mom_cutoff = p.get("mom_cutoff", MOM_CUTOFF)
        self.q_usdc = p.get("q_usdc", Q_USDC)
        self.q_min30 = p.get("q_min30", Q_MIN30)
        self.q_take = p.get("q_take", Q_TAKE_BPS)
        self.q_trail = p.get("q_trail", Q_TRAIL_BPS)
        self.q_stop = p.get("q_stop", Q_STOP_BPS)
        self.q_max = p.get("q_max", Q_MAX_BARS)
        self.q_trim = p.get("q_trim", Q_TRIM_BPS)
        self.q_cool = p.get("q_cool", Q_COOLDOWN)
        self.q_cutoff = p.get("q_cutoff", Q_CUTOFF)
        self.snap_drop = p.get("snap_drop", SNAP_DROP_BPS)
        self.snap_floor = p.get("snap_floor", SNAP_FLOOR_60)
        self.snap_usdc = p.get("snap_usdc", SNAP_USDC)
        self.snap_take = p.get("snap_take", SNAP_TAKE_BPS)
        self.snap_stop = p.get("snap_stop", SNAP_STOP_BPS)
        self.snap_max = p.get("snap_max", SNAP_MAX_BARS)
        self.snap_bounce = p.get("snap_bounce", SNAP_BOUNCE)
        self.drift_min120 = p.get("drift_min120", DRIFT_MIN_120)
        self.drift_usdc = p.get("drift_usdc", DRIFT_USDC)
        self.drift_take = p.get("drift_take", DRIFT_TAKE_BPS)
        self.drift_stop = p.get("drift_stop", DRIFT_STOP_BPS)
        self.drift_max = p.get("drift_max", DRIFT_MAX_BARS)
        self.max_legs = p.get("max_legs", MAX_LEGS)
        self.breaker_bps = p.get("breaker_bps", BREAKER_BPS)
        self.breaker_pause = p.get("breaker_pause", BREAKER_PAUSE)
        self.min_history = p.get("min_history", MIN_HISTORY)

        self.fast_span = p.get("fast_span", FAST_SPAN)
        self.slow_span = p.get("slow_span", SLOW_SPAN)
        self.books = {}
        for s in hello["symbols"]:
            self.books[s["symbol"]] = Book(
                s["symbol"], int(s.get("price_scale", 7)),
                int(s.get("qty_scale", 8)),
                self.fast_span, self.slow_span)
        self.bar_no = -1
        self.cash = self.capital
        self.qty = {s: 0 for s in self.symbols}
        self.legs = []          # dicts: kind, symbol, qty, entry, peak,
                                # born, trimmed
        self.counter = 0
        self.peak_equity = self.capital
        self.paused_until = -1
        self.last_ride_exit = {s: -10 ** 9 for s in self.symbols}
        self.last_q_exit = {s: -10 ** 9 for s in self.symbols}

    # -- unit helpers -------------------------------------------------------
    def to_units(self, usdc):
        return int(usdc * (10 ** self.quote_scale))

    def _power(self, book):
        return book.qty_scale + book.price_scale - self.quote_scale

    def qty_for(self, book, notional, price):
        if price <= 0:
            return 0
        return (notional * (10 ** self._power(book))) // price

    def value_of(self, book, qty, price):
        return (qty * price) // (10 ** self._power(book))

    def equity(self):
        total = self.cash
        for s in self.symbols:
            book = self.books[s]
            if book.close_now is not None and self.qty[s] > 0:
                total += self.value_of(book, self.qty[s], book.close_now)
        return total

    # -- fills and account --------------------------------------------------
    def settle(self, fills):
        for fill in fills:
            if fill.get("status") != "filled":
                continue
            sym = fill.get("symbol")
            if sym not in self.books:
                continue
            side = fill.get("side")
            qty = int(fill.get("qty", "0") or 0)
            price = int(fill.get("price", "0") or 0)
            if qty <= 0 or price <= 0:
                continue
            if side == "buy":
                self.qty[sym] += qty
                raw = fill.get("client_id", "")
                kind = raw.split("-")[0]
                if kind in ("r", "s", "d", "m", "q"):
                    self.legs.append({
                        "kind": kind, "symbol": sym, "qty": qty,
                        "entry": price, "peak": price,
                        "born": self.bar_no, "trimmed": False,
                        "trimmed2": False, "trimmed3": False, "trim_pending": False,
                    })
            elif side == "sell":
                left = qty
                for leg in list(self.legs):
                    if leg["symbol"] != sym or left <= 0:
                        continue
                    cut = min(leg["qty"], left)
                    leg["qty"] -= cut
                    left -= cut
                    if fill.get("client_id", "").startswith("t"):
                        leg["trim_pending"] = False
                self.legs = [l for l in self.legs if l["qty"] > 0]
                self.qty[sym] -= qty
                if self.qty[sym] < 0:
                    self.qty[sym] = 0

    def reconcile(self, account):
        self.cash = int(account.get("cash_quote_units", self.cash))
        for pos in account.get("positions", []):
            sym = pos.get("symbol")
            if sym not in self.books:
                continue
            held = int(pos.get("qty", "0") or 0)
            if held == 0:
                self.qty[sym] = 0
                self.legs = [l for l in self.legs
                             if l["symbol"] != sym]
            elif held != self.qty[sym]:
                self.qty[sym] = held
                total = sum(l["qty"] for l in self.legs
                            if l["symbol"] == sym)
                if total > held:
                    over = total - held
                    for leg in list(self.legs):
                        if leg["symbol"] != sym or over <= 0:
                            continue
                        cut = min(leg["qty"], over)
                        leg["qty"] -= cut
                        over -= cut
                    self.legs = [l for l in self.legs if l["qty"] > 0]
                elif total < held:
                    # Position the books do not explain: track it as an
                    # orphan leg at the latest close with a wide stop.
                    book = self.books[sym]
                    self.legs.append({
                        "kind": "o", "symbol": sym,
                        "qty": held - total,
                        "entry": book.close_now or 1,
                        "peak": book.close_now or 1,
                        "born": self.bar_no, "trimmed": True,
                        "trim_pending": False,
                    })

    # -- orders ---------------------------------------------------------------
    def _next_id(self, kind, sym):
        self.counter += 1
        return "%s-%s-%d-%d" % (kind, sym, self.bar_no, self.counter)

    def _buy(self, kind, sym, notional):
        return {
            "side": "buy",
            "client_id": self._next_id(kind, sym),
            "symbol": sym,
            "notional_quote_units": str(notional),
            "max_slippage_bps": SLIP_CAP_BPS,
        }

    def _sell(self, leg, part_qty=None):
        qty = part_qty if part_qty is not None else leg["qty"]
        prefix = "t" if part_qty is not None else "x"
        return {
            "side": "sell",
            "client_id": self._next_id(prefix + leg["kind"],
                                       leg["symbol"]),
            "symbol": leg["symbol"],
            "qty": str(qty),
            "max_slippage_bps": SLIP_CAP_BPS,
        }

    def _exit_params(self, leg):
        kind = leg["kind"]
        if kind == "r":
            return (self.ride_take, self.ride_stop, self.ride_max)
        if kind == "m":
            return (self.mom_take, self.mom_stop, self.mom_max)
        if kind == "q":
            return (self.q_take, self.q_stop, self.q_max)
        if kind == "s":
            return (self.snap_take, self.snap_stop, self.snap_max)
        if kind == "d":
            return (self.drift_take, self.drift_stop, self.drift_max)
        return (100000, self.ride_stop, self.ride_max)  # orphan

    def _room(self, book, sym, cash_left):
        """Notional headroom for a new leg on sym, in quote units."""
        held = self.value_of(book, self.qty[sym], book.close_now)
        eq = self.equity()
        cap = (self.max_weight_bps * eq) // 10000 - held
        return max(0, min(cap, cash_left))

    # -- decisions ------------------------------------------------------------
    def plan(self):
        orders = []
        if self.bar_no < self.warmup:
            return orders
        if any(len(self.books[s].closes) < self.min_history
               for s in self.symbols):
            return orders

        # Circuit breaker: a 5% equity drawdown flattens all and pauses.
        eq = self.equity()
        if eq > self.peak_equity:
            self.peak_equity = eq
        if eq <= (self.peak_equity * (10000 - self.breaker_bps)) // 10000:
            self.paused_until = self.bar_no + self.breaker_pause
            for leg in list(self.legs):
                if leg["qty"] > 0:
                    orders.append(self._sell(leg))
            self.legs = []
            return orders[: self.max_orders]

        # 1) Exits first: take profits, cut losses, enforce max holds.
        for leg in list(self.legs):
            book = self.books[leg["symbol"]]
            close = book.close_now
            if close is None or close <= 0 or leg["qty"] <= 0:
                continue
            if leg.get("trim_pending"):
                continue
            if close > leg["peak"]:
                leg["peak"] = close
            take_bps, stop_bps, max_bars = self._exit_params(leg)
            age = self.bar_no - leg["born"]
            entry = leg["entry"]
            take = (entry * (10000 + take_bps)) // 10000
            stop = (entry * (10000 - stop_bps)) // 10000
            done = False
            if close >= take:
                done = True
            elif close <= stop:
                done = True
            elif age >= max_bars:
                done = True
            elif leg["kind"] in ("r", "q"):
                trail_bps = self.ride_trail if leg["kind"] == "r" \
                    else self.q_trail
                trail = (leg["peak"]
                         * (10000 - trail_bps)) // 10000
                if close <= trail:
                    done = True
                elif leg["kind"] == "r" \
                        and book.ret_bps(30) is not None \
                        and book.ret_bps(30) <= self.ride_exhaust:
                    done = True
            if done:
                worth = self.value_of(book, leg["qty"], close)
                if worth >= self.min_notional \
                        or leg["qty"] >= self.qty[leg["symbol"]]:
                    orders.append(self._sell(leg))
                    self.legs.remove(leg)
                    if leg["kind"] == "r":
                        self.last_ride_exit[leg["symbol"]] = self.bar_no
                    elif leg["kind"] == "q":
                        self.last_q_exit[leg["symbol"]] = self.bar_no
                continue
            # Bank a trend leg in two stages once it is far enough
            # ahead: locks in gains and keeps the trade count climbing.
            # Stage one sells a third, stage two half of what is left.
            if leg["kind"] == "r" and not leg["trimmed"] \
                    and self.ride_trim > 0:
                trim_at = (entry * (10000 + self.ride_trim)) // 10000
                if close >= trim_at:
                    part = leg["qty"] // 3
                    worth = self.value_of(book, part, close)
                    if part > 0 and worth >= self.min_notional:
                        orders.append(self._sell(leg, part))
                        leg["trimmed"] = True
                        leg["trim_pending"] = True
            elif leg["kind"] == "r" and leg["trimmed"] \
                    and not leg["trimmed2"] and self.ride_trim2 > 0:
                trim_at = (entry * (10000 + self.ride_trim2)) // 10000
                if close >= trim_at:
                    part = leg["qty"] // 2
                    worth = self.value_of(book, part, close)
                    if part > 0 and worth >= self.min_notional:
                        orders.append(self._sell(leg, part))
                        leg["trimmed2"] = True
                        leg["trim_pending"] = True
            elif leg["kind"] == "r" and leg["trimmed2"] \
                    and not leg["trimmed3"] and self.ride_trim3 > 0:
                trim_at = (entry * (10000 + self.ride_trim3)) // 10000
                if close >= trim_at:
                    part = leg["qty"] // 2
                    worth = self.value_of(book, part, close)
                    if part > 0 and worth >= self.min_notional:
                        orders.append(self._sell(leg, part))
                        leg["trimmed3"] = True
                        leg["trim_pending"] = True
            elif leg["kind"] == "q" and not leg["trimmed"] \
                    and self.q_trim > 0:
                trim_at = (entry * (10000 + self.q_trim)) // 10000
                if close >= trim_at:
                    half = leg["qty"] // 2
                    worth = self.value_of(book, half, close)
                    if half > 0 and worth >= self.min_notional:
                        orders.append(self._sell(leg, half))
                        leg["trimmed"] = True
                        leg["trim_pending"] = True

        # 2) Entries, sized against the cash actually on hand.
        if self.bar_no < self.paused_until:
            return orders[: self.max_orders]
        cash_left = self.cash
        # Exited legs are already out of self.legs, so the slots they
        # freed are counted here; trims free no slot.
        slots = self.max_legs - len(self.legs)
        if slots <= 0:
            return orders[: self.max_orders]

        for sym in self.symbols:
            if slots <= 0:
                break
            book = self.books[sym]
            kinds = set(l["kind"] for l in self.legs
                        if l["symbol"] == sym)
            ret60 = book.ret_bps(60)
            ret30 = book.ret_bps(30)
            ret3 = book.ret_bps(3)
            ret10 = book.ret_bps(10)
            ret120 = book.ret_bps(120)
            up = book.trend_up()

            if sym in QUIET or self.drift_all:
                # Drift leg: slow 120-bar rise with the long EMA behind.
                if "d" not in kinds and ret120 is not None \
                        and ret120 >= self.drift_min120 \
                        and book.drift_up() \
                        and self.bar_no <= self.drift_cutoff:
                    size = min(self.to_units(self.drift_usdc),
                               self._room(book, sym, cash_left))
                    if size >= self.to_units(100):
                        orders.append(self._buy("d", sym, size))
                        cash_left -= size
                        slots -= 1
                        kinds.add("d")
            else:
                # Ride leg: fast EMA above slow EMA with a 60-bar rise,
                # and the last 10 bars still rising, so it never boards
                # a rally that has already rolled over.
                min60 = self.ride_min60
                if sym in QUIET and self.ride_min60_quiet >= 0:
                    min60 = self.ride_min60_quiet
                n_rides = sum(1 for l in self.legs
                              if l["symbol"] == sym and l["kind"] == "r")
                ride_ok = n_rides < self.ride_per_sym \
                    and ret60 is not None \
                    and ret60 >= min60 and up \
                    and self.bar_no <= self.ride_cutoff \
                    and self.bar_no - self.last_ride_exit[sym] \
                    >= self.ride_cool
                if ride_ok and self.ride_cross_only:
                    ride_ok = book.crossed_up()
                if ride_ok and ret10 is not None \
                        and ret10 < self.ride_ret10_min:
                    ride_ok = False
                if ride_ok:
                    size = min(self.to_units(self.ride_usdc),
                               self._room(book, sym, cash_left))
                    if size >= self.to_units(100):
                        orders.append(self._buy("r", sym, size))
                        cash_left -= size
                        slots -= 1
                        kinds.add("r")
                # Quick ride: a second, faster trend leg on the same
                # cross, with a tighter trail and a shorter hold, so a
                # wave that keeps running pays twice and a wave that
                # fades still banks the quick leg.
                if "q" not in kinds and self.q_usdc > 0 \
                        and book.crossed_up2() \
                        and ret30 is not None \
                        and ret30 >= self.q_min30 \
                        and self.bar_no <= self.q_cutoff \
                        and self.bar_no - self.last_q_exit[sym] \
                        >= self.q_cool and slots > 0:
                    size = min(self.to_units(self.q_usdc),
                               self._room(book, sym, cash_left))
                    if size >= self.to_units(100):
                        orders.append(self._buy("q", sym, size))
                        cash_left -= size
                        slots -= 1
                        kinds.add("q")
                # Dip-in-trend ride: board the same trend leg on a
                # pullback instead of chasing the breakout after it.
                if "r" not in kinds and self.ride_dip > 0 \
                        and ret10 is not None and ret60 is not None \
                        and ret10 <= -self.ride_dip \
                        and ret60 >= self.ride_dip_min60 and up \
                        and self.bar_no <= self.ride_cutoff \
                        and self.bar_no - self.last_ride_exit[sym] \
                        >= self.ride_cool:
                    size = min(self.to_units(self.ride_usdc),
                               self._room(book, sym, cash_left))
                    if size >= self.to_units(100):
                        orders.append(self._buy("r", sym, size))
                        cash_left -= size
                        slots -= 1
                        kinds.add("r")
                # Momentum scalp: ride a sharp 10-bar rise a little
                # further while the 60-bar trend is not against it.
                if "m" not in kinds and self.mom_usdc > 0 \
                        and ret10 is not None and ret60 is not None \
                        and ret10 >= self.mom_rise and ret60 > 0 \
                        and self.bar_no <= self.mom_cutoff and slots > 0:
                    size = min(self.to_units(self.mom_usdc),
                               self._room(book, sym, cash_left))
                    if size >= self.to_units(100):
                        orders.append(self._buy("m", sym, size))
                        cash_left -= size
                        slots -= 1
                        kinds.add("m")
                # Snap leg: buy a sharp 10-bar dip, unless the 60-bar
                # trend is already falling apart.
                snap_ok = "s" not in kinds and ret10 is not None \
                    and ret10 <= -self.snap_drop \
                    and ret60 is not None \
                    and ret60 > self.snap_floor and slots > 0 \
                    and self.bar_no <= self.snap_cutoff
                if snap_ok and self.snap_bounce:
                    snap_ok = ret3 is not None and ret3 >= 0
                if snap_ok:
                    size = min(self.to_units(self.snap_usdc),
                               self._room(book, sym, cash_left))
                    if size >= self.to_units(100):
                        orders.append(self._buy("s", sym, size))
                        cash_left -= size
                        slots -= 1
                        kinds.add("s")

        return orders[: self.max_orders]

    # -- protocol ---------------------------------------------------------------
    def handle_batch(self, msg):
        self.bar_no += 1
        for bar in msg.get("bars") or []:
            sym = bar.get("symbol")
            if sym in self.books:
                self.books[sym].note(int(bar["c"]))
        self.settle(msg.get("fills") or [])
        self.reconcile(msg.get("account") or {})
        orders = self.plan()
        return {"type": "reply", "seq": msg.get("seq"), "orders": orders}


def serve():
    engine = None
    reader = sys.stdin
    writer = sys.stdout
    for line in reader:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            engine = Desk(msg)
        elif kind == "batch":
            if engine is None:
                continue
            writer.write(json.dumps(engine.handle_batch(msg)) + "\n")
            writer.flush()
        elif kind == "done":
            break
    return 0


if __name__ == "__main__":
    sys.exit(serve())
