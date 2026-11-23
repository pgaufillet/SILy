"""Host configuration of the boxes (tools/box.py): network checks and
templates; the RTC set and the laptop's anchor (``host`` line) of
``configure`` and ``journal``, through a fake board whose journal is a real
one (``sily.journal``) in a directory under build/, its board-side code run
on the unix port against it."""

import json
import os
import unittest

from sily import app, config, journal
from tools import box, sntp

DIR = "build/test_box"  # relative to the repository root, where the tests run
BOOT = 7  # the fake board's boot number

NETWORK = {"password": "secret words", "network": "club", "iterations": 10, "sf": 7}
AP = {"prefix": "SILy", "password": "ap-words-7731"}


def _box(address, role="node", **fields):
    b = {"role": role, "address": address}
    b.update(fields)
    return b


class Network(unittest.TestCase):
    def test_valid_set(self):
        boxes = [("g.json", _box(0, "gateway")), ("a.json", _box(1)), ("b.json", _box(2))]
        self.assertEqual(box.check_boxes(boxes), [])
        self.assertEqual(box.check_boxes(boxes, NETWORK), [])

    def test_duplicate_address_refused(self):
        boxes = [("g.json", _box(0, "gateway")), ("a.json", _box(4)), ("b.json", _box(4))]
        self.assertEqual(box.check_boxes(boxes), ["address 4: in a.json, b.json"])

    def test_two_gateways_refused(self):
        boxes = [("g.json", _box(0, "gateway")), ("h.json", _box(0, "gateway"))]
        errors = box.check_boxes(boxes)
        self.assertTrue("gateway: 2 boxes (g.json, h.json), exactly one expected" in errors)

    def test_no_gateway_refused(self):
        errors = box.check_boxes([("a.json", _box(1))])
        self.assertEqual(errors, ["gateway: 0 boxes (none), exactly one expected"])

    def test_box_problems_named_by_file(self):
        boxes = [("g.json", _box(0, "gateway")), ("a.json", _box(1, sf=8))]
        errors = box.check_boxes(boxes, NETWORK, "net.json")
        self.assertEqual(errors, ["a.json: sf: set by the network file, not by a box"])

    def test_duplicate_ssid_refused(self):
        boxes = [
            ("g.json", _box(0, "gateway", wifi={"ap": AP})),
            ("a.json", _box(1, name="relay", wifi={"ap": AP})),
            ("b.json", _box(2, name="relay", wifi={"ap": AP})),
            ("c.json", _box(3, wifi={"ap": AP})),  # SILy-box3
            ("d.json", _box(4, name="relay")),  # no access point
        ]
        for network in (None, NETWORK):
            errors = box.check_boxes(boxes, network, "net.json")
            self.assertEqual(errors, ["SSID SILy-relay: in a.json, b.json"])
        other = dict(AP, prefix="Club")
        boxes[2] = ("b.json", _box(2, name="relay", wifi={"ap": other}))
        self.assertEqual(box.check_boxes(boxes), [])

    def test_boxes_checked_without_the_network_file(self):
        network_file = dict(NETWORK, presence_s=30)  # given as a box by mistake
        boxes = [
            ("g.json", _box(0, "gateway")),
            ("net.json", network_file),
            ("x.json", {"address": 3, "colour": "red"}),
        ]
        fields = ("iterations", "network", "password", "presence_s", "sf")
        self.assertEqual(
            box.check_boxes(boxes),
            ["net.json: %s: set by the network file, not by a box" % f for f in fields]
            + ["x.json: role: missing", "x.json: colour: unknown key"],
        )

    def test_chain_with_drop_rates(self):
        # Three boards in range of each other forced into a chain 0 - 2 - 1,
        # the relay losing 30 % of the gateway's frames.
        boxes = [
            ("g.json", _box(0, "gateway", allow=[2])),
            ("r.json", _box(2, allow=[0, 1], drop={"0": 30})),
            ("n.json", _box(1, allow=[2])),
        ]
        for network in (None, NETWORK):
            self.assertEqual(box.check_boxes(boxes, network, "net.json"), [])
        boxes[1] = ("r.json", _box(2, allow=[0, 1], drop={"0": 130, "3": 10, "01": 5}))
        for network in (None, NETWORK):
            self.assertEqual(
                box.check_boxes(boxes, network, "net.json"),
                [
                    "r.json: drop.0: out of range 0 to 100",
                    "r.json: drop.01: an address 0 to 65534 in decimal expected",
                    "r.json: drop.3: not in allow (never heard)",
                ],
            )

    def test_board_file_keeps_the_drop_rates(self):
        cfg, errors = box.merge(NETWORK, _box(2, drop={"0": 30, "1": 0}))
        self.assertEqual(errors, [])
        board, errors = config.load(json.dumps(cfg))  # as written to /config.json
        self.assertEqual(errors, [])
        self.assertEqual(config.drop_rates(board["drop"]), {0: 30, 1: 0})

    def test_network_problem_reported_once(self):
        network = dict(NETWORK)
        del network["password"]
        boxes = [("g.json", _box(0, "gateway")), ("a.json", _box(1))]
        errors = box.check_boxes(boxes, network, "net.json")
        self.assertEqual(errors, ["net.json: password: missing"])


