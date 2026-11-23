#!/usr/bin/env python3
"""Configuration of the boxes from the host (CPython 3, mpremote).

    tools/box.py config NETWORK BOX --port PORT [--mpremote PATH] [--ntp SERVERS]
    tools/box.py journal OUT --port PORT [--mpremote PATH] [--ntp SERVERS]
    tools/box.py check [--network NETWORK] BOX...

Two kinds of JSON files, kept outside the repository (they hold the
network password, and a box may hold WiFi passwords); the templates
``tools/network.example.json`` and ``tools/box.example.json`` show them
(their placeholder passwords, the network's and the access point's, are
refused by ``config`` and ``check``):

- the network file: what every box of the network shares (``password``,
  ``network`` name, ``iterations`` of the key derivation, ``profile``,
  ``sf``, ``presence_s``, ``traffic`` the test traffic);
- one file per box: the rest (``role``, ``address``, ``name``, power,
  LED, display, WiFi, journal; ``sily.config``).

``config`` merges the two (``sily.config.board_config``: every error
reported, a box overriding a network field refused), derives the frame key
and fingerprint, then writes the result to the board's ``/config.json``
with mpremote (its Ctrl-C stops a running application; ``resume``: no
soft reset, the stopped application stays in memory), clears the start
guard, takes the laptop's anchor (below), sets the board's RTC to the
host's UTC, writes the ``host`` line into the stopped boot's journal and
resets the board, which starts the application: its ``boot`` record
carries the RTC's time (``utc``), the journal's anchor until a power cut.
``make configure PORT=... NETWORK=... BOX=...`` runs it. The ``host``
line lands in the boot of the old configuration (another address,
perhaps); a board in safe mode or a fresh one has no application
running: no line, the RTC set all the same.

Setting the RTC (`configure`): the board prints `READINGS` readings of
its RTC (``sily.hw.utc_ms``, ms since the Unix epoch through the
calendar tuple, ``sily.utc``; not ``mpremote rtc --set``, which writes
local time), `READING_GAP_MS` apart; the host stamps each line on
arrival with its own clock (``time.time_ns``, UTC). The smallest host
minus board difference is how far the RTC is behind the host's clock,
plus the shortest transfer of a line (the print, USB, mpremote's poll of
the port every 10 ms, the pipe; the gap spreads the readings over the
poll's phases). A second
call adds it to the RTC on the board (``hw.set_utc(hw.utc_ms() +
delta)``: relative, so that the delay of the call itself does not
count) and reads the RTC again the same way as a check; a third writes
the ``host`` line and resets the board. The RTC ends ahead of the host's
clock by that shortest transfer (1 to 3 ms expected: the readings spread
over the poll's phases, 1.25 ms apart), less up to the millisecond
truncated from the reading it adds to; the check's lowest difference
beyond `RTC_TOLERANCE_MS` fails the command. The host's clock is as good
as its own time service.

The laptop's anchor (`anchor_code`, `host_line`): each reading also
carries the journal's clock (``t`` of the stopped application,
``app.current.clock``), its boot and journal segment; the reading with
the lowest host minus ``t`` is kept, the host's time at that ``t``
lying in [utc - transfer, utc]. Before the readings the board prints the
boot's last ``host`` line, if any. The host appends one line to that
segment (`append_code`: mode "ab", the boot and segment checked), in the
journal's own format (``sily.journal``)::

    {"b": boot, "t": t, "k": "host", "utc": host ms at t, "rtc": RTC ms
     at t, "n": readings kept, "spread": their host minus t, max - min
     (ms), "set": ms added to the RTC after the readings (null: not set),
     "check": lowest host minus RTC after the set (null: none), "ntp":
     the host's clock minus NTP (ms; null: no answer), "ntp_rtt": the
     round trip of that sample (ms; null likewise)}

The host's clock against NTP (``ntp``, ``ntp_rtt``; ``tools/sntp.py``):
the laptop is the single time reference of an outing, often offline; its
own error against UTC is known only when it is online. The command
starts a measurement in a daemon thread at its start (`ntp_sampler`:
``--ntp SERVERS``, comma-separated, the pool's by default, ``off`` for
none; ``sntp.measure``: the lowest-delay sample of a few SNTP queries to
each server, about a second online) while mpremote runs, and takes its
result once the line's other fields are known (after the RTC's set),
waiting at most `NTP_WAIT_S` more: offline (no name resolved, no route,
no reply), both fields null, the command at most `NTP_WAIT_S` slower,
and never failing for it. The sample lies between the command's start
and that wait's end; the anchor, within the command's first mpremote
call: their gap is at most the time of the first two mpremote calls plus
`NTP_WAIT_S`, seconds (typically the sample is taken before the
readings, within 2 s of them). The host's clock moves by at most about
7 ms a minute while its time service corrects it (0.12 ms per second of
gap): a gap of 5 to 10 s costs about a millisecond at most.

No line (the refusal printed, the rest of the command goes on): fewer
than `MIN_READINGS` readings with ``t`` (the application not running:
safe mode, a skipped boot, no journal), or a rate of ``t`` against the
host's clock beyond `RATE_PPM` (plus `RATE_SLACK_MS`) since the boot's
previous ``host`` line (the laptop's clock stepped between them).

``journal`` (``make journal PORT=... OUT=...``): the end anchor, then
the journal copied into ``OUT/journal`` and the board reset (the
application starts again, in a new boot). Its Ctrl-C stops the
application (a ``stop`` line, the journal synced and closed); readings
as above; when the ``host`` line passes its checks, the RTC is set to
the host's UTC and checked (the next boot starts on the laptop's time)
and the line, with ``set`` and ``check``, appended; otherwise neither
(every set of the RTC is in the journal). Then ``fs cp -r :journal OUT``
and the reset, whatever happened before. Exit status: the copy's.

``check`` reads a set of box files (a whole network): each must merge with
the network file or, without one, with `STAND_IN` in its place (a box's
own fields checked all the same: unknown keys, a missing role or address,
a network field set by a box); the addresses and the access points' SSIDs
must be unique and exactly one box must be the gateway. Exit status 1
with one line per problem, ``FILE: field: problem``.
"""

