# Officials' trades feed

Stock trades that U.S. officials reported in public, as JSON. A job rebuilds it three times a day.

- `reports.json`, made by `reports.py`: every trade report of the last 90 days by the president, the cabinet and other senior officials, and House members, with the days between trade and report.
- `feed.json`, made by `update_feed.py` (Python standard library only): President Trump's reports, and how often groups of his past stock buys beat the S&P 500.
- `house.json`: House reports already read, so that each PDF is downloaded once.

Sources:

- President and cabinet: [Open Cabinet](https://github.com/tbrown034/open-cabinet) (MIT), parsed from OGE Form 278-T filings published by the U.S. Office of Government Ethics.
- House: periodic transaction reports published by the Clerk of the House, read with [pdfplumber](https://github.com/jsvine/pdfplumber). Scans and reports with an unusual layout are listed as unread, with a link.
- Prices: Yahoo Finance. Only the opening price after each report is stored.

The Senate is not covered. The scores cover whole groups of past trades over a handful of filings. They are not a forecast or investment advice. Rows can contain reading errors: check the linked PDF.

Federal law limits the use of these reports: they may not be used for commercial purposes, other than by news and communications media for dissemination to the general public (5 U.S.C. § 13107(c)).
