"""Link engines on the scripted medium (MESH_DESIGN §6, §7, §8, §13, §14).

Boards run `mesh.link.LinkEngine` with real security (one network key) on
`sim.net`; next hops are static. Duty-cycle windows are scaled down (60 s)
where a scenario must exhaust them, so that runs stay short.
"""

import unittest

from mesh import frame
from mesh.counter import CEILING, FrameCounter
from mesh.frame import BROADCAST, LINK_LOCAL, ROOT, Message
from mesh.link import AUTH, JUMPS, KNOWN, MARGIN, QUOTA, REPLAYS
from mesh.ports import COUNTER_NOTICE
from mesh.replay import ReplayTable
from mesh.security import AUTHENTICATION, KeyRing, Security
from sim.medium import COLLISION, OK
from sim.net import Network
from sim.platform import FakePlatform
from sim.prng import XorShift32

_KEY = bytes(range(16))
_WRONG_KEY = bytes(range(100, 116))

A = 0x00A1
B = 0x00B1
C = 0x00C1
F = 0x00F1
R = 0x0010
E = "eve"  # the attacker's radio


def _to(hop):
    return lambda msg: hop


def _source(f):
    return frame.decode_header(f, len(f)).source


def _counter(f):
    return frame.decode_header(f, len(f)).counter


def _opens(f, key):
    """Return the reception result of frame f for a fresh board holding key."""
    platform = FakePlatform(XorShift32(99))
    security = Security(
        KeyRing(key), FrameCounter(platform.storage, platform.random), ReplayTable()
    )
    buf = bytearray(f)
    return security.receive(buf, len(buf), frame.Header(0, 0, 0, 0))


class Exchange(unittest.TestCase):
    def test_nodes_exchange_sealed_frames(self):
        net = Network(1, _KEY)
        root = net.add(ROOT, next_hop=_to(A))
        a = net.add(A, next_hop=_to(ROOT))
        b = net.add(B, next_hop=lambda msg: A if msg.dest == A else ROOT)
        eve = net.sniffer(E)
        net.full_mesh((ROOT, A, B, E))
        for board in (root, a, b):
            board.listen(20, 21)
        net.at(1000, a.submit, 20, 0, ROOT, b"punch from A")
        net.at(1200, b.submit, 20, 0, ROOT, b"punch from B")
        net.at(5000, root.submit, 21, 0, A, b"command to A")
        net.at(9000, b.submit, 21, 0, A, b"peer to peer")
        net.at(12000, root.submit, 21, 0, BROADCAST, b"to everyone")
        net.run(20000)
        self.assertEqual(sorted(root.inbox_from()), [(A, b"punch from A"), (B, b"punch from B")])
        self.assertEqual(
            a.inbox_from(), [(ROOT, b"command to A"), (B, b"peer to peer"), (ROOT, b"to everyone")]
        )
        self.assertEqual(b.inbox_from(), [(ROOT, b"to everyone")])
        # On air: ciphertext only, every frame authentic under the network key.
        frames = [f for _, f in eve.frames]
        self.assertEqual(len(frames), 5)
        for f in frames:
            self.assertFalse(b"punch" in f or b"command" in f or b"peer" in f)
            self.assertEqual(_opens(f, _KEY), None)
            self.assertEqual(_opens(f, _WRONG_KEY), AUTHENTICATION)
        for board in (root, a, b):
            c = board.engine.counters
            self.assertEqual((c.rx_auth, c.rx_replay, c.rx_malformed), (0, 0, 0))


class WrongKey(unittest.TestCase):
    def test_wrong_key_counted_per_sender(self):
        net = Network(2, _KEY)
        root = net.add(ROOT)
        a = net.add(A, next_hop=_to(ROOT))
        w1 = net.add(0x0E1, key=_WRONG_KEY, next_hop=_to(ROOT))
        w2 = net.add(0x0E2, key=bytes(16), next_hop=_to(ROOT))
        net.full_mesh((ROOT, A, 0x0E1, 0x0E2))
        root.listen(20)
        for i in range(5):
            net.at(1000 + 2000 * i, a.submit, 20, 0, ROOT, b"genuine %d" % i)
            net.at(1500 + 2000 * i, w1.submit, 20, 0, ROOT, b"forged %d" % i)
        for i in range(3):
            net.at(1700 + 2000 * i, w2.submit, 20, 0, ROOT, b"foreign %d" % i)
        net.run(15000)
        self.assertEqual(root.received(), [b"genuine %d" % i for i in range(5)])
        r = root.engine
        sent1 = net.medium.stats(0x0E1).tx_count
        sent2 = net.medium.stats(0x0E2).tx_count
        self.assertEqual((sent1, sent2), (5, 3))
        self.assertEqual(r.senders.get(0x0E1, AUTH), 5)
        self.assertEqual(r.senders.get(0x0E2, AUTH), 3)
        self.assertEqual(r.senders.get(A, AUTH), 0)
        self.assertEqual(r.senders.get(0x0E1, KNOWN), 0)  # never authenticated
        self.assertEqual(r.counters.rx_auth, 8)
        # The wrong-key boards see the network's frames fail the same way.
        self.assertEqual(w1.engine.senders.get(A, AUTH), 5)


