"""Browse source evidence from a saved help page."""

import os
import sys
from textwrap import wrap


def visible_text(text):
    """Show control characters as text."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in text)


def print_suggestion(command, notes):
    """Print a readable review while preserving plain output for pipes."""
    terminal = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    color = terminal and "NO_COLOR" not in os.environ
    if terminal:
        print("── Suggested command")
    print(f"\x1b[1;36m{command}\x1b[0m" if color else command)
    if notes and terminal:
        print("\n── Indexed help")
    for note in notes:
        print(f"  {visible_text(note)}")
    if terminal:
        print()
    sys.stdout.flush()


def inspect_help(path, entries):
    """Show indexed options and their evidence in a read-only terminal view."""
    if (
        os.environ.get("TERM", "dumb") == "dumb"
        or not sys.stdin.isatty()
        or not sys.stdout.isatty()
    ):
        return False
    try:
        import curses
    except ImportError:
        return False

    def browse(screen):
        events = curses.BUTTON1_CLICKED | curses.REPORT_MOUSE_POSITION
        supported, _ = curses.mousemask(events)
        motion = bool(supported & curses.REPORT_MOUSE_POSITION)
        if motion:
            # Report pointer motion even when no mouse button is held.
            sys.stdout.write("\x1b[?1003h")
            sys.stdout.flush()
        try:
            return draw_options(curses, screen, path, entries)
        finally:
            if motion:
                sys.stdout.write("\x1b[?1003l")
                sys.stdout.flush()

    try:
        return curses.wrapper(browse)
    except curses.error:
        return False


def draw_options(curses, screen, path, entries):
    """Navigate a list with the keyboard or point at a visible option."""
    selected = offset = 0
    while True:
        height, width = screen.getmaxyx()
        if height < 11 or width < 50:
            return False
        list_width = min(25, width // 2)
        rows = height - 5
        offset = min(max(offset, selected - rows + 1), selected)
        screen.erase()
        screen.addnstr(0, 0, f"Indexed help / {path}", width - 1, curses.A_BOLD)
        screen.addstr(1, 0, "Hover, click, or use ↑ ↓.  Esc closes.")
        screen.addstr(3, 0, "Option", curses.A_BOLD)
        screen.addstr(3, list_width, "From local help", curses.A_BOLD)
        for index, (name, _) in enumerate(entries[offset : offset + rows], offset):
            style = curses.A_REVERSE if index == selected else curses.A_NORMAL
            screen.addnstr(4 + index - offset, 0, name, list_width - 1, style)
        for row, line in enumerate(wrap(entries[selected][1], width - list_width - 2)[:rows], 4):
            screen.addnstr(row, list_width, line, width - list_width - 2)
        screen.refresh()
        key = screen.getch()
        if key in (27, ord("q")):
            return True
        if key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
            delta = {
                curses.KEY_UP: -1,
                curses.KEY_DOWN: 1,
                curses.KEY_PPAGE: -rows,
                curses.KEY_NPAGE: rows,
            }[key]
            selected = min(max(selected + delta, 0), len(entries) - 1)
        elif key == curses.KEY_MOUSE:
            try:
                _, x, y, _, _ = curses.getmouse()
            except curses.error:
                continue
            index = offset + y - 4
            if 0 <= x < list_width and 4 <= y < 4 + rows and index < len(entries):
                selected = index
