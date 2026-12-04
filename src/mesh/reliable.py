"""Class 1: hop-by-hop reliability (MESH_DESIGN §12 class 1; §9; §11 ports 3, 4; MP5, MP15).

One `Reliable` per `mesh.link.LinkEngine` (``engine.reliable``), plugged into
its extension points (`sent`, `overheard`, `tick`, `timer`), its forwarding
(`owe`, `hold`) and its receive path (duplicate cache, `acknowledge`); it
handles mesh ports 3 (acknowledgement) and 4 (error). Class 2 runs over it at
every hop (§12).

**Sender** (own and forwarded class 1/2 messages, any hop): a message sent in
a frame waits in the transmit queue (`mesh.txqueue`: *waiting*) until the
next hop acknowledges it:

- **passive acknowledgement**: the node overhears the next hop forward the
  message, identified by origin, destination, port and sequence (§11,
  `identity`);
- **explicit acknowledgement** (port 3): an entry (link source = this node,
  low 16 bits of the frame counter) acknowledges every class 1/2 message of
  that frame; only the frame's link destination may send it.

Timeout (§9, §12): from the end of the frame, the time on air of a frame of
the frame limit (255 B) + 6 slots; towards the root, its batching delay
(20 times the time on air of an 8-entry acknowledgement frame: at most 5 %
of the channel, §16) + that frame + 6 slots. The next hop's p_ack
(`NeighbourTable.acked`, §9) gets **one sample per frame** (next hop, frame
counter low 16 bits), whatever the number of class 1/2 messages the frame
carries: a success at the first acknowledgement of one of them (one
explicit entry acknowledges them all; a passive one proves the frame was
received), a failure when the last of them still pending times out without
any acknowledged. Towards the root, a failure of a frame that ended within
one batching delay of the frame of the last failed sample towards the root
gives no sample: one lost batch acknowledges several frames of a relay and
is one loss, not one per frame (the attempts of one message are more than
a root timeout apart, longer than the batching delay, so each still fails
once).

**Retry delay** (§12): a timed-out message is queued again after a random
delay in [0, w) (from the engine's random source; one draw per frame,
whose messages stay together), waiting meanwhile: two hidden senders whose
frames collided at their common next hop time out together and would
retry together, and collide again, at every attempt. The range w is
`RETRY_SLOTS` slots (``retry_ms``) doubled per frame of this node timed out
since its last acknowledgement, this one included (any next hop; a frame
timed out with none of its messages acknowledged), at most
`RETRY_DOUBLINGS` (3) times: 64, 128, then 256 slots. Binary exponential
backoff, as 802.11 and 802.15.4: sustained collisions between hidden
terminals slow the retries down instead of keeping the channel busy
(congestion collapse). Any acknowledgement of one of the node's frames
(explicit, passive, or a late one from the root) resets the count. The
cap keeps a delay below one presence period at every SF (256 slots: 13 s
at SF7, 24 s at SF8, 42 s at SF9, 84 s at SF10, 169 s at SF11, 338 s at
SF12, against 30, 30, 60, 120, 300, 600 s), within the holding of 2
periods (MP15) and the silence limits. The delay moves the retry only:
timeouts and failure decisions stay anchored on the frame's end.

**Late root acknowledgement** (§12): under load the root's medium access
can delay its batch beyond the timeout. Towards the root the retry still
goes after the timeout (and its delay), but each slot keeps the frame
counters of its message's last `ATTEMPTS` transmissions there: a root
acknowledgement of
any of them removes the message whatever its state (waiting, queued for
its retry, held, or `_LATE` below). A timed-out frame's failure is decided
one root timeout after its timeout (a table of one pending failure per
slot: a slot times out at most once per root timeout), then subject to
the batching delay rule; the root's acknowledgement of that frame arriving
before cancels it and counts as a success. After the last attempt the
message waits one more root timeout (`_LATE`) before the reroute below.
Every acknowledgement frame with an entry for this node, from the root or
a relay, whatever the frame acknowledged (sampled already, late, or not
kept), is that neighbour's answer (`NeighbourTable.answered`), as is a
passive acknowledgement that gives no sample (its frame sampled already):
it ends the run of failed samples that makes a link judged by
reachability unreachable (the root's, or the preferred parent's while it
is the last candidate; §9, `mesh.neighbours`).

After `ATTEMPTS` (3) transmissions to one next hop, the injected
``engine.reroute(msg, hop)`` ("next hop after failure"; routing's parent
set later) returns another next hop (fresh attempts), hop itself (kept:
fresh attempts towards it, after a retry delay; routing keeps the root,
and the preferred parent when it is the last candidate, while they are
candidates apart from drops, `mesh.parents`), `HOLD` (no
route for now: held) or None (no alternative: the message fails, reason
1).

**Holding during repair** (MP15): a class 1/2 message without next hop
(``engine.next_hop`` returns None, or `HOLD` above) keeps its queue entry
for `HOLD_PERIODS` (2) presence periods; the route is queried again every
`POLL_SLOTS` slots (Imin) and at once on `route_changed`. Then it fails
with reason 3 (no route).

**Ungrounded** (§9 root sequence and grounding, §12; routing calls
`grounding`): while the node is ungrounded (detached, or floating), its
upward class 1/2 messages are held: those queued at the loss of grounding
at once, a waiting one at its timeout (no retry, no drop of the parent:
its retry delay and its last root timeout end held too), new ones on
arrival (``engine.next_hop`` gives them none: a received one is held and
acknowledged explicitly). The 2 periods of a received (forwarded)
message are counted from the **loss of grounding** (``ungrounded_at``),
not from its arrival: neither an arrival, a hand-over nor a rejoin
restarts them, so that a message handed over inside a rootless structure
is delivered or failed within a bound (§12), instead of getting a new
hold at every holder. Grounding again resumes the held messages
(`route_changed`).

**Failure** of a message: an own message is reported to the application
(``engine.failed``: destination, port, sequence, reason); for a forwarded
one an error (port 4, class 1) goes to the message's origin; an error
about an error is never generated, only counted (``errors_dropped``).
**Direct error** (§12): when the origin is a neighbour heard within the
silence limit, the error goes to it link-local (``errors_direct``),
whatever the route or the grounding (a direct error is never held); the
origin acknowledges it at once, so its sender keeps the reply window
after the frame before its next one (`mesh.link`, §8); once
its attempts are exhausted it gets fresh ones, after a retry delay, while
the origin is heard, for at most the holding from the first exhaustion
(``_since``), then it is dropped and counted. **Error of an upward
message** (§12): a node's error never goes upward (it would need the
route whose lack failed the message, and the root has no downward route,
§10). When its origin is not heard at the failure, the node holds it
(link-local, no link destination yet) for the holding, counted from the
failure, and tests the origin again at every poll (Imin), at every
`route_changed` and once more at the end: the error goes direct as soon
as the origin is heard (``errors_direct``; its fresh attempts as above),
and is dropped and counted at the end of its holding (``hold_expired``,
``errors_dropped``: the MP5 exception of §2 and §12). The root sends its
errors to a neighbour origin the same way, otherwise downward. An error
the root cannot route (``engine.next_hop`` gives none: downward routing,
§10, comes later, so any origin it does not reach directly) is dropped
and counted at once (``errors_dropped``), not held: so is the root's
direct error once its fresh attempts end. An error takes the entry of the
message it reports, whatever the node's quota (`mesh.txqueue`).

**Receiver** (`mesh.link.LinkEngine._receive`): every class 1/2 message
received is looked up in the duplicate cache (`DUPLICATES` = 128 entries,
oldest evicted, an entry ignored after `DUPLICATE_PERIODS` = 2 presence
periods; at the root, where every upward message ends, `ROOT_DUPLICATES` =
256 entries and `ROOT_DUPLICATE_PERIODS` = 6 periods). At the destination
the window slides: a duplicate dropped there refreshes its entry, so that
the window runs from the last copy received (a relay whose acknowledgements
from the destination are lost keeps retrying; each copy dropped extends the
window). **Custody** (§12): a duplicate is dropped at its destination, and
elsewhere only while the node holds a copy (`holding`: queued, waiting or
held); a node that has handed it over takes it again as a new arrival
(it came back through a loop, or its sender missed the acknowledgement:
the destination filters the extra copy). The frame gets one explicit
acknowledgement entry when it carries a duplicate (dropped or taken
again), a message delivered here or a message held; the root batches up
to `ACK_BATCH` (8) entries per frame for at most its batching delay, any
other node sends at once. **Presence of a root child** (§9 presence
probe): the root also acknowledges a frame carrying a node's own presence
(first hop, mode 6), without class 1/2 message, with a **lazy** entry
(``acknowledge(..., lazy=True)``), kept apart from the batch: it starts no
batching delay and goes with the next batch, or at the latest with the
root's next beacon (`flush_acks`, called by routing just before the beacon
is queued: the lazy entries are sent to every neighbour, so that they
share the beacon's frame), or when `LAZY_BATCH` (24) of them are waiting;
the batch keeps its own frame and timing (the root sends as many frames as
before the probe, each of them heard as a proof of the root's presence),
messages of 8 entries at most. The root child takes its sample from it
(`mesh.reports`, ``engine.root_entry``). **Immediate reply** (§8 reply
window): the root answers at once a relaying root child's presence probe
and its retransmissions (a duplicate), as the link decides
(``acknowledge(..., reply=True)``): the entry leaves with the batch and
lazy entries waiting, up to `ACK_BATCH` in all, in an acknowledgement the
engine sends before its other traffic (`mesh.link`, ``replies``); the
entries left keep their rule.
A forwarded message queued normally is acknowledged passively when the relay forwards it; if it
has not gone on air within half a timeout (queue, duty cycle, busy channel),
the relay acknowledges it explicitly (`owe`). A frame with a class 1/2
message the relay refused (queue full or quota) gets no explicit
acknowledgement at all, since the entry would cover the refused message too.

Readings where §11/§12 are silent: a copy waiting for the acknowledgement
of the node it comes back from is not held (that node took it; its
acknowledgement, not atomic with the reception, may still release the
copy: with both the copy and the returned message dropped, none would
remain); the sample of a frame whose messages
end differently (acknowledged if any was: the frame was received; a
message removed from the queue while pending, by a redirect or a hold,
leaves the frame to its other messages); the identity of a link-local message
(`identity`), no explicit acknowledgement for a frame with a refused
message (above), a held message's holding counted from the first time it
is held, across resumptions, unless it is a received upward message held
while the node is ungrounded since a known loss of grounding (above); the
node's own upward messages (its submissions, first-hop mode) keep that
per-message count: they are no hand-over; so does a held error
(link-local, held at the failure that creates it: counted from the loss
of grounding, it would fail at once); a node ungrounded since boot (never
grounded) counts every message from its first hold (no loss of grounding
to count from; being floating, it is no candidate parent, so it receives
no hand-over). Class 1 alone cannot survive a relay reboot after the
relay acknowledged (explicitly, or by forwarding a frame then lost):
class 2 recovers it (§12).

Bounded memory: per-slot state arrays of the queue size (`ATTEMPTS`
counters per slot towards the root), a queue-size table of pending root
failures, a 128-entry duplicate cache (256 at the root), an 8-entry batch and 24 lazy
entries, one count of consecutive frames timed out.
"""

