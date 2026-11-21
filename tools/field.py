#!/usr/bin/env python3
"""Field analysis: the journals of several boxes as one trace, and a report.

    tools/field.py [--network NETWORK] [--from UTC] [--to UTC] [--out DIR] JOURNAL_DIR...

Runs on CPython 3 and on the MicroPython unix port: nothing of
``mesh.link``, ``sim`` or ``tools/capture.py`` is imported (their AES is
MicroPython's). Inputs:

- JOURNAL_DIR: the field journal of one box as ``make journal`` copies it
  (``OUT/journal``), one per box; the box (address, name, role) is the one
  of its ``boot`` records (``tools/survey.py``, `survey.load_boards`).
- NETWORK: the network file ``make configure`` takes (``tools/box.py``),
  read for its ``profile`` alone (default 1, EU 869.525 MHz, as
  ``sily.config``): the radio figures of the trace's header.
- ``--from``, ``--to``: UTC as ``YYYY-MM-DDThh:mm:ss[.fff]Z``; the boots
  wholly before ``--from`` or wholly after ``--to`` are left out (the
  earlier tests a journal still holds), the others kept whole.

Clocks: each boot is placed by the clocks of ``tools/survey.py``
(`survey.boot_clock`: a node's boot by the gateway's clock offsets when it
has some, else by its own anchors; the gateway's by its anchors). Left out
and counted per box (`REASONS`): a boot in safe mode, a boot of another
network (its key fingerprint differs from that of the gateway's last
``boot`` record; no check without the gateway's journal), a boot without
anchor nor offsets, a boot outside ``--from``/``--to``. Within a boot the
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
  ``sily.record`` (``LINK``, ``ROUTING``, ``DODAG``, ``PARENTS``,
  ``REPORTER``: the simulator's names where they overlap), plus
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
- ``eof``: ``stats`` per box: [frames sent, 0, 0, frames received, 0, 0,
  0, 0, senses, busy] of the last minute record of each placed boot,
  summed.

Not in the trace: the battery, heap, journal, display, web, turnaround,
lateness, noise, filter and drop figures, the gateway's test traffic rows
and reports, the clock lines. Times are those of the lines: a minute
record's when it was built, at the end of the window it covers (its
counters' increase over that window), an event's at its poll.

Report (``OUT/field.md``, also printed, `report`): the trace's span and
records, then its sections (`SECTIONS`): the inputs (per box, the boots
placed and left out per reason, the lines placed and the journal lines
skipped, truncated or malformed, ``sily.journal.read``) and the clocks
(``tools/survey.py``, `survey.clock_lines`). OUT: ``--out``, default
``build/field``, created when missing. Exit status 1 when an input is
wrong or no boot is placed (no trace then), 2 on a usage error.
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
from sily import record, utc  # noqa: E402
from tools import survey  # noqa: E402

USAGE = "usage: field.py [--network NETWORK] [--from UTC] [--to UTC] [--out DIR] JOURNAL_DIR..."
OUT = "build/field"
# sim.trace.FORMAT and mesh.link.PRESENCE_FRAME (bytes of a presence frame),
# not imported: mesh.link needs the AES CPython lacks (tests/test_field.py
# checks both).
FORMAT = 1
PRESENCE_FRAME = 17
PREAMBLE = 8  # symbols, ``sily.radio``
LINK_LOSS_PCT = 10  # d_in points: a loss change of 0.1
LINK_RSSI_DB = 3
REASONS = ("safe mode", "other network", "no anchor", "outside --from/--to")

# Columns of a neighbour row (``sily.record.NEIGHBOUR_FIELDS``).
D_IN = record.NEIGHBOUR_FIELDS.index("d_in")
RSSI = record.NEIGHBOUR_FIELDS.index("rssi")
RSSI_MEAN = record.NEIGHBOUR_FIELDS.index("rssi_mean")
SNR_MEAN = record.NEIGHBOUR_FIELDS.index("snr_mean")

# Counters of the minute record: (piece, ((key, name in the trace), ...)).
COUNTERS = (
    ("link", record.LINK),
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
    boot {``b``, ``lines`` [[UTC, record]] in ``t`` order, clamped
    non-decreasing across the box's boots, ``cut`` (no boot record),
    ``how``, ``end`` (its stop or fatal line, None), ``unplaced`` (boots
    left out before the box's next placed boot)}; counts: {address:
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
        counts[address] = count
        placed = []
        for k in range(len(runs)):
            run = runs[k]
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
    ``utc0``: UTC (ms since the Unix epoch) of time 0, ``last``: of the
    last placed line, both None when no boot is placed; ``records``: the
    trace, ``hdr`` first (``i`` 0), then by time (``i`` 1, 2...), ``eof``
    last; empty when no boot is placed.
    """

    def __init__(self, boards, boots, counts):
        self.boards = boards
        self.boots = boots
        self.counts = counts
        self.utc0 = None
        self.last = None
        self.records = []


