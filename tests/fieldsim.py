"""A simulated field test: the journals of several boxes, and what happened.

A helper of tests/test_field_sim.py, not a test module (the runner imports
``test_*.py`` only). `Run` plays a field test on the simulator
(``sim.net``): a gateway (address 0) and three nodes in a diamond, two
relays one hop from it and a leaf hearing both::

    base (0) ── relay1 (1) ── leaf (3)
         └───── relay2 (2) ─────┘      10 % of the frames lost each way

each board running the real mesh routing (`mesh.routing.Routing` built as
``sily.stack`` builds it: the gateway's presence period configured, the
nodes' adopted from it) and the real test traffic (``sily.traffic``: a
`Sender` per node boot, a `Receiver` per gateway boot). A `Box` per board
journals what ``sily.app`` journals, as it does, with ``sily.journal``
into a directory per box laid out as ``make journal`` copies it
(``BASE/NAME/journal``), so that ``tools/survey.py`` and
``tools/field.py`` read them unchanged:

- the ``boot`` record (``sily.record.boot``), synced; the reset cause of
  the boot (``power`` at power-on, the script's cause after a reset); its
  ``utc`` from the RTC: the gateway's, set before the run (`RTC_ERROR_MS`
  off) and running on its crystal, kept across a reset, lost at a power
  cut until a ``clock`` line (`Box.sample`, a phone's time,
  `PHONE_ERROR_MS` off) sets it again; the nodes' RTC never set (null);
- the ``ev`` events of a poll of the state once a second
  (``sily.record.state``, ``transitions``); ``ev fail`` at each failure
  of an own message (the board's failure callback);
- a ``min`` record every `MINUTE_MS` (``sily.record.minute``, with
  ``tt``, the sender's or receiver's figures);
- on the gateway, the reports received (``sily.record.report``);
- ``stop`` at the end of the run (``make journal`` stops the application).

Clocks: a box's ``t`` is `BOOT_T` at its boot (the mesh starts with the
boot record, the MicroPython start earlier) plus the simulated time since,
fast by its ``ppm``; the true UTC of a simulated time is `UTC0` plus it.

Durability (`Disk`): lines reach the files at a sync (the journal's
``sync_s``: `NODE_SYNC_S`, `GATEWAY_SYNC_S`), at a segment's rotation and
at the stop; a reset or a power cut loses the others, as littlefs does.

The script (`SCRIPT`): the nodes up within 5 s (`NODES_UP`), the gateway
a minute later (`GATEWAY_UP`); a short reset of the gateway by its
watchdog (`RESET_AT`, back `RESET_OFF_MS` later, the nodes still
attached); a power cut of the gateway of 4 presence periods (`POWER_AT`,
`POWER_OFF_MS`: the nodes detached), its RTC lost until a phone's time
later (`ANCHOR_AT`); relay1, the leaf's parent, switched off
(`RELAY_OFF_AT`) for 10 minutes; the stop at `END_MS`.

Truth (`Truth`, a ``sim.net.Observer``): the boards' boots and downs, the
state of each after every step of its core (attached, preferred parent,
grounded, DODAG version), the gateway's version, the frames each board
sent; per box, the lines kept in its journal (`Box.kept`) with their true
time and, for a minute record, its duty cycle and the receiver's rows.

A sniffer can join the medium before `Run.play` (``Run.net.sniffer``),
its links added to ``Run.links`` (made as each box comes up): it only
listens, but its receptions take their loss draws from the medium's
generator, so that the run differs from one without it. `Sniffer` does
so, hearing every box, and writes its capture as ``make sniff`` does.
"""

import json
import os

import sily
from mesh import profile as profiles
from mesh.dodag import DodagInfo, default_info
from mesh.reports import NodeInfo
from mesh.routing import Routing
from sily import journal, record, sniff, utc
from sily.stack import firmware_version
from sily.traffic import PORT, Receiver, Sender
from sim.net import Network, Observer
from sim.prng import XorShift32
from tools import sniff as host