class ReplayAfterPowerLoss(unittest.TestCase):
    """§14: after a power loss the replay table is empty; old frames replay once."""

    def setUp(self):
        net = Network(3, _KEY)
        self.net = net
        self.r = net.add(R)
        self.s = net.add(A, next_hop=_to(R))
        self.eve = net.sniffer(E)
        net.full_mesh((R, A, E))
        self.r.listen(20)
        self.payloads = [b"punch %d" % i for i in range(5)]
        for i, p in enumerate(self.payloads):
            net.at(1000 + 1000 * i, self.s.submit, 20, 0, R, p)
        net.run(10000)
        self.recorded = [f for _, f in self.eve.frames if _source(f) == A]

    def _replay(self, frames, at):
        self.eve.inject(frames, at, 500)
        self.net.run(at + 500 * len(frames) + 1000)

    def test_replays_rejected_while_powered(self):
        self.assertEqual(len(self.recorded), 5)
        self.assertEqual(self.r.received(), self.payloads)
        self._replay(self.recorded, 11000)
        self.r.reset(off_ms=100)  # soft reset: the replay table survives
        self._replay(self.recorded, 20000)
        self.assertEqual(self.r.received(), self.payloads)
        self.assertEqual(self.r.engine.senders.get(A, REPLAYS), 5)  # since the reset
        self.assertEqual(self.r.boots, 2)
        # Each burst gets A a notice (the rest within its backoff); A, whose
        # counter is above R's baseline, ignores them.
        self.assertEqual(self.r.engine.counters.notices_sent, 1)  # since the reset
        a = self.s.engine.counters
        self.assertEqual((a.notices_received, a.notices_ahead, a.jumps), (2, 2, 0))

    def test_power_loss_lets_each_old_frame_through_once(self):
        self.r.power_loss(off_ms=100)
        self._replay(self.recorded, 11000)
        # Each recorded frame accepted once: old messages delivered again.
        self.assertEqual(self.r.received(), self.payloads * 2)
        self._replay(self.recorded, 20000)
        self._replay(list(reversed(self.recorded)), 25000)
        self.assertEqual(self.r.received(), self.payloads * 2)
        engine = self.r.engine
        self.assertEqual(engine.senders.get(A, REPLAYS), 10)
        # The genuine sender's next frame has a higher counter: accepted.
        self.net.at(30000, self.s.submit, 20, 0, R, b"fresh")
        self.net.run(32000)
        self.assertEqual(self.r.received()[-1], b"fresh")
        self._replay(self.recorded, 33000)
        self.assertEqual(len(self.r.received()), 11)
        self.assertEqual(engine.senders.get(A, REPLAYS), 15)
        self.assertEqual(engine.counters.rx_replay, 15)
        # One notice to A, at the first rejection; the later ones within its
        # backoff, which A's fresh frame does not end. Ignored: A's counter
        # is above every replayed one.
        self.assertEqual(engine.counters.notices_sent, 1)
        a = self.s.engine.counters
        self.assertEqual((a.notices_received, a.notices_ahead, a.jumps), (1, 1, 0))

    def test_replay_order_bounds_acceptances(self):
        # In decreasing counter order, the first replay sets the baseline at
        # the newest old frame: every other one is then rejected.
        self.r.power_loss(off_ms=100)
        self._replay(list(reversed(self.recorded)), 11000)
        self.assertEqual(self.r.received(), self.payloads + [self.payloads[-1]])
        self.assertEqual(self.r.engine.senders.get(A, REPLAYS), 4)
        # The baseline is the highest replayed counter: below the sender's next.
        table = self.r.engine.security.replay
        self.assertEqual(table.highest(A), max(_counter(f) for f in self.recorded))


