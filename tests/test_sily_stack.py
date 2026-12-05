"""Assembly of a board's mesh node (sily.stack) on fake hardware.

`FakeHw` stands for ``sily.hw``: the scripted adapter of
``test_sily_radio`` with the rest of the ``board.sx1262.Sx1262`` API, the
simulator's platform fakes, an LED, an OLED display (`FakeOled`), an RTC
(`FakeRtc`) and the board's control functions. The application's tests
(``test_sily_app``) use it too.
"""

import asyncio
import unittest
from time import ticks_diff, ticks_ms, ticks_us

import framebuf
from test_sily_radio import FakeAdapter

import sily
from mesh import profile as profiles
from mesh.frame import FIRST_HOP, LINK_LOCAL, ROOT, UPWARD, Message
from mesh.link import destination, open_link
from mesh.ports import COUNTER_NOTICE, PRESENCE
from mesh.radio import CHANNEL, RX, SENSE, TX_DONE, Radio
from mesh.reports import Presence, decode_node_info, encode_presence
from sily import utc
from sily.radio import lora_config
from sily.stack import Stack, firmware_version
from sim.platform import FakePlatform
from sim.prng import XorShift32

KEY = bytes(range(16))
MAC = b"\x02\x00\x00\xab\xcd\xef"
TX_MS = 40  # duration reported for every transmission
PORT = 20


class Modem:
    def __init__(self):
        self.standbys = 0

    def standby(self):
        self.standbys += 1


class Adapter(FakeAdapter):
    """Scripted adapter: transmissions end TX_MS later, run may raise.

    fail: (after_ms, exception) raised by `run` once after_ms have passed.
    ``_irq_us`` (the last DIO1 IRQ: the caller sets it before reporting a
    frame) and ``_tx_us`` (SetTx: each transmission) as on the board.
    """

    def __init__(self, lora_cfg, fail=None):
        super().__init__()
        self.lora_cfg = lora_cfg
        self.modem = Modem()
        self.started = 0
        self.fail = fail
        self._pending = []
        self._irq_us = 0
        self._tx_us = 0

    def start(self):
        self.started += 1

    def stats(self):
        return {"rx": 0, "crc": 0, "hdr_err": 0, "tx": 0, "noise": -110.5}

    def transmit(self, frame):
        self._tx_us = ticks_us()
        super().transmit(bytes(frame))
        self._pending.append(ticks_ms())

    async def run(self):
        t0 = ticks_ms()
        while True:
            await asyncio.sleep_ms(2)
            now = ticks_ms()
            while self._pending and ticks_diff(now, self._pending[0]) >= TX_MS:
                self._pending.pop(0)
                self.on_transmitted(TX_MS)
            if self.fail is not None and ticks_diff(now, t0) >= self.fail[0]:
                raise self.fail[1]


class Led:
    def __init__(self):
        self.values = []

    def value(self, v):
        self.values.append(v)


