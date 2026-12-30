"""A list you can drive with the arrow keys, the mouse or number keys.

Up/Down move, Right or Enter opens, Left or Esc goes back. A click opens a row.
Returns the chosen value, or None for Back.
"""
import sys

from prompt_toolkit.application import Application
from prompt_toolkit.data_structures import Point
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.output import create_output
from prompt_toolkit.styles import Style, merge_styles
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import Frame

STYLE = Style.from_dict({"heading": "ansiyellow", "number": "ansicyan bold", "label": "bold",
                         "hint": "ansibrightblack",
                         "live": "ansired bold", "paper": "ansigreen bold",
                         "keys": "ansibrightblack"})

# Selection bar and box border, so the mode is obvious at a glance.
MODE_STYLES = {
    True: Style.from_dict({"selected": "noreverse bg:#5f0000 #ffffff bold",       # LIVE: red
                           "frame.border": "#ff0000"}),
    False: Style.from_dict({"selected": "noreverse bg:#005f00 #ffffff bold",      # PAPER: green
                            "frame.border": "#00d75f"}),
}


def pad(value, width):
    return value + " " * (width - get_cwidth(value))


def select(title, sections, back="Back", footer=None, mouse=True, live=True, hotkeys=None,
           start=0, **app_options):
    """sections: [(heading, [(value, icon, label, hint)])]."""
    items = [item for _, group in sections for item in group]
    entries = items + [(None, "🔙", back, "")]  # Back is last, shown as number 0
    state = {"at": start if 0 <= start < len(items) else 0, "typed": ""}
    label_width = max(get_cwidth(e[2]) for e in entries)
    icons = any(e[1] for e in items)

    def move(step):
        state.update(at=(state["at"] + step) % len(entries), typed="")

    def clicker(index, app_exit):
        def handler(event):
            if event.event_type == MouseEventType.MOUSE_UP:
                state["at"] = index
                app_exit(entries[index][0])
            elif event.event_type == MouseEventType.MOUSE_MOVE:
                state["at"] = index
            else:
                return NotImplemented
        return handler

    def lines():
        out, index = [], 0

        def row(i):
            value, icon, label, hint = entries[i]
            number = 0 if i == len(items) else i + 1
            chosen = i == state["at"]
            handler = clicker(i, lambda v: app.exit(result=v))
            if chosen:
                out.append(("[SetCursorPosition]", ""))  # keeps it scrolled into view
            text = (f" {'▶' if chosen else ' '} {number:>2}  "
                    + (pad(icon, 3) if icons else "") + pad(label, label_width) + "  ")
            out.append(("class:selected" if chosen else "class:label", text, handler))
            out.append(("class:hint", f"{hint} \n", handler))

        for heading, group in sections:
            if heading:
                out.append(("class:heading", f"\n     {heading}\n" if index else f"     {heading}\n"))
            for _ in group:
                row(index)
                index += 1
        out.append(("", "\n"))
        row(len(items))
        out[-1] = ("class:hint", out[-1][1].rstrip("\n"), out[-1][2])
        return out

    keys = KeyBindings()

    @keys.add("up")
    def up(event):
        move(-1)

    @keys.add("down")
    @keys.add("tab")
    def down(event):
        move(1)

    @keys.add("right")
    @keys.add("enter")
    def open_(event):
        event.app.exit(result=entries[state["at"]][0])

    @keys.add("left")
    @keys.add("escape", eager=True)
    def go_back(event):
        event.app.exit(result=None)

    for digit in "0123456789":
        @keys.add(digit)
        def number(event, digit=digit):
            typed = state["typed"] + digit
            if not (typed.isdigit() and int(typed) <= len(items)):
                typed = digit
            if int(typed) <= len(items):
                state.update(typed=typed, at=int(typed) - 1 if int(typed) else len(items))

    for letter, value in (hotkeys or {}).items():
        keys.add(letter)(lambda event, value=value: event.app.exit(result=value))

    @keys.add("c-c")
    def interrupt(event):
        event.app.exit(exception=KeyboardInterrupt())

    @keys.add("c-d")
    def end(event):
        event.app.exit(exception=EOFError())

    body = Window(FormattedTextControl(lines, focusable=True, show_cursor=False),
                  dont_extend_height=True)
    widest = max(map(get_cwidth, "".join(part[1] for part in lines()).split("\n")))
    frame = Frame(body, title=title, width=max(widest, get_cwidth(title) + 8) + 2)
    parts = [VSplit([frame, Window()])]
    if footer:
        parts.append(Window(FormattedTextControl([footer]), height=1))
    hint = "↑↓ move   → / Enter open   ← back" + ("   mouse click" if mouse else "")
    parts.append(Window(FormattedTextControl([("class:keys", hint)]), height=1))
    # Menus go straight to the terminal so they don't fill the log file.
    app_options.setdefault("output", create_output(
        stdout=getattr(sys.stdout, "stream", sys.stdout)))
    app = Application(layout=Layout(HSplit(parts), focused_element=body), key_bindings=keys,
                      style=merge_styles([STYLE, MODE_STYLES[live]]),
                      mouse_support=mouse, erase_when_done=True, **app_options)
    return app.run()
