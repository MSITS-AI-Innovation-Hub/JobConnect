# O*NET Data

The occupation matcher reads the O*NET catalog from `data/onet/<version>/`. The files are
downloaded once and are not committed to Git.

```bash
python scripts/load_onet.py          # download O*NET 31.0 (about 9 MB)
python scripts/load_onet.py --force  # download again
```

| File | Source | Used for |
|------|--------|----------|
| `occupation_data.csv` | O*NET 31.0 Database | Occupation codes, titles, descriptions |
| `job_titles.csv` | O*NET 31.0 Database | Alternate job titles |
| `sample_of_reported_titles.csv` | O*NET 31.0 Database | Titles reported by workers |
| `software_skills.csv` | O*NET 31.0 Database | Software used in each occupation |
| `soc_crosswalk.csv` | O*NET-SOC 2019 to 2018 SOC crosswalk | Official `.00` roll-up |

`manifest.json` records the version, source URLs, download time, file sizes, and SHA-256
hashes. To move to a new O*NET release, change `ONET_VERSION` in
`src/jobconnect/occupations/onet_loader.py`, run the script, and re-run the tests.

O*NET describes occupations. It is not a source of job openings, and its descriptions must
never be shown as real postings.

## License

This product includes information from the O*NET Database by the U.S. Department of Labor,
Employment and Training Administration (USDOL/ETA). Used under the
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) license. O*NET is a trademark of
USDOL/ETA.
