"""Run the full analysis: python3 -I src/run.py (from the project folder). Writes output/ and figures/."""
import os, sys, json
import numpy as np, pandas as pd
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
from scipy.optimize import brentq
sys.path.insert(0, os.path.dirname(__file__))
from fimbs import *

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT, FIG = os.path.join(ROOT, 'output'), os.path.join(ROOT, 'figures')
os.makedirs(OUT, exist_ok=True); os.makedirs(FIG, exist_ok=True)

# ---- data ----
ust = pd.read_csv(os.path.join(ROOT, 'data/raw/ust_2026.csv'))
row = ust.iloc[0]; asof = row['Date']
cols = [c for c in TENORS if c in ust.columns and pd.notna(row[c])]
curve = Curve([TENORS[c] for c in cols], [float(row[c]) for c in cols])
pmms = pd.read_csv(os.path.join(ROOT, 'data/raw/pmms.csv')).dropna(subset=['pmms30'])
mort_date, mort = pmms.iloc[-1]['date'], float(pmms.iloc[-1]['pmms30']) / 100
spread_10y = mort - curve.par_yield(10)

# ---- 1. curve ----
curve_tbl = pd.DataFrame({'tenor_y': curve.grid, 'zero_pct': 100 * curve.zero_grid, 'discount_factor': curve.df_grid})
curve_tbl.to_csv(os.path.join(OUT, 'zero_curve.csv'), index=False)
chk = max(abs(curve.par_yield(T) - curve.par[list(curve.tenors).index(T)]) for T in [2, 5, 10, 30]) * 1e4

# ---- 2. Treasuries ----
bonds = []
for T in [2, 5, 10, 30]:
    c = curve.par_yield(T); times, cfs = bond_cfs(c, T)
    p = price_from_curve(curve, times, cfs); yr = yield_risk(p, times, cfs); krd = key_rate_durations(curve, times, cfs)
    bonds.append(dict(bond=f'{T}y par UST', coupon_pct=100 * c, price=p, ytm_pct=100 * yr['ytm'], mod_dur=yr['mod_dur'],
                      convexity=yr['convexity'], dv01=yr['dv01'], **{f'KRD_{k}': v for k, v in krd.items()}))
bonds = pd.DataFrame(bonds); bonds.to_csv(os.path.join(OUT, 'treasury_risk.csv'), index=False)

# ---- 3. MBS coupon stack, Z-spread calibrated so the current coupon prices at par ----
SERV = 0.005
cc_wac = mort; cc_net = cc_wac - SERV
cf_cc = mbs_cashflows(cc_wac, cc_net, mort)
zs = brentq(lambda z: mbs_price(curve, cf_cc, None, z) - 100.0, -0.05, 0.10)
stack = []
for wac in [0.05, 0.06, cc_wac, 0.08]:
    net = wac - SERV
    p0, cf0, _ = mbs_scenario(curve, wac, net, mort, spread_10y, 0, zs)
    pu, cfu, _ = mbs_scenario(curve, wac, net, mort, spread_10y, +25, zs)
    pd_, cfd, _ = mbs_scenario(curve, wac, net, mort, spread_10y, -25, zs)
    dy = 0.0025
    ed = (pd_ - pu) / (2 * p0 * dy); ec = (pd_ + pu - 2 * p0) / (p0 * dy ** 2)
    stack.append(dict(pool=f'{100*net:.2f}% net / {100*wac:.2f}% WAC' + (' (current coupon)' if wac == cc_wac else ''),
                      price=p0, eff_duration=ed, eff_convexity=ec, WAL_y=wal(cf0), WAL_down25=wal(cfd), WAL_up25=wal(cfu),
                      CPR_yr1=100 * cf0.cpr.iloc[:12].mean(), CPR_yr1_down25=100 * cfd.cpr.iloc[:12].mean()))
stack = pd.DataFrame(stack); stack.to_csv(os.path.join(OUT, 'mbs_coupon_stack.csv'), index=False)

# ---- 4. price profile across parallel shifts: 10y UST vs current coupon MBS ----
shifts = np.arange(-200, 201, 25)
t10, c10 = bond_cfs(curve.par_yield(10), 10)
prof = []
for s in shifts:
    sh = (lambda t, s=s: np.full(np.shape(t), s / 1e4))
    pu = price_from_curve(curve, t10, c10, sh)
    pm, cfm, m_ = mbs_scenario(curve, cc_wac, cc_net, mort, spread_10y, s, zs)
    prof.append(dict(shift_bp=s, ust10_price=pu, mbs_cc_price=pm, mbs_cc_WAL=wal(cfm), mortgage_rate_pct=100 * m_))
prof = pd.DataFrame(prof); prof.to_csv(os.path.join(OUT, 'price_profile.csv'), index=False)