import json
import sys


def _parent(path):
    head = path.rsplit("/", 1)
    return head[0] if len(head) == 2 and head[0] else "."


_ROOT = _parent(_parent(__file__))
sys.path.insert(0, _ROOT + "/src")
sys.path.insert(0, _ROOT)
from sily import config, journal, utc  # noqa: E402
from tools import sntp  # noqa: E402

# The template's password: a network file must replace it.
EXAMPLE_PASSWORD = "replace with the network passphrase"
# The box template's access point password: a box file must replace it.
EXAMPLE_AP_PASSWORD = "replace with the access point password"

# The network's fields when ``check`` has no network file: a box's own
# fields checked against them, no key derived.
STAND_IN = {"password": "stand-in", "sf": 7}


class _StandInKeys:
    frame_key = bytes(16)
    fingerprint = bytes(4)


def _stand_in_derive(password, name, iterations):
    return _StandInKeys


USAGE = (
    "usage: box.py config NETWORK BOX --port PORT [--mpremote PATH] [--ntp SERVERS]\n"
    "       box.py journal OUT --port PORT [--mpremote PATH] [--ntp SERVERS]\n"
    "       box.py check [--network NETWORK] BOX..."
)


def load_json(path):
    """Return (object, errors) of the JSON file path."""
    try:
        with open(path) as f:
            text = f.read()
    except OSError as e:
        return None, ["%s: cannot read (%s)" % (path, e)]
    try:
        return json.loads(text), []
    except ValueError as e:
        return None, ["%s: not valid JSON (%s)" % (path, e)]


def _template(network, network_path):
    if type(network) is dict and network.get("password") == EXAMPLE_PASSWORD:
        return ["%s: password: still the template's" % network_path]
    return []


def _ap_template(box):
    """Return the problem of a decoded box file whose access point password
    is still the template's (unlocated), or none."""
    wifi = box.get("wifi") if type(box) is dict else None
    ap = wifi.get("ap") if type(wifi) is dict else None
    if type(ap) is dict and ap.get("password") == EXAMPLE_AP_PASSWORD:
        return ["wifi.ap.password: still the template's"]
    return []


