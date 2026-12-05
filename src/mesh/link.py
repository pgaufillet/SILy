"""Link engine (MESH_DESIGN §1 link layer; §6, §7, §8, §12, §13, §14).

A `mesh.core.Core`: the same object runs on the board (asyncio runner and
SX1262 adapter) and in the host simulator (`sim.node`). It owns the frame
security (`mesh.security`), the duty-cycle window (`mesh.dutycycle`) and the
transmit queue (`mesh.txqueue`) of one board.

**Submission** (applications, MP5): `submit` checks a message and queues it,
returning at once its sequence number (>= 0; 0 for a message without one) or
a negative refusal reason (`BAD_PORT`...). Mesh components queue their own
messages with `send` (mesh ports, explicit next hop). Applications register
one handler per port with `bind` (ports 16–255; ports 0–15 belong to the
mesh, `bind_mesh`), and a failure callback with `on_failure` (explicit
failures after submission, MP5: local reasons, negative, or the network's,
positive, `mesh.reliable` reasons 1–6).

**Class 1** (§12): `mesh.reliable.Reliable` (``reliable``) keeps class 1/2
messages until acknowledged (passive or explicit, port 3), retries them, holds
them without route and turns failures into errors (port 4) or failure
callbacks; it is plugged into the extension points below, the forwarding
path and the receive path (duplicate cache, explicit acknowledgements). A
class 1 submission without next hop is held, not refused.

**Transmit path** (§6, §7, §8): when the queue holds messages and the radio
is free, the engine drops the priority-2/3 reports (class 0) that the
duty-cycle allowance refuses, packs the next frame (`TxQueue.pack`: priority,
round robin by origin, aggregation per next hop, within the frame limit and
the allowances) and senses the channel. Idle: it builds the header, seals the
frame (`Security.seal`, new frame counter), charges its time on air (TX
start), commits the selection and transmits; ``TX_DONE`` charges the excess
of the measured duration. A charge that leaves use above 80 % of the budget
sets ``duty_high`` (presence flag bit 2, §11; the reporter clears it).
Busy: random backoff of [1, CW] slots (slot = time on air of a presence
frame at the SF; CW 4, doubling up to 32; one slot, for a while, when the
root's reply is pending, below), then packs and senses again.
After `MAX_ATTEMPTS` busy senses the engine gives up: the priority-2/3
reports of the frame are dropped; the other messages (class 1/2,
priority-1 datagrams) stay queued and a new procedure starts after one more
backoff of [1, 32] slots. Messages the allowance refuses otherwise stay
queued; the engine wakes up when the window next releases airtime.

**Reply window** (§8, §12): a frame to the root that the root answers (a
class 1/2 message, or a node's own presence: the presence probe, §9) is
followed by a window of ``reply_ms`` (time on air of an acknowledgement
frame of `ACK_BATCH` entries + `REPLY_SLOTS` slots) kept clear for the
root's reply. The sender does not access the medium before the window
ends; nor does a node that overhears such a frame from its preferred
parent (``preferred``, routing; counted in ``reply_waits``), which then
draws a backoff of [0, CW] slots, so that the nodes deferring together do
not start together. Children of a relay that do not hear the root (hidden
root) would otherwise send while the root answers, and the root's frames
would collide at the relay. A frame to one neighbour (not `BROADCAST`)
carrying a link-local class 1/2 message (a direct error, `mesh.reliable`)
is followed by the same window at its sender only: the addressee
acknowledges it at once, and the sender's next frame would start with that
acknowledgement, the acknowledgement lost to the sender (half-duplex), the
frame lost at its own destination when that one hears the first
addressee. The other frames to a parent other than the root keep no window
(passive acknowledgement). The root answers at once a relaying root
child (one that forwarded an upward message for another node within the
silence limit, ``Neighbour.relayed``) for its presence probe and for its
retransmissions (a class 1/2 message already in the duplicate cache): the
reply (`Reliable.acknowledge`) is packed first, in frames of at most
`REPLY_FRAME` bytes (or the profile's frame limit, if lower) until the one
carrying it goes on air (a frame sensed before the reply was queued goes
first). A backoff in progress when the reply is queued ends at once, a
one-shot skip, and the access procedure starts over (attempts and contention
window). A busy sense while the reply is pending is followed by one slot,
neither counted towards `MAX_ATTEMPTS` nor widening the window, up to the
time on air of a maximum frame of the profile and one slot after the reply's
first busy sense: the frame heard then has ended. Past that, the ordinary
procedure applies (window from CW 4, `MAX_ATTEMPTS` busy senses, then the
give-up), so that a channel busy for good still ends in a give-up. The root
never senses again in the step that found the channel busy: on the board the
answer to a sense is posted during the step that asked, and the runner steps
it before yielding (`mesh.runner`), so it would spin for as long as the
channel reads busy. The root's other acknowledgements are batched as before.

**Receive path** (§14 reception order): steps 1–3 by `Security.receive`
(length and version, authentication, replay; failures counted, per sender
for authentication and replay; a replay goes to the counter-behind notice,
below). Step 4: duplicate address (link source equal to the own address:
counted, flag set, ``own_heard`` when this board did not send its counter,
frame dropped), `heard` (records the frame in the neighbour table
``neighbours``, `mesh.neighbours`: link estimation, §9; every frame counts,
overheard ones included), message
decoding (a malformed body drops the whole frame), `decoded` (every
decoded frame, overheard ones included: routing reads the root sequence,
§9), then the link destination: own address or `BROADCAST` processes the
messages, any other one goes to `overheard` (passive acknowledgements). Each message is
delivered to its port's handler when this node is its destination, otherwise
passed to `forward` (next hop from the injected ``next_hop`` function, after
a random delay of at most one slot, §7). A class 1/2 message already in the
duplicate cache is not delivered again; a node other than its destination
drops it only while it holds a copy (custody, `Reliable.holding`), and
otherwise takes it again (forwarded or held, counted ``retaken``: a loop, or
a retransmission after a lost acknowledgement, which the destination then
filters). Either way the frame gets an explicit acknowledgement, as when it
carries a class 1/2 message delivered here or held (`mesh.reliable`). The
root also acknowledges a frame carrying a node's own presence (mode 6) that
needs no other acknowledgement, with a lazy entry (its next acknowledgement
frame or beacon, `Reliable.acknowledge`): the presence probe of the root
child's link (§9).

**Counter-behind notice** (§14, port 11). A board that takes an address
another board used, with a lower frame counter, is rejected as a replay by
every neighbour that heard the previous holder. A receiver rejecting a
frame of another address as a replay sends its link source a notice:
class 0, link-local, link destination the source, priority 1, normal
admission; payload X, the receiver's baseline for the source
(`ReplayTable.highest`), then E, the echo: the lowest counter rejected from
the source since the last notice to it went on air (3 B each,
little-endian; a longer payload is reserved, its first 6 B are read). Per
source a backoff (`NOTIFIED` sources, least recently used evicted): the
first rejection notifies at once, the next notices wait one presence
period, doubling up to `GAP_MAX` periods; the gap goes back to one period
only after `QUIET` presence periods without a rejection from the source (a
new episode). An accepted frame of the source drops a notice still queued
to it and restarts the echo, but keeps the backoff: a live twin (two
boards at one address), whose leading board's frames are accepted, gets
one notice per `GAP_MAX` periods. At most `NOTICES_PER_PERIOD` notice per
presence period in all: an outsider replaying recorded frames of many
sources gains no more airtime. No notice to the own address (a twin's
frames come back as replays).

A board receiving a notice addressed to it, in an accepted frame or in one
rejected as a replay (a notice only raises a counter; two boards behind at
each other would otherwise reject each other's notices for ever; nothing
else of a rejected frame is used), raises its next counter to X + `MARGIN`
+ 1 (`FrameCounter.raise_to`: recorded before use) if its next counter is
not above X, it sent E since boot (a recorded notice replayed to a later
board at the address is ignored), the target is within
`mesh.counter.CEILING`, it did not hear its own address within the silence
limit (``own_heard``: a frame of its address accepted with a counter it did
not send since boot, another board alive there) and it jumped fewer than
`JUMPS` times since boot. A jump is reported to the `on_jump` callback;
counters ``notices_*`` and ``jumps``.

**Extension points** (minimal defaults, overridden or replaced by the later
steps): `heard` (neighbour table), `decoded` (every decoded frame, before
its messages: the root sequence, §9), `overheard` (passive acknowledgements),
`sent` (class 1 bookkeeping, frame counter of the frame), `preferred` (the
preferred parent, routing: the reply window), `root_entry` (a
root acknowledgement entry for this node: the reporter's presence sample,
§9), `tick` and `timer`
(protocol timers): an override calls the base method (class 1 lives there);
`give_up` (busy channel), `expand` (first-hop compression undone on every
message addressed to this node: origin, and port fields such as the
presence report's parent), `repeated` (a class 1/2 message found in the
duplicate cache and dropped: routing tells a loop from a retransmission), `forward`
(routing: data-path validation, replace by newer, source routes; returns
`QUEUED`, `HELD`, `DELIVERED` or `NOT_TAKEN`, on which class 1 acknowledges
or not), ``next_hop`` and ``reroute`` (routing: next hop, next hop after
failure, `mesh.reliable`), ``rank``, ``dodag_version`` and ``floating``
(header fields set by routing).

**Runner contract**: a submission made outside `step` (application task)
takes effect at the next step; the runner steps the core (``step(now,
None)``) after such a call (host: `sim.node.Node.wake`).

Bounded memory: buffers, counters and tables are allocated at construction
(per-address counters: `SENDERS` entries; notice backoff: `NOTIFIED`
entries); queued messages are bounded by the transmit queue.
"""