SEED = 1  # the leaf's parent relay1 at its switch-off, with `Sniffer` on the medium
KEY = bytes(range(16))
FINGERPRINT = "99c169d4"
UTC0 = utc.days(2026, 11, 24) * utc.DAY_MS + 19 * 3600000  # 2026-11-24 19:00:00 UTC
GATEWAY = 0
# (address, name, crystal ppm, boot number before the run): the boards of
# the field measured +44 and about +55 ppm.
BOXES = (
    (GATEWAY, "base", 30, 40),
    (1, "relay1", 44, 11),
    (2, "relay2", 55, 6),
    (3, "leaf", -20, 2),
)
# Links (both ways): (a, b, loss); the leaf's to relay2 lossier, relay1 its parent.
LINKS = ((GATEWAY, 1, 0.0), (GATEWAY, 2, 0.0), (1, 3, 0.0), (2, 3, 0.1))
PRESENCE_S = 10  # the gateway's configuration: P
MINUTE_MS = 10000  # journal.minute_s: R
POLL_MS = 1000  # the application's monitor
NODE_SYNC_S = 60
GATEWAY_SYNC_S = 300
MAX_KB = 1024
SEGMENT_KB = 64
TRAFFIC_MS = 10000  # traffic.period_s
TRAFFIC_SIZE = 20
TRAFFIC_JITTER = 25
BOOT_T = 5000  # a box's clock at its boot record
RTC_ERROR_MS = 20  # the gateway's RTC at the start, ahead of UTC
PHONE_ERROR_MS = -30  # the phone's time of the clock line, behind UTC
BATTERY_MV = 4000
HEAP = 120000
WATCHDOG_MS = 30000

# The nodes switched on one after the other, the gateway a minute later.
NODES_UP = ((1, 1100), (2, 2300), (3, 4700))
GATEWAY_UP = 60000
RESET_AT = 8 * 60000
RESET_OFF_MS = 6000  # a reset to the next boot record
POWER_AT = 16 * 60000
POWER_OFF_MS = 4 * PRESENCE_S * 1000
ANCHOR_AT = 18 * 60000
RELAY = 1
RELAY_OFF_AT = 26 * 60000
RELAY_OFF_MS = 10 * 60000
END_MS = 45 * 60000
# The sniffer (`Sniffer`): its medium port, its configuration's address, its
# crystal, its RTC at its start against UTC, its ticks then, the host's
# stamp of a line after the board's event.
SNIFFER = "sn"
SNIFFER_ADDRESS = 9
SNIFFER_PPM = 25
SNIFFER_RTC_MS = -40
SNIFFER_TICKS = 7000
TICKS_PERIOD = 1 << 30
HOST_MS = 30
RSSI, SNR = -80, 10  # of its links (``sim.net.Network.link_both``)
SCRIPT = tuple([(ms, "up", address, None) for address, ms in NODES_UP]) + (
    (GATEWAY_UP, "up", GATEWAY, None),
    (RESET_AT, "reset", GATEWAY, RESET_OFF_MS),
    (POWER_AT, "power", GATEWAY, POWER_OFF_MS),
    (ANCHOR_AT, "anchor", GATEWAY, None),
    (RELAY_OFF_AT, "power", RELAY, RELAY_OFF_MS),
)


# --- Journal on a file system that loses what was not synced ------------------------


class _File:
    """A segment being written: its bytes reach the file at a flush or close."""

    def __init__(self, disk, path):
        self.disk = disk
        self.path = path
        self.pending = []
        f = open(path, "wb")
        f.close()

    def write(self, data):
        self.pending.append(bytes(data))
        return len(data)

    def flush(self):
        if self.pending:
            f = open(self.path, "ab")
            f.write(b"".join(self.pending))
            f.close()
            self.pending = []
        self.disk.on_commit()

    def close(self):
        self.flush()


