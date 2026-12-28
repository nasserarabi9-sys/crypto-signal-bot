# ==========================================
# CRYPTO SIGNAL BOT V4.1
# CONFIGURATION
# ==========================================

# Exchange
EXCHANGE = "OKX"

OKX_BASE_URL = "https://www.okx.com"

OKX_INSTRUMENTS_URL = (
    "https://www.okx.com/api/v5/public/instruments"
)

OKX_TICKERS_URL = (
    "https://www.okx.com/api/v5/market/tickers"
)

OKX_CANDLES_URL = (
    "https://www.okx.com/api/v5/market/candles"
)

# Market
QUOTE_ASSET = "USDT"
MARKET_TYPE = "SWAP"

# Timeframes
TIMEFRAMES = ["5m", "10m", "15m"]

# Scanning
SCAN_INTERVAL = 180
CANDLE_LIMIT = 200
REQUEST_TIMEOUT = 20
MAX_RETRIES = 3
RETRY_DELAY = 2

# Strategy
ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

# Direction
ENABLE_LONG = True
ENABLE_SHORT = True

# Confirmation
REQUIRE_MULTI_CONFIRMATION = True
MIN_SCORE = 70

# Breakout
BREAKOUT_LOOKBACK = 20

# Volume
VOLUME_SPIKE_MULTIPLIER = 1.5

# Range
RANGE_SPIKE_MULTIPLIER = 1.2

# Pullback
PULLBACK_TOLERANCE = 0.003

# Stop Loss
STOP_BUFFER = 0.005

# Risk Management
CAPITAL = 20
RISK_PERCENT = 1

# Take Profit
TP1_R = 1
TP2_R = 2
FINAL_TP_R = 50

TP2_CLOSE_PERCENT = 50
MOVE_STOP_TO_BREAKEVEN = True

# Signals
MAX_SIGNALS_PER_DAY = 10

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_LONG_POLL_TIMEOUT = 20

# Trading
AUTO_TRADING = False
SIGNALS_ONLY = True