from mesh import frame
from mesh.airtime import time_on_air_ms
from mesh.core import Core
from mesh.counter import CEILING, FrameCounter
from mesh.dutycycle import DutyCycle
from mesh.dutycycle import retained_size as dutycycle_size
from mesh.frame import (
    BROADCAST,
    DOWNWARD,
    FIRST_HOP,
    LINK_LOCAL,
    MAX_FRAME,
    NODE_BROADCAST,
    P2P,
    ROOT,
    ROOT_BROADCAST,
    UPWARD,
    FormatError,
    Header,
    Message,
)
from mesh.neighbours import NeighbourTable, silence_ms
from mesh.platform import randbelow, retained_layout
from mesh.ports import (
    ACK,
    APP_HIGH,
    COUNTER_NOTICE,
    ERROR,
    PRESENCE,
    PRIORITY_LOW,
    PRIORITY_PERIODIC,
)
from mesh.ports import priority as port_priority
from mesh.radio import CHANNEL, RX, RX_ERROR, SENSE_ACTION, TX, TX_DONE
from mesh.reliable import ACK_BATCH, ACK_ENTRY, Reliable, identity
from mesh.replay import ReplayTable
from mesh.replay import retained_size as replay_size
from mesh.security import AUTHENTICATION, REPLAY, KeyRing, Security
from mesh.txqueue import EVICTED, OVER_QUOTA, REFUSED, SIZE, TxQueue, accepted

# Medium access (§8).
CW_MIN = 4
CW_MAX = 32
MAX_ATTEMPTS = 6  # carrier senses of one access procedure
# Bytes of a first-hop presence frame before the root sequence (§11 sizes):
# the backoff slot, kept so that the slot-based timers do not move (§8).
PRESENCE_FRAME = 17
DUTY_HIGH_PERCENT = 80  # duty-cycle use flagged above (§11 presence flag bit 2)
# Reply window (§8): an acknowledgement frame of ACK_BATCH entries (one
# message), the bound of the root's immediate reply, and the slots beyond
# its time on air (the root's turnaround 1, margin 1).
REPLY_FRAME = frame.OVERHEAD + 2 + ACK_BATCH * ACK_ENTRY
REPLY_SLOTS = 2

MAX_PAYLOAD = 200  # announced maximum application payload (MP6)
SENDERS = 32  # entries of the per-address counters

# Counter-behind notice (§14, port 11; module docstring).
MARGIN = 65536  # a jump goes to the notifier's baseline + MARGIN + 1
JUMPS = 3  # jumps per boot
NOTIFIED = 8  # sources in the notifier's backoff table
GAP_MAX = 8  # backoff between notices to one source: 1, 2, 4, then 8 presence periods
QUIET = 8  # presence periods without a rejection from a source: its gap back to 1 (>= GAP_MAX)
NOTICES_PER_PERIOD = 1  # notices of a board per presence period, all sources together
NOTICE_SIZE = 6  # payload read: baseline X, then echo E (3 B each, little-endian)
# Backoff table entry fields (a list per source).
_SOURCE = 0
_ALLOWED = 1  # no new notice to the source before this time (ms)
_GAP = 2  # next backoff, in presence periods
_LOW = 3  # lowest counter rejected from the source since its last notice went on air
# (or since its last accepted frame), None if none
_MSG = 4  # the notice queued to the source (its Message), None if none
_SLOT = 5  # its queue entry
_SEEN = 6  # time of the last rejection from the source (ms)

# Submission refusals (negative) and local failure reasons (MP5). Failures
# reported by the network (port 4, §11) will use its positive reasons.
BAD_PORT = -1  # mesh port (0-15) or out of range
BAD_CLASS = -2  # class other than 0, 1, 2
BAD_DEST = -3  # own address or out of range
TOO_LONG = -4  # payload above MAX_PAYLOAD or above the frame limit
BROADCAST_CLASS = -5  # class 1 or 2 requested for a broadcast
NO_ROUTE = -6  # class 0 without next hop (class 1/2 messages are held, §12)
QUEUE_FULL = -7  # transmit queue full
ORIGIN_QUOTA = -8  # own traffic over its quota (§7)
EXHAUSTED = -9  # frame counter exhausted: the board no longer transmits
UNSUPPORTED = -10  # class 2: its sender (window, sequences) is not there yet

