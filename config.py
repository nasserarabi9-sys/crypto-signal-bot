import os

# ==================== Binance ====================

BINANCE_BASE_URL = "https://fapi.binance.com"
QUOTE_ASSET = "USDT"

# ==================== Fixed Symbols ====================

SYMBOLS = [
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

# ==================== Timeframe ====================

TIMEFRAME = "15m"
TIMEFRAME_SECONDS = 900
KLINES_LIMIT = 200

# ==================== Strategy ====================

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

# ==================== Breakout ====================

BREAKOUT_LOOKBACK = 20
BREAKOUT_REQUIRE_CLOSE = True

# ==================== Spike ====================

VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

# Both volume and candle range are required
SPIKE_REQUIRE_BOTH = True

# ==================== Pullback ====================

PULLBACK_TOLERANCE = 0.003

# Flexible pullback candle sequence
PULLBACK_MIN_CANDLES = 1
PULLBACK_MAX_CANDLES = 5

# ==================== Stop Loss ====================

STOP_BUFFER = 0.005

# ==================== Signal Direction ====================

ENABLE_LONG = True
ENABLE_SHORT = True

# ==================== Signal Score ====================

MIN_SIGNAL_SCORE = 70

# ==================== Risk Management ====================

CAPITAL = float(os.getenv("CAPITAL", "20"))
RISK_PERCENT = float(os.getenv("RISK_PERCENT", "1"))

# ==================== Take Profit ====================

TP1_R = 1.0
TP2_R = 2.0
FINAL_TP_R = 25.0

# Close 50% manually at TP2
TP2_CLOSE_PERCENT = 50

# Move remaining position stop to breakeven manually
MOVE_SL_TO_BREAKEVEN_AT_TP2 = True

# ==================== Scanner ====================

SCAN_INTERVAL_SECONDS = 180
SCAN_DELAY_SECONDS = 180

MAX_SIGNALS_PER_DAY = 10

# ==================== Telegram ====================

TELEGRAM_TOKEN = os.getenv(
    "TELEGRAM_TOKEN",
    os.getenv("TELEGRAM_BOT_TOKEN", "")
)

TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ==================== State ====================

STATE_FILE = "bot_state.json"

# ==================== Network ====================

REQUEST_TIMEOUT = 15
MAX_RETRIES = 3
RETRY_DELAY = 3

# ==================== Logging ====================

LOG_LEVEL = "INFO"

# ==================== Safety ====================

AUTO_TRADING = False
SIGNALS_ONLY = True

# ==================== Validation ====================

if len(SYMBOLS) != 15:
    raise ValueError("Exactly 15 symbols are required")

if len(set(SYMBOLS)) != len(SYMBOLS):
    raise ValueError("Duplicate symbols detected")

if TIMEFRAME != "15m":
    raise ValueError("Only 15m timeframe is allowed")

if FINAL_TP_R != 25.0:
    raise ValueError("Final TP must be 25R")

if TP2_CLOSE_PERCENT != 50:
    raise ValueError("TP2 close percentage must be 50")

if AUTO_TRADING:
    raise ValueError("Automatic trading is disabled")