class Templates(unittest.TestCase):
    def _load(self, name):
        obj, errors = box.load_json("tools/" + name)
        self.assertEqual(errors, [])
        return obj

    def test_template_password_refused(self):
        network = self._load("network.example.json")
        cfg, errors = box.merge(network, self._load("box.example.json"), "net.json")
        self.assertIsNone(cfg)
        self.assertEqual(
            errors,
            ["net.json: password: still the template's", "wifi.ap.password: still the template's"],
        )

    def test_template_ap_password_refused(self):
        template = self._load("box.example.json")
        cfg, errors = box.merge(NETWORK, template, "net.json")
        self.assertIsNone(cfg)
        self.assertEqual(errors, ["wifi.ap.password: still the template's"])
        located = box._located(errors, "net.json", "relay1.json")
        self.assertEqual(located, ["relay1.json: wifi.ap.password: still the template's"])
        boxes = [("g.json", _box(0, "gateway")), ("relay1.json", template)]
        for network in (None, NETWORK):
            self.assertEqual(
                box.check_boxes(boxes, network, "net.json"),
                ["relay1.json: wifi.ap.password: still the template's"],
            )

    def test_templates_merge_once_the_password_is_set(self):
        network = self._load("network.example.json")
        network["password"] = "secret words"
        network["iterations"] = 10
        template = self._load("box.example.json")
        template["wifi"]["ap"]["password"] = "ap-words-7731"
        cfg, errors = box.merge(network, template)
        self.assertEqual(errors, [])
        self.assertEqual(cfg["role"], "node")
        ap = cfg["wifi"]["ap"]  # on by default
        self.assertEqual(config.ap_ssid(ap["prefix"], cfg["name"]), "SILy-relay1")


def _steps(cmd):
    """The steps of an mpremote command after ``connect PORT``: [[word, ...]]."""
    out = [[]]
    for word in cmd[3:]:
        if word == "+":
            out.append([])
        else:
            out[-1].append(word)
    return out


def _fresh(path):
    for name in ("build", path):
        try:
            os.mkdir(name)
        except OSError:
            pass
    for name in os.listdir(path):
        os.remove(path + "/" + name)


def _stopped_journal(path, boot=BOOT):
    """A boot's journal as the application leaves it at a stop: a boot
    record, a minute record, the stop line, closed. Returns the Journal."""
    _fresh(path)
    j = journal.Journal(path, boot, lambda: 0)
    j.open()
    j.write(1000, "boot", {"role": "node", "address": 3, "utc": None})
    j.write(61000, "min")
    j.write(90000, "stop")
    j.close()
    return j


class StubApp:
    """``app.current`` after a stop: its boot, closed journal and clock."""

    def __init__(self, boot, j, t=0):
        self.boot = boot
        self.journal = j
        self.clock = self
        self.t = t
        self.closed = 0

    def now(self):
        return self.t

    def close(self):
        self.closed += 1


def _exec(code, current, names=None):
    """Run board code with app.current set to current; return its printed lines."""
    lines = []
    env = {"print": lambda *a: lines.append(" ".join([str(x) for x in a]))}
    env.update(names or {})
    was = app.current
    app.current = current
    try:
        exec(code, env)
    finally:
        app.current = was
    return lines


T0 = 1763460000000  # 2025-11-18 10:00:00 UTC
HEAD = "from sily import hw\nimport time\n"