# Per-address counter fields (`SenderCounters`).
AUTH = 0  # authentication failures (wrong key, foreign network, forgery)
REPLAYS = 1  # replays rejected
QUOTA = 2  # forwarded messages of this origin refused by the queue
KNOWN = 3  # 1 if the address had authenticated before an authentication failure

# Outcomes of `forward` (and of the dispatch of a received message).
NOT_TAKEN = 0  # dropped or refused: not acknowledged
QUEUED = 1  # queued towards its next hop
HELD = 2  # queued without next hop: held during repair (§12)
DELIVERED = 3  # this node is its destination

# Transmit states.
IDLE = 0
SENSING = 1
BACKOFF = 2
TRANSMITTING = 3


class Counters:
    """Link counters since boot (§13 local observability).

    Per port (lists of 256): messages sent (``tx_messages``) and received in
    frames addressed to this node (``rx_messages``). The other attributes
    are totals, named after their cause.
    """

    def __init__(self):
        self.tx_frames = 0
        self.tx_messages = [0] * 256
        self.rx_frames = 0  # accepted by reception steps 1-3
        self.rx_messages = [0] * 256
        self.rx_crc = 0  # RX_ERROR from the radio
        self.rx_length = 0
        self.rx_version = 0
        self.rx_auth = 0
        self.rx_replay = 0
        self.rx_malformed = 0
        self.rx_overheard = 0  # frames for another link destination
        self.rx_no_handler = 0  # messages for an unbound port
        self.duplicate_address = 0
        self.delivered = 0
        self.forwarded = 0
        self.no_route = 0
        self.refused_full = 0  # queue refusals: queue full
        self.refused_quota = 0  # queue refusals: origin over its quota
        self.evicted = 0  # forwarded class 0 messages evicted from the queue
        self.duty_dropped = 0  # reports dropped: duty-cycle allowance
        self.duty_waits = 0  # waits for the duty-cycle window to release airtime
        self.senses = 0
        self.busy = 0
        self.backoffs = 0
        self.reply_waits = 0  # reply windows of the preferred parent's frames to the root
        self.give_ups = 0
        self.access_dropped = 0  # reports dropped after MAX_ATTEMPTS busy senses
        self.unexpected = 0  # radio events not matching the transmit state
        # Class 1 (§12, `mesh.reliable`).
        self.retries = 0  # transmissions after the first to one next hop
        self.reroutes = 0  # attempts exhausted: switched to another next hop
        self.unreachable = 0  # attempts exhausted, no alternative: failed (reason 1)
        self.held = 0  # messages put on hold (no next hop)
        self.hold_expired = 0  # held messages failed after the holding (reason 3)
        self.acks_passive = 0  # messages acknowledged by overhearing the next hop
        self.acks_explicit = 0  # messages acknowledged by a port 3 entry
        self.ack_entries = 0  # port 3 entries sent
        self.acks_late = 0  # entries sent for a forward not on air within half a timeout
        self.acks_dropped = 0  # port 3 entries refused by the queue
        self.replies = 0  # root: acknowledgements answered at once (reply window)
        self.ack_withheld = 0  # frames not acknowledged: a class 1/2 message refused
        self.malformed_acks = 0
        self.duplicates = 0  # class 1/2 messages received again: acknowledged, dropped
        self.retaken = 0  # duplicates no longer held here: taken again, acknowledged (custody)
        self.errors_sent = 0  # port 4 errors about forwarded messages
        self.errors_received = 0  # errors about own messages (failure callback)
        self.errors_forwarded = 0  # root: errors forwarded to the origin
        # Errors sent to their origin, a neighbour heard (link-local): at
        # once, or once the origin of a held one is heard.
        self.errors_direct = 0
        # Errors failed (never an error about an error: a direct one never
        # acknowledged, a held one at the end of its holding), refused, or
        # at the root without route to their origin (dropped at once, not
        # held).
        self.errors_dropped = 0
        self.errors_misrouted = 0
        self.errors_malformed = 0
        # Counter-behind notice (§14, port 11).
        self.notices_sent = 0  # queued to the source of a frame rejected as a replay
        self.notices_capped = 0  # not queued: NOTICES_PER_PERIOD reached
        self.notices_received = 0  # addressed to this board, in accepted or replayed frames
        self.jumps = 0  # frame counter raised on a notice
        # Notices received and not acted upon, by reason: the next counter
        # already above the notifier's baseline; the echoed counter not sent
        # by this board since boot; the jump above the counter's ceiling;
        # another board heard at the own address within the silence limit;
        # JUMPS jumps done since boot; a payload shorter than NOTICE_SIZE, or
        # a port 11 message other than a link-local one in a frame to this
        # board.
        self.notices_ahead = 0
        self.notices_echo = 0
        self.notices_ceiling = 0
        self.notices_twin = 0
        self.notices_quota = 0
        self.notices_malformed = 0


class SenderCounters:
    """Counters per link source or origin (§13, MP22), bounded.

    Fields `AUTH`, `REPLAYS`, `QUOTA`, `KNOWN`. At most capacity addresses;
    a new one evicts the least recently updated (``evictions``).
    """

    def __init__(self, capacity=SENDERS):
        self.capacity = capacity
        self.evictions = 0
        self._rows = {}
        self._order = []  # least recently updated first

    def __len__(self):
        return len(self._order)

    def add(self, address, field):
        """Count one event of field for address; return its row (a list)."""
        row = self._rows.get(address)
        if row is None:
            if len(self._order) >= self.capacity:
                del self._rows[self._order.pop(0)]
                self.evictions += 1
            row = [0, 0, 0, 0]
            self._rows[address] = row
        else:
            self._order.remove(address)
        self._order.append(address)
        row[field] += 1
        return row

    def get(self, address, field):
        """Return the count of field for address (0 if unknown)."""
        row = self._rows.get(address)
        return row[field] if row is not None else 0

    def addresses(self):
        """Return the addresses held, least recently updated first."""
        return list(self._order)


def _awaits_reply(messages):
    # A frame to the root that the root answers: a class 1/2 message, or a
    # node's own presence (the presence probe, §9).
    for m in messages:
        if m.cls or (m.mode == FIRST_HOP and m.port == PRESENCE):
            return True
    return False


def _answered_at_once(messages):
    # A frame to one neighbour that it acknowledges at once: a link-local
    # class 1/2 message (a direct error, §12), acknowledged explicitly.
    for m in messages:
        if m.cls and m.mode == LINK_LOCAL:
            return True
    return False


