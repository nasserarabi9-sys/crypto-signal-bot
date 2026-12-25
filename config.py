
import os

# ============================================================
# CRYPTO SIGNAL BOT V5.3
# OKX ONLY - FIXED 100 SYMBOLS
# TELEGRAM SIGNALS ONLY
# ============================================================

VERSION = "V5.3"

# ============================================================
# 1. EXCHANGE SETTINGS - OKX ONLY
# ============================================================

QUOTE_ASSET = "USDT"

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

OKX_CANDLES_ENDPOINT = OKX_CANDLES
OKX_MARKET_CANDLES = OKX_CANDLES

ANALYSIS_EXCHANGE = "OKX"

# ============================================================
# 2. FIXED MARKET UNIVERSE - 100 SYMBOLS
# ============================================================

UNIVERSE_MODE = "FIXED_SYMBOLS"
UNIVERSE_SOURCE = "OKX"
TOP_N = 100
TOP_N_SYMBOLS = 100

OKX_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "ZECUSDT", "SOLUSDT", "XRPUSDT",
    "CATIUSDT", "SKYAIUSDT", "HYPEUSDT", "BTWUSDT", "HOMEUSDT",
    "BNBUSDT", "DOGEUSDT", "STRKUSDT", "GWEIUSDT", "1000PEPEUSDT",
    "SUPERUSDT", "ENAUSDT", "NEARUSDT", "4USDT", "PUMPUSDT",
    "INITUSDT", "EVAAUSDT", "ADAUSDT", "WLDUSDT", "ESPORTSUSDT",
    "SUIUSDT", "ATUSDT", "RIVERUSDT", "UNIUSDT", "LINKUSDT",
    "POWRUSDT", "AAVEUSDT", "PLAYUSDT", "XMRUSDT", "CAPUSDT",
    "BIRBUSDT", "TAOUSDT", "LITUSDT", "LTCUSDT", "AVAXUSDT",
    "GALAUSDT", "DIAUSDT", "OUSDT", "ICNTUSDT", "BCHUSDT",
    "TRUMPUSDT", "ZILUSDT", "ONDOUSDT", "FIGHTUSDT", "FILUSDT",
    "ARBUSDT", "VVVUSDT", "BMTUSDT", "FRAXUSDT", "DOTUSDT",
    "INJUSDT", "PIEVERSEUSDT", "JTOUSDT", "XLMUSDT", "USELESSUSDT",
    "RECALLUSDT", "ALGOUSDT", "BLESSUSDT", "MONUSDT", "MMTUSDT",
    "BATUSDT", "WLFIUSDT", "DASHUSDT", "1000SHIBUSDT", "EDENUSDT",
    "FETUSDT", "AEROUSDT", "ZROUSDT", "TRXUSDT", "LISTAUSDT",
    "HBARUSDT", "TIAUSDT", "ASTERUSDT", "QNTUSDT", "BABYUSDT",
    "OPUSDT", "POWERUSDT", "CRVUSDT", "IDOLUSDT", "APTUSDT",
    "ETCUSDT", "AKEUSDT", "ETHFIUSDT", "PENGUUSDT", "ICPUSDT",
    "FARTCOINUSDT", "XPLUSDT", "PONSUSDT", "RAYSOLUSDT", "EGLDUSDT",
    "USUALUSDT", "VIRTUALUSDT", "FORMUSDT", "REDUSDT", "PIXELUSDT"
]

UNIVERSE_REFRESH_INTERVAL = 1800
UNIVERSE_CACHE_SECONDS = 1800

REQUIRE_OKX_SWAP = True
REQUIRE_USDT_QUOTE = True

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
RETRY_ATTEMPTS = API_RETRY_ATTEMPTS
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

VOLUME_SPIKE_MULTIPLIER = 1.5
RANGE_SPIKE_MULTIPLIER = 1.2

SPIKE_REQUIRE_BOTH = True

PULLBACK_TOLERANCE = 0.003
PULLBACK_MIN_CANDLES = 1
PULLBACK_MAX_CANDLES = 4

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

FINAL_REWARD_R = FINAL_TP_R

TP2_CLOSE_PERCENT = 50

MOVE_STOP_TO_BREAKEVEN = True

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

assert len(OKX_SYMBOLS) == 100
assert len(set(OKX_SYMBOLS)) == 100

assert UNIVERSE_SOURCE == "OKX"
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