class Push(unittest.TestCase):
    def test_copy_then_guard_cleared_then_anchor_read(self):
        cmd = box.push_commands("mpremote", "/dev/ttyACM0", "/tmp/x/config.json")
        self.assertEqual(cmd[:3], ["mpremote", "connect", "/dev/ttyACM0"])
        self.assertEqual(
            _steps(cmd),
            [
                ["resume", "fs", "cp", "/tmp/x/config.json", ":config.json"],
                ["exec", "from sily import hw; hw.clear_guard()"],
                ["exec", box.anchor_code()],
            ],
        )

    def test_rtc_set_relative_then_read(self):
        cmd = box.clock_commands("mpremote", "/dev/ttyACM0", -1234)
        self.assertEqual(
            cmd,
            [
                "mpremote",
                "connect",
                "/dev/ttyACM0",
                "resume",
                "exec",
                "from sily import hw; hw.set_utc(hw.utc_ms() + (-1234))",
                "+",
                "exec",
                box.read_code(),
            ],
        )

    def test_read_code_prints_the_readings(self):
        lines = []
        sleeps = []

        class Hw:
            t = T0

            @classmethod
            def utc_ms(cls):
                cls.t += 1
                return cls.t

        class Time:
            sleep_ms = sleeps.append

        code = box.read_code(3, 37)
        for head in ("from sily import hw\n", "import time\n"):
            self.assertTrue(code.startswith(head), code)
            code = code[len(head) :]
        out = {"hw": Hw, "time": Time, "print": lambda *a: lines.append(" ".join(map(str, a)))}
        exec(code, out)
        self.assertEqual(
            [box.reading(line) for line in lines],
            [(T0 + k, None, None, None) for k in (1, 2, 3)],
        )
        self.assertEqual(sleeps, [37, 37, 37])
        self.assertIsNone(box.reading("cp /tmp/x/config.json :config.json"))
        self.assertIsNone(box.reading("RTC not a number"))
        self.assertIsNone(box.reading("RTC 12 7"))
        self.assertEqual(box.reading("RTC 12 7 1 5000"), (12, 7, 1, 5000))


class BoardCode(unittest.TestCase):
    """The board-side code of the anchor, run on the unix port against a
    real journal and a stub ``app.current``."""

    def setUp(self):
        self.j = _stopped_journal(DIR)
        self.path = DIR + "/" + journal.segment_name(self.j.number)

    def _anchor(self, current):
        sleeps = []

        class Hw:
            ms = T0

            @classmethod
            def utc_ms(cls):
                cls.ms += 1
                return cls.ms

        def sleep_ms(ms):
            sleeps.append(ms)
            if current is not None:
                current.t += ms

        class Time:
            pass

        Time.sleep_ms = sleep_ms
        code = box.anchor_code(4, 37)
        self.assertTrue(code.startswith(HEAD), code)
        lines = _exec(code[len(HEAD) :], current, {"hw": Hw, "time": Time})
        self.assertEqual(sleeps, [37] * 4)
        return lines

    def test_anchor_readings_with_the_journal_clock(self):
        current = StubApp(BOOT, self.j, 95000)
        earlier = {"b": BOOT, "t": 92000, "k": "host", "utc": T0 - 3000, "rtc": T0 - 2990}
        with open(self.path, "ab") as f:
            f.write(box.host_text(earlier).encode())
            f.write(b'{"b":7,"t":93000,"k":"ev","e":"x"}\n')
        lines = self._anchor(current)
        self.assertEqual(current.closed, 1)  # app.close(): idempotent on the board
        readings = [box.reading(line) for line in lines]
        self.assertEqual(
            readings[1:],
            [(T0 + 1 + k, BOOT, self.j.number, 95000 + 37 * k) for k in range(4)],
        )
        self.assertIsNone(readings[0])
        self.assertEqual(box.previous(lines), earlier)

    def test_anchor_readings_without_a_previous_host_line(self):
        lines = self._anchor(StubApp(BOOT, self.j, 95000))
        self.assertEqual(len(lines), 4)
        self.assertIsNone(box.previous(lines))

    def test_rtc_alone_without_the_application(self):
        lines = self._anchor(None)  # safe mode, a skipped boot
        self.assertEqual(lines[0], "HOST no journal clock: the application is not running")
        self.assertEqual(
            [box.reading(line) for line in lines[1:]],
            [(T0 + 1 + k, None, None, None) for k in range(4)],
        )

    def _line(self, boot=BOOT):
        line = {"b": boot, "t": 95000, "k": "host", "utc": T0, "rtc": T0 + 250, "n": 8}
        line.update({"spread": 9, "set": -248, "check": 1})
        return line

    def test_append_after_the_stop_line(self):
        current = StubApp(BOOT, self.j)
        line = self._line()
        code = box.append_code(BOOT, self.j.number, box.host_text(line))
        self.assertEqual(_exec(code, current), [box.WRITTEN])
        records, bad = journal.read(DIR)
        self.assertEqual(bad, 0)
        self.assertEqual([r["k"] for r in records], ["boot", "min", "stop", "host"])
        self.assertEqual(records[-1], line)
        self.assertEqual(current.closed, 1)

    def test_append_refused_for_another_boot_or_segment(self):
        text = box.host_text(self._line())
        for current, segment in (
            (StubApp(BOOT + 1, self.j), self.j.number),  # the board reset since
            (StubApp(BOOT, self.j), self.j.number + 1),
            (None, self.j.number),
        ):
            lines = _exec(box.append_code(BOOT, segment, text), current)
            self.assertTrue(lines[0].startswith("HOST not written"), lines)
        records, _ = journal.read(DIR)
        self.assertEqual([r["k"] for r in records], ["boot", "min", "stop"])

    def test_append_error_reported(self):
        current = StubApp(BOOT, self.j)
        os.remove(self.path)
        os.rmdir(DIR)  # the segment's directory gone: open fails
        lines = _exec(box.append_code(BOOT, self.j.number, "x\n"), current)
        self.assertTrue(lines[0].startswith("HOST not written: OSError"), lines)


