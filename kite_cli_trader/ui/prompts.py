"""Questions asked by the menus, and the preview-then-confirm step for changes."""


class Cancel(Exception):
    pass


def ask(label, default=None, optional=False):
    value = input(f"✏️  {label}" + (f" [{default}]" if default else "") + ": ").strip()
    value = value or default
    if not value and not optional:
        raise Cancel
    return value


def yes(label):
    return input(f"⚠️  {label} (Y/N): ").strip().upper() == "Y"


def opt(flag, label, **kwargs):
    value = ask(label, **kwargs)
    return [flag, value] if value else []


def symbol(label="Instrument (EXCHANGE:SYMBOL)"):
    return ask(label, default="NSE:INFY").upper()


def whole(label, default, low=0, high=None):
    value = int(ask(label, default=str(default)))
    if value < low or (high is not None and value > high):
        raise ValueError(f"{label}: use {low} or more" if high is None
                         else f"{label}: use {low} to {high}")
    return value


def change(kite, *args, warning=None):
    """Preview with the CLI's dry run, then confirm before sending."""
    if kite.paper and args[0] == "orders":
        if yes("Apply to the PAPER account?"):
            result = kite.write(*args)
            print(f"✅ Paper order {result['order_id']} saved.")
        return
    if kite.show(*args, "--dry-run") != 0 or not kite.live:
        return
    if yes((warning + " " if warning else "") + "Send this LIVE?"):
        kite.show(*args, "--confirm")  # never retried