def _located(errors, network_path, box_path):
    """Prefix each error of a merge with the file it is about (network_path
    None: no network file, every error is the box's)."""
    out = []
    for e in errors:
        if network_path is not None and e.startswith(network_path + ": "):
            out.append(e)
        elif e.startswith("network file: "):
            out.append(network_path + e[len("network file") :])
        else:
            out.append("%s: %s" % (box_path, e))
    return out


def merge(network, box, network_path="network", derive=None):
    """Return (board configuration, errors) of decoded network and box files."""
    errors = _template(network, network_path) + _ap_template(box)
    if errors:
        return None, errors
    return config.board_config(network, box, derive)


def check_boxes(boxes, network=None, network_path="network"):
    """Return the problems of a network's boxes, [(path, decoded box file)].

    Unique addresses and SSIDs, exactly one gateway, no template password;
    each box merged with network (decoded; one key derivation for all), or
    with `STAND_IN` when None.
    """
    errors = []
    addresses = {}
    gateways = []
    for path, box in boxes:
        if type(box) is not dict:
            errors.append("%s: a JSON object expected" % path)
            continue
        errors.extend("%s: %s" % (path, e) for e in _ap_template(box))
        address = box.get("address")
        if type(address) is int:
            addresses.setdefault(address, []).append(path)
        if box.get("role") == config.GATEWAY:
            gateways.append(path)
    for address in sorted(addresses):
        paths = addresses[address]
        if len(paths) > 1:
            errors.append("address %d: in %s" % (address, ", ".join(paths)))
    if len(gateways) != 1:
        errors.append(
            "gateway: %d boxes (%s), exactly one expected"
            % (len(gateways), ", ".join(gateways) if gateways else "none")
        )
    if network is None:
        network, network_path = STAND_IN, None
        derive = _stand_in_derive
    else:
        template = _template(network, network_path)
        if template:
            return errors + template
        cache = {}

        def derive(password, name, iterations):
            k = (password, name, iterations)
            if k not in cache:
                from mesh import kdf

                cache[k] = kdf.derive(password, name, iterations)
            return cache[k]

    ssids = {}
    for path, box in boxes:
        if type(box) is not dict:
            continue
        cfg, problems = config.board_config(network, box, derive)
        for e in _located(problems, network_path, path):
            if e not in errors:  # a network file's problem, once
                errors.append(e)
        ap = None if cfg is None else cfg["wifi"]["ap"]
        if ap is not None:
            ssids.setdefault(config.ap_ssid(ap["prefix"], cfg["name"]), []).append(path)
    for ssid in sorted(ssids):
        paths = ssids[ssid]
        if len(paths) > 1:
            errors.append("SSID %s: in %s" % (ssid, ", ".join(paths)))
    return errors


# RTC readings per exchange, their gap (ms: not a multiple of mpremote's
# 10 ms poll of the port), and the bound of the check after setting (ms).
READINGS = 8
READING_GAP_MS = 37
RTC_TOLERANCE_MS = 10
READING = "RTC "  # prefix of a reading's line
# The laptop's anchor (``host`` line): the fewest readings with the
# journal's clock, the largest rate of that clock against the host's since
# the boot's previous ``host`` line (ppm; the boards' crystals measured
# within tens of ppm) and a slack for the two anchors' transfers (ms).
MIN_READINGS = 4
RATE_PPM = 200
RATE_SLACK_MS = 10
HOST = "host"  # kind of the line
HOST_MARK = b'"k":"host"'  # in a host line as `host_text` writes it
PREVIOUS = "HOST previous "  # prefix of the board's line with the boot's last host line
WRITTEN = "HOST written"  # the board's line once the host line is appended
SET_CODE = "from sily import hw; hw.set_utc(hw.utc_ms() + (%d))"
# The longest wait for the NTP sample once the host line needs it (s).
NTP_WAIT_S = 2
NTP_OFF = "off"  # the ``--ntp`` value of no measurement


def read_code(n=READINGS, gap_ms=READING_GAP_MS):
    """Return the board's code printing n RTC readings (``RTC <ms>``) gap_ms apart."""
    return (
        "from sily import hw\nimport time\nfor i in range(%d):\n"
        " print(%r, hw.utc_ms())\n time.sleep_ms(%d)" % (n, READING.strip(), gap_ms)
    )


