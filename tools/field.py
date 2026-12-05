#!/usr/bin/env python3
"""Field analysis: the journals of several boxes as one trace, and a report.

    tools/field.py [--capture TRACE] [--network NETWORK] [--mark UTC=LABEL]...
        [--marks FILE] [--from UTC] [--to UTC] [--out DIR] JOURNAL_DIR...

Runs on CPython 3 and on the MicroPython unix port: nothing of
``mesh.link``, ``sim`` or ``tools/capture.py`` is imported (their AES is
MicroPython's). Inputs:

- JOURNAL_DIR: the field journal of one box as ``make journal`` copies it
  (``OUT/journal``), one per box; the box (address, name, role) is the one
  of its last ``boot`` record (``tools/survey.py``, `survey.board`: its
  boots under another address, before a configuration, left out).
- TRACE: the trace of a capture (``make sniff-trace``,
  ``tools/capture.py``), JSON Lines merged into the trace (below).
- NETWORK: the network file ``make configure`` takes (``tools/box.py``),
  read for its ``profile`` alone (default 1, EU 869.525 MHz, as
  ``sily.config``): the radio figures of the trace's header.
- UTC, here and below: ISO 8601 with its zone, ``YYYY-MM-DDThh:mm:ss[.fff]``
  then ``Z`` or the local time's offset ``+hh:mm`` / ``-hh:mm``
  (`parse_time`: a phone and a notebook show local time).
- ``--from``, ``--to``: the boots wholly before ``--from`` or wholly after
  ``--to`` are left out (the earlier tests a journal still holds), the
  others kept whole.
- Marks (`mark`), what the operator noted: ``--mark UTC=LABEL``
  (repeatable) and ``--marks FILE``, one ``UTC LABEL`` per line (the time,
  blanks, the label; blank lines and lines starting with ``#`` skipped).
  A label is ``off ADDRESS`` (the box switched off), ``on ADDRESS`` (back
  on), ``phase NAME`` (a phase of the test starts) or free text.

Clocks: each boot is placed by the clocks of ``tools/survey.py``
(`survey.boot_clock`: a node's boot by the gateway's clock offsets when it
has some, else by its own anchors; the gateway's by its anchors). Left out
and counted per box (`REASONS`): a boot of another address
(`survey.board`), a boot in safe mode, a boot of another network (its
key fingerprint differs from that of the gateway's last ``boot`` record;
no check without the gateway's journal), a boot without anchor nor
offsets, a boot outside ``--from``/``--to``. Within a boot the
lines go in ``t`` order (a failure is journaled after its callback's
time); a box's times are then clamped non-decreasing, so that an anchor
moving its clock back cannot reorder its lines. Time 0 of the trace is
its earliest placed line, floored to the second (``utc0`` of the header);
a record's ``t`` is its UTC minus that, in ms.

The trace (``OUT/field.jsonl``, format `FORMAT` of ``sim/trace.py``,
whose docstring lists the fields a field trace adds) opens in
``tools/traceview.html``; boxes are named by their address:

- ``hdr``: ``label`` (the boxes and the UTC of time 0), ``utc0``, ``sf``
  (of the boot records), ``profile``, ``air`` (with the time on air of a
  presence frame), ``budget_ms``, ``window_ms`` (`header`), ``nodes``
  (kind "board", ``root`` for the gateway, ``name``), no ``links``;
- ``boot`` at a boot record: ``b`` the boot number, ``reset``,
  ``version``, ``build``; then ``st`` detached (rank 255, no version, no
  parent). A boot whose boot record the journal's bound removed: ``boot``
  at its first line with ``cut`` 1, its first minute record the
  counters' baseline;
- ``st`` (``r``, ``v``, ``p``, ``ps``, ``at``) at each ``ev`` attach,
  detach, parent and rank (polled once a second: a change undone between
  two polls does not show), from the event, the version and parent set
  carried from the last minute record; and at a minute record whose head
  (``rank``, ``ver``, ``par``, ``mem``, ``att``) differs from the state so
  built, ``v`` null while ``seq`` is null (no version yet);
- ``q``: the minute record's queue length, when it changed (0 at boot);
- ``cnt``: per minute record, the increase since the previous one of the
  boot (from 0 at boot) of its counters, named by the attributes of
  ``sily.record`` (``LINK``, ``NOTICE``, absent meaning zero, ``ROUTING``,
  ``DODAG``, ``PARENTS``, ``REPORTER``: the simulator's names where they
  overlap), plus
  ``neighbour_evictions``, ``neighbour_expiries``, ``radio_`` and the
  adapter's statistic (``RADIO``) and, of a node's test traffic,
  ``test_submitted``, ``test_accepted``, ``test_refused``,
  ``test_failed``;
- ``fail`` at each ``ev`` fail: ``d``, ``p``, ``q``, ``why``;
- ``link`` from the neighbour rows of the minute records: ``s`` the
  neighbour, ``d`` the box, ``up`` (1 while the row is there), ``loss``
  1 - d_in, ``rssi`` (the mean over the window, else the last), ``snr``
  (the mean, dB; null without frame), written when ``up`` changes, or
  d_in moves by `LINK_LOSS_PCT` points or more, or the RSSI by
  `LINK_RSSI_DB` dB or more, since the last written; at the box's
  ``down`` its links go down;
- ``down`` at the end of a boot: ``how`` "stop" (Ctrl-C, ``make
  journal``) or "fatal" (``err``) at that line; without one, at the
  boot's last line with ``last`` 1 and ``how`` by the reset cause of the
  box's next boot: "power" (a power cut: up to ``journal.sync_s`` of
  lines lost before it), "reset" for another cause, "unknown" without a
  next boot record; ``off`` until the box's next placed boot or the
  trace's last line; ``unplaced`` the boots of the box left out before
  that (their times unknown: the box may have been up). Before a box's
  first placed boot, when another box has an earlier line, ``down``
  "unplaced" from time 0;
- ``scn`` at each mark within the trace's span: ``what`` "mark", ``arg``
  its label; after an ``off`` mark, ``what`` "switch-off", ``arg`` the
  address (``sim/trace.py`` lists the simulator's ``what``, "mark" is a
  field trace's own);
- ``eof``: ``stats`` per box: [frames sent, 0, 0, frames received, 0, 0,
  0, 0, senses, busy] of the last minute record of each placed boot,
  summed.

Not in the trace: the battery, heap, journal, display, web, turnaround,
lateness, noise, filter and drop figures, the gateway's test traffic rows
and reports, the clock lines, the laptop's anchors (``host`` lines,
``tools/box.py``, after a boot's end line: left out of its placed lines,
so that its end stays at that line; not used for the placement yet).
Times are those of the lines: a minute record's when it was built, at
the end of the window it covers (its counters' increase over that
window), an event's at its poll.

With a capture (`read_capture`, `build`), its frames join the trace. Its
time 0 is placed at the UTC of its header (``utc0``, else the end of its
label, ``... from YYYY-MM-DD hh:mm:ss.mmm UTC``, `capture_utc0`; without
either the merge is refused), its times (``t``, a frame's ``e``) moved
into the trace's, whose time 0 is then the earliest line of the journals
and of the capture, floored to the second. The residual is the
sniffer's clock (its RTC, else the host's clock, at its start, then its
crystal) against the gateway's. From the capture: ``tx`` and ``end``
(``x`` renumbered with its ``tx``), and the ``st`` of a transmitter
without journal (a box's own would flip its version back and forth
beside its journal's); ``boot``, ``fail``, ``cnt``, ``q`` and ``link``
from the journals alone. Records of one time: the boxes' by address, the
capture's in its order, then the marks. Header (`merged_header`):
``nodes`` the journals' boxes, then the capture's others (a transmitter
without journal, the sniffer, "unknown"); ``sf``, ``profile``, ``air``,
``budget_ms``, ``window_ms`` the capture's (the radio's settings);
``label`` both, joined. ``eof`` ``stats``: a box's of its journal, the
capture's (frames heard, their time on air; the sniffer's receptions)
for the others.

Report (``OUT/field.md``, also printed, `report`): the trace's span and
records, then its sections (`SECTIONS`), each stating the resolution of
its times (an event's poll, once a second; R, the minute records' period,
their median spacing):

- inputs: per box, the boots placed and left out per reason, the lines
  placed and the journal lines skipped (truncated or malformed,
  ``sily.journal.read``);
- marks: each with its UTC and trace time; one outside the trace's span
  is not in the trace;
- formation and joins (`formation`): T0, the gateway's first placed boot
  record; per node boot up at or after T0, the time from the later of T0
  and its boot record to its first attachment and to its first grounded
  state, its hops then; the network's formation, the last of these among
  the nodes up at T0; each node's hops at the end of each phase (from a
  ``phase`` mark to the next one, the last to the trace's last line).
  Hops (`hops`) follow the parent chain of the boxes' states (`states`)
  at that time, a box without journal by the parent of the gateway's last
  presence report of it; "≥k" when the chain breaks (a box on it
  detached, not placed then or unknown, or a loop);
- gateway restarts (`restarts`): per later placed boot record of the
  gateway (its return, T_back): the time from the last ``off 0`` mark
  since its previous placed boot, when there is one; its reset cause,
  for information only (the RST button reads as a power-on, like a power
  cut); the gateway's version before and after (of its minute records
  with a sequence); per node: attached at T_back, which sets its bound,
  as the simulator's ``RootReboot`` tells them apart (the worst over 500
  simulated seeds): `SHORT_BOUND` P when attached (a short restart: the
  gateway back before the node's silence limit), `LONG_BOUND` P when
  detached (a long one), "?" when the node is not placed then; settled
  as ``RootReboot`` defines it (attached, grounded and on the gateway's
  new version: its first minute record so, after the previous one) in s
  and in P, the gateway's presence period, against its bound; the first
  minute record of the gateway's new boot counting a test message of it
  received; its test messages failed from 2 P before to 7 P after
  T_back; its detaches in the 2 P after; with a capture, its first frame
  heard carrying the new version (`first_frame`: its start, the
  sniffer's clock). The restart is short, long or mixed by the bounds of
  its nodes (unknown without one);
- switch-offs (`switch_offs`) of nodes (a gateway's are its restarts): an
  ``off`` mark (noting the box's lines after it, if any), else a placed
  boot without end line. T_off: the mark;
  else from the later of the boot's last line and the start of the last
  minute record window of another box whose neighbour row counted more
  frames of it, to that window's end plus one sending period (the
  presence period, or its mean interval of test messages when shorter;
  no upper end when the last line is later). Per child (a node whose
  parent it was at T_off): the times from T_off to leaving it, to being
  attached and grounded elsewhere, the new parent, its test messages
  failed until 2 P after it is grounded elsewhere (a failure is reported
  after the hold), else until the box is back (its next boot or ``on``
  mark) or the trace's end; the gateway's alarms for the box, late and
  silent (``sily.nodes``: 2.5 P and 4.5 P after its last presence
  received); with a capture, T_off of a box without mark: from the end
  of its last frame heard (or its last line, the later) to one sending
  period after it, when the capture goes on beyond that;
- delivery, latency and losses of the test traffic (`delivery`,
  ``sily.traffic``), per node: the gateway's rows (`DELIVERY`: received,
  expected, duplicates, reordered, late, stale, node boots), totals since
  each of its boots summed over its placed boots (`increase`), and per
  phase the increase between its last minute records at or before the
  phase's start and end; the test traffic lost at the gateway
  (malformed, queue overflows, beyond its node bound); the node's own
  ``tt`` (submitted, accepted, refused and failed per reason) summed over
  its placed boots, and the messages the gateway cannot see: submitted
  minus the gateway's expected (before the first or after the last one
  received of a node boot, while the gateway is down or not placed, the
  stale ones; the node's totals are those of its last minute record
  journaled, so that its messages after it, up to ``journal.sync_s``
  before a power cut, count at the gateway alone, possibly below 0); the
  latency above the best case of the gateway's rows as
  ``tools/journal_summary.py`` collects it (`latency`): samples, periods,
  the median of the period medians, the highest p90 and maximum. A boot
  whose boot record the journal's bound removed counts from its first
  minute record;
- duty cycle (`duty`), per box and placed boot with ``dc``: ``dc`` is the
  time on air (ms) the board charged to its duty-cycle window at the
  minute record (``mesh.dutycycle``: the current bin of 60 s and the 60
  before it, so a frame counts for 60 to 61 minutes; the window kept in
  RTC memory across resets, cleared at power-on); its highest value, its
  time and its share of the profile's budget (priority 1); the share of
  time on air over the first hour, ``dc`` / ``t`` at the boot's last
  minute record within one window of its boot (``t``: since the board's
  boot), an upper bound ("≤") after a reset other than a power-on (the
  window may hold the previous boot's airtime); the increase over the
  boot of the link's ``dw`` (a ready queue waiting for the window to
  release airtime) and ``ddr`` (reports dropped for the allowance), 0
  expected;
- capture comparison (`comparison`), with a capture only: its label, the
  UTC of its time 0 and where it was read, its span and records merged;
  per box with journal, the frames heard against those sent
  (`frames_sent`) and its ``dc`` against the time on air of its frames
  heard (`airtime_margins`: ``dc`` is expected at least that);
- clocks (``tools/survey.py``, `survey.clock_lines`).

OUT: ``--out``, default ``build/field``, created when missing. Exit
status 1 when an input is wrong or no boot is placed (no trace then), 2
on a usage error.
"""

