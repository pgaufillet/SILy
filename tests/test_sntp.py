"""The laptop's clock against NTP (tools/sntp.py): packets on fixed bytes,
the sample's arithmetic, the receive loop through a fake socket module,
the measurement's choice and its failures through a fake query, and the
background run's bounded wait on a fake clock; no network."""

import unittest

from tools import sntp

L_S = 1795462145  # the laptop's clock at the request, s since the Unix epoch, and a quarter
L_NS = L_S * 1000000000 + 250000000
ERA = 2208988800  # 1900 to 1970, s


def _ntp(s, num, den):
    """The NTP timestamp of s + num/den s since the Unix epoch (den a power of two)."""
    return ((s + ERA) << 32) + (num << 32) // den


# The request's transmit timestamp: L_S and a quarter, exact.
T1 = _ntp(L_S, 1, 4)
# The server 1/32 s (31.25 ms) ahead of the laptop; the request 1/64 s on
# its way, 1/128 s in the server, the reply 3/128 s back: t2 at the
# laptop's quarter + 2/128 + 4/128 s on the server's clock, t3 1/128 s
# later, t4 6/128 s after t1 on the laptop's.
T2 = _ntp(L_S, 32 + 6, 128)
T3 = _ntp(L_S, 32 + 7, 128)
T4_NS = L_NS + 46875000
# laptop minus NTP: -(1/32 - 1/256) s (the asymmetry, half of 1/128 s,
# taken for the offset); the delay 5/128 s.
OFFSET_NS = -27343750
DELAY_NS = 39062500


def _reply(originate=T1, receive=T2, transmit=T3, li=0, mode=4, stratum=2):
    head = bytes([(li << 6) | (4 << 3) | mode, stratum, 6, 0xEC]) + bytes(20)
    return (
        head
        + originate.to_bytes(8, "big")
        + receive.to_bytes(8, "big")
        + transmit.to_bytes(8, "big")
    )


class Packets(unittest.TestCase):
    def test_request_bytes(self):
        self.assertEqual(sntp.stamp(L_NS), T1)
        data = sntp.request(T1)
        self.assertEqual(len(data), 48)
        self.assertEqual(data[0], 0x23)  # LI 0, VN 4, mode 3
        self.assertEqual(data[1:40], bytes(39))
        self.assertEqual(data[40:], bytes([0xEE, 0xAF, 0x12, 0x81, 0x40, 0, 0, 0]))

    def test_reply_parsed_into_exact_offset_and_delay(self):
        self.assertEqual(sntp.parse(_reply(), T1), (T2, T3))
        self.assertEqual(sntp.sample(L_NS, T2, T3, T4_NS), (OFFSET_NS, DELAY_NS))
        # The laptop's clock 1/16 s further on, the server's unchanged: now
        # ahead of NTP, the sign follows.
        later = L_NS + 62500000
        self.assertEqual(
            sntp.sample(later, T2, T3, T4_NS + 62500000), (OFFSET_NS + 62500000, DELAY_NS)
        )
        self.assertEqual(OFFSET_NS + 62500000, 35156250)
        self.assertEqual(sntp.parse(_reply(li=1), T1), (T2, T3))  # a leap second announced

    def test_refused_replies(self):
        for reply in (
            _reply(mode=3),  # a client's packet
            _reply(mode=5),  # broadcast
            _reply(stratum=0),  # a kiss-of-death
            _reply(stratum=16),  # unsynchronised
            _reply(li=3),  # alarm: unsynchronised
            _reply(originate=T1 + 1),  # not the answer to this request
            _reply(transmit=0),
            _reply()[:47],  # short
        ):
            self.assertIsNone(sntp.parse(reply, T1), reply)

    def test_server_stamps_across_the_era(self):
        # 2036-02-07 06:28:16 UTC: the NTP seconds wrap to 0; a server just
        # past it, the laptop just before.
        wrap = (1 << 32) - ERA
        t1 = (wrap - 1) * 1000000000 + 500000000  # half a second before
        self.assertEqual(sntp.stamp(t1), (((1 << 32) - 1) << 32) | (1 << 31))
        t2 = 1 << 30  # a quarter past the wrap on the server's clock: 0.75 s after t1
        self.assertEqual(sntp.sample(t1, t2, t2, t1), (-750000000, 0))


class FakeNet:
    """The socket module for `sntp.query`: one server at ADDRESS, replies
    built from the request sent (replies(request) -> [(data, sender)]);
    recvfrom fails as a timeout once they are out."""

    AF_INET = 2
    SOCK_DGRAM = 2
    ADDRESS = ("192.0.2.7", 123)

    def __init__(self, replies):
        self.replies = replies
        self.sent = []
        self.queue = []
        self.closed = 0
        self.timeouts = []

    def getaddrinfo(self, host, port, family, kind):
        self.asked = (host, port)
        return [(family, kind, 17, "", self.ADDRESS)]

    def socket(self, family, kind):
        return self

    def sendto(self, data, address):
        self.sent.append((data, address))
        self.queue = list(self.replies(data))

    def settimeout(self, s):
        self.timeouts.append(s)

    def recvfrom(self, n):
        if not self.queue:
            raise OSError(110, "timed out")
        return self.queue.pop(0)

    def close(self):
        self.closed += 1


def _clock(times):
    times = list(times)
    return lambda: times.pop(0)