class FakeOled(framebuf.FrameBuffer):
    """The ``ssd1306`` driver's surface over a frame buffer, its controller
    simulated: commands recorded, the column and page windows of the data
    writes (horizontal addressing) applied to `ram`, the controller's
    memory.

    fail: raised by every ``write_data`` while set (an I2C error).
    """

    def __init__(self, width=128, height=64):
        self.width = width
        self.height = height
        self.buffer = bytearray(width * height // 8)
        super().__init__(self.buffer, width, height, framebuf.MONO_VLSB)
        self.ram = bytearray(128 * height // 8)
        self.cmds = []
        self.writes = []  # (first page, last page, bytes) of each write_data
        self.windows = {0x21: (0, 127), 0x22: (0, height // 8 - 1)}
        self.powered = True
        self.fail = None
        self._args = None  # (command, arguments so far) of a window command

    def write_cmd(self, cmd):
        self.cmds.append(cmd)
        if self._args is not None:
            self._args[1].append(cmd)
            if len(self._args[1]) == 2:
                self.windows[self._args[0]] = tuple(self._args[1])
                self._args = None
        elif cmd in (0x21, 0x22):
            self._args = (cmd, [])

    def write_data(self, buf):
        if self.fail is not None:
            raise self.fail
        data = bytes(buf)
        c0, c1 = self.windows[0x21]
        p0, p1 = self.windows[0x22]
        self.writes.append((p0, p1, data))
        col, page = c0, p0
        for b in data:
            self.ram[page * 128 + col] = b
            col += 1
            if col > c1:
                col = c0
                page = p0 if page == p1 else page + 1

    def poweroff(self):
        self.cmds.append(0xAE)
        self.powered = False


class FakeAp:
    """An access point of `FakeHw.access_point`: on until `off`; stations joined
    (stations_error: raised by `stations`)."""

    def __init__(self, ssid, password, address):
        self.ssid = ssid
        self.password = password
        self.addr = address
        self.joined = 0
        self.stations_error = None
        self.on = True
        self.offs = 0  # calls of off

    def address(self):
        return self.addr

    def stations(self):
        if self.stations_error is not None:
            raise self.stations_error
        return self.joined

    def off(self):
        self.on = False
        self.offs += 1


class FakeWatchdog:
    """The watchdog of `FakeHw.arm_watchdog`: the ticks_ms of each feed."""

    def __init__(self):
        self.feeds = []

    def feed(self):
        self.feeds.append(ticks_ms())


def _leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def _month_days(year, month):
    if month == 2:
        return 29 if _leap(year) else 28
    return 30 if month in (4, 6, 9, 11) else 31


class FakeRtc:
    """``machine.RTC`` of a MicroPython port whose epoch is the 1 January of
    epoch (2000: the ESP32 port's; 1970: the unix port's).

    As the ESP32 port does (``machine_rtc.c``): ``datetime(tuple)`` turns
    the calendar into seconds since the epoch (weekday ignored) and keeps
    them with the microseconds (``settimeofday``), ``datetime()`` turns them
    back, weekday 0 on Monday. Its own calendar (days counted year by year,
    month by month), independent of ``sily.utc``'s. It runs on real time
    (``ticks_ms``) from 0 (the epoch), as an RTC never set.
    """

    def __init__(self, epoch=2000):
        self.epoch = epoch
        self.us = 0  # since the epoch, at ticks
        self.ticks = ticks_ms()
        self.sets = 0

    def time(self):
        """Return the seconds since the epoch (``time.time`` on that port)."""
        return self._us() // 1000000

    def _us(self):
        return self.us + ticks_diff(ticks_ms(), self.ticks) * 1000

    def datetime(self, dt=None):
        if dt is not None:
            n = 0
            for year in range(self.epoch, dt[0]):
                n += 366 if _leap(year) else 365
            for month in range(1, dt[1]):
                n += _month_days(dt[0], month)
            n += dt[2] - 1
            s = n * 86400 + dt[4] * 3600 + dt[5] * 60 + dt[6]
            self.us = s * 1000000 + dt[7]
            self.ticks = ticks_ms()
            self.sets += 1
            return None
        us = self._us()
        s = us // 1000000
        n = s // 86400
        weekday = (n + (5 if self.epoch == 2000 else 3)) % 7  # Saturday, Thursday
        year = self.epoch
        while n >= (366 if _leap(year) else 365):
            n -= 366 if _leap(year) else 365
            year += 1
        month = 1
        while n >= _month_days(year, month):
            n -= _month_days(year, month)
            month += 1
        s %= 86400
        return (year, month, n + 1, weekday, s // 3600, s // 60 % 60, s % 60, us % 1000000)


class FakeHw:
    """The ``sily.hw`` bundle on fakes; records what the application does.

    fail: as `Adapter`; adapter_error: raised by `adapter` (a silent radio);
    interrupt_sleep: `sleep_ms` raises KeyboardInterrupt (Ctrl-C);
    battery: the reading of `battery_mv` (mV); oled: what `display`
    returns (None: no device); display_error: raised by `display`;
    ap_error: raised by `access_point`; ap_address: the address of the
    access points it makes (`FakeAp`, kept in aps); cause: what
    `reset_cause` returns (None: ``power`` or ``hard``, after power_on).
    The watchdog (`FakeWatchdog`, wdt): the timeouts armed, whether its
    timer feeds it (idle), the sleeps taken while nothing fed it (unfed).
    The RTC (`FakeRtc`, rtc, of a port whose epoch is epoch): read and set
    as ``sily.hw`` does; kept across `reset`.
    """

    def __init__(self, power_on=False, fail=None, adapter_error=None, seed=1, epoch=2000):
        self.platform = FakePlatform(XorShift32(seed))
        self.on = power_on
        self.fail = fail
        self.adapter_error = adapter_error
        self.interrupt_sleep = False
        self.adapters = []
        self.led_pin = Led()
        self.resets = 0
        self.sleeps = []
        self.kbd = []
        self.blinks = []
        self.battery = 3900
        self.oled = FakeOled()
        self.display_error = None
        self.displays = 0  # calls of display
        self.ap_error = None
        self.ap_address = "192.168.4.1"
        self.aps = []
        self.cause = None
        self.wdt = FakeWatchdog()
        self.armed = []  # timeout_ms of each arm_watchdog
        self.idle = False
        self.unfed = []  # ms of the sleeps while armed, its timer's feed off
        self.rtc = FakeRtc(epoch)

    def adapter(self, lora_cfg):
        if self.adapter_error is not None:
            raise self.adapter_error
        a = Adapter(lora_cfg, self.fail)
        self.adapters.append(a)
        return a

    def storage(self, namespace="mesh"):
        if namespace == "mesh":
            return self.platform.storage
        return self.platform.flash.namespace(namespace)

    def retained(self):
        return self.platform.retained

    def random(self):
        return self.platform.random

    def mac(self):
        return MAC

    def led(self):
        return self.led_pin

    def display(self):
        self.displays += 1
        if self.display_error is not None:
            raise self.display_error
        return self.oled

    def access_point(self, ssid, password):
        if self.ap_error is not None:
            raise self.ap_error
        ap = FakeAp(ssid, password, self.ap_address)
        self.aps.append(ap)
        return ap

    def power_on(self):
        return self.on

    def reset_cause(self):
        if self.cause is not None:
            return self.cause
        return "power" if self.on else "hard"

    def battery_mv(self):
        return self.battery

    def utc_ms(self):
        return utc.read(self.rtc)

    def set_utc(self, ms):
        utc.write(self.rtc, ms)

    def reset(self):
        self.resets += 1
        self.platform.reset()

    def sleep_ms(self, ms):
        self.sleeps.append(ms)
        if self.armed and not self.idle:
            self.unfed.append(ms)
        if self.interrupt_sleep:
            raise KeyboardInterrupt

    def kbd_intr(self, char):
        self.kbd.append(char)

    def blink(self, period_ms):
        self.blinks.append(period_ms)

    def arm_watchdog(self, timeout_ms):
        self.armed.append(timeout_ms)
        self.idle = False
        return self.wdt

    def idle_watchdog(self):
        self.idle = True


class Recorder(Radio):
    """Radio wrapper recording the kinds of the events it passes on."""

    def __init__(self, radio):
        self.radio = radio
        self.kinds = []
        radio.sink = self._on_event

    def transmit(self, frame):
        self.radio.transmit(frame)

    def sense(self):
        self.radio.sense()

    def _on_event(self, event):
        self.kinds.append(event[0])
        self.sink(event)


def _peer(source, key):
    """Return another board's engine (static routes), started."""
    platform = FakePlatform(XorShift32(7))
    peer = open_link(
        source,
        key,
        platform.storage,
        platform.retained,
        platform.random,
        profiles.get(profiles.EU_869),
        7,
        destination,
    )
    peer.step(0, None)
    return peer


def _first_frame(peer):
    """Return the next frame peer sends (the channel found free)."""
    actions = list(peer.step(0, None))
    while actions[0][0] == SENSE:
        actions = list(peer.step(0, (CHANNEL, False)))
    frame = actions[0][1]
    peer.step(100, (TX_DONE, 100))
    return bytes(frame)


def peer_frame(source, dest, payload, key=KEY, port=PORT, cls=0):
    """Return a frame sealed by another board's engine: payload on port to dest."""
    peer = _peer(source, key)
    peer.submit(port, cls, dest, payload)
    return _first_frame(peer)


def notice_frame(source, dest, x, echo, key=KEY):
    """Return a frame of source carrying a counter-behind notice to dest
    (``mesh.link``): the baseline x, then the echoed counter."""
    peer = _peer(source, key)
    payload = x.to_bytes(3, "little") + echo.to_bytes(3, "little")
    peer.send(Message(LINK_LOCAL, 0, COUNTER_NOTICE, payload), dest)
    return _first_frame(peer)


def probe_frame(source, key=KEY):
    """Return a frame of source that the root answers at once (reply window,
    MESH_DESIGN §8): an upward message of another node, so that source
    relays, and its own presence (its link's probe)."""
    peer = _peer(source, key)
    peer.send(Message(UPWARD, 0, PORT, b"..", origin=source + 1), ROOT)
    own = encode_presence(Presence(0, b"\0\0", None, (), 0))
    peer.send(Message(FIRST_HOP, 0, PRESENCE, own), ROOT)
    return _first_frame(peer)


def run_for(stack, ms, during=None):
    """Run the stack's runner (and adapter) for ms; during(stack) once started."""

    async def main():
        tasks = [asyncio.create_task(stack.runner.run()), asyncio.create_task(stack.adapter.run())]
        await asyncio.sleep_ms(0)
        if during is not None:
            during(stack)
        await asyncio.sleep_ms(ms)
        stack.runner.stop()
        await tasks[0]
        tasks[1].cancel()

    asyncio.new_event_loop()
    asyncio.run(main())
    asyncio.new_event_loop()


class Inbox:
    def __init__(self):
        self.messages = []

    def __call__(self, origin, msg, header):
        self.messages.append((origin, bytes(msg.payload)))


class Assembly(unittest.TestCase):
    def test_radio_and_node_from_the_settings(self):
        hw = FakeHw()
        s = Stack(hw, 3, KEY, 9, name="box3", power=14)
        eu = profiles.get(profiles.EU_869)
        self.assertEqual(len(hw.adapters), 1)
        self.assertEqual(s.adapter.lora_cfg, lora_config(eu, 9, 14))
        self.assertEqual(s.adapter.started, 1)
        self.assertEqual((s.engine.address, s.engine.sf), (3, 9))
        self.assertFalse(s.engine.is_root)
        info = decode_node_info(s.routing.reporter.node_info)
        self.assertEqual((info.mac, info.name, info.firmware), (MAC, "box3", firmware_version()))
        self.assertTrue(s.heap_radio > 0 and s.heap_node > 0)

    def test_root_presence_period(self):
        s = Stack(FakeHw(), 0, KEY, 7, presence_s=10)
        self.assertTrue(s.engine.is_root)
        info = s.routing.dodag.info
        self.assertEqual((info.presence_s, info.topology_s), (10, 60))

    def test_profile_period_without_override(self):
        default = Stack(FakeHw(), 0, KEY, 7).routing.dodag.info.presence_s
        self.assertNotEqual(default, 10)

    def test_settings_outside_the_profile_refused_before_the_radio(self):
        hw = FakeHw()
        with self.assertRaises(ValueError):
            Stack(hw, 3, KEY, 7, power=22, gain=8)
        with self.assertRaises(ValueError):
            Stack(hw, 3, KEY, 13)
        self.assertEqual(hw.adapters, [])

    def test_static_routes(self):
        s = Stack(FakeHw(), 3, KEY, 7, routing=False)
        self.assertIsNone(s.routing)
        self.assertIs(s.engine.next_hop, destination)

    def test_firmware_version_from_the_package(self):
        major, minor = (int(v) for v in sily.__version__.split(".")[:2])
        self.assertEqual(firmware_version(), major << 8 | minor)

    def test_close_stops_the_radio(self):
        s = Stack(FakeHw(), 3, KEY, 7)
        s.close()
        self.assertEqual(s.adapter.modem.standbys, 1)


class Reception(unittest.TestCase):
    def _received(self, allow=None, wrap=None, drop=None):
        s = Stack(FakeHw(), 3, KEY, 7, routing=False, allow=allow, wrap=wrap, drop=drop)
        inbox = Inbox()
        s.engine.bind(PORT, inbox)
        frame = peer_frame(1, 3, b"punch")
        run_for(s, 30, lambda s: s.adapter.on_receive(frame, -70, 6.5))
        return s, inbox

    def test_peer_frame_reaches_the_engine(self):
        s, inbox = self._received()
        self.assertEqual(inbox.messages, [(1, b"punch")])
        self.assertEqual(s.engine.counters.rx_frames, 1)
        self.assertIsNotNone(s.engine.neighbours.get(1))  # the neighbour table heard it

    def test_neighbour_filter(self):
        s, inbox = self._received(allow=(2,))
        self.assertEqual(inbox.messages, [])
        self.assertEqual(s.filter.filtered, 1)
        self.assertEqual(s.engine.counters.rx_frames, 0)
        self.assertIsNone(s.engine.neighbours.get(1))

    def test_wrapper_between_filter_and_runner(self):
        made = []

        def wrap(stack, radio):
            made.append(Recorder(radio))
            return made[0]

        s, inbox = self._received(wrap=wrap)
        self.assertIs(s.runner.radio, made[0])
        self.assertEqual(made[0].kinds, [RX])
        self.assertEqual(inbox.messages, [(1, b"punch")])

    def test_no_drop_wrapper_without_rates(self):
        for drop in (None, {}):
            s, inbox = self._received(drop=drop)
            self.assertIsNone(s.drop)
            self.assertIs(s.runner.radio, s.filter)
            self.assertEqual(inbox.messages, [(1, b"punch")])

    def test_drop_between_filter_and_wrapper(self):
        made = []

        def wrap(stack, radio):
            made.append(Recorder(radio))
            return made[0]

        s, inbox = self._received(wrap=wrap, drop={1: 100, 4: 100})
        self.assertIs(s.drop.radio, s.filter)
        self.assertIs(made[0].radio, s.drop)
        self.assertIs(s.runner.radio, made[0])
        self.assertEqual(made[0].kinds, [])  # the frame of 1 dropped before it
        self.assertEqual(s.drop.dropped, {1: 1, 4: 0})
        self.assertEqual(inbox.messages, [])
        self.assertEqual(s.engine.counters.rx_frames, 0)
        self.assertIsNone(s.engine.neighbours.get(1))

    def test_other_sources_pass_the_drop(self):
        s, inbox = self._received(drop={2: 100})
        self.assertEqual(inbox.messages, [(1, b"punch")])
        self.assertEqual(s.drop.dropped, {2: 0})

    def test_filter_before_the_drop(self):
        # A source outside allow: filtered, never counted as dropped.
        s, inbox = self._received(allow=(2,), drop={1: 100})
        self.assertEqual(s.filter.filtered, 1)
        self.assertEqual(s.drop.dropped, {1: 0})
        self.assertEqual(inbox.messages, [])