import json
import os
import sys


def _parent(path):
    head = path.rsplit("/", 1)
    return head[0] if len(head) == 2 and head[0] else "."


_ROOT = _parent(_parent(__file__))
sys.path.insert(0, _ROOT + "/src")
sys.path.insert(0, _ROOT)
from mesh import profile as profiles  # noqa: E402
from mesh.airtime import time_on_air_ms  # noqa: E402
from mesh.frame import RANK_INFINITE  # noqa: E402
from sily import record, traffic, utc  # noqa: E402
from tools import journal_summary, survey  # noqa: E402

USAGE = (
    "usage: field.py [--capture TRACE] [--network NETWORK] [--mark UTC=LABEL]..."
    " [--marks FILE] [--from UTC] [--to UTC] [--out DIR] JOURNAL_DIR..."
)
OUT = "build/field"
# sim.trace.FORMAT and mesh.link.PRESENCE_FRAME (bytes of a presence frame),
# not imported: mesh.link needs the AES CPython lacks (tests/test_field.py
# checks both).
FORMAT = 1
PRESENCE_FRAME = 17
PREAMBLE = 8  # symbols, ``sily.radio``
LINK_LOSS_PCT = 10  # d_in points: a loss change of 0.1
LINK_RSSI_DB = 3
REASONS = ("other address", "safe mode", "other network", "no anchor", "outside --from/--to")

# Columns of a neighbour row (``sily.record.NEIGHBOUR_FIELDS``).
D_IN = record.NEIGHBOUR_FIELDS.index("d_in")
RSSI = record.NEIGHBOUR_FIELDS.index("rssi")
RSSI_MEAN = record.NEIGHBOUR_FIELDS.index("rssi_mean")
SNR_MEAN = record.NEIGHBOUR_FIELDS.index("snr_mean")
FRAMES = record.NEIGHBOUR_FIELDS.index("frames")
# Columns of a node's row at the gateway (``sily.traffic.FIELDS``): received,
# and the delivery's totals since the gateway's boot (name, column).
RECEIVED = traffic.FIELDS.index("received")
DELIVERY = tuple(
    [
        (name, traffic.FIELDS.index(name))
        for name in ("received", "expected", "duplicates", "reordered", "late", "stale", "boots")
    ]
)

# Counters of the minute record: (piece, ((key, name in the trace), ...)).
COUNTERS = (
    ("link", record.LINK + record.NOTICE),
    (
        "rt",
        record.ROUTING
        + record.DODAG
        + record.PARENTS
        + record.REPORTER
        + (("nev", "neighbour_evictions"), ("nex", "neighbour_expiries")),
    ),
    ("radio", tuple([(key, "radio_" + name) for key, name in record.RADIO])),
)
DETACHED = (RANK_INFINITE, None, None, (), False)  # state: r, v, p, ps, at
# The gateway's alarms (``sily.nodes``, not imported: it needs the AES CPython
# lacks; tests/test_field.py checks them): a box late beyond OK_HALVES half
# presence periods without presence, silent beyond LATE_HALVES.
OK_HALVES = 5
LATE_HALVES = 9
# Settling after a gateway restart (presence periods), the worst of the
# simulator's RootReboot over 500 seeds: of a node still attached at the
# gateway's return (a short restart), of one detached (a long one).
SHORT_BOUND = 2.2
LONG_BOUND = 5.4
# Windows around a restart and a switch-off (presence periods): failures
# from FAILS_BEFORE before to FAILS_AFTER after the return, detaches in the
# DETACHES_AFTER after it; a failure is reported after the HOLD.
FAILS_BEFORE = 2
FAILS_AFTER = 7
DETACHES_AFTER = 2
HOLD = 2
# A capture against the journals (`airtime_margins`): its frames within EDGE_MS
# of either end of a duty-cycle window left out, for the residual of its times
# against the journals'.
EDGE_MS = 1000
LABEL_UTC = 23  # characters of ``YYYY-MM-DD hh:mm:ss.mmm`` (`utc.text`)


# --- Placement ---------------------------------------------------------------------------


def _fingerprint(box):
    # Key fingerprint of the box's last boot record, None without one.
    found = None
    for run in box["runs"]:
        if run[0]["k"] == "boot":
            found = run[0].get("fingerprint")
    return found


def _end(run, runs, k):
    # (how, end line or None) of run, the k-th of runs.
    for r in run:
        if r["k"] in ("stop", "fatal"):
            return r["k"], r
    following = runs[k + 1][0] if k + 1 < len(runs) else None
    if following is None or following["k"] != "boot":
        return "unknown", None
    return ("power" if following.get("reset") == "power" else "reset"), None


def place(boards, start=None, stop=None):
    """Return (boots, counts) of the boxes' journals placed in UTC.

    boards: {address: `survey.board`}; start, stop: the UTC bounds (ms,
    None: none). boots: {address: [boot]} of the placed boots in order, a
    boot {``b``, ``lines`` [[UTC, record]] in ``t`` order (no ``host``
    line), clamped non-decreasing across the box's boots, ``cut`` (no boot
    record), ``how``, ``end`` (its stop or fatal line, None), ``unplaced``
    (boots left out before the box's next placed boot)}; counts: {address:
    {``boots``, ``placed``, ``lines``, and each of `REASONS`}}.
    """
    gateway = survey.gateway_of(boards)
    reference = _fingerprint(gateway) if gateway is not None else None
    boots = {}
    counts = {}
    for address in sorted(boards):
        box = boards[address]
        runs = box["runs"]
        count = {"boots": len(runs), "placed": 0, "lines": 0}
        for reason in REASONS:
            count[reason] = 0
        count["other address"] = len(box.get("others") or ())
        count["boots"] += count["other address"]
        counts[address] = count
        placed = []
        for k in range(len(runs)):
            run = [r for r in runs[k] if r["k"] != journal_summary.HOST] or runs[k]
            first = run[0]
            why = None
            if first["k"] == "safe":
                why = "safe mode"
            elif first["k"] == "boot" and reference is not None:
                if first.get("fingerprint") != reference:
                    why = "other network"
            lines = None
            if why is None:
                clock = survey.boot_clock(box, run, gateway)
                if clock.source is None:
                    why = "no anchor"
                else:
                    order = sorted(range(len(run)), key=lambda j: (run[j]["t"], j))
                    lines = [[clock.utc(run[j]["t"]), run[j]] for j in order]
                    times = [line[0] for line in lines]
                    if (start is not None and max(times) < start) or (
                        stop is not None and min(times) > stop
                    ):
                        why = "outside --from/--to"
            if why is not None:
                count[why] += 1
                if why != "outside --from/--to" and placed:
                    placed[-1]["unplaced"] += 1
                continue
            how, end = _end(run, runs, k)
            boot = {"b": first.get("b"), "lines": lines, "cut": first["k"] != "boot"}
            boot.update({"how": how, "end": end, "unplaced": 0})
            placed.append(boot)
            count["placed"] += 1
            count["lines"] += len(lines)
        floor = None
        for boot in placed:
            for line in boot["lines"]:
                if floor is not None and line[0] < floor:
                    line[0] = floor
                floor = line[0]
        boots[address] = placed
    return boots, counts


# --- Records -----------------------------------------------------------------------------


def totals(r):
    """Return {name: total} of the counters of minute record r (`COUNTERS`,
    a node's test traffic)."""
    out = {}
    for piece, fields in COUNTERS:
        values = r.get(piece)
        if not isinstance(values, dict):
            continue
        for key, name in fields:
            v = values.get(key)
            if v is not None:
                out[name] = v
    tt = r.get("tt")
    if isinstance(tt, dict) and "n" in tt:
        out["test_submitted"] = tt["n"]
        out["test_accepted"] = tt["ok"]
        out["test_refused"] = sum([pair[1] for pair in tt.get("ref") or ()])
        out["test_failed"] = sum([pair[1] for pair in tt.get("fail") or ()])
    return out


def _st(n, t, s):
    return {
        "k": "st",
        "t": t,
        "n": n,
        "r": s[0],
        "v": s[1],
        "p": s[2],
        "ps": list(s[3]),
        "at": s[4],
    }


def _event(s, r):
    # The state after ev record r from state s (None: not a state event).
    e = r.get("e")
    if e == "attach":
        return (r.get("rank"), s[1], r.get("par"), s[3], True)
    if e == "detach":
        return (RANK_INFINITE, s[1], None, s[3], False)
    if e == "parent":
        return (r.get("rank"), s[1], r.get("par"), s[3], True)
    if e == "rank":
        return (r.get("rank"), s[1], s[2], s[3], True)
    return None