class Disk(journal.Files):
    """A box's file system (``sily.journal.Files``): lines written are kept
    at a flush (a sync, a rotation, the stop), lost at a reset or power cut
    (`lose`); on_commit() is called at each flush."""

    def __init__(self, on_commit):
        self.on_commit = on_commit
        self.open_files = []

    def open(self, path, mode):
        f = _File(self, path)
        self.open_files.append(f)
        return f

    def lose(self):
        for f in self.open_files:
            f.pending = []
        self.open_files = []


def _clear(path):
    # Remove path and what it holds (files and directories).
    try:
        names = os.listdir(path)
    except OSError:
        return
    for name in names:
        inner = path + "/" + name
        try:
            os.remove(inner)
        except OSError:
            _clear(inner)
    os.rmdir(path)


def _mkdirs(path):
    head = ""
    for part in path.split("/"):
        head = part if not head else head + "/" + part
        try:
            os.mkdir(head)
        except OSError:
            pass


# --- Boxes ----------------------------------------------------------------------------


class _Stack:
    """What ``sily.record`` reads of ``sily.stack.Stack``."""

    def __init__(self, engine, routing):
        self.engine = engine
        self.routing = routing
        self.filter = None
        self.drop = None
        self.adapter = None
        self.heap_node = HEAP