def _pairs(delays, lag=5000000, error=250, boot=BOOT, segment=1):
    """Anchor readings 37 ms apart from host time T0, each delays[k] ms in
    transit; the board's t is the host's time less lag, its RTC error ms
    ahead of the host."""
    out = []
    for k, d in enumerate(delays):
        now = T0 + 37 * k
        out.append((now + d, (now + error, boot, segment, now - lag)))
    return out


class HostLine(unittest.TestCase):
    def test_the_lowest_host_minus_t(self):
        pairs = _pairs([9, 4, 12, 2, 7, 11, 3, 6])
        line, segment, refusal = box.host_line(pairs)
        self.assertIsNone(refusal)
        self.assertEqual(segment, 1)
        # The fourth reading: the shortest transfer, 2 ms.
        expected = {"b": BOOT, "t": T0 + 111 - 5000000, "k": "host", "utc": T0 + 113}
        expected.update({"rtc": T0 + 111 + 250, "n": 8, "spread": 10, "set": None})
        expected.update({"check": None, "ntp": None, "ntp_rtt": None})
        self.assertEqual(line, expected)
        decoded = json.loads(box.host_text(line))
        self.assertEqual(decoded, expected)
        self.assertTrue(box.host_text(line).endswith("}\n"))

    def test_fewer_than_four_readings_refused(self):
        pairs = _pairs([3, 2, 4])
        self.assertEqual(
            box.host_line(pairs), (None, None, "3 readings of the journal's clock, 4 needed")
        )
        line, _, _ = box.host_line(_pairs([3, 2, 4, 5]))
        self.assertEqual(line["n"], 4)
        # Readings without the journal's clock (no application) do not count.
        rtc_only = [(host, (r[0], None, None, None)) for host, r in _pairs([1] * 8)]
        self.assertEqual(
            box.host_line(rtc_only), (None, None, "0 readings of the journal's clock, 4 needed")
        )
        self.assertEqual(box.host_line([])[2], "0 readings of the journal's clock, 4 needed")

    def test_readings_of_another_boot_left_out(self):
        pairs = _pairs([5, 5, 5]) + _pairs([1, 1, 1], boot=BOOT + 1)
        self.assertEqual(box.host_line(pairs)[2], "3 readings of the journal's clock, 4 needed")

    def test_rate_against_the_previous_host_line(self):
        # The previous host line 10 min of t earlier: 200 ppm of it is
        # 120 ms, plus the 10 ms slack.
        pairs = _pairs([2, 2, 2, 2])
        line, _, _ = box.host_line(pairs)
        t = line["t"]
        for utc_before, ok in (
            (line["utc"] - 600000 + 130, True),  # t 130 ms fast
            (line["utc"] - 600000 - 130, True),  # slow
            (line["utc"] - 600000 + 131, False),
            (line["utc"] - 600000 - 131, False),
        ):
            before = {"b": BOOT, "t": t - 600000, "k": "host", "utc": utc_before}
            got, segment, refusal = box.host_line(pairs, before)
            if ok:
                self.assertEqual((got, refusal), (line, None))
            else:
                self.assertEqual((got, segment), (None, None))
                self.assertTrue(refusal.startswith("the journal's clock "), refusal)
                self.assertTrue("beyond 200 ppm and 10 ms" in refusal, refusal)
        # A host line of another boot, or without t: no rate.
        far = {"b": BOOT - 1, "t": t - 600000, "k": "host", "utc": T0 - 10**9}
        self.assertEqual(box.host_line(pairs, far)[0], line)
        self.assertEqual(box.host_line(pairs, {"b": BOOT, "k": "host"})[0], line)
        # The journal's clock not advanced since: refused.
        same = {"b": BOOT, "t": t, "k": "host", "utc": line["utc"]}
        self.assertIsNone(box.host_line(pairs, same)[0])

    def test_previous_host_line_among_the_board_lines(self):
        lines = [
            "HOST previous not json",
            box.PREVIOUS + '{"b":7,"t":5,"k":"host","utc":9}',
            "cp journal :x",
        ]
        self.assertEqual(box.previous(lines), {"b": 7, "t": 5, "k": "host", "utc": 9})
        self.assertIsNone(box.previous(lines[2:]))


