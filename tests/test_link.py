"""Link engine, driven step by step (MESH_DESIGN §6, §8, §13, §14; MP5)."""

import unittest

from mesh import frame, ports
from mesh import profile as profiles
from mesh.counter import CEILING, COUNTER_LIMIT, RECORD_KEY, FrameCounter
from mesh.frame import BROADCAST, ROOT, Header, Message
from mesh.link import (
    AUTH,
    BAD_CLASS,
    BAD_DEST,
    BAD_PORT,
    BROADCAST_CLASS,
    CW_MAX,
    CW_MIN,
    EXHAUSTED,
    JUMPS,
    KNOWN,
    MARGIN,
    NO_ROUTE,
    ORIGIN_QUOTA,
    QUEUE_FULL,
    REPLAYS,
    TOO_LONG,
    UNSUPPORTED,
    LinkEngine,
    SenderCounters,
    open_link,
)
from mesh.neighbours import silence_ms
from mesh.radio import CHANNEL, RX, RX_ERROR, SENSE, SENSE_ACTION, TX, TX_DONE
from mesh.reliable import encode_acks
from mesh.replay import ReplayTable
from mesh.security import KeyRing, Security
from mesh.txqueue import TxQueue
from sim.platform import FakePlatform
from sim.prng import XorShift32

_KEY = bytes(range(16))
_OTHER_KEY = bytes(range(1, 17))
_EU = profiles.get(profiles.EU_869)
_ATTEMPTS = 6  # carrier senses before giving up (§8)
_BUDGET = 10000  # scaled duty-cycle budget per 60 s window
_WINDOW = 60000

A = 0x00A1
B = 0x00B1
C = 0x00C1
D = 0x00D1


def _engine(address, seed=1, key=_KEY, hop=None, start=None, profile=_EU, budget=_BUDGET):
    """Return a started engine; hop: static next hop of every message."""
    platform = FakePlatform(XorShift32(seed))
    if start is not None:
        platform.storage.set(RECORD_KEY, start.to_bytes(4, "little"))
        platform.storage.commit()
    next_hop = None if hop is None else (lambda msg: hop)
    engine = open_link(
        address,
        key,
        platform.storage,
        platform.retained,
        platform.random,
        profile,
        7,
        next_hop,
        budget_ms=budget,
        window_ms=_WINDOW,
    )
    engine.step(0, None)
    return engine


def _actions(engine, now, event=None):
    return list(engine.step(now, event))


def _drain(engine, now, actions=None):
    """Transmit everything engine has queued on an idle channel; return (frames, now).

    actions: those of the engine's last step, if it was not driven by _drain.
    """
    frames = []
    if not actions:
        actions = _actions(engine, now)
    while actions:
        action = actions[0]
        if action[0] == SENSE:
            actions = _actions(engine, now, (CHANNEL, False))
        else:
            frames.append(action[1])
            toa = engine.toa_ms(len(action[1]))
            now += toa
            actions = _actions(engine, now, (TX_DONE, toa))
    return frames, now


def _rx(engine, now, data):
    return _actions(engine, now, (RX, data, -80, 10))


class _Inbox:
    """Handler recording (origin, port, payload) of delivered messages."""

    def __init__(self):
        self.messages = []

    def __call__(self, origin, msg, header):
        self.messages.append((origin, msg.port, bytes(msg.payload)))


class Submission(unittest.TestCase):
    def test_accepted_messages_get_sequences(self):
        e = _engine(A, hop=B)
        self.assertEqual(e.submit(20, 0, ROOT, b"datagram"), 0)
        s = e.submit(20, 1, B, b"class 1")
        self.assertTrue(0 <= s <= 0xFFFF)
        self.assertEqual(e.submit(20, 1, ROOT, b"again"), (s + 1) & 0xFFFF)
        self.assertEqual(e.submit(200, 0, BROADCAST, b"all"), (s + 2) & 0xFFFF)
        self.assertEqual(len(e.queue), 4)

    def test_refusals_at_submission(self):
        e = _engine(A, hop=B)
        for port in (0, 1, 3, 9, 10, 15, 256, -1, "20"):
            self.assertEqual(e.submit(port, 0, ROOT, b"x"), BAD_PORT, port)
        for cls in (3, -1, None):
            self.assertEqual(e.submit(20, cls, ROOT, b"x"), BAD_CLASS, cls)
        self.assertEqual(e.submit(20, 2, ROOT, b"x"), UNSUPPORTED)
        for dest in (A, -1, 0x10000, None):
            self.assertEqual(e.submit(20, 0, dest, b"x"), BAD_DEST, dest)
        self.assertEqual(e.submit(20, 1, BROADCAST, b"x"), BROADCAST_CLASS)
        self.assertEqual(e.submit(20, 0, ROOT, bytes(201)), TOO_LONG)
        self.assertEqual(len(e.queue), 0)
        self.assertEqual(e.submit(20, 0, ROOT, bytes(200)), 0)
        self.assertEqual(len(e.queue), 1)

    def test_no_next_hop_refused(self):
        e = _engine(A)
        self.assertEqual(e.submit(20, 0, ROOT, b"x"), NO_ROUTE)
        self.assertTrue(e.submit(20, 0, BROADCAST, b"x") >= 0)  # no route needed

    def test_frame_limit_of_the_profile(self):
        # A profile capping the transmission time caps the payload below 200 B.
        capped = profiles.Profile(0x7F, "capped", 869525000, 125000, 5, None, None, 1000)
        capped.max_tx_ms = 100
        e = _engine(A, hop=B, profile=capped)
        self.assertTrue(e.limit < 100)
        room = e.limit - frame.OVERHEAD - 2
        self.assertEqual(e.submit(20, 0, ROOT, bytes(room + 1)), TOO_LONG)
        self.assertEqual(e.submit(20, 0, ROOT, bytes(room)), 0)

    def test_queue_full_and_own_quota(self):
        e = _engine(A, hop=B)
        e.set_queue(TxQueue(8, 2))
        results = [e.submit(20, 0, ROOT, b"m%d" % i) for i in range(6)]
        # Own traffic is one origin: refused once the queue is more than half
        # full and the origin holds its quota.
        self.assertEqual(results, [0, 0, 0, 0, 0, ORIGIN_QUOTA])
        e.set_queue(TxQueue(4))
        results = [e.submit(20, 0, ROOT, b"m%d" % i) for i in range(5)]
        self.assertEqual(results, [0, 0, 0, 0, QUEUE_FULL])
        self.assertEqual(e.counters.refused_full, 1)
        self.assertEqual(e.counters.refused_quota, 1)

    def test_exhausted_counter_fails_queued_messages(self):
        hops = {B: B, C: C}
        e = _engine(A, start=COUNTER_LIMIT - 1)
        e.next_hop = lambda msg: hops[msg.dest]
        failures = []
        e.on_failure(lambda dest, port, seq, reason: failures.append((dest, port, seq, reason)))
        s1 = e.submit(20, 1, B, b"first")
        s2 = e.submit(21, 1, C, b"second")
        self.assertEqual(e.submit(22, 0, C, b"datagram"), 0)
        frames, now = _drain(e, 10)
        self.assertEqual(len(frames), 1)  # the last counter
        self.assertEqual(frame.decode_header(frames[0], len(frames[0])).counter, 0xFFFFFE)
        self.assertEqual(sorted(failures), [(B, 20, s1, EXHAUSTED), (C, 21, s2, EXHAUSTED)])
        self.assertEqual(len(e.queue), 0)
        self.assertEqual(e.submit(20, 0, B, b"late"), EXHAUSTED)