class Box:
    """The application of one board, its journal and the truth of its lines.

    ``boot``: the boot number (of the running boot; counted at each boot as
    ``sily.app.next_boot``); ``since``: the simulated time of that boot;
    ``kept``: [(b, t, kind, simulated ms, extra)] of the lines its journal
    kept, ``extra`` of a minute record (its ``dc``, the receiver's rows or
    None); ``sender`` or ``receiver``: the running boot's test traffic.
    """

    def __init__(self, run, address, name, ppm, boot):
        self.run = run
        self.net = run.net
        self.address = address
        self.name = name
        self.ppm = ppm
        self.boot = boot
        self.gateway = address == GATEWAY
        self.sync_s = GATEWAY_SYNC_S if self.gateway else NODE_SYNC_S
        self.directory = run.base + "/" + name + "/journal"
        _mkdirs(run.base + "/" + name)
        self.disk = Disk(self._commit)
        self.board = None
        self.journal = None
        self.since = 0
        self.cause = "power"
        self.state = record.DETACHED
        self.attached = False
        self.sender = None
        self.receiver = None
        self.kept = []
        self.pending = []
        # The RTC: (UTC set, simulated time then), None when not set.
        self.rtc = (UTC0 + RTC_ERROR_MS, 0) if self.gateway else None

    def clock(self):
        """The application's clock: ms since the MicroPython start."""
        e = self.net.now - self.since
        return BOOT_T + e + e * self.ppm // 1000000

    def rtc_ms(self):
        """The RTC's time (ms since the Unix epoch), None when not set."""
        if self.rtc is None:
            return None
        e = self.net.now - self.rtc[1]
        return self.rtc[0] + e + e * self.ppm // 1000000

    def cfg(self):
        return {
            "role": "gateway" if self.gateway else "node",
            "address": self.address,
            "name": self.name,
            "sf": self.net.sf,
            "tx_power": 22,
            "antenna_gain": 0,
            "fingerprint": FINGERPRINT,
            "wifi": {"ap": None},
        }

    def up(self, boot):
        """Whether boot is the running boot, its journal open."""
        return self.boot == boot and self.journal is not None and self.board.engine is not None

    def write(self, kind, fields=None, extra=None):
        t = self.clock()
        self.journal.write(t, kind, fields)
        self.pending.append((self.boot, t, kind, self.net.now, extra))

    def _commit(self):
        self.kept.extend(self.pending)
        self.pending = []

    def lose(self):
        """A reset or power cut: the lines not synced are lost."""
        self.disk.lose()
        self.pending = []
        self.journal = None

    def routing(self, engine):
        """The board's routing factory, called at each of its boots: the
        application's start (journal, routing, traffic, boot record, tasks)."""
        net = self.net
        self.boot += 1
        self.since = net.now
        self.state = record.DETACHED
        self.attached = False
        self.journal = journal.Journal(
            self.directory, self.boot, self.clock, MAX_KB, SEGMENT_KB, self.sync_s, self.disk
        )
        self.journal.open()
        info = default_info(net.sf, profiles.EU_869)
        if self.gateway:
            info = DodagInfo(
                info.flags,
                PRESENCE_S,
                6 * PRESENCE_S,
                info.imin_slots,
                info.max_increase,
                info.profile,
            )
        node = NodeInfo(bytes([0xAA, 0, 0, 0, 0, self.address]), firmware_version(), self.name)
        routing = Routing(
            engine, profiles.EU_869, info, version=None, node_info=node, extension=self._extension
        )
        self.sender = self.receiver = None
        if self.gateway:
            routing.on_report = self._report
            self.receiver = Receiver(self.clock, sf=net.sf, profile=net.profile)
            engine.bind(PORT, self.receiver.handler)
        else:
            rng = XorShift32(1000 * self.address + self.boot)
            self.sender = Sender(
                self._submit, rng, self.boot, TRAFFIC_MS, TRAFFIC_SIZE, TRAFFIC_JITTER
            )
        fields = record.boot(
            self.cfg(),
            _Stack(engine, routing),
            self.cause,
            0,
            sily.__version__,
            None,
            WATCHDOG_MS,
            self.rtc_ms(),
        )
        self.write("boot", fields)
        self.journal.sync()
        boot = self.boot
        net.at(net.now, self._poll, boot)
        net.at(net.now + MINUTE_MS, self._minute, boot)
        net.at(net.now, self._sync, boot)
        if self.sender is not None:
            net.at(net.now, self._send, boot)
        return routing

    def _extension(self):
        return record.encode_extension(BATTERY_MV, 0)

    def _report(self, port, origin, report, header):
        kind, fields = record.report(port, origin, report)
        self.write(kind, fields)

    def _submit(self, port, cls, dest, payload):
        return self.board.submit(port, cls, dest, payload)

    def failed(self, dest, port, seq, reason):
        """The board's failure callback: ``ev fail``, the sender's count."""
        if self.journal is None:
            return
        self.write("ev", record.failure(dest, port, seq, reason))
        if self.sender is not None:
            self.sender.failed(dest, port, seq, reason)

    def _poll(self, boot):
        if not self.up(boot):
            return
        board = self.board
        cur = record.state(board.engine, board.routing)
        if cur != self.state:
            events = record.transitions(self.state, cur)
            self.state = cur
            for name, fields in events:
                fields["e"] = name
                self.write("ev", fields)
        self.attached = cur[0] == 1
        self.net.scheduler.after(POLL_MS, self._poll, boot)

    def _minute(self, boot):
        if not self.up(boot):
            return
        board = self.board
        fields = {}
        for piece in record.minute(_Stack(board.engine, board.routing), self.net.now):
            fields.update(piece)
        j = self.journal
        fields["bat"] = BATTERY_MV
        fields["heap"] = HEAP
        fields["jw"], fields["js"] = j.stalls()
        fields["jq"] = 0
        fields["je"] = j.errors
        rows = None
        if self.sender is not None:
            fields["tt"] = self.sender.minute()
        else:
            tt = self.receiver.minute()
            if tt is not None:
                fields["tt"] = tt
            rows = self.receiver.rows()
        self.write("min", fields, (board.engine.dutycycle.used(self.net.now), rows))
        self.net.scheduler.after(MINUTE_MS, self._minute, boot)

    def _sync(self, boot):
        if self.up(boot):
            self.net.scheduler.after(self.journal.maybe_sync(), self._sync, boot)

    def _send(self, boot):
        if self.up(boot):
            wait = self.sender.tick(self.clock(), self.attached)
            self.net.scheduler.after(wait, self._send, boot)

    def sample(self, ms):
        """A phone's time ms (a poll of the page): the ``clock`` line, the RTC set."""
        self.write("clock", {"utc": ms})
        self.rtc = (ms, self.net.now)

    def stop(self):
        """Ctrl-C (``make journal``): the ``stop`` line, the journal closed."""
        if self.journal is not None and self.board.engine is not None:
            self.write("stop")
            self.journal.close()
            self.journal = None