class Board:
    """A board through mpremote, its application stopped by the
    connection's Ctrl-C (a real journal under build/, `_stopped_journal`):
    its RTC error ms off the host's clock, its journal's clock t the host's
    time less lag; each reading's line reaches the host delays[k] ms after
    the board read it. ``set`` False: the board ignores the setting;
    ``running`` False: no application (safe mode); previous: the boot's
    earlier host line the board prints; status: the exit status of every
    call; failing: {call index: exit status}."""

    def __init__(
        self, error, delays, set=True, status=0, running=True, previous=None, failing=None
    ):
        self.error = error
        self.delays = delays
        self.set = set
        self.status = status
        self.previous = previous
        self.failing = failing or {}
        self.commands = []
        self.now = T0  # the host's clock
        self.lag = 5000000
        self.j = _stopped_journal(DIR)
        self.current = StubApp(BOOT, self.j) if running else None
        self.copied = []
        self.resets = 0

    def readings(self, anchor):
        pairs = []
        for d in self.delays:
            r = (self.now + self.error, None, None, None)
            if anchor and self.current is not None:
                r = (r[0], BOOT, self.j.number, self.now - self.lag)
            pairs.append((self.now + d, r))
            self.now += box.READING_GAP_MS
        return pairs

    def __call__(self, cmd):
        self.commands.append(cmd)
        status = self.failing.get(len(self.commands) - 1, self.status)
        if status:
            return status, [], []
        pairs = []
        lines = []
        for step in _steps(cmd):
            if step[0] == "resume":
                step = step[1:]
            if step[0] == "exec" and step[1] == box.anchor_code():
                if self.current is None:
                    lines.append("HOST no journal clock: the application is not running")
                elif self.previous is not None:
                    lines.append(box.PREVIOUS + json.dumps(self.previous))
                pairs += self.readings(True)
            elif step[0] == "exec" and step[1] == box.read_code():
                pairs += self.readings(False)
            elif step[0] == "exec" and step[1].startswith("from sily import hw; hw.set_utc("):
                if self.set:
                    self.error += int(step[1].split("+ (")[1].split(")")[0])
            elif step[0] == "exec" and box.WRITTEN in step[1]:
                lines += _exec(step[1], self.current)
            elif step[:3] == ["fs", "cp", "-r"]:
                self.copied.append(step[3:])
            elif step == ["reset"]:
                self.resets += 1
        self.now += 1500  # the next call's start
        return 0, pairs, lines

    def records(self):
        return journal.read(DIR)[0]


def _kinds(board):
    """The kind of each command the board received."""
    out = []
    for cmd in board.commands:
        steps = _steps(cmd)
        if steps[0][0] != "resume":
            out.append("no resume")
            continue
        steps[0] = steps[0][1:]
        words = []
        for step in steps:
            if step[0] != "exec":
                words.append(" ".join(step[:2]))
            elif step[1] == box.anchor_code():
                words.append("anchor")
            elif step[1] == box.read_code():
                words.append("read")
            elif "set_utc" in step[1]:
                words.append("set")
            elif box.WRITTEN in step[1]:
                words.append("append")
            else:
                words.append(step[1])
        out.append(" + ".join(words))
    return out


DELAYS = [9, 4, 12, 2, 7, 11, 3, 6]


