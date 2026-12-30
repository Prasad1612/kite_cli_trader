"""Optional log file: logs/kite_cli_trader.log"""
import logging
import os
import re
import sys

LOG_FILE = os.path.join("logs", "kite_cli_trader.log")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
log = logging.getLogger("kite_cli_trader")
log.propagate = False
log.addHandler(logging.NullHandler())  # silent unless setup() is called


class Tee:
    """Writes to the terminal as before, and copies each finished line to the log."""

    def __init__(self, stream):
        self.stream, self.buffer_line = stream, ""

    def write(self, data):
        self.stream.write(data)
        *lines, self.buffer_line = (self.buffer_line + data).split("\n")
        for line in lines:
            line = ANSI.sub("", line).rstrip()
            if line:
                log.info(line)
        return len(data)

    def __getattr__(self, name):  # flush, isatty, encoding, fileno...
        return getattr(self.stream, name)


def command(args):
    """A `kite` command line for the log, with secrets hidden."""
    text = " ".join(str(a) for a in args)
    return "kite " + re.sub(r"(?i)((?:token|secret|password|api_key|checksum)[=\s\"':]+)[^\s\"',}]+",
                            r"\1<redacted>", text)


def setup():
    os.makedirs("logs", exist_ok=True)
    handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    sys.stdout = Tee(sys.stdout)
    print(f"📝 Logging to {LOG_FILE}")
