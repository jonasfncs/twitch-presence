"""Discord Rich Presence: zeigt "Watching Twitch" + Streamername, solange ein Browser-Tab auf
einem Twitch-Kanal offen ist.

Erkennung: Fenstertitel der Browser ("<Kanal> - Twitch" plus Browsername). Jedes Browserfenster
zeigt den Titel seines aktiven Tabs; ein Twitch-Tab im Hintergrund eines Fensters zaehlt nicht.
Windows, Python 3.8+, keine Abhaengigkeiten. Spricht mit der Discord-Desktop-App ueber die
Named Pipe \\\\?\\pipe\\discord-ipc-N.
"""
import ctypes
import ctypes.wintypes as wt
import json
import msvcrt
import os
import re
import struct
import sys
import time
import urllib.request
import uuid
from pathlib import Path

if getattr(sys, "frozen", False):
    # .exe: config.json neben der Exe hat Vorrang, sonst die eingebaute Standard-Config
    _external = Path(sys.executable).with_name("config.json")
    CONFIG_PATH = _external if _external.exists() else Path(sys._MEIPASS) / "config.json"
else:
    CONFIG_PATH = Path(__file__).with_name("config.json")

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4

ACTIVITY_WATCHING = 3  # 0 Playing, 1 Streaming, 2 Listening, 3 Watching, 5 Competing
MAX_FRAME = 1 << 20
RECONNECT_DELAY = 5.0
MIN_UPDATE_GAP = 15.0  # Discord begrenzt Presence-Updates auf etwa eines pro 15 s
UNSET = object()

TITLE_RE = re.compile(r"^(?:\(\d+\)\s*)?(.+?) - Twitch(?:\s[-\u2013\u2014]\s.*)?$")
CHANNEL_URL_RE = re.compile(r"^[A-Za-z0-9_]{1,25}$")
OG_IMAGE_RE = re.compile(r'<meta\s+property="og:image"\s+content="([^"]+)"')
AVATAR_PREFIX = "https://static-cdn.jtvnw.net/jtv_user_pictures/"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
AVATAR_TIMEOUT = 4.0
MAX_PAGE_BYTES = 2 << 20
_avatar_cache = {}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def load_config():
    if not CONFIG_PATH.exists():
        raise SystemExit(f"config.json fehlt: {CONFIG_PATH}")
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    client_id = str(cfg.get("client_id", "")).strip()
    if not client_id.isdigit():
        raise SystemExit("client_id ist leer oder keine Zahl (Application ID in config.json).")
    cfg["client_id"] = client_id
    cfg["_ignore"] = {s.strip().lower() for s in cfg.get("ignore_titles", [])}
    return cfg


def parse_channel(title, ignore):
    """Reine Funktion: Fenstertitel -> Kanalname oder None."""
    match = TITLE_RE.match(title.strip())
    if not match:
        return None
    channel = match.group(1).split(" - ")[0].strip()
    if not channel or channel.lower() in ignore:
        return None
    return channel


def find_twitch_channel(ignore):
    """Erstes (oberstes im Z-Order) sichtbare Fenster mit Twitch-Kanaltitel."""
    found = []

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0 or length > 1024:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        channel = parse_channel(buf.value, ignore)
        if channel:
            found.append(channel)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return found[0] if found else None


def parse_avatar(html):
    """Reine Funktion: Kanalseiten-HTML -> Profilbild-URL oder None (nur Twitch-CDN, nur Profilbilder)."""
    match = OG_IMAGE_RE.search(html)
    if not match:
        return None
    url = match.group(1)
    if url.startswith(AVATAR_PREFIX) and "profile_image" in url:
        return url
    return None


def fetch_avatar(channel):
    """Profilbild des Kanals von twitch.tv (og:image). Ergebnis, auch Fehlschlaege, wird gecacht."""
    if not CHANNEL_URL_RE.match(channel):
        return None
    key = channel.lower()
    if key in _avatar_cache:
        return _avatar_cache[key]
    url = None
    try:
        req = urllib.request.Request(f"https://www.twitch.tv/{key}", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=AVATAR_TIMEOUT) as resp:
            html = resp.read(MAX_PAGE_BYTES).decode("utf-8", errors="replace")
        url = parse_avatar(html)
    except (OSError, ValueError) as exc:
        print(f"Profilbild fuer {channel} nicht geladen: {exc}")
    _avatar_cache[key] = url
    return url


