"""Wait between polls while watching for one key press (no Enter needed)."""
import os
import sys
import time

STEP = 0.05


def wait(seconds):
    """Sleep up to `seconds`. Returns the key pressed (lower case), or None."""
    if not sys.stdin.isatty():
        time.sleep(seconds)
        return None
    end = time.monotonic() + seconds
    if sys.platform == "win32":
        import msvcrt

        while time.monotonic() < end:
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key not in ("\x00", "\xe0"):
                    return key.lower()
                msvcrt.getwch()  # an arrow or F key: its second half reads as K, M, Q...
                continue
            time.sleep(STEP)
        return None
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd, termios.TCSANOW)  # keep a key pressed during the price checks
        if select.select([fd], [], [], seconds)[0]:
            # read the descriptor, so no typed text is left in Python's buffer
            return os.read(fd, 32).decode(errors="ignore")[:1].lower() or None
        return None
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