def _is_report(msg, priority, local):
    # Given up on a busy channel or refused by the allowance (§6, §8).
    return msg.cls == 0 and priority >= PRIORITY_PERIODIC


def destination(msg):
    """Return the final destination of a message (ROOT upward, BROADCAST...)."""
    mode = msg.mode
    if mode == FIRST_HOP or mode == UPWARD:
        return ROOT
    if mode == DOWNWARD or mode == P2P:
        return msg.dest
    return BROADCAST


class LinkEngine(Core):
    """Link layer of one board.

    address: own 16-bit address (`ROOT` for the root); security: its
    `Security`; dutycycle: its `DutyCycle`; queue: its `TxQueue`; random: a
    `mesh.platform.Random` (backoff, first sequence number); sf, profile:
    spreading factor and regional profile (time on air, frame limit);
    next_hop: function(msg) -> next hop address or None (routing; static in
    tests; None holds a class 1/2 message); reroute: function(msg, hop) ->
    next hop after hop failed `mesh.reliable.ATTEMPTS` times, `HOLD` or None
    (no alternative; None as a function: no alternative ever); slot_ms:
    backoff slot, the time on air of a presence frame by default.
    ``neighbours``: its `mesh.neighbours.NeighbourTable` (presence period of
    the SF by default; routing sets it). ``reliable``: its class 1 state.
    ``reply_ms``: the reply window (§8).
    Use `open_link` to build one from the platform.
    """

    def __init__(
        self,
        address,
        security,
        dutycycle,
        queue,
        random,
        sf,
        profile,
        next_hop=None,
        slot_ms=None,
        reroute=None,
    ):
        super().__init__()
        if type(address) is not int or address < 0 or address >= BROADCAST:
            raise ValueError("bad address")
        self.address = address
        self.is_root = address == ROOT
        self.security = security
        self.dutycycle = dutycycle
        self.queue = queue
        self.random = random
        self.sf = sf
        self._bw = profile.bandwidth_hz
        self._cr = profile.coding_rate
        self.limit = frame.frame_limit(sf, profile)
        self._toa = self.toa_ms  # bound once: pack calls it per message
        self.slot_ms = slot_ms if slot_ms else self.toa_ms(PRESENCE_FRAME)
        self.next_hop = next_hop
        self.reroute = reroute
        self.rank = frame.RANK_ROOT if self.is_root else frame.RANK_INFINITE
        self.dodag_version = 0
        self.floating = False  # header bit 0: the node is ungrounded (set by routing, §9)
        self.neighbours = NeighbourTable(sf)
        self.counters = Counters()
        self.senders = SenderCounters()
        self.address_conflict = False  # presence flag bit 5; the reporter clears it
        self.duty_high = False  # presence flag bit 2 (`_charged`); the reporter clears it
        self._failure = None
        self._handlers = [None] * 256
        self._seq = randbelow(random, 0x10000)
        self._txbuf = bytearray(MAX_FRAME)
        self._rxbuf = bytearray(MAX_FRAME)
        self._txh = Header(0, address, 0, 0)
        self._rxh = Header(0, 0, 0, 0)
        self._state = IDLE
        self._wake = None
        self._dirty = False
        self._attempts = 0
        self._cw = CW_MIN
        self._sel = None
        self.reply_ms = self.toa_ms(REPLY_FRAME) + REPLY_SLOTS * self.slot_ms
        self._reply_limit = min(REPLY_FRAME, self.limit)  # the reply's frame, within the profile's
        # Root: the one-slot waits of a pending reply end at most a maximum
        # frame and one slot after its first busy sense (§8).
        self._reply_phase_ms = self.toa_ms(self.limit) + self.slot_ms
        self._reply_end = None  # no medium access before (a reply window, §8)
        self._reply = None  # root: the immediate reply pending (its Message), sent first (`send`)
        self._reply_until = None  # end of its one-slot waits, from its first busy sense
        # Counter-behind notice (§14): backoff table of the notifier (entries
        # `_SOURCE`..., least recently used first), times of its last notices
        # (at most NOTICES_PER_PERIOD), jump callback.
        self._notified = []
        self._notice_times = []
        self._jump = None
        # Last frame of the own address accepted with a counter this board
        # did not send since boot: another board at this address (no jump
        # within the silence limit; the application may alert on it).
        self.own_heard = None
        self._handlers[COUNTER_NOTICE] = self._on_notice
        self._reliable()

    def _reliable(self):
        self.reliable = Reliable(self)
        self._handlers[ACK] = self.reliable.on_ack
        self._handlers[ERROR] = self.reliable.on_error

    def set_queue(self, queue):
        """Replace the transmit queue (tests: another size); class 1 state restarts."""
        self.queue = queue
        self._reply = None  # a message of the old queue
        for e in self._notified:
            e[_MSG] = None  # notices of the old queue
        self._reliable()

    def toa_ms(self, length):
        """Return the time on air (ms) of a frame of length bytes."""
        return time_on_air_ms(length, self.sf, self._bw, self._cr)

    # --- Application and mesh API --------------------------------------------

    def bind(self, port, handler):
        """Register handler(origin, msg, header) for application port 16–255.

        None unbinds. msg is the decoded `mesh.frame.Message` (payload: a
        memoryview valid during the call only), header the frame's
        `mesh.frame.Header`; origin is the address of the message's origin.
        Ports 0–15 belong to the mesh: ValueError.
        """
        if type(port) is not int or port < APP_HIGH or port > 255:
            raise ValueError("not an application port")
        self._handlers[port] = handler

    def bind_mesh(self, port, handler):
        """Register the handler of a mesh port (1–11); reserved ports raise."""
        if type(port) is not int or port >= APP_HIGH:
            raise ValueError("not a mesh port")
        port_priority(port)  # ValueError for reserved ports
        self._handlers[port] = handler

    def on_failure(self, callback):
        """Register callback(dest, port, seq, reason) for failures after submission."""
        self._failure = callback

    def on_jump(self, callback):
        """Register callback(old, new, notifier, x, echo) for frame counter jumps.

        Called inside the step, once the new counter is recorded: old and
        new next counters, the notifier's address, its baseline x and the
        echoed counter of the notice (module docstring). None unregisters.
        """
        self._jump = callback

    def fail(self, msg, reason):
        """Report the failure of an own message to the application (MP5)."""
        self.failed(destination(msg), msg.port, msg.seq, reason)

    def failed(self, dest, port, seq, reason):
        """Report the failure of the own message (dest, port, seq) to the application."""
        if self._failure is not None:
            self._failure(dest, port, seq, reason)

    def next_seq(self):
        """Return the next sequence number of the node-wide counter and advance it."""
        seq = self._seq
        self._seq = (seq + 1) & 0xFFFF
        return seq

    def submit(self, port, cls, dest, payload, replace=False):
        """Queue an application message; return its sequence or a refusal.

        port: 16–255 (priority from the port, §6); cls: service class; dest:
        a node, `ROOT` (upward) or `BROADCAST` (every node, class 0 only);
        payload: bytes-like, copied; replace: class 0 replace by newer for this
        port (§12). Returns the message's sequence number (>= 0; 0 when the
        message carries none) once queued, otherwise a negative reason
        (`BAD_PORT`, `BAD_CLASS`, `UNSUPPORTED`, `BAD_DEST`, `BROADCAST_CLASS`,
        `TOO_LONG`, `EXHAUSTED`, `NO_ROUTE`, `QUEUE_FULL`, `ORIGIN_QUOTA`). A
        class 1 message without next hop is queued and held (§12): it is
        sent when a route appears, or fails later (`on_failure`, reason 3).
        """
        if type(port) is not int or port < APP_HIGH or port > 255:
            return BAD_PORT
        if cls == 2:
            return UNSUPPORTED
        if cls != 0 and cls != 1:
            return BAD_CLASS
        if type(dest) is not int or dest < 0 or dest > BROADCAST or dest == self.address:
            return BAD_DEST
        if dest == BROADCAST and cls:
            return BROADCAST_CLASS
        if len(payload) > MAX_PAYLOAD:
            return TOO_LONG
        if self.security.counter.exhausted:
            return EXHAUSTED
        payload = bytes(payload)
        seq = self._seq
        if dest == BROADCAST:
            if self.is_root:
                msg = Message(ROOT_BROADCAST, 0, port, payload, seq=seq)
            else:
                msg = Message(NODE_BROADCAST, 0, port, payload, origin=self.address, seq=seq)
        else:
            if cls == 0:
                seq = None
            if dest == ROOT:
                msg = Message(FIRST_HOP, cls, port, payload, seq=seq)
            elif self.is_root:
                msg = Message(DOWNWARD, cls, port, payload, dest=dest, seq=seq)
            else:
                msg = Message(P2P, cls, port, payload, self.address, dest, seq)
        if frame.frame_size([msg]) > self.limit:
            return TOO_LONG
        if dest == BROADCAST:
            hop = BROADCAST
        else:
            hop = self.next_hop(msg) if self.next_hop is not None else None
            if hop is None and not cls:
                return NO_ROUTE
        outcome = self.send(msg, BROADCAST if hop is None else hop, replace=replace)
        if outcome == REFUSED:
            return ORIGIN_QUOTA if self.queue.reason == OVER_QUOTA else QUEUE_FULL
        if hop is None:
            self.reliable.hold(self.queue.slot, msg, None)  # from the next step
        if seq is None:
            return 0
        self._seq = (seq + 1) & 0xFFFF
        return seq

    def send(self, msg, hop, trickle_reset=False, replace=False, exempt=False, reply=False):
        """Queue an own message for next hop hop; return the `TxQueue.offer` outcome.

        For mesh components (any port, explicit next hop); no check beyond
        the queue's. trickle_reset, replace, exempt: as `TxQueue.offer`.
        reply: msg is the root's immediate acknowledgement (reply window,
        §8): a backoff in progress ends now (once), the access procedure
        starts over (attempts, window), and frames are packed within
        `REPLY_FRAME` bytes until the one carrying msg goes on air; a busy
        sense meanwhile waits one slot, not counted as an attempt, up to a
        maximum frame and one slot after the first busy sense, then the
        ordinary procedure applies (`_channel`).
        """
        outcome = self.queue.offer(msg, hop, True, trickle_reset, replace, exempt)
        if accepted(outcome):
            self._dirty = True
            if reply:
                self._reply = msg
                self._reply_until = None
                self._attempts = 0
                self._cw = CW_MIN
                if self._state == BACKOFF:
                    self._wake = self.now  # skipped once, at the reply's queueing
        else:
            self._count_refusal(None)
        return outcome

    # --- Extension points ------------------------------------------------------

    def heard(self, header, rssi, snr, now):
        """Reception step 4: a frame of a neighbour passed steps 1–3 (§9 link estimation).

        Records it in the neighbour table; returns its entry, or None when the
        table did not record it (stale counter, table full of parents).
        """
        return self.neighbours.heard(
            header.source,
            header.counter,
            header.rank,
            header.dodag_version,
            rssi,
            snr,
            now,
            header.floating,
        )

    def decoded(self, header, messages, entry, now):
        """A frame decoded, whatever its link destination, before its messages are processed.

        entry: its neighbour-table entry (`heard`), None when the table did
        not record it. Routing reads the root sequence there (§9); nothing
        by default.
        """

    def overheard(self, header, messages, now):
        """A frame for another link destination (passive acknowledgements)."""
        self.reliable.overheard(header, messages, now)

    def sent(self, sel, counter, now):
        """A frame goes on air: sel (`txqueue.Selection`, before its commit), counter."""
        self.reliable.sent(sel, counter, now)

    def preferred(self):
        """Return the preferred parent (routing, §9; the reply window), None by default."""
        return None

    def root_entry(self, counter, now):
        """A root acknowledgement entry for this node: frame counter (low 16 bits).

        Called by `mesh.reliable` for every such entry, before class 1 reads
        it; the reporter takes its presence sample there (§9). Nothing by
        default.
        """

    def give_up(self, sel, now):
        """MAX_ATTEMPTS busy senses for sel: drop its priority-2/3 reports (§8)."""
        self.counters.access_dropped += self.queue.drop(_is_report, sel)

    def expand(self, msg, header):
        """A message of a frame addressed to this node: undo first-hop compression (§11).

        A mode 6 message becomes mode 1, its origin the link source; routing
        restores the fields its ports compress (the presence report's parent).
        """
        frame.expand_first_hop(msg, header.source)

    def repeated(self, msg, header, now):
        """A class 1/2 message already in the duplicate cache (acknowledged, dropped)."""
        self.counters.duplicates += 1

    def forward(self, msg, header, now, replace=False, until=None, keep=False):
        """A message for another node: queue a copy towards next_hop(msg).

        Returns `QUEUED`, `HELD` (class 1/2 without next hop: held, §12) or
        `NOT_TAKEN` (class 0 without next hop, or refused by the queue). A
        queued class 1/2 message is acknowledged explicitly unless it goes
        on air within half a timeout (`Reliable.owe`). replace: class 0
        replace by newer (§12: a queued message of the same origin and port
        gives its place to the copy; routing sets it for the mesh reports).
        until: deferred until this time (`TxQueue.offer`; routing defers the
        reports of the node's children to its next presence, §7, §16): it
        leaves then, or earlier in any frame to the same next hop. keep:
        with replace, a deferred message of the same origin and port is
        kept, the copy queued beside it (`TxQueue.offer`; routing sets it
        for the presence reports).
        """
        hop = self.next_hop(msg) if self.next_hop is not None else None
        if hop is None and not msg.cls:
            self.counters.no_route += 1
            return NOT_TAKEN
        copy = Message(
            msg.mode,
            msg.cls,
            msg.port,
            bytes(msg.payload),
            msg.origin,
            msg.dest,
            msg.seq,
            msg.route,
        )
        outcome = self.queue.offer(
            copy, BROADCAST if hop is None else hop, replace=replace, until=until, keep=keep
        )
        if not accepted(outcome):
            self._count_refusal(ROOT if msg.origin is None else msg.origin)
            return NOT_TAKEN
        self.counters.forwarded += 1
        if outcome == EVICTED:
            self.counters.evicted += 1
        if hop is None:
            self.reliable.hold(self.queue.slot, copy, now)
            return HELD
        if copy.cls:
            self.reliable.owe(self.queue.slot, copy, header.source, header.counter, now)
        # §7: a relay waits a random delay in [0, ToA(presence frame)]
        # before forwarding, so that relays (and the sender's next frame)
        # do not sense the end of one frame together (a deferred message
        # then waits for its time, `_access`).
        self.access_at(now + randbelow(self.random, self.slot_ms + 1))
        return QUEUED

    def access_at(self, time):
        """Start the transmit path at time at the latest (queued messages wait)."""
        if self._state == IDLE and (self._wake is None or time < self._wake):
            self._wake = time

    def tick(self, now):
        """Called at every step, before the transmit path (protocol timers)."""
        self.reliable.tick(now)

    def timer(self):
        """Return the time of the next protocol timer, or None."""
        return self.reliable.timer()

    # --- Core ----------------------------------------------------------------

    def handle(self, now, event):
        busy = None
        if event is not None:
            kind = event[0]
            if kind == RX:
                self._receive(now, event[1], event[2], event[3])
            elif kind == CHANNEL:
                busy = event[1]
            elif kind == TX_DONE:
                self._tx_done(now, event[1])
            elif kind == RX_ERROR:
                self.counters.rx_crc += 1
            else:
                raise ValueError("unknown event")
        self.tick(now)
        if busy is not None:
            # After the protocol timers due now: a frame sent on a clear
            # channel carries the rank and floating flag of this instant.
            self._channel(now, busy)
        self._service(now)
        wake = self._wake
        t = self.timer()
        if t is not None and (wake is None or t < wake):
            wake = t
        self.set_deadline(wake)

    def _count_refusal(self, origin):
        c = self.counters
        if self.queue.reason == OVER_QUOTA:
            c.refused_quota += 1
        else:
            c.refused_full += 1
        if origin is not None:
            self.senders.add(origin, QUOTA)

    # --- Transmit path ----------------------------------------------------------

    def _service(self, now):
        state = self._state
        wake = self._wake
        if state == IDLE:
            if self._dirty or (wake is not None and now >= wake):
                self._access(now)
        elif state == BACKOFF and now >= wake:
            self._access(now)

    def _access(self, now):
        """Pack the next frame and sense the channel, or wait."""
        self._dirty = False
        self._wake = None
        self._state = IDLE
        if self.security.counter.exhausted:
            self._exhausted()
            return
        end = self._reply_end
        if end is not None and now < end:
            # A reply window (§8): no access before its end, then a random
            # backoff, so that the nodes deferring together do not start
            # together.
            self._wake = end + self.slot_ms * randbelow(self.random, self._cw + 1) + 1
            return
        self._drop_refused(now)
        q = self.queue
        sel = None
        if self._reply is not None:
            # The root's immediate reply first, in a short frame (§12).
            sel = q.pack(now, self.dutycycle, self._reply_limit, self._toa)
            if sel is None:
                self._reply = None
        if sel is None:
            sel = q.pack(now, self.dutycycle, self.limit, self._toa)
        if sel is None:
            self._attempts = 0
            self._cw = CW_MIN
            if q.ready(now):
                self.counters.duty_waits += 1
                self._wake = self.dutycycle.next_release(now)
            t = q.next_due()  # deferred messages: due later
            if t is not None and (self._wake is None or t < self._wake):
                self._wake = t
            return
        self._sel = sel
        self.counters.senses += 1
        self._state = SENSING
        self.emit(SENSE_ACTION)

    def _drop_refused(self, now):
        # A refused priority-2/3 report is dropped (§6); nothing to do while
        # the least allowance still takes a maximum frame.
        if self.dutycycle.allows(now, PRIORITY_LOW, self._toa(MAX_FRAME)):
            return
        self.counters.duty_dropped += self.queue.drop(self._refused)

    def _refused(self, msg, priority, local):
        if not _is_report(msg, priority, local):
            return False
        size = frame.OVERHEAD + 2 + frame.element_size(msg)
        return not self.dutycycle.allows(self.now, priority, self._toa(size))

    def _channel(self, now, busy):
        if self._state != SENSING:
            self.counters.unexpected += 1
            return
        if not busy:
            self._transmit(now)
            return
        c = self.counters
        c.busy += 1
        self._state = BACKOFF
        if self._reply is not None:
            # The root's reply pending (§8): one slot, neither an attempt nor
            # a wider window, while a frame heard at the first busy sense may
            # still be on air. Never a sense in this step: on the board the
            # runner would step its answer before yielding.
            until = self._reply_until
            if until is None:
                until = self._reply_until = now + self._reply_phase_ms
            if now + self.slot_ms <= until:
                c.backoffs += 1
                self._wake = now + self.slot_ms
                return
        self._attempts += 1
        if self._attempts >= MAX_ATTEMPTS:
            c.give_ups += 1
            self.give_up(self._sel, now)
            self._attempts = 0
            slots = 1 + randbelow(self.random, CW_MAX)  # then a new procedure
            self._cw = CW_MIN
        else:
            c.backoffs += 1
            window = self._cw
            self._cw = window * 2 if window < CW_MAX else CW_MAX
            slots = 1 + randbelow(self.random, window)
        self._wake = now + self.slot_ms * slots

    def _transmit(self, now):
        sel = self._sel
        h = self._txh
        h.dest = sel.dest
        h.counter = 0
        h.rank = self.rank
        h.dodag_version = self.dodag_version
        h.floating = 1 if self.floating else 0
        h.epoch = 0
        buf = self._txbuf
        n = frame.encode(buf, h, sel.messages, self.limit)
        counter = self.security.seal(buf, n)
        if counter is None:
            self._exhausted()
            self._state = IDLE
            return
        self.dutycycle.start(now, sel.toa_ms)
        self._charged(now)
        c = self.counters
        c.tx_frames += 1
        for m in sel.messages:
            c.tx_messages[m.port] += 1
        self.sent(sel, counter, now)
        reply = self._reply
        if reply is not None:
            for m in sel.messages:
                if m is reply:
                    self._reply = None  # the reply on air
                    break
        dest = sel.dest
        if (dest == ROOT and _awaits_reply(sel.messages)) or (
            dest != BROADCAST and _answered_at_once(sel.messages)
        ):
            self._defer(now + sel.toa_ms + self.reply_ms)  # the sender waits for the reply
        self.queue.commit(sel)
        self._attempts = 0
        self._cw = CW_MIN
        self._state = TRANSMITTING
        self.emit((TX, bytes(memoryview(buf)[:n])))

    def _defer(self, end):
        # No medium access before end (a reply window, §8).
        if self._reply_end is None or end > self._reply_end:
            self._reply_end = end

    def _tx_done(self, now, duration_ms):
        if self._state != TRANSMITTING:
            self.counters.unexpected += 1
            return
        self.dutycycle.done(now, duration_ms)
        self._charged(now)
        self._state = IDLE
        self._dirty = True

    def _charged(self, now):
        # Use only grows at a charge: checked there, it is seen whenever it
        # exceeds 80 % of the budget (§11 presence flag bit 2, kept until the
        # next presence goes on air, even when presence itself is refused).
        dc = self.dutycycle
        if dc.used(now) * 100 > DUTY_HIGH_PERCENT * dc.budget_ms:
            self.duty_high = True

    def _exhausted(self):
        # The board stops transmitting (§14): own class 1/2 messages fail.
        self.queue.drop(self._abandon)

    def _abandon(self, msg, priority, local):
        if local and msg.cls:
            self.fail(msg, EXHAUSTED)
        return True

    # --- Receive path -----------------------------------------------------------

    def _receive(self, now, data, rssi, snr):
        c = self.counters
        n = len(data)
        if n < frame.OVERHEAD or n > MAX_FRAME:
            c.rx_length += 1
            return
        buf = self._rxbuf
        buf[:n] = data
        h = self._rxh
        reason = self.security.receive(buf, n, h)  # steps 1-3
        if reason is not None:
            if reason == AUTHENTICATION:
                c.rx_auth += 1
                row = self.senders.add(h.source, AUTH)
                if self.security.replay.highest(h.source) is not None:
                    row[KNOWN] = 1
            elif reason == REPLAY:
                c.rx_replay += 1
                self.senders.add(h.source, REPLAYS)
                if h.source != self.address:  # the own address: goes no further (step 4)
                    self._replayed(buf, n, h, now)
            elif reason == frame.VERSION:
                c.rx_version += 1
            else:
                c.rx_length += 1
            return
        c.rx_frames += 1
        # Step 4. A frame from the own address is not a neighbour's: counted
        # and dropped before it reaches the neighbour table (§13).
        if h.source == self.address:
            c.duplicate_address += 1
            self.address_conflict = True
            if not self.security.counter.sent_since_boot(h.counter):
                self.own_heard = now  # not a replay of its own frame: another board
            return
        if self._notified:
            self._forget(h.source)
        entry = self.heard(h, rssi, snr, now)
        # Key switch on a frame under the next key (§14 key change) goes here.
        try:
            messages = frame.decode_messages(buf, frame.HEADER_SIZE, n - frame.TAG_SIZE)
        except FormatError:
            c.rx_malformed += 1
            return
        self.decoded(h, messages, entry, now)
        if h.dest != self.address and h.dest != BROADCAST:
            c.rx_overheard += 1
            if h.dest == ROOT and h.source == self.preferred() and _awaits_reply(messages):
                # The preferred parent's frame the root answers: its reply
                # window is kept clear (§8).
                c.reply_waits += 1
                self._defer(now + self.reply_ms)
            self.overheard(h, messages, now)
            return
        rel = self.reliable
        ack = False
        again = False  # a class 1/2 message already in the duplicate cache
        refused = False
        presence = False
        relayed = False  # an upward message of another node: the source relays
        for m in messages:
            c.rx_messages[m.port] += 1
            if m.mode == FIRST_HOP and m.port == PRESENCE:
                presence = True
            elif m.mode == UPWARD:
                relayed = True
            self.expand(m, h)
            key = identity(m, h.source, h.dest) if m.cls else None
            if key is None:
                self._accept(m, h, now)
                continue
            # Class 1/2 (§12): duplicate cache, then one explicit
            # acknowledgement for the frame unless forwarding acknowledges.
            # Custody: a node other than the destination drops a duplicate
            # only while it holds a copy; one it handed over is taken again.
            # At the destination the window slides: it runs from the last
            # copy received, so that copies retried for longer than the
            # window (acknowledgements lost on the last hop) stay filtered.
            dup = rel.duplicate(key, now)
            if dup:
                again = True
                final = self._final(m)
                if final or rel.holding(key, h.source):
                    if final:
                        rel.remember(key, now)
                    self.repeated(m, h, now)
                    ack = True
                    continue
            outcome = self._accept(m, h, now)
            if outcome == NOT_TAKEN:
                refused = True
                continue
            rel.remember(key, now)
            if dup:
                c.retaken += 1
            if dup or outcome != QUEUED:
                ack = True
        if relayed and self.is_root and entry is not None:
            entry.relayed = now
        if refused:
            # One entry would acknowledge the refused message too: none, and
            # no late one either (the sender retries the whole frame).
            rel.cancel_owed(h.source, h.counter)
            if ack:
                c.ack_withheld += 1
        elif ack:
            # A retransmission of a relaying root child: answered at once (§8).
            rel.acknowledge(h.source, h.counter, now, reply=again and self._relaying(entry, now))
        elif presence and self.is_root and h.dest == ROOT:
            # A root child's own presence: its link's probe (§9), acknowledged
            # with the next acknowledgement frame or beacon; at once for a
            # relaying root child (§8).
            rel.acknowledge(h.source, h.counter, now, True, self._relaying(entry, now))

    def _relaying(self, entry, now):
        # Root: the neighbour of entry forwarded an upward message for another
        # node within the silence limit (its children may not hear the root).
        if not self.is_root or entry is None or entry.relayed is None:
            return False
        return now - entry.relayed < silence_ms(self.neighbours.period_ms)

    def _final(self, m):
        # This node is the destination of m (`_accept` delivers it here).
        dest = destination(m)
        return dest == self.address or dest == BROADCAST

    def _accept(self, m, h, now):
        """Deliver or forward a received message; return `DELIVERED`, `QUEUED`..."""
        mode = m.mode
        if mode == LINK_LOCAL:
            origin = h.source
        elif mode == UPWARD:
            if not self.is_root:
                return self.forward(m, h, now)
            origin = m.origin
        elif mode == DOWNWARD or mode == P2P:
            if m.dest != self.address:
                return self.forward(m, h, now)
            origin = ROOT if mode == DOWNWARD else m.origin
        elif mode == NODE_BROADCAST:
            origin = m.origin  # rebroadcast and duplicate filter: §9 broadcast
        else:
            origin = ROOT
        handler = self._handlers[m.port]
        if handler is None:
            self.counters.rx_no_handler += 1
            return DELIVERED
        self.counters.delivered += 1
        handler(origin, m, h)
        return DELIVERED

    # --- Counter-behind notice (§14) ----------------------------------------

    def _replayed(self, buf, n, h, now):
        # A frame of another board's address rejected as a replay (its tag
        # verified, its messages decrypted in buf: `Security.receive`). The
        # notifier's side, then the notices the frame carries for this
        # board: acted upon even in a rejected frame, since a notice only
        # raises a counter (two boards behind at each other would otherwise
        # reject each other's notices for ever). Nothing else of the frame
        # is used: no link estimation, no other message.
        self._notify(h.source, h.counter, now)
        if h.dest != self.address:
            return
        try:
            messages = frame.decode_messages(buf, frame.HEADER_SIZE, n - frame.TAG_SIZE)
        except FormatError:
            return
        for m in messages:
            if m.port == COUNTER_NOTICE:
                self._notice(h, m, now)

    def _entry(self, source):
        # The backoff table entry of source, or None.
        for e in self._notified:
            if e[_SOURCE] == source:
                return e
        return None

    def _notify(self, source, counter, now):
        # A frame of source with counter rejected as a replay: a notice to
        # source, unless one waits in the queue (its echo lowered then), or
        # within the backoff of the previous one, or beyond the cap.
        table = self._notified
        period = self.neighbours.period_ms
        e = self._entry(source)
        if e is None:
            if len(table) >= NOTIFIED:
                self._drop_notice(table.pop(0))  # least recently used
            e = [source, now, 1, counter, None, 0, now]  # the first rejection notifies at once
        else:
            table.remove(e)
            if now - e[_SEEN] >= QUIET * period:
                # A new episode; its backoff already passed (QUIET >= GAP_MAX).
                e[_GAP] = 1
            e[_SEEN] = now
            msg = e[_MSG]
            if msg is not None and not self.queue.holds(e[_SLOT], msg):
                # The previous notice went on air: the echo starts again.
                e[_MSG] = None
                e[_LOW] = counter
            elif e[_LOW] is None or counter < e[_LOW]:
                e[_LOW] = counter
        table.append(e)
        msg = e[_MSG]
        if msg is not None:
            # Still queued: it goes on air with the lowest echo (the frame
            # is encoded at transmission, from this payload).
            _put24(msg.payload, 3, e[_LOW])
            return
        if now < e[_ALLOWED]:
            return
        times = self._notice_times
        if len(times) >= NOTICES_PER_PERIOD and now - times[0] < period:
            self.counters.notices_capped += 1
            return
        gap = e[_GAP]
        e[_ALLOWED] = now + gap * period
        if gap < GAP_MAX:
            e[_GAP] = gap * 2
        # X read now is X on air: the baseline for source rises only on an
        # accepted frame of source, which drops the queued notice (`_forget`).
        payload = bytearray(NOTICE_SIZE)
        _put24(payload, 0, self.security.replay.highest(source))
        _put24(payload, 3, e[_LOW])
        msg = Message(LINK_LOCAL, 0, COUNTER_NOTICE, payload)
        if accepted(self.send(msg, source)):
            e[_MSG] = msg
            e[_SLOT] = self.queue.slot
            self.counters.notices_sent += 1
            times.append(now)
            if len(times) > NOTICES_PER_PERIOD:
                times.pop(0)

    def _forget(self, source):
        # An accepted frame of source: its queued notice goes (its baseline
        # just rose) and its echo starts again; its backoff stays (a live
        # twin's leading board would otherwise reopen it at each frame).
        e = self._entry(source)
        if e is not None:
            self._drop_notice(e)
            e[_MSG] = None
            e[_LOW] = None

    def _drop_notice(self, e):
        msg = e[_MSG]
        if msg is None:
            return
        self.queue.remove(e[_SLOT], msg)
        # Packed in the frame being sensed, it still goes on air: with the
        # baseline of that instant.
        x = self.security.replay.highest(e[_SOURCE])
        if x is not None:
            _put24(msg.payload, 0, x)

    def _on_notice(self, origin, msg, header):
        # Port 11 handler: a notice in an accepted frame.
        self._notice(header, msg, self.now)

    def _notice(self, h, m, now):
        # A port 11 message of link source h.source for this board: jump
        # above the notifier's baseline X, or a refusal counted.
        c = self.counters
        c.notices_received += 1
        payload = m.payload
        if m.mode != LINK_LOCAL or h.dest != self.address or len(payload) < NOTICE_SIZE:
            c.notices_malformed += 1  # a longer payload: its first NOTICE_SIZE bytes
            return
        x = _get24(payload, 0)
        echo = _get24(payload, 3)
        counter = self.security.counter
        old = counter.peek()
        if old is None or old > x:
            c.notices_ahead += 1
            return
        if not counter.sent_since_boot(echo):
            c.notices_echo += 1  # a recorded notice replayed, or one for another board
            return
        new = x + MARGIN + 1
        if new > CEILING:
            c.notices_ceiling += 1
            return
        heard = self.own_heard
        if heard is not None and now - heard < silence_ms(self.neighbours.period_ms):
            c.notices_twin += 1
            return
        if counter.jumps >= JUMPS:
            c.notices_quota += 1
            return
        counter.raise_to(new)
        c.jumps += 1
        if self._jump is not None:
            self._jump(old, new, h.source, x, echo)