def read_exact(pipe, count):
    chunks = []
    remaining = count
    while remaining > 0:
        chunk = pipe.read(remaining)
        if not chunk:
            raise EOFError("Pipe geschlossen")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def send_frame(pipe, opcode, payload):
    data = json.dumps(payload).encode("utf-8")
    pipe.write(struct.pack("<ii", opcode, len(data)) + data)


def recv_frame(pipe):
    opcode, length = struct.unpack("<ii", read_exact(pipe, 8))
    if length < 0 or length > MAX_FRAME:
        raise ValueError(f"unplausible Frame-Laenge {length}")
    body = json.loads(read_exact(pipe, length).decode("utf-8")) if length else {}
    return opcode, body


def bytes_available(pipe):
    handle = msvcrt.get_osfhandle(pipe.fileno())
    avail = wt.DWORD(0)
    if not kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
        raise ConnectionError("Discord-Pipe nicht mehr lesbar")
    return avail.value


def drain_frames(pipe):
    while bytes_available(pipe) >= 8:
        opcode, body = recv_frame(pipe)
        if opcode == OP_PING:
            send_frame(pipe, OP_PONG, body)
        elif opcode == OP_CLOSE:
            raise ConnectionError(f"Discord hat die Verbindung geschlossen: {body}")
        elif body.get("evt") == "ERROR":
            print(f"Discord-Fehler: {body.get('data')}")


def open_pipe():
    for index in range(10):
        try:
            return open(rf"\\?\pipe\discord-ipc-{index}", "r+b", buffering=0)
        except OSError:
            continue
    return None


def build_activity(cfg, channel, start_time):
    activity = {
        "type": ACTIVITY_WATCHING,
        "details": cfg.get("details_template", "{channel}").format(channel=channel),
    }
    if cfg.get("state"):
        activity["state"] = cfg["state"]
    if cfg.get("show_timer", True):
        activity["timestamps"] = {"start": start_time}
    avatar = fetch_avatar(channel) if cfg.get("show_avatar", True) else None
    if avatar:
        activity["assets"] = {"large_image": avatar, "large_text": channel}
    label = cfg.get("button_label")
    if label and CHANNEL_URL_RE.match(channel):
        activity["buttons"] = [{"label": label[:32], "url": f"https://www.twitch.tv/{channel}"}]
    return activity


def set_activity(pipe, activity):
    send_frame(pipe, OP_FRAME, {
        "cmd": "SET_ACTIVITY",
        "args": {"pid": os.getpid(), "activity": activity},
        "nonce": str(uuid.uuid4()),
    })


def run_session(cfg):
    pipe = open_pipe()
    if pipe is None:
        raise ConnectionError("Discord-Pipe nicht gefunden (Discord Desktop gestartet?)")
    current = UNSET
    last_update = 0.0
    start_time = int(time.time())
    try:
        send_frame(pipe, OP_HANDSHAKE, {"v": 1, "client_id": cfg["client_id"]})
        opcode, body = recv_frame(pipe)
        if opcode == OP_CLOSE or body.get("evt") != "READY":
            raise ConnectionError(f"Handshake abgelehnt: {body}")
        print(f"verbunden als {body.get('data', {}).get('user', {}).get('username', '?')}")

        while True:
            drain_frames(pipe)
            channel = find_twitch_channel(cfg["_ignore"])
            now = time.time()
            if channel != current and now - last_update >= MIN_UPDATE_GAP:
                if channel is None:
                    set_activity(pipe, None)
                    print("kein Twitch-Tab - Presence entfernt")
                else:
                    start_time = int(now)
                    set_activity(pipe, build_activity(cfg, channel, start_time))
                    print(f"Presence: Watching {channel}")
                current = channel
                last_update = now
            time.sleep(cfg.get("poll_seconds", 2))
    except KeyboardInterrupt:
        try:
            set_activity(pipe, None)
        except OSError:
            pass
        raise
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def main():
    if sys.platform != "win32":
        raise SystemExit("Nur Windows (Named Pipe, EnumWindows).")
    if sys.stdout is None:  # .exe ohne Konsole: Ausgaben in Logdatei
        log_path = Path(os.environ.get("TEMP", ".")) / "TwitchPresence.log"
        sys.stdout = sys.stderr = open(log_path, "a", buffering=1, encoding="utf-8")
    cfg = load_config()
    try:
        while True:
            try:
                run_session(cfg)
            except (ConnectionError, EOFError, OSError, ValueError) as exc:
                print(f"{exc} - neuer Versuch in {RECONNECT_DELAY:.0f}s")
                time.sleep(RECONNECT_DELAY)
    except KeyboardInterrupt:
        print("beendet.")


if __name__ == "__main__":
    main()
