"""X11 input through the XTest extension: keyboard (any Unicode character) and a pointer
fallback.

Characters are typed through spare keycodes (no keysyms in the current map) that are mapped to
the needed keysym on demand, so typing does not depend on the keyboard layout. Mapped keycodes
are cached least-recently-used first and cleared again on `close()`. The claimed keycodes are
recorded in a state file, so mappings left behind by a crash are reclaimed on the next start
(only keycodes from that record, so a real key is never taken).

A keycode that was pressed moments ago is not remapped at once: X clients look up the keysym
when they process the event, which may be after the remap. `REUSE_GUARD` waits that out.

Other programs may replace the whole keymap (`setxkbmap`, layout settings), so before typing the
claimed keycodes are compared with the current map. A keycode that no longer holds what phonepad
put there is given up, and is never cleared on `close()`: it may be a real key by now.
"""

from __future__ import annotations

import json
import logging
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, ClassVar, TypeVar

from phonepad.input.base import InputUnavailableError, NotchAccumulator
from phonepad.keys import KEYS
from phonepad.protocol import Button

log = logging.getLogger(__name__)

T = TypeVar("T")

NO_SYMBOL = 0
REUSE_GUARD = 0.1  # seconds between pressing a keycode and remapping it to another keysym


def char_to_keysym(ch: str) -> int | None:
    """The X keysym for one character, or None for control characters.

    Latin-1 printable characters have keysyms equal to their code point; everything else uses
    the Unicode keysym range 0x01000000 + code point.
    """
    cp = ord(ch)
    if cp < 0x20 or 0x7F <= cp < 0xA0:
        return None
    if cp < 0x100:
        return cp
    return 0x01000000 + cp


def is_unused(keysyms: Sequence[int]) -> bool:
    return not any(keysyms)


def looks_like_ours(keysyms: Sequence[int]) -> bool:
    """One keysym repeated (how phonepad maps a keycode); X may zero the later columns."""
    present = {k for k in keysyms if k}
    return len(present) == 1 and bool(keysyms[0])


def holds(keysyms: Sequence[int], keysym: int) -> bool:
    """Whether a keycode still has the mapping phonepad gave it (NO_SYMBOL: none yet)."""
    if keysym == NO_SYMBOL:
        return is_unused(keysyms)
    return looks_like_ours(keysyms) and keysyms[0] == keysym


class KeycodeCache:
    """Assigns spare keycodes to keysyms, evicting the least recently used one."""

    def __init__(self, keycodes: list[int], clock: Callable[[], float] = time.monotonic) -> None:
        if not keycodes:
            raise InputUnavailableError("no spare keycodes in the X keyboard map")
        self._free = list(keycodes)
        self._assigned: OrderedDict[int, int] = OrderedDict()  # keysym -> keycode
        self._last_press: dict[int, float] = {}  # keycode -> time of the last press
        self._clock = clock

    def get(self, keysym: int) -> tuple[int, bool, float]:
        """(keycode, needs_mapping, seconds to wait before remapping it) for `keysym`."""
        if keysym in self._assigned:
            self._assigned.move_to_end(keysym)
            return self._assigned[keysym], False, 0.0
        if self._free:
            keycode = self._free.pop(0)
        else:
            _, keycode = self._assigned.popitem(last=False)
        self._assigned[keysym] = keycode
        since = self._clock() - self._last_press.get(keycode, float("-inf"))
        return keycode, True, max(REUSE_GUARD - since, 0.0)

    def replace(self, lost: set[int], free: list[int]) -> None:
        """Forget the `lost` keycodes and whatever they were assigned to; add `free` ones."""
        self._free = [k for k in self._free if k not in lost] + free
        for keysym in [s for s, k in self._assigned.items() if k in lost]:
            del self._assigned[keysym]

    def pressed(self, keycode: int) -> None:
        self._last_press[keycode] = self._clock()

    def used(self) -> list[int]:
        return sorted(self._assigned.values())


