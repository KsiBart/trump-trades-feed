# Officials' trades feed

Stock trades that U.S. officials reported in public, as JSON. A job rebuilds it every two hours on weekdays and three times a day at weekends (GitHub drops or delays some runs).

- `reports.json`, made by `reports.py`: every trade report of the last 90 days by the president, the cabinet and other senior officials, and House members, with the days between trade and report.
- `feed.json`, made by `update_feed.py` (Python standard library only): President Trump's reports, and how often groups of his past stock buys beat the S&P 500.
- `details.json`: members' photos, parties and committees, and companies' lobbying spending, kept between runs.
- `house.json`: House reports already read, so that each PDF is downloaded once.
- `check.py`: compares the new files with the published ones and stops the job when something is missing or wrong.

`people`, `typical`, `total` and `readable` cover the last 12 months; `year` is the year most of them lie in. Prices are fetched twice per trading day, after the open and after the close, and unchanged source files are not downloaded again.

If one source fails, its last good data stays, the rest is published, and the run ends red. If a source really removed many reports, run the workflow by hand with `accept_smaller`.

Sources:

- President and cabinet: [Open Cabinet](https://github.com/tbrown034/open-cabinet) (MIT), parsed from OGE Form 278-T filings published by the U.S. Office of Government Ethics.
- House: periodic transaction reports published by the Clerk of the House, read with [pdfplumber](https://github.com/jsvine/pdfplumber). Scans and reports with an unusual layout are listed as unread, with a link.
- Members' photo ids, parties and committees: [congress-legislators](https://github.com/unitedstates/congress-legislators) (public domain).
- Lobbying: quarterly reports from [LDA.gov](https://lda.gov), for stocks at least three people traded. Only reports under the company's own name count, so subsidiaries may be missing.
- Prices: Yahoo Finance. The files hold the opening price after each report, and how each report's purchases did since then next to the S&P 500.

The Senate is not covered. The scores cover whole groups of past trades over a handful of filings. They are not a forecast or investment advice. Rows can contain reading errors: check the linked PDF.

Federal law limits the use of these reports: they may not be used for commercial purposes, other than by news and communications media for dissemination to the general public (5 U.S.C. § 13107(c)).