class Dispatch(unittest.TestCase):
    def test_bind_checks_ports(self):
        e = _engine(A)
        for port in (0, 1, 9, 15, 256, -1):
            self.assertRaises(ValueError, e.bind, port, print)
        for port in (0, 12, 15, 16, 200):
            self.assertRaises(ValueError, e.bind_mesh, port, print)
        e.bind(16, print)
        e.bind(255, print)
        e.bind_mesh(ports.DODAG_INFO, print)
        e.bind_mesh(ports.ACK, print)

    def test_messages_dispatched_by_port(self):
        sender = _engine(A, hop=B)
        receiver = _engine(B, seed=2)
        on20 = _Inbox()
        on200 = _Inbox()
        receiver.bind(20, on20)
        receiver.bind(200, on200)
        sender.submit(20, 0, B, b"twenty")
        sender.submit(200, 0, B, b"two hundred")
        sender.submit(21, 0, B, b"unbound")
        frames, now = _drain(sender, 0)
        self.assertEqual(len(frames), 1)  # aggregated: one next hop
        _rx(receiver, now, frames[0])
        self.assertEqual(on20.messages, [(A, 20, b"twenty")])
        self.assertEqual(on200.messages, [(A, 200, b"two hundred")])
        c = receiver.counters
        self.assertEqual((c.delivered, c.rx_no_handler, c.rx_frames), (2, 1, 1))
        self.assertEqual((c.rx_messages[20], c.rx_messages[21], c.rx_messages[200]), (1, 1, 1))
        self.assertEqual(sender.counters.tx_messages[20], 1)

    def test_upward_forwarded_then_delivered_at_root(self):
        node = _engine(A, hop=B)
        relay = _engine(B, seed=2, hop=ROOT)
        root = _engine(ROOT, seed=3)
        inbox = _Inbox()
        relay.bind(20, inbox)
        root.bind(20, inbox)
        node.submit(20, 0, ROOT, b"up")
        frames, now = _drain(node, 0)
        actions = _rx(relay, now, frames[0])
        self.assertEqual(inbox.messages, [])
        self.assertEqual((relay.counters.forwarded, len(relay.queue)), (1, 1))
        # Forwarding starts after a random delay of at most one slot (§7).
        if not actions:
            self.assertTrue(now < relay.deadline() <= now + relay.slot_ms)
            now = relay.deadline()
        frames, now = _drain(relay, now, actions)
        header = frame.decode_header(frames[0], len(frames[0]))
        self.assertEqual((header.source, header.dest), (B, ROOT))
        _rx(root, now, frames[0])
        self.assertEqual(inbox.messages, [(A, 20, b"up")])  # origin restored from mode 6

    def test_downward_and_broadcast_origins(self):
        root = _engine(ROOT, hop=A)
        node = _engine(A, seed=2, hop=ROOT)
        inbox = _Inbox()
        node.bind(30, inbox)
        root.submit(30, 0, A, b"down")
        root.submit(30, 0, BROADCAST, b"everyone")
        frames, now = _drain(root, 0)
        for f in frames:
            _rx(node, now, f)
        self.assertEqual(sorted(inbox.messages), [(ROOT, 30, b"down"), (ROOT, 30, b"everyone")])

    def test_mesh_port_link_local(self):
        sender = _engine(A)
        receiver = _engine(B, seed=2)
        inbox = _Inbox()
        receiver.bind_mesh(ports.DODAG_INFO, inbox)
        msg = Message(frame.LINK_LOCAL, 0, ports.DODAG_INFO, b"")
        sender.send(msg, BROADCAST, trickle_reset=True)
        frames, now = _drain(sender, 0)
        _rx(receiver, now, frames[0])
        self.assertEqual(inbox.messages, [(A, ports.DODAG_INFO, b"")])

    def test_other_link_destination_overheard(self):
        sender = _engine(A, hop=C)
        bystander = _engine(B, seed=2, hop=ROOT)
        inbox = _Inbox()
        bystander.bind(20, inbox)
        overheard = []
        bystander.overheard = lambda h, msgs, now: overheard.append((h.dest, len(msgs)))
        sender.submit(20, 0, B, b"via C")  # P2P to B, but the next hop is C
        frames, now = _drain(sender, 0)
        _rx(bystander, now, frames[0])
        self.assertEqual(inbox.messages, [])
        self.assertEqual(overheard, [(C, 1)])
        self.assertEqual(bystander.counters.rx_overheard, 1)
        self.assertEqual(len(bystander.queue), 0)

    def test_every_decoded_frame_passed_to_decoded_first(self):
        # Overheard ones included, before the messages are processed, with
        # the neighbour-table entry of the sender (the root sequence, §9).
        sender = _engine(A, hop=C)
        bystander = _engine(B, seed=2, hop=ROOT)
        inbox = _Inbox()
        bystander.bind(20, inbox)
        seen = []

        def decoded(h, msgs, entry, now):
            seen.append((h.dest, [bytes(m.payload) for m in msgs], entry, len(inbox.messages)))

        bystander.decoded = decoded
        sender.submit(20, 0, B, b"via C")  # overheard: for C
        sender.submit(20, 0, BROADCAST, b"all")
        frames, now = _drain(sender, 0)
        for f in frames:
            _rx(bystander, now, f)
        entry = bystander.neighbours.get(A)
        self.assertIsNotNone(entry)
        self.assertEqual(seen, [(C, [b"via C"], entry, 0), (BROADCAST, [b"all"], entry, 0)])
        self.assertEqual(len(inbox.messages), 1)  # the broadcast, after decoded


