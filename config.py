
import os

# -------------------- Telegram --------------------

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_LONG_POLL_SECONDS = 25

# -------------------- Market --------------------

QUOTE_ASSET = "USDT"
UNIVERSE_SIZE = 20

MARKET_CAP_WEIGHT = 0.60
VOLUME_WEIGHT = 0.40

MIN_24H_QUOTE_VOLUME_USDT = 10_000_000

EXCLUDED_BASE_ASSETS = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI"
}

# -------------------- Timeframes --------------------

TIMEFRAMES = ["5m", "10m", "15m"]
SCAN_INTERVAL_SECONDS = 60

# -------------------- Signal settings --------------------

MIN_SIGNAL_SCORE = 70
MAX_SIGNALS_PER_DAY = 10
MAX_SAVED_SIGNAL_IDS_PER_CHAT = 1000

ALLOW_LONG = True
ALLOW_SHORT = True

REQUIRE_MULTI_CONFIRMATION = True
MIN_CONFIRMATIONS = 3

# -------------------- Strategy --------------------

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

PULLBACK_TOLERANCE = 0.003
STOP_BUFFER = 0.005

ENABLE_ABNORMAL_VOLATILITY_FILTER = True

# -------------------- Risk management --------------------

CAPITAL = float(os.getenv("CAPITAL", "20"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "1"))

TP1_REWARD_R = 1
TP2_REWARD_R = 2
FINAL_REWARD_R = 50

CLOSE_PERCENT_AT_TP2 = 50
MOVE_STOP_TO_BREAKEVEN = True

# -------------------- Binance data --------------------

BINANCE_FUTURES_URL = "https://fapi.binance.com"

BINANCE_EXCHANGE_INFO = (
    BINANCE_FUTURES_URL + "/fapi/v1/exchangeInfo"
)

BINANCE_TICKER_24H = (
    BINANCE_FUTURES_URL + "/fapi/v1/ticker/24hr"
)

BINANCE_KLINES = (
    BINANCE_FUTURES_URL + "/fapi/v1/klines"
)

COINGECKO_URL = "https://api.coingecko.com/api/v3/coins/markets"

CANDLE_LIMIT = 200
REQUEST_TIMEOUT = 15

# -------------------- Storage --------------------

STATE_FILE = "bot_state.json"

# -------------------- Logging --------------------

LOG_LEVEL = "INFO"