def anchor_code(n=READINGS, gap_ms=READING_GAP_MS):
    """Return the board's code of the anchor readings: the application
    stopped (``app.close``, idempotent: mpremote's Ctrl-C has stopped it),
    the boot's last ``host`` line printed (`PREVIOUS`, when its segment has
    one), then n readings gap_ms apart, ``RTC <ms> <boot> <segment> <t>``
    (the RTC, then the journal's clock), or ``RTC <ms>`` without the
    application's journal (a ``HOST`` line says why)."""
    return (
        "from sily import hw\n"
        "import time\n"
        "k = None\n"
        "try:\n"
        " from sily import app, journal\n"
        " a = app.current\n"
        " app.close()\n"
        " j = None if a is None else a.journal\n"
        " if j is None or j.number is None:\n"
        "  print('HOST no journal clock: the application is not running')\n"
        " else:\n"
        "  c = a.clock\n"
        "  k = '%%d %%d' %% (a.boot, j.number)\n"
        "  p = None\n"
        "  r = b''\n"
        "  f = open(j.directory + '/' + journal.segment_name(j.number), 'rb')\n"
        "  try:\n"
        "   while True:\n"
        "    s = f.read(1024)\n"
        "    if not s:\n"
        "     break\n"
        "    q = (r + s).split(b'\\n')\n"
        "    r = q.pop()\n"
        "    for s in q:\n"
        "     if %r in s:\n"
        "      p = s\n"
        "  finally:\n"
        "   f.close()\n"
        "  if p:\n"
        "   print(%r + p.decode().strip())\n"
        "except Exception as e:\n"
        " print('HOST error:', repr(e))\n"
        "for i in range(%d):\n"
        " if k is None:\n"
        "  print(%r, hw.utc_ms())\n"
        " else:\n"
        "  print(%r, hw.utc_ms(), k, c.now())\n"
        " time.sleep_ms(%d)"
    ) % (HOST_MARK, PREVIOUS, n, READING.strip(), READING.strip(), gap_ms)


def append_code(boot, segment, text):
    """Return the board's code appending text (`host_text`) to the journal
    segment segment (mode "ab") if the stopped application is that of boot
    boot with its journal at that segment; it prints `WRITTEN`, else why
    not, and never raises."""
    return (
        "try:\n"
        " from sily import app, journal\n"
        " a = app.current\n"
        " app.close()\n"
        " j = None if a is None else a.journal\n"
        " if j is None or a.boot != %d or j.number != %d:\n"
        "  print('HOST not written: the boot or its journal segment changed')\n"
        " else:\n"
        "  f = open(j.directory + '/' + journal.segment_name(j.number), 'ab')\n"
        "  try:\n"
        "   f.write(%r)\n"
        "  finally:\n"
        "   f.close()\n"
        "  print(%r)\n"
        "except Exception as e:\n"
        " print('HOST not written:', repr(e))"
    ) % (boot, segment, text.encode(), WRITTEN)


def anchor_commands(mpremote, port):
    """Return the mpremote command of the anchor readings (`anchor_code`;
    ``resume``: no soft reset, the stopped application kept)."""
    return [mpremote, "connect", port, "resume", "exec", anchor_code()]


def push_commands(mpremote, port, local):
    """Return the mpremote command writing local as the board's /config.json.

    Then the start guard cleared and the anchor readings (`anchor_code`).
    """
    return [
        mpremote,
        "connect",
        port,
        "resume",
        "fs",
        "cp",
        local,
        ":config.json",
        "+",
        "exec",
        "from sily import hw; hw.clear_guard()",
        "+",
        "exec",
        anchor_code(),
    ]


def clock_commands(mpremote, port, delta_ms):
    """Return the mpremote command adding delta_ms to the board's RTC, then
    reading it again (`read_code`)."""
    return [
        mpremote,
        "connect",
        port,
        "resume",
        "exec",
        SET_CODE % delta_ms,
        "+",
        "exec",
        read_code(),
    ]


def append_commands(mpremote, port, append):
    """Return the mpremote command running append (`append_code`)."""
    return [mpremote, "connect", port, "resume", "exec", append]