def _head(s, r):
    # The state of minute record r's head, s carried where a field is absent.
    v = r.get("ver", s[1])
    if "seq" in r and r["seq"] is None:
        v = None  # no version yet
    mem = r.get("mem")
    return (
        r.get("rank", s[0]),
        v,
        r.get("par", s[2]),
        s[3] if mem is None else tuple(mem),
        bool(r.get("att", s[4])),
    )


def _link(n, t, row):
    rssi = row[RSSI_MEAN] if len(row) > RSSI_MEAN else None
    if rssi is None and len(row) > RSSI:
        rssi = row[RSSI]
    snr = row[SNR_MEAN] if len(row) > SNR_MEAN else None
    d_in = row[D_IN] if len(row) > D_IN else None
    rec = {"k": "link", "t": t, "s": row[0], "d": n, "up": 1, "rssi": rssi}
    rec["loss"] = None if d_in is None else (100 - d_in) / 100
    rec["snr"] = None if snr is None else snr / 10
    return rec, d_in


def _moved(last, rec, d_in):
    # Whether link record rec (d_in its delivery ratio) departs from last
    # (link record, d_in) enough to be written.
    if last is None or last[0]["up"] != rec["up"]:
        return True
    if d_in is not None and last[1] is not None and abs(d_in - last[1]) >= LINK_LOSS_PCT:
        return True
    a = rec["rssi"]
    b = last[0]["rssi"]
    return a is not None and b is not None and abs(a - b) >= LINK_RSSI_DB


def box_records(n, boots, utc0, earliest, last):
    """Return (records, stats) of box n (its address) from its placed boots
    (`place`), in time order; utc0: UTC of time 0, earliest: of the trace's
    earliest line, last: of its last line. stats: the box's ``eof`` row."""
    out = []
    stats = [0] * 10
    links = {}  # neighbour -> (last link record written, its d_in)
    begin = boots[0]["lines"][0][0] if boots else last
    if begin > earliest:
        out.append({"k": "down", "t": 0, "n": n, "how": "unplaced", "off": begin - utc0})
    for k in range(len(boots)):
        boot = boots[k]
        state = DETACHED
        before = {}  # counter totals at the previous minute record
        queue = 0
        minute = None
        if boot["cut"]:
            t = boot["lines"][0][0] - utc0
            out.append({"k": "boot", "t": t, "n": n, "b": boot["b"], "cut": 1})
            before = None  # the first minute record is the baseline
        for ms, r in boot["lines"]:
            t = ms - utc0
            kind = r["k"]
            if kind == "boot":
                rec = {"k": "boot", "t": t, "n": n, "b": r.get("b")}
                for key in ("reset", "version", "build"):
                    if key in r:
                        rec[key] = r[key]
                out.append(rec)
                out.append(_st(n, t, DETACHED))
            elif kind == "ev" and r.get("e") == "fail":
                rec = {"k": "fail", "t": t, "n": n, "d": r.get("dst"), "p": r.get("port")}
                rec.update({"q": r.get("seq"), "why": r.get("why")})
                out.append(rec)
            elif kind == "ev":
                new = _event(state, r)
                if new is not None and new != state:
                    state = new
                    out.append(_st(n, t, state))
            elif kind == "min":
                minute = r
                new = _head(state, r)
                if new != state:
                    state = new
                    out.append(_st(n, t, state))
                if r.get("q") is not None and r["q"] != queue:
                    queue = r["q"]
                    out.append({"k": "q", "t": t, "n": n, "q": queue})
                now = totals(r)
                if before is not None:
                    c = {}
                    for name in now:
                        d = now[name] - before.get(name, 0)
                        if d:
                            c[name] = d
                    if c:
                        out.append({"k": "cnt", "t": t, "n": n, "c": c})
                    before.update(now)
                else:
                    before = now
                rows = r.get("nb")
                if rows is not None:
                    heard = {}
                    for row in rows:
                        rec, d_in = _link(n, t, row)
                        heard[row[0]] = True
                        if _moved(links.get(row[0]), rec, d_in):
                            links[row[0]] = (rec, d_in)
                            out.append(rec)
                    _cut(out, links, t, heard)
        end_ms = boot["lines"][-1][0]
        t = end_ms - utc0
        rec = {"k": "down", "t": t, "n": n, "how": boot["how"]}
        if boot["how"] == "fatal":
            rec["err"] = boot["end"].get("err")
        if boot["end"] is None:
            rec["last"] = 1
        following = boots[k + 1]["lines"][0][0] if k + 1 < len(boots) else last
        rec["off"] = following - end_ms
        if boot["unplaced"]:
            rec["unplaced"] = boot["unplaced"]
        out.append(rec)
        _cut(out, links, t, {})
        link = minute.get("link") if minute is not None else None
        if isinstance(link, dict):
            for column, key in ((0, "tf"), (3, "rf"), (8, "sen"), (9, "bsy")):
                stats[column] += link.get(key) or 0
    return out, stats


def _cut(out, links, t, heard):
    # Links of the box up and not in heard: down at t.
    for source in sorted(links):
        rec, d_in = links[source]
        if rec["up"] and source not in heard:
            down = dict(rec)
            down["t"] = t
            down["up"] = 0
            links[source] = (down, d_in)
            out.append(down)


def header(boards, boots, profile, utc0):
    """Return the ``hdr`` record of the trace (module documentation)."""
    sf = None
    for address in sorted(boots):
        for boot in boots[address]:
            if sf is None and not boot["cut"]:
                sf = boot["lines"][0][1].get("sf")
    bw = profile.bandwidth_hz
    cr = profile.coding_rate
    nodes = []
    for a in sorted(boards):
        name = boards[a]["name"]
        nodes.append({"n": a, "a": a, "kind": "board", "root": a == survey.GATEWAY, "name": name})
    boxes = ", ".join(["%s (%s)" % (boards[a]["name"], a) for a in sorted(boards)])
    return {
        "k": "hdr",
        "i": 0,
        "t": 0,
        "fmt": FORMAT,
        "label": "journals of %s from %s UTC" % (boxes, utc.text(utc0)),
        "utc0": utc0,
        "sf": sf,
        "profile": {"id": profile.ident, "name": profile.name, "hz": profile.frequency_hz},
        "air": {
            "bw": bw,
            "cr": cr,
            "preamble": PREAMBLE,
            "slot_ms": None if sf is None else time_on_air_ms(PRESENCE_FRAME, sf, bw, cr),
        },
        "budget_ms": profile.budget_ms(),
        "window_ms": profile.window_ms(),
        "nodes": nodes,
        "links": [],
    }


class Field:
    """The journals of boxes as one trace (`build`).

    ``boards``: `survey.load_boards`; ``boots``, ``counts``: `place`;
    ``marks``: `mark` by time; ``utc0``: UTC (ms since the Unix epoch) of
    time 0, ``last``: of the last placed line, both None when no boot is
    placed; ``records``: the trace, ``hdr`` first (``i`` 0), then by time
    (``i`` 1, 2...), ``eof`` last; empty when no boot is placed. For the
    figures: ``profile`` (``mesh.profile.Profile``), ``states`` {address:
    `states`}, ``reports`` [(UTC, origin, parent)] of the gateway's presence
    reports, ``period`` P (ms, the
    ``presence_s`` of the gateway's first placed boot record, else of
    another box's; None without one), ``minute`` R (ms, the median spacing
    of the minute records; None without two); ``heard``: the capture
    merged (`heard_of`), None without one. With a capture, ``utc0`` and
    ``last`` span its records too.
    """

    def __init__(self, boards, boots, counts, marks=()):
        self.boards = boards
        self.boots = boots
        self.counts = counts
        self.marks = list(marks)
        self.profile = None
        self.utc0 = None
        self.last = None
        self.records = []
        self.states = {}
        self.reports = []
        self.period = None
        self.minute = None
        self.heard = None


class Heard:
    """A capture merged into a trace (`heard_of`): ``utc0`` the UTC of its
    time 0, ``source`` where it was read ("header" or "label",
    `capture_utc0`), ``label`` its header's, ``lo`` and ``hi`` the UTC of
    its first record after the header (None without one) and of its last,
    ``frames`` {transmitter: [(start, end, version)]} by start, UTC of its
    ``tx`` records (``t``, ``e``) and the DODAG version of their header
    (``v``, None when it does not decode); ``merged`` {kind: records
    merged}, ``dropped`` its ``st`` of boxes with journal left out."""

    def __init__(self):
        self.utc0 = None
        self.source = None
        self.label = None
        self.lo = None
        self.hi = None
        self.frames = {}
        self.merged = {}
        self.dropped = 0


def heard_of(capture):
    """Return the `Heard` of the records of a capture trace (`read_capture`);
    ValueError when its time 0 has no UTC (`capture_utc0`)."""
    hdr = capture[0]
    found = capture_utc0(hdr)
    if found is None:
        raise ValueError("capture without the UTC of its time 0 (header utc0 or label)")
    h = Heard()
    h.utc0, h.source = found
    h.label = hdr.get("label")
    times = [r["t"] for r in capture[1:] if r["k"] != "eof"]
    if times:
        h.lo = h.utc0 + min(times)
    if len(capture) > 1:
        h.hi = h.utc0 + max([r["t"] for r in capture[1:]])
    for r in capture[1:]:
        if r["k"] == "tx":
            end = r.get("e") if r.get("e") is not None else r["t"]
            frame = (h.utc0 + r["t"], h.utc0 + end, r.get("v"))
            h.frames.setdefault(r.get("n"), []).append(frame)
    for n in h.frames:
        frames = h.frames[n]
        order = sorted(range(len(frames)), key=lambda k: (frames[k][0], k))
        h.frames[n] = [frames[k] for k in order]
    return h