class Reception(unittest.TestCase):
    def setUp(self):
        self.sender = _engine(A, hop=B)
        self.receiver = _engine(B, seed=2)
        self.inbox = _Inbox()
        self.receiver.bind(20, self.inbox)
        self.heard = []
        self.receiver.heard = lambda h, rssi, snr, now: self.heard.append((h.source, h.counter))

    def _frames(self, payloads, now=0):
        for p in payloads:
            self.sender.submit(20, 0, B, p)
            frames, now = _drain(self.sender, now)
        return frames

    def test_frame_is_sealed(self):
        self.sender.submit(20, 0, B, b"secret punch data")
        frames, _ = _drain(self.sender, 0)
        f = frames[0]
        self.assertFalse(b"secret" in f)
        h = frame.decode_header(f, len(f))
        self.assertEqual((h.source, h.dest, h.rank), (A, B, frame.RANK_INFINITE))
        self.assertEqual(h.counter, self.sender.security.counter.peek() - 1)

    def test_replay_counted_per_sender(self):
        f = self._frames([b"one"])[0]
        _rx(self.receiver, 100, f)
        _rx(self.receiver, 200, f)
        _rx(self.receiver, 300, f)
        self.assertEqual(self.inbox.messages, [(A, 20, b"one")])
        self.assertEqual(self.receiver.counters.rx_replay, 2)
        self.assertEqual(self.receiver.senders.get(A, REPLAYS), 2)
        self.assertEqual(self.heard, [(A, frame.decode_header(f, len(f)).counter)])
        # A notice to A (§14) at the first replay; the second within its backoff.
        self.assertEqual(self.receiver.counters.notices_sent, 1)

    def test_wrong_key_counted_per_sender(self):
        stranger = _engine(C, seed=3, key=_OTHER_KEY, hop=B)
        stranger.submit(20, 0, B, b"forged")
        frames, now = _drain(stranger, 0)
        _rx(self.receiver, now, frames[0])
        _rx(self.receiver, now + 1, frames[0])  # not a replay: never authenticated
        genuine = self._frames([b"real"], now + 2)[0]
        _rx(self.receiver, now + 1000, genuine)
        r = self.receiver
        self.assertEqual(self.inbox.messages, [(A, 20, b"real")])
        self.assertEqual((r.counters.rx_auth, r.counters.rx_replay), (2, 0))
        self.assertEqual(r.senders.get(C, AUTH), 2)
        self.assertEqual(r.senders.get(C, KNOWN), 0)
        self.assertEqual(r.senders.get(A, AUTH), 0)
        self.assertEqual([s for s, _ in self.heard], [A])

    def test_authentication_failure_of_a_known_sender(self):
        f = self._frames([b"one"])[0]
        _rx(self.receiver, 100, f)
        tampered = bytearray(f)
        tampered[-1] ^= 1
        _rx(self.receiver, 200, bytes(tampered))
        self.assertEqual(self.receiver.senders.get(A, AUTH), 1)
        self.assertEqual(self.receiver.senders.get(A, KNOWN), 1)

    def test_version_length_and_crc_errors_counted(self):
        f = bytearray(self._frames([b"one"])[0])
        f[0] &= 0x3F  # protocol version 0
        _rx(self.receiver, 100, bytes(f))
        _rx(self.receiver, 101, b"short")
        _rx(self.receiver, 102, bytes(256))
        self.receiver.step(103, (RX_ERROR, -120, -15))
        c = self.receiver.counters
        self.assertEqual((c.rx_version, c.rx_length, c.rx_crc, c.rx_frames), (1, 2, 1, 0))
        self.assertEqual(self.heard, [])

    def test_malformed_body_dropped_whole(self):
        # A sealed frame whose second message uses the reserved mode 7.
        buf = bytearray(frame.MAX_FRAME)
        first = Message(frame.P2P, 0, 20, b"ok", A, B)
        second = Message(frame.P2P, 0, 20, b"not bundled", A, B)
        n = frame.encode(buf, Header(B, A, 0, 255), [first, second])
        body = frame.HEADER_SIZE + 2 + 1 + 4 + 2  # control, port, length, addresses, payload
        buf[body] = 7 << 5 | 1
        self.sender.security.seal(buf, n)
        _rx(self.receiver, 100, bytes(buf[:n]))
        self.assertEqual(self.receiver.counters.rx_malformed, 1)
        self.assertEqual(self.inbox.messages, [])

    def test_duplicate_address_detected(self):
        twin = _engine(B, seed=7, hop=A)  # another board with the receiver's address
        twin.submit(20, 0, A, b"from the twin")
        frames, now = _drain(twin, 0)
        f = bytearray(frames[0])
        self.assertFalse(self.receiver.address_conflict)
        # The twin addressed A; the frame from the own address is caught at
        # step 4 whatever its link destination.
        _rx(self.receiver, now, bytes(f))
        r = self.receiver
        self.assertTrue(r.address_conflict)
        self.assertEqual(r.counters.duplicate_address, 1)
        self.assertEqual((self.heard, r.counters.rx_overheard), ([], 0))

    def test_sender_counters_bounded(self):
        s = SenderCounters(capacity=2)
        s.add(1, AUTH)
        s.add(2, REPLAYS)
        s.add(1, AUTH)
        s.add(3, AUTH)  # evicts 2, the least recently updated
        self.assertEqual(s.addresses(), [1, 3])
        self.assertEqual((s.get(1, AUTH), s.get(2, REPLAYS), s.evictions), (2, 0, 1))