def reset_commands(mpremote, port, append=None):
    """Return the mpremote command running append (`append_code`; None:
    none), then resetting the board (the application starts)."""
    cmd = [mpremote, "connect", port, "resume"]
    if append is not None:
        cmd += ["exec", append, "+"]
    return cmd + ["reset"]


def copy_commands(mpremote, port, out):
    """Return the mpremote command copying the board's journal into
    out/journal, then resetting the board (the application starts)."""
    return [mpremote, "connect", port, "resume", "fs", "cp", "-r", ":journal", out, "+", "reset"]


def reading(line):
    """Return (RTC ms, boot, segment, t) of a reading's line (`read_code`,
    `anchor_code`: the last three None without the journal's clock), None
    for another line."""
    if not line.startswith(READING):
        return None
    try:
        fields = [int(x) for x in line[len(READING) :].split()]
    except ValueError:
        return None
    if len(fields) == 1:
        return fields[0], None, None, None
    if len(fields) == 4:
        return tuple(fields)
    return None


def rtc_pairs(pairs):
    """Return [(host ms, RTC ms)] of readings [(host ms, `reading`)]."""
    return [(host, r[0]) for host, r in pairs]


def lowest(pairs):
    """Return the smallest host minus board ms of [(host ms, board ms)], None without one."""
    if not pairs:
        return None
    return min([host - board for host, board in pairs])


def previous(lines):
    """Return the boot's last ``host`` line among the board's lines
    (`PREVIOUS`, decoded), None without one."""
    found = None
    for line in lines:
        if not line.startswith(PREVIOUS):
            continue
        try:
            obj = json.loads(line[len(PREVIOUS) :])
        except ValueError:
            continue
        if type(obj) is dict:
            found = obj
    return found


def _rate_refusal(before, line):
    # The refusal of line against the boot's previous host line before, or None.
    t0 = before.get("t")
    ms0 = before.get("utc")
    if type(t0) is not int or type(ms0) is not int:
        return None
    dt = line["t"] - t0
    departure = dt - (line["utc"] - ms0)
    if dt > 0 and abs(departure) <= RATE_SLACK_MS + RATE_PPM * dt // 1000000:
        return None
    return (
        "the journal's clock %+d ms against the host's over %d ms since the boot's"
        " previous host line (t=%d), beyond %d ppm and %d ms: has the host's clock"
        " stepped?" % (departure, dt, t0, RATE_PPM, RATE_SLACK_MS)
    )


def host_line(pairs, before=None):
    """Return (line, segment, refusal) of the anchor readings [(host ms,
    `reading`)] and the boot's previous ``host`` line before (decoded, or
    None): line the ``host`` line's fields (``set``, ``check``, ``ntp``,
    ``ntp_rtt`` None) of the reading with the lowest host minus ``t``,
    segment its journal segment, refusal None; or None, None and why no
    line (module documentation)."""
    timed = [(host, r) for host, r in pairs if r[3] is not None]
    if timed:
        first = timed[0][1]
        timed = [(host, r) for host, r in timed if r[1] == first[1] and r[2] == first[2]]
    if len(timed) < MIN_READINGS:
        return (
            None,
            None,
            "%d readings of the journal's clock, %d needed"
            % (
                len(timed),
                MIN_READINGS,
            ),
        )
    lags = [host - r[3] for host, r in timed]
    host, r = timed[lags.index(min(lags))]
    line = {"b": r[1], "t": r[3], "k": HOST, "utc": host, "rtc": r[0], "n": len(timed)}
    line.update({"spread": max(lags) - min(lags), "set": None, "check": None})
    line.update({"ntp": None, "ntp_rtt": None})
    if before is not None and before.get("b") == line["b"]:
        refusal = _rate_refusal(before, line)
        if refusal is not None:
            return None, None, refusal
    return line, r[2], None


def host_text(line):
    """Return the journal line (``sily.journal``'s format) of a host line's fields."""
    return json.dumps(line, separators=journal.SEPARATORS) + "\n"


def _signed(ms):
    return "none" if ms is None else "%+d ms" % ms


