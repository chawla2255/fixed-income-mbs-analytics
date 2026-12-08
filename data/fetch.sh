#!/bin/sh
# Downloads the public inputs into data/raw (not committed). Run from the project root: sh data/fetch.sh
set -e
mkdir -p data/raw
Y=$(date +%Y)
curl -s -A "Mozilla/5.0" -o data/raw/ust_$Y.csv "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/$Y/all?type=daily_treasury_yield_curve&field_tdr_date_value=$Y&page&_format=csv"
[ "$Y" = "2026" ] || cp data/raw/ust_$Y.csv data/raw/ust_2026.csv
curl -s -A "Mozilla/5.0" -o data/raw/pmms.csv "https://www.freddiemac.com/pmms/docs/PMMS_history.csv"
echo "Downloaded: US Treasury par yield curve, Freddie Mac PMMS"
