# Fixed Income and Agency MBS Analytics

Prices US Treasuries and agency MBS pass-throughs off the live Treasury curve. It shows where mortgage risk differs from bond risk: prepayments make MBS negatively convex.

Data (public, no login):
- **Treasury curve:** daily par yield curve from home.treasury.gov, as of 12/08/2026.
- **Mortgage rate:** Freddie Mac PMMS 30-year rate, 7.21% as of 12/3/2026.
- **Primary spread:** 220 bp over the 10-year par yield of 5.01%.

## What it does
1. **Zero curve.** Interpolates par yields onto a semiannual grid (PCHIP) and bootstraps discount factors. The curve reprices the 2y, 5y, 10y and 30y par bonds to within 3.5e-13 bp.
2. **Treasury risk.** For each bond: yield, modified duration, convexity, DV01, and key-rate durations from tent bumps at 2y, 5y, 10y and 30y.
3. **Agency MBS pass-throughs.** Builds monthly cash flows (scheduled principal, prepayments, net coupon) with a 24-day payment delay.
   - Prepayments combine housing turnover on a 30-month seasoning ramp with a logistic refinancing S-curve on WAC minus the mortgage rate.
   - A Z-spread of 155 bp is calibrated so the current-coupon pool prices at par.
4. **Effective duration and convexity.** Uses ±25 bp parallel shifts, with the mortgage rate and prepayments responding to each shift.
5. **Swaps.** Prices vanilla fixed-for-floating swaps: par swap rates, value, and DV01 by parallel bump.
6. **Stress tests.** Applies parallel shifts, a bear steepener and a bull flattener to a $100M book: 40% 2y, 30% 10y, 30% current-coupon MBS.

## Results
Treasuries:
```
       bond  coupon_pct  price  ytm_pct  mod_dur  convexity  dv01  KRD_2y  KRD_5y  KRD_10y  KRD_30y
 2y par UST        4.83  100.0     4.83    1.885      4.546 0.019   1.930   0.000    0.000    0.000
 5y par UST        4.85  100.0     4.85    4.393     22.743 0.044   0.277   4.222    0.000    0.000
10y par UST        5.01  100.0     5.01    7.791     73.578 0.078   0.286   0.846    6.844    0.000
30y par UST        5.38  100.0     5.38   14.807    329.570 0.148   0.307   0.908    4.274    9.507
```

MBS coupon stack:
```
                                  pool   price  eff_duration  eff_convexity  WAL_y  WAL_down25  WAL_up25  CPR_yr1  CPR_yr1_down25
                 4.50% net / 5.00% WAC  84.613         7.113         84.209 11.089      11.089    11.089    1.300           1.300
                 5.50% net / 6.00% WAC  91.380         7.152         88.287 11.362      11.357    11.363    1.301           1.303
6.71% net / 7.21% WAC (current coupon) 100.000         7.231        -57.357 10.871       9.302    11.434    1.627           2.402
                 7.50% net / 8.00% WAC 103.242         0.588       -156.843  4.015       3.078     6.269    9.120          12.871
```

The current coupon has effective convexity of -57, against +74 for the 10y Treasury. In a 100 bp rally its WAL shortens from 10.9 to 3.1 years, and the price gains only 3.4 points, against 8.4 for the 10y.

Vanilla interest-rate swaps, priced off the same curve (single-curve: the floating leg is worth 1 - D(T)). Columns: par rate, pay-fixed DV01 per $10M, and value per $10M after a 50 bp rise:
```
tenor  par_swap_rate_pct  value_at_par  pay_fixed_dv01_per_10m  value_after_up50bp_per_10m
   2y               4.83          -0.0                1930.281                   96040.268
   5y               4.85          -0.0                4499.058                  222274.097
  10y               5.01           0.0                7976.457                  389818.744
  30y               5.38           0.0               14996.783                  709926.063
```

Stress tests ($ millions):
```
                         scenario  P&L 2y UST ($m)  P&L 10y UST ($m)  P&L Current-coupon MBS ($m)  Total ($m)
                    parallel +100           -0.765            -2.287                       -2.062      -5.114
                    parallel -100            0.780             2.506                        1.018       4.304
                    parallel +200           -1.514            -4.373                       -3.870      -9.757
bear steepener (+25 2y, +100 30y)           -0.193            -1.036                       -1.086      -2.315
bull flattener (-100 2y, -25 30y)            0.780             2.004                        1.107       3.891
```

![curve](figures/curve.png)
![price profile](figures/price_profile.png)
![prepayment S-curve](figures/prepay_scurve.png)

## Limits
- **Static scenarios.** There is no interest-rate Monte Carlo, so the calibrated spread is a Z-spread, not an OAS.
- **Prepayment model.** Parameters are stylized: 6% turnover, 40% maximum refinancing CPR, midpoint 0.75 pp. They are not fitted to loan-level data.
- **No burnout or media effect.** Pools are new production.
- **Mortgage rate.** It moves one-for-one with the 10y par yield through a fixed primary spread.
- **Single curve.** Treasuries are used for discounting and for the swaps, not SOFR, so the par swap rates equal the par Treasury yields here. A dual-curve SOFR setup is the next step.

Run:
```
pip install -r requirements.txt
sh data/fetch.sh      # downloads the Treasury curve and PMMS into data/raw
python3 src/run.py    # writes output/ and figures/
```
The committed outputs and figures come from the Dec 8, 2026 curve. Data sources: U.S. Department of the Treasury daily par yield curve rates; Freddie Mac Primary Mortgage Market Survey (PMMS).
