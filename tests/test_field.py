"""Field analysis: the journals of boxes as one trace (tools/field.py).

Journals are hand-built: records as ``sily.journal`` reads them back,
boxes as ``tools/survey.py`` loads them (`_box`), or written by
``sily.journal`` into directories under build/ for the command line.
Unless a test says otherwise, a box's own anchor puts its line of ``t``
at UTC ``T0 + t``.
"""

import json
import os
import unittest

from sily import journal, utc
from tools import field, survey

DIR = "build/test_field"  # relative to the repository root, where the tests run
T0 = utc.days(2026, 11, 18) * utc.DAY_MS + 10 * 3600000  # 2026-11-18 10:00:00 UTC
FP = "99c169d4"  # the network's key fingerprint


def _record(b, t, kind, fields=None):
    r = {"b": b, "t": t, "k": kind}
    r.update(fields or {})
    return r


def _boot(b, t, ms, reset="hard", fingerprint=FP, address=1, name="box1", role="node"):
    fields = {"version": "0.2.0", "build": "abc1234", "reset": reset, "role": role}
    fields.update({"address": address, "name": name, "sf": 7, "fingerprint": fingerprint})
    fields["utc"] = ms
    return _record(b, t, "boot", fields)


def _ev(b, t, e, **fields):
    fields["e"] = e
    return _record(b, t, "ev", fields)


def _box(address, name, role, runs):
    return {"address": address, "name": name, "role": role, "runs": runs, "bad": 0}


def _boards(*boxes):
    return {b["address"]: b for b in boxes}


def _gateway(runs):
    return _box(0, "base", "gateway", runs)


def _node(runs):
    return _box(1, "box1", "node", runs)


def _gw_boot(b, t, ms):
    return _boot(b, t, ms, address=0, name="base", role="gateway")


def _nb(address, d_in, rssi_mean, snr_mean, rssi=-70):
    # A neighbour row, columns `record.NEIGHBOUR_FIELDS`.
    return [address, 8, 50, 50, 128, d_in, 1, 1, 10, rssi, rssi_mean, snr_mean]


def _offset_row(node, boot, offset_t, offset_ms):
    # A gateway's ``tt`` row of node with a clock offset, columns `traffic.FIELDS`.
    return [node, boot, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 0, offset_t, offset_ms]


def _st(t, r, v, p, ps, at, n=1):
    return {"k": "st", "t": t, "n": n, "r": r, "v": v, "p": p, "ps": ps, "at": at}


DETACHED = (255, None, None, [], False)


def _of(f, n=None, kinds=None):
    """The records of f (a `field.Field`) between hdr and eof, of box n
    (a link's observer) and of kinds, without their index."""
    out = []
    for r in f.records[1:-1]:
        who = r["n"] if "n" in r else r.get("d")
        if (n is None or who == n) and (kinds is None or r["k"] in kinds):
            r = dict(r)
            del r["i"]
            out.append(r)
    return out


def _fresh(path):
    for name in ("build", DIR, path):
        try:
            os.mkdir(name)
        except OSError:
            pass
    for name in os.listdir(path):
        os.remove(path + "/" + name)


def _write(path, boot, lines):
    j = journal.Journal(path, boot, lambda: 0)
    j.open()
    for t, kind, fields in lines:
        j.write(t, kind, fields)
    j.close()


class Constants(unittest.TestCase):
    def test_simulator_values(self):
        # Copied in tools/field.py, not imported: mesh.link (sim.trace
        # imports it) needs the AES of the unix port, which CPython lacks.
        try:
            from mesh import link
            from sily import nodes
            from sim import trace
        except ImportError:
            self.skipTest("mesh.link needs the unix port's AES")
        self.assertEqual(field.FORMAT, trace.FORMAT)
        self.assertEqual(field.PRESENCE_FRAME, link.PRESENCE_FRAME)
        self.assertEqual(
            (field.OK_HALVES, field.LATE_HALVES), (nodes.OK_HALVES, nodes.LATE_HALVES)
        )