# ---- 5. stress tests on a small rates book ($ market value) ----
book = {'2y UST': 40e6, '10y UST': 30e6, 'Current-coupon MBS': 30e6}
def scen_shift(kind):
    if kind == 'parallel +100': return lambda t: np.full(np.shape(t), 0.01)
    if kind == 'parallel -100': return lambda t: np.full(np.shape(t), -0.01)
    if kind == 'parallel +200': return lambda t: np.full(np.shape(t), 0.02)
    if kind == 'bear steepener (+25 2y, +100 30y)': return lambda t: (0.25 + 0.75 * np.clip((np.asarray(t) - 2) / 28, 0, 1)) / 100
    if kind == 'bull flattener (-100 2y, -25 30y)': return lambda t: (-1.0 + 0.75 * np.clip((np.asarray(t) - 2) / 28, 0, 1)) / 100
SCEN = ['parallel +100', 'parallel -100', 'parallel +200', 'bear steepener (+25 2y, +100 30y)', 'bull flattener (-100 2y, -25 30y)']
t2, c2 = bond_cfs(curve.par_yield(2), 2)
base = {'2y UST': price_from_curve(curve, t2, c2), '10y UST': price_from_curve(curve, t10, c10), 'Current-coupon MBS': 100.0}
stress = []
for sc in SCEN:
    sh = scen_shift(sc)
    m_new = curve.par_yield(10, sh) + spread_10y
    cf_new = mbs_cashflows(cc_wac, cc_net, m_new)
    newp = {'2y UST': price_from_curve(curve, t2, c2, sh), '10y UST': price_from_curve(curve, t10, c10, sh),
            'Current-coupon MBS': mbs_price(curve, cf_new, sh, zs)}
    pnl = {k: book[k] * (newp[k] / base[k] - 1) for k in book}
    stress.append(dict(scenario=sc, **{f'P&L {k} ($m)': v / 1e6 for k, v in pnl.items()}, **{'Total ($m)': sum(pnl.values()) / 1e6}))
stress = pd.DataFrame(stress); stress.to_csv(os.path.join(OUT, 'stress_tests.csv'), index=False)


# ---- 6. vanilla interest-rate swaps off the same curve (single-curve) ----
swaps = []
for T in [2, 5, 10, 30]:
    k = par_swap_rate(curve, T)
    swaps.append(dict(tenor=f'{T}y', par_swap_rate_pct=100 * k, value_at_par=swap_value(curve, T, k),
                      pay_fixed_dv01_per_10m=swap_dv01(curve, T, k, 10e6), value_after_up50bp_per_10m=swap_value(curve, T, k, 10e6, shift=lambda t: np.full(np.shape(t), 0.005))))
swaps = pd.DataFrame(swaps); swaps.to_csv(os.path.join(OUT, 'swaps.csv'), index=False)

# ---- figures ----
plt.rcParams.update({'figure.dpi': 140, 'font.size': 9})
fig, ax = plt.subplots(figsize=(6.4, 3.4))
ax.plot(curve.tenors, 100 * curve.par, 'o-', label='Par yield (Treasury)'); ax.plot(curve.grid, 100 * curve.zero_grid, '-', label='Bootstrapped zero')
ax.set_xlabel('Maturity (years)'); ax.set_ylabel('%'); ax.set_title(f'US Treasury curve, {asof}'); ax.legend(); ax.grid(alpha=.3)
fig.tight_layout(); fig.savefig(os.path.join(FIG, 'curve.png')); plt.close(fig)

fig, ax = plt.subplots(figsize=(6.4, 3.4))
ax.plot(prof.shift_bp, prof.ust10_price / prof.ust10_price[prof.shift_bp == 0].iloc[0] * 100, 'o-', label='10y Treasury')
ax.plot(prof.shift_bp, prof.mbs_cc_price, 's-', label='Current-coupon MBS')
ax.axhline(100, color='grey', lw=.6); ax.set_xlabel('Parallel shift (bp)'); ax.set_ylabel('Price (base = 100)')
ax.set_title('Negative convexity: MBS price compresses as rates fall'); ax.legend(); ax.grid(alpha=.3)
fig.tight_layout(); fig.savefig(os.path.join(FIG, 'price_profile.png')); plt.close(fig)

inc = np.linspace(-3, 3, 121)
fig, ax = plt.subplots(figsize=(6.4, 3.0))
ax.plot(inc, [100 * cpr_model(x, 60) for x in inc]); ax.set_xlabel('Refinancing incentive: WAC minus mortgage rate (pp)')
ax.set_ylabel('CPR (%)'); ax.set_title('Prepayment S-curve (seasoned pool)'); ax.grid(alpha=.3)
fig.tight_layout(); fig.savefig(os.path.join(FIG, 'prepay_scurve.png')); plt.close(fig)

summary = dict(curve_date=asof, pmms_date=mort_date, pmms30_pct=100 * mort, ust10_par_pct=100 * curve.par_yield(10),
               primary_spread_bp=1e4 * spread_10y, bootstrap_reprice_error_bp=chk, mbs_zspread_bp=1e4 * zs)
json.dump(summary, open(os.path.join(OUT, 'summary.json'), 'w'), indent=1)
pd.set_option('display.width', 200); pd.set_option('display.float_format', lambda v: f'{v:,.3f}')
print(json.dumps(summary, indent=1)); print(bonds.to_string(index=False)); print(stack.to_string(index=False)); print(stress.to_string(index=False)); print(swaps.to_string(index=False))
print(prof[prof.shift_bp.isin([-200, -100, -50, 0, 50, 100, 200])].to_string(index=False))
