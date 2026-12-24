
import os

# ==================== Telegram ====================

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_LONG_POLL_SECONDS = 20

# ==================== Fixed Binance Symbols ====================

FIXED_SYMBOLS = [
    "BTCUSDT",
    "ETHUSDT",
    "BNBUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "LINKUSDT",
    "AVAXUSDT",
    "ADAUSDT",
    "SUIUSDT",
    "LTCUSDT",
    "NEARUSDT",
    "ENAUSDT",
    "ONDOUSDT",
    "AAVEUSDT",
]

QUOTE_ASSET = "USDT"
UNIVERSE_CACHE_SECONDS = 1800

# ==================== Timeframes ====================

TIMEFRAMES = ["15m"]
SCAN_INTERVAL_SECONDS = 180
KLINES_LIMIT = 200

# ==================== Signal Limits ====================

MIN_SIGNAL_SCORE = 70
MAX_SIGNALS_PER_DAY = 10
MAX_SAVED_SIGNAL_IDS = 500

ENABLE_LONG = True
ENABLE_SHORT = True

# ==================== Strategy ====================

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

BREAKOUT_LOOKBACK = 20
VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2
PULLBACK_TOLERANCE = 0.003
STOP_BUFFER = 0.005

# ==================== Risk Management ====================

CAPITAL = float(os.getenv("CAPITAL", "20"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "1"))

TP1_R = 1
TP2_R = 2
FINAL_TP_R = 25

TP2_CLOSE_PERCENT = 50
MOVE_STOP_TO_BREAKEVEN = True

# ==================== Binance Futures API ====================

BINANCE_FUTURES_URL = "https://fapi.binance.com"
BINANCE_EXCHANGE_INFO = BINANCE_FUTURES_URL + "/fapi/v1/exchangeInfo"
BINANCE_KLINES = BINANCE_FUTURES_URL + "/fapi/v1/klines"

# ==================== Network ====================

REQUEST_TIMEOUT = 20
API_RETRY_ATTEMPTS = 3
API_RETRY_DELAY = 2
SCAN_SYMBOL_DELAY = 0.15

# ==================== Storage ====================

STATE_FILE = "bot_state.json"

# ==================== Logging ====================

LOG_LEVEL = "INFO"
