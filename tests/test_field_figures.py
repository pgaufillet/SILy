"""Field analysis: marks and figures of the report (tools/field.py).

Journals are hand-built as in tests/test_field.py: a box's own anchor
(its boot record's ``utc``) puts its line of ``t`` at UTC ``U + t``, U
given per boot. The presence period P is 30 s (``presence_s`` of the boot
records), the minute records come every 10 s unless a test says
otherwise.
"""

import json
import unittest

from test_field import DIR, T0, _boards, _box, _fresh, _record, _write
from test_field import _boot as _plain_boot

from tools import field

P = 30000
NAMES = {0: "base", 1: "relay1", 2: "relay2", 3: "leaf"}


def _boot(b, ms, address, reset="hard", t=0):
    role = "gateway" if address == 0 else "node"
    r = _plain_boot(b, t, ms, reset=reset, address=address, name=NAMES[address], role=role)
    r["presence_s"] = P // 1000
    return r


def _ev(b, t, e, **fields):
    fields["e"] = e
    return _record(b, t, "ev", fields)


def _min(b, t, **fields):
    return _record(b, t, "min", fields)


def _boards_of(runs):
    # {address: box} of {address: [run, ...]}.
    return _boards(*[_box(a, NAMES[a], "gateway" if a == 0 else "node", runs[a]) for a in runs])


def _row(node, received):
    # A gateway's test traffic row of node (boot 1) without clock offset.
    return [node, 1, received, received, 0, 0, 0, 0, 1, 0, None, None, None]


def _nb(address, frames):
    # A neighbour row of address with its frames since boot.
    return [address, 8, 50, 50, 128, 100, 1, 1, frames, -70, -70, 50]


class Times(unittest.TestCase):
    def test_zones(self):
        self.assertEqual(field.parse_time("2026-11-18T10:00:00Z"), T0)
        self.assertEqual(field.parse_time("2026-11-18T11:00:00+01:00"), T0)
        self.assertEqual(field.parse_time("2026-11-18T08:30:00.5-01:30"), T0 + 500)
        # Local time past midnight: the previous day in UTC.
        self.assertEqual(field.parse_time("2026-11-19T00:30:00+14:30"), T0)

    def test_refused(self):
        form = "not YYYY-MM-DDThh:mm:ss[.fff] then Z or +hh:mm"
        for text, message in (
            ("2026-11-18T10:00:00", "no zone (Z or +hh:mm)"),
            ("2026-11-18T10:00:00+0100", "no zone (Z or +hh:mm)"),
            ("2026-11-18T10:00:00+24:00", form),
            ("2026-11-18T10:00:00+0a:00", form),
            ("2026-11-18T10:00+01:00", form),
            ("20:31:05Z", form),
        ):
            with self.assertRaises(ValueError) as e:
                field.parse_time(text)
            self.assertEqual(str(e.exception), "time %s: %s" % (text, message))


