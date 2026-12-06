# Stock Radar

A phone app (PWA) that flags two kinds of stock ideas across ~250 large US and European companies:

- **Quality on sale** — strong businesses (high returns, margins, cash flow, low debt, moat signals) that the market currently dislikes (big drawdown, downgrades, cheap against their sector), with obvious value traps filtered out.
- **Inflecting** — businesses that look like they are speeding up: revenue growth accelerating and analysts raising earnings estimates, the pattern Nvidia showed in spring 2023.

It is a screen for ideas worth researching, not investment advice. Data comes from Yahoo Finance via the `yfinance` library and can be late, missing or wrong.

## How it works

```
GitHub Actions (daily, weekdays 22:40 UTC)
  └─ scanner/scan.py  → pulls Yahoo data, scores every stock → data/data.json (committed)
GitHub Pages
  └─ index.html + app.js → reads data/data.json, installable, works offline
```

No server, no database, no API keys, free.

## Setup

1. Create a **public** repository on GitHub (e.g. `stock-radar`) and put these files in it.
2. **Settings → Actions → General → Workflow permissions** → choose **Read and write permissions** → Save.
3. **Settings → Pages** → Source: **Deploy from a branch**, Branch: **main**, folder **/ (root)** → Save.
4. **Actions** tab → **Daily stock scan** → **Run workflow**. The first run takes about 20–40 minutes.
5. Open `https://<your-username>.github.io/stock-radar/` on your phone.
   - iPhone: Safari → Share → **Add to Home Screen**.
   - Android: Chrome → menu → **Install app** (or the Install button in the app).

Until the first scan finishes the app shows clearly labelled sample data.

## Customising

- **Which stocks:** edit `scanner/universe.csv` (`ticker,region`). Use Yahoo symbols: `SAP.DE`, `MC.PA`, `ASML.AS`, `NESN.SW`, `AZN.L`, `NOVO-B.CO`. Saving the file triggers a new scan.
- **How strict the flags are:** the thresholds at the top of `scanner/scan.py` (`ON_SALE_MIN_QUALITY`, `ON_SALE_MIN_FEAR`, `INFLECTION_MIN`, …).
- **What counts:** the `QUALITY`, `MOAT`, `FEAR` and `INFLECT` lists in `scan.py` hold each measure and its weight.
- **When it runs:** the `cron` line in `.github/workflows/scan.yml`.

## Testing locally

```
pip install -r scanner/requirements.txt
python scanner/scan.py --limit 20   # quick real scan of 20 tickers
python scanner/scan.py --mock 200   # sample data, no internet
python -m http.server 8000          # then open http://localhost:8000
```

## Known limits

- Yahoo has no official API. If it blocks GitHub's servers on a given day, the scan fails and the app keeps the previous day's data. Re-run it from the Actions tab.
- GitHub pauses scheduled workflows in repos with no activity for 60 days; if that happens, re-enable it in the Actions tab.
- Sentiment is measured from prices, analyst actions, valuation and short interest. News-headline sentiment isn't included yet.
- European coverage on Yahoo is thinner (fewer analyst revisions, no short interest), so those scores rest on fewer measures. The app shows each stock's data coverage.
