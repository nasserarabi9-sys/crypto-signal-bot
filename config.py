
import os

# ==========================================
# CRYPTO SIGNAL BOT - CONFIG
# Exchange: OKX
# ==========================================

# Exchange
EXCHANGE = "OKX"
OKX_BASE_URL = "https://www.okx.com"

# Market
MARKET_TYPE = "SWAP"
INST_TYPE = "SWAP"
QUOTE_CURRENCY = "USDT"

# Symbols - 15 fixed pairs
OKX_SYMBOLS = [
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "BNB-USDT-SWAP",
    "SOL-USDT-SWAP",
    "XRP-USDT-SWAP",
    "DOGE-USDT-SWAP",
    "LINK-USDT-SWAP",
    "AVAX-USDT-SWAP",
    "ADA-USDT-SWAP",
    "SUI-USDT-SWAP",
    "LTC-USDT-SWAP",
    "NEAR-USDT-SWAP",
    "ENA-USDT-SWAP",
    "ONDO-USDT-SWAP",
    "AAVE-USDT-SWAP",
]

# Timeframes
TIMEFRAMES = ["5m", "10m", "15m"]
TIMEFRAME = "15m"

# Scanner
SCAN_INTERVAL = 180
KLINE_LIMIT = 200

# Strategy
STRATEGY = "BREAKOUT_SPIKE_PULLBACK_PUSH_GAP"

ENABLE_BREAKOUT = True
ENABLE_SPIKE = True
ENABLE_PULLBACK = True
ENABLE_PUSH_GAP = True

# Signal filters
MIN_SIGNAL_SCORE = 70
MIN_SCORE = 70

ENABLE_LONG = True
ENABLE_SHORT = True

# Signal limits
MAX_DAILY_SIGNALS = 10

# Risk management
CAPITAL = 20
RISK_PERCENT = 1

FINAL_TP_R = 25
TP2_CLOSE_PERCENT = 50
MOVE_SL_TO_BREAKEVEN = True

# Automatic trading OFF
AUTO_TRADING = False
SIGNALS_ONLY = True
ENABLE_ORDER_EXECUTION = False

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv(
    "TELEGRAM_BOT_TOKEN", ""
)

TELEGRAM_CHAT_ID = os.getenv(
    "TELEGRAM_CHAT_ID", ""
)

TELEGRAM_POLL_INTERVAL = 20

# API settings
API_TIMEOUT = 20
API_RETRY_ATTEMPTS = 3
RETRY_ATTEMPTS = 3
RETRY_DELAY = 2

# Logging
LOG_LEVEL = "INFO"
