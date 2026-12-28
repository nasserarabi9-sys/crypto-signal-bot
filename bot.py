
"""
Crypto Signal Bot V4.1
OKX Strict Quality Engine
"""

import os

# ==========================================
# EXCHANGE
# ==========================================

EXCHANGE = "OKX"

OKX_BASE_URL = "https://www.okx.com"

OKX_INSTRUMENTS_URL = (
    "https://www.okx.com/api/v5/public/instruments"
)

OKX_CANDLES_URL = (
    "https://www.okx.com/api/v5/market/candles"
)

# ==========================================
# FIXED SYMBOLS - EXACT 15
# ==========================================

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

# ==========================================
# TIMEFRAMES
# ==========================================

TIMEFRAMES = ["5m", "10m", "15m"]

# ==========================================
# SCANNER
# ==========================================

KLINES_LIMIT = 200

SCAN_INTERVAL_SECONDS = 180

SCAN_SYMBOL_DELAY = 0.15

UNIVERSE_CACHE_SECONDS = 1800

UNIVERSE_RETRY_SECONDS = 60

MAX_SIGNALS_PER_DAY = 10

# ==========================================
# STRATEGY
# ==========================================

ENABLE_BREAKOUT = True

ENABLE_SPIKE = True

ENABLE_PULLBACK = True

ENABLE_PUSH_GAP = True

ENABLE_LONG = True

ENABLE_SHORT = True

# ==========================================
# QUALITY FILTERS
# ==========================================

MIN_SIGNAL_SCORE = 70

BREAKOUT_LOOKBACK = 20

VOLUME_SPIKE_MULTIPLIER = 1.5

RANGE_SPIKE_MULTIPLIER = 1.2

MIN_BODY_RATIO = 0.55

MIN_CLOSE_POSITION = 0.70

# ==========================================
# PULLBACK
# ==========================================

PULLBACK_TOLERANCE = 0.003

MAX_PULLBACK_DEPTH = 1.25

# ==========================================
# PUSH GAP
# ==========================================

MIN_PUSH_GAP_ATR = 0.03

# ==========================================
# TREND FILTER
# ==========================================

EMA_FAST = 20

EMA_SLOW = 50

TREND_SLOPE_LOOKBACK = 5

# ==========================================
# MOMENTUM FILTER
# ==========================================

RSI_PERIOD = 14

LONG_RSI_MIN = 50

LONG_RSI_MAX = 75

SHORT_RSI_MIN = 25

SHORT_RSI_MAX = 50

# ==========================================
# VOLATILITY / STOP LOSS
# ==========================================

ATR_PERIOD = 14

MIN_STOP_ATR = 0.15

MAX_STOP_ATR = 2.5

STOP_BUFFER = 0.005

# ==========================================
# TAKE PROFIT
# ==========================================

TP1_R = 1

TP2_R = 2

FINAL_TP_R = 25

TP2_CLOSE_PERCENT = 50

MOVE_STOP_TO_BREAKEVEN = True

# ==========================================
# RISK
# ==========================================

RISK_PERCENT = 1

AUTO_TRADING = False

ENABLE_ORDER_EXECUTION = False

SIGNALS_ONLY = True

# ==========================================
# TELEGRAM
# ==========================================

TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN", ""
)

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID", ""
)

TELEGRAM_LONG_POLL_SECONDS = 20

# ==========================================
# API
# ==========================================

REQUEST_TIMEOUT = 20

API_RETRY_ATTEMPTS = 3

API_RETRY_DELAY = 2

# ==========================================
# STATE
# ==========================================

STATE_FILE = "bot_state.json"

MAX_SAVED_SIGNAL_IDS = 500

# ==========================================
# LOGGING
# ==========================================

LOG_LEVEL = "INFO"