def build(boards, profile=None, start=None, stop=None, marks=(), capture=None):
    """Return the `Field` of boards ({address: `survey.board`}) under the
    regional profile (a ``mesh.profile.Profile``, default EU 869), the boots
    outside [start, stop] (UTC ms, None: unbounded) left out; marks: `mark`;
    capture: the records of a capture trace (`read_capture`) merged into
    the trace (module documentation), ValueError when its time 0 has no UTC."""
    if profile is None:
        profile = profiles.get(profiles.EU_869)
    boots, counts = place(boards, start, stop)
    order = sorted(range(len(marks)), key=lambda k: (marks[k]["utc"], k))
    field = Field(boards, boots, counts, [marks[k] for k in order])
    field.profile = profile
    _figures(field)
    h = heard_of(capture) if capture is not None else None
    firsts = [b[0]["lines"][0][0] for b in boots.values() if b]
    if not firsts:
        return field
    earliest = min(firsts)
    field.last = max([b[-1]["lines"][-1][0] for b in boots.values() if b])
    if h is not None and h.lo is not None:
        earliest = min(earliest, h.lo)
        field.last = max(field.last, h.hi)
    field.utc0 = earliest - earliest % 1000
    field.heard = h
    keyed = []
    stats = {}
    addresses = sorted(boards)
    for rank in range(len(addresses)):
        n = addresses[rank]
        recs, stats[str(n)] = box_records(n, boots[n], field.utc0, earliest, field.last)
        for seq in range(len(recs)):
            keyed.append(((recs[seq]["t"], rank, seq), recs[seq]))
    sniffed = len(addresses)  # the capture's rank, after the boxes
    if h is not None:
        keyed.extend(_captured(capture, h, h.utc0 - field.utc0, boards, sniffed))
    seq = 0
    for m in field.marks:  # after the boxes' and the capture's records of the same time
        if field.utc0 <= m["utc"] <= field.last:
            t = m["utc"] - field.utc0
            keyed.append(
                ((t, sniffed + 1, seq), {"k": "scn", "t": t, "what": "mark", "arg": m["label"]})
            )
            if m["kind"] == "off":
                rec = {"k": "scn", "t": t, "what": "switch-off", "arg": m["arg"]}
                keyed.append(((t, sniffed + 1, seq + 1), rec))
            seq += 2
    keyed.sort(key=lambda item: item[0])  # explicit key: MicroPython's sort is not stable
    hdr = header(boards, boots, profile, field.utc0)
    if h is not None:
        hdr = merged_header(hdr, capture[0])
    records = [hdr]
    renumbered = {}  # the capture's index -> the trace's
    for key, rec in keyed:
        if key[1] == sniffed:
            renumbered[rec["i"]] = len(records)
        rec["i"] = len(records)
        records.append(rec)
    for key, rec in keyed:
        if key[1] == sniffed and rec["k"] == "end":
            rec["x"] = renumbered.get(rec.get("x"))
    if h is not None and capture[-1]["k"] == "eof":
        cap_stats = capture[-1].get("stats") or {}
        for name in cap_stats:
            if name not in stats:
                stats[name] = cap_stats[name]
    end = field.last - field.utc0
    records.append({"k": "eof", "i": len(records), "t": end, "stats": stats})
    field.records = records
    return field


def _captured(capture, h, shift, boards, rank):
    # [(key, record)] of the capture's records merged into the trace, their
    # times moved by shift (ms), copies; counts them in h (`Heard`).
    out = []
    for seq in range(1, len(capture)):
        r = capture[seq]
        kind = r["k"]
        if kind == "st" and r.get("n") in boards:
            h.dropped += 1
            continue
        if kind not in ("tx", "end", "st"):
            continue
        r = dict(r)
        r["t"] += shift
        if r.get("e") is not None:
            r["e"] += shift
        h.merged[kind] = h.merged.get(kind, 0) + 1
        out.append(((r["t"], rank, seq), r))
    return out


def merged_header(hdr, capture_hdr):
    """Return the header hdr (`header`) with the capture's of header
    capture_hdr: its ``nodes`` not in hdr after hdr's, its radio fields,
    both labels."""
    out = dict(hdr)
    for key in ("sf", "profile", "air", "budget_ms", "window_ms"):
        if key in capture_hdr:
            out[key] = capture_hdr[key]
    known = [node["n"] for node in hdr["nodes"]]
    others = [node for node in capture_hdr.get("nodes") or () if node.get("n") not in known]
    out["nodes"] = list(hdr["nodes"]) + others
    out["label"] = "%s; %s" % (hdr["label"], capture_hdr.get("label") or "a capture")
    return out


def write_trace(records, out):
    """Write records to out (a file) as JSON Lines, kind, index and time first."""
    for rec in records:
        rec = dict(rec)
        head = '{"k":"%s","i":%d,"t":%s' % (rec.pop("k"), rec.pop("i"), json.dumps(rec.pop("t")))
        rest = json.dumps(rec, separators=(",", ":"))
        out.write(head + ("," + rest[1:] if len(rest) > 2 else "}") + "\n")


# --- Capture -----------------------------------------------------------------------------


def capture_utc0(hdr):
    """Return (UTC, source) of time 0 of a capture trace's header hdr: its
    ``utc0`` (source "header"), else the UTC its label ends with (``...
    from YYYY-MM-DD hh:mm:ss.mmm UTC``, ``tools/capture.py``; source
    "label"); None without either."""
    ms = hdr.get("utc0")
    if type(ms) is int and utc.valid(ms) is not None:
        return ms, "header"
    label = hdr.get("label")
    if not isinstance(label, str) or not label.endswith(" UTC") or len(label) < LABEL_UTC + 4:
        return None
    text = label[-LABEL_UTC - 4 : -4]
    try:
        ms = survey.parse_time(text.replace(" ", "T") + "Z")
    except ValueError:
        return None
    return (ms, "label") if utc.valid(ms) is not None else None


def read_capture(path):
    """Return the records of the capture trace at path (JSON Lines,
    ``tools/capture.py``), its header first; ValueError naming the file
    when it cannot be read, a line is not a record (JSON with ``k``, ``i``
    and ``t``), it does not start with a header of format `FORMAT`, or its
    time 0 has no UTC (`capture_utc0`)."""
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        raise ValueError("%s: cannot read" % path) from None
    records = []
    lines = text.split("\n")
    for k in range(len(lines)):
        if not lines[k].strip():
            continue
        try:
            r = json.loads(lines[k])
        except ValueError:
            r = None
        ok = isinstance(r, dict) and isinstance(r.get("k"), str)
        if not ok or type(r.get("i")) is not int or type(r.get("t")) is not int:
            raise ValueError("%s line %d: not a trace record" % (path, k + 1))
        records.append(r)
    if not records or records[0]["k"] != "hdr" or records[0].get("fmt") != FORMAT:
        raise ValueError("%s: not a trace of format %d" % (path, FORMAT))
    if capture_utc0(records[0]) is None:
        raise ValueError("%s: no UTC of its time 0 (header utc0 or label)" % path)
    return records


# --- Marks -------------------------------------------------------------------------------

TIME_FORM = "YYYY-MM-DDThh:mm:ss[.fff] then Z or +hh:mm"
LABELS = ("off", "on", "phase")


def parse_time(text):
    """Return the ms since the Unix epoch of ``YYYY-MM-DDThh:mm:ss[.fff]``
    then its zone: ``Z`` (UTC) or ``+hh:mm`` / ``-hh:mm`` (a local time
    ahead of or behind UTC by that); ValueError otherwise."""
    offset = 0
    if text.endswith("Z"):
        local = text[:-1]
    elif len(text) > 6 and text[-6] in "+-" and text[-3] == ":":
        h, m = text[-5:-3], text[-2:]
        if not (h.isdigit() and m.isdigit() and int(h) < 24 and int(m) < 60):
            raise ValueError("time %s: not %s" % (text, TIME_FORM))
        offset = (int(h) * 60 + int(m)) * 60000
        if text[-6] == "-":
            offset = -offset
        local = text[:-6]
    else:
        raise ValueError("time %s: no zone (Z or +hh:mm)" % text)
    try:
        ms = survey.parse_time(local + "Z")
    except ValueError:
        raise ValueError("time %s: not %s" % (text, TIME_FORM)) from None
    return ms - offset


def mark(ms, label):
    """Return the mark of label at UTC ms: {``utc``, ``label``, ``kind``,
    ``arg``}, kind "off" or "on" (arg the address), "phase" (arg its name)
    or None (free text); ValueError when malformed."""
    label = label.strip()
    words = label.split()
    if not words:
        raise ValueError("mark without label")
    kind = words[0] if words[0] in LABELS else None
    arg = None
    if kind == "phase":
        if len(words) < 2:
            raise ValueError("mark %s: phase without name" % label)
        arg = label[len(words[0]) :].strip()
    elif kind is not None:
        if len(words) != 2 or not words[1].isdigit():
            raise ValueError("mark %s: not %s ADDRESS" % (label, kind))
        arg = int(words[1])
    return {"utc": ms, "label": label, "kind": kind, "arg": arg}


def parse_mark(text):
    """Return the mark of ``UTC=LABEL`` (``--mark``); ValueError when malformed."""
    when, sep, label = text.partition("=")
    if not sep:
        raise ValueError("mark %s: not UTC=LABEL" % text)
    return mark(parse_time(when), label)


def read_marks(path):
    """Return the marks of file path, one ``UTC LABEL`` per line (blank
    lines and lines starting with ``#`` skipped); ValueError naming the
    file and line of a malformed one."""
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        raise ValueError("%s: cannot read" % path) from None
    out = []
    lines = text.split("\n")
    for k in range(len(lines)):
        line = lines[k].strip()
        if not line or line.startswith("#"):
            continue
        words = line.split(None, 1)
        try:
            if len(words) < 2 or "=" in words[0]:  # not --mark's UTC=LABEL
                raise ValueError("not UTC LABEL")
            out.append(mark(parse_time(words[0]), words[1]))
        except ValueError as e:
            raise ValueError("%s line %d: %s" % (path, k + 1, e)) from None
    return out


# --- Figures -----------------------------------------------------------------------------


def states(boots):
    """Return the states of a box's placed boots: [(UTC, (attached, parent,
    grounded))] at each change, (UTC, None) at each boot's last line (down
    or not placed after it). Attached and parent as the trace's ``st``
    (`_event`, `_head`); grounded from the ``grounded`` and ``ungrounded``
    events and the minute records' ``gnd``, never while detached."""
    out = []
    for boot in boots:
        s = DETACHED
        grounded = False
        last = None
        for ms, r in boot["lines"]:
            kind = r["k"]
            if kind == "boot":
                s = DETACHED
                grounded = False
            elif kind == "ev" and r.get("e") in ("grounded", "ungrounded"):
                grounded = r["e"] == "grounded"
            elif kind == "ev":
                new = _event(s, r)
                if new is not None:
                    s = new
            elif kind == "min":
                s = _head(s, r)
                if "gnd" in r:
                    grounded = bool(r["gnd"])
            grounded = grounded and s[4]
            now = (s[4], s[2], grounded)
            if now != last:
                out.append((ms, now))
                last = now
        out.append((boot["lines"][-1][0], None))
    return out