class Placement(unittest.TestCase):
    def test_by_own_anchors(self):
        gateway = [
            _gw_boot(2, 1000, T0 + 1000),
            _ev(2, 1500, "attach", par=None, rank=0),
            _record(2, 40000, "stop"),
        ]
        # The node's page at its t 6000: its boot record 1000 earlier.
        node = [
            _boot(5, 5000, None),
            _record(5, 6000, "clock", {"utc": T0 + 30500}),
            _ev(5, 7000, "attach", par=0, rank=8),
            _record(5, 9000, "stop"),
        ]
        f = field.build(_boards(_gateway([gateway]), _node([node])))
        self.assertEqual((f.utc0, f.last), (T0 + 1000, T0 + 40000))
        boot = {"reset": "hard", "version": "0.2.0", "build": "abc1234"}
        expected = [
            dict({"k": "boot", "t": 0, "n": 0, "b": 2}, **boot),
            _st(0, *DETACHED, n=0),
            # Not placed before its first line.
            {"k": "down", "t": 0, "n": 1, "how": "unplaced", "off": 28500},
            _st(500, 0, None, None, [], True, n=0),
            dict({"k": "boot", "t": 28500, "n": 1, "b": 5}, **boot),
            _st(28500, *DETACHED),
            _st(30500, 8, None, 0, [], True),
            {"k": "down", "t": 32500, "n": 1, "how": "stop", "off": 6500},
            {"k": "down", "t": 39000, "n": 0, "how": "stop", "off": 0},
        ]
        self.assertEqual(_of(f), expected)
        self.assertEqual(f.records[-1]["t"], 39000)

    def test_by_the_gateway_offsets(self):
        # The gateway's clock (UTC T0 + t) received the node's message of
        # its t 40000 at its 65000: the node's UTC is its t + T0 + 25000,
        # whatever the node's own anchor says.
        tt = {"o": [_offset_row(1, 3, 40000, 25000)], "mal": 0, "q": 0, "ovf": 0}
        gateway = [
            _gw_boot(2, 0, T0),
            _record(2, 60000, "min", {"tt": tt}),
            _record(2, 70000, "stop"),
        ]
        node = [
            _boot(3, 5000, None),
            _record(3, 6000, "clock", {"utc": T0 + 999999}),
            _record(3, 50000, "stop"),
        ]
        f = field.build(_boards(_gateway([gateway]), _node([node])))
        self.assertEqual(
            _of(f, 1, ("boot", "down")),
            [
                {"k": "down", "t": 0, "n": 1, "how": "unplaced", "off": 30000},
                {
                    "k": "boot",
                    "t": 30000,
                    "n": 1,
                    "b": 3,
                    "reset": "hard",
                    "version": "0.2.0",
                    "build": "abc1234",
                },
                {"k": "down", "t": 75000, "n": 1, "how": "stop", "off": 0},
            ],
        )
        self.assertEqual(_of(f, 0, ("down",))[0]["off"], 5000)

    def _left_out(self):
        return [
            [_record(1, 5000, "safe", {"why": ["file: /config.json missing"]})],
            [_boot(2, 5000, T0 + 10000, fingerprint="0badf00d"), _record(2, 9000, "stop")],
            [_boot(3, 5000, None), _record(3, 9000, "stop")],
            [_boot(4, 5000, T0 + 100000), _record(4, 20000, "stop")],
            [_boot(5, 5000, None, reset="power")],
        ]

    def test_boots_left_out(self):
        gateway = [_gw_boot(1, 0, T0), _record(1, 600000, "stop")]
        f = field.build(_boards(_gateway([gateway]), _node(self._left_out())))
        self.assertEqual(
            f.counts[1],
            {
                "boots": 5,
                "placed": 1,
                "lines": 2,
                "other address": 0,
                "safe mode": 1,
                "other network": 1,
                "no anchor": 2,
                "outside --from/--to": 0,
            },
        )
        self.assertEqual(
            _of(f, 1, ("boot", "down")),
            [
                {"k": "down", "t": 0, "n": 1, "how": "unplaced", "off": 100000},
                {
                    "k": "boot",
                    "t": 100000,
                    "n": 1,
                    "b": 4,
                    "reset": "hard",
                    "version": "0.2.0",
                    "build": "abc1234",
                },
                # Boot 5 unplaced after it.
                {"k": "down", "t": 115000, "n": 1, "how": "stop", "off": 485000, "unplaced": 1},
            ],
        )

    def test_no_network_check_without_the_gateway(self):
        f = field.build(_boards(_node(self._left_out())))
        c = f.counts[1]
        self.assertEqual((c["placed"], c["other network"], c["no anchor"]), (2, 0, 2))
        downs = _of(f, 1, ("down",))
        self.assertEqual(
            downs[0], {"k": "down", "t": 4000, "n": 1, "how": "stop", "off": 86000, "unplaced": 1}
        )
        self.assertEqual(downs[0]["t"] + downs[0]["off"], _of(f, 1, ("boot",))[1]["t"])
        # The earliest box: no unplaced down before it.
        self.assertEqual(_of(f, 1)[0]["k"], "boot")

    def test_nothing_placed(self):
        f = field.build(_boards(_node([[_boot(3, 5000, None)]])))
        self.assertEqual((f.records, f.utc0, f.last), ([], None, None))
        self.assertEqual(f.counts[1]["no anchor"], 1)

    def test_clamped_non_decreasing(self):
        # A page puts the clock 1 s back at t 5000: the lines after it
        # cannot go before the attach at t 4500.
        run = [
            _boot(1, 0, T0 + 10000),
            _ev(1, 4500, "attach", par=0, rank=8),
            _record(1, 5000, "clock", {"utc": T0 + 14000}),
            _ev(1, 5200, "parent", par=5, was=0, rank=9),
            _ev(1, 6000, "rank", rank=10, was=9),
            _record(1, 7000, "stop"),
        ]
        f = field.build(_boards(_node([run])))
        self.assertEqual(
            [(r["k"], r["t"]) for r in _of(f)],
            [("boot", 0), ("st", 0), ("st", 4500), ("st", 4500), ("st", 5000), ("down", 6000)],
        )
        self.assertEqual([r["r"] for r in _of(f, kinds=("st",))], [255, 8, 9, 10])

    def test_from_to(self):
        hour = 3600000
        runs = [
            [
                _boot(k + 1, 0, T0 + k * hour),
                _record(k + 1, 50000, "min"),
                _record(k + 1, 100000, "stop"),
            ]
            for k in range(3)
        ]
        boards = _boards(_node(runs))
        # The second boot straddles both bounds: kept whole.
        f = field.build(boards, None, T0 + hour + 50000, T0 + hour + 60000)
        self.assertEqual((f.counts[1]["placed"], f.counts[1]["outside --from/--to"]), (1, 2))
        self.assertEqual(f.utc0, T0 + hour)
        self.assertEqual(
            [(r["k"], r["t"], r.get("b")) for r in _of(f)],
            [("boot", 0, 2), ("st", 0, None), ("down", 100000, None)],
        )
        self.assertFalse("unplaced" in _of(f, kinds=("down",))[0])
        # A boot ending at --from, a boot starting at --to: kept.
        f = field.build(boards, None, T0 + 100000, T0 + 2 * hour)
        self.assertEqual([r["b"] for r in _of(f, kinds=("boot",))], [1, 2, 3])
        f = field.build(boards, None, T0 + 100001, T0 + 2 * hour - 1)
        self.assertEqual([r["b"] for r in _of(f, kinds=("boot",))], [2])
        f = field.build(boards, None, None, T0 + hour)
        self.assertEqual([r["b"] for r in _of(f, kinds=("boot",))], [1, 2])


