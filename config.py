
import os

# ============================================================
# CRYPTO SIGNAL BOT V5.2
# BINANCE TOP 130 + OKX MARKET ANALYSIS
# TELEGRAM SIGNALS ONLY
# ============================================================

VERSION = "V5.2"

# ============================================================
# 1. EXCHANGE SETTINGS
# ============================================================

QUOTE_ASSET = "USDT"
TOP_N = 130

# Binance: انتخاب ارزها بر اساس حجم 24 ساعته
BINANCE_BASE_URL = os.getenv(
    "BINANCE_BASE_URL",
    "https://fapi.binance.com"
).rstrip("/")

BINANCE_EXCHANGE_INFO = BINANCE_BASE_URL + "/fapi/v1/exchangeInfo"
BINANCE_TICKER_24H = BINANCE_BASE_URL + "/fapi/v1/ticker/24hr"

# Aliases
BINANCE_EXCHANGE_INFO_ENDPOINT = BINANCE_EXCHANGE_INFO
BINANCE_24H_TICKER = BINANCE_TICKER_24H

# OKX: تحلیل بازار و دریافت کندل
OKX_BASE_URL = os.getenv(
    "OKX_BASE_URL",
    "https://www.okx.com"
).rstrip("/")

OKX_CANDLES = OKX_BASE_URL + "/api/v5/market/candles"
OKX_TICKERS = OKX_BASE_URL + "/api/v5/market/tickers"
OKX_INSTRUMENTS = OKX_BASE_URL + "/api/v5/public/instruments"

OKX_INST_TYPE = "SWAP"
OKX_QUOTE_CURRENCY = "USDT"
OKX_SWAP_SUFFIX = "-SWAP"

# Aliases
OKX_CANDLES_ENDPOINT = OKX_CANDLES
OKX_MARKET_CANDLES = OKX_CANDLES

# ============================================================
# 2. MARKET UNIVERSE
# ============================================================

UNIVERSE_MODE = "BINANCE_TOP_VOLUME"
UNIVERSE_SOURCE = "BINANCE"
ANALYSIS_EXCHANGE = "OKX"

TOP_N_SYMBOLS = 130
UNIVERSE_REFRESH_INTERVAL = 1800
UNIVERSE_CACHE_SECONDS = 1800

# Only shared eligible USDT perpetual pairs
REQUIRE_BINANCE_PERPETUAL = True
REQUIRE_OKX_SWAP = True
REQUIRE_USDT_QUOTE = True

# No fallback to another exchange's ranking
ALLOW_UNIVERSE_FALLBACK = False

# ============================================================
# 3. TIMEFRAME
# ============================================================

TIMEFRAME = "15m"
TIMEFRAMES = ["15m"]

KLINES_LIMIT = 200
CANDLE_LIMIT = 200

TIMEFRAME_SECONDS = 900

# ============================================================
# 4. SCANNING
# ============================================================

SCAN_INTERVAL_SECONDS = 180
SCAN_INTERVAL = SCAN_INTERVAL_SECONDS

SCAN_SYMBOL_DELAY = 0.15

REQUEST_TIMEOUT = 20

API_RETRY_ATTEMPTS = 3
API_RETRY_DELAY = 2

MAX_RETRIES = API_RETRY_ATTEMPTS
RETRY_DELAY = API_RETRY_DELAY

# ============================================================
# 5. SIGNAL SETTINGS
# ============================================================

MIN_SIGNAL_SCORE = 70

ENABLE_LONG = True
ENABLE_SHORT = True

MAX_SIGNALS_PER_DAY = 10

# ============================================================
# 6. STRATEGY ENGINE
# ============================================================

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

BREAKOUT_LOOKBACK = 20
BREAKOUT_REQUIRE_CLOSE = True

# Spike detection
VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

SPIKE_REQUIRE_BOTH = True

# Pullback
PULLBACK_TOLERANCE = 0.003
PULLBACK_MIN_CANDLES = 1
PULLBACK_MAX_CANDLES = 4

# Push Gap
PUSH_GAP_MIN_RANGE_MULTIPLIER = 0.10

# ============================================================
# 7. INDICATORS
# ============================================================

EMA_FAST = 20
EMA_SLOW = 50

RSI_PERIOD = 14

# ============================================================
# 8. RISK MANAGEMENT
# ============================================================

CAPITAL = float(os.getenv("CAPITAL", "20"))

RISK_PERCENT = float(
    os.getenv("RISK_PERCENT", "1")
)

STOP_BUFFER = 0.005

TP1_R = 1.0
TP2_R = 2.0
FINAL_TP_R = 25.0

# Compatibility alias
FINAL_REWARD_R = FINAL_TP_R

# Management at TP2
TP2_CLOSE_PERCENT = 50

MOVE_STOP_TO_BREAKEVEN = True

# Manual management only
AUTO_POSITION_MANAGEMENT = False
MANUAL_TP_MANAGEMENT = True

# ============================================================
# 9. TELEGRAM
# ============================================================

TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN",
    ""
).strip()

TELEGRAM_TOKEN = TELEGRAM_BOT_TOKEN

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID",
    ""
).strip()

TELEGRAM_LONG_POLL_SECONDS = 20

# ============================================================
# 10. TELEGRAM MANAGEMENT
# ============================================================

ENABLE_TELEGRAM_COMMANDS = True

ENABLE_START_COMMAND = True
ENABLE_STOP_COMMAND = True
ENABLE_STATUS_COMMAND = True
ENABLE_HELP_COMMAND = True

ENABLE_CHAT_SUBSCRIPTION = True

MAX_SAVED_SIGNAL_IDS = 1000

# ============================================================
# 11. TRADING MODE
# ============================================================

AUTO_TRADING = False
SIGNALS_ONLY = True

ENABLE_ORDER_EXECUTION = False
ENABLE_API_TRADING = False

# ============================================================
# 12. STATE AND LOGGING
# ============================================================

STATE_FILE = "bot_state.json"

LOG_LEVEL = "INFO"

# ============================================================
# 13. SAFETY VALIDATION
# ============================================================

assert TOP_N == 130

assert UNIVERSE_SOURCE == "BINANCE"
assert ANALYSIS_EXCHANGE == "OKX"

assert TIMEFRAME == "15m"
assert TIMEFRAMES == ["15m"]

assert MIN_SIGNAL_SCORE == 70

assert ENABLE_LONG is True
assert ENABLE_SHORT is True

assert TP1_R == 1.0
assert TP2_R == 2.0
assert FINAL_TP_R == 25.0

assert TP2_CLOSE_PERCENT == 50

assert AUTO_TRADING is False
assert ENABLE_ORDER_EXECUTION is False
assert SIGNALS_ONLY is True

assert MOVE_STOP_TO_BREAKEVEN is True