def _figures(field):
    # The states, reports, period and minute of field (`Field`).
    gaps = []
    others = [a for a in sorted(field.boots) if a != survey.GATEWAY]
    order = ([survey.GATEWAY] if survey.GATEWAY in field.boots else []) + others
    for address in order:
        field.states[address] = states(field.boots[address])
        for boot in field.boots[address]:
            first_line = boot["lines"][0][1]
            if field.period is None and not boot["cut"] and first_line.get("presence_s"):
                field.period = first_line["presence_s"] * 1000
            before = None
            for ms, r in boot["lines"]:
                if r["k"] == "min":
                    if before is not None:
                        gaps.append(r["t"] - before)
                    before = r["t"]
                elif r["k"] == "rp" and address == survey.GATEWAY:
                    field.reports.append((ms, r.get("o"), r.get("par")))
    if gaps:
        gaps.sort()
        field.minute = gaps[len(gaps) // 2]


def state_at(box_states, ms):
    """Return the state (`states`) in effect at UTC ms, None before the
    first or after a boot's last line."""
    found = None
    for at, s in box_states:
        if at > ms:
            break
        found = s
    return found


def first(box_states, start, test):
    """Return the UTC of the first time at or after start when the state
    (`states`) passes test(state), start when the state then does; None
    when the box is down at start or goes down first."""
    k = 0
    while k < len(box_states) and box_states[k][0] <= start:
        k += 1
    if k:
        s = box_states[k - 1][1]
        if s is None:
            return None
        if test(s):
            return start
    for at, s in box_states[k:]:
        if s is None:
            return None
        if test(s):
            return at
    return None


def parent_at(field, address, ms):
    """Return (known, parent) of address at UTC ms: by its states when it
    has a journal (parent None: detached; not known: not placed then),
    else by the gateway's last presence report of it at or before ms."""
    if address in field.boards:
        s = state_at(field.states.get(address, ()), ms)
        if s is None:
            return False, None
        return True, (s[1] if s[0] else None)
    found = (False, None)
    for at, origin, parent in field.reports:
        if at > ms:
            break
        if origin == address:
            found = (True, parent)
    return found


def hops(field, address, ms):
    """Return the hops of node address to the gateway at UTC ms along the
    parent chain (`parent_at`) as text: "k"; "≥k" when the chain breaks (a
    box on it detached, not placed then or unknown, or a loop); "detached",
    or "-" when address is not placed then."""
    known, parent = parent_at(field, address, ms)
    if not known:
        return "-"
    if parent is None:
        return "detached"
    k = 1
    seen = {address: True}
    while parent != survey.GATEWAY:
        if parent in seen:
            return "≥%d" % (k + 1)
        seen[parent] = True
        known, parent = parent_at(field, parent, ms)
        if not known or parent is None:
            return "≥%d" % (k + 1)
        k += 1
    return "%d" % k


def _lines(field, address, lo, hi):
    # The placed lines [UTC, record] of a box within [lo, hi].
    out = []
    for boot in field.boots.get(address, ()):
        for line in boot["lines"]:
            if lo <= line[0] <= hi:
                out.append(line)
    return out


def _count(field, address, event, lo, hi, port=None):
    # The ``ev`` lines of event of a box within [lo, hi] (of port, when given).
    n = 0
    for _, r in _lines(field, address, lo, hi):
        if r["k"] == "ev" and r.get("e") == event and (port is None or r.get("port") == port):
            n += 1
    return n


def _unversioned(r):
    # Whether minute record r has no version yet (``seq`` null, `_head`).
    return "seq" in r and r["seq"] is None


def _version(boot, last=False):
    # The DODAG version of the gateway's boot: of its minute records with a
    # version, the first (the last when last); None without one.
    found = None
    for _, r in boot["lines"]:
        if r["k"] == "min" and r.get("ver") is not None and not _unversioned(r):
            found = r["ver"]
            if not last:
                break
    return found


def settled(boots, back, stop, version):
    """Return (after, at) in UTC of a node's settling after the gateway's
    return at back: its first minute record from back on (up to stop, None:
    no bound) attached, grounded and on version (attached, it has a
    sequence), the previous minute or boot record of its boot (back when
    earlier); None when none."""
    for boot in boots:
        before = None
        for ms, r in boot["lines"]:
            if r["k"] not in ("min", "boot"):
                continue
            if stop is not None and ms > stop:
                return None
            ok = r.get("att") and r.get("gnd") and r.get("ver") == version
            if r["k"] == "min" and ms >= back and ok:
                return (back if before is None or before < back else before), ms
            before = ms
    return None


def delivered(boot, node):
    """Return (after, at) in UTC of the gateway's first minute record of
    boot whose row of node counts a test message received, the previous one
    (or the boot's first line) after; None when none."""
    before = boot["lines"][0][0]
    for ms, r in boot["lines"]:
        if r["k"] != "min":
            continue
        tt = r.get("tt")
        for row in (tt.get("o") if isinstance(tt, dict) else None) or ():
            if row[0] == node and (row[RECEIVED] or 0) > 0:
                return before, ms
        before = ms
    return None


def _heard(field, address, start, stop):
    # (start, end) UTC of the last minute record window of another box whose
    # neighbour row of address counted more frames, ending within [start,
    # stop) (stop None: no bound); None when none did.
    found = None
    for other in sorted(field.boots):
        if other == address:
            continue
        for boot in field.boots[other]:
            before = None if boot["cut"] else boot["lines"][0][0]
            frames = 0
            for ms, r in boot["lines"]:
                if r["k"] != "min":
                    continue
                for row in r.get("nb") or ():
                    if row[0] == address and len(row) > FRAMES:
                        now = row[FRAMES] or 0
                        late = ms >= start and (stop is None or ms < stop)
                        if before is not None and now > frames and late:
                            if found is None or ms > found[1]:
                                found = (before, ms)
                        frames = now
                before = ms
    return found


def _sending(boot, period):
    # The node's sending period over boot (ms): the shorter of period and the
    # mean interval of its test messages (its minute records' ``tt``); None
    # when neither is known.
    ends = []
    for ms, r in boot["lines"]:
        tt = r.get("tt") if r["k"] == "min" else None
        if isinstance(tt, dict) and tt.get("n"):
            ends = [ends[0] if ends else (ms, tt["n"]), (ms, tt["n"])]
    if ends and ends[1][1] > ends[0][1]:
        mean = (ends[1][0] - ends[0][0]) // (ends[1][1] - ends[0][1])
        if period is None or mean < period:
            return mean
    return period


def offs(field):
    """Return the switch-offs of nodes, by time: [{``n`` the address,
    ``lo``, ``hi`` (UTC bounds of T_off, hi None: no upper bound), ``how``
    ("mark", else the boot's end, `place`), ``last`` (the last line of its
    boot, of a mark the box's boot up then; None without one), and
    ``frame``, the end of its last frame heard, when the capture placed
    T_off}] (module documentation)."""
    found = {}  # (address, boot index or -1 - mark index) -> switch-off
    for address in sorted(field.boots):
        boots = field.boots[address]
        for k in range(len(boots) if address != survey.GATEWAY else 0):
            if boots[k]["end"] is not None:
                continue
            boot = boots[k]
            last = boot["lines"][-1][0]
            stop = boots[k + 1]["lines"][0][0] if k + 1 < len(boots) else None
            lo, hi = last, None
            period = _sending(boot, field.period)
            frame = last_frame(field, address, boot["lines"][0][0], stop)
            if frame is not None and (period is None or frame[1] + period > field.heard.hi):
                frame = None  # the capture ended before the box's next frame was due
            if frame is not None:
                window = (frame[1], frame[1])  # its last frame heard ends
            else:
                window = _heard(field, address, boot["lines"][0][0], stop)
            if window is not None:
                lo = max(last, window[0])
                if period is not None and window[1] + period >= lo:
                    hi = window[1] + period
            off = {"n": address, "lo": lo, "hi": hi, "how": boot["how"], "last": last}
            if frame is not None:
                off["frame"] = frame[1]
            found[(address, k)] = off
    for j in range(len(field.marks)):
        m = field.marks[j]
        if m["kind"] != "off" or m["arg"] == survey.GATEWAY:
            continue
        boots = field.boots.get(m["arg"], ())
        current = -1  # the box's boot up at the mark: the last one started by then
        for k in range(len(boots)):
            if boots[k]["lines"][0][0] <= m["utc"]:
                current = k
        key = (m["arg"], current) if (m["arg"], current) in found else (m["arg"], -1 - j)
        last = boots[current]["lines"][-1][0] if current >= 0 else None
        found[key] = {"n": m["arg"], "lo": m["utc"], "hi": m["utc"], "how": "mark", "last": last}
    keys = sorted(found, key=lambda key: (found[key]["lo"], key))
    return [found[key] for key in keys]


def _back(field, address, after):
    # UTC of the box's return after a switch-off at after: its next placed
    # boot or ``on`` mark, the earlier; None without one.
    times = [b["lines"][0][0] for b in field.boots.get(address, ()) if b["lines"][0][0] > after]
    for m in field.marks:
        if m["kind"] == "on" and m["arg"] == address and m["utc"] > after:
            times.append(m["utc"])
    return min(times) if times else None


def increase(boots, get, lo=None, hi=None):
    """Return {name: increase} over [lo, hi] (UTC, None: unbounded) of the
    totals since boot that get(minute record) reads ({name: total}, None
    when the record has none), summed over boots (placed boots of one box):
    per boot, the totals of its last minute record having some at or before
    hi minus those at or before lo (none before its first; a boot whose
    boot record was removed: its first record's, the baseline)."""
    out = {}
    for boot in boots:
        first = base = end = None
        for ms, r in boot["lines"]:
            v = get(r) if r["k"] == "min" else None
            if v is None:
                continue
            if first is None:
                first = v
            if lo is not None and ms <= lo:
                base = v
            if hi is None or ms <= hi:
                end = v
        if end is None:
            continue
        if base is None and boot["cut"]:
            base = first
        for name in end:
            out[name] = out.get(name, 0) + end[name] - (base or {}).get(name, 0)
    return out


def row_of(node):
    """Return the get of `increase` reading the gateway's test traffic row of
    node: {name: total} of `DELIVERY`."""

    def get(r):
        tt = r.get("tt")
        for row in (tt.get("o") if isinstance(tt, dict) else None) or ():
            if row[0] == node:
                return dict([(name, row[k] or 0) for name, k in DELIVERY])
        return None

    return get


def sent(r):
    """The get of `increase` reading a node's test traffic (``tt``):
    ``submitted``, ``accepted``, ``refused R`` and ``failed R`` per reason R."""
    tt = r.get("tt")
    if not isinstance(tt, dict) or "n" not in tt:
        return None
    out = {"submitted": tt["n"], "accepted": tt["ok"]}
    for key, word in (("ref", "refused"), ("fail", "failed")):
        for reason, n in tt.get(key) or ():
            out["%s %s" % (word, reason)] = n
    return out


def lost(r):
    """The get of `increase` reading the gateway's test traffic lost
    (``tt``: ``mal`` malformed, ``q`` queue overflows, ``ovf`` beyond the
    node bound)."""
    tt = r.get("tt")
    if not isinstance(tt, dict) or "o" not in tt:
        return None
    return {"mal": tt.get("mal", 0), "q": tt.get("q", 0), "ovf": tt.get("ovf", 0)}


def duty_counters(r):
    """The get of `increase` reading the duty-cycle counters of the link
    (``dw`` waits, ``ddr`` drops)."""
    link = r.get("link")
    if not isinstance(link, dict):
        return None
    return {"dw": link.get("dw") or 0, "ddr": link.get("ddr") or 0}


def latency(boots):
    """Return {node: (samples, periods, median of the period medians,
    highest p90, highest maximum; ms)} of the gateway's placed boots: its
    rows' latency above the best case, per period of the minute record
    (``tools/journal_summary.py``, `journal_summary.traffic`)."""
    merged = {}
    for boot in boots:
        found = journal_summary.traffic([r for _, r in boot["lines"] if r["k"] == "min"])
        nodes = found.get("gateway") if found is not None else None
        for node in sorted(nodes or ()):
            got = nodes[node]
            m = merged.setdefault(node, {"samples": 0, "medians": [], "p90s": [], "maxima": []})
            m["samples"] += got["samples"]
            for key in ("medians", "p90s", "maxima"):
                m[key] += got[key]
    out = {}
    for node in merged:
        m = merged[node]
        if m["medians"]:
            median = journal_summary._median(m["medians"])
            out[node] = (m["samples"], len(m["medians"]), median, max(m["p90s"]), max(m["maxima"]))
    return out


def _last_presence(field, address, before):
    # UTC of the gateway's last presence report of address up to before
    # (None: no bound), None without one.
    found = None
    for at, origin, _ in field.reports:
        if before is not None and at > before:
            break
        if origin == address:
            found = at
    return found


def _frames(field, address, lo, hi):
    # The frames (`Heard`) of address the capture holds starting within [lo,
    # hi) (hi None: no bound), by start; none without a capture.
    if field.heard is None:
        return []
    frames = field.heard.frames.get(address, ())
    return [f for f in frames if f[0] >= lo and (hi is None or f[0] < hi)]


def first_frame(field, address, lo, hi, version):
    """Return (start, end) in UTC of the first frame of address the capture
    holds starting within [lo, hi) (hi None: no bound) with DODAG version
    version in its header; None without one."""
    for start, end, v in _frames(field, address, lo, hi):
        if v == version:
            return start, end
    return None


def last_frame(field, address, lo, hi):
    """Return (start, end) in UTC of the last frame of address the capture
    holds starting within [lo, hi) (hi None: no bound); None without one."""
    frames = _frames(field, address, lo, hi)
    return frames[-1][:2] if frames else None


def frames_sent(field, address):
    """Return (heard, sent) of box address over the capture's span: per
    placed boot, sent the increase of its frames sent (the link's ``tf``)
    from its first minute record (its boot record, 0 then) to its last
    within the capture's first and last records, heard its frames the
    capture holds starting within the same times; None without a capture or
    without two such records."""
    h = field.heard
    if h is None or h.lo is None:
        return None
    found = None
    for boot in field.boots.get(address, ()):
        points = [] if boot["cut"] else [(boot["lines"][0][0], 0)]
        for ms, r in boot["lines"]:
            link = r.get("link") if r["k"] == "min" else None
            if isinstance(link, dict) and link.get("tf") is not None:
                points.append((ms, link["tf"]))
        points = [p for p in points if h.lo <= p[0] <= h.hi]
        if len(points) < 2:
            continue
        (a, before), (b, after) = points[0], points[-1]
        heard = len([f for f in h.frames.get(address, ()) if a < f[0] <= b])
        found = found or [0, 0]
        found[0] += heard
        found[1] += after - before
    return None if found is None else tuple(found)


def _upto(frames, ms):
    # The number of frames (by start) starting at or before ms.
    lo, hi = 0, len(frames)
    while lo < hi:
        mid = (lo + hi) // 2
        if frames[mid][0] <= ms:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _window_starts(boots):
    # UTC of the boots of a box that start its duty-cycle window afresh: the
    # first placed, a power-on, one whose boot record is lost or that follows
    # boots not placed (their causes unknown).
    out = []
    for k in range(len(boots)):
        boot = boots[k]
        reset = None if boot["cut"] else boot["lines"][0][1].get("reset")
        if k == 0 or reset in (None, "power") or boots[k - 1]["unplaced"]:
            out.append(boot["lines"][0][0])
    return out


def airtime_margins(field, address):
    """Return (minute records, worst margin, its UTC, below) of box address
    against the capture: per minute record with ``dc`` within the capture's
    span, at U, ``dc`` minus the time on air of the box's frames heard
    starting within [max(U - window, S) + `EDGE_MS`, U - `EDGE_MS`] (window:
    the profile's, which ``dc`` holds at least; S: the last start of the
    window before U, `_window_starts`); below: the records whose margin is
    under 0 (none expected); None without a capture or without such a record."""
    h = field.heard
    if h is None or h.lo is None:
        return None
    boots = field.boots.get(address, ())
    starts = _window_starts(boots)
    window = field.profile.window_ms()
    frames = h.frames.get(address, ())
    sums = [0]  # sums[k]: the time on air of the frames before the k-th
    for start, end, _ in frames:
        sums.append(sums[-1] + end - start)
    count = below = 0
    worst = None
    for boot in boots:
        for ms, r in boot["lines"]:
            if r["k"] != "min" or r.get("dc") is None or not h.lo <= ms <= h.hi:
                continue
            begin = max([ms - window] + [s for s in starts if s <= ms]) + EDGE_MS
            air = sums[_upto(frames, ms - EDGE_MS)] - sums[_upto(frames, begin - 1)]
            margin = r["dc"] - air
            count += 1
            below += margin < 0
            if worst is None or margin < worst[0]:
                worst = (margin, ms)
    return None if worst is None else (count, worst[0], worst[1], below)


# --- Report ------------------------------------------------------------------------------


def _label(address, boards):
    return "%s (%s)" % (boards[address]["name"], address)


def _span(ms):
    s = ms // 1000
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)