def _ntp_text(line):
    if line.get("ntp") is None:
        return "no NTP answer"
    return "laptop minus NTP %+d ms (round trip %d ms)" % (line["ntp"], line["ntp_rtt"])


def host_report(line, written):
    """Return the terminal line of host line line, written or not."""
    return (
        "host line: boot %d, t=%d at %s UTC (lowest host minus t of %d readings, spread"
        " %d ms), RTC minus host %+d ms; RTC set by %s, check %s; %s: %s"
        % (
            line["b"],
            line["t"],
            utc.text(line["utc"]),
            line["n"],
            line["spread"],
            line["rtc"] - line["utc"],
            _signed(line["set"]),
            _signed(line["check"]),
            _ntp_text(line),
            "written" if written else "NOT written (the board's line above says why)",
        )
    )


def ntp_sampler(option=None, measure=None, start=None):
    """Return the NTP sampler of the ``--ntp`` option (comma-separated
    servers; None or empty: ``sntp.SERVERS``; `NTP_OFF`: None, no
    measurement): a function starting a measurement (measure(servers):
    ``sntp.measure``) in a daemon thread (start: as ``sntp.Background``)
    and returning it (``sntp.Background``)."""
    if option == NTP_OFF:
        return None
    servers = [s.strip() for s in (option or "").split(",") if s.strip()]
    servers = servers or list(sntp.SERVERS)
    measure = measure or sntp.measure
    return lambda: sntp.Background(lambda: measure(servers), start)


def _ms(ns):
    return (ns + 500000) // 1000000


def ntp_fields(pending, wait_s=NTP_WAIT_S):
    """Return (``ntp``, ``ntp_rtt``) of a host line from the measurement
    pending (``sntp.Background``, None: none), waiting at most wait_s s for
    it: ms, rounded, or None, None without an answer by then."""
    got = None if pending is None else pending.result(wait_s)
    if got is None:
        return None, None
    return _ms(got[0]), _ms(got[1])


def run_stamped(cmd, echo=print):
    """Run cmd; return (exit status, [(host ms at arrival, `reading`)], other
    lines) of its lines, the other lines echoed."""
    import subprocess
    import time

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=0)
    pairs = []
    others = []
    while True:
        raw = proc.stdout.readline()  # unbuffered: returns at the line's end
        if not raw:
            break
        host = time.time_ns() // 1000000
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        board = reading(line)
        if board is None:
            echo(line)
            others.append(line)
        else:
            pairs.append((host, board))
    return proc.wait(), pairs, others


def configure(mpremote, port, local, run=run_stamped, echo=print, ntp=None):
    """Write local as the board's /config.json, clear its start guard, take
    the laptop's anchor, set its RTC to the host's UTC, write the ``host``
    line and reset the board (module documentation); return the exit
    status. run(cmd) -> (status, [(host ms, `reading`)], other lines):
    `run_stamped`; ntp: the NTP sampler (`ntp_sampler`), None: none."""
    pending = None if ntp is None else ntp()
    status, before, lines = run(push_commands(mpremote, port, local))
    if status:
        return status
    rtc = rtc_pairs(before)
    delta = lowest(rtc)
    if delta is None:
        echo("rtc: no reading from the board: not set, not reset")
        return 1
    line, segment, refusal = host_line(before, previous(lines))
    status, after, _ = run(clock_commands(mpremote, port, delta))
    if status:
        return status
    check = lowest(rtc_pairs(after))
    echo(
        "rtc: read %s UTC, set to the host's (%+d ms); check: %s ms (lowest host minus"
        " board of %d readings, their transfer included)"
        % (
            utc.text(rtc[0][1]),
            delta,
            "none" if check is None else "%+d" % check,
            len(after),
        )
    )
    append = None
    if line is None:
        echo("host line: not written, %s" % refusal)
    else:
        line["set"] = delta
        line["check"] = check
        line["ntp"], line["ntp_rtt"] = ntp_fields(pending)
        append = append_code(line["b"], segment, host_text(line))
    status, _, lines = run(reset_commands(mpremote, port, append))
    if line is not None:
        echo(host_report(line, WRITTEN in lines))
    if status:
        return status
    if check is None or abs(check) > RTC_TOLERANCE_MS:
        echo("rtc: check beyond %d ms: the boot record's utc would be off" % RTC_TOLERANCE_MS)
        return 1
    return 0


