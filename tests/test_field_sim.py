"""Field analysis of a simulated field test (tools/field.py on tests/fieldsim.py).

The journals of `fieldsim.Run` (a gateway and three nodes in a diamond
for 45 simulated minutes: the nodes up, the gateway a minute later, a
short reset of the gateway, a power cut of it of 4 presence periods with
its RTC lost until a phone's time, relay1 off for 10 minutes) are read as
a field test's (``tools/survey.py``, ``tools/field.py``); the figures are
checked against what happened (`fieldsim.Truth`, the boxes' lines kept
with their true time). A sniffer hears every box (`fieldsim.Sniffer`);
its capture from `SNIFF_FROM` to `SNIFF_TO` (both restarts and relay1's
switch-off) goes through ``tools/capture.py`` and is merged into a
second field, whose switch-off of relay1, without its ``off`` mark, is
placed by its last frame heard. The run is played once for the module.

Tolerances:

- `PLACED_MS`: a line's UTC against its true one: the gateway's own RTC
  and phone anchors held by its crystal (30 ppm), the nodes' through the
  gateway's clock offsets (``tools/survey.py``: placed late by the
  fastest delivery's delay left);
- a figure from a state event: up to the poll's period later than the
  event (``sily.app`` polls the state once a second, `POLL_MS`), plus
  `PLACED_MS`;
- a figure from minute records: an interval between two of them, its
  ends placed within `PLACED_MS`, its width R (``journal.minute_s``, the
  median spacing of their ``t``) on the placed UTC: up to the drift of a
  node's clock against the gateway's that the placement takes
  (``tools/survey.py``, `survey.RATE_PPM`) more;
- a time of the capture: `ALIGNED_MS`, the sniffer's RTC error at its
  start and its crystal's drift over the capture, 1 ms of rounding (its
  ticks, the time on air) on each; against a box's line, `PLACED_MS` more.
"""

import unittest

import fieldsim

from mesh.frame import decode_header
from tools import capture, field, survey

DIR = "build/test_field_sim"  # relative to the repository root, where the tests run
PLACED_MS = 100
POLL_MS = fieldsim.POLL_MS
GATEWAY = fieldsim.GATEWAY
NODES = (1, 2, 3)
SNIFF_FROM = 7 * 60000
SNIFF_TO = 28 * 60000
ALIGNED_MS = (
    abs(fieldsim.SNIFFER_RTC_MS) + fieldsim.SNIFFER_PPM * (SNIFF_TO - SNIFF_FROM) // 1000000 + 2
)

_PLAYED = []  # the run, its fields and the capture, once for the module


def _played():
    if not _PLAYED:
        run = fieldsim.Run(DIR)
        sniffer = fieldsim.Sniffer(run)
        run.play()
        boards = survey.load_boards(run.directories())
        marks = [field.mark(ms, label) for ms, label in run.marks()]
        known = capture.Boxes()
        known.key = fieldsim.KEY
        for address, name, _, _ in fieldsim.BOXES:
            known.names[address] = (name, "gateway" if address == GATEWAY else "node")
        cap = capture.parse(sniffer.lines(SNIFF_FROM, SNIFF_TO))
        converted = capture.convert(cap, known).records
        on = [m for m in marks if m["kind"] != "off"]  # relay1's switch-off from the capture
        merged = field.build(boards, marks=on, capture=converted)
        _PLAYED.append((run, boards, field.build(boards, marks=marks), sniffer, converted, merged))
    return _PLAYED[0]


def _true(ms):
    # The true UTC of a simulated time.
    return fieldsim.UTC0 + ms


def _ok(s):
    return s is not None and s[0]


def _grounded(s):
    return s is not None and s[0] and s[2]