class Ends(unittest.TestCase):
    def _downs(self, runs):
        gateway = [_gw_boot(1, 0, T0), _record(1, 300000, "stop")]
        f = field.build(_boards(_gateway([gateway]), _node(runs)))
        return [r for r in _of(f, 1, ("down",)) if r["how"] != "unplaced"]

    def test_power_cut(self):
        # No end line, then a boot whose reset cause is a power-on.
        runs = [
            [_boot(1, 5000, T0 + 5000), _record(1, 15000, "min"), _record(1, 25000, "min")],
            [
                _boot(2, 6000, T0 + 100000, reset="power"),
                _record(2, 16000, "min"),
                _record(2, 20000, "stop"),
            ],
        ]
        self.assertEqual(
            self._downs(runs),
            [
                {"k": "down", "t": 25000, "n": 1, "how": "power", "last": 1, "off": 75000},
                {"k": "down", "t": 114000, "n": 1, "how": "stop", "off": 186000},
            ],
        )

    def test_host_line_after_the_stop(self):
        # make journal's end anchor (tools/box.py) after the stop line: the
        # boot still ends at the stop line.
        host = {"utc": T0 + 21480, "rtc": T0 + 21490, "n": 8, "spread": 9, "set": -10}
        runs = [
            [
                _boot(1, 5000, T0 + 5000),
                _record(1, 15000, "min"),
                _record(1, 20000, "stop"),
                _record(1, 21500, "host", host),
            ]
        ]
        self.assertEqual(
            self._downs(runs),
            [{"k": "down", "t": 20000, "n": 1, "how": "stop", "off": 280000}],
        )
        boots, counts = field.place(_boards(_gateway([[_gw_boot(1, 0, T0)]]), _node(runs)))
        self.assertEqual([r["k"] for _, r in boots[1][0]["lines"]], ["boot", "min", "stop"])
        self.assertEqual((counts[1]["placed"], counts[1]["lines"]), (1, 3))

    def test_reset_and_unknown(self):
        runs = [
            [_boot(1, 5000, T0 + 5000), _record(1, 15000, "min")],
            [_boot(2, 6000, T0 + 100000, reset="watchdog"), _record(2, 16000, "min")],
        ]
        self.assertEqual(
            self._downs(runs),
            [
                {"k": "down", "t": 15000, "n": 1, "how": "reset", "last": 1, "off": 85000},
                {"k": "down", "t": 110000, "n": 1, "how": "unknown", "last": 1, "off": 190000},
            ],
        )

    def test_fatal(self):
        runs = [
            [
                _boot(1, 5000, T0 + 5000),
                _record(1, 8000, "fatal", {"err": "OSError(5,)", "tb": "Traceback"}),
            ]
        ]
        self.assertEqual(
            self._downs(runs),
            [
                {
                    "k": "down",
                    "t": 8000,
                    "n": 1,
                    "how": "fatal",
                    "err": "OSError(5,)",
                    "off": 292000,
                }
            ],
        )


