"""Send warnings (lines with !!! or ⛔) to your phone through a Telegram bot.

Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID, or create credentials/telegram.json:
{"bot_token": "...", "chat_id": "..."}. Off when neither is set.
"""
import atexit
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

FILE = os.path.join("credentials", "telegram.json")
MARKS = ("!!!", "⛔")


def config():
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat) and os.path.exists(FILE):
        with open(FILE, encoding="utf-8-sig") as f:
            data = json.load(f)
        token, chat = data.get("bot_token"), data.get("chat_id")
    return (token, str(chat)) if token and chat else None


def send(cfg, text):
    """True if Telegram accepted it. The token is never printed."""
    token, chat = cfg
    body = urllib.parse.urlencode(dict(chat_id=chat, text=text[:4000])).encode()
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage",
                                    body, timeout=10) as reply:
            return reply.status == 200
    except Exception as e:  # a phone alert must never stop order handling
        sys.__stderr__.write(f"\nPhone alert not sent ({type(e).__name__}).\n")
        return False


class Watcher:
    """Passes output through and queues the warning lines, without waiting for the network."""

    def __init__(self, stream, cfg, mode):
        self.stream, self.cfg, self.mode = stream, cfg, mode
        self.line, self.seen = "", {}
        self.queue = queue.Queue()
        threading.Thread(target=self.work, daemon=True).start()

    def write(self, data):
        self.stream.write(data)
        *lines, self.line = (self.line + data).split("\n")
        for line in lines:
            self.alert(line)
        return len(data)

    def alert(self, line):
        """Queue the line for the phone if it is a warning."""
        text = line.replace("\a", "").strip()
        same = re.sub(r"^\[\d\d:\d\d:\d\d\] ", "", text)  # ignore the time of day
        if any(m in text for m in MARKS) and time.monotonic() - self.seen.get(same, -60) >= 60:
            self.seen[same] = time.monotonic()
            self.queue.put(f"[{self.mode}] {text}")

    def work(self):
        while True:
            send(self.cfg, self.queue.get())
            self.queue.task_done()

    def finish(self, seconds=5):
        end = time.monotonic() + seconds
        while self.queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.1)

    def __getattr__(self, name):
        return getattr(self.stream, name)


def unwrap(stream):
    """(the real terminal, the Watcher or None) behind the log and phone-alert wrappers."""
    watcher = None
    while "stream" in getattr(stream, "__dict__", {}):
        watcher = stream if isinstance(stream, Watcher) else watcher
        stream = stream.stream
    return stream, watcher


def install(live):
    try:
        cfg = config()
    except (OSError, ValueError) as e:
        print(f"⚠️  Phone alerts are off: {FILE} cannot be read ({type(e).__name__}).")
        return
    if cfg:
        sys.stdout = Watcher(sys.stdout, cfg, "LIVE" if live else "PAPER")
        atexit.register(sys.stdout.finish)
        print("📱 Phone alerts are on.")


def test(kite):
    cfg = config()
    if not cfg:
        print("To switch on: message @BotFather on Telegram to make a bot, send your bot a "
              "message, then put its token and your chat ID in credentials/telegram.json.")
    elif send(cfg, "Test alert from kite-cli-trader"):
        print("✅ Sent. Check your phone. Restart the program if you have just set this up.")
