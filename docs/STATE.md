# Status and roadmap

_Last updated: 2026-12-27_

## Status

- Latest release: see the [changelog](../CHANGELOG.md).
- Working: touchpad, live typing with special keys, pairing, trusted networks, autostart and
  `phonepad doctor`. [SPEC.md](SPEC.md) describes the behaviour in detail.
- Every push is tested in CI: unit tests, end-to-end tests in headless Chrome emulating an iPhone
  and an Android phone, and typing against a separate X server.
- Used on an iPhone with Vivaldi, in the browser and as a home-screen app. Android has only been
  tested in emulation.

## Planned features

- **Media and volume keys**: play/pause, next, volume up/down/mute (uinput `KEY_*`, layout
  independent). Small: new keys in `keys.py` plus a panel.

## Open questions

Behaviour that depends on the phone's own keyboard and that automated tests cannot check. Reports
are welcome (please use the bug report form):

- iOS: is the first letter still capitalised automatically, with the invisible marker in front of
  the text?
- iOS: does Return with a pending autocorrection send the corrected word before the Enter?
- iOS: does dictation keep running when the field restores the marker?
- Android: does typing work with Gboard and other keyboards (composition, Enter), and how does the
  home-screen shortcut behave over plain HTTP?
- Is the tap-and-drag window (250 ms) comfortable, or do drags start by accident?

## Possible improvements

- Type characters that the active layout already has through their own keycodes (needs the XKB
  group), so most typing causes no keymap changes at all (ADR-0003).
- Pin trusted networks to the gateway MAC or Wi-Fi BSSID (ADR-0005).

## Ideas

Not scheduled, roughly ordered by how useful they are from the sofa:

- **Shortcut buttons**: configurable buttons (Alt+Tab, Super, F for fullscreen, Ctrl+W,
  browser back/forward) needing a "key with modifiers" message.
- **Three-finger gestures**: swipe for back/forward or workspaces, three-finger tap for middle
  click (the recognizer already ignores 3+ fingers).
- **Momentum scrolling** after a flick, and pinch to zoom (Ctrl+scroll).
- **mDNS host name** (`laptop.local`) and IPv6, so a new DHCP address does not break the
  home-screen app.
- **Presentation mode**: big next/previous buttons, blank screen, laser pointer overlay.
- **HTTPS with a local CA** installed on the phone: enables screen wake lock and motion sensors
  (an "air mouse"), and encrypts the token on the LAN (ADR-0004).
- **Wayland keyboard backend** (virtual-keyboard protocol, or uinput with xkbcommon) when
  Cinnamon on Wayland becomes the default (ADR-0003).
- **Clipboard sync** (phone ↔ laptop) and **send a URL** from the phone's share menu.
- **Cinnamon panel applet**: on/off switch, connected phones, "pair" button showing the QR
  code.
- **Multiple laptops**: one home-screen app per laptop already works; a picker could join them.