class Rtc(unittest.TestCase):
    """``configure``: the RTC set, the host line written before the reset."""

    def configure(self, board):
        self.lines = []
        return box.configure("mpremote", "/dev/x", "/tmp/c.json", board, self.lines.append)

    def test_set_to_the_host_within_the_shortest_transfer(self):
        board = Board(946684805000 - T0, DELAYS)  # not set since a power cut: 2000-01-01
        self.assertEqual(self.configure(board), 0)
        self.assertEqual(
            _kinds(board),
            [
                "fs cp + from sily import hw; hw.clear_guard() + anchor",
                "set + read",
                "append + reset",
            ],
        )
        self.assertEqual(board.resets, 1)
        # Ahead of the host by the shortest transfer of the first readings.
        self.assertEqual(board.error, min(DELAYS))
        self.assertEqual(len(self.lines), 2)
        self.assertTrue(
            self.lines[0].startswith("rtc: read 2000-01-01 00:00:05.000 UTC"), self.lines
        )
        self.assertTrue("check: +0 ms" in self.lines[0], self.lines)
        # The host line after the stop line of the old configuration's boot:
        # the fourth reading, set and check.
        records = board.records()
        self.assertEqual([r["k"] for r in records], ["boot", "min", "stop", "host"])
        host = records[-1]
        delta = min(DELAYS) - (946684805000 - T0)
        self.assertEqual((host["b"], host["t"]), (BOOT, T0 + 3 * 37 - board.lag))
        self.assertEqual((host["utc"], host["rtc"]), (T0 + 113, 946684805000 + 111))
        self.assertEqual(
            (host["n"], host["spread"], host["set"], host["check"]), (8, 10, delta, 0)
        )
        self.assertTrue(self.lines[1].startswith("host line: boot 7, t="), self.lines)
        self.assertTrue(self.lines[1].endswith(": written"), self.lines)

    def test_a_board_close_to_the_host(self):
        board = Board(250, [5, 3, 8, 4])
        self.assertEqual(self.configure(board), 0)
        self.assertEqual(board.error, 3)
        self.assertTrue("(-247 ms)" in self.lines[0], self.lines)
        self.assertEqual((board.records()[-1]["set"], board.records()[-1]["check"]), (-247, 0))

    def test_safe_mode_set_without_host_line(self):
        board = Board(250, [5, 3, 8, 4], running=False)
        self.assertEqual(self.configure(board), 0)
        self.assertEqual(_kinds(board)[1:], ["set + read", "reset"])
        self.assertEqual(board.error, 3)
        self.assertEqual(
            self.lines[1], "host line: not written, 0 readings of the journal's clock, 4 needed"
        )
        self.assertEqual([r["k"] for r in board.records()], ["boot", "min", "stop"])

    def test_rate_refused_set_all_the_same(self):
        # The boot's earlier host line 10 min of t before, the host's clock
        # stepped by a second since.
        t = T0 + 3 * 37 - 5000000
        before = {"b": BOOT, "t": t - 600000, "k": "host", "utc": T0 + 113 - 601000}
        board = Board(250, DELAYS, previous=before)
        self.assertEqual(self.configure(board), 0)
        self.assertEqual(_kinds(board)[2], "reset")
        self.assertEqual(board.error, 2)
        self.assertTrue(self.lines[1].startswith("host line: not written, the journal's clock"))
        self.assertEqual(board.records()[-1]["k"], "stop")

    def test_setting_ignored_fails(self):
        board = Board(-60000, [2, 2, 2], set=False)
        self.assertEqual(self.configure(board), 1)
        self.assertTrue("check: +60002 ms" in self.lines[0], self.lines)
        self.assertTrue(self.lines[-1].startswith("rtc: check beyond 10 ms"), self.lines)
        self.assertEqual(board.resets, 1)

    def test_no_reading_no_setting(self):
        board = Board(0, [])
        self.assertEqual(self.configure(board), 1)
        self.assertEqual(len(board.commands), 1)
        self.assertEqual(self.lines, ["rtc: no reading from the board: not set, not reset"])

    def test_failed_copy_stops(self):
        board = Board(0, [1], status=2)
        self.assertEqual(self.configure(board), 2)
        self.assertEqual(len(board.commands), 1)