class XSession:
    """A lazily opened X display connection, reopened on the next call after an error."""

    def __init__(self, display_name: str | None = None) -> None:
        self._name = display_name
        self._display: Any = None
        self.generation = 0  # increases with every new connection

    def get(self) -> Any:
        if self._display is None:
            from Xlib import display as xdisplay
            from Xlib import error as xerror

            try:
                d = xdisplay.Display(self._name)
            except (xerror.DisplayError, OSError) as exc:
                raise InputUnavailableError(f"cannot open X display: {exc}") from exc
            if not d.has_extension("XTEST"):
                d.close()
                raise InputUnavailableError("the X server has no XTEST extension")
            self._display = d
            self.generation += 1
        return self._display

    def reset(self) -> None:
        if self._display is not None:
            try:
                self._display.close()
            except Exception:
                log.debug("closing X display failed", exc_info=True)
        self._display = None

    def call(self, action: Callable[[Any], T]) -> T:
        """Run `action(display)`, handling the events X sent us before and after it.

        A broken connection is not retried here: a multi-key action may have been partly
        delivered, and repeating it would type text twice. The next call reconnects.
        """
        from Xlib import error as xerror

        display = self.get()
        try:
            self._drain(display)  # keymap changes made by others since the last call
            result = action(display)
            self._drain(display)
            return result
        except (xerror.ConnectionClosedError, BrokenPipeError, ConnectionError) as exc:
            self.reset()
            raise InputUnavailableError("lost the connection to the X server") from exc

    @staticmethod
    def _drain(display: Any) -> None:
        """Nobody else reads this connection's events (MappingNotify after every remap), so
        without this they would pile up for the lifetime of the server."""
        from Xlib import X

        while display.pending_events():
            event = display.next_event()
            if event.type == X.MappingNotify:
                display.refresh_keyboard_mapping(event)

    def close(self) -> None:
        self.reset()


