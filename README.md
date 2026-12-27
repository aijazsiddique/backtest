# bt · options lab

A personal web app to build, backtest, optimize, paper trade and live trade single-leg Nifty and Sensex
option strategies. Live at https://bt.aijaz.cloud (login required).

## What it does

- **Data:** 1-minute index, near-month futures (for volume) and option candles from Upstox, including
  expired contracts (Upstox Plus). CSV import and a demo data generator.
- **Strategy builder:** bullish and bearish rule sets on the index bars using any TA-Lib function, SMC
  (swings, BOS/CHoCH, FVG, order blocks, liquidity sweeps, premium/discount), volume profile (POC, VAH,
  VAL, low-volume nodes), market profile (TPO value area, initial balance, open type) and order flow
  (estimated delta, cumulative delta, divergence, streaks). Any number can be a parameter.
- **Option leg:** buy or sell, ATM ± N strikes or premium-based strike, nearest or next expiry, expiry-day
  rule, lots. Exits: stop and target in %, points or index points, trailing stop, exit time, opposite
  signal, max hold.
- **Backtest:** signals on closed bars only; entries at the next option candle's open; stop first when a
  candle touches both; dated Indian F&O costs (STT, exchange, SEBI, stamp, GST) and slippage.
- **Optimizer:** grid or Optuna search with an out-of-sample split, parameter heat map, walk-forward.
- **Paper and live:** the same engine runs on live 1-minute data in paper, shadow, Upstox sandbox or live
  mode. Live needs daily arming (type the name), a daily loss limit, lot caps, and has a kill switch.

## Layout

- `backend/app` FastAPI app (`main.py`), worker (`worker.py`), engine (`engine/`), brokers (`brokers/`),
  data store (`data/`), live runner and risk (`live/`).
- `frontend/` React + Vite + Lightweight Charts.
- `deploy/` Hostinger Docker Manager deployer and Caddy setup.

## Run locally

```bash
cd backend && pip install -r requirements.txt
BT_DATA_DIR=./data BT_SETUP_CODE=local uvicorn app.main:app --reload   # web on :8000
BT_DATA_DIR=./data python -m app.worker                                 # jobs and runners
cd ../frontend && npm install && npm run dev                              # UI on :5173
```

Tests: `cd backend && python -m pytest -q`.

## Deploy

Push to `main`, then Start the Docker Manager project `bt-deployer` on the VPS. Secrets live only in
`/docker/btapp/.env` on the server; data in `/docker/btapp/data`; daily SQLite backups in `/docker/btapp/backups`.
Broker keys are entered in the app's Settings and stored encrypted.