class States(unittest.TestCase):
    def test_events_and_minute_heads(self):
        head = {"att": 1, "par": 0, "rank": 8, "ver": 1, "seq": 3, "mem": [0, 5], "q": 2}
        node = [
            _boot(1, 0, T0),
            _ev(1, 2000, "attach", par=0, rank=8),
            _record(1, 10000, "min", head),
            # Journaled after the minute record, from its callback's time.
            _ev(1, 9000, "fail", dst=0, port=110, seq=4, why=3),
            _ev(1, 12000, "parent", par=5, was=0, rank=9),
            _ev(1, 13000, "rank", rank=10, was=9),
            _ev(1, 13000, "grounded"),
            _record(1, 20000, "min", dict(head, par=5, rank=10, mem=[5, 0])),
            _ev(1, 25000, "detach", was=5),
            _record(1, 30000, "min", dict(head, att=0, par=None, rank=255, mem=[], q=0)),
            _record(1, 31000, "stop"),
        ]
        f = field.build(_boards(_node([node])))
        self.assertEqual(
            _of(f, kinds=("st", "q", "fail")),
            [
                _st(0, *DETACHED),
                _st(2000, 8, None, 0, [], True),
                {"k": "fail", "t": 9000, "n": 1, "d": 0, "p": 110, "q": 4, "why": 3},
                _st(10000, 8, 1, 0, [0, 5], True),
                {"k": "q", "t": 10000, "n": 1, "q": 2},
                _st(12000, 9, 1, 5, [0, 5], True),
                _st(13000, 10, 1, 5, [0, 5], True),
                _st(20000, 10, 1, 5, [5, 0], True),
                _st(25000, 255, 1, None, [5, 0], False),
                _st(30000, 255, 1, None, [], False),
                {"k": "q", "t": 30000, "n": 1, "q": 0},
            ],
        )

    def test_root_version(self):
        head = {"att": 1, "par": None, "rank": 0, "mem": [], "q": 0}
        gateway = [
            _gw_boot(1, 0, T0),
            _ev(1, 500, "attach", par=None, rank=0),
            # Version 0 and no sequence yet: no version.
            _record(1, 10000, "min", dict(head, ver=0, seq=None)),
            _record(1, 20000, "min", dict(head, ver=1, seq=7)),
            # A journal written before ``seq``: the version as it is.
            _record(1, 30000, "min", {"ver": 2}),
            _record(1, 31000, "stop"),
        ]
        f = field.build(_boards(_gateway([gateway])))
        self.assertEqual(
            _of(f, kinds=("st",)),
            [
                _st(0, *DETACHED, n=0),
                _st(500, 0, None, None, [], True, n=0),
                _st(20000, 0, 1, None, [], True, n=0),
                _st(30000, 0, 2, None, [], True, n=0),
            ],
        )


class Counters(unittest.TestCase):
    def test_deltas(self):
        m1 = {
            "link": {"tf": 3, "rf": 5, "sen": 3, "bsy": 0},
            "rt": {"nev": 1, "sw": 0, "adv": 2},
            "radio": {"hdr": 1, "tx": 3, "err": None},
            "tt": {"n": 1, "ok": 1, "ref": [], "fail": []},
        }
        m2 = {
            # A counter-behind notice counter, absent until not zero.
            "link": {"tf": 7, "rf": 5, "sen": 8, "bsy": 1, "jmp": 1},
            "rt": {"nev": 1, "sw": 1, "adv": 2},
            "radio": {"hdr": 1, "tx": 7, "err": None},
            "tt": {"n": 4, "ok": 2, "ref": [[-3, 2]], "fail": [[3, 1], [4, 2]]},
        }
        runs = [
            [
                _boot(1, 0, T0),
                _record(1, 10000, "min", m1),
                _record(1, 20000, "min", m2),
                _record(1, 30000, "min", m2),  # nothing changed
                _record(1, 31000, "stop"),
            ],
            [
                _boot(2, 0, T0 + 60000),
                _record(2, 10000, "min", {"link": {"tf": 2, "rf": 1, "sen": 2, "bsy": 0}}),
                _record(2, 11000, "stop"),
            ],
        ]
        # A gateway's test traffic rows are not counters.
        tt = {"o": [[1, 1, 3, 3, 0, 0, 0, 0, 1, 0, None, None, None]], "mal": 0, "q": 0, "ovf": 0}
        gateway = [
            _gw_boot(1, 0, T0),
            _record(1, 10000, "min", {"link": {"tf": 2}, "tt": tt}),
            _record(1, 80000, "stop"),
        ]
        f = field.build(_boards(_gateway([gateway]), _node(runs)))
        self.assertEqual(
            _of(f, 1, ("cnt",)),
            [
                {
                    "k": "cnt",
                    "t": 10000,
                    "n": 1,
                    "c": {
                        "tx_frames": 3,
                        "rx_frames": 5,
                        "senses": 3,
                        "neighbour_evictions": 1,
                        "adverts": 2,
                        "radio_hdr_err": 1,
                        "radio_tx": 3,
                        "test_submitted": 1,
                        "test_accepted": 1,
                    },
                },
                {
                    "k": "cnt",
                    "t": 20000,
                    "n": 1,
                    "c": {
                        "tx_frames": 4,
                        "senses": 5,
                        "busy": 1,
                        "jumps": 1,
                        "switches": 1,
                        "radio_tx": 4,
                        "test_submitted": 3,
                        "test_accepted": 1,
                        "test_refused": 2,
                        "test_failed": 3,
                    },
                },
                # From 0 again at the next boot.
                {
                    "k": "cnt",
                    "t": 70000,
                    "n": 1,
                    "c": {"tx_frames": 2, "rx_frames": 1, "senses": 2},
                },
            ],
        )
        self.assertEqual(
            _of(f, 0, ("cnt",)), [{"k": "cnt", "t": 10000, "n": 0, "c": {"tx_frames": 2}}]
        )
        # The last minute record of each boot, summed.
        self.assertEqual(
            f.records[-1],
            {
                "k": "eof",
                "i": len(f.records) - 1,
                "t": 80000,
                "stats": {
                    "0": [2, 0, 0, 0, 0, 0, 0, 0, 0, 0],
                    "1": [9, 0, 0, 6, 0, 0, 0, 0, 10, 1],
                },
            },
        )

    def test_boot_record_removed(self):
        # The journal's bound removed the boot's start: its first minute
        # record is the counters' baseline.
        head = {"att": 1, "par": 0, "rank": 8, "ver": 1, "seq": 2, "mem": [0], "q": 0}
        run = [
            _record(7, 4000, "clock", {"utc": T0 + 4000}),
            _record(7, 10000, "min", dict(head, link={"tf": 10})),
            _record(7, 20000, "min", dict(head, link={"tf": 12})),
            _record(7, 21000, "stop"),
        ]
        f = field.build(_boards(_node([run, [_boot(8, 5000, None)]])))
        self.assertEqual(
            _of(f),
            [
                {"k": "boot", "t": 0, "n": 1, "b": 7, "cut": 1},
                _st(6000, 8, 1, 0, [0], True),
                {"k": "cnt", "t": 16000, "n": 1, "c": {"tx_frames": 2}},
                {"k": "down", "t": 17000, "n": 1, "how": "stop", "off": 0, "unplaced": 1},
            ],
        )