class FloodingNode(unittest.TestCase):
    """One node floods through a relay; the others' traffic keeps flowing.

    Nodes A, B and the flooder F hear each other and the relay R, the only
    neighbour of the root. A and B each send a 150-byte message every 15 s;
    F submits one every 100 ms. Duty cycle 9 % over a 60 s window: R can
    forward about 20 such frames a minute, fewer than F alone offers.
    """

    WINDOW = 60000
    BUDGET = 5400
    END = 600000

    @classmethod
    def setUpClass(cls):
        net = Network(4, _KEY, budget_ms=cls.BUDGET, window_ms=cls.WINDOW, trace=True)
        cls.net = net
        root = net.add(ROOT)
        relay = net.add(R, next_hop=_to(ROOT))
        nodes = dict((a, net.add(a, next_hop=_to(R))) for a in (A, B, F))
        net.full_mesh((R, A, B, F))
        net.link_both(R, ROOT)
        root.listen(20)
        cls.offered = {A: 0, B: 0}
        cls.flood_results = []
        stop = cls.END - 2 * cls.WINDOW  # leave time to drain
        for a, phase in ((A, 1000), (B, 8500)):
            t = phase
            while t < stop:
                net.at(t, cls._offer, nodes[a], a, t)
                t += 15000
        t = 500
        while t < stop:
            net.at(t, cls._flood, nodes[F], t)
            t += 100
        net.run(cls.END, limit=2000000)
        cls.root = root
        cls.relay = relay
        cls.nodes = nodes

    @classmethod
    def _offer(cls, board, address, t):
        result = board.submit(20, 0, ROOT, b"%04x %8d " % (address, t) + bytes(136))
        if result == 0:
            cls.offered[address] += 1

    @classmethod
    def _flood(cls, board, t):
        cls.flood_results.append(board.submit(20, 0, ROOT, b"F %8d " % t + bytes(139)))

    def _delivered(self, origin):
        return [r for r in self.root.inbox if r[1] == origin]

    def _delays(self, origin):
        # Payloads start with "<origin> <submission time> " or "F <time> ".
        start = 2 if origin == F else 5
        return [t - int(p[start : start + 8]) for t, _, _, p in self._delivered(origin)]

    def test_others_delivered_despite_the_flood(self):
        for a in (A, B):
            delivered = self._delivered(a)
            self.assertTrue(self.offered[a] >= 30, self.offered)
            # Every message offered by A and B reaches the root, once.
            self.assertEqual(len(delivered), self.offered[a], (hex(a), len(delivered)))
            self.assertEqual(len(set(r[3] for r in delivered)), len(delivered))
            # Within about one window: the relay's round robin serves A and B
            # at every turn; they wait for the relay's duty-cycle window only.
            self.assertTrue(max(self._delays(a)) < self.WINDOW + 10000, max(self._delays(a)))
        # The flooder's messages queue up behind its own share.
        mean = lambda d: sum(d) // len(d)  # noqa: E731
        self.assertTrue(mean(self._delays(F)) > 3 * mean(self._delays(A)))

    def test_flooder_gets_the_rest_not_more(self):
        flood = len(self._delivered(F))
        relay_frames = self.net.medium.stats(R).tx_count
        others = len(self._delivered(A)) + len(self._delivered(B))
        # The relay is saturated and sends one 150-byte message per frame; F
        # gets what A and B leave of its capacity.
        self.assertEqual(flood + others, relay_frames)
        self.assertTrue(flood > others, (flood, others))
        # Every frame of F heard by the relay was forwarded, is still queued,
        # or was refused by the relay's per-origin quota (§7).
        relay = self.relay.engine
        trace = self.net.medium.trace
        heard = sum(1 for _, src, dst, fate in trace if (src, dst, fate) == (F, R, OK))
        refused = relay.senders.get(F, QUOTA)
        self.assertTrue(refused > 0)
        self.assertEqual(flood + refused + len(relay.queue), heard)
        self.assertEqual((relay.senders.get(A, QUOTA), relay.senders.get(B, QUOTA)), (0, 0))
        # Most of F's flood never left F: its own queue refuses it (MP5).
        self.assertTrue(sum(1 for r in self.flood_results if r < 0) > 10 * heard)

    def test_duty_cycle_holds_for_every_board(self):
        windows = self.END // self.WINDOW + 1
        for name in (R, F, A, B):
            stats = self.net.medium.stats(name)
            self.assertTrue(stats.tx_ms <= windows * self.BUDGET, (hex(name), stats.tx_ms))
        # The relay and the flooder use their budget: the limit is what binds.
        for name in (R, F):
            used = self.net.medium.stats(name).tx_ms
            self.assertTrue(used >= (windows - 3) * self.BUDGET, (hex(name), used))
        for board in (self.relay, self.nodes[F]):
            dc = board.engine.dutycycle
            self.assertTrue(dc.used(self.END) <= self.BUDGET)
            self.assertTrue(board.engine.counters.duty_waits > 0)