# --- Truth ----------------------------------------------------------------------------


class Truth(Observer):
    """What happened, in simulated ms (`UTC0` plus it: the true UTC).

    ``boots`` {name: [ms]}, ``downs`` {name: [(ms, how, off_ms)]};
    ``states`` {name: [(ms, state)]} at each change, state (attached,
    preferred parent, grounded, DODAG version), None while down;
    ``versions`` [(ms, version)] of the gateway: the version it issued,
    None before (listening) and while down; ``sent`` {name: [(start,
    end)]} of the frames each board sent (``sim.medium.Medium.on_transmit``,
    `transmitted`).
    """

    def __init__(self):
        self.boots = {}
        self.downs = {}
        self.states = {}
        self.versions = []
        self.sent = {}
        self._boards = {}

    def transmitted(self, name, start, end):
        self.sent.setdefault(name, []).append((start, end))

    def booted(self, board):
        self._boards[id(board.node)] = board
        self.boots.setdefault(board.name, []).append(board.net.now)

    def down(self, board, how, off_ms):
        now = board.net.now
        self.downs.setdefault(board.name, []).append((now, how, off_ms))
        self._change(self.states.setdefault(board.name, []), now, None)
        if board.engine.is_root:
            self._change(self.versions, now, None)

    def stepped(self, node, event):
        board = self._boards.get(id(node))
        if board is None or board.routing is None:
            return
        now = board.net.now
        r = board.routing
        p = r.parents
        s = (bool(r.attached), p.preferred, bool(p.grounded), r.dodag.version)
        self._change(self.states.setdefault(board.name, []), now, s)
        if board.engine.is_root:
            self._change(self.versions, now, r.dodag.version if r.dodag.configured else None)

    @staticmethod
    def _change(timeline, ms, value):
        if not timeline or timeline[-1][1] != value:
            timeline.append((ms, value))


def at(timeline, ms):
    """The value of timeline [(ms, value)] at ms, None before its first."""
    found = None
    for when, value in timeline:
        if when > ms:
            break
        found = value
    return found


def first(timeline, start, test, versions=None):
    """The first ms at or after start when test(value) holds (test(value,
    version) with versions: the gateway's version then), None if never."""
    times = [start] + [w for w, _ in timeline if w > start]
    if versions is not None:
        times += [w for w, _ in versions if w > start]
    times.sort()
    for ms in times:
        value = at(timeline, ms)
        ok = test(value) if versions is None else test(value, at(versions, ms))
        if ok:
            return ms
    return None


# --- The run --------------------------------------------------------------------------


class _Failures(Observer):
    """Passes each board's failure callback to its box."""

    def __init__(self, boxes):
        self.boxes = boxes

    def failed(self, board, dest, port, seq, reason):
        self.boxes[board.name].failed(dest, port, seq, reason)


