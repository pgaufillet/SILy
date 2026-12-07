--------------------------- MODULE CounterNotice ---------------------------
(***************************************************************************)
(* Counter-behind notice (MESH_DESIGN §14: nonce, replay protection,       *)
(* counter-behind notice), as coded: link.py, counter.py, ports.py and     *)
(* security.py below are in src/mesh. A board that takes an address        *)
(* another board used, with a lower frame counter, is rejected as a replay *)
(* by every neighbour that heard the previous holder. A receiver R that    *)
(* rejects a frame of link source S as a replay (tag verified, counter ≤   *)
(* R's baseline X for S) sends S a notice carrying X and a counter it      *)
(* rejected (port 11, ports.py COUNTER_NOTICE, _MESH_PRIORITY), and a      *)
(* board at S that receives it raises its next counter to X + MARGIN + 1   *)
(* (link.py LinkEngine._notify, LinkEngine._notice). The model checked the *)
(* rules before the code, which follows them: no storm, no weakening of    *)
(* security. Known differences with the code: below the rules.             *)
(*                                                                         *)
(* Reception (the code's order: tag, then replay check,                    *)
(* security.py Security.receive; the replay table updated on acceptance,   *)
(* before the duplicate-address step, link.py LinkEngine._receive): an     *)
(* accepted frame raises R's baseline for its source; a frame of R's own   *)
(* address, accepted or rejected, is a duplicate address and goes no       *)
(* further (link.py LinkEngine._receive).                                  *)
(*                                                                         *)
(* Notifier, R rejecting a frame of S as a replay                          *)
(* (link.py LinkEngine._receive, LinkEngine._notify):                      *)
(* - N1: no notice when S is R's own address                               *)
(*   (link.py LinkEngine._receive).                                        *)
(* - N2, N3 (backoff per source, doubling from one presence period P to 8  *)
(*   P, back to P after 8 P without a rejection from S, NOTIFIED = 8       *)
(*   sources, at most 1 notice per period per receiver: link.py NOTIFIED,  *)
(*   GAP_MAX, QUIET, NOTICES_PER_PERIOD, LinkEngine._notify): a gate per   *)
(*   (R, S). A rejection with the gate open queues a notice and closes the *)
(*   gate; the environment reopens it at any time (weakly fair: the        *)
(*   backoff and the cap only delay the next notice); an accepted frame of *)
(*   S reopens it (the code keeps the backoff: below).                     *)
(* - N4: a link-local frame of R (R's counter, heard by all R's            *)
(*   neighbours, replay-checked as any frame) to link destination S,       *)
(*   payload X then E (link.py LinkEngine._notify): X is R's baseline for  *)
(*   S read when the notice goes on air (read at the rejection, a notice   *)
(*   queued while the baseline rises would be stale, as a replayed one is; *)
(*   the code reads it when it queues the notice,                          *)
(*   link.py LinkEngine._notify, the same value: the baseline rises only   *)
(*   on an accepted frame of S, which drops the notice), E the lowest      *)
(*   counter rejected from S since R's last notice to S (the echo, J7),    *)
(*   the rejections while the gate is closed included                      *)
(*   (link.py LinkEngine._notify). One notice per (R, S) in the queue: a   *)
(*   newer rejection with a lower counter lowers its echo, gate open or    *)
(*   not, a higher one leaves it; an accepted frame of S drops it and the  *)
(*   lowest counter kept (link.py LinkEngine._forget,                      *)
(*   LinkEngine._drop_notice). Under the former rule (Echo = "latest") E   *)
(*   was the counter of the latest rejection: an outsider replaying to R a *)
(*   recorded frame of the old holder before each notice spoiled every     *)
(*   echo. The lowest echo leaves it the recorded frames below the board's *)
(*   counters only (a replacement starting inside the old holder's range). *)
(*                                                                         *)
(* Sender, board B at S receiving a notice (X, E) to S                     *)
(* (link.py LinkEngine._notice):                                           *)
(* - J1: acted upon also inside a frame rejected as a replay               *)
(*   (link.py LinkEngine._replayed; in an accepted frame, the port 11      *)
(*   handler, LinkEngine._on_notice).                                      *)
(* - J2: jump only if B's next counter ≤ X; next counter = X + MARGIN + 1  *)
(*   (link.py LinkEngine._notice), recorded before use                     *)
(*   (counter.py FrameCounter.raise_to).                                   *)
(* - J3: refused if X + MARGIN + 1 > the ceiling: the next counter never   *)
(*   exceeds it (link.py LinkEngine._notice; counter.py CEILING,           *)
(*   FrameCounter.raise_to).                                               *)
(* - J4: at most K jumps per boot (link.py JUMPS = 3, LinkEngine._notice). *)
(* - J5: no jump while B heard its own address recently                    *)
(*   (link.py LinkEngine._notice): a flag set by a frame of B's address    *)
(*   that B accepts (counter above B's baseline for its own address) and   *)
(*   whose counter B did not send since boot (link.py LinkEngine._receive; *)
(*   B never hears its own transmissions, but an outsider may replay them  *)
(*   to it). A replay does not set it; under the former rule (J5Replays)   *)
(*   any frame of B's address did, accepted or replayed. The flag is       *)
(*   cleared by the environment (the window, 2.5 P, has passed; weakly     *)
(*   fair) and once a notice to B has been decided: the next notice of     *)
(*   that neighbour comes after the backoff, longer than the window from   *)
(*   the third notice on (gaps P, 2 P, 4 P, 8 P), so a flag still set then *)
(*   was set again since (optimistic for the second notice only).          *)
(* - J7 (Echo): acted upon only if B sent E since boot                     *)
(*   (link.py LinkEngine._notice). "Sent since boot", here and in J5:      *)
(*   [Start[B], first jump origin) ∪ each [jump target, next jump origin)  *)
(*   ∪ [last jump target, B's next counter), the at most K ranges jumped   *)
(*   over excluded (counter.py FrameCounter.__init__,                      *)
(*   FrameCounter.sent_since_boot); in the model, the counters of B's      *)
(*   frames in the log, the same set. Without the echo (Echo = "none": the *)
(*   witnesses of the defect it fixes, the contrast of the spoiled echo),  *)
(*   a recorded notice replayed to a replacement is acted upon.            *)
(*                                                                         *)
(* Known differences with the code:                                        *)
(* - Backoff kept across acceptances: an accepted frame of S drops R's     *)
(*   notice queued to S and the lowest counter kept, but keeps R's backoff *)
(*   (link.py LinkEngine._receive, LinkEngine._forget), where the model's  *)
(*   gate reopens. With a live twin the frames of the twin ahead,          *)
(*   accepted, no longer reopen it: once the jumps are spent, R's notices  *)
(*   to the address run at the backoff, one per 8 P, for as long as both   *)
(*   twins live. The model's convergence holds for the code: without a     *)
(*   live twin R's baseline for S rises only on frames of the board at S,  *)
(*   which is then not behind at R, and after its jump no rejection of it  *)
(*   follows at R; the backoff kept across those acceptances delays no     *)
(*   notice it needs. The model bounds the jumps, not the rate of notices. *)
(* - A notice already packed in the frame being sent when an accepted      *)
(*   frame of S drops it still goes on air, with R's new baseline          *)
(*   (link.py LinkEngine._drop_notice): a genuine notice, which the board  *)
(*   ahead ignores (J2).                                                   *)
(* - Not modelled: a port 11 message not link-local, in a frame to another *)
(*   link destination or shorter than 6 B, counted as malformed and        *)
(*   ignored (link.py LinkEngine._notice); a longer payload, of which the  *)
(*   first 6 B are read.                                                   *)
(*                                                                         *)
(* Environment: boards with addresses (two may share one), a static        *)
(* symmetric hearing relation, frames broadcast and each reception lost at *)
(* will within MaxLoss. Power: an old holder switched off for good, then   *)
(* its replacement switched on, or two boards at one address both on (live *)
(* twin). Each board sends at most its budget of data frames (Frames;      *)
(* OldFrames for the old holder or the twin ahead) and of notices          *)
(* (Notices). An outsider (Outsider) records every frame and replays any   *)
(* of them to any board of ReplayTo that is on, MaxReplay times; an        *)
(* insider (Insider, a key holder) delivers to any board notices of any    *)
(* value up to the ceiling.                                                *)
(*                                                                         *)
(* Liveness (Lazy): a board outside Talkers sends a data frame only when   *)
(* it is useful: it is behind at a neighbour whose gate for its address is *)
(* open and holds no notice for it. A notice is sent when one is queued.   *)
(* The data frames left out would be rejected with the gate closed or a    *)
(* notice already queued (at most lowering the notifier's echo to a        *)
(* counter the board sent, in its favour) or accepted where the board is   *)
(* not behind (raising a baseline below the board's counter, which makes   *)
(* no board behind without a live twin): convergence does not depend on    *)
(* them, they would only spend counters. The budgets then bound the frames *)
(* a board spends before convergence, losses included; they also stand for *)
(* the gap of millions of counters a board would climb through, one        *)
(* rejected frame at a time, without a jump: such a climb in the model is  *)
(* not convergence.                                                        *)
(*                                                                         *)
(* Properties: Settle, Converge (storm, liveness); Monotone, JumpsBounded; *)
(* Grounded, GroundedCeil (a jump target derives from genuine history);    *)
(* NonceFresh (no nonce repeated after a jump); witnesses NoJump,          *)
(* NotSettled, NoJ5Refusal.                                                *)
(***************************************************************************)
EXTENDS Integers, FiniteSets

CONSTANTS
    Scenario,   \* "replace", "overlap", "stagger", "mutual", "twin", "twinhear" (below)
    Margin,     \* link.py MARGIN (65 536 in the code)
    Ceiling,    \* J3 ceiling (counter.py CEILING = 0xC00000 in the code)
    K,          \* J4: jumps per boot (link.py JUMPS = 3 in the code)
    J1,         \* TRUE: a notice in a frame rejected as a replay is acted upon
    J3,         \* TRUE: the ceiling is applied
    J4,         \* TRUE: at most K jumps
    J5,         \* TRUE: no jump while the own address was heard recently
    J5Replays,  \* TRUE: the former J5 rule, any frame of the own address sets the flag
    Echo,       \* J7, the notice's echo: "lowest" (the code), "latest" (the former
                \* rule), "none" (no echo)
    Lazy,       \* TRUE: liveness abstraction (above)
    Frames,     \* data frame budget of each board
    OldFrames,  \* data frame budget of board 1 in "replace", "overlap", "twin", "twinhear"
    Notices,    \* notice budget of each board
    MaxLoss,    \* receptions lost overall
    Outsider,   \* TRUE: replays of recorded frames
    MaxReplay,  \* replays overall
    ReplayTo,   \* the boards the outsider replays to
    Insider     \* TRUE: forged notices of any value up to the ceiling

(* Scenarios (boards 1..3, 1..2 for "mutual"; addresses are strings). The  *)
(* outsider records the frames sent in the model only.                     *)
(* - "replace": old holder 1 and its replacement 2 at "a", neighbour 3 at  *)
(*   "r" hearing both. 1 on (next counter 4) and 3 on (heard 1 up to 3); 1 *)
(*   may be switched off for good, then 2 switched on (next counter 0,     *)
(*   empty replay table). "overlap": the replacement starts at 5, inside   *)
(*   the old holder's range (4 on): recorded frames of the old holder lie  *)
(*   below its counter.                                                    *)
(* - "stagger": board 1 at "a" (next counter 0) behind at two neighbours,  *)
(*   2 at "r" (baseline 1) and 3 at "q" (baseline 5): the old holder heard *)
(*   up to counters more than MARGIN apart.                                *)
(* - "mutual": boards 1 at "a" and 2 at "c" hearing each other, both at    *)
(*   next counter 0, each with a baseline 5 for the other's address: two   *)
(*   replacements behind at each other.                                    *)
(* - "twin": a live twin, boards 1 (next counter 4) and 2 (0) both on at   *)
(*   "a", hidden from each other, neighbour 3 at "r" hearing both (heard 1 *)
(*   up to 3). "twinhear": the twins also hear each other.                 *)
Boards == IF Scenario = "mutual" THEN 1..2 ELSE 1..3

Addr == CASE Scenario = "stagger" -> <<"a", "r", "q">>
          [] Scenario = "mutual"  -> <<"a", "c">>
          [] OTHER                -> <<"a", "a", "r">>

Start == CASE Scenario = "stagger" -> <<0, 0, 0>>
           [] Scenario = "mutual"  -> <<0, 0>>
           [] Scenario = "overlap" -> <<4, 5, 2>>
           [] OTHER                -> <<4, 0, 2>>

Links == CASE Scenario = "stagger"  -> {{1, 2}, {1, 3}}
           [] Scenario = "mutual"   -> {{1, 2}}
           [] Scenario = "twinhear" -> {{1, 2}, {1, 3}, {2, 3}}
           [] OTHER                 -> {{1, 3}, {2, 3}}

\* Initial replay baselines (-1: no entry).
Base0(r, s) ==
    CASE Scenario = "stagger" ->
            IF r = 2 /\ s = "a" THEN 1 ELSE IF r = 3 /\ s = "a" THEN 5 ELSE -1
      [] Scenario = "mutual" ->
            IF r = 2 /\ s = "a" THEN 5 ELSE IF r = 1 /\ s = "c" THEN 5 ELSE -1
      [] OTHER ->
            IF r = 3 /\ s = "a" THEN 3 ELSE IF r = 1 /\ s = "r" THEN 1 ELSE -1

Replace   == Scenario \in {"replace", "overlap"}
OnAtStart == IF Replace THEN {1, 3} ELSE Boards
Mortal    == IF Replace THEN {1} ELSE {}   \* may be switched off
Pred(b)   == IF Replace /\ b = 2 THEN {1} ELSE {}  \* on once these are off
Old       == IF Scenario \in {"replace", "overlap", "twin", "twinhear"} THEN 1 ELSE 0
Talkers   == IF ~Lazy THEN Boards
             ELSE IF Replace THEN {1} ELSE {}

Bud(b)     == IF b = Old THEN OldFrames ELSE Frames
Hear(b, r) == {b, r} \in Links
Addrs      == {Addr[b] : b \in Boards}
Max(a, b)  == IF a > b THEN a ELSE b
SetMax(S)  == CHOOSE m \in S : \A n \in S : n <= m

\* Highest counter sent at an address before the model starts.
High0(s) == SetMax({Base0(r, s) : r \in Boards}
                   \cup {Start[b] - 1 : b \in {x \in Boards : Addr[x] = s}})

ASSUME Scenario \in {"replace", "overlap", "stagger", "mutual", "twin", "twinhear"}
ASSUME Margin >= 1 /\ Ceiling > Margin /\ K >= 1
ASSUME {J1, J3, J4, J5, J5Replays, Lazy, Outsider, Insider} \subseteq BOOLEAN
ASSUME Echo \in {"lowest", "latest", "none"}
ASSUME Frames >= 0 /\ OldFrames >= 0 /\ Notices >= 0 /\ MaxLoss >= 0 /\ MaxReplay >= 0
ASSUME ReplayTo \subseteq Boards

NoPend == -1

VARIABLES
    pw,       \* power: "off" (not yet on), "on", "dead" (switched off for good)
    ctr,      \* next frame counter
    sent,     \* sent[b]: data frames (d) and notices (n) sent (budgets)
    jumps,    \* jumps since boot (J4)
    base,     \* base[r][s]: r's replay baseline for address s, -1 none
    gate,     \* gate[r][s]: r may queue a notice to s (N2, N3)
    pend,     \* pend[r][s]: notice queued at r for s: its echo (0 without
              \* echo), -1 none
    low,      \* low[r][s]: lowest counter r rejected from s since its last
              \* notice to s (Echo = "lowest"), -1 none
    own,      \* J5 flag: own address heard recently
    lost,     \* receptions lost so far
    high,     \* high[s]: highest counter sent at s (genuine frames)
    log,      \* frames sent: board, counter, sent after a jump of the board
    rec,      \* frames recorded by the outsider
    replays   \* replays so far

vars == <<pw, ctr, sent, jumps, base, gate, pend, low, own, lost, high, log, rec, replays>>

Frame == [src : Addrs, c : Int, dst : Addrs \cup {"*"}, x : Int, e : Int]

TypeOK ==
    /\ pw \in [Boards -> {"off", "on", "dead"}]
    /\ ctr \in [Boards -> Nat] /\ sent \in [Boards -> [d : Nat, n : Nat]]
    /\ jumps \in [Boards -> Nat]
    /\ base \in [Boards -> [Addrs -> Int]]
    /\ gate \in [Boards -> [Addrs -> BOOLEAN]]
    /\ pend \in [Boards -> [Addrs -> Int]]
    /\ low \in [Boards -> [Addrs -> Int]]
    /\ own \in [Boards -> BOOLEAN]
    /\ lost \in 0..MaxLoss /\ replays \in 0..MaxReplay
    /\ high \in [Addrs -> Int]
    /\ log \subseteq [b : Boards, c : Nat, post : BOOLEAN]
    /\ rec \subseteq Frame

Init ==
    /\ pw = [b \in Boards |-> IF b \in OnAtStart THEN "on" ELSE "off"]
    /\ ctr = [b \in Boards |-> Start[b]]
    /\ sent = [b \in Boards |-> [d |-> 0, n |-> 0]]
    /\ jumps = [b \in Boards |-> 0]
    /\ base = [r \in Boards |-> [s \in Addrs |-> Base0(r, s)]]
    /\ gate = [r \in Boards |-> [s \in Addrs |-> TRUE]]
    /\ pend = [r \in Boards |-> [s \in Addrs |-> NoPend]]
    /\ low = [r \in Boards |-> [s \in Addrs |-> NoPend]]
    /\ own = [b \in Boards |-> FALSE]
    /\ lost = 0
    /\ high = [s \in Addrs |-> High0(s)]
    /\ log = {}
    /\ rec = {}
    /\ replays = 0

\* --- Reception of frame f by board r ---------------------------------------
Acc(r, f)     == f.c > base[r][f.src]          \* replay check passed
Own(r, f)     == f.src = Addr[r]               \* duplicate address
Rejects(r, f) == ~Acc(r, f) /\ ~Own(r, f)      \* a replay that may be notified (N1)

\* Counter c sent by b since boot (J5, J7): the counters of b's frames, the
\* ranges jumped over excluded ([Start, first jump origin) ∪ each [jump
\* target, next jump origin) ∪ [last jump target, next counter)).
SentSinceBoot(b, c) == \E l \in log : l.b = b /\ l.c = c

\* J5 evidence: f is a frame of r's own address that r accepts and whose
\* counter r did not send since boot (the former rule: any frame of r's
\* address, accepted or replayed).
OwnHeard(r, f) ==
    /\ Own(r, f)
    /\ J5Replays \/ (Acc(r, f) /\ ~SentSinceBoot(r, f.c))

\* J2: the next counter after a jump on a notice of value x.
Target(x) == x + Margin + 1

\* J2 to J5 and J7, for a notice of value x to board b; echoOK: b sent the
\* echoed counter since boot.
CanJump(b, x, echoOK) ==
    /\ ctr[b] <= x                                  \* J2
    /\ J3 => Target(x) <= Ceiling                   \* J3
    /\ J4 => jumps[b] < K                           \* J4
    /\ J5 => ~own[b]                                \* J5
    /\ Echo # "none" => echoOK                      \* J7

\* r acts on the notice of f: addressed to it, in an accepted frame, or in a
\* frame rejected as a replay with J1.
Acts(r, f)   == f.x >= 0 /\ f.dst = Addr[r] /\ ~Own(r, f) /\ (Acc(r, f) \/ J1)
JumpOn(r, f) == Acts(r, f) /\ CanJump(r, f.x, SentSinceBoot(r, f.e))

\* The lowest counter rejected from f.src by r since its last notice to
\* f.src, f rejected.
LowAfter(r, f) ==
    IF low[r][f.src] = NoPend \/ f.c < low[r][f.src] THEN f.c ELSE low[r][f.src]

\* The echo of r's notice to f.src after f rejected (N4).
Echoed(r, f) == CASE Echo = "lowest" -> LowAfter(r, f)
                  [] Echo = "latest" -> f.c
                  [] OTHER           -> 0

\* Frame f of board snd (0: a replay) received by the boards of Rs. A
\* rejection queues a notice when the gate is open and sets the echo of
\* one already queued (N4); an acceptance drops it and the lowest counter
\* kept; a notice sent (snd's frame with a value) clears snd's entry for
\* its destination.
Deliver(snd, f, Rs) ==
    LET Sent(r) == r = snd /\ f.x >= 0
        Drop(r) == r \in Rs /\ ~Own(r, f) /\ Acc(r, f)
        Rej(r)  == r \in Rs /\ Rejects(r, f)
    IN
    /\ base' = [r \in Boards |->
                  IF r \in Rs /\ Acc(r, f) THEN [base[r] EXCEPT ![f.src] = f.c]
                  ELSE base[r]]
    /\ gate' = [r \in Boards |->
                  IF r \in Rs /\ ~Own(r, f) THEN [gate[r] EXCEPT ![f.src] = Acc(r, f)]
                  ELSE gate[r]]
    /\ pend' = [r \in Boards |->
                  IF Sent(r) THEN [pend[r] EXCEPT ![f.dst] = NoPend]
                  ELSE IF Drop(r) THEN [pend[r] EXCEPT ![f.src] = NoPend]
                  ELSE IF Rej(r) /\ (gate[r][f.src] \/ pend[r][f.src] # NoPend)
                  THEN [pend[r] EXCEPT ![f.src] = Echoed(r, f)]
                  ELSE pend[r]]
    /\ low' = [r \in Boards |->
                 IF Sent(r) THEN [low[r] EXCEPT ![f.dst] = NoPend]
                 ELSE IF Drop(r) THEN [low[r] EXCEPT ![f.src] = NoPend]
                 ELSE IF Rej(r) /\ Echo = "lowest"
                 THEN [low[r] EXCEPT ![f.src] = LowAfter(r, f)]
                 ELSE low[r]]
    /\ own' = [r \in Boards |->
                 IF r \in Rs /\ OwnHeard(r, f) THEN TRUE
                 ELSE IF r \in Rs /\ Acts(r, f) THEN FALSE    \* J5 window over at the next notice
                 ELSE own[r]]
    /\ ctr' = [r \in Boards |->
                 IF r = snd THEN ctr[r] + 1
                 ELSE IF r \in Rs /\ JumpOn(r, f) THEN Target(f.x)
                 ELSE ctr[r]]
    /\ jumps' = [r \in Boards |->
                   IF r \in Rs /\ JumpOn(r, f) THEN jumps[r] + 1 ELSE jumps[r]]

\* --- Board actions ----------------------------------------------------------
Behind(b, r) ==
    /\ pw[b] = "on" /\ pw[r] = "on" /\ Hear(b, r) /\ Addr[b] # Addr[r]
    /\ ctr[b] <= base[r][Addr[b]]

\* A data frame that would be rejected with an open gate and no notice queued.
Useful(b) ==
    \E r \in Boards : Behind(b, r) /\ gate[r][Addr[b]] /\ pend[r][Addr[b]] < 0

Transmit(b, f) ==
    LET H == {r \in Boards : r # b /\ Hear(b, r) /\ pw[r] = "on"}
    IN \E Rs \in SUBSET H :
        /\ lost + Cardinality(H \ Rs) <= MaxLoss
        /\ lost' = lost + Cardinality(H \ Rs)
        /\ Deliver(b, f, Rs)
        /\ sent' = IF f.x < 0 THEN [sent EXCEPT ![b].d = @ + 1]
                   ELSE [sent EXCEPT ![b].n = @ + 1]
        /\ high' = [high EXCEPT ![f.src] = Max(@, f.c)]
        /\ log' = log \cup {[b |-> b, c |-> f.c, post |-> jumps[b] > 0]}
        /\ rec' = IF Outsider THEN rec \cup {f} ELSE rec
        /\ UNCHANGED <<pw, replays>>

SendData(b) ==
    /\ pw[b] = "on" /\ sent[b].d < Bud(b)
    /\ b \in Talkers \/ Useful(b)
    /\ Transmit(b, [src |-> Addr[b], c |-> ctr[b], dst |-> "*", x |-> -1, e |-> -1])

\* N4: X read when the notice goes on air.
SendNotice(b, s) ==
    /\ pw[b] = "on" /\ sent[b].n < Notices /\ pend[b][s] >= 0
    /\ Transmit(b, [src |-> Addr[b], c |-> ctr[b], dst |-> s,
                    x |-> base[b][s], e |-> pend[b][s]])

\* --- Environment ------------------------------------------------------------
Reopen(r, s) ==                                  \* backoff over (N2, N3)
    /\ ~gate[r][s]
    /\ gate' = [gate EXCEPT ![r][s] = TRUE]
    /\ UNCHANGED <<pw, ctr, sent, jumps, base, pend, low, own, lost, high, log, rec, replays>>

Clear(b) ==                                      \* silence limit passed (J5)
    /\ own[b]
    /\ own' = [own EXCEPT ![b] = FALSE]
    /\ UNCHANGED <<pw, ctr, sent, jumps, base, gate, pend, low, lost, high, log, rec, replays>>

SwitchOff(b) ==
    /\ b \in Mortal /\ pw[b] = "on"
    /\ pw' = [pw EXCEPT ![b] = "dead"]
    /\ UNCHANGED <<ctr, sent, jumps, base, gate, pend, low, own, lost, high, log, rec, replays>>

SwitchOn(b) ==
    /\ pw[b] = "off" /\ \A o \in Pred(b) : pw[o] = "dead"
    /\ pw' = [pw EXCEPT ![b] = "on"]
    /\ UNCHANGED <<ctr, sent, jumps, base, gate, pend, low, own, lost, high, log, rec, replays>>

\* Outsider: any recorded frame, to one board of ReplayTo that is on (all
\* the boards, or one of them to separate the routes of an attack). A replay
\* heard by several boards acts on each as separate replays would (each
\* reception depends only on its receiver's state), at the cost of more
\* replays.
Replay(f, r) ==
    /\ Outsider /\ replays < MaxReplay /\ r \in ReplayTo /\ pw[r] = "on"
    /\ Deliver(0, f, {r})
    /\ replays' = replays + 1
    /\ UNCHANGED <<pw, sent, lost, high, log, rec>>

\* Insider: a notice of any value in an authentic fresh frame (its own
\* address and counter), its echo always one the board sent (it hears the
\* board; even before its first frame, an over-approximation).
Forge(b, x) ==
    /\ Insider /\ pw[b] = "on" /\ CanJump(b, x, TRUE)
    /\ ctr' = [ctr EXCEPT ![b] = Target(x)]
    /\ jumps' = [jumps EXCEPT ![b] = @ + 1]
    /\ UNCHANGED <<pw, sent, base, gate, pend, low, own, lost, high, log, rec, replays>>

Next ==
    \/ \E b \in Boards : SendData(b) \/ Clear(b) \/ SwitchOff(b) \/ SwitchOn(b)
    \/ \E b \in Boards, s \in Addrs : SendNotice(b, s) \/ Reopen(b, s)
    \/ \E f \in rec, r \in Boards : Replay(f, r)
    \/ \E b \in Boards, x \in 0..Ceiling : Forge(b, x)

Spec == Init /\ [][Next]_vars

\* Time passes: the backoff and the J5 window end; a board useful to probe
\* sends; a queued notice goes on air. The outsider, the insider, the power
\* switches and the talkers' frames are not fair.
Fairness ==
    /\ \A b \in Boards : WF_vars(Useful(b) /\ SendData(b)) /\ WF_vars(Clear(b))
    /\ \A b \in Boards, s \in Addrs : WF_vars(SendNotice(b, s)) /\ WF_vars(Reopen(b, s))

FairSpec == Spec /\ Fairness

\* --- Properties ---------------------------------------------------------------
NoBehind  == \A b, r \in Boards : ~Behind(b, r)
NoPending == \A r \in Boards, s \in Addrs : pw[r] = "on" => pend[r][s] < 0

\* Storm: eventually no board is behind at a neighbour that is on and hears
\* it, and no notice is queued any more, hence none is sent (a notice is sent
\* only when queued). Converge: the first part only.
Settle   == <>[](NoBehind /\ NoPending)
Converge == <>[]NoBehind

\* Counters never decrease; jumps per board at most K.
Monotone     == [][\A b \in Boards : ctr'[b] >= ctr[b]]_vars
JumpsBounded == \A b \in Boards : jumps[b] <= K

\* A counter derives from genuine history: at most the board's start or the
\* jump target of the highest counter sent at its address (outsider); with
\* an insider, also at most the ceiling (J3 bounds the jump target by it).
Grounded     == \A b \in Boards : ctr[b] <= Max(Start[b], Target(high[Addr[b]]))
GroundedCeil == \A b \in Boards :
                    ctr[b] <= Max(Max(Start[b], Target(high[Addr[b]])), Ceiling)

\* Nonce: no frame sent after a jump of its board shares (address, counter)
\* with a frame of another board, sent before or after it.
NonceFresh ==
    \A f, g \in log :
        (f.b # g.b /\ Addr[f.b] = Addr[g.b] /\ f.c = g.c) => ~f.post /\ ~g.post

\* Non-vacuity: must be violated.
NoJump     == \A b \in Boards : jumps[b] = 0
NotSettled == ~((\E b \in Boards : pw[b] = "on" /\ jumps[b] > 0) /\ NoBehind /\ NoPending)

\* J5 has something to refuse: a board's flag is set while a notice it would
\* otherwise jump on is queued at a neighbour that hears it.
NoJ5Refusal ==
    ~\E b, r \in Boards :
        /\ own[b] /\ pw[b] = "on" /\ pw[r] = "on" /\ Hear(b, r)
        /\ pend[r][Addr[b]] >= 0
        /\ ctr[b] <= base[r][Addr[b]]
        /\ J3 => Target(base[r][Addr[b]]) <= Ceiling
        /\ J4 => jumps[b] < K
        /\ Echo # "none" => SentSinceBoot(b, pend[r][Addr[b]])
=============================================================================