class ReadBack(unittest.TestCase):
    """``journal``: the end anchor, the RTC set, then the copy and the reset."""

    def read(self, board):
        self.lines = []
        return box.read_journal("mpremote", "/dev/x", "build/out", board, self.lines.append)

    def test_anchor_set_append_then_copy(self):
        board = Board(250, DELAYS)
        self.assertEqual(self.read(board), 0)
        self.assertEqual(_kinds(board), ["anchor", "set + read", "append", "fs cp + reset"])
        self.assertEqual(board.copied, [[":journal", "build/out"]])
        self.assertEqual(board.resets, 1)
        self.assertEqual(board.error, 2)
        records = board.records()
        self.assertEqual([r["k"] for r in records], ["boot", "min", "stop", "host"])
        host = records[-1]
        self.assertEqual(
            (host["b"], host["t"], host["utc"]), (BOOT, T0 + 111 - board.lag, T0 + 113)
        )
        self.assertEqual((host["rtc"], host["set"], host["check"]), (T0 + 111 + 250, -248, 0))
        self.assertEqual(len(self.lines), 1)
        self.assertTrue(self.lines[0].endswith("check +0 ms; no NTP answer: written"))
        self.assertEqual((host["ntp"], host["ntp_rtt"]), (None, None))  # no sampler
        self.assertTrue("RTC minus host +248 ms; RTC set by -248 ms" in self.lines[0])

    def _refused(self, board, message):
        self.assertEqual(self.read(board), 0)
        self.assertEqual(_kinds(board), ["anchor", "fs cp + reset"])
        self.assertEqual(board.copied, [[":journal", "build/out"]])
        self.assertEqual(board.error, 250)  # not set
        self.assertEqual(board.records()[-1]["k"], "stop")
        self.assertEqual(self.lines, ["host line: not written, RTC not set: " + message])

    def test_safe_mode_copied_without_anchor(self):
        self._refused(
            Board(250, DELAYS, running=False), "0 readings of the journal's clock, 4 needed"
        )

    def test_too_few_readings(self):
        self._refused(Board(250, [3, 2, 4]), "3 readings of the journal's clock, 4 needed")

    def test_rate_refused(self):
        t = T0 + 3 * 37 - 5000000
        before = {"b": BOOT, "t": t - 600000, "k": "host", "utc": T0 + 113 - 599000}
        board = Board(250, DELAYS, previous=before)
        self.assertEqual(self.read(board), 0)
        self.assertEqual(_kinds(board), ["anchor", "fs cp + reset"])
        self.assertEqual(board.error, 250)
        self.assertTrue("beyond 200 ppm" in self.lines[0], self.lines)

    def test_failed_readings_do_not_block_the_copy(self):
        board = Board(250, DELAYS, failing={0: 1})
        self.assertEqual(self.read(board), 0)
        self.assertEqual(_kinds(board), ["anchor", "fs cp + reset"])
        self.assertEqual(
            self.lines, ["host line: not written, RTC not set: the readings failed (exit 1)"]
        )

    def test_failed_set_no_line_then_copy(self):
        board = Board(250, DELAYS, failing={1: 1})
        self.assertEqual(self.read(board), 0)
        self.assertEqual(_kinds(board), ["anchor", "set + read", "fs cp + reset"])
        self.assertEqual(board.records()[-1]["k"], "stop")

    def test_failed_copy_reported(self):
        board = Board(250, DELAYS, failing={3: 2})
        self.assertEqual(self.read(board), 2)
        self.assertEqual(board.records()[-1]["k"], "host")


