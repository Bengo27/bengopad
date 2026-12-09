"""Remote Play connection that only sends controller input (video is ignored)."""
import asyncio
import os
import logging
import threading
import time
import warnings

warnings.filterwarnings("ignore", message="av not installed")

from pyremoteplay.device import RPDevice          # noqa: E402
from pyremoteplay import ddp as _ddp                # noqa: E402
from pyremoteplay.oauth import get_login_url, get_user_account  # noqa: E402
from pyremoteplay.profile import format_user_account  # noqa: E402
from pyremoteplay.stream_packets import FeedbackHeader  # noqa: E402

_LOGGER = logging.getLogger("bengo.rp")
TICK = 0.004  # 250 Hz


# Only one PS5 lookup at a time: all lookups use the same local UDP port, and
# if two run together one of them gets the other's answer (or none at all).
DDP_LOCK = threading.RLock()
_orig_search = _ddp.search


def _locked_search(*args, **kwargs):
    with DDP_LOCK:
        return _orig_search(*args, **kwargs)


_ddp.search = _locked_search   # get_status() / RPDevice use this too


def find_consoles() -> list:
    return [d for d in _ddp.search() if d.get("host-ip")]


def _status(dev, tries=3):
    for _ in range(tries):
        if dev.get_status():
            return True
        time.sleep(0.3)
    return False


def login_url() -> str:
    return get_login_url()


def add_psn_account(redirect_url: str) -> str:
    """Return PSN name after saving the account. Raises on failure."""
    data = get_user_account(redirect_url.strip())
    if not data:
        raise RuntimeError("Could not read the PSN account from that link.")
    profile = format_user_account(data)
    if profile is None:
        raise RuntimeError("Could not create a profile for that account.")
    profiles = RPDevice.get_profiles()
    profiles.update_user(profile)
    profiles.save()
    return profile.name


def link_console(host: str, user: str, pin: str):
    dev = RPDevice(host)
    if not _status(dev):
        raise RuntimeError(f"No answer from the PS5 at {host}. Is it on and on the same network?")
    if not dev.register(user, pin.replace(" ", ""), timeout=5.0):
        raise RuntimeError("Linking failed. Check the PIN (it changes every few minutes).")


def is_linked(host: str, user: str) -> bool:
    try:
        dev = RPDevice(host)
        if not _status(dev, 2):
            return None   # unknown (no answer), not "not linked"
        return user in dev.get_users()
    except Exception:  # pylint: disable=broad-except
        return False


class PacketLog:
    """Diagnostic log of everything the PS5 sends besides video/audio.

    Used to find out what changes when you get into a car (trigger effects,
    rumble, ...). File: %APPDATA%\\BengoPad\\packets.txt
    """

    NAMES = {0: "protobuf", 1: "protobuf?", 7: "RUMBLE", 9: "PAD_INFO",
             11: "TRIGGER_EFFECTS"}

    def __init__(self, path):
        self.path = path
        self.t0 = time.perf_counter()
        self.counts = {}
        self._lock = threading.Lock()
        self._f = open(path, "w", encoding="utf-8")  # pylint: disable=consider-using-with
        self._f.write("Bengo Pad packet log\n")

    def _w(self, line):
        with self._lock:
            if self._f:
                self._f.write(f"{time.perf_counter() - self.t0:9.3f}  {line}\n")
                self._f.flush()

    def packet(self, kind, dtype, channel, data):
        key = (kind, dtype)
        n = self.counts.get(key, 0) + 1
        self.counts[key] = n
        if kind == "data" and dtype in (0, 1) and bytes(data[:2]) in (b"\x08\x03", b"\x08\x01") \
                and n > 30:
            return  # heartbeats: log only the first few
        name = self.NAMES.get(dtype, "?") if kind == "data" else f"header 0x{dtype:02x}"
        self._w(f"RECV {kind:6} type={dtype:<3} {name:16} ch={channel:<3} "
                f"len={len(data):<4} {bytes(data[:40]).hex()}")

    def sent(self, button, pressed):
        self._w(f"SENT {button} {'down' if pressed else 'up'}")

    def note(self, text):
        self._w(f"---- {text}")

    def close(self):
        with self._lock:
            if self._f:
                self._f.close()
                self._f = None


def trigger_says_vehicle(data: bytes):
    """GTA VI: True = in a vehicle, False = on foot, None = can't tell.

    Trigger-effect packet: [0]=?, [1]=left type, [2]=right type, [3]=?,
    [5:15]=left params, [15:25]=right params. In a car the game sets
    resistance (type 0x21) or keeps non-zero params while driving; on foot
    everything after the type bytes is zero.
    """
    if len(data) < 25:
        return None
    left_t, right_t = data[1], data[2]
    params = bytes(data[4:25])
    if left_t == 0x21 and right_t == 0x21:
        return True
    if left_t == 0x05 and right_t == 0x05:
        return any(params)
    return None   # weapon / vibration effects: leave the mode as it is


def _clamp(point):
    return tuple(max(-1.0, min(1.0, float(v))) for v in point)