def inputs(field):
    """Return the lines of the inputs' section: per box, its boots placed
    and left out per reason, its lines placed and skipped."""
    head = "| box | boots | placed | " + " | ".join(REASONS) + " | lines placed | lines skipped |"
    lines = [head, "|" + "---|" * (head.count("|") - 1)]
    for address in sorted(field.counts):
        c = field.counts[address]
        cells = [_label(address, field.boards), c["boots"], c["placed"]]
        cells += [c[reason] for reason in REASONS]
        cells += [c["lines"], field.boards[address]["bad"]]
        lines.append("| " + " | ".join(["%s" % cell for cell in cells]) + " |")
    lines.extend(
        [
            "",
            "Left out: other address (the board's boots under another address, its journal"
            " kept across a configuration); safe mode (the boot's only line); other network"
            " (a key fingerprint other than the gateway's); no anchor (no RTC time, page or"
            " gateway offset); outside --from/--to. Lines skipped: truncated or malformed.",
        ]
    )
    return lines


def clocks(field):
    """Return the lines of the clocks' section (`survey.clock_lines`)."""
    return survey.clock_lines(field.boards)


def _clock(ms):
    # hh:mm:ss of UTC ms.
    return utc.text(ms)[11:19]


def _when(field, ms):
    return "%s (t %.1f s)" % (_clock(ms), (ms - field.utc0) / 1000)