class XTestKeyboard:
    name = "xtest"

    def __init__(self, session: XSession, record: Path | None = None) -> None:
        self._session = session
        self._record = record  # JSON list of the keycodes claimed as spares
        self._cache: KeycodeCache | None = None
        self._generation = -1
        self._per_keycode = 0
        self._claimed: dict[int, int] = {}  # spare keycode -> keysym it holds (or NO_SYMBOL)

    def _read_keymap(self, d: Any) -> dict[int, Sequence[int]]:
        first = d.display.info.min_keycode
        mapping = d.get_keyboard_mapping(first, d.display.info.max_keycode - first + 1)
        self._per_keycode = len(mapping[0]) if mapping else 1
        return {first + i: keysyms for i, keysyms in enumerate(mapping)}

    def _current_cache(self, d: Any) -> KeycodeCache:
        """The spare keycode cache, brought in line with the keymap X has right now."""
        keymap = self._read_keymap(d)
        unused = [k for k, keysyms in keymap.items() if is_unused(keysyms) and k > 8]
        if self._cache is None or self._generation != self._session.generation:
            self._claimed = dict.fromkeys(unused, NO_SYMBOL)
            for keycode in self._recorded():
                keysyms = keymap.get(keycode, ())
                if keycode not in self._claimed and looks_like_ours(keysyms):
                    self._claimed[keycode] = keysyms[0]  # left behind by an earlier run
            self._save_record(sorted(self._claimed))
            self._cache = KeycodeCache(sorted(self._claimed))
            self._generation = self._session.generation
            return self._cache

        lost = {k for k, keysym in self._claimed.items() if not holds(keymap[k], keysym)}
        if lost:
            log.info("the keymap was changed by another program, updating the spare keycodes")
            for keycode in lost:
                del self._claimed[keycode]
            free = [k for k in unused if k not in self._claimed]
            self._claimed.update(dict.fromkeys(free, NO_SYMBOL))
            self._save_record(sorted(self._claimed))
            self._cache.replace(lost, free)
            if not self._claimed:
                self._cache = None  # look again on the next use
                raise InputUnavailableError("no spare keycodes in the X keyboard map")
        return self._cache

    def _recorded(self) -> list[int]:
        if self._record is None:
            return []
        try:
            data = json.loads(self._record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [k for k in data if isinstance(k, int)] if isinstance(data, list) else []

    def _save_record(self, keycodes: list[int]) -> None:
        if self._record is None:
            return
        try:
            self._record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self._record.with_suffix(".tmp")
            tmp.write_text(json.dumps(keycodes), encoding="utf-8")
            tmp.replace(self._record)
        except OSError:
            log.warning("cannot record spare keycodes in %s", self._record, exc_info=True)

    def _tap(self, d: Any, keycode: int) -> None:
        from Xlib import X
        from Xlib.ext import xtest

        xtest.fake_input(d, X.KeyPress, keycode)
        xtest.fake_input(d, X.KeyRelease, keycode)

    def _tap_keysym(self, d: Any, cache: KeycodeCache, keysym: int) -> None:
        keycode, needs_mapping, wait = cache.get(keysym)
        if needs_mapping:
            if wait:
                d.sync()
                time.sleep(wait)
            d.change_keyboard_mapping(keycode, [[keysym] * self._per_keycode])
            self._claimed[keycode] = keysym
            d.sync()  # the mapping must reach the server before the key event
        self._tap(d, keycode)
        cache.pressed(keycode)

    def _press_special(self, d: Any, key: str) -> None:
        from Xlib import XK

        keysym = XK.string_to_keysym(KEYS[key].x_keysym)
        # A keycode that gives the keysym without modifiers in the first group.
        for keycode, index in d.keysym_to_keycodes(keysym):
            if index == 0:
                self._tap(d, int(keycode))
                return
        self._tap_keysym(d, self._current_cache(d), keysym)

    def key(self, key: str) -> None:
        def press(d: Any) -> None:
            self._press_special(d, key)
            d.sync()

        self._session.call(press)

    def type_text(self, text: str) -> None:
        def type_all(d: Any) -> None:
            cache = self._current_cache(d)
            for ch in text:
                if ch == "\n":
                    self._press_special(d, "enter")
                elif ch == "\t":
                    self._press_special(d, "tab")
                elif (keysym := char_to_keysym(ch)) is not None:
                    self._tap_keysym(d, cache, keysym)
            d.sync()

        self._session.call(type_all)

    def close(self) -> None:
        """Clear what phonepad mapped, including reclaimed leftovers (best effort)."""
        if self._cache is None:
            return
        self._cache = None
        try:
            d = self._session.get()
            keymap = self._read_keymap(d)
            for keycode, keysym in self._claimed.items():
                if keysym != NO_SYMBOL and holds(keymap[keycode], keysym):
                    d.change_keyboard_mapping(keycode, [[NO_SYMBOL] * self._per_keycode])
            d.sync()
            if self._record is not None:
                self._record.unlink(missing_ok=True)
        except Exception:
            log.debug("restoring the keymap failed", exc_info=True)


class XTestPointer:
    """Pointer fallback when uinput is not available (scrolling in whole notches)."""

    name = "xtest"
    _BUTTONS: ClassVar[dict[str, int]] = {"left": 1, "middle": 2, "right": 3}

    def __init__(self, session: XSession) -> None:
        self._session = session
        self._session.get()  # fail now if X is not reachable
        self._wheel = NotchAccumulator()
        self._hwheel = NotchAccumulator()

    def move(self, dx: int, dy: int) -> None:
        from Xlib import X
        from Xlib.ext import xtest

        def act(d: Any) -> None:
            xtest.fake_input(d, X.MotionNotify, detail=True, x=dx, y=dy)
            d.flush()

        self._session.call(act)

    def scroll(self, dx: int, dy: int) -> None:
        vertical = self._wheel.add(dy)
        horizontal = self._hwheel.add(dx)
        clicks = [4 if vertical > 0 else 5] * abs(vertical)
        clicks += [7 if horizontal > 0 else 6] * abs(horizontal)
        if clicks:
            self._click_all(clicks)

    def _click_all(self, buttons: list[int]) -> None:
        from Xlib import X
        from Xlib.ext import xtest

        def act(d: Any) -> None:
            for b in buttons:
                xtest.fake_input(d, X.ButtonPress, b)
                xtest.fake_input(d, X.ButtonRelease, b)
            d.flush()

        self._session.call(act)

    def button(self, button: Button, pressed: bool) -> None:
        from Xlib import X
        from Xlib.ext import xtest

        def act(d: Any) -> None:
            event = X.ButtonPress if pressed else X.ButtonRelease
            xtest.fake_input(d, event, self._BUTTONS[button])
            d.flush()

        self._session.call(act)

    def prepare_session(self) -> None:
        pass

    def close(self) -> None:
        pass