class Link:
    """Owns the Remote Play session and the thread that sends input.

    Every packet is sent from the asyncio loop thread: the packet cipher keeps a
    counter, and sending from two threads at once corrupts it, which makes the
    PS5 drop the session after a few seconds.
    """

    MAX_RETRIES = 5

    def __init__(self, mapper, on_status):
        self.mapper = mapper
        self.on_status = on_status
        self.device = None
        self.loop = None
        self.connected = False
        self.reconnecting = False
        self._stop = threading.Event()
        self._last_state_sent = 0.0
        self._ok_since = 0
        self.log_dir = None
        self.plog = None
        self.on_vehicle = None   # called with True / False from trigger effects

    def connect(self, host: str, user: str):
        self._stop.clear()
        threading.Thread(target=self._run, args=(host, user), daemon=True).start()

    def disconnect(self):
        self._stop.set()

    # ---------- session thread ----------
    def _run(self, host, user):
        retries = 0
        while not self._stop.is_set():
            err = self._session_once(host, user)
            self.connected = False
            if self._stop.is_set():
                self.reconnecting = False
                self.on_status("Disconnected")
                return
            _LOGGER.warning("session ended: %s", err)
            retries += 1
            if retries > self.MAX_RETRIES:
                self.reconnecting = False
                self.on_status(f"Disconnected: {err}")
                return
            self.reconnecting = True
            self.on_status(f"Reconnecting ({retries}/{self.MAX_RETRIES})... [{err}]")
            time.sleep(2)
            if self._ok_since and time.time() - self._ok_since > 60:
                retries = 0  # it had been stable, start counting again

    def _session_once(self, host, user) -> str:
        self._ok_since = 0
        try:
            self.device = RPDevice(host)
            self.on_status("Looking for PS5...")
            if not _status(self.device):
                return "PS5 not reachable"
            if not self.device.is_on:
                self.on_status("Waking PS5 from rest mode...")
                self.device.wakeup(user)
                if not self.device.wait_for_wakeup(timeout=60):
                    return "PS5 did not wake up"
                time.sleep(5)
            if self.loop and not self.loop.is_closed():
                self.loop.close()
            self.loop = asyncio.SelectorEventLoop()
            asyncio.set_event_loop(self.loop)
            # Lowest video settings: we never show this video, Veyra does.
            session = self.device.create_session(
                user, loop=self.loop, resolution="360p", fps="low", quality="very_low")
            if session is not None:
                if self.log_dir:
                    if self.plog:
                        self.plog.close()
                    self.plog = PacketLog(os.path.join(self.log_dir, "packets.txt"))
                session.packet_sniffer = self._on_packet
            if session is None:
                return "Account not linked to this PS5"
            self.on_status("Connecting to Remote Play...")
            if not self.loop.run_until_complete(self.device.connect()):
                return f"Remote Play failed: {self.device.session.error}"
            if not self.loop.run_until_complete(self.device.async_wait_for_session()):
                return "Remote Play timed out"
            self.connected = True
            self.reconnecting = False
            self._ok_since = time.time()
            self.on_status("CONNECTED")
            threading.Thread(target=self._sender, daemon=True).start()
            self.loop.run_until_complete(self._wait_end())
            sess = self.device.session
            err = sess.error or sess.disconnect_reason or "session closed"
            self.connected = False
            try:
                self.device.disconnect()
                self.loop.run_until_complete(asyncio.sleep(0.5))
            except Exception:  # pylint: disable=broad-except
                pass
            return err
        except Exception as exc:  # pylint: disable=broad-except
            _LOGGER.exception("session")
            return str(exc)

    def _on_packet(self, kind, dtype, channel, data):
        if self.plog:
            self.plog.packet(kind, dtype, channel, data)
        if kind == "data" and dtype == 11 and self.on_vehicle:
            state = trigger_says_vehicle(data)
            if state is not None:
                if self.plog:
                    self.plog.note(f"detected: {'IN VEHICLE' if state else 'ON FOOT'}")
                self.on_vehicle(state)

    async def _wait_end(self):
        while not self._stop.is_set() and not self.device.session.is_stopped:
            await asyncio.sleep(0.2)

    # ---------- input ----------
    def _apply(self, events, left, right):
        """Runs on the loop thread."""
        if not self.connected:
            return
        ctrl = self.device.controller
        try:
            for button, pressed in events:
                ctrl.button(button, "press" if pressed else "release")
                if self.plog:
                    self.plog.sent(button, pressed)
            ctrl.stick("left", point=left)
            ctrl.stick("right", point=right)
            before = ctrl._sequence_state  # pylint: disable=protected-access
            ctrl.update_sticks()
            now = time.perf_counter()
            if ctrl._sequence_state != before:  # pylint: disable=protected-access
                self._last_state_sent = now
            elif now - self._last_state_sent > 0.2:
                # keep-alive: resend the current state at least every 200 ms
                ctrl.session.stream.send_feedback(
                    FeedbackHeader.Type.STATE, ctrl._sequence_state,  # pylint: disable=protected-access
                    state=ctrl.stick_state)
                ctrl._sequence_state += 1  # pylint: disable=protected-access
                self._last_state_sent = now
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("apply")

    def _sender(self):
        loop = self.loop
        last = time.perf_counter()
        while self.connected and not self._stop.is_set():
            time.sleep(TICK)
            now = time.perf_counter()
            dt, last = now - last, now
            events = self.mapper.take_events()
            left = _clamp(self.mapper.left_stick())
            right = _clamp(self.mapper.right_stick(dt))
            try:
                loop.call_soon_threadsafe(self._apply, events, left, right)
            except RuntimeError:
                break
