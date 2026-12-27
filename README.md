# Trump trades feed

`feed.json` holds the stock and bond trades President Trump reported on OGE Form 278-T, and how often groups of his past stock buys beat the S&P 500. A daily job rebuilds it with `update_feed.py` (Python standard library only).

- Trades: [Open Cabinet](https://github.com/tbrown034/open-cabinet) (MIT), parsed from filings published by the U.S. Office of Government Ethics.
- Prices used for the scores: Yahoo Finance. No prices are stored here.

The scores cover whole groups of past trades over a handful of filings. They are not a forecast or investment advice. Rows can contain reading errors: check the linked PDF.

Federal law limits the use of these reports: they may not be used for commercial purposes, other than by news and communications media for dissemination to the general public (5 U.S.C. § 13107(c)).