def _seconds(ms):
    return ("%d s" % (ms // 1000)) if ms % 1000 == 0 else ("%.1f s" % (ms / 1000))


def _interval(lo, hi, unit=1000):
    # The interval [lo, hi] (ms) in s (unit 1000) or in P (unit the period):
    # "a to b", "a" when both read the same.
    a = "%.1f" % (lo / unit)
    b = "%.1f" % (hi / unit)
    return a if a == b else a + " to " + b


def _after(ms, base):
    return "-" if ms is None else "%.1f" % ((ms - base) / 1000)


def _since(ms, lo, hi):
    # The time from a switch-off within [lo, hi] (hi None: no upper bound) to ms.
    if ms is None:
        return "-"
    if hi is None:
        return "≤ %.1f" % ((ms - lo) / 1000)
    return _interval(ms - hi, ms - lo)


def _resolution(field):
    r = "R unknown" if field.minute is None else "R = " + _seconds(field.minute)
    p = "P unknown" if field.period is None else "P = " + _seconds(field.period)
    return (
        "Times: events polled once a second, minute records every R (%s, their median"
        " spacing); %s, the gateway's presence period." % (r, p)
    )


def mark_lines(field):
    """Return the lines of the marks' section: each mark's UTC, trace time
    ("outside" the trace's span: not in the trace) and label."""
    if not field.marks:
        return ["No marks."]
    lines = ["| UTC | t (s) | label |", "|---|---|---|"]
    for m in field.marks:
        t = "outside"
        if field.utc0 is not None and field.utc0 <= m["utc"] <= field.last:
            t = "%.1f" % ((m["utc"] - field.utc0) / 1000)
        lines.append("| %s | %s | %s |" % (utc.text(m["utc"]), t, m["label"]))
    return lines


def formation(field):
    """Return the lines of the formation's section (module documentation)."""
    gateway = [b for b in field.boots.get(survey.GATEWAY, ()) if not b["cut"]]
    t0 = gateway[0]["lines"][0][0] if gateway else None
    lines = [_resolution(field), ""]
    if t0 is None:
        lines.append("T0: no boot record of the gateway placed; joins from each node's boot.")
    else:
        lines.append("T0: the gateway's first placed boot record, %s." % _when(field, t0))
    rows = []
    up = []  # (box, attached, grounded) of the nodes up at T0
    for address in sorted(field.boots):
        if address == survey.GATEWAY:
            continue
        box_states = field.states[address]
        for boot in field.boots[address]:
            start = boot["lines"][0][0]
            if boot["cut"] or (t0 is not None and boot["lines"][-1][0] < t0):
                continue
            base = start if t0 is None else max(t0, start)
            attached = first(box_states, base, lambda s: s[0])
            grounded = first(box_states, base, lambda s: s[2])
            cells = [_label(address, field.boards), boot["b"], _clock(start)]
            cells += ["T0" if base == t0 else "its boot", _after(attached, base)]
            cells += [
                _after(grounded, base),
                "-" if attached is None else hops(field, address, attached),
            ]
            rows.append("| " + " | ".join(["%s" % c for c in cells]) + " |")
            if t0 is not None and start <= t0:
                up.append((address, attached, grounded))
    if t0 is not None and not up:
        lines.extend(["", "No node up at T0: no network formation."])
    elif up:
        names = ", ".join([_label(a, field.boards) for a, _, _ in up])
        times = []
        for k in (1, 2):
            got = [row[k] for row in up]
            times.append("never" if None in got else "%.1f s" % ((max(got) - t0) / 1000))
        lines.extend(
            [
                "",
                "Network formation, the last join among the nodes up at T0 (%s): attached %s,"
                " grounded %s after T0." % (names, times[0], times[1]),
            ]
        )
    if rows:
        lines.extend(
            [
                "",
                "| box | boot | up (UTC) | from | attached (s) | grounded (s) | hops |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        lines.extend(rows)
    phases = [m for m in field.marks if m["kind"] == "phase"]
    nodes = [a for a in sorted(field.boards) if a != survey.GATEWAY]
    lines.append("")
    if not phases or not field.records or not nodes:
        lines.append("Hops per phase: no phase mark.")
        return lines
    lines.append(
        "Hops at the end of each phase (≥k: the parent chain broken: a box on it detached,"
        " not placed then or unknown):"
    )
    head = "| phase | end (UTC) | " + " | ".join([_label(a, field.boards) for a in nodes]) + " |"
    lines.extend(["", head, "|" + "---|" * (len(nodes) + 2)])
    for k in range(len(phases)):
        end = phases[k + 1]["utc"] if k + 1 < len(phases) else field.last
        cells = [phases[k]["arg"], _clock(end)] + [hops(field, a, end) for a in nodes]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def _off_mark(field, address, after, until):
    # UTC of the last ``off`` mark of address within (after, until], None without one.
    found = None
    for m in field.marks:
        if m["kind"] == "off" and m["arg"] == address and after < m["utc"] <= until:
            found = m["utc"]
    return found


def restarts(field):
    """Return the lines of the gateway restarts' section (module documentation)."""
    gateway = field.boots.get(survey.GATEWAY, [])
    returns = [k for k in range(len(gateway)) if not gateway[k]["cut"]][1:]
    if not returns:
        return ["No gateway restart."]
    lines = [
        _resolution(field)
        + " Settled: the node's first minute record attached, grounded and on the"
        " gateway's new version (the simulator's RootReboot), after its previous one;"
        " its bound, the worst of 500 simulated seeds, by its state at the return:"
        " %.1f P attached (a short restart), %.1f P detached (a long one, beyond the"
        " nodes' silence limit), ? not placed then. The restart short, long or mixed by"
        " its nodes; its reset cause for information only (the RST button reads as a"
        " power-on, like a power cut). Delivered: the gateway's first minute record"
        " counting a test message of the node, after its previous one. Test messages"
        " failed from %d P before to %d P after the return, detaches in the %d P after it."
        % (SHORT_BOUND, LONG_BOUND, FAILS_BEFORE, FAILS_AFTER, DETACHES_AFTER)
    ]
    if field.heard is not None:
        lines[0] += (
            " First frame: the node's first frame heard carrying the gateway's new version, its"
            " start (the capture's times: the sniffer's clock, Capture comparison)."
        )
    for k in returns:
        boot = gateway[k]
        back = boot["lines"][0][0]
        record = boot["lines"][0][1]
        period = record["presence_s"] * 1000 if record.get("presence_s") else field.period
        stop = gateway[k + 1]["lines"][0][0] if k + 1 < len(gateway) else None
        new = _version(boot)
        old = _version(gateway[k - 1], True)
        rows = []
        kinds = []
        for address in sorted(field.boots):
            if address == survey.GATEWAY or period is None:
                continue
            lo = back - FAILS_BEFORE * period
            hi = back + FAILS_AFTER * period
            if not _lines(field, address, lo, hi):
                continue
            s = state_at(field.states[address], back)
            bound = None
            if s is not None:
                kind, bound = ("short", SHORT_BOUND) if s[0] else ("long", LONG_BOUND)
                if kind not in kinds:
                    kinds.append(kind)
            cells = [
                _label(address, field.boards),
                "-" if s is None else ("yes" if s[0] else "no"),
                "?" if bound is None else "%.1f (%s)" % (bound, kind),
            ]
            got = None if new is None else settled(field.boots[address], back, stop, new)
            if got is None:
                cells += ["not seen", "-", "-"]
            else:
                a, b = got[0] - back, got[1] - back
                within = "-"
                if bound is not None:
                    within = (
                        "yes" if b <= bound * period else ("no" if a > bound * period else "?")
                    )
                cells += [_interval(a, b), _interval(a, b, period), within]
            got = delivered(boot, address)
            cells.append("-" if got is None else _interval(got[0] - back, got[1] - back))
            cells.append(_count(field, address, "fail", lo, hi, traffic.PORT))
            cells.append(_count(field, address, "detach", back, back + DETACHES_AFTER * period))
            if field.heard is not None:
                got = None if new is None else first_frame(field, address, back, stop, new)
                cells.append(
                    "-"
                    if got is None
                    else "%.1f (%.2f P)" % ((got[0] - back) / 1000, (got[0] - back) / period)
                )
            rows.append("| " + " | ".join(["%s" % c for c in cells]) + " |")
        kind = "mixed" if len(kinds) > 1 else (kinds[0] if kinds else None)
        mark = _off_mark(field, survey.GATEWAY, gateway[k - 1]["lines"][0][0], back)
        lines.extend(
            [
                "",
                "Boot %s of the gateway at %s%s: %s, reset %s; version %s to %s."
                % (
                    boot["b"],
                    _when(field, back),
                    "" if mark is None else ", %s after the off mark" % _seconds(back - mark),
                    "restart, no node placed then" if kind is None else kind + " restart",
                    record.get("reset"),
                    "-" if old is None else old,
                    "-" if new is None else new,
                ),
            ]
        )
        if rows:
            head = (
                "| box | attached at return | bound (P) | settled (s) | settled (P)"
                " | within bound | delivered (s) | test messages failed | detaches |"
            )
            if field.heard is not None:
                head += " first frame (s) |"
            lines.extend(["", head, "|" + "---|" * (head.count("|") - 1)])
            lines.extend(rows)
    return lines


def switch_offs(field):
    """Return the lines of the switch-offs' section (module documentation)."""
    found = offs(field)
    if not found:
        return ["No switch-off."]
    period = field.period
    lines = [
        _resolution(field)
        + " T_off: an off mark, else inferred from the box's last line and the last"
        ' minute record of another box hearing its frames; times from T_off in s, "a to'
        ' b" over its interval, "≤ b" without upper end. Alarms: the gateway\'s late and'
        " silent states of the box, %.1f P and %.1f P after its last presence received."
        % (OK_HALVES / 2, LATE_HALVES / 2)
    ]
    if field.heard is not None:
        lines[0] += (
            " With the capture, T_off without mark: from the end of the box's last frame heard"
            " (or its last line, the later) to one sending period after it, when the capture"
            " goes on beyond that (the capture's times: the sniffer's clock)."
        )
    for off in found:
        x, lo, hi = off["n"], off["lo"], off["hi"]
        name = _label(x, field.boards) if x in field.boards else "box %s" % x
        how = off["how"] + ("; its last frame heard" if "frame" in off else "")
        if off["how"] == "mark":
            head = "%s off at %s (mark" % (name, _when(field, lo))
            if off["last"] is not None and off["last"] > lo:  # the journal says otherwise
                head += ", its journal going on to " + _clock(off["last"])
            head += ")"
        elif hi is None:
            head = "%s off after %s (no end line, %s)" % (name, _when(field, lo), how)
        else:
            head = "%s off between %s and %s (no end line, %s)" % (
                name,
                _when(field, lo),
                _clock(hi),
                how,
            )
        back = _back(field, x, lo)
        presence = _last_presence(field, x, back)
        if presence is None or period is None:
            head += "; no presence of it received"
        else:
            head += "; the gateway's alarms: late %s, silent %s (its last presence %s)" % (
                _since(presence + OK_HALVES * period // 2, lo, hi),
                _since(presence + LATE_HALVES * period // 2, lo, hi),
                _clock(presence),
            )
        lines.extend(["", head + "."])
        rows = []
        for y in sorted(field.boards):
            box_states = field.states.get(y, ())
            s = state_at(box_states, lo)
            if y in (x, survey.GATEWAY) or s is None or not s[0] or s[1] != x:
                continue
            left = first(box_states, lo, lambda st, x=x: not st[0] or st[1] != x)
            attached = grounded = None
            if left is not None:
                attached = first(box_states, left, lambda st, x=x: st[0] and st[1] != x)
                grounded = first(box_states, left, lambda st, x=x: st[2] and st[1] != x)
            again = grounded if grounded is not None else attached
            parent = "-" if again is None else state_at(box_states, again)[1]
            end = back if back is not None else field.last
            if grounded is not None and period is not None:
                end = grounded + HOLD * period
            cells = [_label(y, field.boards), _since(left, lo, hi), _since(attached, lo, hi)]
            cells += [_since(grounded, lo, hi), parent]
            cells.append(_count(field, y, "fail", lo, end, traffic.PORT))
            rows.append("| " + " | ".join(["%s" % c for c in cells]) + " |")
        if not rows:
            lines.extend(["", "No child of it then."])
            continue
        lines.extend(
            [
                "",
                "| child | left it (s) | attached elsewhere (s) | grounded elsewhere (s)"
                " | new parent | test messages failed |",
                "|---|---|---|---|---|---|",
            ]
        )
        lines.extend(rows)
    return lines


def _name(field, address):
    return _label(address, field.boards) if address in field.boards else "box %s" % address


def _cells(cells):
    return "| " + " | ".join(["%s" % c for c in cells]) + " |"


def _reasons(totals, word):
    # "n (reason xk, ...)" of the totals of `sent` named word R, "0" without.
    pairs = []
    for key in sorted(totals):
        if key.startswith(word + " ") and totals[key]:
            pairs.append((key[len(word) + 1 :], totals[key]))
    n = sum([pair[1] for pair in pairs])
    return "%d (%s)" % (n, journal_summary._reasons(pairs)) if pairs else "0"


def delivery(field):
    """Return the lines of the delivery's section (module documentation)."""
    gateway = field.boots.get(survey.GATEWAY, [])
    nodes = {}
    for boot in gateway:
        for _, r in boot["lines"]:
            tt = r.get("tt") if r["k"] == "min" else None
            for row in (tt.get("o") if isinstance(tt, dict) else None) or ():
                nodes[row[0]] = True
    sides = {}  # node -> its own totals (`sent`), when it has some
    for address in sorted(field.boots):
        if address != survey.GATEWAY:
            got = increase(field.boots[address], sent)
            if got:
                sides[address] = got
                nodes[address] = True
    if not nodes:
        return ["No test traffic."]
    phases = [m for m in field.marks if m["kind"] == "phase"]
    lines = [
        "Gateway side (its rows, ``sily.traffic``): totals since each of its boots, summed"
        " over its placed boots; expected: the span of the numbers received (lowest to"
        " highest) of each node boot; late: too far behind to tell, not received; stale:"
        " of an older node boot, ignored; node boots: seen per gateway boot, summed. A"
        " phase's: the increase between the gateway's last minute records at or before"
        " its start and its end (R).",
        "",
        "| box | phase | received | expected | share | duplicates | reordered | late | stale"
        " | node boots |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    totals = {}
    for node in sorted(nodes):
        spans = []
        for k in range(len(phases)):
            end = phases[k + 1]["utc"] if k + 1 < len(phases) else field.last
            spans.append((phases[k]["arg"], phases[k]["utc"], end))
        spans.append(("all", None, None))
        for name, lo, hi in spans:
            got = increase(gateway, row_of(node), lo, hi)
            if name == "all":
                totals[node] = got
            if not got:
                continue
            share = "-"
            if got["expected"]:
                share = "%.1f %%" % (100 * got["received"] / got["expected"])
            cells = [_name(field, node), name, got["received"], got["expected"], share]
            lines.append(_cells(cells + [got[n] for n, _ in DELIVERY[2:]]))
    gone = increase(gateway, lost)
    if gone:
        lines.extend(
            [
                "",
                "Lost at the gateway: %d malformed, %d queue overflows, %d beyond its node bound."
                % (gone["mal"], gone["q"], gone["ovf"]),
            ]
        )
    lines.extend(
        [
            "",
            "Node side (its ``tt``): totals since each of its placed boots, summed; refused"
            " by the link, failed after acceptance, per reason (``sily.traffic``). Not seen"
            " by the gateway: submitted minus its expected, the messages before the first or"
            " after the last one received of a node boot, while the gateway was down or not"
            " placed, and stale ones. The node's totals are those of its last minute record"
            " journaled: its messages after it (up to R before a stop, up to the journal's"
            " sync period before a power cut) count at the gateway alone, possibly below 0.",
            "",
            "| box | submitted | accepted | refused | failed | not seen by the gateway |",
            "|---|---|---|---|---|---|",
        ]
    )
    for node in sorted(sides):
        own = sides[node]
        seen = totals.get(node)
        cells = [_name(field, node), own.get("submitted", 0), own.get("accepted", 0)]
        cells += [_reasons(own, "refused"), _reasons(own, "failed")]
        cells.append(own.get("submitted", 0) - seen["expected"] if seen else "-")
        lines.append(_cells(cells))
    lines.extend(
        [
            "",
            "Latency above the best case (``sily.traffic``: reception minus submission, minus"
            " its smallest over the last periods: queueing, access, retries and holding above"
            " the fastest delivery), per period of the gateway's minute record:",
            "",
            "| box | samples | periods | median of the period medians (ms) | highest p90 (ms)"
            " | max (ms) |",
            "|---|---|---|---|---|---|",
        ]
    )
    late = latency(gateway)
    for node in sorted(late):
        lines.append(_cells([_name(field, node)] + list(late[node])))
    return lines


def duty(field):
    """Return the lines of the duty cycle's section (module documentation)."""
    budget = field.profile.budget_ms()
    window = field.profile.window_ms()
    lines = [
        "dc: the minute record's ms on air in the duty-cycle window (``mesh.dutycycle``):"
        " the current bin of 60 s and the 60 before it, a frame counted from 60 to 61"
        " minutes, its computed time on air or its measured one when longer; kept across"
        " resets in RTC memory, cleared at power-on. Budget: the profile's, %d ms per %d s"
        " (priority 1; 80 %% and 60 %% of it for priorities 2 and 3). First hour: dc / t,"
        " the share of time on air, at the boot's last minute record within %d s of its"
        " boot (t: the board's clock); ≤ after a reset other than a power-on (the window"
        " may hold the previous boot's airtime). Waits: a ready queue waiting for the"
        " window to release airtime; drops: reports dropped for the allowance (0 expected)."
        % (budget, window // 1000, window // 1000),
        "",
        "| box | boot | reset | max dc (ms) | at (UTC) | of the budget | first hour | waits"
        " | drops |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for address in sorted(field.boots):
        for boot in field.boots[address]:
            top = rate = None
            for ms, r in boot["lines"]:
                if r["k"] != "min" or r.get("dc") is None:
                    continue
                if top is None or r["dc"] > top[0]:
                    top = (r["dc"], ms)
                if 0 < r["t"] <= window:
                    rate = 100 * r["dc"] / r["t"]
            if top is None:
                continue
            reset = boot["lines"][0][1].get("reset") if not boot["cut"] else None
            first_hour = "-"
            if rate is not None:
                first_hour = ("" if reset == "power" else "≤ ") + "%.2f %%" % rate
            counts = increase([boot], duty_counters)
            cells = [_label(address, field.boards), boot["b"], reset or "-", top[0]]
            cells += [_clock(top[1]), "%.1f %%" % (100 * top[0] / budget), first_hour]
            cells += [counts.get("dw", "-"), counts.get("ddr", "-")]
            lines.append(_cells(cells))
    return lines


def comparison(field):
    """Return the lines of the capture comparison's section (module
    documentation), None without a capture."""
    h = field.heard
    if h is None:
        return None
    merged = ", ".join(["%s %d" % (k, h.merged[k]) for k in sorted(h.merged)]) or "none"
    lines = [
        "Capture: %s. Its time 0: %s UTC (its %s), t %.1f s of the trace."
        % (
            h.label,
            utc.text(h.utc0),
            "header's utc0" if h.source == "header" else "label",
            (h.utc0 - field.utc0) / 1000,
        ),
        "Its records merged: %s; its states of boxes with journal left out: %d."
        % (merged, h.dropped),
    ]
    if h.lo is None:
        lines.append("No frame heard.")
        return lines
    lines[-1] += " Its span: %s to %s." % (_when(field, h.lo), _when(field, h.hi))
    others = [n for n in h.frames if n not in field.boards]
    if others:
        cells = ["%s (%d)" % (n, len(h.frames[n])) for n in sorted(others, key=str)]
        lines.append("Transmitters without journal (frames heard): %s." % ", ".join(cells))
    lines.extend(
        [
            "",
            "Times: the capture's are the sniffer's clock (its RTC, else the host's clock, at its"
            " start, then its crystal: some 90 ms an hour at 25 ppm), the journals' the gateway's"
            " (its RTC and anchors; the nodes through its clock offsets); their difference, the"
            " residual, is not measured here.",
            "",
            "Frames: per box and boot, those sent (the link's tf) from its first minute record (or"
            " boot record) to its last within the capture's span, against those heard starting"
            " between them; a frame near either end may count on one side only.",
            "",
            "| box | frames heard | frames sent | heard of sent |",
            "|---|---|---|---|",
        ]
    )
    for address in sorted(field.boards):
        got = frames_sent(field, address)
        if got is None:
            lines.append(_cells([_name(field, address), "-", "-", "-"]))
            continue
        share = "-" if not got[1] else "%.1f %%" % (100 * got[0] / got[1])
        lines.append(_cells([_name(field, address), got[0], got[1], share]))
    lines.extend(
        [
            "",
            "Duty cycle: per minute record with dc within the capture's span, at U, dc minus the"
            " time on air of the box's frames heard starting from %d s after the later of U - %d s"
            " and the start of its window (its first placed boot, a power-on, a boot whose cause"
            " is unknown) to %d s before U: at least 0 expected (dc holds at least the window"
            " before U, each frame's computed time on air or longer; the sniffer misses frames,"
            " never adds one). The worst margin, its time, the records below 0."
            % (EDGE_MS // 1000, field.profile.window_ms() // 1000, EDGE_MS // 1000),
            "",
            "| box | minute records | worst margin (ms) | at (UTC) | below 0 |",
            "|---|---|---|---|---|",
        ]
    )
    for address in sorted(field.boards):
        got = airtime_margins(field, address)
        if got is None:
            lines.append(_cells([_name(field, address), 0, "-", "-", "-"]))
            continue
        lines.append(_cells([_name(field, address), got[0], got[1], _clock(got[2]), got[3]]))
    return lines


# Sections of the report, in order: (title, function(`Field`) -> lines, None:
# no section); the figures' sections between the marks and the clocks.
SECTIONS = (
    ("Inputs", inputs),
    ("Marks", mark_lines),
    ("Formation and joins", formation),
    ("Gateway restarts", restarts),
    ("Switch-offs", switch_offs),
    ("Delivery, latency and losses", delivery),
    ("Duty cycle", duty),
    ("Capture comparison", comparison),
    ("Clocks", clocks),
)


def report(field, trace=None):
    """Return the lines (Markdown) of the report of field (`Field`); trace:
    the path of its trace file."""
    boxes = ", ".join([_label(a, field.boards) for a in sorted(field.boards)])
    lines = ["# Field analysis", "", "Journals of %s." % boxes]
    if field.records:
        kinds = {}
        for rec in field.records[1:-1]:
            kinds[rec["k"]] = kinds.get(rec["k"], 0) + 1
        lines.append(
            "Trace%s: %d records from %s UTC (time 0) to %s UTC (%s): %s."
            % (
                "" if trace is None else " " + trace,
                len(field.records),
                utc.text(field.utc0),
                utc.text(field.last),
                _span(field.last - field.utc0),
                ", ".join(["%s %d" % (k, kinds[k]) for k in sorted(kinds)]),
            )
        )
    else:
        lines.append("No boot placed: no trace.")
    for title, section in SECTIONS:
        body = section(field)
        if body is None:
            continue
        lines.extend(["", "## " + title])
        if body and body[0]:
            lines.append("")
        lines.extend(body)
    return lines


# --- Command line ------------------------------------------------------------------------


def options(args):
    """Return (options, journal directories) of the arguments (``--mark``: a
    list of `mark`); ValueError on a mistake."""
    opts = {"--network": None, "--marks": None, "--from": None, "--to": None, "--out": OUT}
    opts["--capture"] = None
    opts["--mark"] = []
    dirs = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in opts:
            if i + 1 >= len(args):
                raise ValueError("%s without value" % a)
            value = args[i + 1]
            i += 2
            if a in ("--from", "--to"):
                value = parse_time(value)
            if a == "--mark":
                opts[a].append(parse_mark(value))
            else:
                opts[a] = value
            continue
        if a.startswith("--"):
            raise ValueError("unknown option %s" % a)
        dirs.append(a)
        i += 1
    if opts["--from"] is not None and opts["--to"] is not None and opts["--from"] > opts["--to"]:
        raise ValueError("--from after --to")
    if not dirs:
        raise ValueError("no journal directory")
    return opts, dirs


def network_profile(path):
    """Return the regional profile of the network file path (None: the default)."""
    ident = profiles.EU_869
    if path is not None:
        try:
            with open(path) as f:
                network = json.loads(f.read())
        except OSError:
            raise ValueError("%s: cannot read" % path) from None
        except ValueError:
            raise ValueError("%s: not valid JSON" % path) from None
        if not isinstance(network, dict):
            raise ValueError("%s: not a network file" % path)
        ident = network.get("profile", ident)
    found = profiles.get(ident) if type(ident) is int else None
    if found is None:
        raise ValueError("%s: profile %s unknown" % (path, ident))
    return found


def _mkdirs(path):
    parts = path.split("/")
    for k in range(1, len(parts) + 1):
        name = "/".join(parts[:k])
        if name:
            try:
                os.mkdir(name)
            except OSError:
                pass  # exists


def _write(path, lines):
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def main(argv, echo=print):
    try:
        opts, dirs = options(argv[1:])
    except ValueError as e:
        echo("field: %s" % e)
        echo(USAGE)
        return 2
    try:
        profile = network_profile(opts["--network"])
        marks = opts["--mark"] + (read_marks(opts["--marks"]) if opts["--marks"] else [])
        capture = read_capture(opts["--capture"]) if opts["--capture"] else None
        boards = survey.load_boards(dirs)
    except ValueError as e:
        echo("field: %s" % e)
        return 1
    field = build(boards, profile, opts["--from"], opts["--to"], marks, capture)
    out = opts["--out"]
    trace = out + "/field.jsonl"
    lines = report(field, trace if field.records else None)
    try:
        _mkdirs(out)
        if field.records:
            with open(trace, "w") as f:
                write_trace(field.records, f)
        _write(out + "/field.md", lines)
    except OSError:
        echo("field: %s: cannot write" % out)
        return 1
    for line in lines:
        echo(line)
    return 0 if field.records else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
