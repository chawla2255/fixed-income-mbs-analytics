"""Fixed income and agency MBS analytics on public data.

Data: US Treasury daily par yield curve (home.treasury.gov) and Freddie Mac PMMS 30-year mortgage rate.
1. Bootstrap a zero curve from Treasury par yields (semiannual grid, PCHIP interpolation of par yields).
2. Price Treasuries off the curve: yield, modified duration, convexity, DV01, key-rate durations.
3. Agency MBS pass-throughs: monthly cash flows with a prepayment model (turnover with seasoning ramp plus a
   refinancing S-curve on the rate incentive), payment delay, Z-spread calibrated so the current-coupon pool prices at par.
4. Effective duration and convexity with prepayments that respond to the rate shift (negative convexity),
   WAL by scenario, and stress tests (parallel, steepener, flattener) on a small rates book.
Static-scenario model: no interest-rate Monte Carlo, so the Z-spread is not an OAS. That limit is stated in the outputs.
"""
import numpy as np, pandas as pd
from scipy.interpolate import PchipInterpolator
from scipy.optimize import brentq

TENORS = {'1 Mo': 1/12, '1.5 Month': 1.5/12, '2 Mo': 2/12, '3 Mo': 0.25, '4 Mo': 4/12, '6 Mo': 0.5, '1 Yr': 1, '2 Yr': 2,
          '3 Yr': 3, '5 Yr': 5, '7 Yr': 7, '10 Yr': 10, '20 Yr': 20, '30 Yr': 30}

# ---------------- curve ----------------
class Curve:
    def __init__(self, tenors, par_pct):
        self.tenors = np.array(tenors, float); self.par = np.array(par_pct, float) / 100.0
        self._build()

    def _build(self):
        f = PchipInterpolator(self.tenors, self.par, extrapolate=True)
        grid = np.arange(0.5, 30.0001, 0.5)
        c = f(grid)
        D = np.zeros_like(grid)
        for n, T in enumerate(grid):
            if T <= 1.0 + 1e-9:            # bills / 1y: treat the yield as a zero rate, semiannual compounding
                D[n] = (1 + c[n] / 2) ** (-2 * T)
            else:
                D[n] = (1 - c[n] / 2 * D[:n].sum()) / (1 + c[n] / 2)
        self.grid, self.df_grid = grid, D
        self.zero_grid = 2 * (D ** (-1 / (2 * grid)) - 1)
        # log-discount interpolation (flat forwards between nodes); short end from the 1M point
        t0 = self.tenors[0]; z0 = self.par[0]
        self._lt = np.concatenate([[0.0, t0], grid]); self._ld = np.concatenate([[0.0, -2 * t0 * np.log1p(z0 / 2)], np.log(D)])

    def df(self, t, shift=None):
        t = np.asarray(t, float)
        ld = np.interp(t, self._lt, self._ld)
        if shift is not None:                 # shift: function T -> zero-rate shift (decimal), applied to the continuous rate
            ld = ld - shift(t) * t
        return np.exp(ld)

    def zero(self, t):
        t = np.asarray(t, float); return 2 * (self.df(t) ** (-1 / (2 * t)) - 1)

    def par_yield(self, T, shift=None):
        times = np.arange(0.5, T + 1e-9, 0.5); D = self.df(times, shift)
        return 2 * (1 - D[-1]) / D.sum()

# ---------------- bonds ----------------
def bond_cfs(coupon, T, freq=2):
    times = np.arange(1 / freq, T + 1e-9, 1 / freq)
    cfs = np.full(times.shape, 100 * coupon / freq); cfs[-1] += 100
    return times, cfs

def price_from_curve(curve, times, cfs, shift=None, zspread=0.0):
    return float((cfs * curve.df(times, shift) * np.exp(-zspread * times)).sum())

def ytm(price, times, cfs, freq=2):
    g = lambda y: (cfs / (1 + y / freq) ** (freq * times)).sum() - price
    return brentq(g, -0.05, 0.5)

def yield_risk(price, times, cfs, freq=2):
    y = ytm(price, times, cfs, freq); v = (1 + y / freq)
    pv = cfs / v ** (freq * times)
    mac = (times * pv).sum() / price; mod = mac / v
    conv = ((times * (times + 1 / freq)) * pv).sum() / (price * v ** 2)
    return dict(ytm=y, mac_dur=mac, mod_dur=mod, convexity=conv, dv01=mod * price / 10000)