def build(boards, profile=None, start=None, stop=None):
    """Return the `Field` of boards ({address: `survey.board`}) under the
    regional profile (a ``mesh.profile.Profile``, default EU 869), the boots
    outside [start, stop] (UTC ms, None: unbounded) left out."""
    if profile is None:
        profile = profiles.get(profiles.EU_869)
    boots, counts = place(boards, start, stop)
    field = Field(boards, boots, counts)
    firsts = [b[0]["lines"][0][0] for b in boots.values() if b]
    if not firsts:
        return field
    earliest = min(firsts)
    field.utc0 = earliest - earliest % 1000
    field.last = max([b[-1]["lines"][-1][0] for b in boots.values() if b])
    keyed = []
    stats = {}
    addresses = sorted(boards)
    for rank in range(len(addresses)):
        n = addresses[rank]
        recs, stats[str(n)] = box_records(n, boots[n], field.utc0, earliest, field.last)
        for seq in range(len(recs)):
            keyed.append(((recs[seq]["t"], rank, seq), recs[seq]))
    keyed.sort(key=lambda item: item[0])  # explicit key: MicroPython's sort is not stable
    records = [header(boards, boots, profile, field.utc0)]
    for _, rec in keyed:
        rec["i"] = len(records)
        records.append(rec)
    end = field.last - field.utc0
    records.append({"k": "eof", "i": len(records), "t": end, "stats": stats})
    field.records = records
    return field


def write_trace(records, out):
    """Write records to out (a file) as JSON Lines, kind, index and time first."""
    for rec in records:
        rec = dict(rec)
        head = '{"k":"%s","i":%d,"t":%s' % (rec.pop("k"), rec.pop("i"), json.dumps(rec.pop("t")))
        rest = json.dumps(rec, separators=(",", ":"))
        out.write(head + ("," + rest[1:] if len(rest) > 2 else "}") + "\n")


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
            "Left out: safe mode (the boot's only line); other network (a key fingerprint"
            " other than the gateway's); no anchor (no RTC time, page or gateway offset);"
            " outside --from/--to. Lines skipped: truncated or malformed.",
        ]
    )
    return lines


def clocks(field):
    """Return the lines of the clocks' section (`survey.clock_lines`)."""
    return survey.clock_lines(field.boards)


# Sections of the report, in order: (title, function(`Field`) -> lines).
SECTIONS = (("Inputs", inputs), ("Clocks", clocks))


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
        lines.extend(["", "## " + title])
        body = section(field)
        if body and body[0]:
            lines.append("")
        lines.extend(body)
    return lines


# --- Command line ------------------------------------------------------------------------


def options(args):
    """Return (options, journal directories) of the arguments; ValueError on a mistake."""
    opts = {"--network": None, "--from": None, "--to": None, "--out": OUT}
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
                value = survey.parse_time(value)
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
        boards = survey.load_boards(dirs)
    except ValueError as e:
        echo("field: %s" % e)
        return 1
    field = build(boards, profile, opts["--from"], opts["--to"])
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
