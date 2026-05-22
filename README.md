# MarketMetrics Localhost

Minimal localhost dashboard for the copied `marketmetrics.db`.

## Run

```bash
python3 server.py
```

Open the printed `http://127.0.0.1:8050` URL.

## What It Shows

- Candlestick chart
- Risk Index chart
- Symbol selector from `marketmetrics.db`
- Timeframe buttons for `5m`, `15m`, and `1h`
- Background Binance Futures candle catch-up and polling for the selected symbol

The server reads `./marketmetrics.db` by default. Use another DB with:

```bash
python3 server.py --db /path/to/marketmetrics.db
```