class FieldSim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run, cls.boards, cls.field = _played()[:3]
        cls.truth = cls.run.truth

    def test_every_line_placed_near_its_true_time(self):
        f = self.field
        gateway = self.boards[GATEWAY]
        for address in sorted(self.run.boxes):
            box = self.run.boxes[address]
            truth = {}
            for b, t, kind, ms, _ in box.kept:
                truth.setdefault((b, t, kind), _true(ms))
            count = f.counts[address]
            self.assertEqual(count["placed"], len(self.truth.boots[address]), address)
            self.assertEqual((count["boots"], count["lines"]), (count["placed"], len(box.kept)))
            worst = 0
            for boot in f.boots[address]:
                for ms, r in boot["lines"]:
                    error = ms - truth[(r["b"], r["t"], r["k"])]
                    if abs(error) > abs(worst):
                        worst = error
            self.assertTrue(abs(worst) < PLACED_MS, (address, worst))
            if address != GATEWAY:  # no anchor of their own: the gateway's offsets
                for run in self.boards[address]["runs"]:
                    clock = survey.boot_clock(self.boards[address], run, gateway)
                    self.assertEqual(clock.source, "gateway", (address, run[0]["b"]))
        # The gateway's anchors: its RTC at its first two boots, lost at the
        # power cut before the third, whose boot record has none: a phone's
        # time later.
        runs = gateway["runs"]
        self.assertEqual([r[0]["reset"] for r in runs], ["power", "watchdog", "power"])
        self.assertEqual([r[0]["utc"] is None for r in runs], [False, False, True])
        clocks = [len([r for r in run if r["k"] == "clock"]) for run in runs]
        self.assertEqual(clocks, [0, 0, 1])

    def test_joins(self):
        # As the formation's section: from the later of T0 and the node's
        # boot record to its first state attached, then grounded.
        f = self.field
        t0 = f.boots[GATEWAY][0]["lines"][0][0]
        true_t0 = self.truth.boots[GATEWAY][0]
        self.assertEqual(true_t0, fieldsim.GATEWAY_UP)
        joins = 0
        for address in NODES:
            boots = f.boots[address]
            self.assertEqual(len(boots), len(self.truth.boots[address]))
            for k in range(len(boots)):
                base = max(t0, boots[k]["lines"][0][0])
                true_base = max(true_t0, self.truth.boots[address][k])
                for test, true_test in ((lambda s: s[0], _ok), (lambda s: s[2], _grounded)):
                    got = field.first(f.states[address], base, test) - base
                    true = fieldsim.first(self.truth.states[address], true_base, true_test)
                    late = got - (true - true_base)
                    self.assertTrue(0 <= late <= POLL_MS + PLACED_MS, (address, k, late))
                    joins += 1
        self.assertEqual(joins, 2 * 4)  # relay1 twice, relay2, the leaf

    def test_restarts(self):
        # Per later boot of the gateway (its return, T_back): the nodes
        # attached then (a short restart) or not (a long one); each node's
        # settling as RootReboot defines it, on the gateway's new version:
        # its interval of minute records against the true time.
        f = self.field
        gateway = f.boots[GATEWAY]
        true_backs = self.truth.boots[GATEWAY][1:]
        self.assertEqual(len(gateway), 1 + len(true_backs))
        kinds = []
        for k in range(1, len(gateway)):
            back = gateway[k]["lines"][0][0]
            true_back = true_backs[k - 1]
            stop = gateway[k + 1]["lines"][0][0] if k + 1 < len(gateway) else None
            version = fieldsim.first(self.truth.versions, true_back, lambda v: v is not None)
            new = fieldsim.at(self.truth.versions, version)
            self.assertEqual(field._version(gateway[k]), new)
            attached = []
            for address in NODES:
                s = field.state_at(f.states[address], back)
                self.assertEqual(s[0], fieldsim.at(self.truth.states[address], true_back)[0])
                attached.append(s[0])
                after, at = field.settled(f.boots[address], back, stop, new)
                true = fieldsim.first(
                    self.truth.states[address],
                    true_back,
                    lambda s, v: _grounded(s) and v is not None and s[3] == v,
                    self.truth.versions,
                )
                settle = true - true_back
                lo, hi = after - back, at - back
                self.assertTrue(lo - PLACED_MS < settle <= hi + PLACED_MS, (k, address, lo, hi))
                width = f.minute + f.minute * survey.RATE_PPM // 1000000
                self.assertTrue(hi - lo <= width, (k, address, lo, hi, f.minute))
            kinds.append("short" if all(attached) else ("long" if not any(attached) else "mixed"))
        self.assertEqual(kinds, ["short", "long"])
        heads = [line for line in field.restarts(f) if line.startswith("Boot ")]
        kinds = [h.split(": ")[1].split(",")[0] for h in heads]
        self.assertEqual(kinds, ["short restart", "long restart"])

    def test_repair(self):
        # Relay1 off at its mark (its true time): its children at T_off, the
        # times to leaving it, to attached and to grounded elsewhere.
        f = self.field
        off = [o for o in field.offs(f) if o["n"] == fieldsim.RELAY]
        self.assertEqual(
            [(o["how"], o["lo"]) for o in off], [("mark", _true(fieldsim.RELAY_OFF_AT))]
        )
        lo = off[0]["lo"]
        true_off = self.truth.downs[fieldsim.RELAY][0][0]
        relay = fieldsim.RELAY
        children = []
        for address in NODES:
            s = field.state_at(f.states[address], lo)
            true_s = fieldsim.at(self.truth.states[address], true_off)
            is_child = address != relay and s is not None and s[0] and s[1] == relay
            self.assertEqual(is_child, address != relay and _ok(true_s) and true_s[1] == relay)
            if not is_child:
                continue
            children.append(address)
            box_states = f.states[address]
            timeline = self.truth.states[address]
            left = field.first(box_states, lo, lambda st: not st[0] or st[1] != relay)
            true_left = fieldsim.first(
                timeline, true_off, lambda st: not _ok(st) or st[1] != relay
            )
            got = [left]
            true = [true_left]
            for test, true_test in (
                (lambda st: st[0] and st[1] != relay, lambda st: _ok(st) and st[1] != relay),
                (lambda st: st[2] and st[1] != relay, lambda st: _grounded(st) and st[1] != relay),
            ):
                got.append(field.first(box_states, left, test))
                true.append(fieldsim.first(timeline, true_left, true_test))
            for a, b in zip(got, true):
                late = (a - lo) - (b - true_off)
                self.assertTrue(0 <= late <= POLL_MS + PLACED_MS, (address, got, true))
            parent = field.state_at(box_states, got[2])[1]
            self.assertEqual(parent, fieldsim.at(timeline, true[2])[1])
        self.assertEqual(children, [3])

    def test_delivery(self):
        # The gateway's rows summed over its boots, each boot's as its last
        # minute record kept: the receiver's rows then.
        f = self.field
        box = self.run.boxes[GATEWAY]
        last = {}  # boot -> the receiver's rows at its last minute record kept
        for b, _, kind, _, extra in box.kept:
            if kind == "min":
                last[b] = extra[1]
        self.assertEqual(len(last), len(self.truth.boots[GATEWAY]))
        names = [name for name, _ in field.DELIVERY]
        for node in NODES:
            expected = dict([(name, 0) for name in names])
            for b in last:
                for row in last[b]:
                    if row[0] == node:
                        for name, column in field.DELIVERY:
                            expected[name] += row[column]
            got = field.increase(f.boots[GATEWAY], field.row_of(node))
            self.assertEqual(got, expected, node)
            self.assertTrue(got["received"] > 100, got)

    def test_duty_cycle(self):
        # Per box and boot: the highest dc, the board's ms on air in its
        # window (``mesh.dutycycle.used``) at its minute records kept, and
        # its share of the profile's budget.
        budget = self.run.net.profile.budget_ms()
        rows = {}
        for line in field.duty(self.field):
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if cells and cells[0].endswith(")") and cells[1].isdigit():
                rows[(cells[0], int(cells[1]))] = (int(cells[3]), cells[5])
        expected = {}
        for address in sorted(self.run.boxes):
            box = self.run.boxes[address]
            for b, _, kind, _, extra in box.kept:
                if kind == "min":
                    key = ("%s (%d)" % (box.name, address), b)
                    expected[key] = max(expected.get(key, 0), extra[0])
        self.assertEqual(len(expected), 7)  # the gateway's 3 boots, relay1's 2, 1 each
        for key in expected:
            share = "%.1f %%" % (100 * expected[key] / budget)
            self.assertEqual(rows[key], (expected[key], share), key)
        self.assertEqual(sorted(rows), sorted(expected))

    def test_trace_well_formed(self):
        records = self.field.records
        self.assertEqual((records[0]["k"], records[-1]["k"]), ("hdr", "eof"))
        self.assertEqual([r["i"] for r in records], list(range(len(records))))
        times = [r["t"] for r in records]
        self.assertEqual(times, sorted(times))
        declared = [n["n"] for n in records[0]["nodes"]]
        self.assertEqual(declared, [0, 1, 2, 3])
        kinds = {}
        for r in records[1:-1]:
            self.assertTrue(r["k"] not in ("hdr", "eof"), r)
            if "n" in r:
                self.assertTrue(r["n"] in declared, r)
            kinds[r["k"]] = True
        for kind in ("boot", "down", "st", "cnt", "fail", "scn"):
            self.assertTrue(kind in kinds, kind)