class CarrierSense(unittest.TestCase):
    def _run(self, hears):
        """X sends a long frame; Y submits during it; Z hears both."""
        net = Network(5, _KEY, trace=True)
        x = net.add(0x0101, next_hop=_to(0x0303))
        y = net.add(0x0202, next_hop=_to(0x0303))
        z = net.add(0x0303)
        net.link_both(0x0101, 0x0303)
        net.link_both(0x0202, 0x0303)
        if hears:
            net.link_both(0x0101, 0x0202)
        z.listen(20)
        net.at(1000, x.submit, 20, 0, 0x0303, bytes(200))
        net.at(1100, y.submit, 20, 0, 0x0303, b"short")
        net.run(10000)
        return net, x, y, z

    def test_sensing_defers_until_the_channel_is_free(self):
        net, x, y, z = self._run(True)
        self.assertEqual(sorted(len(p) for p in z.received()), [5, 200])
        ends = dict((src, end) for end, src, dst, fate in net.medium.trace if dst == 0x0303)
        y_start = ends[0x0202] - y.engine.toa_ms(13 + 2 + 4 + 5)
        self.assertTrue(y_start >= ends[0x0101], (y_start, ends))
        self.assertTrue(y.engine.counters.busy >= 1)
        self.assertEqual(y.engine.counters.backoffs, y.engine.counters.busy)

    def test_hidden_sender_collides(self):
        # The same traffic without carrier sense between X and Y: collision.
        net, x, y, z = self._run(False)
        self.assertEqual(z.received(), [])
        fates = [fate for _, _, dst, fate in net.medium.trace if dst == 0x0303]
        self.assertEqual(fates, [COLLISION, COLLISION])
        self.assertEqual(y.engine.counters.busy, 0)

    def test_jammed_channel_drops_reports_keeps_class1(self):
        net = Network(6, _KEY)
        node = net.add(A, next_hop=_to(B))
        receiver = net.add(B)
        jammer = net.sniffer(E)
        net.full_mesh((A, B, E))
        receiver.listen(20, 200)
        # Back-to-back 255-byte frames for 10 s (about 400 ms each).
        jammer.inject([bytes(255)] * 24, 1000, 401)
        net.at(1500, node.submit, 200, 0, B, b"low priority report")
        net.at(1600, node.submit, 200, 1, B, b"class 1")
        net.run(10000)
        e = node.engine
        self.assertTrue(e.counters.give_ups >= 1)
        self.assertTrue(e.counters.senses >= 6 * e.counters.give_ups)
        self.assertEqual(e.counters.access_dropped, 1)  # the report, at the first give-up
        self.assertEqual((len(e.queue), e.counters.tx_frames), (1, 0))
        net.run(20000)
        self.assertEqual(receiver.received(), [b"class 1"])  # sent once the jam ends


class DuplicateAddress(unittest.TestCase):
    def test_two_boards_with_one_address(self):
        net = Network(7, _KEY)
        root = net.add(ROOT)
        first = net.add("first", address=0x0042, next_hop=_to(ROOT))
        second = net.add("second", address=0x0042, next_hop=_to(ROOT))
        net.full_mesh((ROOT, "first", "second"))
        root.listen(20)
        net.at(1000, second.submit, 20, 0, ROOT, b"from the second")
        net.run(5000)
        self.assertEqual(root.received(), [b"from the second"])
        self.assertTrue(first.engine.address_conflict)
        self.assertEqual(first.engine.counters.duplicate_address, 1)
        self.assertFalse(second.engine.address_conflict)
        self.assertEqual(net.medium.stats("first").rx_ok, 1)