def _put24(buf, at, value):
    buf[at] = value & 0xFF
    buf[at + 1] = (value >> 8) & 0xFF
    buf[at + 2] = value >> 16


def _get24(buf, at):
    return buf[at] | buf[at + 1] << 8 | buf[at + 2] << 16


def open_link(
    address,
    key,
    storage,
    retained,
    random,
    profile,
    sf,
    next_hop=None,
    reroute=None,
    epoch=0,
    queue_size=SIZE,
    budget_ms=None,
    window_ms=None,
    bins=60,
):
    """Build the `LinkEngine` of a board from its platform (§6, §14).

    key: current frame key (16 B) of key epoch epoch; storage, retained,
    random: the `mesh.platform` objects (frame counter in storage; duty-cycle
    window, then replay table, in retained memory, restored when valid).
    budget_ms, window_ms: duty-cycle budget and window, from the profile by
    default (tests scale them down); next_hop, reroute: as `LinkEngine`.
    Build it once per boot.
    """
    if budget_ms is None:
        budget_ms = profile.budget_ms()
    if window_ms is None:
        window_ms = profile.window_ms()
    dc_at, replay_at = retained_layout(retained, dutycycle_size(bins), replay_size())
    security = Security(
        KeyRing(key, epoch),
        FrameCounter(storage, random),
        ReplayTable(retained, replay_at),
    )
    dutycycle = DutyCycle(budget_ms, window_ms, bins, retained, dc_at)
    return LinkEngine(
        address,
        security,
        dutycycle,
        TxQueue(queue_size),
        random,
        sf,
        profile,
        next_hop,
        reroute=reroute,
    )
