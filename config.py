# =====================================
# SMC CRYPTO SIGNAL BOT CONFIG
# =====================================

# Exchange
EXCHANGE = "okx"

# Trading mode
SIGNALS_ONLY = True
AUTO_TRADING = False

# Timeframes
TIMEFRAME_TREND = "4h"
TIMEFRAME_STRUCTURE = "1h"
TIMEFRAME_ENTRY = "15m"

# Strategy
STRATEGY = "SMC"
ENTRY_MODEL = "HYBRID"

# Signal directions
ENABLE_LONG = True
ENABLE_SHORT = True

# Risk management
RISK_PER_TRADE = 1.0

# Telegram
TELEGRAM_ENABLED = True
TELEGRAM_BOT_TOKEN = ""
TELEGRAM_CHAT_ID = ""

# Scan settings
SCAN_INTERVAL = 60

# Logging
LOG_LEVEL = "INFO"