def read_journal(mpremote, port, out, run=run_stamped, echo=print, ntp=None):
    """Take the end anchor of the stopped application; when its ``host``
    line passes its checks, set the RTC to the host's UTC and append the
    line; then copy the journal into out/journal and reset the board,
    whatever happened before (module documentation). Return the copy's
    exit status. run, ntp: as `configure`."""
    pending = None if ntp is None else ntp()
    status, pairs, lines = run(anchor_commands(mpremote, port))
    line = None
    if status:
        echo("host line: not written, RTC not set: the readings failed (exit %d)" % status)
    else:
        line, segment, refusal = host_line(pairs, previous(lines))
        if line is None:
            echo("host line: not written, RTC not set: %s" % refusal)
    if line is not None:
        delta = lowest(rtc_pairs(pairs))
        status, after, _ = run(clock_commands(mpremote, port, delta))
        if status:
            echo("host line: not written: setting the RTC failed (exit %d)" % status)
        else:
            line["set"] = delta
            line["check"] = lowest(rtc_pairs(after))
            line["ntp"], line["ntp_rtt"] = ntp_fields(pending)
            append = append_code(line["b"], segment, host_text(line))
            status, _, lines = run(append_commands(mpremote, port, append))
            echo(host_report(line, not status and WRITTEN in lines))
            if line["check"] is None or abs(line["check"]) > RTC_TOLERANCE_MS:
                echo(
                    "rtc: check beyond %d ms: the next boot record's utc would be off"
                    % RTC_TOLERANCE_MS
                )
    status, _, _ = run(copy_commands(mpremote, port, out))
    return status


def _config(network_path, box_path, port, mpremote, ntp=None):
    import os
    import tempfile

    network, errors = load_json(network_path)
    box, more = load_json(box_path)
    errors += more
    if not errors:
        cfg, errors = merge(network, box, network_path)
        errors = _located(errors, network_path, box_path)
    if errors:
        for e in errors:
            print(e)
        return 1
    print(
        "box %s: %s at address %d, SF%d, %d dBm, key fingerprint %s"
        % (
            cfg["name"],
            cfg["role"],
            cfg["address"],
            cfg["sf"],
            cfg["tx_power"],
            cfg["fingerprint"],
        ),
        flush=True,
    )
    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, "config.json")
        with open(local, "w") as f:
            json.dump(cfg, f, indent=1)
            f.write("\n")
        return configure(mpremote, port, local, ntp=ntp_sampler(ntp))


def _journal(out, port, mpremote, ntp=None):
    import os

    if not os.path.isdir(out):
        print("%s: not a directory" % out)
        return 2
    return read_journal(mpremote, port, out, ntp=ntp_sampler(ntp))


def _check(network_path, box_paths):
    errors = []
    network = None
    if network_path is not None:
        network, errors = load_json(network_path)
    boxes = []
    for path in box_paths:
        box, more = load_json(path)
        errors += more
        boxes.append((path, box))
    if not errors:
        errors = check_boxes(boxes, network, network_path)
    for e in errors:
        print(e)
    if errors:
        return 1
    print("%d boxes: OK" % len(boxes))
    return 0


def main(argv):
    import argparse

    parser = argparse.ArgumentParser(usage=USAGE)
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("config")
    c.add_argument("network")
    c.add_argument("box")
    c.add_argument("--port", required=True)
    c.add_argument("--mpremote", default="mpremote")
    c.add_argument("--ntp")
    r = commands.add_parser("journal")
    r.add_argument("out")
    r.add_argument("--port", required=True)
    r.add_argument("--mpremote", default="mpremote")
    r.add_argument("--ntp")
    k = commands.add_parser("check")
    k.add_argument("--network")
    k.add_argument("boxes", nargs="+")
    args = parser.parse_args(argv[1:])
    if args.command == "config":
        return _config(args.network, args.box, args.port, args.mpremote, args.ntp)
    if args.command == "journal":
        return _journal(args.out, args.port, args.mpremote, args.ntp)
    return _check(args.network, args.boxes)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