def _sources(run, heard):
    # The true (box, start, end) of each frame heard [(ms at its end, frame)]:
    # the one transmission ending then (two overlapping collide at the sniffer).
    ends = {}
    for name in run.truth.sent:
        for start, end in run.truth.sent[name]:
            ends.setdefault(end, []).append((name, start, end))
    out = []
    for now, _ in heard:
        assert len(ends[now]) == 1, ends[now]
        out.append(ends[now][0])
    return out


class FieldCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run, _, cls.journals, cls.sniffer, cls.converted, cls.field = _played()
        cls.truth = cls.run.truth
        cls.heard = cls.sniffer.heard(SNIFF_FROM, SNIFF_TO)
        cls.sources = _sources(cls.run, cls.heard)

    def test_merged_trace_well_formed(self):
        records = self.field.records
        self.assertEqual((records[0]["k"], records[-1]["k"]), ("hdr", "eof"))
        self.assertEqual([r["i"] for r in records], list(range(len(records))))
        times = [r["t"] for r in records]
        self.assertEqual(times, sorted(times))
        declared = [n["n"] for n in records[0]["nodes"]]
        self.assertEqual(declared, [0, 1, 2, 3, capture.SNIFFER])
        kinds = {}
        for r in records[1:-1]:
            kinds[r["k"]] = kinds.get(r["k"], 0) + 1
            if "n" in r:
                self.assertTrue(r["n"] in declared, r)
            if r["k"] == "end":
                tx = records[r["x"]]
                self.assertEqual((tx["k"], tx["n"], tx["e"]), ("tx", r["n"], r["t"]), r)
        self.assertEqual((kinds["tx"], kinds["end"]), (len(self.heard), len(self.heard)))
        # The journals' records alone of the boxes: the capture's states of
        # them, which it holds, left out.
        alone = {}
        for r in self.journals.records[1:-1]:
            alone[r["k"]] = alone.get(r["k"], 0) + 1
        for kind in ("boot", "down", "st", "cnt", "fail", "q", "link"):
            self.assertEqual(kinds.get(kind), alone.get(kind), kind)
        dropped = len([r for r in self.converted if r["k"] == "st"])
        self.assertTrue(dropped > 0)
        self.assertEqual(self.field.heard.dropped, dropped)
        stats = records[-1]["stats"]
        for n in (0, 1, 2, 3):
            self.assertEqual(stats[str(n)], self.journals.records[-1]["stats"][str(n)])
        self.assertEqual(stats[capture.SNIFFER][3], len(self.heard))
        hdr = self.converted[0]
        for key in ("sf", "profile", "air", "budget_ms", "window_ms"):
            self.assertEqual(records[0][key], hdr[key], key)

    def test_capture_times_aligned(self):
        # Each frame heard against its true transmission: its box, its start
        # (the sniffer's clock), its time on air.
        f = self.field
        tx = [r for r in f.records if r["k"] == "tx"]
        self.assertEqual(len(tx), len(self.sources))
        worst = 0
        for r, (name, start, end) in zip(tx, self.sources):
            self.assertEqual((r["n"], r["e"] - r["t"]), (name, end - start))
            error = f.utc0 + r["t"] - fieldsim.UTC0 - start
            if abs(error) > abs(worst):
                worst = error
        self.assertTrue(abs(worst) <= ALIGNED_MS, (worst, ALIGNED_MS))
        self.assertEqual(f.heard.source, "header")

    def test_duty_cycle_at_least_the_capture(self):
        # dc, the board's own airtime, at least that of its frames heard, at
        # each minute record kept within the capture's span; the gateway's
        # window cleared by its power cut.
        f = self.field
        lo, hi = f.heard.lo - fieldsim.UTC0, f.heard.hi - fieldsim.UTC0
        for address in sorted(self.run.boxes):
            count, worst, at, below = field.airtime_margins(f, address)
            kept = [x for x in self.run.boxes[address].kept if x[2] == "min" and lo <= x[3] <= hi]
            self.assertTrue(abs(count - len(kept)) <= 1, (address, count, len(kept)))
            self.assertEqual(below, 0, (address, worst, at))
            self.assertTrue(worst >= 0)

    def test_frames_heard_against_sent(self):
        # Over the minute records kept (the gateway's lose up to 5 minutes at
        # each restart), the sniffer misses the frames that collide there, a
        # few per cent; a frame near either end may count on one side only.
        f = self.field
        for address in sorted(self.run.boxes):
            heard, sent = field.frames_sent(f, address)
            boots = len([b for b in self.truth.boots[address] if b <= SNIFF_TO])
            true = [s for s in self.truth.sent[address] if SNIFF_FROM <= s[0] <= SNIFF_TO]
            self.assertTrue(0.9 * sent <= heard <= sent + 2 * boots, (address, heard, sent))
            self.assertTrue(sent <= len(true) + boots, (address, sent, len(true)))

    def test_restart_first_frames(self):
        # Per return of the gateway and node, its first frame heard carrying
        # the gateway's new version: the true one, sent once the node had
        # adopted that version.
        f = self.field
        gateway = f.boots[GATEWAY]
        true_backs = self.truth.boots[GATEWAY][1:]
        self.assertEqual(len(gateway), 1 + len(true_backs))
        names = ["| %s (%d) |" % (self.run.boxes[a].name, a) for a in NODES]
        rows = [line for line in field.restarts(f) if line[: line.find(") |") + 3] in names]
        found = 0
        for k in range(1, len(gateway)):
            back = gateway[k]["lines"][0][0]
            stop = gateway[k + 1]["lines"][0][0] if k + 1 < len(gateway) else None
            new = field._version(gateway[k])
            for address in NODES:
                got = field.first_frame(f, address, back, stop, new)
                true = None
                for (_, frame), (name, start, _) in zip(self.heard, self.sources):
                    h = decode_header(frame, len(frame))
                    late = start >= true_backs[k - 1]
                    if name == address and late and h.dodag_version == new:
                        true = start
                        break
                error = got[0] - fieldsim.UTC0 - true
                self.assertTrue(abs(error) <= ALIGNED_MS, (k, address, error))
                s = fieldsim.at(self.truth.states[address], true)
                self.assertEqual(s[3], new)
                cell = rows[found].split(" | ")[-1].rstrip(" |")
                self.assertEqual(
                    cell, "%.1f (%.2f P)" % ((got[0] - back) / 1000, (got[0] - back) / f.period)
                )
                found += 1
        self.assertEqual(found, 2 * len(NODES))

    def test_switch_off_by_last_frame(self):
        # Relay1 without its off mark: T_off from the end of its last frame
        # heard, its true last frame, to one sending period after it.
        f = self.field
        off = [o for o in field.offs(f) if o["n"] == fieldsim.RELAY]
        self.assertEqual([(o["how"], "frame" in o) for o in off], [("power", True)])
        true_off = self.truth.downs[fieldsim.RELAY][0][0]
        last = [s for s in self.truth.sent[fieldsim.RELAY] if s[0] < true_off][-1]
        self.assertTrue(abs(off[0]["frame"] - fieldsim.UTC0 - last[1]) <= ALIGNED_MS)
        self.assertEqual(off[0]["lo"], off[0]["frame"])
        lo, hi = off[0]["lo"] - fieldsim.UTC0, off[0]["hi"] - fieldsim.UTC0
        self.assertTrue(lo - ALIGNED_MS <= true_off <= hi + ALIGNED_MS, (lo, true_off, hi))
        heads = [line for line in field.switch_offs(f) if line.startswith("relay1 (1) off")]
        self.assertEqual(len(heads), 1)
        self.assertTrue("(no end line, power; its last frame heard)" in heads[0], heads[0])


if __name__ == "__main__":
    unittest.main()