from mesh import frame
from mesh.frame import BROADCAST, DOWNWARD, FIRST_HOP, LINK_LOCAL, P2P, ROOT, UPWARD, Message
from mesh.neighbours import silence_ms
from mesh.platform import randbelow
from mesh.ports import ACK, ERROR
from mesh.txqueue import accepted

ATTEMPTS = 3  # transmissions per next hop (§12)
ACK_BATCH = 8  # entries per root acknowledgement frame (§16)
LAZY_BATCH = 3 * ACK_BATCH  # root: lazy entries waiting at most (§9 presence probe)
ACK_ENTRY = 4  # link source 2 B, frame counter low 16 bits 2 B (§11 port 3)
ACK_SHARE = 20  # root acknowledgements use at most 1/20 (5 %) of the channel (§16)
TIMEOUT_SLOTS = 6  # forwarding delay 1, backoff 4, margin 1 (§9)
DUPLICATES = 128  # duplicate cache entries (§12)
DUPLICATE_PERIODS = 2  # presence periods an entry is kept
ROOT_DUPLICATES = 256  # the root's: every upward message ends there
ROOT_DUPLICATE_PERIODS = 6
HOLD_PERIODS = 2  # presence periods a message without route is held (MP15)
POLL_SLOTS = 32  # held messages query the route again every Imin (§9)
RETRY_SLOTS = 32  # base range of the random delay of a retry after the timeout (§12)
RETRY_DOUBLINGS = 3  # that range doubles per consecutive frame timed out, at most 3 times

