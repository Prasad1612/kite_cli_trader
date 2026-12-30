"""Click or type: a checklist with buttons, used by the kill switch and file selection."""
from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Frame, TextArea

STYLE = Style.from_dict({"head": "bold ansicyan", "on": "bold ansiyellow", "hint": "ansibrightblack",
                         "danger": "bg:#8b0000 #ffffff bold", "button": "bg:#444444 #ffffff bold",
                         "frame.border": "ansired"})


def show(title, header, rows, buttons, mouse=True):
    """rows: aligned strings. buttons: [(label, command, style)].
    Returns the button's command, the typed text, or the ticked numbers as "1,3". "" = back."""
    ticked = set()

    def click(action):
        def handler(event):
            if event.event_type != MouseEventType.MOUSE_UP:
                return NotImplemented
            action()
        return handler

    def chosen():
        return ",".join(str(i + 1) for i in sorted(ticked))

    def body():
        out = [("class:head", f"      {header}\n")]
        for i, row in enumerate(rows):
            out.append(("class:on" if i in ticked else "",
                        f" [{'x' if i in ticked else ' '}] {row}\n",
                        click(lambda i=i: ticked.symmetric_difference_update({i}))))
        return out

    def bar():
        out = []
        for label, command, style in buttons:
            out.append((f"class:{style}", f" {label} ",
                        click(lambda c=command: app.exit(result=chosen() if c is None else c))))
            out.append(("", "  "))
        return out

    entry = TextArea(height=1, prompt="> ", multiline=False)
    keys = KeyBindings()

    @keys.add("enter")
    def enter(event):
        event.app.exit(result=entry.text.strip() or chosen())

    @keys.add("escape", eager=True)
    @keys.add("c-c")
    def back(event):
        event.app.exit(result="")

    hint = "Click a row or button, or type and press Enter. Esc = back"
    frame = Frame(HSplit([Window(FormattedTextControl(body), dont_extend_height=True),
                          Window(height=1),
                          Window(FormattedTextControl(bar), height=1),
                          Window(height=1), entry,
                          Window(FormattedTextControl([("class:hint", hint)]), height=1)]),
                  title=title)
    app = Application(layout=Layout(frame, focused_element=entry), key_bindings=keys,
                      style=STYLE, mouse_support=mouse, erase_when_done=True)
    return app.run()
