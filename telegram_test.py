
import os
import requests
import logging
from datetime import datetime, timezone

# ==========================================
# TELEGRAM CONNECTION DIAGNOSTIC
# CRYPTO SIGNAL BOT
# ==========================================

TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("TOKEN")
)

CHAT_ID = (
    os.getenv("TELEGRAM_CHAT_ID")
    or os.getenv("CHAT_ID")
)

TIMEOUT = 45

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("TELEGRAM_TEST")


def test_telegram():

    print("=" * 50)
    print("TELEGRAM CONNECTION TEST")
    print("=" * 50)

    if not TOKEN:
        print("ERROR: BOT TOKEN NOT FOUND")
        return False

    if not CHAT_ID:
        print("ERROR: CHAT ID NOT FOUND")
        return False

    session = requests.Session()

    # --------------------------------------
    # TEST 1: BOT API CONNECTION
    # --------------------------------------

    print("\n[1] Testing Telegram API...")

    try:

        response = session.get(
            f"https://api.telegram.org/bot{TOKEN}/getMe",
            timeout=TIMEOUT
        )

        print("HTTP STATUS:", response.status_code)

        response.raise_for_status()

        data = response.json()

        if not data.get("ok"):
            print("ERROR: Telegram API rejected token")
            print(data)
            return False

        bot = data["result"]

        print("BOT CONNECTION: SUCCESS")
        print("BOT USERNAME:", bot.get("username"))
        print("BOT ID:", bot.get("id"))

    except requests.exceptions.Timeout:

        print("ERROR: Telegram API TIMEOUT")
        return False

    except requests.exceptions.RequestException as e:

        print("ERROR: NETWORK CONNECTION")
        print(str(e))
        return False

    except Exception as e:

        print("ERROR:", str(e))
        return False

    # --------------------------------------
    # TEST 2: SEND MESSAGE
    # --------------------------------------

    print("\n[2] Testing message delivery...")

    message = (
        "✅ TELEGRAM CONNECTION TEST SUCCESSFUL\n\n"
        "🤖 Crypto Signal Bot\n"
        "🔧 Diagnostic: V1.0\n"
        "🌐 Host connection: OK\n"
        "📡 Telegram API: OK\n"
        "🕒 Time: "
        + datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    )

    try:

        response = session.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={
                "chat_id": CHAT_ID,
                "text": message
            },
            timeout=TIMEOUT
        )

        print("HTTP STATUS:", response.status_code)

        response.raise_for_status()

        result = response.json()

        if result.get("ok"):

            print("\nMESSAGE DELIVERY: SUCCESS")
            print("MESSAGE ID:", result["result"]["message_id"])
            print("CHAT ID:", result["result"]["chat"]["id"])
            print("\nTELEGRAM TEST PASSED")

            return True

        print("\nMESSAGE DELIVERY: FAILED")
        print("TELEGRAM RESPONSE:", result)

        return False

    except requests.exceptions.Timeout:

        print("ERROR: MESSAGE DELIVERY TIMEOUT")
        return False

    except requests.exceptions.RequestException as e:

        print("ERROR: MESSAGE DELIVERY NETWORK FAILURE")
        print(str(e))
        return False

    except Exception as e:

        print("ERROR:", str(e))
        return False

    finally:

        session.close()


if __name__ == "__main__":

    test_telegram()
