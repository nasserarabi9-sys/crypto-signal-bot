
import os

# =========================================================
# BINANCE USDT-M FUTURES
# =========================================================

BINANCE_BASE_URL = "https://fapi.binance.com"

EXCHANGE_INFO_ENDPOINT = "/fapi/v1/exchangeInfo"
KLINES_ENDPOINT = "/fapi/v1/klines"
TICKER_24H_ENDPOINT = "/fapi/v1/ticker/24hr"

QUOTE_ASSET = "USDT"

# =========================================================
# DYNAMIC TOP 100 UNIVERSE
# =========================================================

TOP_SYMBOLS_COUNT = 100

# Refresh symbol ranking every 30 minutes
UNIVERSE_REFRESH_SECONDS = 1800

# No fixed symbol list.
# Symbols are selected dynamically by 24h quote volume.
SYMBOLS = []

# =========================================================
# TIMEFRAME
# =========================================================

TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900

KLINES_LIMIT = 200

# =========================================================
# STRATEGY
# =========================================================

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

ENABLE_LONG = True
ENABLE_SHORT = True

# =========================================================
# BREAKOUT
# =========================================================

BREAKOUT_LOOKBACK = 20
BREAKOUT_REQUIRE_CLOSE = True

# =========================================================
# SPIKE
# =========================================================

VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

SPIKE_REQUIRE_BOTH = True

# =========================================================
# FLEXIBLE PULLBACK
# =========================================================

PULLBACK_TOLERANCE = 0.003

PULLBACK_MIN_CANDLES = 1
PULLBACK_MAX_CANDLES = 4

# =========================================================
# PUSH GAP
# =========================================================

PUSH_GAP_MIN_RANGE_MULTIPLIER = 0.10

# =========================================================
# STOP LOSS
# =========================================================

STOP_BUFFER = 0.005

# =========================================================
# INDICATORS
# =========================================================

EMA_FAST = 20
EMA_SLOW = 50

RSI_PERIOD = 14

# =========================================================
# SMART SIGNAL SCORE
# =========================================================

MIN_SIGNAL_SCORE = 70

# =========================================================
# RISK MANAGEMENT
# =========================================================

CAPITAL = float(os.getenv("CAPITAL", "20"))

RISK_PERCENT = float(
    os.getenv("RISK_PERCENT", "1")
)

# =========================================================
# TAKE PROFIT
# =========================================================

TP1_R = 1.0
TP2_R = 2.0

FINAL_TP_R = 25.0

TP2_CLOSE_PERCENT = 50

MOVE_SL_TO_BREAKEVEN_AT_TP2 = True

# =========================================================
# SCANNER
# =========================================================

SCAN_INTERVAL_SECONDS = 180

SCAN_DELAY_SECONDS = 2

MAX_SIGNALS_PER_DAY = 10

MAX_SAVED_SIGNAL_IDS = 5000

# =========================================================
# TELEGRAM
# =========================================================

TELEGRAM_TOKEN = (
    os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or ""
)

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID", ""
)

TELEGRAM_POLL_TIMEOUT = 25

# =========================================================
# STATE
# =========================================================

STATE_FILE = "bot_state.json"

# =========================================================
# NETWORK
# =========================================================

REQUEST_TIMEOUT = 30

RETRY_ATTEMPTS = 3

RETRY_DELAY_SECONDS = 3

# =========================================================
# LOGGING
# =========================================================

LOG_LEVEL = "INFO"

# =========================================================
# SAFETY
# =========================================================

AUTO_TRADING = False
SIGNALS_ONLY = True

# =========================================================
# VALIDATION
# =========================================================

if TOP_SYMBOLS_COUNT != 100:
    raise ValueError("Exactly 100 symbols required")

if UNIVERSE_REFRESH_SECONDS < 300:
    raise ValueError("Universe refresh interval too short")

if TIMEFRAME != "15m":
    raise ValueError("Only 15m timeframe allowed")

if FINAL_TP_R != 25.0:
    raise ValueError("Final TP must be 25R")

if TP2_CLOSE_PERCENT != 50:
    raise ValueError("TP2 close must be 50%")

if AUTO_TRADING:
    raise ValueError("Automatic trading disabled")

if not 0 <= MIN_SIGNAL_SCORE <= 100:
    raise ValueError("Invalid signal score")

if TP1_R <= 0 or TP2_R <= TP1_R:
    raise ValueError("Invalid TP configuration")

if MAX_SAVED_SIGNAL_IDS < 1:
    raise ValueError("Invalid MAX_SAVED_SIGNAL_IDS")

if SCAN_DELAY_SECONDS < 0:
    raise ValueError("Invalid scan delay")

if PUSH_GAP_MIN_RANGE_MULTIPLIER < 0:
    raise ValueError("Invalid Push Gap multiplier")