HOLD = -1  # reroute result: no route for now, hold the message

# Error reasons (port 4, §11).
UNREACHABLE = 1  # next hop unreachable (attempts exhausted)
NOT_NEIGHBOUR = 2  # next hop not a neighbour (source route, §10)
NO_ROUTE = 3  # no route (holding expired)
QUEUE_FULL = 4
DUTY_CYCLE = 5
TOO_DEEP = 6  # route beyond 8 hops

ERROR_SIZE = 10  # reason 1, next hop 2, origin 2, destination 2, port 1, sequence 2
NO_HOP = BROADCAST  # next hop field of an error without next hop (reason 3)

# Per-slot state.
_IDLE = 0  # queued, not waiting for an acknowledgement
_PENDING = 1  # sent, waiting for an acknowledgement
_HELD = 2  # held during repair
_LATE = 3  # towards the root, last attempt timed out: one more root timeout
_DELAY = 4  # timed out, queued: its retry waits its random delay


def _classed(msg):
    return msg.cls != 0


def _upward(msg):
    return msg.mode == UPWARD or msg.mode == FIRST_HOP


def _upward_classed(msg):
    return msg.cls != 0 and (msg.mode == UPWARD or msg.mode == FIRST_HOP)


def encode_acks(entries):
    """Return the port 3 payload of entries, an iterable of (link source, counter).

    counter: frame counter (its low 16 bits are sent).
    """
    out = bytearray()
    for source, counter in entries:
        if type(source) is not int or source < 0 or source > 0xFFFF:
            raise ValueError("source out of range")
        out.append(source & 0xFF)
        out.append(source >> 8)
        out.append(counter & 0xFF)
        out.append((counter >> 8) & 0xFF)
    if not out:
        raise ValueError("no entry")
    return bytes(out)


def decode_acks(payload):
    """Return the [(link source, counter low 16 bits)] of a port 3 payload.

    Raises ValueError unless the payload holds whole entries, at least one.
    """
    n = len(payload)
    if not n or n % ACK_ENTRY:
        raise ValueError("bad acknowledgement length")
    return [
        (payload[i] | payload[i + 1] << 8, payload[i + 2] | payload[i + 3] << 8)
        for i in range(0, n, ACK_ENTRY)
    ]


def encode_error(reason, hop, origin, dest, port, seq):
    """Return the port 4 payload: reason, next hop, then the failed message's identity."""
    if type(reason) is not int or reason < 1 or reason > 255:
        raise ValueError("reason out of range")
    for value in (hop, origin, dest, seq):
        if type(value) is not int or value < 0 or value > 0xFFFF:
            raise ValueError("field out of range")
    if type(port) is not int or port < 0 or port > 255:
        raise ValueError("port out of range")
    return bytes(
        (
            reason,
            hop & 0xFF,
            hop >> 8,
            origin & 0xFF,
            origin >> 8,
            dest & 0xFF,
            dest >> 8,
            port,
            seq & 0xFF,
            seq >> 8,
        )
    )


def decode_error(payload):
    """Return (reason, next hop, origin, destination, port, sequence) of a port 4 payload.

    Raises ValueError unless it is exactly `ERROR_SIZE` bytes with a reason
    other than 0.
    """
    p = payload
    if len(p) != ERROR_SIZE or not p[0]:
        raise ValueError("bad error message")
    return (p[0], p[1] | p[2] << 8, p[3] | p[4] << 8, p[5] | p[6] << 8, p[7], p[8] | p[9] << 8)


def identity(msg, source, link_dest):
    """Return the identity (origin, destination, port, sequence) of a class 1/2 message.

    source, link_dest: link source and destination of the frame carrying it
    (the origin of a first-hop message is its link source). The root is the
    destination of upward messages and the origin of downward ones. §11 names
    the flow (origin, destination, port); a link-local message, which §11
    does not cover, is identified by its link source and destination. None
    for broadcasts (class 0 only, §12) and messages without sequence.
    """
    seq = msg.seq
    if seq is None:
        return None
    mode = msg.mode
    if mode == FIRST_HOP:
        return (source, ROOT, msg.port, seq)
    if mode == UPWARD:
        return (msg.origin, ROOT, msg.port, seq)
    if mode == DOWNWARD:
        return (ROOT, msg.dest, msg.port, seq)
    if mode == P2P:
        return (msg.origin, msg.dest, msg.port, seq)
    if mode == LINK_LOCAL:
        return (source, link_dest, msg.port, seq)
    return None


class DuplicateCache:
    """Identities of the class 1/2 messages received lately (§12), bounded.

    A ring of capacity entries: a new identity evicts the oldest one
    (``evictions``); an entry older than the age given to `seen` is ignored.
    """

    def __init__(self, capacity=DUPLICATES):
        if capacity < 1:
            raise ValueError("bad capacity")
        self.capacity = capacity
        self.evictions = 0
        self._keys = [None] * capacity
        self._times = [0] * capacity
        self._index = {}
        self._next = 0

    def __len__(self):
        return len(self._index)

    def seen(self, key, now, max_age):
        """Return True if key was added less than max_age ms before now."""
        i = self._index.get(key)
        if i is None:
            return False
        if now - self._times[i] >= max_age:
            del self._index[key]
            self._keys[i] = None
            return False
        return True

    def add(self, key, now):
        """Record key at now (refreshes it if present)."""
        i = self._index.get(key)
        if i is not None:
            self._times[i] = now
            return
        i = self._next
        old = self._keys[i]
        if old is not None:
            del self._index[old]
            self.evictions += 1
        self._keys[i] = key
        self._times[i] = now
        self._index[key] = i
        self._next = (i + 1) % self.capacity