class Access(unittest.TestCase):
    def test_carrier_sense_before_transmission(self):
        e = _engine(A, hop=B)
        e.submit(20, 0, ROOT, b"x")
        self.assertEqual(_actions(e, 5), [SENSE_ACTION])
        self.assertEqual(_actions(e, 5), [])  # waits for the answer
        actions = _actions(e, 6, (CHANNEL, False))
        self.assertEqual([a[0] for a in actions], [TX])
        self.assertEqual(e.dutycycle.used(6), e.toa_ms(len(actions[0][1])))

    def _busy(self, e, now):
        """Answer busy to a pending sense; return (backoff in slots, now)."""
        self.assertEqual(_actions(e, now, (CHANNEL, True)), [])
        wait = e.deadline() - now
        self.assertEqual(wait % e.slot_ms, 0)
        now = e.deadline()
        return wait // e.slot_ms, now

    def test_backoff_windows_double_up_to_32(self):
        drawn = [set() for _ in range(_ATTEMPTS - 1)]
        for seed in range(60):
            e = _engine(A, seed=seed, hop=B)
            e.submit(20, 1, ROOT, b"x")
            now = 0
            self.assertEqual(_actions(e, now), [SENSE_ACTION])
            for attempt in range(_ATTEMPTS - 1):
                k, now = self._busy(e, now)
                drawn[attempt].add(k)
                self.assertEqual(_actions(e, now), [SENSE_ACTION])
        cw = CW_MIN
        for attempt in range(_ATTEMPTS - 1):
            self.assertTrue(min(drawn[attempt]) >= 1)
            # Within [1, CW], and beyond the previous window: CW doubled.
            self.assertTrue(cw // 2 < max(drawn[attempt]) <= cw, (attempt, sorted(drawn[attempt])))
            cw = min(2 * cw, CW_MAX)
        self.assertEqual(e.slot_ms, e.toa_ms(17))  # presence frame at SF7

    def _give_up(self, e):
        """Answer busy to _ATTEMPTS senses; return (retry time, its wait in slots)."""
        now = 0
        self.assertEqual(_actions(e, now), [SENSE_ACTION])
        for attempt in range(_ATTEMPTS):
            self.assertEqual(e.counters.give_ups, 0)
            k, now = self._busy(e, now)
            if attempt < _ATTEMPTS - 1:
                self.assertEqual(_actions(e, now), [SENSE_ACTION])
        self.assertEqual(e.counters.give_ups, 1)
        return now, k

    def test_reports_dropped_after_six_busy_attempts(self):
        e = _engine(A, hop=B)
        e.submit(200, 0, ROOT, b"low priority report")  # priority 3
        presence = Message(frame.FIRST_HOP, 0, ports.PRESENCE, b"\x00\x01")
        e.send(presence, B)  # priority 2
        now, _ = self._give_up(e)
        self.assertEqual(len(e.queue), 0)
        self.assertEqual(e.counters.access_dropped, 2)
        self.assertEqual(_actions(e, now), [])  # nothing left to send
        self.assertEqual(e.counters.tx_frames, 0)

    def test_class1_and_priority1_kept_and_retried(self):
        e = _engine(A, hop=B)
        e.submit(200, 1, ROOT, b"class 1, priority 3")
        e.submit(20, 0, ROOT, b"class 0, priority 1")
        now, _ = self._give_up(e)
        self.assertEqual(len(e.queue), 2)
        self.assertEqual(e.counters.access_dropped, 0)
        # Retried later: a new procedure, with its own six attempts.
        self.assertEqual(_actions(e, now), [SENSE_ACTION])
        for _ in range(_ATTEMPTS - 1):
            _, now = self._busy(e, now)
            self.assertEqual(_actions(e, now), [SENSE_ACTION])
        self.assertEqual(e.counters.give_ups, 1)
        actions = _actions(e, now, (CHANNEL, False))
        self.assertEqual([a[0] for a in actions], [TX])
        self.assertEqual(e.counters.tx_messages[20] + e.counters.tx_messages[200], 2)

    def test_retry_after_give_up_within_32_slots(self):
        waits = set()
        for seed in range(40):
            e = _engine(A, seed=seed, hop=B)
            e.submit(20, 0, ROOT, b"x")
            waits.add(self._give_up(e)[1])
        self.assertTrue(min(waits) >= 1 and max(waits) <= CW_MAX, sorted(waits))
        self.assertTrue(max(waits) > CW_MAX // 2, sorted(waits))


class DutyCycleRules(unittest.TestCase):
    def test_charged_at_start_then_measured_excess(self):
        e = _engine(A, hop=B)
        e.submit(20, 0, ROOT, b"x" * 50)
        _actions(e, 0)
        tx = _actions(e, 1, (CHANNEL, False))[0][1]
        toa = e.toa_ms(len(tx))
        self.assertEqual(e.dutycycle.used(1), toa)
        e.step(1 + toa + 40, (TX_DONE, toa + 40))
        self.assertEqual(e.dutycycle.used(1 + toa + 40), toa + 40)

    def test_refused_reports_dropped_class1_kept(self):
        e = _engine(A, hop=B)
        presence = Message(frame.FIRST_HOP, 0, ports.PRESENCE, b"\x00\x01")
        e.dutycycle.start(0, 7000)  # above 60 % (priority 3), below 80 % (priority 2)
        e.submit(200, 0, ROOT, b"low report")  # priority 3, class 0: dropped
        e.submit(200, 1, ROOT, b"low class 1")  # priority 3, class 1: kept
        e.send(presence, B)  # priority 2: fits
        e.submit(20, 0, ROOT, b"high")  # priority 1: fits
        frames, now = _drain(e, 1)
        self.assertEqual(e.counters.duty_dropped, 1)
        sent = frame.decode_header(frames[0], len(frames[0]))
        self.assertEqual((len(frames), sent.dest), (1, B))
        self.assertEqual(e.counters.tx_messages[ports.PRESENCE], 1)
        self.assertEqual(e.counters.tx_messages[20], 1)
        self.assertEqual(e.counters.tx_messages[200], 0)
        self.assertEqual(len(e.queue), 1)  # the class 1 message waits for budget
        # Above 80 %: a presence report is dropped too.
        e.dutycycle.start(now, 1500)
        e.send(Message(frame.FIRST_HOP, 0, ports.PRESENCE, b"\x00\x02"), B)
        frames, now = _drain(e, now + 1)
        self.assertEqual((frames, e.counters.duty_dropped, len(e.queue)), ([], 2, 1))

    def test_waits_for_the_window_to_release_airtime(self):
        e = _engine(A, hop=B)
        e.dutycycle.start(0, _BUDGET)  # whole budget used at t = 0
        e.submit(20, 0, ROOT, b"high priority")  # priority 1: stays queued
        self.assertEqual(_actions(e, 10), [])
        self.assertEqual(len(e.queue), 1)
        steps = 0
        now = 10
        while True:
            now = e.deadline()
            self.assertTrue(now is not None)
            steps += 1
            actions = _actions(e, now)
            if actions:
                break
        self.assertEqual(actions, [SENSE_ACTION])
        # The charge counts for a whole window (60 bins of 1 s) plus a bin.
        self.assertTrue(_WINDOW <= now <= _WINDOW + 1000, now)
        self.assertTrue(steps <= 62, steps)
        self.assertTrue(e.counters.duty_waits >= 1)


class ForwardingDelay(unittest.TestCase):
    def test_relay_waits_up_to_one_slot(self):
        delays = set()
        for seed in range(40):
            node = _engine(A, seed=100 + seed, hop=B)
            relay = _engine(B, seed=seed, hop=ROOT)
            node.submit(20, 0, ROOT, b"up")
            frames, now = _drain(node, 0)
            actions = _rx(relay, now, frames[0])
            if actions:
                self.assertEqual(actions, [SENSE_ACTION])
                delays.add(0)
            else:
                delays.add(relay.deadline() - now)
                self.assertEqual(_actions(relay, relay.deadline()), [SENSE_ACTION])
        self.assertTrue(min(delays) >= 0 and max(delays) <= _engine(B).slot_ms, sorted(delays))
        self.assertTrue(len(delays) > 20, sorted(delays))


class Deferral(unittest.TestCase):
    """§7: a deferred forward (a child's report, until the relay's next
    presence) leaves at its time, or earlier with a frame to its next hop."""

    def _report(self, relay, now, until):
        h = Header(B, A, 1, 16, 0)
        msg = Message(frame.UPWARD, 0, ports.PRESENCE, b"\x10\x00\x00\x01", origin=A)
        relay.forward(msg, h, now, True, until)
        return _actions(relay, now)  # as after a reception

    def _decoded(self, data):
        # (origin, port) of the messages of a frame, as the root receives them.
        root = _engine(ROOT, seed=3)
        inbox = _Inbox()
        root.bind(20, inbox)
        root.bind_mesh(ports.PRESENCE, inbox)
        _rx(root, 0, data)
        return sorted((origin, port) for origin, port, _ in inbox.messages)

    def test_leaves_at_its_time(self):
        relay = _engine(B, hop=ROOT)
        self.assertEqual(self._report(relay, 0, 5000), [])
        now = relay.deadline()
        self.assertTrue(now <= relay.slot_ms)
        self.assertEqual(_actions(relay, now), [])  # not due: no carrier sense
        self.assertEqual(relay.deadline(), 5000)
        frames, _ = _drain(relay, 5000)
        self.assertEqual(len(frames), 1)
        self.assertEqual(self._decoded(frames[0]), [(A, ports.PRESENCE)])

    def test_joins_a_frame_to_its_next_hop(self):
        relay = _engine(B, hop=ROOT)
        self._report(relay, 0, 50000)
        _actions(relay, relay.deadline())
        self.assertTrue(relay.submit(20, 0, ROOT, b"own") >= 0)
        frames, _ = _drain(relay, 1000)
        self.assertEqual(len(frames), 1)
        self.assertEqual(self._decoded(frames[0]), [(A, ports.PRESENCE), (B, 20)])
        self.assertEqual((len(relay.queue), relay.deadline()), (0, None))


def _class1():
    return Message(frame.FIRST_HOP, 1, 20, b"up", seq=1)


def _presence():
    # A node's own presence (first hop).
    return Message(frame.FIRST_HOP, 0, ports.PRESENCE, b"\x00\x00\x00")


def _datagram():
    return Message(frame.FIRST_HOP, 0, 20, b"up")


def _bundled():
    # A child's presence forwarded by its parent (class 0).
    return Message(frame.UPWARD, 0, ports.PRESENCE, b"\x10\x00\x00\x00", origin=C)


class ReplyWindow(unittest.TestCase):
    """§8 reply window: after a frame to the root that the root answers (a class
    1/2 message, or a node's own presence), its sender, and the nodes that
    overhear it from their preferred parent, wait for the root's reply, then
    (the latter) draw a backoff."""

    def _frame(self, source, dest, messages):
        # The first frame of source, to dest, carrying messages.
        e = _engine(source, seed=5)
        for m in messages:
            e.send(m, dest)
        (f,), _ = _drain(e, 0)
        return f

    def _child(self):
        # A node whose preferred parent is B (routing's hook).
        e = _engine(C, hop=B)
        e.preferred = lambda: B
        return e

    def _next_start(self, engine, now, until=10000):
        # Start of the engine's next frame on an idle channel, its timers
        # followed up to until; None if none.
        actions = _actions(engine, now)
        while True:
            if actions:
                if actions[0][0] == TX:
                    return now
                actions = _actions(engine, now, (CHANNEL, False))
                continue
            d = engine.deadline()
            if d is None or d > until:
                return None
            now = max(now, d)
            actions = _actions(engine, now)

    def test_child_waits_on_its_parent_frame_to_the_root(self):
        for messages in ([_class1()], [_presence(), _bundled()]):
            f = self._frame(B, ROOT, messages)
            c = self._child()
            _rx(c, 1000, f)
            self.assertEqual(c.counters.reply_waits, 1)
            c.submit(20, 0, ROOT, b"own")
            start = self._next_start(c, 1000)
            end = 1000 + c.reply_ms  # then a backoff of [0, CW] slots
            self.assertTrue(end < start <= end + CW_MIN * c.slot_ms + 1, start - end)

    def test_child_does_not_wait_on_other_frames(self):
        cases = (
            (B, ROOT, [_datagram(), _bundled()]),  # nothing the root answers
            (A, ROOT, [_class1()]),  # not the preferred parent
            (B, A, [_class1()]),  # not to the root
        )
        for source, dest, messages in cases:
            f = self._frame(source, dest, messages)
            c = self._child()
            _rx(c, 1000, f)
            c.submit(20, 0, ROOT, b"own")
            self.assertEqual(self._next_start(c, 1000), 1000, (source, dest))
            self.assertEqual(c.counters.reply_waits, 0)

    def test_sender_waits_for_the_reply(self):
        for message in (_class1(), _presence()):
            a = _engine(A, hop=ROOT)
            a.send(message, ROOT)
            (f,), end = _drain(a, 0)
            a.submit(21, 0, ROOT, b"next")
            start = self._next_start(a, end)
            self.assertTrue(end + a.reply_ms < start <= end + a.reply_ms + CW_MIN * a.slot_ms + 1)

    def test_sender_does_not_wait_after_other_frames(self):
        for hop, message in ((ROOT, _datagram()), (B, _class1())):
            a = _engine(A, hop=hop)
            a.send(message, hop)
            (f,), end = _drain(a, 0)
            a.submit(21, 0, ROOT, b"next")
            self.assertEqual(self._next_start(a, end), end, hop)


def _error(seq):
    # A direct error (§12): link-local, class 1, port 4.
    return Message(frame.LINK_LOCAL, 1, ports.ERROR, bytes(10), seq=seq)


class DirectReplyWindow(unittest.TestCase):
    """§8 reply window after a frame carrying a link-local class 1 message (a
    direct error) to one neighbour, which acknowledges it at once: the sender
    keeps the window before its next frame. Not after a frame to every
    neighbour, a class 0 frame to one, or an upward class 1 frame to a
    parent other than the root (its acknowledgement is passive)."""

    _next_start = ReplyWindow._next_start

    def _first(self, engine, now=0):
        # The engine's first frame on an idle channel: (frame, end, actions at TX_DONE).
        self.assertEqual(_actions(engine, now)[0][0], SENSE)
        actions = _actions(engine, now, (CHANNEL, False))
        self.assertEqual(actions[0][0], TX)
        f = actions[0][1]
        toa = engine.toa_ms(len(f))
        return f, now + toa, _actions(engine, now + toa, (TX_DONE, toa))

    def test_sender_waits_after_a_direct_error(self):
        a = _engine(A, seed=5)
        a.send(_error(1), B)
        a.send(_error(2), C)
        f, end, actions = self._first(a)
        self.assertEqual(frame.decode_header(f, len(f)).dest, B)
        self.assertEqual(actions, [])  # no carrier sense at the frame's end
        self.assertTrue(a.deadline() > end + a.reply_ms, a.deadline() - end)
        self.assertEqual(_actions(a, end + a.reply_ms - 1), [])
        start = self._next_start(a, end + a.reply_ms - 1)
        self.assertTrue(
            end + a.reply_ms < start <= end + a.reply_ms + CW_MIN * a.slot_ms + 1, start - end
        )
        self.assertEqual(a.counters.tx_messages[ports.ERROR], 2)  # the second, to C

    def test_sender_does_not_wait_after_other_frames(self):
        cases = (
            (BROADCAST, _error(1)),  # no single addressee
            (B, Message(frame.LINK_LOCAL, 0, ports.ACK, encode_acks(((B, 1),)))),  # class 0
            (B, _class1()),  # upward, to a parent other than the root
        )
        for hop, message in cases:
            a = _engine(A, seed=5)
            a.send(message, hop)
            a.send(_error(2), C)
            f, end, actions = self._first(a)
            self.assertEqual(frame.decode_header(f, len(f)).dest, hop)
            self.assertEqual(actions[0][0], SENSE, hop)  # the next frame at once
            ((kind, g),) = _actions(a, end, (CHANNEL, False))
            self.assertEqual((kind, frame.decode_header(g, len(g)).dest), (TX, C), hop)


class EngineChecks(unittest.TestCase):
    def test_bad_address(self):
        p = FakePlatform(XorShift32(1))
        e = _engine(A)
        for address in (BROADCAST, -1, 0x10000):
            self.assertRaises(
                ValueError,
                LinkEngine,
                address,
                e.security,
                e.dutycycle,
                e.queue,
                p.random,
                7,
                _EU,
            )

    def test_unexpected_radio_events_ignored(self):
        e = _engine(A, hop=B)
        e.step(1, (CHANNEL, False))
        e.step(2, (TX_DONE, 30))
        self.assertEqual((e.counters.unexpected, e.counters.tx_frames), (2, 0))
        self.assertRaises(ValueError, e.step, 3, (99,))


# --- Counter-behind notice (§14) ---------------------------------------------


def _le24(value):
    return bytes((value & 0xFF, (value >> 8) & 0xFF, value >> 16))


def _notice(x, echo, extra=b""):
    """A counter-behind notice: the notifier's baseline x, then the echo."""
    return Message(frame.LINK_LOCAL, 0, ports.COUNTER_NOTICE, _le24(x) + _le24(echo) + extra)


def _history(engine, count, dest=B):
    """Return count frames of engine to dest (port 20), sent from its current time."""
    frames = []
    now = engine.now
    for i in range(count):
        engine.submit(20, 0, dest, b"%d" % i)
        out, now = _drain(engine, now)
        frames += out
    return frames


def _sealed(engine, dest, messages):
    """Return the one frame of engine to link destination dest carrying messages
    (and whatever it already queued for dest)."""
    for m in messages:
        engine.send(m, dest)
    frames, _ = _drain(engine, engine.now)
    assert len(frames) == 1
    return frames[0]


def _opened(f):
    """Return (header, messages) of frame f, opened under the network key."""
    platform = FakePlatform(XorShift32(99))
    security = Security(
        KeyRing(_KEY), FrameCounter(platform.storage, platform.random), ReplayTable()
    )
    buf = bytearray(f)
    h = Header(0, 0, 0, 0)
    assert security.receive(buf, len(buf), h) is None
    return h, frame.decode_messages(buf, frame.HEADER_SIZE, len(buf) - frame.TAG_SIZE)


def _notices(frames):
    """Return [(link destination, x, echo)] of the notices frames carry."""
    out = []
    for f in frames:
        h, messages = _opened(f)
        for m in messages:
            if m.port == ports.COUNTER_NOTICE:
                p = bytes(m.payload)
                x = int.from_bytes(p[:3], "little")
                out.append((h.dest, x, int.from_bytes(p[3:6], "little")))
    return out


class Notifier(unittest.TestCase):
    """The receiver's side: a frame rejected as a replay gets its link source
    a notice (the receiver's baseline X, the lowest rejected counter E)."""

    def setUp(self):
        self.frames = _history(_engine(A, hop=B, start=1000), 12)  # counters 1000-1011
        self.r = _engine(B, seed=2)
        self.period = self.r.neighbours.period_ms
        _rx(self.r, 0, self.frames[9])  # baseline 1009

    def _notified(self, now, i):
        # Replay frames[i] at now; return the notices sent then.
        acts = _rx(self.r, now, self.frames[i])
        frames, _ = _drain(self.r, now, acts)
        return _notices(frames)

    def test_replay_notified_at_once(self):
        acts = _rx(self.r, 100, self.frames[5])
        self.assertEqual(acts, [SENSE_ACTION])
        frames, _ = _drain(self.r, 100, acts)
        self.assertEqual(_notices(frames), [(A, 1009, 1005)])
        _, (m,) = _opened(frames[0])
        self.assertEqual((m.mode, m.cls, len(m.payload)), (frame.LINK_LOCAL, 0, 6))
        c = self.r.counters
        sent = c.tx_messages[ports.COUNTER_NOTICE]
        self.assertEqual((c.rx_replay, c.notices_sent, sent), (1, 1, 1))

    def test_notice_goes_at_repair_priority(self):
        self.r.dutycycle.start(0, 9000)  # above 80 %: reports of priority 2 and 3 dropped
        self.assertEqual(self._notified(100, 5), [(A, 1009, 1005)])
        self.assertEqual(self.r.counters.duty_dropped, 0)

    def test_no_notice_to_the_own_address(self):
        twin = _engine(B, seed=7, hop=A, start=5000)  # another board at the receiver's address
        f = _history(twin, 2, dest=A)
        _rx(self.r, 100, f[1])  # accepted, then dropped: duplicate address
        acts = _rx(self.r, 200, f[0])  # rejected as a replay
        c = self.r.counters
        self.assertEqual((c.duplicate_address, c.rx_replay, c.notices_sent), (1, 1, 0))
        self.assertEqual((acts, len(self.r.queue)), ([], 0))

    def test_backoff_doubles_up_to_eight_periods(self):
        p = self.period
        times = []
        for k in range(51):  # a replay every half period for 25 periods
            now = 100 + k * p // 2
            times += [now - 100 for _ in self._notified(now, k % 9)]
        self.assertEqual(times, [0, p, 3 * p, 7 * p, 15 * p, 23 * p])

    def test_backoff_kept_across_an_acceptance(self):
        q = self.period // 4
        self.assertEqual(len(self._notified(100, 0) + self._notified(100 + 4 * q, 3)), 2)
        # The next notice two periods after the last one, at 100 + 12 q.
        self.assertEqual(self._notified(100 + 5 * q, 1), [])  # echo 1001
        _rx(self.r, 100 + 6 * q, self.frames[10])  # a fresh frame of A: the echo forgotten
        self.assertEqual(self._notified(100 + 7 * q, 4), [])  # the backoff kept
        self.assertEqual(self._notified(100 + 12 * q, 6), [(A, 1010, 1004)])

    def test_backoff_restarts_after_eight_quiet_periods(self):
        p = self.period
        for t in (0, p, 3 * p):  # gaps 1, 2, 4: the next one 8 periods
            self.assertEqual(len(self._notified(100 + t, 0)), 1)
        # A rejection 8 periods minus 1 ms after the last one: the same
        # episode, notified (the backoff passed), the gap still 8 periods.
        self.assertEqual(len(self._notified(100 + 11 * p - 1, 0)), 1)
        self.assertEqual(self._notified(100 + 12 * p - 1, 0), [])
        # 8 periods without a rejection: a new episode, the gap one period.
        self.assertEqual(len(self._notified(100 + 20 * p - 1, 0)), 1)
        self.assertEqual(len(self._notified(100 + 21 * p - 1, 0)), 1)

    def test_at_most_one_notice_per_period(self):
        p = self.period
        others = [
            _history(_engine(address, seed=address, hop=B, start=2000), 2) for address in (C, D)
        ]
        _rx(self.r, 10, others[0][1])
        _rx(self.r, 11, others[1][1])
        out = []
        now = 100
        for f in (self.frames[0], others[0][0], others[1][0]):  # three sources rejected
            acts = _rx(self.r, now, f)
            frames, now = _drain(self.r, now, acts)
            out += _notices(frames)
        self.assertEqual(out, [(A, 1009, 1000)])
        self.assertEqual(self.r.counters.notices_capped, 2)
        # One period after the first notice: the third source's next rejection.
        acts = _rx(self.r, 100 + p, others[1][0])
        frames, now = _drain(self.r, 100 + p, acts)
        self.assertEqual(_notices(frames), [(D, 2001, 2000)])
        self.assertEqual(self._notified(now + 1, 0), [])  # capped: within its period
        self.assertEqual(self.r.counters.notices_capped, 3)

    def test_echo_is_the_lowest_rejected_since_the_last_notice(self):
        p = self.period
        acts = _rx(self.r, 100, self.frames[5])  # notice queued: echo 1005
        _rx(self.r, 101, self.frames[2])  # lower: the queued notice carries it
        _rx(self.r, 102, self.frames[7])
        frames, _ = _drain(self.r, 103, acts)
        self.assertEqual(_notices(frames), [(A, 1009, 1002)])
        _rx(self.r, 100 + p // 2, self.frames[6])  # within the backoff, the lowest since
        self.assertEqual(self._notified(100 + p, 8), [(A, 1009, 1006)])

    def test_accepted_frame_drops_the_queued_notice(self):
        acts = _rx(self.r, 100, self.frames[5])
        acts = _actions(self.r, 101, (CHANNEL, True))  # busy: backoff, the frame packed again
        self.assertEqual((acts, len(self.r.queue)), ([], 1))
        _rx(self.r, 102, self.frames[10])  # a fresh frame of A: baseline 1010
        self.assertEqual(len(self.r.queue), 0)
        frames, _ = _drain(self.r, self.r.deadline())
        self.assertEqual(frames, [])
        # Its backoff kept: the next notice one period after the dropped one.
        self.assertEqual(self._notified(200, 5), [])
        self.assertEqual(self._notified(100 + self.period, 7), [(A, 1010, 1005)])

    def test_notice_on_air_carries_the_baseline_of_that_instant(self):
        acts = _rx(self.r, 100, self.frames[5])  # packed, the channel sensed
        _rx(self.r, 101, self.frames[10])  # accepted meanwhile: baseline 1010
        frames, _ = _drain(self.r, 102, acts)
        self.assertEqual(_notices(frames), [(A, 1010, 1005)])
        self.assertEqual(len(self.r.queue), 0)


class NoticeReceiver(unittest.TestCase):
    """The side of the board behind: a notice addressed to it raises its
    next counter to the notifier's baseline X + MARGIN + 1."""

    def setUp(self):
        self.b = _engine(A, hop=B, start=1000)
        _history(self.b, 2)  # counters 1000 and 1001 sent
        self.notifier = _engine(B, seed=2, hop=A, start=50000)
        self.jumps = []
        self.b.on_jump(lambda *args: self.jumps.append(args))

    def _notify(self, message, dest=A, now=None):
        # The notifier's frame carrying message to dest, received by the board.
        f = _sealed(self.notifier, dest, [message])
        _rx(self.b, self.b.now + 100 if now is None else now, f)

    def _next(self):
        return self.b.security.counter.peek()

    def _counts(self):
        c = self.b.counters
        return (
            c.notices_received,
            c.jumps,
            c.notices_ahead,
            c.notices_echo,
            c.notices_ceiling,
            c.notices_twin,
            c.notices_quota,
            c.notices_malformed,
        )

    def test_jump_above_the_notifiers_baseline(self):
        self._notify(_notice(200000, 1001))
        new = 200000 + MARGIN + 1
        self.assertEqual(self._next(), new)
        self.assertEqual(self.jumps, [(1002, new, B, 200000, 1001)])
        self.assertEqual(self._counts(), (1, 1, 0, 0, 0, 0, 0, 0))
        (f,) = _history(self.b, 1)
        self.assertEqual(frame.decode_header(f, len(f)).counter, new)

    def test_board_ahead_ignores_it(self):
        self._notify(_notice(1001, 1001))  # next counter 1002, above X
        self.assertEqual((self._next(), self.jumps), (1002, []))
        self._notify(_notice(1002, 1001))  # next counter = X: behind
        self.assertEqual(self._next(), 1002 + MARGIN + 1)
        self.assertEqual(self._counts(), (2, 1, 1, 0, 0, 0, 0, 0))

    def test_echo_must_be_a_counter_sent_since_boot(self):
        for echo in (999, 1002, 0xFFFFFF):  # before the start; not sent yet
            self._notify(_notice(5000, echo))
        self.assertEqual((self._next(), self.b.counters.notices_echo), (1002, 3))
        self._notify(_notice(5000, 1000))
        (f,) = _history(self.b, 1)  # counter 5000 + MARGIN + 1
        self._notify(_notice(80000, 5000))  # jumped over, never sent
        self.assertEqual(self.b.counters.notices_echo, 4)
        self._notify(_notice(80000, frame.decode_header(f, len(f)).counter))
        self.assertEqual(self._next(), 80000 + MARGIN + 1)
        self.assertEqual(self.b.counters.jumps, 2)

    def test_ceiling(self):
        self._notify(_notice(CEILING - MARGIN, 1001))  # the jump would end above it
        self.assertEqual((self._next(), self.b.counters.notices_ceiling), (1002, 1))
        self._notify(_notice(CEILING - MARGIN - 1, 1001))
        self.assertEqual(self._next(), CEILING)

    def test_three_jumps_per_boot(self):
        for _ in range(JUMPS + 1):
            (f,) = _history(self.b, 1)
            c = frame.decode_header(f, len(f)).counter
            self._notify(_notice(c + 100, c))
        self.assertEqual(self._next(), c + 1)  # the last one refused
        self.assertEqual(len(self.jumps), JUMPS)
        self.assertEqual(self._counts(), (4, 3, 0, 0, 0, 0, 1, 0))

    def test_no_jump_while_another_board_heard_at_the_own_address(self):
        twin = _engine(A, seed=7, hop=B, start=9000)
        (f,) = _history(twin, 1)
        t = self.b.now + 100
        _rx(self.b, t, f)  # accepted: a counter the board never sent
        self.assertEqual((self.b.counters.duplicate_address, self.b.own_heard), (1, t))
        limit = silence_ms(self.b.neighbours.period_ms)
        self._notify(_notice(20000, 1001), now=t + limit - 1)
        self.assertEqual((self._next(), self.b.counters.notices_twin), (1002, 1))
        self._notify(_notice(20000, 1001), now=t + limit)
        self.assertEqual(self._next(), 20000 + MARGIN + 1)

    def test_own_frame_replayed_is_no_evidence(self):
        (f,) = _history(self.b, 1)  # counter 1002
        _rx(self.b, self.b.now + 100, f)  # an outsider replays it to the board: accepted
        self.assertEqual((self.b.counters.duplicate_address, self.b.own_heard), (1, None))
        self._notify(_notice(20000, 1002))
        self.assertEqual(self._next(), 20000 + MARGIN + 1)

    def test_acted_upon_in_a_frame_rejected_as_a_replay(self):
        n = self.notifier
        n.submit(20, 0, A, b"beside the notice")
        old = _sealed(n, A, [_notice(20000, 1001)])
        n.submit(20, 0, A, b"later")
        (fresh,), _ = _drain(n, n.now)
        inbox = _Inbox()
        self.b.bind(20, inbox)
        seen = []
        self.b.heard = lambda h, rssi, snr, now: seen.append(("heard", h.counter))
        self.b.decoded = lambda h, messages, entry, now: seen.append(("decoded", h.counter))
        _rx(self.b, self.b.now + 100, fresh)
        _rx(self.b, self.b.now + 100, old)  # rejected as a replay: its notice only
        self.assertEqual(self._next(), 20000 + MARGIN + 1)
        self.assertEqual(self.b.counters.rx_replay, 1)
        self.assertEqual(inbox.messages, [(B, 20, b"later")])
        counter = frame.decode_header(fresh, len(fresh)).counter
        self.assertEqual(seen, [("heard", counter), ("decoded", counter)])

    def test_replayed_frame_to_another_address_ignored(self):
        old = _sealed(self.notifier, C, [_notice(20000, 1001)])
        fresh = _sealed(self.notifier, A, [Message(frame.LINK_LOCAL, 0, 20, b"x")])
        _rx(self.b, self.b.now + 100, fresh)
        _rx(self.b, self.b.now + 100, old)
        self.assertEqual(self._next(), 1002)
        self.assertEqual(self._counts(), (0, 0, 0, 0, 0, 0, 0, 0))

    def test_short_payload_and_broadcast_ignored_longer_payload_read(self):
        short = Message(frame.LINK_LOCAL, 0, ports.COUNTER_NOTICE, _le24(20000) + b"\xe9\x03")
        self._notify(short)
        self._notify(_notice(20000, 1001), dest=BROADCAST)
        self.assertEqual((self._next(), self.b.counters.notices_malformed), (1002, 2))
        self._notify(_notice(20000, 1001, extra=b"\x01\x02"))  # the first 6 bytes
        self.assertEqual(self._next(), 20000 + MARGIN + 1)
        self.assertEqual(self._counts(), (3, 1, 0, 0, 0, 0, 0, 2))
