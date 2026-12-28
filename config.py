# ==========================================
# CRYPTO SIGNAL BOT V4.2
# OKX STRICT QUALITY CONFIGURATION
# ==========================================

import os

# ------------------------------------------
# EXCHANGE
# ------------------------------------------

EXCHANGE = "OKX"

OKX_BASE_URL = "https://www.okx.com"

OKX_INSTRUMENTS_URL = (
    "https://www.okx.com/api/v5/public/instruments"
)

OKX_CANDLES_URL = (
    "https://www.okx.com/api/v5/market/candles"
)

# ------------------------------------------
# FIXED MARKET UNIVERSE
# EXACTLY 15 SYMBOLS
# ------------------------------------------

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
MARKET_TYPE = "SWAP"

# ------------------------------------------
# TIMEFRAMES
# ------------------------------------------

TIMEFRAMES = [
    "5m",
    "10m",
    "15m",
]

# 10m is synthesized from closed 5m candles.

# ------------------------------------------
# SCANNING
# ------------------------------------------

SCAN_INTERVAL_SECONDS = 180

UNIVERSE_CACHE_SECONDS = 1800
UNIVERSE_RETRY_SECONDS = 60

KLINES_LIMIT = 200

SCAN_SYMBOL_DELAY = 0.15

REQUEST_TIMEOUT = 20

API_RETRY_ATTEMPTS = 3
API_RETRY_DELAY = 2

# ------------------------------------------
# STRATEGY
# ------------------------------------------

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

ENABLE_LONG = True
ENABLE_SHORT = True

# ------------------------------------------
# SIGNAL QUALITY
# ------------------------------------------

MIN_SIGNAL_SCORE = 70

# ------------------------------------------
# BREAKOUT
# ------------------------------------------

BREAKOUT_LOOKBACK = 20

# ------------------------------------------
# VOLUME SPIKE
# ------------------------------------------

VOLUME_SPIKE_MULTIPLIER = 1.5

# ------------------------------------------
# RANGE SPIKE
# ------------------------------------------

RANGE_SPIKE_MULTIPLIER = 1.2

# ------------------------------------------
# CANDLE CONFIRMATION
# ------------------------------------------

MIN_BODY_RATIO = 0.55

MIN_CLOSE_POSITION = 0.70

# ------------------------------------------
# PULLBACK
# ------------------------------------------

PULLBACK_TOLERANCE = 0.003

MAX_PULLBACK_DEPTH = 1.25

# ------------------------------------------
# PUSH GAP
# ------------------------------------------

MIN_PUSH_GAP_ATR = 0.03

# ------------------------------------------
# TREND FILTER
# ------------------------------------------

EMA_FAST = 20
EMA_SLOW = 50

TREND_SLOPE_LOOKBACK = 5

# ------------------------------------------
# MOMENTUM FILTER
# ------------------------------------------

RSI_PERIOD = 14

LONG_RSI_MIN = 50
LONG_RSI_MAX = 75

SHORT_RSI_MIN = 25
SHORT_RSI_MAX = 50

# ------------------------------------------
# ATR
# ------------------------------------------

ATR_PERIOD = 14

MIN_STOP_ATR = 0.15
MAX_STOP_ATR = 2.5

# ------------------------------------------
# STOP LOSS
# ------------------------------------------

STOP_BUFFER = 0.005

# ------------------------------------------
# TAKE PROFIT
# ------------------------------------------

TP1_R = 1

TP2_R = 2

FINAL_TP_R = 25

# ------------------------------------------
# POSITION MANAGEMENT
# ------------------------------------------

TP2_CLOSE_PERCENT = 50

MOVE_STOP_TO_BREAKEVEN = True

# ------------------------------------------
# DAILY SIGNAL LIMIT
# ------------------------------------------

MAX_SIGNALS_PER_DAY = 10

MAX_SAVED_SIGNAL_IDS = 500

# ------------------------------------------
# TELEGRAM
# ------------------------------------------

TELEGRAM_BOT_TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TOKEN")
    or ""
).strip()

TELEGRAM_LONG_POLL_SECONDS = 20

# ------------------------------------------
# STATE
# ------------------------------------------

STATE_FILE = "bot_state.json"

# ------------------------------------------
# LOGGING
# ------------------------------------------

LOG_LEVEL = "INFO"

# ------------------------------------------
# SAFETY
# ------------------------------------------

AUTO_TRADING = False

SIGNALS_ONLY = True

# ==========================================
# END OF CONFIGURATION
# ==========================================