class ReplacementBoard(unittest.TestCase):
    """§14: a board takes an address another board used, with a lower counter.

    The home rehearsal's case: relay R keeps the baseline of the gateway's
    address (0x0000) from a board with a high counter; that board is
    switched off for good and a replacement with a lower counter starts at
    the same address. R must accept the replacement without a power loss.
    """

    def test_replacement_gateway_accepted_without_power_loss(self):
        net = Network(11, _KEY)
        relay = net.add(R, next_hop=_to(ROOT))
        old = net.add("old", address=ROOT, next_hop=_to(R), start=0x500000)
        net.link_both(R, "old")
        relay.listen(20)
        before = [b"old %d" % i for i in range(3)]
        for i, p in enumerate(before):
            net.at(1000 + 1000 * i, old.submit, 20, 0, R, p)
        net.at(5000, old.power_loss, 10**9)  # switched off for good
        boards = {}

        def replace():
            boards["new"] = net.add("new", address=ROOT, next_hop=_to(R), start=0x100000)
            net.link_both(R, "new")

        net.at(6000, replace)
        after = [b"new %d" % i for i in range(8)]
        for i, p in enumerate(after):
            net.at(7000 + 1000 * i, lambda p=p: boards["new"].submit(20, 0, R, p))
        net.run(20000)
        # The first frame of the replacement is rejected; its notice raises
        # the replacement's counter, and the relay accepts what follows.
        self.assertEqual(relay.received(), before + after[1:])
        self.assertEqual(relay.boots, 1)
        new = boards["new"].engine
        self.assertEqual(new.counters.jumps, 1)
        baseline = relay.engine.security.replay.highest(ROOT)
        self.assertTrue(0x500002 + 65536 < baseline < 0x500002 + 65536 + 8, baseline)
        self.assertEqual(relay.engine.counters.rx_replay, 1)
        self.assertEqual(relay.engine.counters.notices_sent, 1)

    def test_two_boards_behind_at_each_other_converge(self):
        net = Network(12, _KEY)
        # Earlier holders of A and C with high counters, each heard by the
        # board that takes the other address.
        old_a = net.add("old a", address=A, next_hop=_to(C), start=0x500000)
        old_c = net.add("old c", address=C, next_hop=_to(A), start=0x500000)
        a = net.add("a", address=A, next_hop=_to(C), start=0x100000)
        c = net.add("c", address=C, next_hop=_to(A), start=0x100000)
        net.medium.link("old a", "c")
        net.medium.link("old c", "a")
        net.link_both("a", "c")
        a.listen(20)
        c.listen(20)
        net.at(1000, old_a.submit, 20, 0, C, b"old a")
        net.at(1500, old_c.submit, 20, 0, A, b"old c")
        net.at(3000, old_a.power_loss, 10**9)
        net.at(3000, old_c.power_loss, 10**9)
        for i in range(6):
            net.at(5000 + 1000 * i, a.submit, 20, 0, C, b"a %d" % i)
            net.at(5500 + 1000 * i, c.submit, 20, 0, A, b"c %d" % i)
        net.run(15000)
        # c rejects a's first frame and notifies it; a rejects that frame
        # too, reads the notice in it (a notice is read even in a rejected
        # frame), jumps, and notifies c in a frame c accepts: c jumps
        # before its first message.
        self.assertEqual(c.received(), [b"old a"] + [b"a %d" % i for i in range(1, 6)])
        self.assertEqual(a.received(), [b"old c"] + [b"c %d" % i for i in range(6)])
        self.assertEqual((a.engine.counters.jumps, c.engine.counters.jumps), (1, 1))
        for board in (a, c):
            self.assertTrue(board.engine.security.counter.peek() > 0x500000 + MARGIN)

    def test_live_twin_bounded(self):
        # Two boards at one address, hidden from each other, both heard by
        # the relay: each jump of one makes the other behind.
        net = Network(13, _KEY)
        relay = net.add(R)
        twins = [
            net.add("t1", address=A, next_hop=_to(R), start=0x100000),
            net.add("t2", address=A, next_hop=_to(R), start=0x200000),
        ]
        r = relay.engine.counters
        jumped = []  # (time, the relay's notices sent so far) at each jump
        for t in twins:
            net.link_both(R, t.name)
            t.engine.on_jump(lambda *_: jumped.append((net.now, r.notices_sent)))
        period = relay.engine.neighbours.period_ms
        minutes = 30
        end = minutes * 60000
        for i in range(minutes * 12):  # each twin every 5 s
            for k, t in enumerate(twins):
                net.at(1000 + 2500 * k + 5000 * i, t.submit, 20, 0, R, b"x")
        net.run(end)
        jumps = [t.engine.counters.jumps for t in twins]
        self.assertTrue(max(jumps) <= JUMPS, jumps)
        self.assertEqual(sum(jumps), 2 * JUMPS)  # the leapfrog, then the quota
        refused = sum(t.engine.counters.notices_quota for t in twins)
        self.assertTrue(refused > 0, refused)
        # The relay's notices: the leading twin's frames, accepted, keep the
        # backoff; the notices follow it (periods 0, 1, 3, 7, then every 8),
        # well below the cap of one per period.
        backoff = [0, 1, 3, 7] + list(range(15, end // period + 1, 8))
        self.assertTrue(len(jumped) < r.notices_sent <= len(backoff), (r.notices_sent, backoff))
        last, before = jumped[-1]
        after = r.notices_sent - before
        self.assertTrue(0 < after <= (end - last) // (8 * period) + 1, (after, last))
        self.assertEqual(r.notices_capped, 0)

    def test_replayed_notice_ignored(self):
        # The relay's notice to a former board at A, recorded and replayed
        # to the next board at A: its echo is not a counter that board sent.
        net = Network(14, _KEY)
        relay = net.add(R)
        first = net.add("first", address=A, next_hop=_to(R), start=0x300000)
        second = net.add("second", address=A, next_hop=_to(R), start=0x200000)
        eve = net.sniffer(E)
        net.link_both(R, "first")
        net.medium.link(R, E)
        relay.listen(20)
        net.at(1000, first.submit, 20, 0, R, b"first")
        net.at(2000, first.power_loss, 10**9)
        net.at(3000, net.link_both, R, "second")
        net.at(4000, second.submit, 20, 0, R, b"second 0")  # rejected: notified, jumps
        net.at(6000, second.submit, 20, 0, R, b"second 1")
        net.run(8000)
        self.assertEqual(second.engine.counters.jumps, 1)
        recorded = [f for _, f in eve.frames if _source(f) == R]
        self.assertEqual(len(recorded), 1)  # the notice
        second_high = second.engine.security.counter.peek() - 1
        net.at(9000, second.power_loss, 10**9)
        boards = {}

        def replace():
            boards["third"] = net.add("third", address=A, next_hop=_to(R), start=0x100000)
            net.link_both(R, "third")
            net.medium.link(E, "third")

        net.at(10000, replace)
        eve.inject(recorded, 11000, 500)  # before the third board sends anything
        net.run(12000)
        third = boards["third"].engine
        self.assertEqual((third.counters.notices_echo, third.counters.jumps), (1, 0))
        self.assertEqual(third.security.counter.peek(), 0x100000)
        # The relay's own notice: above everything the second board sent.
        # The third board starts sending 8 presence periods after the
        # relay's last rejection from A: a new episode, notified at once.
        later = 8 * relay.engine.neighbours.period_ms
        for i in range(3):
            t = later + 13000 + 1000 * i
            net.at(t, lambda i=i: boards["third"].submit(20, 0, R, b"third %d" % i))
        net.run(later + 20000)
        self.assertEqual(third.counters.jumps, 1)
        self.assertTrue(third.security.counter.peek() > second_high + MARGIN)
        self.assertEqual(relay.received(), [b"first", b"second 1", b"third 1", b"third 2"])

    def test_forged_notice_beyond_the_ceiling_refused(self):
        # A key holder (insider) sends notices of its choice: the counter
        # never goes above the ceiling.
        net = Network(15, _KEY)
        board = net.add(A, next_hop=_to(R), start=0x100000)
        insider = net.add(R)
        net.link_both(A, R)
        net.at(1000, board.submit, 20, 0, R, b"x")  # counter 0x100000

        def forge(x):
            payload = bytearray(6)
            payload[:3] = x.to_bytes(3, "little")
            payload[3:] = (0x100000).to_bytes(3, "little")  # an echo the board sent
            insider.engine.send(Message(LINK_LOCAL, 0, COUNTER_NOTICE, payload), A)
            insider.node.wake()

        net.at(2000, forge, CEILING - MARGIN)  # the jump would end at CEILING + 1
        net.run(3000)
        e = board.engine
        self.assertEqual((e.counters.notices_ceiling, e.counters.jumps), (1, 0))
        self.assertEqual(e.security.counter.peek(), 0x100001)
        net.at(4000, forge, CEILING - MARGIN - 1)
        net.run(5000)
        self.assertEqual(e.security.counter.peek(), CEILING)