class Ntp(unittest.TestCase):
    """The host's clock minus NTP in the host line: a measurement started
    with the command, taken when the line is written, waited for at most
    `box.NTP_WAIT_S`."""

    def configure(self, board, ntp):
        self.lines = []
        return box.configure("mpremote", "/dev/x", "/tmp/c.json", board, self.lines.append, ntp)

    def read(self, board, ntp):
        self.lines = []
        return box.read_journal("mpremote", "/dev/x", "build/out", board, self.lines.append, ntp)

    def test_configure_line_carries_the_sample(self):
        board = Board(250, DELAYS)
        started = []

        def ntp():
            started.append(len(board.commands))
            return sntp.Background(lambda: (-126400000, 37300000), start=lambda f: f())

        self.assertEqual(self.configure(board, ntp), 0)
        self.assertEqual(started, [0])  # before the first mpremote call
        host = board.records()[-1]
        self.assertEqual((host["k"], host["ntp"], host["ntp_rtt"]), ("host", -126, 37))
        self.assertEqual((host["set"], host["check"]), (-248, 0))
        self.assertTrue(
            self.lines[1].endswith(
                "check +0 ms; laptop minus NTP -126 ms (round trip 37 ms): written"
            ),
            self.lines,
        )

    def test_journal_line_carries_the_sample(self):
        board = Board(250, DELAYS)
        started = []

        def ntp():
            started.append(len(board.commands))
            return sntp.Background(lambda: (3499999, 21500000), start=lambda f: f())

        self.assertEqual(self.read(board, ntp), 0)
        self.assertEqual(started, [0])
        self.assertEqual(_kinds(board), ["anchor", "set + read", "append", "fs cp + reset"])
        host = board.records()[-1]
        self.assertEqual((host["ntp"], host["ntp_rtt"]), (3, 22))
        self.assertTrue("; laptop minus NTP +3 ms (round trip 22 ms): written" in self.lines[0])

    def test_no_answer_nulls(self):
        board = Board(250, DELAYS)
        ntp = lambda: sntp.Background(lambda: None, start=lambda f: f())  # noqa: E731
        self.assertEqual(self.read(board, ntp), 0)
        host = board.records()[-1]
        self.assertEqual((host["k"], host["ntp"], host["ntp_rtt"]), ("host", None, None))
        self.assertTrue(self.lines[0].endswith("; no NTP answer: written"), self.lines)
        # A failing measurement: the same, no exception out of the command.
        board = Board(250, DELAYS)
        ntp = lambda: sntp.Background(lambda: 1 / 0, start=lambda f: f())  # noqa: E731
        self.assertEqual(self.configure(board, ntp), 0)
        self.assertEqual(board.records()[-1]["ntp"], None)

    def _late(self, ends_at, command):
        """Run command with a measurement ending at ends_at s of a fake clock
        that only the wait moves; return (host line, time waited)."""
        board = Board(250, DELAYS)
        held = []
        now = [0.0]

        def sleep(s):
            now[0] += s
            if held and now[0] >= ends_at:
                held.pop()()

        def ntp():
            return sntp.Background(lambda: (5000000, 30000000), held.append, lambda: now[0], sleep)

        self.assertEqual(command(board, ntp), 0)
        return board.records()[-1], now[0]

    def test_late_answer_waited_for_at_most_the_bound(self):
        for command in (self.configure, self.read):
            host, waited = self._late(1.0, command)  # within the wait: kept
            self.assertEqual((host["ntp"], host["ntp_rtt"]), (5, 30))
            self.assertTrue(1.0 <= waited < 1.02, waited)
            host, waited = self._late(box.NTP_WAIT_S + 0.5, command)  # too late
            self.assertEqual((host["k"], host["ntp"], host["ntp_rtt"]), ("host", None, None))
            self.assertTrue(box.NTP_WAIT_S - 0.01 < waited <= box.NTP_WAIT_S + 1e-9, waited)

    def test_no_wait_without_a_line(self):
        # Safe mode: no host line, the measurement never waited for.
        def clock():
            raise AssertionError("waited for the measurement")

        def ntp():
            return sntp.Background(lambda: (1, 1), lambda f: None, clock, clock)

        self.assertEqual(self.read(Board(250, DELAYS, running=False), ntp), 0)
        self.assertEqual(self.configure(Board(250, [5, 3, 8, 4], running=False), ntp), 0)

    def test_ntp_off_no_query(self):
        asked = []

        def measure(servers):
            asked.append(servers)
            return (1000000, 2000000)

        self.assertIsNone(box.ntp_sampler("off", measure, lambda f: f()))
        board = Board(250, DELAYS)
        self.assertEqual(self.read(board, box.ntp_sampler("off", measure, lambda f: f())), 0)
        self.assertEqual(
            (board.records()[-1]["ntp"], board.records()[-1]["ntp_rtt"]), (None, None)
        )
        self.assertEqual(asked, [])
        # The servers given, else the default ones.
        for option, servers in (
            ("a.example, b.example,", ["a.example", "b.example"]),
            (None, list(sntp.SERVERS)),
            ("", list(sntp.SERVERS)),
        ):
            run = box.ntp_sampler(option, measure, lambda f: f())()
            self.assertEqual(run.result(0), (1000000, 2000000))
            self.assertEqual(asked.pop(), servers)

    def test_fields_rounded_to_the_ms(self):
        for sample, fields in (
            ((-126500000, 37500000), (-126, 38)),
            ((-126500001, 37499999), (-127, 37)),
            ((499999, 0), (0, 0)),
        ):
            run = sntp.Background(lambda s=sample: s, start=lambda f: f())
            self.assertEqual(box.ntp_fields(run), fields)
        self.assertEqual(box.ntp_fields(None), (None, None))

    def test_report(self):
        line = {"b": 7, "t": 95000, "k": "host", "utc": T0, "rtc": T0 + 250, "n": 8}
        line.update({"spread": 9, "set": -248, "check": 1, "ntp": -126, "ntp_rtt": 37})
        self.assertEqual(
            box.host_report(line, True),
            "host line: boot 7, t=95000 at 2025-11-18 10:00:00.000 UTC (lowest host minus t"
            " of 8 readings, spread 9 ms), RTC minus host +250 ms; RTC set by -248 ms, check"
            " +1 ms; laptop minus NTP -126 ms (round trip 37 ms): written",
        )
        line.update({"ntp": None, "ntp_rtt": None})
        self.assertTrue(
            box.host_report(line, False).endswith(
                "check +1 ms; no NTP answer: NOT written (the board's line above says why)"
            )
        )