class Run:
    """The field test on the simulator, its journals under base (removed
    first); `play` runs it. ``net``, ``boxes`` {address: `Box`}, ``truth``
    (`Truth`), ``links`` [(a, b, loss)] made both ways when a box comes up
    (`LINKS`)."""

    def __init__(self, base, seed=SEED):
        _clear(base)
        _mkdirs(base)
        self.base = base
        self.links = list(LINKS)
        net = Network(seed, KEY)
        self.net = net
        self.boxes = {}
        for address, name, ppm, boot in BOXES:
            self.boxes[address] = Box(self, address, name, ppm, boot)
        self.truth = Truth()
        net.observers.append(self.truth)
        net.medium.on_transmit = self.truth.transmitted
        net.observers.append(_Failures(self.boxes))
        for ms, what, address, arg in SCRIPT:
            net.at(ms, self._event, what, address, arg)

    def _add(self, address):
        # The board on the medium (it boots), then its links to the radios
        # there (the medium links attached ports only).
        box = self.boxes[address]
        box.board = self.net.add(address, routing=box.routing)
        ports = self.net.medium.ports
        for a, b, loss in self.links:
            if address in (a, b) and a in ports and b in ports:
                self.net.link_both(a, b, loss)

    def _event(self, what, address, arg):
        box = self.boxes[address]
        if what == "up":
            self._add(address)
        elif what == "anchor":
            box.sample(UTC0 + self.net.now + PHONE_ERROR_MS)
        elif what == "reset":
            box.cause = "watchdog"
            box.lose()
            box.board.reset(arg)
        else:
            box.cause = "power"
            box.lose()
            box.rtc = None
            box.board.power_loss(arg)

    def play(self, until=END_MS):
        """Run the script up to until, then stop every box."""
        self.net.run(until)
        for address in sorted(self.boxes):
            self.boxes[address].stop()

    def directories(self):
        """The journal directories, one per box."""
        return [self.boxes[a].directory for a in sorted(self.boxes)]

    def marks(self):
        """The operator's notes [(UTC, label)]: relay1 off, then on again."""
        off = UTC0 + RELAY_OFF_AT
        return [(off, "off %d" % RELAY), (off + RELAY_OFF_MS, "on %d" % RELAY)]


class Sniffer:
    """A sniffer's radio on the medium of run (a `Run` not yet played),
    there from the start and hearing every box (``sim.net.Sniffer``:
    ``frames`` [(simulated ms at the frame's end, frame)]); `lines` the
    capture of its application run over part of it."""

    def __init__(self, run):
        self.run = run
        self.radio = run.net.sniffer(SNIFFER)
        for address in sorted(run.boxes):
            run.links.append((address, SNIFFER, 0.0))

    @staticmethod
    def ms(start, now):
        """The sniffer's ms since start at simulated time now (its ticks
        since then), fast by `SNIFFER_PPM`."""
        e = now - start
        return e + e * SNIFFER_PPM // 1000000

    def heard(self, start, stop):
        """The frames [(simulated ms at its end, frame)] received from start to stop."""
        return [(now, frame) for now, frame in self.radio.frames if start <= now <= stop]

    def lines(self, start, stop):
        """The capture file's lines (``make sniff``) of the sniffer's run
        from simulated start to stop: the ``sily.sniff`` lines of the board,
        each stamped by ``tools/sniff.py``; its RTC at start `SNIFFER_RTC_MS`
        off, its ticks then `SNIFFER_TICKS`."""
        net = self.run.net
        cfg = {"name": "spare", "address": SNIFFER_ADDRESS, "role": "node"}
        cfg.update({"fingerprint": FINGERPRINT, "sf": net.sf, "tx_power": 22})
        rtc = UTC0 + start + SNIFFER_RTC_MS
        s = sniff.settings(cfg, net.profile, SNIFFER_TICKS, rtc, TICKS_PERIOD)
        out = [host.stamp(UTC0 + start + HOST_MS, "%s %s" % (sniff.SETTINGS, json.dumps(s)))]
        for now, frame in self.heard(start, stop):
            d = self.ms(start, now)
            line = sniff.frame_line((SNIFFER_TICKS + d) % TICKS_PERIOD, rtc + d, RSSI, SNR, frame)
            out.append(host.stamp(UTC0 + now + HOST_MS, line))
        return [line + "\n" for line in out]
