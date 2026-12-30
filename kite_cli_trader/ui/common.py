"""Shared look: menus, tables and prompts."""
import sys
from datetime import datetime

from rich import box
from rich.padding import Padding
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()
GAP = 2  # blank columns to the left of tables
hold = False  # True when the last action left a result on screen to read
mouse = True  # set from MOUSE in kite_cli.py
live = True  # False with --paper; colours the selection bar and box
last = ""  # icon and label of the menu row chosen last


def begin(name):
    """A titled line above each selection's output, so results don't run together."""
    console.print("\n")
    console.rule(f"[bold cyan]{name}[/]  [dim]{datetime.now():%H:%M:%S}[/]", characters="━",
                 style="cyan")


def end(name):
    console.print()
    console.rule(f"[dim]end of {name}[/]", style="bright_black")


def interactive():
    """Arrow-key and mouse lists need a real terminal and prompt_toolkit."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        import prompt_toolkit  # noqa: F401
    except ImportError:
        return False
    return True


def choose(title, labels, back="Back"):
    """Returns the index of the chosen label, or None for back."""
    if interactive():
        from .selector import select

        items = [(i, "", label, "") for i, label in enumerate(labels)]
        chosen = select(title, [("", items)], back=back, mouse=mouse, live=live)
        print(f"👉 {title}: {back if chosen is None else labels[chosen]}")
        return chosen
    print(f"\n{title}\n")
    for i, label in enumerate(labels, 1):
        print(f"{i}. {label}")
    print(f"0. {back}")
    while True:
        choice = input("\n🔘 Choose a number: ").strip()
        if choice in ("0", ""):
            return None
        if choice.isdigit() and 0 < int(choice) <= len(labels):
            return int(choice) - 1
        print("❌ Invalid choice.")


def numbers(text, count):
    """"1,3" or "all" -> zero-based indexes."""
    text = text.strip().lower()
    if text == "all":
        return list(range(count))
    picked = sorted({int(n) - 1 for n in text.split(",") if n.strip()})
    if not all(0 <= i < count for i in picked):
        raise ValueError("no such number")
    return picked


def multi(title, labels):
    """Tick several rows by mouse, or type 1,3 / all. Empty = back."""
    if interactive():
        from . import panel

        rows = [f"{i:>2}  {label}" for i, label in enumerate(labels, 1)]
        buttons = [("Use ticked", None, "button"), ("Select all", "all", "button"),
                   ("Back", "", "button")]
        return numbers(panel.show(title, "No  Name", rows, buttons, mouse), len(labels))
    print(f"\n{title}")
    for i, label in enumerate(labels, 1):
        print(f"{i}. {label}")
    return numbers(input("Numbers (1,3 or all, Enter = back): "), len(labels))


chosen_before = {}  # menu title -> row picked last, highlighted when it opens again


def menu(title, sections, live, back="Back", hotkeys=None):
    """sections: [(heading, [(icon, label, hint, action)])]. Returns an action, or None for back."""
    global last
    show_notes()
    if interactive():
        from .selector import select

        flat = [item for _, items in sections for item in items]
        numbers = iter(range(len(flat)))
        rows = [(heading, [(next(numbers), icon, label, hint) for icon, label, hint, _ in items])
                for heading, items in sections]
        footer = (("class:live", "🔴 LIVE: orders are real") if live
                  else ("class:paper", "🧪 PAPER: orders are simulated"))
        chosen = select(title, rows, back=back, footer=footer, mouse=mouse, live=live,
                        hotkeys=hotkeys, start=chosen_before.get(title, 0))
        if callable(chosen):  # a hotkey
            last = "🚨 Kill switch"
            return chosen
        if chosen is None:
            return None
        chosen_before[title] = chosen
        last = f"{flat[chosen][0]} {flat[chosen][1]}"
        return flat[chosen][3]
    grid = Table.grid(padding=(0, 2))
    grid.add_column(justify="right", style="bold cyan")
    grid.add_column(width=2)
    grid.add_column(style="bold")
    grid.add_column(style="dim")
    actions, names = [], []
    for heading, items in sections:
        if heading:
            if actions:
                grid.add_row()
            grid.add_row("", "", f"[yellow]{heading}[/]")
        for icon, label, hint, action in items:
            actions.append(action)
            names.append(f"{icon} {label}")
            grid.add_row(str(len(actions)), icon, label, hint)
    grid.add_row()
    grid.add_row("0", "🔙", back)
    mode, colour = ("🔴 LIVE: orders are real", "red") if live else ("🧪 PAPER: orders are simulated", "green")
    # Menus go straight to the terminal so they don't fill the log file.
    screen = Console(file=getattr(sys.stdout, "stream", sys.stdout))
    screen.print()
    screen.print(Panel(grid, title=f"[bold]{title}[/]", subtitle=f"[bold {colour}]{mode}[/]",
                        border_style=colour, box=box.ROUNDED, padding=(1, 3), expand=False))
    while True:
        choice = input("👉 Choose a number: ").strip()
        if choice.lower() in (hotkeys or {}):
            last = "🚨 Kill switch"
            return hotkeys[choice.lower()]
        if choice == "0":
            return None
        if choice.isdigit() and 0 < int(choice) <= len(actions):
            last = names[int(choice) - 1]
            return actions[int(choice) - 1]
        console.print("[red]❌ Invalid choice.[/]")


def show_notes():
    """What the background watcher did since the last menu."""
    from ..trading import background  # here, because it imports modules that import this one

    background.flush()


def table(title, columns, rows):
    """columns: headings; a heading starting with '>' is right-aligned."""
    if not rows:
        console.print(f"\n[bold]{title}[/]\n[dim]  Nothing to show.[/]")
        return
    out = Table(title=title, title_justify="left", title_style="bold", box=box.ROUNDED,
                header_style="bold cyan")
    for name in columns:
        out.add_column(name.lstrip(">"), justify="right" if name.startswith(">") else "left",
                       overflow="fold")
    for row in rows:
        out.add_row(*row)
    console.print()
    console.print(Padding(out, (0, 0, 0, GAP), expand=False))


def text(value):
    return escape(str(value))


def rr_bar(entry, stop, target, last=None, width=8):
    """Risk:reward as a tiny bar: red from stop-loss to entry, green from entry to target.
    The dot is the last price; without one it marks the entry."""
    risk, reward = abs(entry - stop), abs(target - entry)
    if not risk or not reward:
        return Text("-", style="dim")
    share = risk / (risk + reward)
    red = min(width - 1, max(1, round(share * width)))
    at = share if last is None else (last - stop) / (target - stop)
    dot = min(width - 1, max(0, int(at * width)))
    bar = Text(f"1:{reward / risk:.1f} ", style="bold")
    for i in range(width):
        colour = "red" if i < red else "green"
        bar.append("●" if i == dot else "━", style="bold white" if i == dot else colour)
    return bar


def money(value, signed=False):
    if not signed:
        return f"{value:,.2f}"
    colour = "green" if value > 0 else "red" if value < 0 else "white"
    return f"[{colour}]{value:+,.2f}[/]"


def pick(rows, label="Number", describe=str):
    """Choose a row. Returns it, or None to go back."""
    if not rows:
        return None
    index = choose(label, [describe(row) for row in rows])
    return None if index is None else rows[index]
