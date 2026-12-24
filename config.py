
import os

# -------------------- Telegram --------------------

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")

# -------------------- Market --------------------

QUOTE_ASSET = "USDT"
UNIVERSE_SIZE = 20

MARKET_CAP_WEIGHT = 0.60
VOLUME_WEIGHT = 0.40

MIN_24H_QUOTE_VOLUME_USDT = 10_000_000

EXCLUDED_BASE_ASSETS = {
    "USDC",
    "FDUSD",
    "TUSD",
    "BUSD",
    "DAI",
}

# -------------------- Timeframes --------------------

TIMEFRAMES = ["5m", "10m", "15m"]

SCAN_INTERVAL_SECONDS = 60

# -------------------- Signal settings --------------------

MIN_SIGNAL_SCORE = 70
MAX_SIGNALS_PER_DAY = 10

ENABLE_LONG = True
ENABLE_SHORT = True

# -------------------- Strategy settings --------------------

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

PULLBACK_TOLERANCE = 0.003
STOP_BUFFER = 0.005

# -------------------- Risk management --------------------

CAPITAL = float(os.getenv("CAPITAL", "20"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "1"))

TP1_R = 1
TP2_R = 2
FINAL_TP_R = 50

TP2_CLOSE_PERCENT = 50
MOVE_STOP_TO_BREAKEVEN = True

# -------------------- Data --------------------

BINANCE_FUTURES_URL = "https://fapi.binance.com"

KLINES_LIMIT = 200

REQUEST_TIMEOUT = 15

# -------------------- Storage --------------------

STATE_FILE = "bot_state.json"

# -------------------- Logging --------------------

LOG_LEVEL = "INFO"