class Links(unittest.TestCase):
    def test_thresholds(self):
        rows = [
            [_nb(0, 100, -80, 100)],  # new
            [_nb(0, 91, -82, 95)],  # 9 points, 2 dB: not written
            [_nb(0, 90, -82, 95)],  # 10 points from the last written
            [_nb(0, 90, -79, 95)],  # 3 dB
            [_nb(0, 90, None, None, rssi=-60), _nb(5, 100, -90, 50)],  # no frame: the last RSSI
            [_nb(5, 100, -90, 50)],  # 0 gone
            [_nb(0, 90, -60, None)],  # 0 back, 5 gone
        ]
        run = [_boot(1, 0, T0)]
        run += [_record(1, 10000 * (k + 1), "min", {"nb": rows[k]}) for k in range(len(rows))]
        run.append(_record(1, 80000, "stop"))
        f = field.build(_boards(_node([run])))

        def lk(t, s, up, loss, rssi, snr):
            return {
                "k": "link",
                "t": t,
                "s": s,
                "d": 1,
                "up": up,
                "loss": loss,
                "rssi": rssi,
                "snr": snr,
            }

        self.assertEqual(
            _of(f, kinds=("link",)),
            [
                lk(10000, 0, 1, 0.0, -80, 10.0),
                lk(30000, 0, 1, 0.1, -82, 9.5),
                lk(40000, 0, 1, 0.1, -79, 9.5),
                lk(50000, 0, 1, 0.1, -60, None),
                lk(50000, 5, 1, 0.0, -90, 5.0),
                lk(60000, 0, 0, 0.1, -60, None),
                lk(70000, 0, 1, 0.1, -60, None),
                lk(70000, 5, 0, 0.0, -90, 5.0),
                # The box down: its links too.
                lk(80000, 0, 0, 0.1, -60, None),
            ],
        )


class Trace(unittest.TestCase):
    def test_header(self):
        gateway = [_gw_boot(1, 1000, T0 + 1500), _record(1, 5000, "stop")]
        f = field.build(_boards(_gateway([gateway]), _node([[_boot(2, 0, None)]])))
        self.assertEqual(
            f.records[0],
            {
                "k": "hdr",
                "i": 0,
                "t": 0,
                "fmt": 1,
                "label": "journals of base (0), box1 (1) from 2026-11-18 10:00:01.000 UTC",
                "utc0": T0 + 1000,
                "sf": 7,
                "profile": {"id": 1, "name": "EU 869.525 MHz", "hz": 869525000},
                # 17 bytes at SF7, 125 kHz, CR 4/5: 51.5 ms, rounded up.
                "air": {"bw": 125000, "cr": 5, "preamble": 8, "slot_ms": 52},
                "budget_ms": 324000,
                "window_ms": 3600000,
                "nodes": [
                    {"n": 0, "a": 0, "kind": "board", "root": True, "name": "base"},
                    {"n": 1, "a": 1, "kind": "board", "root": False, "name": "box1"},
                ],
                "links": [],
            },
        )
        # The box never placed: down from time 0 to the end.
        self.assertEqual(
            _of(f, 1), [{"k": "down", "t": 0, "n": 1, "how": "unplaced", "off": 4500}]
        )
        self.assertEqual(f.records[-1]["stats"]["1"], [0] * 10)

    def test_sorted_and_numbered(self):
        # The same times on both boxes: the gateway's records first, each
        # box's in its own order.
        gateway = [
            _gw_boot(1, 0, T0),
            _ev(1, 500, "attach", par=None, rank=0),
            _record(1, 1000, "stop"),
        ]
        node = [_boot(1, 0, T0), _ev(1, 500, "attach", par=0, rank=8), _record(1, 1000, "stop")]
        f = field.build(_boards(_node([node]), _gateway([gateway])))  # the node given first
        self.assertEqual(
            [(r["i"], r["k"], r.get("n"), r["t"]) for r in f.records],
            [
                (0, "hdr", None, 0),
                (1, "boot", 0, 0),
                (2, "st", 0, 0),
                (3, "boot", 1, 0),
                (4, "st", 1, 0),
                (5, "st", 0, 500),
                (6, "st", 1, 500),
                (7, "down", 0, 1000),
                (8, "down", 1, 1000),
                (9, "eof", None, 1000),
            ],
        )

    def test_network_profile(self):
        _fresh(DIR + "/net")
        good = DIR + "/net/good.json"
        bad = DIR + "/net/bad.json"
        with open(good, "w") as f:
            f.write('{"password": "x", "network": "club", "profile": 1, "sf": 7}')
        with open(bad, "w") as f:
            f.write('{"profile": 9}')
        self.assertEqual(field.network_profile(good).name, "EU 869.525 MHz")
        self.assertEqual(field.network_profile(None).ident, 1)
        for path, message in (
            (bad, bad + ": profile 9 unknown"),
            (DIR + "/net/none.json", DIR + "/net/none.json: cannot read"),
        ):
            with self.assertRaises(ValueError) as e:
                field.network_profile(path)
            self.assertEqual(str(e.exception), message)


