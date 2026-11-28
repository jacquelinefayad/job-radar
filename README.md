# Job radar

Pulls public job feeds (Greenhouse, Lever, Ashby) for the companies in `companies.csv` once a day, keeps only new jobs that match the titles and locations in `config.json`, and saves them to `data/`.

- `data/latest.md`: today's new matching jobs, readable on GitHub
- `data/new/YYYY-MM-DD.json`: the same jobs with full descriptions, for ranking
- `data/unresolved.txt`: companies whose feed wasn't found (usually a wrong slug, or the company uses Workday)

To add a company, add a line to `companies.csv`. The slug is the company name in its job board URL, for example `stripe` in `boards.greenhouse.io/stripe`.

To run it by hand: Actions tab, "Daily job radar", "Run workflow".
