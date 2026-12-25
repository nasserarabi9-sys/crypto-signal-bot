
import os

# =========================================================
# CRYPTO SIGNAL BOT V5.1
# BINANCE USD-M FUTURES
# DYNAMIC TOP 130
# =========================================================

VERSION = "V5.1"

# ---------------------------------------------------------
# BINANCE
# ---------------------------------------------------------

BINANCE_BASE_URL = os.getenv(
    "BINANCE_BASE_URL",
    "https://fapi.binance.com"
).rstrip("/")

QUOTE_ASSET = "USDT"
TOP_N = 130
TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900
KLINES_LIMIT = 200

# ---------------------------------------------------------
# TELEGRAM
# ---------------------------------------------------------

TELEGRAM_TOKEN = os.getenv(
    "TELEGRAM_TOKEN",
    os.getenv("TELEGRAM_BOT_TOKEN", "")
)

TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

TELEGRAM_POLL_TIMEOUT = 20

# ---------------------------------------------------------
# SCANNING
# ---------------------------------------------------------

SCAN_INTERVAL_SECONDS = 180
SCAN_DELAY_SECONDS = 0.15

UNIVERSE_REFRESH_SECONDS = 1800

REQUEST_TIMEOUT = 20
RETRY_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 2

# ---------------------------------------------------------
# SIGNAL LIMITS
# ---------------------------------------------------------

MIN_SIGNAL_SCORE = 70
MAX_SIGNALS_PER_DAY = 10
MAX_SAVED_SIGNAL_IDS = 500

# ---------------------------------------------------------
# TRADING MODE
# ---------------------------------------------------------

AUTO_TRADING = False
SIGNALS_ONLY = True

ENABLE_LONG = True
ENABLE_SHORT = True

# ---------------------------------------------------------
# STRATEGY
# ---------------------------------------------------------

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

BREAKOUT_LOOKBACK = 20
BREAKOUT_REQUIRE_CLOSE = True

# ---------------------------------------------------------
# SPIKE
# ---------------------------------------------------------

VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

SPIKE_REQUIRE_BOTH = True

# ---------------------------------------------------------
# PULLBACK
# ---------------------------------------------------------

PULLBACK_MIN_CANDLES = 2
PULLBACK_MAX_CANDLES = 8

PULLBACK_TOLERANCE = 0.003

# ---------------------------------------------------------
# PUSH GAP
# ---------------------------------------------------------

PUSH_GAP_MIN_RANGE_MULTIPLIER = 0.10

# ---------------------------------------------------------
# INDICATORS
# ---------------------------------------------------------

EMA_FAST = 9
EMA_SLOW = 21

RSI_PERIOD = 14

# ---------------------------------------------------------
# RISK MANAGEMENT
# ---------------------------------------------------------

CAPITAL = float(os.getenv("CAPITAL", "20"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "1"))

STOP_BUFFER = 0.005

TP1_R = 1.0
TP2_R = 2.0
FINAL_TP_R = 25.0

TP2_CLOSE_PERCENT = 50

MOVE_STOP_TO_BREAKEVEN = True

# ---------------------------------------------------------
# STATE
# ---------------------------------------------------------

STATE_FILE = "bot_state.json"

# ---------------------------------------------------------
# LOGGING
# ---------------------------------------------------------

LOG_LEVEL = "INFO"

# ---------------------------------------------------------
# SAFETY VALIDATION
# ---------------------------------------------------------

if TOP_N != 130:
    raise RuntimeError("TOP_N must be 130")

if TIMEFRAME != "15m":
    raise RuntimeError("Only 15m timeframe is supported")

if FINAL_TP_R != 25.0:
    raise RuntimeError("Final TP must be 25R")

if AUTO_TRADING:
    raise RuntimeError("Automatic trading must remain OFF")

if not SIGNALS_ONLY:
    raise RuntimeError("Signals-only mode must remain enabled")