SNIFFED = T0 - 1500  # UTC of a capture's time 0, before the journals


def _capture(utc0=SNIFFED, label="capture by sniffer spare from 2026-11-18 09:59:58.500 UTC"):
    """A capture's trace (``tools/capture.py``): frames of box 1 (with a
    journal), of box 5 (without) and of an unknown transmitter, each with
    its end, and the states the first two tell; utc0 None: not in the header."""
    hdr = {"k": "hdr", "i": 0, "t": 0, "fmt": 1, "label": label, "sf": 9}
    hdr["profile"] = {"id": 1, "name": "EU 869.525 MHz", "hz": 869525000}
    hdr["air"] = {"bw": 125000, "cr": 5, "preamble": 8, "slot_ms": 206}
    hdr.update({"budget_ms": 324000, "window_ms": 3600000, "links": []})
    hdr["nodes"] = [
        {"n": 0, "a": 0, "kind": "board", "root": True},
        {"n": 1, "a": 1, "kind": "board", "root": False},
        {"n": 5, "a": 5, "kind": "board", "root": False},
        {"n": "sniffer", "kind": "sniffer"},
        {"n": "unknown", "kind": "sniffer"},
    ]
    if utc0 is not None:
        hdr["utc0"] = utc0
    rx = [["sniffer", -80, 10]]
    return [
        hdr,
        {
            "k": "tx",
            "i": 1,
            "t": 1000,
            "n": 1,
            "e": 1100,
            "len": 20,
            "s": 1,
            "r": 8,
            "v": 1,
            "rx": rx,
        },
        {"k": "st", "i": 2, "t": 1000, "n": 1, "r": 8, "v": 1},
        {"k": "end", "i": 3, "t": 1100, "n": 1, "f": ["ok"], "x": 1},
        {
            "k": "tx",
            "i": 4,
            "t": 4000,
            "n": 5,
            "e": 4100,
            "len": 20,
            "s": 5,
            "r": 9,
            "v": 1,
            "rx": rx,
        },
        {"k": "st", "i": 5, "t": 4000, "n": 5, "r": 9, "v": 1, "p": 0, "at": True},
        {"k": "end", "i": 6, "t": 4100, "n": 5, "f": ["ok"], "x": 4},
        {
            "k": "tx",
            "i": 7,
            "t": 7500,
            "n": "unknown",
            "e": 7550,
            "len": 2,
            "err": "length",
            "rx": rx,
        },
        {"k": "end", "i": 8, "t": 7550, "n": "unknown", "f": ["ok"], "x": 7},
        {
            "k": "eof",
            "i": 9,
            "t": 7550,
            "stats": {
                "1": [1, 100, 0, 0, 0, 0, 0, 0, 0, 0],
                "5": [1, 100, 0, 0, 0, 0, 0, 0, 0, 0],
                "unknown": [1, 50, 0, 0, 0, 0, 0, 0, 0, 0],
                "sniffer": [0, 0, 0, 3, 0, 0, 0, 0, 0, 0],
            },
        },
    ]


def _journals():
    # The gateway's and box 1's, placed by their own anchors.
    gateway = [
        _gw_boot(1, 1000, T0 + 1000),
        _ev(1, 1500, "attach", par=None, rank=0),
        _record(1, 6000, "stop"),
    ]
    node = [
        _boot(2, 2000, T0 + 2000),
        _ev(2, 3000, "attach", par=0, rank=8),
        _record(2, 6000, "stop"),
    ]
    return _boards(_gateway([gateway]), _node([node]))


