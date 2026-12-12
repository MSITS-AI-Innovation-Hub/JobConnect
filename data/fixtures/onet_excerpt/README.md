# O*NET Excerpt (Test Fixture)

This folder is the one exception to the "synthetic fixtures only" rule. It holds **real**
O*NET reference data, copied unchanged, so the occupation matcher can be tested without the
full catalog (which is gitignored).

- Source: O*NET 31.0 Database and the O*NET-SOC 2019 to 2018 SOC crosswalk
- Contents: every row for the 16 occupation codes listed in `manifest.json`
- Regenerate: `python scripts/load_onet.py && python scripts/make_onet_excerpt.py`

These are occupation descriptions, not job openings, and contain no personal data.

## Attribution

This product includes information from the O*NET 31.0 Database by the U.S. Department of
Labor, Employment and Training Administration (USDOL/ETA). Used under the
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) license. O*NET is a trademark of
USDOL/ETA.