class Marks(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(
            field.mark(T0, " off 3 "), {"utc": T0, "label": "off 3", "kind": "off", "arg": 3}
        )
        self.assertEqual(field.mark(T0, "on 12")["arg"], 12)
        self.assertEqual(
            field.mark(T0, "phase  2 diamond"),
            {"utc": T0, "label": "phase  2 diamond", "kind": "phase", "arg": "2 diamond"},
        )
        self.assertEqual(
            field.mark(T0, "page opened"),
            {"utc": T0, "label": "page opened", "kind": None, "arg": None},
        )
        for label, message in (
            ("off", "mark off: not off ADDRESS"),
            ("off relay1", "mark off relay1: not off ADDRESS"),
            ("on 1 2", "mark on 1 2: not on ADDRESS"),
            ("phase", "mark phase: phase without name"),
            ("  ", "mark without label"),
        ):
            with self.assertRaises(ValueError) as e:
                field.mark(T0, label)
            self.assertEqual(str(e.exception), message)

    def test_option(self):
        self.assertEqual(
            field.parse_mark("2026-11-18T11:00:05+01:00=off 1"),
            {"utc": T0 + 5000, "label": "off 1", "kind": "off", "arg": 1},
        )
        with self.assertRaises(ValueError) as e:
            field.parse_mark("2026-11-18T11:00:05+01:00 off 1")
        self.assertEqual(str(e.exception), "mark 2026-11-18T11:00:05+01:00 off 1: not UTC=LABEL")

    def _file(self, name, text):
        _fresh(DIR + "/marks")
        path = DIR + "/marks/" + name
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_file(self):
        path = self._file(
            "good.txt",
            "# rehearsal, phone time\n\n2026-11-18T11:00:05+01:00 phase chain\n"
            "  2026-11-18T10:00:10Z\toff 1  \n2026-11-18T11:00:20+01:00 leaf moved, page open\n",
        )
        self.assertEqual(
            field.read_marks(path),
            [
                {"utc": T0 + 5000, "label": "phase chain", "kind": "phase", "arg": "chain"},
                {"utc": T0 + 10000, "label": "off 1", "kind": "off", "arg": 1},
                {
                    "utc": T0 + 20000,
                    "label": "leaf moved, page open",
                    "kind": None,
                    "arg": None,
                },
            ],
        )

    def test_file_refused(self):
        for text, message in (
            ("# notes\n20:31:05 off 1\n", "line 2: time 20:31:05: no zone (Z or +hh:mm)"),
            ("2026-11-18T10:00:10Z\n", "line 1: not UTC LABEL"),
            ("2026-11-18T10:00:10Z=off 1\n", "line 1: not UTC LABEL"),
            ("\n\n2026-11-18T10:00:10Z off x\n", "line 3: mark off x: not off ADDRESS"),
        ):
            path = self._file("bad.txt", text)
            with self.assertRaises(ValueError) as e:
                field.read_marks(path)
            self.assertEqual(str(e.exception), path + " " + message)
        with self.assertRaises(ValueError) as e:
            field.read_marks(DIR + "/marks/none.txt")
        self.assertEqual(str(e.exception), DIR + "/marks/none.txt: cannot read")

    def test_in_the_trace(self):
        runs = {
            0: [
                [
                    _boot(1, T0, 0),
                    _ev(1, 500, "attach", par=None, rank=0),
                    _record(1, 9000, "stop"),
                ]
            ],
            1: [[_boot(1, T0 + 2000, 1), _ev(1, 500, "attach", par=0, rank=8)]],
        }
        marks = [
            field.mark(T0 + 2500, "off 1"),
            field.mark(T0 - 1000, "before"),  # outside the trace's span
            field.mark(T0 + 500, "phase one"),
        ]
        f = field.build(_boards_of(runs), marks=marks)
        self.assertEqual([m["label"] for m in f.marks], ["before", "phase one", "off 1"])
        self.assertEqual(
            [(r["k"], r["t"], r.get("n"), r.get("what"), r.get("arg")) for r in f.records[1:-1]],
            [
                ("boot", 0, 0, None, None),
                ("st", 0, 0, None, None),
                ("down", 0, 1, None, None),
                ("st", 500, 0, None, None),
                # After the boxes' records of the same time.
                ("scn", 500, None, "mark", "phase one"),
                ("boot", 2000, 1, None, None),
                ("st", 2000, 1, None, None),
                ("st", 2500, 1, None, None),
                ("down", 2500, 1, None, None),
                ("scn", 2500, None, "mark", "off 1"),
                ("scn", 2500, None, "switch-off", 1),
                ("down", 9000, 0, None, None),
            ],
        )
        self.assertEqual(
            field.mark_lines(f),
            [
                "| UTC | t (s) | label |",
                "|---|---|---|",
                "| 2026-11-18 09:59:59.000 | outside | before |",
                "| 2026-11-18 10:00:00.500 | 0.5 | phase one |",
                "| 2026-11-18 10:00:02.500 | 2.5 | off 1 |",
            ],
        )
        self.assertEqual(field.mark_lines(field.build(_boards_of(runs))), ["No marks."])


class Formation(unittest.TestCase):
    def test_joins(self):
        # The gateway boots 10 s after relay1 and 8 s after the leaf; relay2
        # boots a minute later, grounded by its minute record. Relay2's boot
        # of an hour before ends before T0: not a join.
        runs = {
            0: [
                [
                    _boot(1, T0 + 10000, 0),
                    _ev(1, 500, "attach", par=None, rank=0),
                    _ev(1, 500, "grounded"),
                    _record(1, 200000, "stop"),
                ]
            ],
            1: [
                [
                    _boot(1, T0, 1),
                    _ev(1, 14000, "attach", par=0, rank=8),
                    _ev(1, 15000, "grounded"),
                    _record(1, 210000, "stop"),
                ]
            ],
            2: [
                [
                    _boot(1, T0 - 3600000, 2),
                    _ev(1, 3000, "attach", par=0, rank=8),
                    _record(1, 5000, "stop"),
                ],
                [
                    _boot(2, T0 + 60000, 2),
                    _ev(2, 4000, "attach", par=0, rank=8),
                    _min(2, 10000, gnd=1),
                    _record(2, 20000, "stop"),
                ],
            ],
            3: [
                [
                    _boot(1, T0 + 2000, 3),
                    _ev(1, 23000, "attach", par=1, rank=16),
                    _ev(1, 24000, "grounded"),
                    _record(1, 208000, "stop"),
                ]
            ],
        }
        f = field.build(_boards_of(runs))
        lines = field.formation(f)
        self.assertEqual(
            lines[0],
            "Times: events polled once a second, minute records every R (R unknown, their"
            " median spacing); P = 30 s, the gateway's presence period.",
        )
        self.assertEqual(
            lines[1:],
            [
                "",
                "T0: the gateway's first placed boot record, 10:00:10 (t 3610.0 s).",
                "",
                "Network formation, the last join among the nodes up at T0 (relay1 (1),"
                " leaf (3)): attached 15.0 s, grounded 16.0 s after T0.",
                "",
                "| box | boot | up (UTC) | from | attached (s) | grounded (s) | hops |",
                "|---|---|---|---|---|---|---|",
                "| relay1 (1) | 1 | 10:00:00 | T0 | 4.0 | 5.0 | 1 |",
                "| relay2 (2) | 2 | 10:01:00 | its boot | 4.0 | 10.0 | 1 |",
                "| leaf (3) | 1 | 10:00:02 | T0 | 15.0 | 16.0 | 2 |",
                "",
                "Hops per phase: no phase mark.",
            ],
        )

    def test_not_formed(self):
        # The leaf, up at T0, never attaches; without the gateway's journal,
        # joins from each node's boot.
        runs = {
            0: [[_boot(1, T0 + 10000, 0), _record(1, 50000, "stop")]],
            1: [
                [
                    _boot(1, T0, 1),
                    _ev(1, 14000, "attach", par=0, rank=8),
                    _ev(1, 14000, "grounded"),
                    _record(1, 50000, "stop"),
                ]
            ],
            3: [[_boot(1, T0, 3), _record(1, 50000, "stop")]],
        }
        lines = field.formation(field.build(_boards_of(runs)))
        self.assertEqual(
            lines[4],
            "Network formation, the last join among the nodes up at T0 (relay1 (1),"
            " leaf (3)): attached never, grounded never after T0.",
        )
        self.assertEqual(lines[-3], "| leaf (3) | 1 | 10:00:00 | T0 | - | - | - |")
        del runs[0]
        lines = field.formation(field.build(_boards_of(runs)))
        self.assertEqual(
            lines[2:4],
            ["T0: no boot record of the gateway placed; joins from each node's boot.", ""],
        )
        self.assertEqual(lines[6], "| relay1 (1) | 1 | 10:00:00 | its boot | 14.0 | 14.0 | 1 |")


class Hops(unittest.TestCase):
    def test_phase_ends(self):
        # The leaf behind relay1, which detaches at 40 s: the chain breaks.
        # At 50 s the leaf takes box 5, without journal, whose presence
        # reports give its parent: the gateway, then box 6, unknown.
        runs = {
            0: [
                [
                    _boot(1, T0, 0),
                    _ev(1, 500, "attach", par=None, rank=0),
                    _record(1, 20000, "rp", {"o": 5, "par": 0}),
                    _record(1, 100000, "rp", {"o": 5, "par": 6}),
                    _record(1, 200000, "stop"),
                ]
            ],
            1: [
                [
                    _boot(1, T0, 1),
                    _ev(1, 5000, "attach", par=0, rank=8),
                    _ev(1, 40000, "detach", was=0),
                    _record(1, 199000, "stop"),
                ]
            ],
            3: [
                [
                    _boot(1, T0 + 1000, 3),
                    _ev(1, 9000, "attach", par=1, rank=16),
                    _ev(1, 49000, "parent", par=5, was=1, rank=16),
                    _record(1, 149000, "stop"),
                ]
            ],
        }
        marks = [
            field.mark(T0 + 30000, "phase one"),
            field.mark(T0 + 45000, "phase two"),
            field.mark(T0 + 60000, "phase three"),
            field.mark(T0 + 110000, "phase four"),
        ]
        f = field.build(_boards_of(runs), marks=marks)
        lines = field.formation(f)
        self.assertEqual(
            lines[lines.index("| relay1 (1) | 1 | 10:00:00 | T0 | 5.0 | - | 1 |") :],
            [
                "| relay1 (1) | 1 | 10:00:00 | T0 | 5.0 | - | 1 |",
                "| leaf (3) | 1 | 10:00:01 | its boot | 9.0 | - | 2 |",
                "",
                "Hops at the end of each phase (≥k: the parent chain broken: a box on it"
                " detached, not placed then or unknown):",
                "",
                "| phase | end (UTC) | relay1 (1) | leaf (3) |",
                "|---|---|---|---|",
                "| one | 10:00:45 | detached | ≥2 |",
                "| two | 10:01:00 | detached | 2 |",
                "| three | 10:01:50 | detached | ≥3 |",
                # The last phase ends at the trace's last line: both down.
                "| four | 10:03:20 | - | - |",
            ],
        )
        # A loop through boxes without journal breaks the chain too.
        f.reports.append((T0 + 120000, 6, 5))
        self.assertEqual(field.hops(f, 3, T0 + 130000), "≥4")
        self.assertEqual(field.hops(f, 1, T0 + 130000), "detached")
        self.assertEqual(field.hops(f, 3, T0 - 1), "-")

    def test_first(self):
        states = [
            (100, (False, None, False)),
            (200, (True, 1, False)),
            (300, (True, 1, True)),
            (400, None),
            (500, (False, None, False)),
            (600, (True, 2, True)),
        ]

        def attached(s):
            return s[0]

        self.assertEqual(field.first(states, 250, attached), 250)  # already so
        self.assertEqual(field.first(states, 150, attached), 200)
        self.assertEqual(field.first(states, 50, attached), 200)
        self.assertEqual(field.first(states, 150, lambda s: s[2]), 300)
        # Down first, or down at the start: not seen.
        self.assertEqual(field.first(states, 150, lambda s: s[1] == 2), None)
        self.assertEqual(field.first(states, 450, attached), None)
        self.assertEqual(field.state_at(states, 450), None)
        self.assertEqual(field.state_at(states, 300), (True, 1, True))


class Restarts(unittest.TestCase):
    def runs(self):
        # Gateway: boot 1 at T0 on version 3; a short restart (boot 2, its
        # RST button: a power-on, the nodes still attached) at 100 s on
        # version 4; a long one (boot 3, unplugged: its RTC lost, placed by a
        # page's clock line, the nodes detached) at 300 s on version 5.
        base = [_boot(1, T0, 0), _ev(1, 500, "attach", par=None, rank=0)]
        # Version 2 at first: the version before a restart is the last one.
        base += [
            _min(1, t, ver=2 if t < 30000 else 3, seq=10, att=1, gnd=1)
            for t in range(10000, 100000, 10000)
        ]
        # No version yet at its first minute record (version 0, no sequence).
        again = [_boot(2, T0 + 100000, 0, reset="power"), _min(2, 10000, ver=0, seq=None)]
        received = {20000: [], 30000: [_row(1, 0)], 40000: [_row(1, 2)]}
        for t in range(20000, 200000, 10000):
            tt = {"o": received.get(t, [_row(1, 3), _row(3, 1)]), "mal": 0, "q": 0, "ovf": 0}
            again.append(_min(2, t, ver=4, seq=2, tt=tt))
        power = [_boot(3, None, 0, reset="power"), _record(3, 1000, "clock", {"utc": T0 + 301000})]
        power += [_min(3, t, ver=5, seq=1) for t in range(10000, 260000, 10000)]
        power.append(_record(3, 260000, "stop"))
        # Relay1: settled on version 4 at 120 s, detaches just after; detached
        # before the long restart, settled on version 5 at 400 s.
        relay1 = [_boot(1, T0, 1), _ev(1, 5000, "attach", par=0, rank=8)]
        for t in range(10000, 550000, 10000):
            version = 3 if t < 120000 else (4 if t < 400000 else 5)
            up = t < 260000 or t >= 400000
            relay1.append(_min(1, t, ver=version, seq=1, att=int(up), gnd=int(up)))
        relay1 += [
            _ev(1, 35000, "fail", dst=0, port=110, seq=1, why=3),  # before both windows
            _ev(1, 50000, "fail", dst=0, port=110, seq=2, why=3),
            _ev(1, 60000, "fail", dst=0, port=2, seq=3, why=3),  # not the test port
            _ev(1, 131000, "detach", was=0),
            _ev(1, 133000, "attach", par=0, rank=8),
            _ev(1, 255000, "detach", was=0),
            _ev(1, 280000, "fail", dst=0, port=110, seq=4, why=3),
            _ev(1, 395000, "attach", par=0, rank=8),
            _record(1, 555000, "stop"),
        ]
        # Leaf: settled at 170 s, then at 480 s.
        leaf = [_boot(1, T0, 3), _ev(1, 6000, "attach", par=1, rank=16)]
        for t in range(10000, 550000, 10000):
            version = 3 if t < 170000 else (4 if t < 480000 else 5)
            up = t < 260000 or t >= 480000
            leaf.append(_min(1, t, ver=version, seq=1, att=int(up), gnd=int(up)))
        leaf += [
            _ev(1, 258000, "detach", was=1),
            _ev(1, 475000, "attach", par=1, rank=16),
            _record(1, 555000, "stop"),
        ]
        # Relay2: up only after the long restart, never settled.
        relay2 = [_boot(1, T0 + 350000, 2), _min(1, 10000, att=0), _record(1, 200000, "stop")]
        return {0: [base, again, power], 1: [relay1], 2: [relay2], 3: [leaf]}

    def test_short_and_long(self):
        # The off marks of the gateway: the last one since its previous boot.
        marks = [field.mark(T0 + ms, "off 0") for ms in (50000, 99000, 225000)]
        f = field.build(_boards_of(self.runs()), marks=marks)
        lines = field.restarts(f)
        self.assertEqual(
            lines[0],
            "Times: events polled once a second, minute records every R (R = 10 s, their"
            " median spacing); P = 30 s, the gateway's presence period. Settled: the node's"
            " first minute record attached, grounded and on the gateway's new version (the"
            " simulator's RootReboot), after its previous one; its bound, the worst of 500"
            " simulated seeds, by its state at the return: 2.2 P attached (a short restart),"
            " 5.4 P detached (a long one, beyond the nodes' silence limit), ? not placed"
            " then. The restart short, long or mixed by its nodes; its reset cause for"
            " information only (the RST button reads as a power-on, like a power cut)."
            " Delivered: the gateway's first minute record counting a test message of the"
            " node, after its previous one. Test messages failed from 2 P before to 7 P"
            " after the return, detaches in the 2 P after it.",
        )
        head = (
            "| box | attached at return | bound (P) | settled (s) | settled (P) | within bound"
            " | delivered (s) | test messages failed | detaches |"
        )
        sep = "|---|---|---|---|---|---|---|---|---|"
        self.assertEqual(
            lines[1:],
            [
                "",
                # A power-on, yet short: the nodes were still attached.
                "Boot 2 of the gateway at 10:01:40 (t 100.0 s), 1 s after the off mark: short"
                " restart, reset power; version 3 to 4.",
                "",
                head,
                sep,
                "| relay1 (1) | yes | 2.2 (short) | 10.0 to 20.0 | 0.3 to 0.7 | yes"
                " | 30.0 to 40.0 | 2 | 1 |",
                # Settled across the bound (66 s): undecided.
                "| leaf (3) | yes | 2.2 (short) | 60.0 to 70.0 | 2.0 to 2.3 | ? | 40.0 to 50.0"
                " | 0 | 0 |",
                "",
                "Boot 3 of the gateway at 10:05:00 (t 300.0 s), 75 s after the off mark: long"
                " restart, reset power; version 4 to 5.",
                "",
                head,
                sep,
                "| relay1 (1) | no | 5.4 (long) | 90.0 to 100.0 | 3.0 to 3.3 | yes | - | 1 | 0 |",
                "| relay2 (2) | - | ? | not seen | - | - | - | 0 | 0 |",
                "| leaf (3) | no | 5.4 (long) | 170.0 to 180.0 | 5.7 to 6.0 | no | - | 0 | 0 |",
            ],
        )
        # The gateway's boots without end line are its restarts, not switch-offs.
        self.assertEqual((field.offs(f), field.switch_offs(f)), ([], ["No switch-off."]))

    def test_mixed(self):
        # Relay1 still attached at the gateway's return, relay2 detached
        # before it, the leaf not up yet: a mixed restart. At the gateway's
        # third boot, no node placed, no off mark since its second boot.
        gateway = [[_boot(1, T0, 0), _min(1, 10000)], [_boot(2, T0 + 100000, 0), _min(2, 10000)]]
        gateway.append([_boot(3, T0 + 400000, 0)])
        relay1 = [_boot(1, T0, 1), _ev(1, 5000, "attach", par=0, rank=8), _min(1, 150000)]
        relay2 = [_boot(1, T0, 2), _ev(1, 5000, "attach", par=0, rank=8)]
        relay2 += [_ev(1, 90000, "detach", was=0), _min(1, 150000)]
        leaf = [_boot(1, T0 + 150000, 3), _min(1, 10000)]
        runs = {0: gateway, 1: [relay1], 2: [relay2], 3: [leaf]}
        f = field.build(_boards_of(runs), marks=[field.mark(T0 + 90000, "off 0")])
        self.assertEqual(
            field.restarts(f)[2:],
            [
                "Boot 2 of the gateway at 10:01:40 (t 100.0 s), 10 s after the off mark: mixed"
                " restart, reset hard; version - to -.",
                "",
                "| box | attached at return | bound (P) | settled (s) | settled (P) | within bound"
                " | delivered (s) | test messages failed | detaches |",
                "|---|---|---|---|---|---|---|---|---|",
                "| relay1 (1) | yes | 2.2 (short) | not seen | - | - | - | 0 | 0 |",
                "| relay2 (2) | no | 5.4 (long) | not seen | - | - | - | 0 | 0 |",
                "| leaf (3) | - | ? | not seen | - | - | - | 0 | 0 |",
                "",
                "Boot 3 of the gateway at 10:06:40 (t 400.0 s): restart, no node placed then,"
                " reset hard; version - to -.",
            ],
        )

    def test_settled_and_delivered(self):
        runs = self.runs()
        f = field.build(_boards_of(runs))
        relay1 = f.boots[1]
        self.assertEqual(field.settled(relay1, T0 + 100000, None, 4), (T0 + 110000, T0 + 120000))
        # A minute record right at the return: settled from the return on.
        self.assertEqual(field.settled(relay1, T0 + 115000, None, 4), (T0 + 115000, T0 + 120000))
        self.assertEqual(field.settled(relay1, T0 + 100000, T0 + 119999, 4), None)
        self.assertEqual(field.settled(relay1, T0 + 100000, None, 6), None)
        again = f.boots[0][1]
        self.assertEqual(field.delivered(again, 1), (T0 + 130000, T0 + 140000))
        self.assertEqual(field.delivered(again, 2), None)

    def test_none(self):
        runs = self.runs()
        runs[0] = runs[0][:1]
        self.assertEqual(field.restarts(field.build(_boards_of(runs))), ["No gateway restart."])


class SwitchOffs(unittest.TestCase):
    def runs(self):
        # Relay1 loses power: its last line at 100 s, its next boot at 300 s.
        # The gateway counts its frames up to its minute record of 110 s, the
        # leaf up to that of 115 s; its test messages every 10 s. The leaf,
        # behind it, detaches at 185 s, attaches to relay2 at 188 s, grounded
        # at 190 s.
        gateway = [_boot(1, T0, 0), _ev(1, 500, "attach", par=None, rank=0)]
        gateway += [_min(1, 10000 * k, nb=[_nb(1, min(k, 11))]) for k in range(1, 31)]
        # Frames of its next boot, from 300 s: not of the boot switched off.
        gateway.append(_min(1, 310000, nb=[_nb(1, 12)]))
        gateway += [
            _record(1, 60000, "rp", {"o": 7, "par": 0}),
            _record(1, 95000, "rp", {"o": 1, "par": 0}),
            _record(1, 111000, "rp", {"o": 1, "par": 0}),
            _record(1, 310000, "rp", {"o": 1, "par": 0}),  # its next boot's
            _record(1, 320000, "stop"),
        ]
        relay1 = [_boot(1, T0, 1), _ev(1, 5000, "attach", par=0, rank=8)]
        relay1 += [
            _min(1, 10000 * k, tt={"n": k - 1, "ok": k - 1, "ref": [], "fail": []})
            for k in range(1, 11)
        ]
        back = [_boot(2, T0 + 300000, 1, reset="power"), _record(2, 10000, "stop")]
        relay2 = [_boot(1, T0, 2), _ev(1, 4000, "attach", par=0, rank=8)]
        relay2.append(_record(1, 310000, "stop"))
        leaf = [
            _boot(1, T0, 3),
            _ev(1, 3000, "attach", par=1, rank=16),
            _ev(1, 3000, "grounded"),
        ]
        leaf += [_min(1, 5000 + 10000 * k, nb=[_nb(1, min(k + 1, 12))]) for k in range(30)]
        leaf += [
            _ev(1, 185000, "detach", was=1),  # without its ungrounded event
            _ev(1, 188000, "attach", par=2, rank=16),
            _ev(1, 190000, "grounded"),
            _record(1, 300000, "stop"),
        ]
        for t, port in ((100000, 110), (150000, 110), (170000, 7), (200000, 110), (260000, 110)):
            leaf.append(_ev(1, t, "fail", dst=0, port=port, seq=t // 1000, why=3))
        return {0: [gateway], 1: [relay1, back], 2: [relay2], 3: [leaf]}

    HEAD = [
        "",
        "| child | left it (s) | attached elsewhere (s) | grounded elsewhere (s)"
        " | new parent | test messages failed |",
        "|---|---|---|---|---|---|",
    ]

    def test_inferred(self):
        f = field.build(_boards_of(self.runs()))
        # From the leaf's window (105 s, 115 s] to its end plus 10 s.
        self.assertEqual(
            field.offs(f),
            [{"n": 1, "lo": T0 + 105000, "hi": T0 + 125000, "how": "power", "last": T0 + 100000}],
        )
        lines = field.switch_offs(f)
        self.assertEqual(
            lines[0],
            field._resolution(f)
            + " T_off: an off mark, else inferred from the box's last line and the last minute"
            ' record of another box hearing its frames; times from T_off in s, "a to b" over'
            ' its interval, "≤ b" without upper end. Alarms: the gateway\'s late and silent'
            " states of the box, 2.5 P and 4.5 P after its last presence received.",
        )
        self.assertEqual(
            lines[1:],
            [
                "",
                "relay1 (1) off between 10:01:45 (t 105.0 s) and 10:02:05 (no end line, power);"
                " the gateway's alarms: late 61.0 to 81.0, silent 121.0 to 141.0 (its last"
                " presence 10:01:51).",
            ]
            + self.HEAD
            # Failures from 105 s to 2 P after grounded elsewhere.
            + ["| leaf (3) | 60.0 to 80.0 | 63.0 to 83.0 | 65.0 to 85.0 | 2 | 2 |"],
        )

    def test_marked(self):
        marks = [field.mark(T0 + 108000, "off 1"), field.mark(T0 + 90000, "off 7")]
        f = field.build(_boards_of(self.runs()), marks=marks)
        # The mark wins over the inferred switch-off of the same boot.
        self.assertEqual(
            field.offs(f),
            [
                {"n": 7, "lo": T0 + 90000, "hi": T0 + 90000, "how": "mark", "last": None},
                {"n": 1, "lo": T0 + 108000, "hi": T0 + 108000, "how": "mark", "last": T0 + 100000},
            ],
        )
        self.assertEqual(
            field.switch_offs(f)[1:],
            [
                "",
                "box 7 off at 10:01:30 (t 90.0 s) (mark); the gateway's alarms: late 45.0,"
                " silent 105.0 (its last presence 10:01:00).",
                "",
                "No child of it then.",
                "",
                "relay1 (1) off at 10:01:48 (t 108.0 s) (mark); the gateway's alarms: late 78.0,"
                " silent 138.0 (its last presence 10:01:51).",
            ]
            + self.HEAD
            + ["| leaf (3) | 77.0 | 80.0 | 82.0 | 2 | 2 |"],
        )

    def test_marked_another_boot(self):
        # A mark during relay1's next boot: a switch-off of its own, the
        # inferred one kept; the leaf no longer its child then.
        marks = [field.mark(T0 + 305000, "off 1")]
        f = field.build(_boards_of(self.runs()), marks=marks)
        self.assertEqual(
            [(o["lo"] - T0, o["how"]) for o in field.offs(f)],
            [(105000, "power"), (305000, "mark")],
        )
        lines = field.switch_offs(f)
        self.assertEqual(
            lines[-3:],
            [
                "relay1 (1) off at 10:05:05 (t 305.0 s) (mark, its journal going on to"
                " 10:05:10); the gateway's alarms: late 80.0, silent 140.0 (its last presence"
                " 10:05:10).",
                "",
                "No child of it then.",
            ],
        )

    def test_no_upper_bound(self):
        # Relay2's last line at 50 s, later than the window in which the
        # gateway last counted its frames, (0, 10 s], plus one presence
        # period: no upper bound. No next boot: how unknown.
        gateway = [_boot(1, T0, 0), _ev(1, 500, "attach", par=None, rank=0)]
        gateway += [_min(1, 10000 * k, nb=[_nb(2, 3)]) for k in range(1, 9)]
        gateway += [_record(1, 45000, "rp", {"o": 2, "par": 0}), _record(1, 90000, "stop")]
        relay2 = [_boot(1, T0, 2), _ev(1, 4000, "attach", par=0, rank=8)]
        relay2 += [_min(1, t) for t in range(10000, 60000, 10000)]
        f = field.build(_boards_of({0: [gateway], 2: [relay2]}))
        self.assertEqual(
            field.offs(f),
            [{"n": 2, "lo": T0 + 50000, "hi": None, "how": "unknown", "last": T0 + 50000}],
        )
        self.assertEqual(
            field.switch_offs(f)[1:],
            [
                "",
                "relay2 (2) off after 10:00:50 (t 50.0 s) (no end line, unknown); the gateway's"
                " alarms: late ≤ 70.0, silent ≤ 130.0 (its last presence 10:00:45).",
                "",
                "No child of it then.",
            ],
        )


def _tt_row(node, received, expected, more=(0, 0, 0, 0, 1), latency=(0, None, None, None)):
    # A gateway's test traffic row of node (boot 1): duplicates, reordered,
    # late, stale, node boots in more; samples, median, p90, max in latency.
    return [node, 1, received, expected] + list(more) + list(latency)


def _gw_tt(rows, mal=0, q=0):
    return {"o": rows, "mal": mal, "q": q, "ovf": 0}


def _own(n, ok, ref=(), fail=()):
    # A node's test traffic totals (``tt``).
    return {"n": n, "ok": ok, "ref": [list(p) for p in ref], "fail": [list(p) for p in fail]}


def _table(lines):
    # The table rows of a section, and its lines of losses at the gateway.
    return [line for line in lines if line.startswith("| ") or line.startswith("Lost")]


class Delivery(unittest.TestCase):
    def runs(self):
        # Gateway: boot 1 at T0, restarted at 100 s (boot 2). Box 3 has no
        # journal; relay2's only boot lost its boot record (its first minute
        # record the baseline).
        base = [
            _boot(1, T0, 0),
            _min(1, 10000, tt=_gw_tt([_tt_row(1, 3, 3, latency=(3, 100, 300, 400))])),
            _min(
                1,
                20000,
                tt=_gw_tt(
                    [
                        _tt_row(1, 5, 6, (1, 0, 0, 0, 1), (2, 200, 500, 900)),
                        _tt_row(3, 2, 2, latency=(2, 50, 60, 70)),
                    ]
                ),
            ),
            _min(
                1,
                30000,
                tt=_gw_tt(
                    [
                        _tt_row(1, 8, 10, (1, 1, 0, 0, 1), (3, 150, 250, 300)),
                        _tt_row(3, 4, 4, (0, 0, 1, 0, 1)),
                    ],
                    mal=1,
                ),
            ),
        ]
        again = [
            _boot(2, T0 + 100000, 0),
            _min(
                2, 10000, tt=_gw_tt([_tt_row(1, 2, 3, (0, 0, 0, 1, 1), (2, 400, 800, 1000))], q=2)
            ),
        ]
        relay1 = [
            [
                _boot(1, T0, 1),
                _min(1, 10000, tt=_own(3, 3)),
                _min(1, 20000, tt=_own(6, 5, ref=[(-2, 1)])),
                _min(1, 30000, tt=_own(10, 9, ref=[(-2, 1)], fail=[(3, 1)])),
            ],
            [_boot(2, T0 + 60000, 1), _min(2, 10000, tt=_own(6, 6, fail=[(3, 1), (5, 2)]))],
        ]
        relay2 = [
            _record(4, 40000, "clock", {"utc": T0 + 40000}),
            _min(4, 50000, tt=_own(20, 20)),
            _min(4, 60000, tt=_own(24, 23, fail=[(3, 1)])),
        ]
        return {0: [base, again], 1: relay1, 2: [relay2]}

    def test_figures(self):
        marks = [field.mark(T0 + 15000, "phase a"), field.mark(T0 + 105000, "phase b")]
        f = field.build(_boards_of(self.runs()), marks=marks)
        lines = field.delivery(f)
        self.assertEqual(lines[0][:13], "Gateway side ")
        self.assertEqual(
            _table(lines),
            [
                "| box | phase | received | expected | share | duplicates | reordered | late"
                " | stale | node boots |",
                # Phase a: the increase from the record of 10 s to that of
                # 30 s; phase b: the gateway's second boot.
                "| relay1 (1) | a | 5 | 7 | 71.4 % | 1 | 1 | 0 | 0 | 0 |",
                "| relay1 (1) | b | 2 | 3 | 66.7 % | 0 | 0 | 0 | 1 | 1 |",
                "| relay1 (1) | all | 10 | 13 | 76.9 % | 1 | 1 | 0 | 1 | 2 |",
                "| box 3 | a | 4 | 4 | 100.0 % | 0 | 0 | 1 | 0 | 1 |",
                "| box 3 | b | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 |",
                "| box 3 | all | 4 | 4 | 100.0 % | 0 | 0 | 1 | 0 | 1 |",
                "Lost at the gateway: 1 malformed, 2 queue overflows, 0 beyond its node bound.",
                "| box | submitted | accepted | refused | failed | not seen by the gateway |",
                # Relay1: 16 submitted over its two boots, 13 expected by the gateway.
                "| relay1 (1) | 16 | 15 | 1 (-2 x1) | 4 (3 x2, 5 x2) | 3 |",
                "| relay2 (2) | 4 | 3 | 0 | 1 (3 x1) | - |",
                "| box | samples | periods | median of the period medians (ms) | highest p90 (ms)"
                " | max (ms) |",
                "| relay1 (1) | 10 | 4 | 150 | 800 | 1000 |",
                "| box 3 | 2 | 1 | 50 | 60 | 70 |",
            ],
        )

    def test_increase(self):
        f = field.build(_boards_of(self.runs()))
        get = field.row_of(1)
        self.assertEqual(
            field.increase(f.boots[0], get, T0 + 10000, T0 + 29999),
            {
                "received": 2,
                "expected": 3,
                "duplicates": 1,
                "reordered": 0,
                "late": 0,
                "stale": 0,
                "boots": 0,
            },
        )
        self.assertEqual(field.increase(f.boots[0], get, None, T0 + 9999), {})
        self.assertEqual(field.increase(f.boots[2], field.sent)["submitted"], 4)
        self.assertEqual(field.increase(f.boots[0], field.sent), {})
        self.assertEqual(
            field.delivery(field.build(_boards_of({1: [[_boot(1, T0, 1)]]}))), ["No test traffic."]
        )


class Duty(unittest.TestCase):
    def test_per_boot(self):
        # Gateway: a power-on, its window empty at boot; relay1: a boot after
        # a reset (its window carried over) after one whose boot record was
        # removed (its first minute record the counters' baseline).
        base = [_boot(1, T0, 0, reset="power")]
        for t, dc, link in (
            (1800000, 9000, {"dw": 0, "ddr": 0}),
            (3600000, 16200, {"dw": 1, "ddr": 0}),
            (3610000, 32400, {"dw": 1, "ddr": 0}),
            (3700000, 20000, {"dw": 2, "ddr": 1}),
        ):
            base.append(_min(1, t, dc=dc, link=link))
        cut = [_record(4, 7100000, "clock", {"utc": T0 - 200000})]
        cut += [_min(4, 7200000, dc=100, link={"dw": 3}), _min(4, 7260000, dc=200, link={"dw": 5})]
        relay1 = [_boot(5, T0, 1), _min(5, 60000, dc=3000), _min(5, 70000)]
        f = field.build(_boards_of({0: [base], 1: [cut, relay1]}))
        lines = field.duty(f)
        self.assertTrue("Budget: the profile's, 324000 ms per 3600 s" in lines[0])
        self.assertEqual(
            lines[2:],
            [
                "| box | boot | reset | max dc (ms) | at (UTC) | of the budget | first hour"
                " | waits | drops |",
                "|---|---|---|---|---|---|---|---|---|",
                # The first hour: the record of t 3600 s, the last within it.
                "| base (0) | 1 | power | 32400 | 11:00:10 | 10.0 % | 0.45 % | 2 | 1 |",
                "| relay1 (1) | 4 | - | 200 | 09:59:20 | 0.1 % | - | 2 | 0 |",
                "| relay1 (1) | 5 | hard | 3000 | 10:01:00 | 0.9 % | ≤ 5.00 % | - | - |",
            ],
        )


MARKS_BASE = DIR + "/marks_base"
MARKS_NODE = DIR + "/marks_box1"
MARKS_OUT = DIR + "/marks_out"


class CommandLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _fresh(MARKS_BASE)
        _write(
            MARKS_BASE,
            1,
            [
                (0, "boot", _boot(1, T0, 0)),
                (500, "ev", {"e": "attach", "par": None, "rank": 0}),
                (20000, "stop", None),
            ],
        )
        _fresh(MARKS_NODE)
        _write(
            MARKS_NODE,
            1,
            [
                (0, "boot", _plain_boot(1, 0, T0 + 1000)),
                (2000, "ev", {"e": "attach", "par": 0, "rank": 8}),
                (15000, "stop", None),
            ],
        )
        _fresh(MARKS_OUT)
        cls.marks = MARKS_OUT + "/marks.txt"
        with open(cls.marks, "w") as f:
            f.write("# phone\n2026-11-18T11:00:05+01:00 phase one\n")
        cls.bad = MARKS_OUT + "/bad.txt"
        with open(cls.bad, "w") as f:
            f.write("2026-11-18T11:00:05+01:00 phase one\n2026-11-18T11:00:06 off 1\n")

    def _main(self, args):
        out = []
        status = field.main(["field.py", "--out", MARKS_OUT] + args, out.append)
        return status, out

    def test_marks(self):
        args = ["--mark", "2026-11-18T10:00:12Z=off 1", "--marks", self.marks]
        status, printed = self._main(args + [MARKS_BASE, MARKS_NODE])
        self.assertEqual(status, 0)
        start = printed.index("## Marks")
        self.assertEqual(
            printed[start : start + 6],
            [
                "## Marks",
                "",
                "| UTC | t (s) | label |",
                "|---|---|---|",
                "| 2026-11-18 10:00:05.000 | 5.0 | phase one |",
                "| 2026-11-18 10:00:12.000 | 12.0 | off 1 |",
            ],
        )
        with open(MARKS_OUT + "/field.jsonl") as f:
            records = [json.loads(line) for line in f.read().splitlines()]
        self.assertEqual(
            [(r["t"], r["what"], r["arg"]) for r in records if r["k"] == "scn"],
            [(5000, "mark", "phase one"), (12000, "mark", "off 1"), (12000, "switch-off", 1)],
        )

    def test_zoned_bounds(self):
        opts, _ = field.options(["--from", "2026-11-18T11:00:00+01:00", MARKS_NODE])
        self.assertEqual(opts["--from"], T0)

    def test_errors(self):
        for args, status, lines in (
            (
                ["--mark", "2026-11-18T10:00:12Z=off x"],
                2,
                ["field: mark off x: not off ADDRESS", field.USAGE],
            ),
            (
                ["--mark", "2026-11-18T10:00:12Z"],
                2,
                ["field: mark 2026-11-18T10:00:12Z: not UTC=LABEL", field.USAGE],
            ),
            (
                ["--marks", self.bad],
                1,
                ["field: %s line 2: time 2026-11-18T11:00:06: no zone (Z or +hh:mm)" % self.bad],
            ),
            (["--marks", MARKS_OUT + "/none"], 1, ["field: %s/none: cannot read" % MARKS_OUT]),
        ):
            self.assertEqual(self._main(args + [MARKS_NODE]), (status, lines), args)
