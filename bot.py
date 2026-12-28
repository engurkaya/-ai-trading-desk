from datetime import datetime, timezone
from pathlib import Path
import csv
import json
import sys
import requests
import pandas as pd

# BTC/USD PAPER SIMULATION ONLY. No real orders or exchange credentials.
BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / "state"
WALLET_FILE = STATE_DIR / "virtual_wallet.json"
TRADES_FILE = STATE_DIR / "trade_history.csv"

INITIAL_CASH = 250.0
FEE = 0.001
STOP_PCT = 0.01
MIN_HOLD = 12
GAP_LIMIT = 0.025
CANDLE_SECONDS = 3600
COINBASE_URL = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
TRADE_FIELDS = ["entry_time", "exit_time", "entry_price", "exit_price",
                "quantity", "net_return_pct", "net_pnl", "exit_reason"]

def utc_now():
    return datetime.now(timezone.utc)

def save_wallet(wallet):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    temp_file = WALLET_FILE.with_suffix(".json.tmp")
    with temp_file.open("w", encoding="utf-8") as f:
        json.dump(wallet, f, indent=2, ensure_ascii=False)
    temp_file.replace(WALLET_FILE)

def ensure_state_files():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if not WALLET_FILE.exists():
        save_wallet({
            "initial_cash": INITIAL_CASH,
            "cash": INITIAL_CASH,
            "position": None,
            "last_processed_candle": "2026-12-28T10:00:00+00:00",
            "total_trades": 0,
            "created_at": "2026-12-28T10:46:13.866093+00:00",
            "mode": "SIMULATION"
        })
    if not TRADES_FILE.exists():
        with TRADES_FILE.open("w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=TRADE_FIELDS).writeheader()

def load_wallet():
    with WALLET_FILE.open("r", encoding="utf-8") as f:
        wallet = json.load(f)
    if wallet.get("mode") != "SIMULATION":
        raise RuntimeError("Güvenlik kontrolü: cüzdan SIMULATION modunda değil.")
    return wallet

def save_trade(trade):
    file_exists = TRADES_FILE.exists() and TRADES_FILE.stat().st_size > 0
    with TRADES_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(trade)

def get_live_btc_data():
    end_time = int(utc_now().timestamp())
    start_time = end_time - 300 * CANDLE_SECONDS
    params = {
        "granularity": CANDLE_SECONDS,
        "start": datetime.fromtimestamp(start_time, timezone.utc).isoformat(),
        "end": datetime.fromtimestamp(end_time, timezone.utc).isoformat()
    }
    response = requests.get(
        COINBASE_URL, params=params, timeout=25,
        headers={"User-Agent": "AI-Trading-Desk-Simulation"}
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list) or not data:
        raise ValueError("Coinbase veri döndürmedi.")

    df = pd.DataFrame(data, columns=["time", "low", "high", "open", "close", "volume"])
    df = df.sort_values("time").drop_duplicates("time").copy()
    for col in ["low", "high", "open", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="raise")
    df["datetime"] = pd.to_datetime(df["time"], unit="s", utc=True)

    current_hour = pd.Timestamp.now(tz="UTC").floor("h")
    df = df[df["datetime"] < current_hour].copy().reset_index(drop=True)
    if len(df) < 220:
        raise ValueError(f"EMA200 için yetersiz veri: {len(df)} mum.")

    df["EMA20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["close"].ewm(span=200, adjust=False).mean()
    delta = df["close"].diff()
    gain, loss = delta.clip(lower=0), -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss
    df["RSI"] = 100 - (100 / (1 + rs))
    df["EMA200_slope"] = df["EMA200"] / df["EMA200"].shift(24) - 1
    df["EMA200_gap"] = df["close"] / df["EMA200"] - 1
    return df

def create_live_signal(df):
    return (
        (df["close"] > df["EMA20"]) &
        (df["EMA20"] > df["EMA50"]) &
        (df["RSI"] > 30) & (df["RSI"] < 70) &
        (df["EMA200_slope"] > 0) &
        (df["EMA200_gap"] > GAP_LIMIT)
    ).astype(int)

def run_simulation_cycle():
    ensure_state_files()
    wallet = load_wallet()
    live_df = get_live_btc_data()
    signals = create_live_signal(live_df)
    latest_time = live_df.iloc[-1]["datetime"]

    if wallet["last_processed_candle"] is None:
        wallet["last_processed_candle"] = latest_time.isoformat()
        save_wallet(wallet)
        print("SIMÜLASYON BAŞLANGICI KAYDEDİLDİ:", latest_time)
        return

    cursor = pd.Timestamp(wallet["last_processed_candle"])
    if cursor.tzinfo is None:
        cursor = cursor.tz_localize("UTC")
    new_rows = live_df[live_df["datetime"] > cursor]

    if new_rows.empty:
        print("Yeni tamamlanmış saatlik mum yok.")
        print("Son işlenen mum:", wallet["last_processed_candle"])
        print("Sanal nakit:", round(float(wallet["cash"]), 2), "USD")
        print("Tamamlanan işlem:", wallet["total_trades"])
        return

    oldest_available = live_df.iloc[0]["datetime"]
    if cursor < oldest_available - pd.Timedelta(hours=1):
        raise RuntimeError(
            "Kayıtlı son mum Coinbase'in son 300 mumluk penceresinin dışında. "
            "Eksik mumlar sessizce atlanmasın diye bot durduruldu."
        )

    for idx in new_rows.index:
        if idx == 0:
            continue
        row = live_df.loc[idx]
        previous_signal = int(signals.loc[idx - 1])
        entered_this_bar = False

        if wallet["position"] is None and previous_signal == 1:
            entry_price = float(row["open"])
            available_cash = float(wallet["cash"])
            if available_cash <= 0:
                raise RuntimeError("Sanal nakit sıfır veya negatif.")
            quantity = available_cash * (1 - FEE) / entry_price
            wallet["position"] = {
                "entry_time": row["datetime"].isoformat(),
                "entry_price": entry_price,
                "quantity": quantity,
                "held_hours": 1,
                "stop_price": entry_price * (1 - STOP_PCT)
            }
            wallet["cash"] = 0.0
            entered_this_bar = True
            print("SANAL ALIM:", row["datetime"], "Fiyat:", round(entry_price, 2))

        position = wallet["position"]
        if position is not None and not entered_this_bar:
            entry_price = float(position["entry_price"])
            stop_price = float(position["stop_price"])
            held = int(position["held_hours"])
            exit_price = None
            exit_reason = None

            if held > 0 and float(row["open"]) <= stop_price:
                exit_price, exit_reason = float(row["open"]), "STOP_GAP"
            elif float(row["low"]) <= stop_price:
                exit_price, exit_reason = stop_price, "STOP"
            elif held >= MIN_HOLD and previous_signal == 0:
                exit_price, exit_reason = float(row["open"]), "SIGNAL"

            if exit_price is not None:
                quantity = float(position["quantity"])
                cash_after_exit = quantity * exit_price * (1 - FEE)
                original_cost = quantity * entry_price / (1 - FEE)
                net_pnl = cash_after_exit - original_cost
                net_return = (cash_after_exit / original_cost - 1) * 100
                save_trade({
                    "entry_time": position["entry_time"],
                    "exit_time": row["datetime"].isoformat(),
                    "entry_price": entry_price,
                    "exit_price": exit_price,
                    "quantity": quantity,
                    "net_return_pct": net_return,
                    "net_pnl": net_pnl,
                    "exit_reason": exit_reason
                })
                wallet["cash"] = cash_after_exit
                wallet["position"] = None
                wallet["total_trades"] += 1
                print("SANAL SATIŞ:", row["datetime"], "Neden:", exit_reason,
                      "Net getiri %:", round(net_return, 3))
            else:
                position["held_hours"] = held + 1

        wallet["last_processed_candle"] = row["datetime"].isoformat()
        save_wallet(wallet)

    print("\nSİMÜLASYON DURUMU")
    print("Son mum:", wallet["last_processed_candle"])
    print("Nakit:", round(float(wallet["cash"]), 2), "USD")
    print("Açık pozisyon:", wallet["position"])
    print("Tamamlanan işlem:", wallet["total_trades"])
    print("Mod:", wallet["mode"])

if __name__ == "__main__":
    try:
        run_simulation_cycle()
    except Exception as exc:
        print("SİMÜLASYON HATASI:", repr(exc), file=sys.stderr)
        raise