def tent(center, left, right, bp=1.0):
    def f(t):
        t = np.asarray(t, float); w = np.zeros_like(t)
        up = (t >= left) & (t <= center); dn = (t > center) & (t <= right)
        w[up] = (t[up] - left) / max(center - left, 1e-9); w[dn] = (right - t[dn]) / max(right - center, 1e-9)
        if left == 0: w[t < center] = 1.0
        if center >= 30: w[t > center] = 1.0
        return w * bp / 10000
    return f

KEYS = [(2, 0, 5), (5, 2, 10), (10, 5, 30), (30, 10, 30)]

def key_rate_durations(curve, times, cfs):
    p0 = price_from_curve(curve, times, cfs); out = {}
    for c, l, r in KEYS:
        up = price_from_curve(curve, times, cfs, tent(c, l, r, +1)); dn = price_from_curve(curve, times, cfs, tent(c, l, r, -1))
        out[f'{c}y'] = (dn - up) / (2 * p0 * 0.0001)
    return out

# ---------------- MBS ----------------
def cpr_model(incentive_pct, age_m, turnover=0.06, max_refi=0.40, mid=0.75, width=0.20, ramp=30):
    """Annual CPR: turnover with a linear seasoning ramp, plus a logistic refinancing S-curve on WAC minus mortgage rate."""
    season = min(1.0, age_m / ramp)
    refi = max_refi / (1 + np.exp(-(incentive_pct - mid) / width))
    return min(0.95, turnover * season + refi * max(season, 0.35))

def mbs_cashflows(wac, net, mort_rate, term_m=360, age0=0, model=cpr_model):
    """Monthly pass-through cash flows per 100 face. mort_rate: current mortgage rate (decimal), held flat in the scenario."""
    bal = 100.0; r = wac / 12; rows = []
    for m in range(1, term_m - age0 + 1):
        n_left = term_m - age0 - m + 1
        sched_pmt = bal * r / (1 - (1 + r) ** (-n_left))
        interest_gross = bal * r; sched_prin = sched_pmt - interest_gross
        cpr = model((wac - mort_rate) * 100, age0 + m)
        smm = 1 - (1 - cpr) ** (1 / 12)
        prepay = (bal - sched_prin) * smm
        prin = sched_prin + prepay
        rows.append((m, bal * net / 12, sched_prin, prepay, cpr))
        bal -= prin
        if bal < 1e-6: break
    df = pd.DataFrame(rows, columns=['month', 'interest', 'sched_prin', 'prepay', 'cpr'])
    df['cf'] = df.interest + df.sched_prin + df.prepay
    return df

DELAY_DAYS = 24  # pay delay beyond month-end for a 55-day-delay agency pool

def mbs_price(curve, cfdf, shift=None, zspread=0.0):
    t = (cfdf.month.values + DELAY_DAYS / 30.0) / 12.0
    return float((cfdf.cf.values * curve.df(t, shift) * np.exp(-zspread * t)).sum())

def wal(cfdf):
    p = cfdf.sched_prin + cfdf.prepay
    return float((p * cfdf.month / 12).sum() / p.sum())

def mbs_scenario(curve, wac, net, base_mort, spread_10y, shift_bp, zspread):
    """Parallel shift of shift_bp: the curve moves and so does the mortgage rate (10y par + fixed primary spread)."""
    sh = (lambda t: np.full(np.shape(t), shift_bp / 10000.0)) if shift_bp else None
    mort = curve.par_yield(10, sh) + spread_10y
    cf = mbs_cashflows(wac, net, mort)
    return mbs_price(curve, cf, sh, zspread), cf, mort

# ---------------- interest-rate swaps (single-curve, off the Treasury zero curve) ----------------
def par_swap_rate(curve, T, freq=2, shift=None):
    """Fixed rate that sets a vanilla fixed-for-floating swap's value to zero (single-curve: the float leg is worth 1 - D(T))."""
    times = np.arange(1 / freq, T + 1e-9, 1 / freq); D = curve.df(times, shift)
    return (1 - D[-1]) / ((1 / freq) * D.sum())

def swap_value(curve, T, fixed, notional=1e6, pay_fixed=True, freq=2, shift=None):
    times = np.arange(1 / freq, T + 1e-9, 1 / freq); D = curve.df(times, shift)
    float_leg = notional * (1 - D[-1]); fixed_leg = notional * fixed / freq * D.sum()
    return (float_leg - fixed_leg) if pay_fixed else (fixed_leg - float_leg)

def swap_dv01(curve, T, fixed, notional=1e6, pay_fixed=True):
    up = lambda t: np.full(np.shape(t), 0.0001); dn = lambda t: np.full(np.shape(t), -0.0001)
    return (swap_value(curve, T, fixed, notional, pay_fixed, shift=up) - swap_value(curve, T, fixed, notional, pay_fixed, shift=dn)) / 2