class Capture(unittest.TestCase):
    def test_merged(self):
        boards = _journals()
        f = field.build(boards, capture=_capture())
        # Time 0: the capture's first frame, 500 ms before the journals'
        # first line, floored to the second; the capture's times 500 ms
        # earlier in the trace, the journals' 2000 ms later.
        self.assertEqual((f.utc0, f.last), (T0 - 1000, T0 + 6050))
        self.assertEqual((f.heard.utc0, f.heard.source), (SNIFFED, "header"))
        self.assertEqual(
            [(r["i"], r["k"], r.get("n"), r["t"], r.get("x"), r.get("e")) for r in f.records],
            [
                (0, "hdr", None, 0, None, None),
                (1, "down", 0, 0, None, None),  # nothing of it placed before its boot
                (2, "down", 1, 0, None, None),
                (3, "tx", 1, 500, None, 600),
                (4, "end", 1, 600, 3, None),
                (5, "boot", 0, 2000, None, None),
                (6, "st", 0, 2000, None, None),
                (7, "st", 0, 2500, None, None),
                (8, "boot", 1, 3000, None, None),
                (9, "st", 1, 3000, None, None),
                (10, "tx", 5, 3500, None, 3600),  # the capture's order at one time
                (11, "st", 5, 3500, None, None),  # of a box without journal: kept
                (12, "end", 5, 3600, 10, None),
                (13, "st", 1, 4000, None, None),  # its journal's, not the capture's
                (14, "down", 0, 7000, None, None),
                (15, "down", 1, 7000, None, None),
                (16, "tx", "unknown", 7000, None, 7050),  # after the boxes at one time
                (17, "end", "unknown", 7050, 16, None),
                (18, "eof", None, 7050, None, None),
            ],
        )
        self.assertEqual((f.heard.dropped, f.heard.merged), (1, {"tx": 3, "end": 3, "st": 1}))
        self.assertEqual(f.records[-4]["off"], 50)  # until the trace's end, the capture's
        hdr = f.records[0]
        self.assertEqual(
            [(n["n"], n.get("name")) for n in hdr["nodes"]],
            [(0, "base"), (1, "box1"), (5, None), ("sniffer", None), ("unknown", None)],
        )
        self.assertEqual((hdr["sf"], hdr["air"]["slot_ms"], hdr["utc0"]), (9, 206, T0 - 1000))
        self.assertEqual(
            hdr["label"],
            "journals of base (0), box1 (1) from 2026-11-18 09:59:59.000 UTC;"
            " capture by sniffer spare from 2026-11-18 09:59:58.500 UTC",
        )
        stats = f.records[-1]["stats"]
        self.assertEqual(sorted(stats), ["0", "1", "5", "sniffer", "unknown"])
        self.assertEqual((stats["1"], stats["5"][:2]), ([0] * 10, [1, 100]))  # its journal's
        self.assertEqual((stats["unknown"][:2], stats["sniffer"][3]), ([1, 50], 3))
        # The capture as read is left as it was.
        cap = _capture()
        field.build(boards, capture=cap)
        self.assertEqual(cap, _capture())
        lines = field.report(f)
        self.assertTrue("## Capture comparison" in lines)
        self.assertFalse("## Capture comparison" in field.report(field.build(boards)))

    def test_aligned_by_the_label(self):
        boards = _journals()
        by_header = field.build(boards, capture=_capture())
        for utc0 in (None, 0):  # none, or not a valid time: the label's
            f = field.build(boards, capture=_capture(utc0))
            self.assertEqual((f.heard.utc0, f.heard.source), (SNIFFED, "label"))
            self.assertEqual(f.records[1:], by_header.records[1:])
        self.assertEqual(
            field.capture_utc0({"label": "x from 2026-11-18 10:00:00.250 UTC"}),
            (T0 + 250, "label"),
        )

    def test_refused_without_its_utc(self):
        for label in ("capture by sniffer spare from UTC unknown", "from 2026-11-18 10:00 UTC"):
            hdr = _capture(None, label)[0]
            self.assertEqual(field.capture_utc0(hdr), None, label)
            with self.assertRaises(ValueError):
                field.build(_journals(), capture=_capture(None, label))


class Report(unittest.TestCase):
    def test_lines(self):
        gateway = [_gw_boot(1, 0, T0), _record(1, 3723000, "stop")]
        node = [
            [_record(1, 5000, "safe", {"why": []})],
            [_boot(2, 0, None), _record(2, 1000, "stop")],
            [_boot(3, 0, T0 + 60000), _record(3, 1000, "stop")],
        ]
        boards = _boards(_gateway([gateway]), _node(node))
        boards[1]["bad"] = 2
        boards[1]["others"] = [(7, 2)]  # survey.board: a boot as box 2 before
        f = field.build(boards)
        lines = field.report(f, "out/field.jsonl")
        self.assertEqual(
            lines[: lines.index("## Marks")],
            [
                "# Field analysis",
                "",
                "Journals of base (0), box1 (1).",
                "Trace out/field.jsonl: 9 records from 2026-11-18 10:00:00.000 UTC (time 0) to"
                " 2026-11-18 11:02:03.000 UTC (1:02:03): boot 2, down 3, st 2.",
                "",
                "## Inputs",
                "",
                "| box | boots | placed | other address | safe mode | other network | no anchor"
                " | outside --from/--to | lines placed | lines skipped |",
                "|---|---|---|---|---|---|---|---|---|---|",
                "| base (0) | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |",
                "| box1 (1) | 4 | 1 | 1 | 1 | 0 | 1 | 0 | 2 | 2 |",
                "",
                "Left out: other address (the board's boots under another address, its journal"
                " kept across a configuration); safe mode (the boot's only line); other network"
                " (a key fingerprint other than the gateway's); no anchor (no RTC time, page or"
                " gateway offset); outside --from/--to. Lines skipped: truncated or malformed.",
                "",
            ],
        )
        self.assertEqual(lines[lines.index("## Clocks") + 1 :], survey.clock_lines(boards))
        f = field.build(_boards(_node([node[1]])))
        self.assertEqual(field.report(f)[3], "No boot placed: no trace.")


CLI_DIR = DIR + "/cli"
CLI_GATEWAY = DIR + "/cli_base"
CLI_NODE = DIR + "/cli_box1"
CLI_LOST = DIR + "/cli_lost"
CLI_OUT = DIR + "/cli_out"


def _clear(path):
    # Remove directory path and its files, if it exists.
    try:
        names = os.listdir(path)
    except OSError:
        return
    for name in names:
        os.remove(path + "/" + name)
    os.rmdir(path)


class CommandLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _fresh(CLI_DIR)
        with open(CLI_DIR + "/file", "w") as f:
            f.write("not a directory")
        _fresh(CLI_GATEWAY)
        _write(
            CLI_GATEWAY,
            4,
            [
                (0, "boot", _gw_boot(4, 0, T0)),
                (500, "ev", {"e": "attach", "par": None, "rank": 0}),
                (10000, "min", {"att": 1, "par": None, "rank": 0, "ver": 1, "seq": 1, "q": 0}),
                (20000, "stop", None),
            ],
        )
        _fresh(CLI_NODE)
        _write(
            CLI_NODE,
            2,
            [
                (1000, "boot", _boot(2, 1000, T0 + 3000)),
                (2000, "ev", {"e": "attach", "par": 0, "rank": 8}),
                (11000, "min", {"nb": [_nb(0, 100, -80, 100)], "link": {"tf": 3}}),
                (15000, "stop", None),
            ],
        )
        _fresh(CLI_LOST)
        _write(CLI_LOST, 1, [(1000, "boot", _boot(1, 1000, None))])

    def _main(self, args):
        out = []
        status = field.main(["field.py"] + args, out.append)
        return status, out

    def test_files(self):
        out = CLI_OUT + "/deeper"  # created with its parent
        _clear(out)
        _clear(CLI_OUT)
        status, printed = self._main(["--out", out, CLI_GATEWAY, CLI_NODE])
        self.assertEqual(status, 0)
        with open(out + "/field.jsonl") as f:
            text = f.read()
        self.assertTrue(text.startswith('{"k":"hdr","i":0,"t":0,'))
        records = [json.loads(line) for line in text.splitlines()]
        boards = survey.load_boards([CLI_GATEWAY, CLI_NODE])
        self.assertEqual(records, field.build(boards).records)
        self.assertEqual([r["k"] for r in records].count("link"), 2)  # up, then down at the stop
        with open(out + "/field.md") as f:
            self.assertEqual(f.read(), "\n".join(printed) + "\n")
        self.assertEqual(printed[0], "# Field analysis")
        self.assertEqual(printed[3][: len("Trace " + out)], "Trace " + out)

    def test_capture(self):
        out = DIR + "/cli_capture_out"
        _clear(out)
        good, unknown, bad = [
            CLI_DIR + "/" + name for name in ("cap.jsonl", "unknown.jsonl", "bad.jsonl")
        ]
        for path, records in (
            (good, _capture()),
            (unknown, _capture(None, "capture by sniffer spare from UTC unknown")),
        ):
            with open(path, "w") as f:
                field.write_trace(records, f)
        with open(bad, "w") as f:
            f.write('{"k":"hdr","i":0,"t":0,"fmt":1}\n{"k":"tx","i":1\n')
        status, printed = self._main(["--capture", good, "--out", out, CLI_GATEWAY, CLI_NODE])
        self.assertEqual(status, 0)
        with open(out + "/field.jsonl") as f:
            records = [json.loads(line) for line in f.read().splitlines()]
        boards = survey.load_boards([CLI_GATEWAY, CLI_NODE])
        self.assertEqual(records, field.build(boards, capture=_capture()).records)
        self.assertTrue("## Capture comparison" in printed)
        for path, message in (
            (unknown, unknown + ": no UTC of its time 0 (header utc0 or label)"),
            (bad, bad + " line 2: not a trace record"),
            (CLI_DIR + "/file", CLI_DIR + "/file line 1: not a trace record"),
            (CLI_DIR + "/none.jsonl", CLI_DIR + "/none.jsonl: cannot read"),
        ):
            status, printed = self._main(["--capture", path, "--out", out, CLI_GATEWAY])
            self.assertEqual((status, printed), (1, ["field: " + message]), path)

    def test_usage_errors(self):
        for args, message in (
            ([], "no journal directory"),
            (["--fast", CLI_NODE], "unknown option --fast"),
            ([CLI_NODE, "--out"], "--out without value"),
            (
                ["--from", "2026-11-18T11:00:00", CLI_NODE],
                "time 2026-11-18T11:00:00: no zone (Z or +hh:mm)",
            ),
            (
                ["--from", "2026-11-18T11:00:00Z", "--to", "2026-11-18T10:00:00Z", CLI_NODE],
                "--from after --to",
            ),
        ):
            status, out = self._main(args)
            self.assertEqual((status, out), (2, ["field: " + message, field.USAGE]), args)

    def test_input_errors(self):
        out = ["--out", DIR + "/cli_out"]  # never the current directory
        for args, message in (
            ([CLI_DIR + "/none"], CLI_DIR + "/none: no journal"),
            ([CLI_NODE, CLI_NODE], CLI_NODE + ": a second journal of 1"),
            (["--network", CLI_DIR + "/none.json", CLI_NODE], CLI_DIR + "/none.json: cannot read"),
            (["--network", CLI_DIR + "/file", CLI_NODE], CLI_DIR + "/file: not valid JSON"),
            (["--out", CLI_DIR + "/file/out", CLI_NODE], CLI_DIR + "/file/out: cannot write"),
        ):
            status, printed = self._main(out + args)
            self.assertEqual((status, printed), (1, ["field: " + message]), args)

    def test_nothing_placed(self):
        out = DIR + "/cli_lost_out"
        _fresh(out)
        status, printed = self._main(["--out", out, CLI_LOST])
        self.assertEqual((status, printed[3]), (1, "No boot placed: no trace."))
        self.assertEqual(os.listdir(out), ["field.md"])