class Query(unittest.TestCase):
    def test_stale_and_foreign_replies_skipped(self):
        def replies(request):
            transmit = int.from_bytes(request[40:48], "big")
            return [
                (_reply(originate=transmit - 1), FakeNet.ADDRESS),  # a stale one
                (_reply(originate=transmit), ("198.51.100.1", 123)),  # another host
                (_reply(originate=transmit), FakeNet.ADDRESS),
            ]

        net = FakeNet(replies)
        times = _clock([L_NS, T4_NS - 2, T4_NS - 1, T4_NS])
        got = sntp.query("ntp.example", 0.5, net, _clock([10.0, 10.1, 10.2, 10.3]), times)
        self.assertEqual(got, (OFFSET_NS, DELAY_NS))
        self.assertEqual(net.asked, ("ntp.example", 123))
        self.assertEqual(net.sent, [(sntp.request(T1), FakeNet.ADDRESS)])
        self.assertEqual(net.closed, 1)
        # Each wait the time left to the deadline.
        self.assertEqual([round(s, 3) for s in net.timeouts], [0.4, 0.3, 0.2])

    def test_no_valid_reply_is_an_oserror(self):
        net = FakeNet(lambda request: [(_reply(stratum=0), FakeNet.ADDRESS)])
        with self.assertRaises(OSError):
            sntp.query("ntp.example", 0.5, net, _clock([0.0, 0.1, 0.2]), _clock([L_NS, T4_NS]))
        self.assertEqual(net.closed, 1)
        # Replies past the deadline: given up without waiting for more.
        net = FakeNet(lambda request: [(b"x", FakeNet.ADDRESS)] * 5)
        with self.assertRaises(OSError):
            sntp.query("ntp.example", 0.5, net, _clock([0.0, 0.1, 0.6]), _clock([L_NS, T4_NS]))
        self.assertEqual(len(net.timeouts), 1)


class Fake:
    """A query per server from scripts: {server: [sample, or an exception
    to raise]}; a clock that only sleep moves."""

    def __init__(self, scripts):
        self.scripts = scripts
        self.calls = []
        self.now = 0.0
        self.sleeps = []

    def query(self, server):
        self.calls.append(server)
        self.now += 0.03  # the round trip
        got = self.scripts[server].pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    def clock(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(round(s, 6))
        self.now += s

    def measure(self, servers, rounds=3):
        return sntp.measure(servers, rounds, self.query, self.sleep, self.clock, 0.25)


class Measure(unittest.TestCase):
    def test_lowest_delay_kept(self):
        fake = Fake(
            {
                "a": [(5, 40), (7, 30), (4, 50)],
                "b": [(-3, 45), (2, 25), (9, 60)],
                "c": [(1, 35), (6, 26), (8, 33)],
            }
        )
        self.assertEqual(fake.measure(["a", "b", "c"]), (2, 25))
        self.assertEqual(fake.calls, ["a", "b", "c"] * 3)
        # A round of three queries (0.09 s) then the rest of 0.25 s: each
        # server queried 0.25 s apart; no sleep after the last round.
        self.assertEqual(fake.sleeps, [0.16, 0.16])

    def test_failing_server_left_out(self):
        fake = Fake(
            {
                "a": [OSError(110, "timed out")],
                "b": [(3, 40), (4, 20), (5, 30)],
                "c": [None],  # no valid reply
            }
        )
        self.assertEqual(fake.measure(["a", "b", "c"]), (4, 20))
        self.assertEqual(fake.calls, ["a", "b", "c", "b", "b"])

    def test_offline_no_answer_without_exception(self):
        errors = [
            OSError(-3, "Temporary failure in name resolution"),  # socket.gaierror
            OSError(101, "Network is unreachable"),
            OSError(110, "timed out"),  # socket.timeout
            ValueError("label empty or too long"),  # a malformed name (UnicodeError)
        ]
        fake = Fake({k: [e] for k, e in enumerate(errors)})
        self.assertIsNone(fake.measure(list(range(4))))
        self.assertEqual(fake.calls, [0, 1, 2, 3])  # once each
        self.assertEqual(fake.sleeps, [])  # nothing left to wait for
        self.assertIsNone(Fake({}).measure([]))


class Background(unittest.TestCase):
    def test_result_of_a_finished_work(self):
        run = sntp.Background(lambda: (3, 20), start=lambda f: f())
        self.assertEqual(run.result(0), (3, 20))

    def test_failing_work_no_answer(self):
        run = sntp.Background(lambda: 1 / 0, start=lambda f: f())
        self.assertTrue(run.done)
        self.assertIsNone(run.result(0))

    def _late(self, ends_at):
        """A background run whose work ends at ends_at s of a fake clock
        that its waits move; returns (result of a 2 s wait, time waited)."""
        held = []
        now = [0.0]

        def sleep(s):
            now[0] += s
            if held and now[0] >= ends_at:
                held.pop()()

        run = sntp.Background(lambda: (3, 20), held.append, lambda: now[0], sleep)
        return run.result(2), now[0]

    def test_wait_bounded(self):
        got, waited = self._late(1.5)
        self.assertEqual(got, (3, 20))
        self.assertTrue(1.5 <= waited < 1.52, waited)  # no longer than needed
        got, waited = self._late(2.5)
        self.assertIsNone(got)
        self.assertTrue(1.99 < waited <= 2.0 + 1e-9, waited)
        got, waited = self._late(float("inf"))  # never ends: DNS hung
        self.assertIsNone(got)
        self.assertTrue(waited <= 2.0 + 1e-9, waited)