class Reliable:
    """Class 1 state of one link engine (see the module docstring)."""

    def __init__(self, engine):
        self.engine = engine
        self.queue = engine.queue
        self.counters = engine.counters
        if engine.is_root:
            self.duplicates = DuplicateCache(ROOT_DUPLICATES)
            self._dup_periods = ROOT_DUPLICATE_PERIODS
        else:
            self.duplicates = DuplicateCache(DUPLICATES)
            self._dup_periods = DUPLICATE_PERIODS
        slot = engine.slot_ms
        self.relay_timeout_ms = engine.toa_ms(engine.limit) + TIMEOUT_SLOTS * slot
        ack_frame = engine.toa_ms(frame.OVERHEAD + 2 + ACK_BATCH * ACK_ENTRY)
        self.batch_ms = ACK_SHARE * ack_frame
        self.root_timeout_ms = self.batch_ms + ack_frame + TIMEOUT_SLOTS * slot
        self.poll_ms = POLL_SLOTS * slot
        self.retry_ms = RETRY_SLOTS * slot  # base range of the retry delay (`retry_window_ms`)
        n = self.queue.entries
        self._msg = [None] * n  # message tracked in each queue slot
        self._state = bytearray(n)
        self._hop = [0] * n  # next hop of the last transmission
        self._ctr = [0] * n  # its frame counter, low 16 bits
        self._sampled = bytearray(n)  # that frame already has its p_ack sample
        self._due = [None] * n  # acknowledgement timeout
        self._key = [None] * n  # identity, while pending
        self._since = [None] * n  # first time held
        self._osrc = [0] * n  # owed explicit acknowledgement: link source,
        self._octr = [0] * n  # frame counter,
        self._odue = [None] * n  # and time it is due
        self._rctr = [0] * (n * ATTEMPTS)  # towards the root: counters (low 16 bits)
        self._rn = bytearray(n)  # of the slot's last ATTEMPTS transmissions, oldest first
        self._fctr = [0] * n  # towards the root, frames timed out, failure undecided:
        self._fend = [None] * n  # counter (low 16 bits), frame end (None: free entry)
        self._keys = {}  # identity -> slot, pending messages (passive acknowledgement)
        self._batch = []  # root: (link source, counter) waiting for the batch
        self._batch_due = None
        self._lazy = []  # root: lazy entries (presence frames), for the next batch or beacon
        self._root_fail = None  # end of the frame of the last failed sample towards the root
        self._delay_at = None  # last retry delay drawn: time, frame (next hop, counter), delay
        self._delay_hop = 0
        self._delay_ctr = 0
        self._delay = 0
        self._streak = 0  # frames timed out since the last acknowledgement (retry backoff)
        self._poll = None
        self._next = None
        self.ungrounded = False  # routing: the node is ungrounded (`grounding`)
        self.ungrounded_at = None  # ... since this loss of grounding (None: since boot)

    # --- Parameters --------------------------------------------------------------

    def timeout_ms(self, hop):
        """Return the acknowledgement timeout (ms) towards hop, from the end of the frame."""
        return self.root_timeout_ms if hop == ROOT else self.relay_timeout_ms

    def hold_ms(self):
        """Return the holding duration: 2 presence periods (§12)."""
        return HOLD_PERIODS * self.engine.neighbours.period_ms

    def held(self):
        """Return the number of messages held during repair (§13 queues)."""
        return self._count(_HELD)

    def retry_window_ms(self):
        """Return the bound (excluded) of the delay of a retry after a timeout now (ms).

        `retry_ms`, doubled per frame timed out since the node's last
        acknowledgement, this one included, at most `RETRY_DOUBLINGS` times
        (§12).
        """
        return self.retry_ms << min(self._streak + 1, RETRY_DOUBLINGS)

    def pending(self):
        """Return the number of messages waiting for an acknowledgement."""
        return self._count(_PENDING) + self._count(_LATE)

    def _count(self, state):
        n = 0
        for slot in range(self.queue.entries):
            if self._state[slot] == state and self.queue.holds(slot, self._msg[slot]):
                n += 1
        return n

    # --- Duplicate cache (receiver) ----------------------------------------------

    def duplicate_ms(self):
        """Return the duplicate window (ms): 2 presence periods, 6 at the root (§12)."""
        return self._dup_periods * self.engine.neighbours.period_ms

    def duplicate(self, key, now):
        """Return True if identity key was last recorded within the duplicate window."""
        return self.duplicates.seen(key, now, self.duplicate_ms())

    def remember(self, key, now):
        """Record a received identity (delivered, queued or held), or refresh it.

        Also called for a duplicate dropped at its destination: the window
        then runs from the last copy received (sliding window, §12).
        """
        self.duplicates.add(key, now)

    def holding(self, key, source=None):
        """Return True if this node holds a copy of identity key (queued, waiting or held).

        Custody (§12): a node other than the destination drops a duplicate
        only while it holds it. source: link source of the duplicate; a copy
        waiting for source's acknowledgement does not count, since source has
        taken it (its acknowledgement may still be on its way) and gives it
        back. Own link-local messages are never matched (a received
        link-local identity names its link source, never this node).
        """
        own = self.engine.address
        for slot, msg in self.queue.select(_classed, True):
            if identity(msg, own, BROADCAST) != key:
                continue
            state = self._state[slot]
            if self._msg[slot] is msg and (state == _PENDING or state == _LATE):
                if self._hop[slot] == source:
                    continue
            return True
        return False

    # --- Slots -------------------------------------------------------------------

    def _bind(self, slot, msg):
        if self._msg[slot] is msg:
            return
        self._clear(slot)
        self._msg[slot] = msg

    def _clear(self, slot):
        key = self._key[slot]
        if key is not None and self._keys.get(key) == slot:
            del self._keys[key]
        self._msg[slot] = None
        self._state[slot] = _IDLE
        self._due[slot] = None
        self._key[slot] = None
        self._since[slot] = None
        self._odue[slot] = None
        self._rn[slot] = 0

    def _at(self, time):
        if self._next is None or time < self._next:
            self._next = time

    # --- Sender ------------------------------------------------------------------

    def sent(self, sel, counter, now):
        """A frame goes on air (before its commit): its class 1/2 messages wait."""
        queue = self.queue
        c16 = counter & 0xFFFF
        dest = sel.dest
        due = now + sel.toa_ms + self.timeout_ms(dest)
        for j in range(sel.count):
            m = sel.messages[j]
            slot = sel.slots[j]
            if self._msg[slot] is m:
                self._odue[slot] = None  # forwarded now: acknowledged passively
            if not m.cls or not queue.holds(slot, m):
                continue
            key = identity(m, self.engine.address, dest)
            if key is None:
                continue
            self._bind(slot, m)
            old = self._key[slot]
            if old is not None and self._keys.get(old) == slot:
                del self._keys[old]
            if queue.attempts(slot, m):
                self.counters.retries += 1
            self._state[slot] = _PENDING
            self._hop[slot] = dest
            self._ctr[slot] = c16
            self._sampled[slot] = 0
            self._due[slot] = due
            self._key[slot] = key
            self._keys[key] = slot
            if dest == ROOT:
                self._record(slot, c16)
            self._at(due)

    def _record(self, slot, c16):
        # Towards the root: keep the counter of this transmission, with those
        # of the slot's previous ones (at most ATTEMPTS, oldest dropped).
        ctr = self._rctr
        base = slot * ATTEMPTS
        n = self._rn[slot]
        if n == ATTEMPTS:
            n -= 1
            for i in range(base, base + n):
                ctr[i] = ctr[i + 1]
        ctr[base + n] = c16
        self._rn[slot] = n + 1

    def _sent_to_root(self, slot, c16):
        # True if one of the slot's kept transmissions to the root had counter c16.
        base = slot * ATTEMPTS
        ctr = self._rctr
        for i in range(base, base + self._rn[slot]):
            if ctr[i] == c16:
                return True
        return False

    def overheard(self, header, messages, now):
        """Passive acknowledgement: the next hop forwards a pending message."""
        if not self._keys:
            return
        source = header.source
        for m in messages:
            if not m.cls:
                continue
            slot = self._keys.get(identity(m, source, header.dest))
            if slot is not None and self._hop[slot] == source:
                if source == ROOT:
                    self._late(self._ctr[slot])
                self._acknowledged(slot, True, self._ctr[slot])

    def on_ack(self, origin, msg, header):
        """Port 3 handler: explicit acknowledgements from the link source origin."""
        try:
            entries = decode_acks(msg.payload)
        except ValueError:
            self.counters.malformed_acks += 1
            return
        own = self.engine.address
        queue = self.queue
        for source, _ in entries:
            if source == own:
                # The neighbour answers: its link is reachable (§9), whatever
                # the frames acknowledged.
                self.engine.neighbours.answered(origin, self.engine.now)
                break
        for source, c16 in entries:
            if source != own:
                continue
            if origin == ROOT:
                # A presence frame's sample (`mesh.reports`), then any
                # transmission kept, whatever the message's state (late
                # acknowledgement, §12).
                self.engine.root_entry(c16, self.engine.now)
                self._late(c16)
                rn = self._rn
                for slot in range(queue.entries):
                    if rn[slot] and self._sent_to_root(slot, c16):
                        if queue.holds(slot, self._msg[slot]):
                            self._acknowledged(slot, False, c16)
                continue
            for slot in range(queue.entries):
                if (
                    self._state[slot] == _PENDING
                    and self._ctr[slot] == c16
                    and self._hop[slot] == origin
                ):
                    self._acknowledged(slot, False, c16)

    def _same_frame(self, slot):
        # The other pending slots sent in the frame of slot, not yet sampled.
        hop = self._hop[slot]
        ctr = self._ctr[slot]
        state = self._state
        sampled = self._sampled
        out = []
        for i in range(self.queue.entries):
            if i != slot and state[i] == _PENDING and not sampled[i]:
                if self._hop[i] == hop and self._ctr[i] == ctr:
                    out.append(i)
        return out

    def _acknowledged(self, slot, passive, c16):
        # c16: counter of the frame acknowledged (an earlier one: late, towards
        # the root, its sample given by `_late`).
        msg = self._msg[slot]
        hop = self._hop[slot]
        self._streak = 0  # the channel carries this node's frames again
        c = self.counters
        if passive:
            c.acks_passive += 1
        else:
            c.acks_explicit += 1
        if c16 == self._ctr[slot] and not self._sampled[slot]:
            # One sample per frame (§9): the frame's other messages give none.
            self.engine.neighbours.acked(hop, True, self.engine.now)
            for i in self._same_frame(slot):
                self._sampled[i] = 1
        elif passive:
            # No sample (its frame sampled already): still the next hop's
            # answer (§9 reachability; explicit ones: `on_ack`).
            self.engine.neighbours.answered(hop, self.engine.now)
        self.queue.remove(slot, msg)
        self._clear(slot)

    def _timeout(self, slot, now):
        queue = self.queue
        msg = self._msg[slot]
        hop = self._hop[slot]
        due = self._due[slot]
        self._due[slot] = None
        if self._state[slot] == _DELAY:
            self._state[slot] = _IDLE
            if self._floating(msg):
                self.hold(slot, msg, now)  # ungrounded: no retry
                return
            queue.retry(slot, msg)
            self.engine.access_at(now)
            return
        if self._state[slot] == _LATE:
            self._state[slot] = _IDLE
            if self._floating(msg):
                self.hold(slot, msg, now)  # ungrounded: no drop of the parent
                return
            self._exhausted(slot, msg, hop, now)
            return
        failed = not self._sampled[slot] and not self._same_frame(slot)
        if failed:
            # A failure once the frame's last pending message times out;
            # towards the root, one root timeout later unless acknowledged.
            if hop == ROOT:
                self._defer(self._ctr[slot], due - self.root_timeout_ms, now)
            else:
                self.engine.neighbours.acked(hop, False, now)
        if hop == ROOT:
            self._sampled[slot] = 1  # its sample: deferred, or by the frame's last message
        self._state[slot] = _IDLE
        if self._floating(msg):
            self.hold(slot, msg, now)  # ungrounded: no retry, no drop of the parent
        elif queue.attempts(slot, msg) < ATTEMPTS:
            self._retry(slot, msg, False, now)
        elif hop == ROOT:
            # The last attempt: one more root timeout for its late acknowledgement.
            self._state[slot] = _LATE
            self._due[slot] = due + self.root_timeout_ms
            self._at(self._due[slot])
        else:
            self._exhausted(slot, msg, hop, now)
        if failed:
            # Counted after the frame's retry delay, drawn at its first
            # message (`retry_window_ms` counts the frame timing out).
            self._streak += 1

    def _exhausted(self, slot, msg, hop, now):
        # ATTEMPTS transmissions to hop unacknowledged: next hop after failure.
        queue = self.queue
        if msg.mode == LINK_LOCAL and msg.port == ERROR:
            # A direct error: fresh attempts while its origin is heard, for
            # at most the holding from the first exhaustion (`_since`);
            # then failed (`fail`): a node's is dropped and counted, the
            # root's goes downward (dropped without route).
            if self._since[slot] is None:
                self._since[slot] = now
            if self._near(hop, now) and now < self._since[slot] + self.hold_ms():
                self._retry(slot, msg, True, now)
                return
            self.counters.unreachable += 1
            self.fail(slot, msg, UNREACHABLE, hop, now)
            return
        reroute = self.engine.reroute
        alt = reroute(msg, hop) if reroute is not None else None
        if alt == HOLD:
            self.hold(slot, msg, now)
        elif alt is None:
            self.counters.unreachable += 1
            self.fail(slot, msg, UNREACHABLE, hop, now)
        elif alt == hop:
            # hop kept (routing: the root, or the last candidate, while it is
            # a candidate apart from drops): fresh attempts towards it, after
            # a delay as any retry.
            self._retry(slot, msg, True, now)
        else:
            self.counters.reroutes += 1
            queue.retry(slot, msg, alt)
            self.engine.access_at(now)

    def _retry(self, slot, msg, fresh, now):
        # Queue msg in slot again (fresh: its attempts restart) after a
        # random delay in [0, retry_window_ms()): senders whose frames
        # collided at their common next hop time out together, and would
        # otherwise retry together and collide again; the range doubles
        # while the node's frames keep timing out. One delay per frame
        # timed out (its messages time out in one step): they are retried
        # together. The message keeps waiting (not packed) until then; the
        # timeouts and failure decisions stay anchored on the frame's end.
        queue = self.queue
        queue.retry(slot, msg, None, fresh)
        hop = self._hop[slot]
        ctr = self._ctr[slot]
        if now != self._delay_at or hop != self._delay_hop or ctr != self._delay_ctr:
            self._delay_at = now
            self._delay_hop = hop
            self._delay_ctr = ctr
            self._delay = randbelow(self.engine.random, self.retry_window_ms())
        delay = self._delay
        if not delay:
            self.engine.access_at(now)
            return
        queue.hold(slot, msg)
        self._state[slot] = _DELAY
        self._due[slot] = now + delay
        self._at(self._due[slot])

    def root_failure(self, end):
        """Return True if the failure of a frame to the root ended at end gives a sample.

        One failed sample per batching delay towards the root (one lost
        batch, one loss, §9); also for a presence frame (`mesh.reports`).
        """
        last = self._root_fail
        if last is not None and end - last < self.batch_ms:
            return False
        self._root_fail = end
        return True

    def _defer(self, c16, end, now):
        # The failure of the root frame (c16, ended at end) timed out: decided
        # one root timeout later (`_decide`), cancelled by its late
        # acknowledgement (`_late`). One entry per slot is enough (a slot
        # times out at most once per root timeout); if full, the oldest entry
        # is decided now.
        ends = self._fend
        free = None
        for i in range(len(ends)):
            e = ends[i]
            if e is None:
                free = i
                break
            if free is None or e < ends[free]:
                free = i
        if ends[free] is not None:
            self._decide(free, now)
        self._fctr[free] = c16
        ends[free] = end
        self._at(end + 2 * self.root_timeout_ms)

    def _decide(self, i, now):
        end = self._fend[i]
        self._fend[i] = None
        if self.root_failure(end):
            self.engine.neighbours.acked(ROOT, False, now)

    def _late(self, c16):
        # A root acknowledgement of the frame c16: if that frame timed out,
        # its failure is cancelled and the frame gives a success instead.
        ends = self._fend
        for i in range(len(ends)):
            if ends[i] is not None and self._fctr[i] == c16:
                ends[i] = None
                self._streak = 0
                self.engine.neighbours.acked(ROOT, True, self.engine.now)
                return

    # --- Holding -----------------------------------------------------------------

    def _floating(self, msg):
        # An upward class 1/2 message of an ungrounded node: held (§12).
        return self.ungrounded and _upward(msg)

    def grounding(self, grounded, at, now):
        """Routing: the node is grounded, or ungrounded since at (§9, §12).

        at: the moment grounding was lost (None: ungrounded since boot).
        Losing grounding holds the queued upward class 1/2 messages not
        waiting (the waiting ones at their timeout); grounding again
        queries the route of the held messages (`route_changed`). now: None
        outside a step (no message is touched).
        """
        if grounded:
            if not self.ungrounded:
                return
            self.ungrounded = False
            self.ungrounded_at = None
            if now is not None:
                self.route_changed(now)
            return
        if self.ungrounded and at == self.ungrounded_at:
            return
        self.ungrounded = True
        self.ungrounded_at = at
        if now is None:
            return
        for slot, msg in self.queue.select(_upward_classed):
            self.hold(slot, msg, now)
        self.route_changed(now)  # deadlines counted from at

    def deadline(self, slot):
        """Return the end of the holding of the message held in slot (ms), None if unknown.

        2 presence periods from the loss of grounding for a received upward
        message held while the node is ungrounded since a known moment,
        otherwise from the first time it was held (module docstring).
        """
        at = self.ungrounded_at
        if self.ungrounded and at is not None and self._msg[slot].mode == UPWARD:
            return at + self.hold_ms()
        since = self._since[slot]
        return None if since is None else since + self.hold_ms()

    def hold(self, slot, msg, now):
        """Hold msg (queued in slot) during repair: no next hop for now (MP15).

        now: None outside a step (a submission): the holding starts at the
        next step.
        """
        if self._msg[slot] is msg and self._state[slot] == _HELD:
            return  # already held: its holding goes on
        if not self.queue.hold(slot, msg):
            return
        self._bind(slot, msg)
        key = self._key[slot]
        if key is not None and self._keys.get(key) == slot:
            del self._keys[key]
        self._key[slot] = None
        self._state[slot] = _HELD
        self._due[slot] = None
        self.counters.held += 1
        if now is None:
            self._poll_at(self.engine.now or 0)  # stamped by the next step
            return
        if self._since[slot] is None:
            self._since[slot] = now
        self._poll_at(min(now + self.poll_ms, self.deadline(slot)))

    def _poll_at(self, time):
        if self._poll is None or time < self._poll:
            self._poll = time
        self._at(self._poll)

    def route_changed(self, now):
        """Query the route of the held messages at the next step (routing calls it)."""
        self._poll = now
        self._at(now)

    def _resume_held(self, now):
        engine = self.engine
        self._poll = None
        for slot in range(self.queue.entries):
            if self._state[slot] != _HELD:
                continue
            msg = self._msg[slot]
            if not self.queue.holds(slot, msg):
                self._clear(slot)
                continue
            if self._since[slot] is None:
                self._since[slot] = now
            end = self.deadline(slot)
            if msg.mode == LINK_LOCAL and msg.port == ERROR:
                # A node's error held (its origin not heard at the failure):
                # direct as soon as the origin is heard, re-tested at every
                # poll and once more at the end of its holding.
                origin = decode_error(msg.payload)[2]
                if self._near(origin, now):
                    self._state[slot] = _IDLE
                    self._since[slot] = None  # fresh attempts: from the first exhaustion
                    self.queue.retry(slot, msg, origin, True)
                    self.counters.errors_direct += 1
                    engine.access_at(now)
                elif now >= end:
                    self.counters.hold_expired += 1
                    self.fail(slot, msg, NO_ROUTE, NO_HOP, now)  # dropped and counted
                else:
                    self._poll_at(min(now + self.poll_ms, end))
                continue
            if now >= end:
                self.counters.hold_expired += 1
                self.fail(slot, msg, NO_ROUTE, NO_HOP, now)
                continue
            hop = engine.next_hop(msg) if engine.next_hop is not None else None
            if hop is None:
                self._poll_at(min(now + self.poll_ms, end))
                continue
            self._state[slot] = _IDLE
            self.queue.retry(slot, msg, hop, True)
            engine.access_at(now)

    # --- Failure and errors (port 4) -----------------------------------------------

    def fail(self, slot, msg, reason, hop, now):
        """msg (in slot) failed: tell its origin (MP5).

        An own message fails to the application; a forwarded one makes an
        error (port 4) to its origin (`_send_error`, §12): direct when this
        node hears the origin, else held and tested again while held
        (`_resume_held`), never upward; the root's goes downward, dropped
        without route. A node's error that fails in turn (direct and never
        acknowledged, or held to the end of its holding) is dropped and
        counted, never reported by another error. The error takes the
        entry the message leaves: admitted whatever the node's quota
        (`mesh.txqueue`), it occupies no more room than the message did
        (refused, it would be a silent loss, MP5).
        """
        engine = self.engine
        self.queue.remove(slot, msg)
        self._clear(slot)
        origin, dest, port, seq = identity(msg, engine.address, hop)
        if port == ERROR:
            if msg.mode == LINK_LOCAL and engine.is_root:
                # The root's direct error its origin did not acknowledge:
                # downward instead (the same error, not a new one; dropped
                # without route).
                payload = bytes(msg.payload)
                self._send_error(payload, decode_error(payload)[2], now, True, False)
                return
            # Never an error about an error: a node's error, direct or held,
            # ends here (dropped and counted).
            self.counters.errors_dropped += 1
            return
        if origin == engine.address:
            engine.failed(dest, port, seq, reason)
            return
        payload = encode_error(reason, hop, origin, dest, port, seq)
        self.counters.errors_sent += 1
        self._send_error(payload, origin, now, True)

    def _send_error(self, payload, origin, now, exempt=False, direct=True):
        # To origin itself, link-local, when it is a neighbour heard within
        # the silence limit (direct). Otherwise a node keeps its error: held
        # (link destination `BROADCAST` until it goes direct), re-tested
        # while held (`_resume_held`), dropped at the end of its holding;
        # it never goes upward. The root's goes downward instead (dropped
        # without route); direct False: the root's direct error whose
        # fresh attempts ended. exempt: as `send_own`.
        engine = self.engine
        seq = engine.next_seq()
        near = direct and self._near(origin, now)
        if near or not engine.is_root:
            msg = Message(LINK_LOCAL, 1, ERROR, payload, seq=seq)
            if not accepted(engine.send(msg, origin if near else BROADCAST, exempt=exempt)):
                self.counters.errors_dropped += 1
            elif near:
                self.counters.errors_direct += 1
            else:
                self.hold(self.queue.slot, msg, now)  # its holding from the failure
            return
        msg = Message(DOWNWARD, 1, ERROR, payload, dest=origin, seq=seq)
        if engine.next_hop is None or engine.next_hop(msg) is None:
            # No route to the origin (downward routing, §10, comes later):
            # dropped and counted at once, not held; holding it would end
            # the same way, the root's queue busy meanwhile.
            self.counters.errors_dropped += 1
            return
        self.send_own(msg, now, exempt)

    def _near(self, address, now):
        # address is a neighbour heard within the silence limit (§9).
        if address == self.engine.address:
            return False
        n = self.engine.neighbours.get(address)
        if n is None or n.heard is None:
            return False
        return now - n.heard < silence_ms(self.engine.neighbours.period_ms)

    def send_own(self, msg, now, exempt=False):
        """Queue an own class 1 message towards next_hop(msg), held without route.

        Returns True if queued (or held), False if the queue refused it.
        exempt: beyond the node's quota (`mesh.txqueue`; an error taking
        the entry of the message it reports).
        """
        engine = self.engine
        hop = engine.next_hop(msg) if engine.next_hop is not None else None
        outcome = engine.send(msg, BROADCAST if hop is None else hop, exempt=exempt)
        if not accepted(outcome):
            self.counters.errors_dropped += 1
            return False
        if hop is None:
            self.hold(self.queue.slot, msg, now)
        return True

    def on_error(self, origin, msg, header):
        """Port 4 handler: an error about a message (§12).

        An error about an own message is reported to the application. The
        root forwards an error about another origin's message to that
        origin (`_send_error`): no node running this code sends it one (a
        node's errors stay local, `fail`); the path of the errors of
        downward and P2P messages is designed with downward routing (§10).
        Any other node only counts it (``errors_misrouted``).
        """
        try:
            reason, hop, failed_origin, dest, port, seq = decode_error(msg.payload)
        except ValueError:
            self.counters.errors_malformed += 1
            return
        engine = self.engine
        if failed_origin == engine.address:
            self.counters.errors_received += 1
            engine.failed(dest, port, seq, reason)
        elif engine.is_root:
            # The root forwards it to the failed message's origin (§12).
            self.counters.errors_forwarded += 1
            self._send_error(bytes(msg.payload), failed_origin, engine.now)
        else:
            self.counters.errors_misrouted += 1

    # --- Receiver --------------------------------------------------------------------

    def acknowledge(self, source, counter, now, lazy=False, reply=False):
        """Acknowledge the frame (source, counter) explicitly: batched at the root.

        Cancels the acknowledgements owed for that frame (the entry covers
        every class 1/2 message of the frame, §12). lazy (root only: a
        presence frame of a root child, §9): the entry starts no batching
        delay; it goes with the next acknowledgement frame or beacon
        (`flush_acks`). reply (root only: a relaying root child's presence
        probe or retransmission, §8 reply window): the entry goes at once,
        with the batch and lazy entries waiting up to `ACK_BATCH`, in the
        engine's next frame (`LinkEngine.send` reply).
        """
        self.cancel_owed(source, counter)
        c16 = counter & 0xFFFF
        if not self.engine.is_root:
            self._send_acks(((source, c16),))
            return
        entry = (source, c16)
        if reply:
            self._reply(entry)
            return
        if entry in self._batch or entry in self._lazy:
            return
        if lazy:
            self._lazy.append(entry)
            if len(self._lazy) >= LAZY_BATCH:
                self.flush_acks()
            return
        self._batch.append(entry)
        if len(self._batch) >= ACK_BATCH:
            self._flush()
        elif self._batch_due is None:
            self._batch_due = now + self.batch_ms
            self._at(self._batch_due)

    def _reply(self, entry):
        # The entry, then the batch and lazy entries waiting, in one message.
        entries = [entry]
        for pool in (self._batch, self._lazy):
            while pool and len(entries) < ACK_BATCH:
                e = pool.pop(0)
                if e != entry:
                    entries.append(e)
        if not self._batch:
            self._batch_due = None
        self.counters.replies += 1
        self._send_acks(entries, reply=True)

    def flush_acks(self):
        """Root: send the lazy entries now, to every neighbour (the beacon's frame).

        Routing calls it just before it queues the root beacon, so that the
        lazy entries (presence, §9) go in the beacon's frame (one link
        destination, `BROADCAST`); the batch keeps its own timing.
        """
        lazy = self._lazy
        self._lazy = []
        self._send_all(lazy, True)

    def _flush(self):
        # The batch, with the lazy entries waiting (no frame of their own).
        batch = self._batch
        lazy = self._lazy
        self._batch = []
        self._lazy = []
        self._batch_due = None
        self._send_all(batch, bool(lazy))  # with lazy entries: one destination, one frame
        self._send_all(lazy, True)

    def _send_all(self, entries, broadcast):
        # Messages of at most ACK_BATCH entries; several go to every neighbour.
        if len(entries) > ACK_BATCH:
            broadcast = True
        for i in range(0, len(entries), ACK_BATCH):
            self._send_acks(entries[i : i + ACK_BATCH], broadcast)

    def _send_acks(self, entries, broadcast=False, reply=False):
        # One link source: sent to it; several (root batch), or with the
        # root beacon, or one message of several: to every neighbour.
        # reply: the root's immediate reply (`LinkEngine.send`).
        dest = BROADCAST if broadcast else entries[0][0]
        for source, _ in entries:
            if source != dest:
                dest = BROADCAST
                break
        msg = Message(LINK_LOCAL, 0, ACK, encode_acks(entries))
        if accepted(self.engine.send(msg, dest, reply=reply)):
            self.counters.ack_entries += len(entries)
        else:
            self.counters.acks_dropped += len(entries)

    def owe(self, slot, msg, source, counter, now):
        """A forwarded class 1/2 message queued in slot, received in frame (source, counter).

        Acknowledged explicitly unless it goes on air within half a timeout.
        """
        self._bind(slot, msg)
        self._osrc[slot] = source
        self._octr[slot] = counter & 0xFFFF
        due = now + self.timeout_ms(self.engine.address) // 2
        self._odue[slot] = due
        self._at(due)

    def cancel_owed(self, source, counter):
        """Forget the acknowledgements owed for the frame (source, counter)."""
        c16 = counter & 0xFFFF
        for slot in range(self.queue.entries):
            if self._odue[slot] is not None and self._osrc[slot] == source:
                if self._octr[slot] == c16:
                    self._odue[slot] = None

    # --- Timers ------------------------------------------------------------------------

    def tick(self, now):
        """Run what is due: timeouts, owed acknowledgements, batch, holding."""
        if self._next is None or now < self._next:
            return
        self._next = None
        if self._batch_due is not None:
            if now >= self._batch_due:
                self._flush()
            else:
                self._at(self._batch_due)
        # Failures towards the root first: decided before a drop of the root,
        # the earliest frame first (the batching delay rule compares frame
        # ends; a lower entry may hold a later frame, once freed by `_late`).
        ends = self._fend
        wait = 2 * self.root_timeout_ms
        while True:
            first = None
            for i in range(len(ends)):
                end = ends[i]
                if end is not None and now >= end + wait:
                    if first is None or end < ends[first]:
                        first = i
            if first is None:
                break
            self._decide(first, now)
        for end in ends:
            if end is not None:
                self._at(end + wait)
        queue = self.queue
        for slot in range(queue.entries):
            msg = self._msg[slot]
            if msg is None:
                continue
            if not queue.holds(slot, msg):
                self._clear(slot)
                continue
            due = self._odue[slot]
            if due is not None:
                if now >= due:
                    self.counters.acks_late += 1
                    self.acknowledge(self._osrc[slot], self._octr[slot], now)
                else:
                    self._at(due)
            due = self._due[slot]
            if due is not None:
                if now >= due:
                    self._timeout(slot, now)
                else:
                    self._at(due)
        if self._poll is not None:
            if now >= self._poll:
                self._resume_held(now)
            else:
                self._at(self._poll)

    def timer(self):
        """Return the time of the next class 1 timer, or None."""
        return self._next
