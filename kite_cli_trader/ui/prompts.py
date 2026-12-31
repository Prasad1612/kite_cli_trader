"""Questions asked by the menus, and the preview-then-confirm step for changes."""


import os

from . import common as ui
from ..safety import circuit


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
    circuit.check_command(kite, args)
    if kite.paper and args[0] == "orders":
        if yes("Apply to the PAPER account?"):
            result = kite.write(*args)
            print(f"✅ Paper order {result['order_id']} saved.")
        return
    if kite.show(*args, "--dry-run") != 0:
        return
    if not kite.live and not kite.not_money(args):
        print("🧪 Paper mode: orders and money changes are never sent.")
        return
    if yes(kite.warning + (warning + " " if warning else "") + "Send with --confirm?"):
        with kite.real_account():
            kite.show(*args, "--confirm")  # never retried


def pick_file(default):
    """Choose a CSV from the folder of `default`, or type a path. None means back."""
    folder = os.path.dirname(default)
    names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".csv")) \
        if os.path.isdir(folder) else []
    index = ui.choose(f"File from {folder}", [*names, "Type a file path"])
    if index is None:
        return None
    if index < len(names):
        return os.path.join(folder, names[index])
    return ask("CSV file path").strip('"')  # Windows "Copy as path" adds quotes
