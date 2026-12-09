------------------------------- MODULE DODAG -------------------------------
(***************************************************************************)
(* Upward routing, detach and rejoin, DODAG versions and class 1 custody  *)
(* on a small graph (MESH_DESIGN §9 rank and parent set, loop freedom,     *)
(* DODAG version and global repair, Trickle and solicitation; §12 class 1; *)
(* design issues 3 and 5 of spec/README.md; MP5, MP10, MP11, MP12).        *)
(* Code is cited as file.py Class.method or a constant, in src/mesh.       *)
(*                                                                         *)
(* Time is abstracted to events: every protocol action may happen at any  *)
(* moment and is weakly fair. What the abstraction keeps of the timers:    *)
(* - a node detaching holds for 2 Imin (no selection) and sends its       *)
(*   poison(s) before the hold ends; the hold of a node ends after the    *)
(*   first poison of each neighbour (desync <= 4 slots << 2 Imin = 64);   *)
(* - an owed explicit acknowledgement (half a timeout) comes before the   *)
(*   holding of the copy expires (2 presence periods);                    *)
(* - the silence rule (2.5 presence periods) removes only dead neighbours  *)
(*   (a live neighbour sends a frame every period: removing it needs two  *)
(*   consecutive lost presences, which the loss bounds below exclude or    *)
(*   which only make the node fall back on another parent);               *)
(* - holding (2 presence periods) expires only while the node has no      *)
(*   route; the duplicate cache (2 periods) never expires (loops close    *)
(*   within a few Imin);                                                   *)
(* - Errors "once", "retest", "local": a neighbour is heard within the     *)
(*   silence limit (2.5 presence periods) while fewer than QUIET = 2 of    *)
(*   its last frames, presences or others, were lost in a row by the node; *)
(*   an error held by its relay (without route: "once", "retest") expires  *)
(*   at any moment, but not just after QUIET frames of its origin, a live  *)
(*   neighbour over a live link, were lost by the relay: the error's       *)
(*   holding (2 periods) outlasts a presence period, so the origin sends   *)
(*   one more frame first (heard, or lost: beyond the limit); "local":     *)
(*   the relay holding an error re-tests at once when its origin is heard  *)
(*   (below);                                                              *)
(* - attached nodes may send a frame at any time (presence every period,  *)
(*   Trickle advertisements after a reset, at once after a rank error or  *)
(*   a parent change, root beacon): Announce;                             *)
(* - a node behind a newer version (Behind = "detach", the code before the *)
(*   fix) keeps its parents for 2 Imin: its solicitation goes first, and   *)
(*   the 2 Imin end after the DODAG information owed by each neighbour of  *)
(*   the newer version (a Trickle reset answers within Imin).              *)
(*                                                                         *)
(* Ranks are in units of one perfect hop (parents.py MIN_HOP = 8); link    *)
(* costs are whole hops (ETX 1, 2, ... ; margin always good, links always  *)
(* eligible but the link to the root, Cut and Elig below). Hence the rank  *)
(* hysteresis of 4 (parents.py RANK_HYSTERESIS) never holds a change back  *)
(* (every change is >= 8) and the switch threshold 12                      *)
(* (parents.py SWITCH_THRESHOLD) becomes a gain of 2 hops. MaxRank stands  *)
(* for 254 (parents.py MAX_COST), MaxInc for MaxRankIncrease 56            *)
(* (parents.py MAX_RANK_INCREASE), both scaled down. Parent sets are not   *)
(* truncated to 3 members (every node has at most 3 neighbours).           *)
(*                                                                         *)
(* Link cost rises (Rise > 0): the environment raises the                 *)
(* cost of a link as seen by one node (its ETX after failed samples,       *)
(* neighbours.py Neighbour.etx, parents.py link_cost) by one hop at a      *)
(* time, Rise hops overall (CostUp). The node reads the new cost at its    *)
(* next selection, after the next frame it hears                           *)
(* (dodag.py docstring Selection, Dodag._heard, Dodag._routing).           *)
(* Rise = 0: fixed costs, the earlier configurations.                     *)
(* Rank test of the candidates other than the preferred parent (Thr):     *)
(* - "rank" (the code before the fix): strictly below the node's current *)
(*   rank, the one its last selection set (not necessarily on air yet);   *)
(* - "air": strictly below the rank carried by the node's last frame;     *)
(* - "minair": strictly below the lowest of both;                          *)
(* - "low" (the code, parents.py Parents.candidate_cost): strictly below   *)
(*   L, the node's lowest rank, never above its current rank (parents.py   *)
(*   Parents._take_sequence). Under Seq "none" (the code before remedy C)  *)
(*   L counts since the node attached or adopted its version; under        *)
(*   "babel" (the code) it is kept across a detach and restarted by a      *)
(*   newer sequence of the preferred parent or an adoption, and the code   *)
(*   forgets it with the sequence after FORGET_PERIODS = 50 presence       *)
(*   periods without an advance (parents.py Parents._gates; not modelled,  *)
(*   Seq below).                                                           *)
(* IncAdv = TRUE: the idealised limit of "a rank increase is advertised at *)
(* once": the node's frame with its new rank is the very next step (no    *)
(* other event anywhere in between). FALSE (the code: a Trickle reset,     *)
(* dodag.py Dodag._apply, whose advertisement k = 2 frames heard may       *)
(* suppress, trickle.py docstring Suppression): the next frame of the node *)
(* comes at any later time, as every Announce; an advertisement sent "at   *)
(* once" through a queue, carrier sense and duty cycle is the same in this *)
(* event abstraction.                                                      *)
(*                                                                         *)
(* DODAG versions (Versions = 2; Versions = 1: one version, as the first   *)
(* model): versions are 0 and 1, the root issues version 1 once, at any    *)
(* moment (NewVersion: operator, parameter change or inconsistency; the    *)
(* policy is not modelled). Every frame carries its sender's version;      *)
(* frames of rank 255 do not propagate it (dodag.py Dodag._heard). The     *)
(* DODAG information message (port 9) is carried by Trickle advertisements *)
(* and the root beacon only (dio): presence, data and acknowledgement      *)
(* frames carry the version in their header only. A node adopts a version  *)
(* from the DODAG information of a neighbour of finite rank (dodag.py      *)
(* Dodag._on_info): when attached, a newer one, only from its preferred    *)
(* parent or when a neighbour would be a candidate in it (parents.py       *)
(* Parents.adoptable: a candidate of the selection after the adoption,     *)
(* drops ignored); when detached, any other one (Adopt below). It then     *)
(* takes parents of that version only, at any rank (parents.py             *)
(* Parents.on_new_version: L restarts, the hold and the drops are          *)
(* forgotten), and detaches if there is none: an attached node only if it  *)
(* adopted from its preferred parent while no neighbour is a candidate in  *)
(* the new version (it then selects afresh, as the code intends).          *)
(* Candidates have the node's version (parents.py Parents.candidate_cost). *)
(* An attached node hearing a finite rank frame of a newer version is      *)
(* behind (dodag.py Dodag._lag) until it adopts, and solicits (Imin after  *)
(* a DODAG information it does not adopt, Dodag._ask_at): a frame of the   *)
(* node like any other (Announce). A frame of an older version, or a       *)
(* solicitation, resets the Trickle timer of the node hearing it with a    *)
(* DODAG information owed (owe, dodag.py Dodag._heard, Dodag._on_info), as *)
(* does an adoption and the root's new version. Data-path validation       *)
(* compares ranks of the same version only (routing.py                     *)
(* Routing.inconsistent); an upward message of another version is          *)
(* forwarded.                                                              *)
(*                                                                         *)
(* Frames: each frame of node s carries its rank (header, frame.py) and   *)
(* updates the entry of every neighbour that hears it, overheard frames   *)
(* included (link.py LinkEngine._receive: heard before the destination     *)
(* test). Each neighbour may lose it; losses are bounded overall (MaxLoss) *)
(* and per directed link (at most MaxConsec consecutive frames of s lost   *)
(* by one neighbour). Acks = "atomic": acknowledgements are not frames,    *)
(* may be lost (counted in MaxLoss only) and update no rank; Acks =        *)
(* "frame": an explicit acknowledgement is a frame heard by its            *)
(* destination only (losses counted as for any frame).                     *)
(*                                                                         *)
(* Class 1 (reliable.py): each message has one origin; a copy at a node is *)
(* "q" (queued towards hop), "p" (sent to hop and waiting; acc "pas": the  *)
(* hop queued it and the forward will acknowledge it, "exp": an explicit  *)
(* acknowledgement is on its way, "no": the timeout will come), "h" (held, *)
(* no route) or "no". The reception at the next hop is atomic with the    *)
(* frame. Acks = "atomic" (first model): an explicit acknowledgement is   *)
(* atomic with the reception, carries no rank, and a detached node keeps  *)
(* retrying its waiting copies towards its former parent (the code before  *)
(* fix 3).                                                                 *)
(* Acks = "frame" (the code with fix 3): an explicit acknowledgement is a  *)
(* separate frame of the acknowledging node (AckFrame), heard or lost,    *)
(* ordered freely with its other frames, carrying its rank (255 when it   *)
(* is detached); a detaching node holds its waiting copies. The queue is  *)
(* unbounded (never refuses); one copy per node and message (a duplicate  *)
(* taken again replaces a copy still waiting).                             *)
(*                                                                         *)
(* Errors (port 4, class 1; Errors): the origin knows the failure ("recv") *)
(* at once when it fails its own message, or when the error of a relay     *)
(* reaches it.                                                             *)
(* - "arrive" (the earlier model): the error of a relay is "sent" and      *)
(*   reaches the origin once both the failing node and the origin are      *)
(*   connected to the root (the error travels as class 1 to the root, then *)
(*   downward, in code since removed); it never expires, and the direct    *)
(*   error is left out.                                                    *)
(* - "once" (the code before the error was kept local): the relay holding  *)
(*   the error (errFrom) chooses its path once, at the failure. To an      *)
(*   origin that is a neighbour heard within the silence limit (Near,      *)
(*   reliable.py Reliable._near): link-local ("dir", ErrDirect), heard, or *)
(*   not answered (a dead origin or link: its attempts, and the fresh ones *)
(*   while the origin is heard, exhausted, reliable.py                     *)
(*   Reliable._exhausted) and then upward, the same error, never direct    *)
(*   again ("upd"). Otherwise upward ("up"). An upward error reaches the   *)
(*   origin as under "arrive"; while its relay has no route it is held,    *)
(*   and its own holding (2 periods) may end: it is dropped, never an      *)
(*   error about an error (ErrExpire). The upward paths are since removed  *)
(*   from the code.                                                        *)
(* - "retest" (the remedy): the same, and the relay re-tests the direct    *)
(*   path while it holds an upward error (ErrRetest) and at the error's    *)
(*   expiry.                                                               *)
(* - "local" (the code, the error stays local, never upward: reliable.py   *)
(*   Reliable.fail, Reliable._send_error, Reliable._resume_held): to an    *)
(*   origin near, direct at the failure ("dir", ErrDirect). Otherwise the  *)
(*   relay holds the error ("hl", with a route or without) and sends it    *)
(*   direct as soon as its origin is near (ErrRetest, the next step: the   *)
(*   relay re-tests while it holds the error, and its origin stays near    *)
(*   for the silence limit, 2.5 periods after a frame heard, beyond the    *)
(*   error's remaining holding of at most 2 periods, so nothing in between *)
(*   changes the outcome), or drops it at the end of its holding           *)
(*   (ErrExpire). A direct error not answered (a dead origin or link: its  *)
(*   attempts, and the fresh ones while the origin is heard, exhausted) is *)
(*   dropped, not sent upward.                                             *)
(* A dropped error is MP5's accepted exception ("drop", MESH_DESIGN §12)   *)
(* when the origin is cut off from the root (not Connected) and cannot be  *)
(* told directly: dead, not a neighbour of the relay, over a dead link,    *)
(* unheard beyond the silence limit, or its direct error not answered;     *)
(* otherwise it is a silent loss ("lost"). "local" (ExemptLocal): when the *)
(* origin is not a neighbour of the relay, or the relay does not hear it   *)
(* at the drop (dead, over a dead link, beyond the silence limit), whether *)
(* the origin is cut off from the root or not; the re-test at once makes   *)
(* such an origin unheard since the failure, over the error's whole        *)
(* holding. Abstractions: one error per message (a relay failing a copy    *)
(* while an error of the message is received or under way adds none); a    *)
(* direct error to a live origin over a live link always arrives (losing   *)
(* all its attempts would only send it upward, as one not answered;        *)
(* "local": dropped, which takes at least ATTEMPTS + QUIET = 5 losses,     *)
(* beyond the loss bounds of the "local" configurations); the error's      *)
(* custody beyond its relay (the relays above it, the root's downward      *)
(* holding) is not modelled, as under "arrive".                            *)
(*                                                                         *)
(* Late root acknowledgements (LateAck, Acks = "frame"): the root batches *)
(* its acknowledgements, and under load its medium access can delay one   *)
(* beyond the root timeout. LateAck = "none" (the earlier model): an      *)
(* acknowledgement on its way always comes before the timeout (Timeout    *)
(* requires acc = "no"). "ignore" (the code before late acknowledgements  *)
(* were accepted): the timeout towards the root may also fire while the   *)
(* root's acknowledgement is on its way, which is then ignored (retry, or *)
(* the drop after the last attempt). "accept" (the code): the same        *)
(* timeout and retry, but the acknowledgement of the earlier transmission *)
(* stays expected (late) and, when it comes, removes the copy wherever it *)
(* is (queued, waiting, held); after the last attempt the drop waits one  *)
(* more root timeout, for the acknowledgement of that attempt. The timing *)
(* kept: an acknowledgement is late by less than one root timeout, so it  *)
(* comes (or is lost) before the next timeout of the copy, and before the *)
(* drop. The code accepts an acknowledgement of any earlier transmission  *)
(* while the message is queued, even later; the model leaves that out.    *)
(*                                                                         *)
(* Exhausted attempts (Exhaust): what the last timeout of a copy does to   *)
(* its hop. "drop" (the code before the root was kept): the hop is dropped *)
(* (Parents.next_parent), the node selects again, the copy goes to the new *)
(* preferred parent or is held. "keeproot" (remedy A at the root, the code *)
(* before A was extended to relays): towards the root, while the root is   *)
(* still a candidate apart from drops (heard: entry not expired; link      *)
(* eligible; of the node's version; within the bound), the copy gets fresh *)
(* attempts towards the root instead: only the silence limit or the link's *)
(* ineligibility removes the root. "keeplast": the same for the preferred  *)
(* parent, root or not, when it is the node's last candidate (no other     *)
(* candidate apart from drops: dropping it would detach the node);         *)
(* otherwise the drop. "keepboth" (remedy A extended to relays, the code:  *)
(* parents.py Parents.next_parent, Parents.last; reliable.py               *)
(* Reliable._exhausted): the root as "keeproot", and the preferred parent  *)
(* as "keeplast" when it is the node's last candidate. The keep is decided *)
(* at each exhaustion from the state of that moment, never remembered: a   *)
(* candidate heard since (a dropped neighbour heard again, a neighbour     *)
(* whose rank fell below L) takes the preferred parent by the switch       *)
(* threshold at the next selection, and otherwise makes the next           *)
(* exhaustion drop the kept parent, the copy going to the new preferred    *)
(* parent with fresh attempts (KeepOnlyLast).                              *)
(*                                                                         *)
(* Death of a link (Cut, Acks = "frame"): "none" (every earlier            *)
(* configuration); "both": once, at any moment, the link 0 - 1 dies both  *)
(* ways; "up": only 1 -> 0 dies (the root never hears node 1, node 1 still *)
(* hears the root); "relayup": only the uplink of a hop-2 node to relay 1  *)
(* dies (2 -> 1 on the line, 3 -> 1 on the diamond; 1 is still heard).     *)
(* CutChild - CutParent is the link. A dead link loses every frame,        *)
(* outside the loss bounds. The silence limit removes CutParent from      *)
(* CutChild's table once it is not heard ("both"; Expire); CutChild's     *)
(* failed samples towards CutParent make the link ineligible (Elig below). *)
(*                                                                         *)
(* Eligibility of the link to the root (Elig, Acks = "frame"): rfail[k]   *)
(* counts k's failed samples towards the root, i.e. its transmissions to  *)
(* the root whose acknowledgement never comes: a timeout with no          *)
(* acknowledgement on its way (the frame lost at the root, or its         *)
(* acknowledgement lost at k; with LateAck = "ignore" also one ignored),   *)
(* or a late acknowledgement lost (LateAck = "accept": the failure is     *)
(* decided once the late one is out, reliable.py _defer, _decide). Under  *)
(* "none", "etx", "reach" the other links stay eligible (their ETX is      *)
(* CostUp's, Rise); "reachetx", "reachall" judge them too (below): rfail is *)
(* indexed by the link, rfail[k][c] (only rfail[k][Root] moves otherwise). *)
(* - "none" (every configuration before this option): only node 1's       *)
(*   timeouts towards the root after the cut count, INELIG of them make   *)
(*   the link ineligible (13 from a full acknowledgement window,          *)
(*   AckWindow; scaled to 4, more than one round of attempts); collisions *)
(*   on a live link never make it ineligible. Failure ageing is not       *)
(*   modelled: the dead link stays ineligible.                             *)
(* - "etx" (the code before A: ETX <= 4, neighbours.py Neighbour.eligible, *)
(*   ETX_MAX, Neighbour.etx): every failed sample of any node towards the  *)
(*   root counts, on a live link too, and INELIG of them make the link     *)
(*   ineligible; neither a success nor ageing removes them. ETX > 4 is     *)
(*   p_ack < 1/4 over the last 16 samples (13 failures from a full window, *)
(*   4 on a fresh one), scaled to 4 as for the dead link; a success does   *)
(*   not remove a failure from the window (it leaves only 16 samples       *)
(*   later, beyond the few transmissions of the model), and ageing         *)
(*   (neighbours.py Neighbour._age) needs a silence limit since the newest *)
(*   failure, which a node failing under sustained load does not reach.    *)
(*   Pessimistic for the node (it may read its link ineligible a little    *)
(*   earlier than the code): enough for a witness of the mechanism, which  *)
(*   the simulator shows (ETX 5.3 at a hidden root child).                 *)
(* - "reach" (remedy A, RPL neighbour unreachability detection style, the  *)
(*   node's class 1 transmissions to the root as its probes): the link to  *)
(*   the root no longer uses ETX <= 4; it is unreachable (ineligible) once *)
(*   the node's last U failed samples towards it were consecutive (no     *)
(*   acknowledgement of the root, late ones included, in between) and no  *)
(*   acknowledgement of the root came for one silence limit. Abstracted   *)
(*   as rfail: the consecutive failed samples, reset by every             *)
(*   acknowledgement of the root heard by the node, UNREACH of them make   *)
(*   it unreachable, any later acknowledgement reachable again. What the  *)
(*   abstraction keeps of the timers: the silence limit without           *)
(*   acknowledgement only makes the code's rule stricter than the model's  *)
(*   (a run reaching U in the code reaches UNREACH in the model, while the *)
(*   model's run needs no time), so a node the model never makes          *)
(*   unreachable on a live link is never made unreachable by the code     *)
(*   either, provided U dominates as UNREACH does; on a dead link no      *)
(*   acknowledgement ever comes, so the silence limit always passes, after *)
(*   the U failures (fresh attempts under keeproot keep sampling).        *)
(*   UNREACH: each failed sample on a live link costs one loss within the *)
(*   bounds (a lost frame of the node at the root, a lost acknowledgement *)
(*   or late acknowledgement at the node), and the per-link bound MaxConsec *)
(*   does not bound a run: the losses may alternate between the two       *)
(*   directions, and the frames in between (root beacons heard by the     *)
(*   node, its presences heard by the root) reset the per-link counts. A   *)
(*   run is bounded by MaxLoss only: UNREACH = MaxLoss + 1, at least       *)
(*   INELIG (more than one round of attempts, as above). The run of       *)
(*   MaxLoss failures is reached with MaxConsec = 1 (ShortFailRuns).       *)
(*   The root's ETX still sets its link cost; in the model costs move by  *)
(*   CostUp only (Rise = 0 in the "reach" configurations: cost 1), so a    *)
(*   reachable root link whose ETX exceeds 4 (cost above 32 in the code,   *)
(*   up to the bound L + 56 and beyond) is outside the model.              *)
(* - "reachetx" (remedy A at the root, the other links by ETX <= 4: the    *)
(*   code before A was extended to relays): the root link as "reach",      *)
(*   every other link as "etx": each failed sample of k towards relay c    *)
(*   counts, INELIG of them make the link ineligible, nothing removes      *)
(*   them.                                                                 *)
(* - "reachall" (remedy A extended to relays; the code's stand-in, below): *)
(*   every link as the root's under "reach": ETX <= 4 is no eligibility    *)
(*   test, the link of k to c is unreachable once UNREACH failed samples   *)
(*   of k towards c were consecutive; every acknowledgement of c heard by  *)
(*   k ends the run: explicit (AckFrame), late (the root only) or passive  *)
(*   (k overhears c's forward of k's message, SendData). The same timer    *)
(*   abstraction (the silence limit without acknowledgement of c only      *)
(*   makes the code's rule stricter) and the same arithmetic: a failed     *)
(*   sample towards a live relay over a live link costs one loss within    *)
(*   the bounds (k's frame lost at c, c's explicit acknowledgement lost at *)
(*   k, or c's forward lost at k: k's copy waiting for a passive           *)
(*   acknowledgement then times out); a copy waiting for c is never        *)
(*   released otherwise without its acknowledgement (c's holding expires   *)
(*   only after the acknowledgements it owes, HoldExpire; a dying relay    *)
(*   holds no message, Die), and the frames in between reset MaxConsec, so *)
(*   UNREACH = MaxLoss + 1 makes a live relay link never unreachable       *)
(*   (LinksReachable), and the run of MaxLoss failures is reached          *)
(*   (ShortRelayRuns). A dead relay or a dead link never acknowledges: the *)
(*   run passes UNREACH while the node keeps sampling it ("keepboth"). The *)
(*   code caps the cost at ETX 4 (cost 32) on the links it judges by       *)
(*   reachability; costs move by CostUp only in the model (Rise = 0: cost  *)
(*   ETX 1, or the costly links of the graph), so the cap is outside the   *)
(*   model, as for the root.                                               *)
(* The code is none of these modes: the root link by reachability, as      *)
(* "reach" (neighbours.py Neighbour.eligible, Neighbour.reachable); a      *)
(* relay link by ETX <= 4, as "etx", except the preferred parent's while   *)
(* it is the node's last candidate, by reachability (parents.py            *)
(* Parents.candidate_cost with Parents.last); the cost capped at ETX 4 on  *)
(* a link judged by reachability (Neighbour.link_etx). "reachall" stands   *)
(* in for it, with the same verdicts in the configurations: all but two    *)
(* have MaxLoss <= 3 < INELIG, so a live relay link never reaches INELIG   *)
(* failed samples and ETX <= 4 never excludes it; the two are              *)
(* DODAG_line_reachall_relayloss (4 losses, on the line, where a relay     *)
(* parent is always the last candidate, judged by reachability in the code *)
(* too) and the switch witness (6 losses, its behaviour at most 3 failed   *)
(* samples per link). On a dead link no acknowledgement ends the run, so   *)
(* the run and the ETX count both reach UNREACH = INELIG = 4 by the fourth *)
(* failed sample after the death (the ETX count sooner when failures       *)
(* before it remain).                                                      *)
(*                                                                         *)
(* Presence probe (Probe, with Elig): "none" (every configuration before   *)
(* this option): a root child's presence gives no sample of its link, so   *)
(* only class 1 traffic probes it (an idle node stays attached over a      *)
(* dead uplink, DODAG_diamond_reach_cutup_idle); "presence" (the code):    *)
(* the root acknowledges its children's presence frames, each one a        *)
(* sample of the link (Presence, ProbeAnswer, ProbeTimeout below).         *)
(*                                                                         *)
(* Root sequence (Seq, remedy C of the rootless DODAG): the root           *)
(* increments a sequence at each beacon (NewSeq, MaxSeq times); every      *)
(* Announce frame (presence, DODAG information) carries its sender's       *)
(* sequence, data and acknowledgement frames do not; a node holds the     *)
(* sequence of its preferred parent's last frame when newer than its own. *)
(* - "none" (the code before remedy C; every configuration before this     *)
(*   option, MaxSeq = 0; with MaxSeq > 0 the sequence is a ghost, read by  *)
(*   NoStaleRejoin only): the rank test against L, L forgotten at a detach *)
(*   (any finite rank after the solicitation).                             *)
(* - "babel" (Babel's feasibility condition, RFC 8966; the code,           *)
(*   parents.py Parents.candidate_cost, Parents._take_sequence): a         *)
(*   neighbour other than the preferred parent is a candidate when the     *)
(*   sequence of its last frame heard is newer than the node's (at any     *)
(*   rank, within the rank limit: the newer sequence restarts L), or equal *)
(*   and its rank below L; never older. L and the sequence are kept across *)
(*   a detach (parents.py Parents._detach); only a newer sequence restarts *)
(*   L. The preferred parent is followed as before (its sequence is never  *)
(*   older than the node's). A descendant holds a sequence no newer than   *)
(*   the node's, and at the same sequence a rank above every rank the node *)
(*   advertised with it: never a candidate, whatever was lost. Ungrounded  *)
(*   nodes hold their upward messages (Float, below). Not modelled: the    *)
(*   code forgets the sequence and L after FORGET_PERIODS = 50 presence    *)
(*   periods without an advance (parents.py Parents._gates; the model's    *)
(*   sequences never wrap), and "babel" goes with one version only (ASSUME *)
(*   below), while the code adopts a version with the sequence of its      *)
(*   DODAG information (parents.py Parents.on_new_version): a known limit  *)
(*   (spec/README.md).                                                     *)
(*                                                                         *)
(* The relay Victim may die once, at a moment it holds no message (a relay *)
(* dying with a message it acknowledged is MP5's accepted exception, §12,  *)
(* left out of the model) and no error (Errors "once", "retest",          *)
(* "local"). With Victim = 0 (the root), no node dies.                     *)
(*                                                                         *)
(* Fixes (design issues of spec/README.md, and the later ones):            *)
(* - Fix3 = "custody": a node other than the destination acknowledges and  *)
(*   drops a duplicate only while it holds a copy (queued, waiting or      *)
(*   held); otherwise it takes the message as new (forwards or holds it).  *)
(*   A message that comes back after the node handed it over is thus      *)
(*   forwarded again instead of being dropped as looped. A duplicate taken  *)
(*   again is acknowledged explicitly (as the code of the fix).            *)
(*   Fix3 = "refined": the same, except that a copy waiting for the         *)
(*   acknowledgement of the duplicate's sender does not count as held      *)
(*   (that sender took it; its acknowledgement may still release the copy). *)
(*   Fix3 = "retake" (rejected): a duplicate from another node than its   *)
(*   first sender (an own message: from anyone) is taken back as held; a  *)
(*   duplicate from the first sender is dropped as a retransmission.      *)
(* - Fix5 = "solicit": at the end of the detach hold the node sends its   *)
(*   solicitation and rejoins only through neighbours heard after it (the *)
(*   solicitation, rank 255, is a second poison);                         *)
(*   Fix5 = "repeat" (rejected): the poison is sent twice during the     *)
(*   hold, the rejoin rule unchanged (neighbours heard after the detach).  *)
(* - Follow = TRUE (rank following, the RPL rule, the code): the         *)
(*   preferred parent stays a candidate whatever its rank (of the node's   *)
(*   version, finite, within the bound L + MaxInc); the node's rank        *)
(*   becomes the path cost through it. FALSE (the code before the fix):    *)
(*   candidates, the preferred parent included, must be strictly below the *)
(*   node's advertised rank.                                               *)
(* - Behind = "keep" (no detach for lagging behind a version): a node     *)
(*   behind a newer version keeps selecting in its own version and keeps  *)
(*   its preferred parent when that parent has moved to the newer version  *)
(*   (heard at a finite rank, not dropped), at its own rank (ranks of      *)
(*   different versions are not compared), until it adopts the newer      *)
(*   version; it forwards through it meanwhile. Its frames, of the older  *)
(*   version, make its newer neighbours owe a DODAG information (the      *)
(*   solicitations with backoff are frames of the node like any other;    *)
(*   the code). Behind = "detach" (the code before the fix): selection     *)
(*   paused for 2 Imin, then candidates of its own version only (a class 1 *)
(*   drop selects at once).                                                *)
(* - Adopt = "fresh" (adoption after the hold): a detached node adopts    *)
(*   another version only once its hold is over (with Fix5 "solicit": from *)
(*   a DODAG information heard after its solicitation; the code). Adopt =  *)
(*   "any" (the code before the fix): at once, the hold ending; it lets a  *)
(*   detached node adopt an older version from its own stale subtree (a    *)
(*   loop).                                                                *)
(* - Rejoin = "window" (answer window, with Fix5 "solicit"; the code): a   *)
(*   solicitation of a detached node (the one ending its hold, then the    *)
(*   periodic ones) opens an answer window of Imin + 8 slots (dodag.py     *)
(*   WINDOW_SLOTS, Dodag._apply_info; parents.py Parents.solicited,        *)
(*   Parents._gates), during which the node selects nothing; at its close  *)
(*   (WindowClose: an event, answers may come before or after it) it takes *)
(*   the best candidate heard after the solicitation ending its hold; with *)
(*   none, the first candidate heard afterwards. A detached node adopting  *)
(*   another version in its window keeps the window and its rejoin rule    *)
(*   (candidates heard after the solicitation; parents.py                  *)
(*   Parents.on_new_version). Rejoin = "window_rejoin": the same, but an   *)
(*   adoption selects at once. Rejoin = "first" (the code before the       *)
(*   answer window; the configurations written since the late root         *)
(*   acknowledgements use it, spec/README.md, open points): the first      *)
(*   candidate heard after the solicitation is taken (selection at every   *)
(*   frame heard). Best = TRUE tracks the window as a ghost in "first" too *)
(*   (wh, rj) for RejoinBest.                                              *)
(***************************************************************************)
EXTENDS Integers, FiniteSets, TLC

CONSTANTS
    Graph,      \* "chain", "line", "diamond", "subtree", "follow", "rejoin", "switch" (see Edges)
    Victim,     \* the relay that may die once (the root: none)
    Origins,    \* origins of the class 1 messages, one message each (named by its origin)
    MaxLoss,    \* frame and acknowledgement losses overall
    MaxConsec,  \* consecutive frames of one node lost by one neighbour
    MaxRank,    \* highest usable path cost (254, scaled)
    MaxInc,     \* MaxRankIncrease (56, scaled)
    Fix3,       \* "none" (the code before fix 3), "custody", "refined" (the code) or "retake"
    Fix5,       \* "none" (the code before fix 5), "solicit" (the code) or "repeat"
    Ghosts,     \* BOOLEAN: count loop formations, rank errors, cross-version forwards, adoptions
                \* held back by the gate (witnesses only)
    Acks,       \* "atomic" (first model) or "frame" (acknowledgements are frames, the code)
    Follow,     \* BOOLEAN: follow the preferred parent's rank increase (TRUE: the code)
    Behind,     \* node behind a newer version: "detach" (the code before the fix) or "keep" (the code)
    Versions,   \* 1 (one DODAG version) or 2 (the root may issue a new version once)
    Adopt,      \* detached node and another version: "any" (the code before the fix) or "fresh" (the code);
                \* an attached node adopts a newer version as the code does under both (Effect)
    Rejoin,     \* rejoin after the solicitation: "first" (the code before the window), "window" (the code)
                \* or "window_rejoin"
    Best,       \* BOOLEAN: track the answer window (ghosts wh, rj) for RejoinBest
    Rise,       \* link cost rises, in hops overall (0: fixed costs)
    Thr,        \* rank test of the other candidates: "rank" (the code before the fix), "air", "minair" or "low" (the code)
    IncAdv,     \* BOOLEAN: a rank increase goes on air in the very next step (idealised)
    LateAck,    \* root acknowledgement later than the timeout: "none", "ignore" or "accept" (the code)
    Exhaust,    \* after the last attempt: "drop", "keeproot" (remedy A at the root), "keeplast" or
                \* "keepboth" (A extended to relays, the code)
    Cut,        \* link death: "none", "both" or "up" (0 - 1; 1 -> 0 only), "relayup" (2 -> 1 or 3 -> 1)
    Elig,       \* link ineligible: "none" (after the cut only), "etx" (the code before A), "reach" (remedy A at
                \* the root only), "reachetx" (the same, relay links by ETX: the code before A was extended
                \* to relays) or "reachall" (every link by reachability: the code's stand-in, see the header;
                \* the code judges by reachability only the root link and the last candidate's)
    Seq,        \* root sequence: "none" (a ghost only: the code before remedy C) or "babel" (feasibility, floating: the code)
    MaxSeq,     \* increments of the root sequence (0: none; values 0..MaxSeq, no wrap-around)
    Probe,      \* presence to the root: "none" (no sample: the code before) or "presence" (acknowledged, a probe: the code)
    Errors      \* a relay's error: "arrive" (abstracted: the earlier model), "once" (direct path chosen at the
                \* failure: the code before "local"), "retest" (re-tested while held, and at its expiry) or
                \* "local" (never upward: direct to its origin, held and re-tested until its holding ends;
                \* the code)

NONE == -1
Root == 0
INF  == MaxRank + 1        \* rank 255: no route, or poisoned
SwitchThr == 2             \* 12 / 8 = 1.5 hops: a gain of 2 whole hops (parents.py Parents._choose)
ATTEMPTS == 3              \* reliable.py ATTEMPTS
LoopCap == 2               \* saturation of the loop formation counter
\* The link that may die (Cut): CutChild - CutParent, 1 - 0, or a hop-2 node's link to
\* its preferred parent, relay 1 ("relayup": 2 on the line, 3 on the diamond).
CutChild == IF Cut = "relayup" THEN (IF Graph = "line" THEN 2 ELSE 3) ELSE 1
CutParent == IF Cut = "relayup" THEN 1 ELSE Root
INELIG == 4                \* failed samples making the link ineligible (scaled; Elig "none", "etx")
\* Consecutive failed samples making a link unreachable (Elig "reach", "reachetx",
\* "reachall"): beyond the loss budget, at least INELIG.
UNREACH == IF MaxLoss + 1 > INELIG THEN MaxLoss + 1 ELSE INELIG
\* The link to the root is judged by its reachability (remedy A).
RootReach == Elig \in {"reach", "reachetx", "reachall"}
\* The link of a node to c is judged by its reachability (a run reset by every
\* acknowledgement of c, UNREACH failures); otherwise by its failed samples (INELIG).
ByReach(c) == Elig = "reachall" \/ (RootReach /\ c = Root)
\* The failed samples towards c are counted ("none": filtered in Timeout).
Counted(c) == Elig \in {"none", "reachetx", "reachall"} \/ c = Root
LimOf(c) == IF ByReach(c) THEN UNREACH ELSE INELIG
Lim == IF RootReach THEN UNREACH ELSE INELIG    \* the largest LimOf
\* Frames of a neighbour lost in a row making it unheard within the silence limit
\* (2.5 presence periods; Errors "once", "retest", "local": Near).
QUIET == 2

(***************************************************************************)
(* Graphs: edges <<a, b, cost>>, cost in hops (ETX).                       *)
(* - chain: 0 - 1 - 2 (link cost rises: the smallest loop).                *)
(* - line: 0 - 1 - 2 - 3; relay 1 dies: 2 and 3 are cut off.               *)
(* - diamond: 0 - 1, 0 - 2, 1 - 3, 2 - 3, 3 - 4; relay 1 dies: 3 falls    *)
(*   back on 2 (local repair), 4 follows.                                  *)
(* - subtree: 0 - 1, 1 - 2, 1 - 3, 2 - 3, 3 - 4 and a costly link 0 - 4   *)
(*   (ETX 3); relay 1 dies: 2 and 3 can loop through each other before    *)
(*   reaching the root again through 4.                                    *)
(* - follow: the diamond with a costly link 2 - 3 (ETX 2); relay 1 dies:  *)
(*   3 falls back on 2 at a higher rank (2 -> 3), reaching the rank of its *)
(*   child 4 (3), whose only neighbour it is.                              *)
(* - switch: 0 - 1, 0 - 2, 1 - 3 and a costly link 2 - 3 (ETX 3): 3 drops  *)
(*   1 and falls back on 2 (path cost 4), then keeps 2 as its last         *)
(*   candidate; 1 heard again is a candidate 2 hops cheaper (a switch).     *)
(* - rejoin: 0 - 1 - 2, 2 - 3, 2 - 4, 3 and 4 children of the root through *)
(*   costly links (0 - 3 ETX 2, 0 - 4 ETX 3); relay 1 dies: 2 (rank 2)     *)
(*   detaches (3 at rank 2, 4 at rank 3 are not below it) and rejoins      *)
(*   through 3 (path cost 3) or 4 (4), a gain of one hop, below the switch *)
(*   threshold: the parent taken at the rejoin stays.                      *)
(* - star: 0 - 1, 1 - 2, 1 - 3, 2 - 3: the relay of a star and two of its  *)
(*   Nodes, which hear each other; relay 1 dies: 2 and 3 are cut off, each *)
(*   still hearing the other at a finite rank until its own silence limit. *)
(* - star2: two relays, 0 - 1, 0 - 2, Node 3 under relay 2 (2 - 3) and     *)
(*   hearing relay 1 through a costlier link (1 - 3, ETX 2); relay 2 dies  *)
(*   and the uplink 1 -> 0 dies (Cut = "up"): relay 1 still hears the root *)
(*   but cannot reach it, and Node 3 is cut off from the root.             *)
(***************************************************************************)
Edges ==
    CASE Graph = "chain"   -> {<<0, 1, 1>>, <<1, 2, 1>>}
      [] Graph = "line"    -> {<<0, 1, 1>>, <<1, 2, 1>>, <<2, 3, 1>>}
      [] Graph = "diamond" -> {<<0, 1, 1>>, <<0, 2, 1>>, <<1, 3, 1>>, <<2, 3, 1>>, <<3, 4, 1>>}
      [] Graph = "subtree" -> {<<0, 1, 1>>, <<1, 2, 1>>, <<1, 3, 1>>, <<2, 3, 1>>, <<3, 4, 1>>,
                               <<0, 4, 3>>}
      [] Graph = "follow"  -> {<<0, 1, 1>>, <<0, 2, 1>>, <<1, 3, 1>>, <<2, 3, 2>>, <<3, 4, 1>>}
      [] Graph = "switch"  -> {<<0, 1, 1>>, <<0, 2, 1>>, <<1, 3, 1>>, <<2, 3, 3>>}
      [] Graph = "rejoin"  -> {<<0, 1, 1>>, <<1, 2, 1>>, <<0, 3, 2>>, <<2, 3, 1>>, <<0, 4, 3>>,
                               <<2, 4, 1>>}
      [] Graph = "star"    -> {<<0, 1, 1>>, <<1, 2, 1>>, <<1, 3, 1>>, <<2, 3, 1>>}
      [] Graph = "star2"   -> {<<0, 1, 1>>, <<0, 2, 1>>, <<1, 3, 2>>, <<2, 3, 1>>}

Nodes == {e[1] : e \in Edges} \cup {e[2] : e \in Edges}
\* Constant functions (computed once by TLC).
NbrF == [n \in Nodes |-> {m \in Nodes : \E e \in Edges : {e[1], e[2]} = {n, m}}]
CostF == [p \in Nodes \X Nodes |->
            IF \E e \in Edges : {e[1], e[2]} = {p[1], p[2]}
            THEN (CHOOSE e \in Edges : {e[1], e[2]} = {p[1], p[2]})[3] ELSE 0]
Nbr(n) == NbrF[n]
Cost(n, m) == CostF[<<n, m>>]          \* initial cost (the formed DODAG)
Msgs == Origins
Orig(m) == m
Vers == 0..(Versions - 1)

Min(S) == CHOOSE x \in S : \A y \in S : x <= y

ASSUME Root \in Nodes /\ Victim \in Nodes
ASSUME Origins \subseteq Nodes \ {Root}
ASSUME MaxLoss \in Nat /\ MaxConsec \in Nat \ {0} /\ MaxInc \in Nat \ {0} /\ Ghosts \in BOOLEAN
ASSUME Acks \in {"atomic", "frame"}
ASSUME Fix3 \in {"none", "retake", "custody", "refined"} /\ Fix5 \in {"none", "solicit", "repeat"}
ASSUME Follow \in BOOLEAN /\ Behind \in {"detach", "keep"} /\ Versions \in {1, 2}
ASSUME Adopt \in {"any", "fresh"}
ASSUME Rejoin \in {"first", "window", "window_rejoin"} /\ Best \in BOOLEAN
ASSUME (Rejoin # "first" \/ Best) => Fix5 = "solicit"
ASSUME Rise \in Nat /\ Thr \in {"rank", "air", "minair", "low"} /\ IncAdv \in BOOLEAN
ASSUME LateAck \in {"none", "ignore", "accept"} /\ (LateAck # "none" => Acks = "frame")
ASSUME Exhaust \in {"drop", "keeproot", "keeplast", "keepboth"}
ASSUME Cut \in {"none", "both", "up", "relayup"} /\ (Cut = "relayup" => Graph \in {"line", "diamond"})
ASSUME Cut # "none" => Acks = "frame" /\ CutChild \in Nbr(CutParent)
ASSUME Elig \in {"none", "etx", "reach", "reachetx", "reachall"} /\ (Elig # "none" => Acks = "frame")
ASSUME Seq \in {"none", "babel"} /\ MaxSeq \in Nat
ASSUME Seq = "babel" => Thr = "low" /\ Versions = 1 /\ Acks = "frame" /\ Fix5 = "solicit"
ASSUME Probe \in {"none", "presence"} /\ (Probe = "presence" => Acks = "frame")
ASSUME Errors \in {"arrive", "once", "retest", "local"}

\* The rank of the last frame is tracked (otherwise constant).
TrackAir == Thr \in {"air", "minair"}

\* The answer window is tracked (a real window, or the ghost of RejoinBest).
Track == Rejoin # "first" \/ Best

\* Poison frames per detach (dodag.py Dodag._poison: once).
Poisons == IF Fix5 = "repeat" THEN 2 ELSE 1

\* Shortest path costs: the formed DODAG of the initial state.
RECURSIVE SP(_, _)
SP(n, k) ==
    IF n = Root THEN 0
    ELSE IF k = 0 THEN INF
    ELSE Min({INF} \cup {SP(m, k - 1) + Cost(n, m) : m \in Nbr(n)})

InitRank == [n \in Nodes |-> SP(n, Cardinality(Nodes))]
ASSUME \A n \in Nodes : InitRank[n] <= MaxRank

(***************************************************************************)
(* Variables.                                                              *)
(***************************************************************************)
VARIABLES
    alive,
    rank,      \* advertised rank (INF = 255)
    pref,      \* preferred parent, NONE when detached
    low,       \* L, lowest rank advertised since the last detach or adoption (NONE: none)
    hold,      \* in the detach hold (2 Imin): selects nothing
    poisoned,  \* detached since a poison: candidates must be fresh
    toSend,    \* poison frames still to send
    view,      \* view[k][c]: rank of c in its last frame heard by k (NONE: absent)
    fresh,     \* fresh[k][c]: heard after k's poison (Fix5 "solicit": after its solicitation)
    dropped,   \* dropped[k][c]: dropped after failed attempts, until a new frame of c
    ver,       \* DODAG version of the node
    vview,     \* vview[k][c]: version of c's last frame of finite rank heard by k
    behind,    \* heard a frame of finite rank of a newer version, not adopted yet
    sol,       \* Behind "detach": behind and its solicitation sent
    owe,       \* a Trickle reset owes a DODAG information (older neighbour, solicitation, adoption)
    win,       \* answer window open (Track; a ghost when Rejoin = "first")
    wh,        \* wh[k][c]: c heard by k in its answer window (Best)
    rj,        \* rank taken at the rejoin in the window, NONE if none (Best)
    gated,     \* an attached node heard a newer DODAG information it did not adopt, held back
               \* by the adoption gate (ghost, Ghosts; Effect)
    lost,      \* losses so far
    consec,    \* consec[s][k]: consecutive frames of s lost by k
    sub,       \* message submitted
    cp,        \* cp[m][n]: copy of m at n, [st, hop, att, acc]
    giver,     \* giver[m][n]: node m was first received from (n itself: origin); NONE: not in the cache
    delivered, \* m reached the root
    err,       \* "none"; "sent" (by a relay, Errors "arrive"); "up", "dir", "upd", "hl" (the error
               \* of a relay: upward, direct, upward after a direct one not answered, held by its
               \* relay under Errors "local"); "recv" (the origin knows); "drop", "lost"
               \* (dropped: MP5's exception, a silent loss)
    errFrom,   \* relay that failed the message (sent or holds the error)
    loops,     \* loop formations, saturated at LoopCap
    rl,        \* a rejoin (attachment from rank 255) closed a loop
    rerr,      \* a rank error was detected (data-path validation)
    xv,        \* an upward message was taken by a node of another version than its sender
    dc,        \* dc[k][c]: rise of k's link cost to c, in hops (Rise)
    rises,     \* link cost rises so far
    air,       \* air[k]: rank carried by k's last frame (TrackAir; otherwise constant)
    inc,       \* inc[k]: k's rank rose since its last frame (IncAdv; otherwise FALSE)
    cut,       \* the link CutChild - CutParent is dead (Cut)
    rfail,     \* rfail[k][c]: k's failed samples towards c (Elig), saturated at LimOf(c)
    kp,        \* kp[k]: the relay k last kept as its last candidate (ghost, Ghosts; NONE: none)
    sq,        \* sq[k]: the root sequence k holds (Seq "none": a ghost, read by NoStaleRejoin only)
    sv,        \* sv[k][c]: the root sequence of c's last frame heard by k
    fl,        \* fl[k]: k is ungrounded (Seq "babel": detached, or floating), holding its upward messages
    pb         \* pb[k]: k's presence probe towards the root (Probe): "none", "exp" (heard, its
               \* acknowledgement on its way), "no" (lost: the failure comes)

routing0 == <<alive, rank, pref, low, hold, poisoned, toSend, view, fresh, dropped,
              ver, vview, behind, sol, owe, win, wh, rj, gated, sq, sv, fl>>
routing == <<routing0, dc, rises, air, inc>>
msgvars == <<sub, cp, giver, delivered, err, errFrom>>
linkvars == <<cut, rfail, kp, pb>>
vars == <<routing, lost, consec, msgvars, loops, rl, rerr, xv, linkvars>>

\* Link cost of k to c, as k currently estimates it.
LCost(k, c) == Cost(k, c) + dc[k][c]

Copies == [st : {"no", "q", "p", "h"}, hop : Nodes \cup {NONE}, att : 0..ATTEMPTS,
           acc : {"no", "pas", "exp"}, late : BOOLEAN]
NoCopy == [st |-> "no", hop |-> NONE, att |-> 0, acc |-> "no", late |-> FALSE]
Held   == [st |-> "h", hop |-> NONE, att |-> 0, acc |-> "no", late |-> FALSE]
Queued(h) == [st |-> "q", hop |-> h, att |-> 0, acc |-> "no", late |-> FALSE]
AllF == [c \in Nodes |-> FALSE]

TypeOK ==
    /\ alive \in [Nodes -> BOOLEAN]
    /\ rank \in [Nodes -> 0..INF] /\ pref \in [Nodes -> Nodes \cup {NONE}]
    /\ low \in [Nodes -> 0..MaxRank \cup {NONE}]
    /\ hold \in [Nodes -> BOOLEAN] /\ poisoned \in [Nodes -> BOOLEAN]
    /\ toSend \in [Nodes -> 0..2]
    /\ view \in [Nodes -> [Nodes -> 0..INF \cup {NONE}]]
    /\ fresh \in [Nodes -> [Nodes -> BOOLEAN]] /\ dropped \in [Nodes -> [Nodes -> BOOLEAN]]
    /\ ver \in [Nodes -> Vers] /\ vview \in [Nodes -> [Nodes -> Vers]]
    /\ behind \in [Nodes -> BOOLEAN] /\ sol \in [Nodes -> BOOLEAN] /\ owe \in [Nodes -> BOOLEAN]
    /\ win \in [Nodes -> BOOLEAN] /\ wh \in [Nodes -> [Nodes -> BOOLEAN]]
    /\ rj \in [Nodes -> 0..INF \cup {NONE}] /\ gated \in BOOLEAN
    /\ lost \in 0..MaxLoss /\ consec \in [Nodes -> [Nodes -> 0..MaxConsec]]
    /\ sub \in [Msgs -> BOOLEAN] /\ cp \in [Msgs -> [Nodes -> Copies]]
    /\ giver \in [Msgs -> [Nodes -> Nodes \cup {NONE}]]
    /\ delivered \in [Msgs -> BOOLEAN]
    /\ err \in [Msgs -> {"none", "sent", "up", "dir", "upd", "hl", "recv", "drop", "lost"}]
    /\ errFrom \in [Msgs -> Nodes \cup {NONE}]
    /\ loops \in 0..LoopCap /\ rl \in BOOLEAN /\ rerr \in BOOLEAN /\ xv \in BOOLEAN
    /\ dc \in [Nodes -> [Nodes -> 0..Rise]] /\ rises \in 0..Rise
    /\ air \in [Nodes -> 0..INF] /\ inc \in [Nodes -> BOOLEAN]
    /\ cut \in BOOLEAN /\ rfail \in [Nodes -> [Nodes -> 0..Lim]]
    /\ kp \in [Nodes -> Nodes \cup {NONE}]
    /\ pb \in [Nodes -> {"none", "exp", "no"}]
    /\ sq \in [Nodes -> 0..MaxSeq] /\ sv \in [Nodes -> [Nodes -> 0..MaxSeq]] /\ fl \in [Nodes -> BOOLEAN]

(***************************************************************************)
(* Chains of preferred parents (dead nodes have none).                     *)
(***************************************************************************)
LiveP(P) == [n \in Nodes |-> IF alive[n] THEN P[n] ELSE NONE]

RECURSIVE Climb(_, _, _)
Climb(n, P, k) == IF k = 0 \/ n = NONE THEN n ELSE Climb(P[n], P, k - 1)

InCycle(n, P) == \E k \in 1..Cardinality(Nodes) : Climb(n, P, k) = n
Cycle(P) == \E n \in Nodes : P[n] # NONE /\ InCycle(n, P)

(***************************************************************************)
(* Death of the link CutChild - CutParent (Cut): a frame of s is not      *)
(* heard by k (Severed), outside the loss bounds; the dead link carries no *)
(* route either way (LinkUp). After LimOf(c) failed samples of k towards c *)
(* (Elig: after the cut, of CutChild towards CutParent only, for "none";   *)
(* consecutive where judged by reachability), k's link to c is ineligible  *)
(* (Inel).                                                                 *)
(***************************************************************************)
CutPair(a, b) == {a, b} = {CutChild, CutParent}
Severed(s, k) == cut /\ IF Cut \in {"up", "relayup"} THEN s = CutChild /\ k = CutParent
                        ELSE CutPair(s, k)
LinkUp(a, b) == b \in Nbr(a) /\ ~(cut /\ CutPair(a, b))
Inel(k, c) == rfail[k][c] >= LimOf(c)
\* The node c or k's link to it is dead.
LinkDead(k, c) == ~alive[c] \/ (cut /\ CutPair(k, c))

\* A failed sample of k towards c (saturated); an acknowledgement of c heard by k
\* (judged by reachability: the run of consecutive failures ends; otherwise nothing).
Fail(k, c) == IF rfail[k][c] < LimOf(c) THEN [rfail EXCEPT ![k][c] = rfail[k][c] + 1] ELSE rfail
Acked(k, c) == IF ByReach(c) THEN [rfail EXCEPT ![k][c] = 0] ELSE rfail

\* n is attached through a chain of preferred parents to the root, over live links.
RECURSIVE ToRoot(_, _)
ToRoot(n, k) == n = Root \/ (k > 0 /\ alive[n] /\ pref[n] # NONE /\ LinkUp(n, pref[n])
                             /\ ToRoot(pref[n], k - 1))
Connected(n) == ToRoot(n, Cardinality(Nodes))

\* n is connected to the root in the graph of the live nodes and live links.
RECURSIVE Reach(_, _)
Reach(S, k) == IF k = 0 THEN S
               ELSE Reach(S \cup {m \in Nodes : alive[m] /\ \E x \in S : LinkUp(x, m)}, k - 1)
GraphConnected(n) == n \in Reach({Root}, Cardinality(Nodes))

(***************************************************************************)
(* Routing records: the state a selection reads (R, without event flags)  *)
(* and writes (with det: detached, chg: preferred parent changed, att:     *)
(* attached from rank 255).                                                *)
(***************************************************************************)
Rec(k) == [rank |-> rank[k], pref |-> pref[k], low |-> low[k], hold |-> hold[k],
           poisoned |-> poisoned[k], toSend |-> toSend[k], ver |-> ver[k], behind |-> behind[k],
           win |-> win[k], sq |-> sq[k]]

KeepR(R) == [rank |-> R.rank, pref |-> R.pref, low |-> R.low, hold |-> R.hold,
             poisoned |-> R.poisoned, toSend |-> R.toSend, ver |-> R.ver, behind |-> R.behind,
             win |-> R.win, sq |-> R.sq, det |-> FALSE, chg |-> FALSE, att |-> FALSE]

Keep(k) == KeepR(Rec(k))

(***************************************************************************)
(* Parent selection (parents.py Parents._select).                          *)
(* Candidate (parents.py Parents.candidate_cost): a neighbour of the       *)
(* node's version (n.version != version) with a finite rank strictly below *)
(* the threshold of Thr, ThrR (the code: L, n.rank >= lowest; with Seq     *)
(* "babel" feasible against the sequence and L, kept across a detach,      *)
(* Feasible; under Seq "none" any finite rank when detached; Follow: the   *)
(* preferred parent at any finite rank), heard within the silence limit    *)
(* (an entry), heard after the poison while detached (n.heard <=           *)
(* self.poisoned_at), not dropped after failed attempts (self._dropped),   *)
(* through an eligible link (n.eligible; Cut: not made ineligible by its   *)
(* death), whose path cost is within the bound min(254, L + 56)            *)
(* (parents.py Parents.bound). Behind "keep": the preferred parent moved   *)
(* to a newer version, heard at a finite rank and not dropped, at the      *)
(* node's own rank.                                                        *)
(***************************************************************************)
BoundR(R) == IF R.low = NONE THEN MaxRank
             ELSE IF R.low + MaxInc < MaxRank THEN R.low + MaxInc ELSE MaxRank
Bound(k) == BoundR(Rec(k))

\* Rank threshold of the candidates other than the preferred parent (INF when detached;
\* "minair": once the poison is on air, before which the hold selects nothing).
ThrR(k, R) ==
    CASE Thr = "rank"   -> R.rank
      [] Thr = "low"    -> IF R.low = NONE THEN R.rank ELSE R.low
      [] Thr = "air"    -> IF R.rank = INF THEN INF ELSE air[k]
      [] Thr = "minair" -> IF air[k] < R.rank THEN air[k] ELSE R.rank

\* Seq "babel": c's root sequence, as k heard it last, is newer than k's own.
Newer(k, c, SV, R) == Seq = "babel" /\ SV[k][c] > R.sq

\* The rank test of a candidate other than the preferred parent. Seq "babel" (the
\* feasibility condition of Babel): a newer root sequence at any rank, or the same
\* sequence and a rank below L (kept across a detach); never an older sequence.
Feasible(k, c, v, SV, R) ==
    IF Seq = "babel" THEN Newer(k, c, SV, R) \/ (SV[k][c] = R.sq /\ v < ThrR(k, R))
    ELSE v < ThrR(k, R)

CandCost(k, c, V, VV, Dr, Fr, SV, R) ==
    LET v == V[k][c] IN
    IF v = NONE \/ v = INF \/ Dr[k][c] \/ Inel(k, c) THEN NONE
    ELSE IF VV[k][c] = R.ver
    THEN IF /\ \/ Feasible(k, c, v, SV, R)
               \/ Follow /\ c = R.pref
            /\ ~R.poisoned \/ Fr[k][c]
            \* a newer sequence restarts L: the bound is the rank limit
            /\ v + LCost(k, c) <= IF Newer(k, c, SV, R) THEN MaxRank ELSE BoundR(R)
         THEN v + LCost(k, c) ELSE NONE
    ELSE IF Behind = "keep" /\ R.behind /\ c = R.pref /\ VV[k][c] > R.ver
    THEN R.rank
    ELSE NONE

\* Selection at k from views V, VV, drops Dr, fresh flags Fr, sequence views SV, k's
\* record R (hold not tested). The node holds the root sequence of its preferred parent
\* (as heard last, when newer than its own); with Seq "babel" a newer one restarts L,
\* and a detach keeps L and the sequence.
SelCore(k, V, VV, Dr, Fr, SV, R) ==
    LET cf == [c \in Nbr(k) |-> CandCost(k, c, V, VV, Dr, Fr, SV, R)]
        C == {c \in Nbr(k) : cf[c] # NONE}
    IN  IF C = {}
        THEN IF rank[k] = INF THEN KeepR(R)
             ELSE \* Detach (parents.py Parents._detach; dodag.py Dodag._poison):
                  \* rank 255, L and set forgotten, hold.
                  [rank |-> INF, pref |-> NONE, low |-> IF Seq = "babel" THEN R.low ELSE NONE,
                   hold |-> TRUE,
                   poisoned |-> TRUE, toSend |-> Poisons, ver |-> R.ver, behind |-> FALSE,
                   win |-> FALSE, sq |-> R.sq, det |-> TRUE, chg |-> TRUE, att |-> FALSE]
        ELSE LET lowest == Min({cf[c] : c \in C})
                 best == Min({c \in C : cf[c] = lowest})
                 \* the preferred parent stays unless beaten by the threshold
                 \* (parents.py Parents._choose)
                 ch == IF R.pref \in C /\ cf[R.pref] - cf[best] < SwitchThr
                       THEN R.pref ELSE best
                 r == cf[ch]
                 adv == SV[k][ch] > R.sq                 \* the parent's sequence is newer
             IN  [rank |-> r, pref |-> ch,
                  low |-> IF Seq = "babel" /\ adv THEN r
                          ELSE IF R.low = NONE \/ r < R.low THEN r ELSE R.low, \* parents.py Parents._take_sequence
                  hold |-> FALSE, poisoned |-> FALSE, toSend |-> 0,          \* parents.py Parents._take_rank
                  ver |-> R.ver, behind |-> R.behind, win |-> R.win,
                  sq |-> IF adv THEN SV[k][ch] ELSE R.sq,
                  det |-> FALSE, chg |-> ch # pref[k], att |-> rank[k] = INF]

\* Selection after an event at k: nothing during the hold (parents.py Parents._gates);
\* the root selects nothing; Behind "detach": nothing while behind (code since removed); Rejoin
\* "window", "window_rejoin": a detached node selects nothing in its answer window.
InWindow(R) == Rejoin # "first" /\ R.win /\ R.rank = INF

Sel(k, V, VV, Dr, Fr, SV, R) ==
    IF k = Root \/ R.hold \/ InWindow(R) \/ (Behind = "detach" /\ R.behind) THEN KeepR(R)
    ELSE SelCore(k, V, VV, Dr, Fr, SV, R)

\* Selection after a class 1 drop (parents.py Parents.next_parent: recompute called
\* directly, not through the paused Dodag step).
SelDrop(k, V, VV, Dr, Fr, SV, R) ==
    IF k = Root \/ R.hold \/ InWindow(R) THEN KeepR(R) ELSE SelCore(k, V, VV, Dr, Fr, SV, R)

\* LateAck = "accept": a copy keeps its late acknowledgement whatever happens to
\* it (Reliable keeps the counters of the transmissions while the message is
\* queued); a waiting copy held with the root's acknowledgement on its way now
\* expects it late. Identity otherwise (late is always FALSE).
WithLate(c2, c) ==
    [c2 EXCEPT !.late = c.late \/ (LateAck = "accept" /\ c.st = "p" /\ c.hop = Root
                                   /\ c.acc = "exp" /\ c2.st # "p")]

(***************************************************************************)
(* Effect of a selection on the queued copies of the node                  *)
(* (routing.py Routing._changed): after a parent change the copies not     *)
(* waiting follow the new parent with fresh attempts                       *)
(* (txqueue.py TxQueue.redirect); after a detach they are held             *)
(* (reliable.py Reliable.hold). Waiting copies keep their next hop.        *)
(***************************************************************************)
ReshapeCore(c, S) ==
    IF c.st = "q" /\ S.det THEN Held
    \* "frame" (the code since fix 3): waiting copies are held too, not retried
    \* towards the former parent (routing.py _changed, select(_upward, True))
    ELSE IF c.st = "p" /\ S.det /\ Acks = "frame" THEN Held
    ELSE IF c.st = "q" /\ S.chg /\ S.pref # NONE /\ c.hop # S.pref THEN Queued(S.pref)
    ELSE c

Reshape(c, S) == WithLate(ReshapeCore(c, S), c)

(***************************************************************************)
(* Committing the new routing state S (one record per node) with views V, *)
(* VV, drops Dr, fresh flags Fr (rows of detaching or attaching nodes      *)
(* cleared: poisoned_at = now, parents.py Parents._detach; cleared at      *)
(* attach, parents.py Parents._take_rank), owed DODAG information OW,      *)
(* solicitations SO, and the ghost variables; s, H: the sender of the      *)
(* frame of this step and the nodes that heard it (NONE, {}: no frame).    *)
(* Answer window (Best): wh records the nodes heard in the window, rj the  *)
(* rank taken at a rejoin in it; both restart when the window opens. The   *)
(* sender's frame carries its rank (air, TrackAir); inc (IncAdv): a rank   *)
(* increase not yet on air. G: the ghost gated after the step (Effect).    *)
(***************************************************************************)
CommitH(S, V, VV, Dr, Fr, OW, SO, SV, s, H, G) ==
    LET NP == [k \in Nodes |-> S[k].pref]
    IN  /\ sq' = [k \in Nodes |-> S[k].sq]
        /\ sv' = SV
        \* Seq "babel": a detach makes the node ungrounded; a newer root sequence of its
        \* (new) preferred parent grounds it again.
        /\ fl' = [k \in Nodes |-> (fl[k] \/ (Seq = "babel" /\ S[k].det)) /\ ~(S[k].sq > sq[k])]
        /\ air' = IF TrackAir /\ s # NONE THEN [air EXCEPT ![s] = rank[s]] ELSE air
        /\ inc' = IF ~IncAdv THEN inc
                  ELSE [k \in Nodes |-> k # s /\ S[k].rank # INF /\ (inc[k] \/ S[k].rank > rank[k])]
        /\ UNCHANGED <<dc, rises>>
        /\ win' = [k \in Nodes |-> S[k].win]
        /\ wh' = IF ~Best THEN wh
                 ELSE [k \in Nodes |-> IF ~S[k].win \/ ~win[k] THEN AllF
                                       ELSE IF k \in H THEN [wh[k] EXCEPT ![s] = TRUE]
                                       ELSE wh[k]]
        /\ rj' = IF ~Best THEN rj
                 ELSE [k \in Nodes |-> IF S[k].win /\ ~win[k] THEN NONE
                                       ELSE IF S[k].att THEN S[k].rank
                                       ELSE IF S[k].det THEN NONE ELSE rj[k]]
        /\ gated' = G
        /\ rank' = [k \in Nodes |-> S[k].rank]
        /\ pref' = NP
        /\ low' = [k \in Nodes |-> S[k].low]
        /\ hold' = [k \in Nodes |-> S[k].hold]
        /\ poisoned' = [k \in Nodes |-> S[k].poisoned]
        /\ toSend' = [k \in Nodes |-> S[k].toSend]
        /\ ver' = [k \in Nodes |-> S[k].ver]
        /\ behind' = [k \in Nodes |-> S[k].behind]
        /\ view' = V
        /\ vview' = VV
        /\ dropped' = Dr
        /\ fresh' = [k \in Nodes |-> IF ~S[k].poisoned \/ S[k].det THEN AllF ELSE Fr[k]]
        /\ owe' = OW
        /\ sol' = SO
        /\ loops' = IF Ghosts /\ loops < LoopCap /\ Cycle(LiveP(NP)) /\ ~Cycle(LiveP(pref))
                    THEN loops + 1 ELSE loops
        /\ rl' = (rl \/ \E k \in Nodes : S[k].att /\ InCycle(k, LiveP(NP)))

Commit(S, V, VV, Dr, Fr, OW, SO) == CommitH(S, V, VV, Dr, Fr, OW, SO, sv, NONE, {}, gated)

\* Owed information and solicitations after a step without frame: dropped when detached
\* (Trickle stopped) or no longer behind.
OwKeep(S) == [k \in Nodes |-> owe[k] /\ S[k].rank # INF]
SoKeep(S) == [k \in Nodes |-> sol[k] /\ S[k].behind]

(***************************************************************************)
(* A frame of s, with header rank rank[s] and version ver[s], carrying a   *)
(* DODAG information (dio) or not, an Announce of s (ann: a solicitation  *)
(* when s is behind) or not, heard by H. Receivers update their entry of  *)
(* s (neighbours.py NeighbourTable.heard: rank, version, a new counter     *)
(* clears a drop, parents.py Parents._prune), react to its version         *)
(* (dodag.py Dodag._heard, Dodag._on_info) and select again                *)
(* (dodag.py Dodag._routing), or adopt its version                         *)
(* (parents.py Parents.on_new_version). SS: the sender's own routing       *)
(* record after the frame, SF its fresh row. sc: the frame carries the     *)
(* sender's root sequence (presence, DODAG information: the frames of      *)
(* Announce and HoldEnd; not data nor acknowledgement frames).             *)
(***************************************************************************)
Receivers(s) == {k \in Nbr(s) : alive[k] /\ ~Severed(s, k)}

LossOK(s, L, extra) ==
    /\ Cardinality(L) + extra <= MaxLoss - lost
    /\ \A k \in L : consec[s][k] < MaxConsec

FrameCounters(s, L, H, extra) ==
    /\ lost' = lost + Cardinality(L) + extra
    \* no constraint and no error reading it (Near): not tracked
    /\ consec' = IF MaxConsec >= MaxLoss /\ Errors = "arrive" THEN consec
                 ELSE [consec EXCEPT ![s] = [k \in Nodes |->
                          IF k \in L THEN consec[s][k] + 1
                          ELSE IF k \in H THEN 0 ELSE consec[s][k]]]

Effect(s, H, dio, SS, SF, ann, sc) ==
    LET fin == rank[s] # INF
        vs == ver[s]
        V  == [k \in Nodes |-> IF k \in H THEN [view[k] EXCEPT ![s] = rank[s]] ELSE view[k]]
        SV == IF ~sc THEN sv
              ELSE [k \in Nodes |-> IF k \in H THEN [sv[k] EXCEPT ![s] = sq[s]] ELSE sv[k]]
        VV == IF Versions = 1 \/ ~fin THEN vview
              ELSE [k \in Nodes |-> IF k \in H THEN [vview[k] EXCEPT ![s] = vs] ELSE vview[k]]
        Fr == [k \in Nodes |-> IF k = s THEN SF
                               ELSE IF k \in H /\ poisoned[k] THEN [fresh[k] EXCEPT ![s] = TRUE]
                               ELSE fresh[k]]
        \* k's record on adopting vs (parents.py Parents.on_new_version): no parent, L
        \* forgotten. Rejoin "window", "window_rejoin": a detached node adopting keeps its
        \* rejoin rule (candidates heard after the solicitation, parents.py poisoned_at) and
        \* its answer window.
        New(k) == [rank |-> INF, pref |-> NONE, low |-> NONE, hold |-> FALSE,
                   poisoned |-> Rejoin # "first" /\ rank[k] = INF /\ poisoned[k],
                   toSend |-> 0, ver |-> vs, behind |-> FALSE, win |-> win[k], sq |-> sq[k]]
        \* adoption (dodag.py Dodag._on_info): a newer version when attached, only from its
        \* preferred parent or when a neighbour would be a candidate of the selection after
        \* the adoption, drops ignored (parents.py Parents.adoptable: candidate_cost with
        \* new); any other version when detached (Adopt "fresh": once its hold is over, i.e.
        \* heard after its solicitation)
        adopt(k) == /\ Versions > 1 /\ k # Root /\ dio /\ fin
                    /\ \/ /\ rank[k] # INF /\ vs > ver[k]
                          /\ \/ s = pref[k]
                             \/ \E c \in Nbr(k) :
                                  CandCost(k, c, V, VV, [dropped EXCEPT ![k] = AllF], Fr, SV, New(k))
                                  # NONE
                       \/ rank[k] = INF /\ vs # ver[k] /\ (Adopt = "any" \/ ~hold[k])
        \* behind (dodag.py Dodag._lag), attached nodes only: a newer version not adopted
        \* leaves the node behind; its solicitation, Imin later (Dodag._ask_at), is a frame
        \* of the node like any other (Announce), making its newer neighbours owe their
        \* DODAG information (older)
        newer(k) == Versions > 1 /\ k # Root /\ fin /\ vs > ver[k] /\ rank[k] # INF
        \* Trickle reset with a DODAG information owed (dodag.py Dodag._heard, Dodag._on_info)
        older(k) == Versions > 1 /\ fin /\ vs < ver[k]
        solicit == Versions > 1 /\ ~fin /\ ~SS.hold
        Dr == [k \in Nodes |-> IF k \in H
                               THEN (IF adopt(k) THEN AllF ELSE [dropped[k] EXCEPT ![s] = FALSE])
                               ELSE dropped[k]]
        R(k) == IF adopt(k) THEN New(k) ELSE [Rec(k) EXCEPT !.behind = behind[k] \/ newer(k)]
        \* Rejoin "window_rejoin": an adoption selects at once, window or not.
        SelK(k) == IF adopt(k) /\ Rejoin = "window_rejoin"
                   THEN SelCore(k, V, VV, Dr, Fr, SV, R(k))
                   ELSE Sel(k, V, VV, Dr, Fr, SV, R(k))
        \* TLCEval: computed once (a function constructor is otherwise evaluated at each use)
        S  == TLCEval([k \in Nodes |-> IF k = s THEN SS
                                        ELSE IF k \in H THEN SelK(k)
                                        ELSE Keep(k)])
        OW == [k \in Nodes |->
                 /\ S[k].rank # INF
                 /\ IF k = s THEN owe[k] /\ ~dio
                    ELSE \/ owe[k]
                         \/ k \in H /\ (adopt(k) \/ older(k) \/ solicit)]
        SO == IF Behind = "keep" \/ Versions = 1 THEN sol
              ELSE [k \in Nodes |-> S[k].behind /\ (sol[k] \/ (k = s /\ ann))]
        \* Ghosts: an attached node hears a newer DODAG information and does not adopt
        \* it, held back by the gate (neither from its preferred parent nor with a
        \* candidate in the new version); evaluated with Ghosts only
        held(k) == Versions > 1 /\ k # Root /\ dio /\ fin /\ rank[k] # INF /\ vs > ver[k]
                   /\ ~adopt(k)
        GA == gated \/ (Ghosts /\ \E k \in H : held(k))
    IN  [V |-> V, VV |-> VV, Dr |-> Dr, Fr |-> Fr, S |-> S, OW |-> OW, SO |-> SO, SV |-> SV,
         GA |-> GA]

\* A frame without class 1 message; pr: a presence probe of s towards the root
\* (Probe), whose acknowledgement is then on its way (the root heard it) or not.
HeaderFrameP(s, SS, SF, dio, ann, pr) ==
    \E L \in SUBSET Receivers(s) :
        LET H == Receivers(s) \ L
            E == Effect(s, H, dio, SS, SF, ann, TRUE)
        IN  /\ LossOK(s, L, 0)
            /\ CommitH(E.S, E.V, E.VV, E.Dr, E.Fr, E.OW, E.SO, E.SV, s, H, E.GA)
            /\ FrameCounters(s, L, H, 0)
            /\ cp' = [m \in Msgs |-> [k \in Nodes |-> Reshape(cp[m][k], E.S[k])]]
            /\ pb' = IF pr THEN [pb EXCEPT ![s] = IF Root \in H THEN "exp" ELSE "no"] ELSE pb
            /\ UNCHANGED <<alive, sub, giver, delivered, err, errFrom, rerr, xv, cut, rfail, kp>>

HeaderFrame(s, SS, SF, dio, ann) == HeaderFrameP(s, SS, SF, dio, ann, FALSE)

(***************************************************************************)
(* Announce: a frame of an alive node without class 1 message.             *)
(* - attached nodes and the root: presence (reports.py), Trickle           *)
(*   advertisement with a DODAG information (dodag.py Dodag._advertise),   *)
(*   at once after a rank error (dodag.py Dodag.rank_error), root beacon   *)
(*   (always a DODAG information); with one version, dio is irrelevant     *)
(*   (always FALSE);                                                       *)
(* - detached, in the hold, poison due: the poison                         *)
(*   (dodag.py Dodag._routing);                                            *)
(* - detached after the hold: a solicitation, once per presence period     *)
(*   (dodag.py Dodag._routing). Rank 255 in the header in both cases. With *)
(*   the answer window (Track), it opens one; the window (Imin) closes     *)
(*   before the next solicitation (a presence period later).               *)
(***************************************************************************)
DioSet(s) == IF Versions = 1 \/ rank[s] = INF THEN {FALSE}
             ELSE IF s = Root THEN {TRUE} ELSE BOOLEAN

Announce1(s, dio) ==
    /\ alive[s]
    /\ \/ /\ rank[s] # INF
          /\ HeaderFrame(s, Keep(s), fresh[s], dio, TRUE)
       \/ /\ rank[s] = INF /\ hold[s] /\ toSend[s] > 0 /\ ~dio
          /\ HeaderFrame(s, [Keep(s) EXCEPT !.toSend = toSend[s] - 1], fresh[s], FALSE, TRUE)
       \/ /\ rank[s] = INF /\ ~hold[s] /\ ~dio /\ ~(Track /\ win[s])
          /\ HeaderFrame(s, [Keep(s) EXCEPT !.win = Track], fresh[s], FALSE, TRUE)

Announce(s) == \E dio \in DioSet(s) : Announce1(s, dio)

(***************************************************************************)
(* End of the detach hold (dodag.py Dodag._routing).                       *)
(* - code before fix 5 ("none", "repeat"): select at once among the        *)
(*   neighbours heard after the poison; without candidate, solicit (same   *)
(*   step).                                                                *)
(* - "solicit": solicit first; only neighbours heard after the            *)
(*   solicitation are candidates (no selection in this step); with the     *)
(*   answer window (Track), the solicitation opens it.                     *)
(* The poison and the solicitations wait at most 4 slots (DESYNC_SLOTS),    *)
(* the hold lasts 2 Imin = 64 slots: the hold of s ends after the first     *)
(* poison of each neighbour (the coincidence of a neighbour detaching in   *)
(* the last 4 slots of the hold is left out).                              *)
(***************************************************************************)
HoldEnd(s) ==
    /\ alive[s] /\ hold[s] /\ toSend[s] = 0
    \* timing: a poison leaves within 4 slots of its detach (dodag.py DESYNC_SLOTS,
    \* Dodag._poison), far less than the 2 Imin hold; every neighbour's first poison is out.
    /\ \A k \in Nbr(s) : alive[k] => toSend[k] < Poisons
    /\ LET free == [Keep(s) EXCEPT !.hold = FALSE, !.win = Track]
           S0 == SelCore(s, view, vview, dropped, fresh, sv, Rec(s))
           S == [k \in Nodes |-> IF k = s THEN S0 ELSE Keep(k)]
       IN  IF Fix5 = "solicit"
           THEN HeaderFrame(s, free, AllF, FALSE, TRUE)
           ELSE IF S0.rank # INF
           THEN /\ Commit(S, view, vview, dropped, fresh, OwKeep(S), SoKeep(S))
                /\ cp' = [m \in Msgs |-> [cp[m] EXCEPT ![s] = Reshape(cp[m][s], S0)]]
                /\ UNCHANGED <<alive, lost, consec, sub, giver, delivered, err, errFrom, rerr, xv, linkvars>>
           ELSE HeaderFrame(s, free, fresh[s], FALSE, TRUE)

(***************************************************************************)
(* End of the 2 Imin behind a newer version (Behind "detach",             *)
(* code since removed): after its solicitation (sol) and the              *)
(* answers owed by its newer neighbours (Trickle within Imin), the node   *)
(* selects among the candidates of its own version.                       *)
(***************************************************************************)
BehindEnd(k) ==
    /\ Behind = "detach" /\ Versions > 1
    /\ alive[k] /\ behind[k] /\ sol[k]
    /\ \A s \in Nbr(k) : (alive[s] /\ ver[s] > ver[k]) => ~owe[s]
    /\ LET S0 == SelCore(k, view, vview, dropped, fresh, sv, [Rec(k) EXCEPT !.behind = FALSE])
           S == [x \in Nodes |-> IF x = k THEN S0 ELSE Keep(x)]
       IN  /\ Commit(S, view, vview, dropped, fresh, OwKeep(S), SoKeep(S))
           /\ cp' = [m \in Msgs |-> [cp[m] EXCEPT ![k] = Reshape(cp[m][k], S0)]]
    /\ UNCHANGED <<alive, lost, consec, sub, giver, delivered, err, errFrom, rerr, xv, linkvars>>

(***************************************************************************)
(* Close of the answer window (Rejoin "window", "window_rejoin"), Imin + 8 *)
(* slots after the solicitation went on air (dodag.py WINDOW_SLOTS): a     *)
(* node still detached selects the best candidate heard after the          *)
(* solicitation ending its hold (at a rejoin the switch threshold plays no *)
(* part: the lowest path cost). An event: the answers may come before or   *)
(* after it. Rejoin "first" with Best: the ghost window closes, nothing    *)
(* else.                                                                   *)
(***************************************************************************)
WindowClose(k) ==
    /\ Track /\ alive[k] /\ win[k]
    /\ LET R  == [Rec(k) EXCEPT !.win = FALSE]
           S0 == IF Rejoin # "first" /\ rank[k] = INF
                 THEN SelCore(k, view, vview, dropped, fresh, sv, R) ELSE KeepR(R)
           S  == [x \in Nodes |-> IF x = k THEN S0 ELSE Keep(x)]
       IN  /\ Commit(S, view, vview, dropped, fresh, OwKeep(S), SoKeep(S))
           /\ cp' = [m \in Msgs |-> [cp[m] EXCEPT ![k] = Reshape(cp[m][k], S0)]]
    /\ UNCHANGED <<alive, lost, consec, sub, giver, delivered, err, errFrom, rerr, xv, linkvars>>

\* The root issues a new DODAG version (global repair, dodag.py Dodag.set_version):
\* Trickle reset with its DODAG information owed. The code's root also issues one at its boot,
\* after the newest version heard while it listens (dodag.py Dodag._heard, Dodag._following):
\* a root restart is not modelled.
NewVersion ==
    /\ Versions > 1 /\ ver[Root] < Versions - 1
    /\ ver' = [ver EXCEPT ![Root] = ver[Root] + 1]
    /\ owe' = [owe EXCEPT ![Root] = TRUE]
    /\ UNCHANGED <<alive, rank, pref, low, hold, poisoned, toSend, view, fresh, dropped,
                   vview, behind, sol, win, wh, rj, gated, lost, consec, msgvars, loops, rl,
                   rerr, xv, dc, rises, air, inc, linkvars, sq, sv, fl>>

(***************************************************************************)
(* Silence (parents.py Parents.candidate_cost, dodag.py Dodag._watch): the *)
(* entry of a dead neighbour, or of one whose link to the node is dead     *)
(* (Cut), goes; the node selects again.                                    *)
(***************************************************************************)
Expire(k, c) ==
    /\ alive[k] /\ c \in Nbr(k) /\ (~alive[c] \/ Severed(c, k)) /\ view[k][c] # NONE
    /\ LET V == [view EXCEPT ![k][c] = NONE]
           S == [x \in Nodes |-> IF x = k THEN Sel(k, V, vview, dropped, fresh, sv, Rec(k)) ELSE Keep(x)]
       IN  /\ Commit(S, V, vview, dropped, fresh, OwKeep(S), SoKeep(S))
           /\ cp' = [m \in Msgs |-> [cp[m] EXCEPT ![k] = Reshape(cp[m][k], S[k])]]
    /\ UNCHANGED <<alive, lost, consec, sub, giver, delivered, err, errFrom, rerr, xv, linkvars>>

Die ==
    /\ Victim # Root /\ alive[Victim]
    /\ \A m \in Msgs : cp[m][Victim].st = "no"
    /\ \A m \in Msgs : ~(errFrom[m] = Victim /\ err[m] \in {"up", "dir", "upd", "hl"})
    \* its explicit acknowledgements are out (sent at once)
    /\ \A m \in Msgs, k \in Nodes : ~(cp[m][k].st = "p" /\ cp[m][k].hop = Victim /\ cp[m][k].acc = "exp")
    /\ alive' = [alive EXCEPT ![Victim] = FALSE]
    /\ UNCHANGED <<rank, pref, low, hold, poisoned, toSend, view, fresh, dropped,
                   ver, vview, behind, sol, owe, win, wh, rj, gated, lost, consec, msgvars,
                   loops, rl, rerr, xv, dc, rises, air, inc, linkvars, sq, sv, fl>>

(***************************************************************************)
(* Root sequence (Seq). The root increments its sequence at each beacon   *)
(* (half a presence period), MaxSeq times in the model (no wrap-around;   *)
(* the code compares in serial arithmetic, MESH_DESIGN §9). Seq "none":   *)
(* the sequence is a ghost (what the node would hold), read only by        *)
(* NoStaleRejoin; MaxSeq = 0 in every configuration before this option.   *)
(*                                                                         *)
(* Floating (Seq "babel"): an attached node becomes ungrounded when its    *)
(* sequence has not advanced for the grounding limit G. What the           *)
(* abstraction keeps of that timer: G exceeds the longest gap between two  *)
(* advances at a node that the root's sequence still reaches down its      *)
(* chain of preferred parents (MESH_DESIGN §9), so only a node it no       *)
(* longer reaches floats (Float), at any later moment: a dead or detached  *)
(* node on the chain, or a parent whose frames no longer reach its child   *)
(* (Cut "both"; a dead uplink, Cut "up" or "relayup", still lets the       *)
(* sequence down: no float, its reachability leaves it); a detach makes    *)
(* the node ungrounded as well (CommitH). A newer sequence of its          *)
(* preferred parent grounds it again. An ungrounded node keeps its routing *)
(* state but holds its upward messages (queued ones at once, waiting ones  *)
(* at their timeout, new ones on arrival, explicitly acknowledged) and     *)
(* may fail them (HoldExpire); the hold is counted from the loss of        *)
(* grounding, not renewed at a hand-over (a time bound, outside this       *)
(* untimed model). The floating flag of the frame header (neighbours not  *)
(* taking a floating node as parent, its children floating at once) is a   *)
(* speed-up left out: the model's Float may come at any moment.            *)
(***************************************************************************)
\* MaxSeq >= 2: the root increments without end, the values renormalised. Once the
\* root is at MaxSeq and every sequence that may still be compared (every node's, the
\* views of live nodes other than the root of their neighbours: the root selects no
\* parent, and its view of a node over a dead uplink would hold the root back for ever)
\* is at least 1, all go down by one and the
\* root stays at MaxSeq: the order of every pair is kept, so the step is the root's
\* next increment; a node MaxSeq behind holds it back. Weakly fair then (FairSpec):
\* the root keeps issuing sequences, as its beacons do.
SeqVals == {sq[n] : n \in Nodes}
           \cup UNION {{sv[k][c] : c \in Nbr(k)} : k \in {x \in Nodes \ {Root} : alive[x]}}
Dec(x) == IF x > 0 THEN x - 1 ELSE 0

NewSeq ==
    /\ \/ /\ sq[Root] < MaxSeq
          /\ sq' = [sq EXCEPT ![Root] = sq[Root] + 1]
          /\ UNCHANGED sv
       \/ /\ MaxSeq >= 2 /\ sq[Root] = MaxSeq /\ \A x \in SeqVals : x >= 1
          /\ sq' = [n \in Nodes |-> IF n = Root THEN MaxSeq ELSE Dec(sq[n])]
          /\ sv' = [k \in Nodes |-> [c \in Nodes |-> Dec(sv[k][c])]]
    /\ UNCHANGED <<alive, rank, pref, low, hold, poisoned, toSend, view, fresh, dropped,
                   ver, vview, behind, sol, owe, win, wh, rj, gated, fl, lost, consec, msgvars,
                   loops, rl, rerr, xv, dc, rises, air, inc, linkvars>>

\* The root's sequence reaches n down its chain of preferred parents.
RECURSIVE SeqDown(_, _)
SeqDown(n, k) == n = Root \/ (k > 0 /\ alive[n] /\ pref[n] # NONE /\ ~Severed(pref[n], n)
                              /\ SeqDown(pref[n], k - 1))

Float(n) ==
    /\ Seq = "babel" /\ n # Root /\ alive[n] /\ ~fl[n] /\ rank[n] # INF
    /\ ~SeqDown(n, Cardinality(Nodes))
    /\ fl' = [fl EXCEPT ![n] = TRUE]
    /\ cp' = [m \in Msgs |-> [cp[m] EXCEPT ![n] = IF cp[m][n].st = "q" THEN WithLate(Held, cp[m][n])
                                                 ELSE cp[m][n]]]
    /\ UNCHANGED <<alive, rank, pref, low, hold, poisoned, toSend, view, fresh, dropped,
                   ver, vview, behind, sol, owe, win, wh, rj, gated, sq, sv, lost, consec, sub,
                   giver, delivered, err, errFrom, loops, rl, rerr, xv, dc, rises, air, inc,
                   linkvars>>

\* The link CutChild - CutParent dies (Cut), once, at any moment.
CutLink ==
    /\ Cut # "none" /\ ~cut
    /\ cut' = TRUE
    /\ UNCHANGED <<routing, lost, consec, msgvars, loops, rl, rerr, xv, rfail, kp, pb>>

(***************************************************************************)
(* Link cost rise (Rise): k's estimate of its link to c rises by one       *)
(* hop (failed acknowledgement samples, a falling reception ratio:         *)
(* neighbours.py Neighbour.etx). No selection in this step: the node reads *)
(* the new cost at its next selection, after the next frame it hears       *)
(* (dodag.py Dodag._heard, Dodag._routing).                                *)
(***************************************************************************)
CostUp(k, c) ==
    /\ rises < Rise /\ k # Root /\ alive[k] /\ c \in Nbr(k)
    /\ dc' = [dc EXCEPT ![k][c] = dc[k][c] + 1]
    /\ rises' = rises + 1
    /\ UNCHANGED <<routing0, air, inc, lost, consec, msgvars, loops, rl, rerr, xv, linkvars>>

(***************************************************************************)
(* Class 1.                                                                *)
(***************************************************************************)

\* Submission by the origin (reliable.py Reliable.send_own): queued towards
\* the preferred parent, held without one.
Submit(m) ==
    LET o == Orig(m) IN
    /\ ~sub[m] /\ alive[o]
    /\ sub' = [sub EXCEPT ![m] = TRUE]
    /\ cp' = [cp EXCEPT ![m][o] = IF pref[o] # NONE /\ ~fl[o] THEN Queued(pref[o]) ELSE Held]
    /\ giver' = [giver EXCEPT ![m][o] = o]
    /\ UNCHANGED <<routing, lost, consec, delivered, err, errFrom, loops, rl, rerr, xv, linkvars>>

(***************************************************************************)
(* Transmission of copy m by s to its next hop d                           *)
(* (reliable.py Reliable.sent), in a frame heard by H.                     *)
(* Passive acknowledgements (reliable.py Reliable.overheard): a node k     *)
(* whose copy waits for s ("pas") is acknowledged when it overhears this   *)
(* forward; it is not when it is itself the destination (overheard is      *)
(* called only for frames to other nodes, link.py LinkEngine._receive) nor *)
(* when it loses the frame: it then waits for its timeout. The owed        *)
(* explicit acknowledgement of s is cancelled by the forward               *)
(* (reliable.py Reliable.sent).                                            *)
(* At d (link.py LinkEngine._receive):                                     *)
(* - data-path validation (routing.py Routing.inconsistent): the sender's  *)
(*   rank, of d's version, not above d's finite rank is a rank error       *)
(*   (counted, Trickle reset, advertisement at once); class 1 is forwarded *)
(*   anyway (routing.py Routing._forward); a message of another version is *)
(*   not validated and is forwarded;                                       *)
(* - a duplicate (the duplicate cache, rel.duplicate, or an own message,   *)
(*   routing.py Routing._forward) is acknowledged and dropped; Fix3        *)
(*   "retake": kept as held when it came from another node than the first  *)
(*   sender (an own message: from anyone); Fix3 "custody": dropped only    *)
(*   while d holds a copy, otherwise taken as new; Fix3 "refined": a copy  *)
(*   of d waiting for the acknowledgement of s does not count as held      *)
(*   (reliable.py Reliable.holding with source);                           *)
(* - otherwise recorded (rel.remember) and queued towards d's preferred    *)
(*   parent after this frame's selection, or held                          *)
(*   (link.py LinkEngine.forward, routing.py Routing._changed);            *)
(* - at the root: delivered (duplicates filtered by its cache).           *)
(* Acknowledgement: explicit for a duplicate, a message held or delivered *)
(* (link.py LinkEngine._receive; the root's batching delay is part of the  *)
(* timeout): Acks "atomic": at once, unless lost (ackLost); Acks "frame":  *)
(* a later frame of d ("exp", AckFrame), which may come before or after    *)
(* other frames of d, or be lost. Passive ("pas") for a message queued by  *)
(* a relay that had a route (link.py LinkEngine.forward).                  *)
(* Elig "reachall": a passive acknowledgement heard by k ends k's run of  *)
(* failed samples towards s (the forward is an acknowledgement of s); a    *)
(* lost one is a failed sample at k's timeout.                             *)
(***************************************************************************)
Dup(m, d, s) ==
    CASE Fix3 = "none"    -> giver[m][d] # NONE
      [] Fix3 = "retake"  -> giver[m][d] = s
      [] OTHER            -> FALSE                  \* custody: decided below

SendData(s, m) ==
    /\ alive[s] /\ cp[m][s].st = "q" /\ ~fl[s]
    /\ LET d == cp[m][s].hop IN
       \E L \in SUBSET Receivers(s), ackLost \in (IF Acks = "atomic" THEN BOOLEAN ELSE {FALSE}) :
         LET H  == Receivers(s) \ L
             got == d \in H
             extra == IF ackLost THEN 1 ELSE 0
             E  == Effect(s, H, FALSE, Keep(s), fresh[s], FALSE, FALSE)
             S  == E.S
             \* passive acknowledgements of the copies waiting for s
             waits(k) == cp[m][k].st = "p" /\ cp[m][k].acc = "pas" /\ cp[m][k].hop = s
             C1 == [k \in Nodes |-> IF k # s /\ waits(k)
                                    THEN (IF k \in H /\ k # d THEN NoCopy
                                          ELSE [cp[m][k] EXCEPT !.acc = "no"])
                                    ELSE cp[m][k]]
             incons == got /\ d # Root /\ rank[d] # INF /\ ver[s] = ver[d] /\ rank[s] <= rank[d]
             old  == C1[d]
             seen == giver[m][d] # NONE
             \* an ungrounded node (Seq "babel") holds what it takes, as a node without route
             take == IF S[d].pref # NONE /\ ~fl[d] THEN Queued(S[d].pref) ELSE Held
             \* outcome at d: "dup" (acknowledged, dropped), "new", "retake"
             out  == CASE d = Root -> "root"
                       [] Fix3 = "custody" -> IF old.st # "no" THEN "dup" ELSE "new"
                       [] Fix3 = "refined" ->
                             \* a copy waiting for s's acknowledgement is not held
                             IF old.st = "no" \/ (old.st = "p" /\ old.hop = s) THEN "new" ELSE "dup"
                       [] ~seen -> "new"
                       [] Dup(m, d, s) -> "dup"
                       [] Fix3 = "retake" -> "retake"
                       [] OTHER -> "dup"
             atD  == CASE out = "new"    -> take
                       [] out = "retake" -> Held
                       [] OTHER          -> Reshape(old, S[d])
             \* QUEUED: acknowledged by the forward; a duplicate taken again is
             \* acknowledged explicitly (link.py of the fix: "if dup or outcome != QUEUED")
             passive == out = "new" /\ ~seen /\ pref[d] # NONE /\ ~fl[d]
             mine == [st |-> "p", hop |-> d, att |-> cp[m][s].att + 1,
                      acc |-> IF ~got THEN "no" ELSE IF passive THEN "pas"
                              ELSE IF Acks = "frame" THEN "exp" ELSE "no",
                      late |-> cp[m][s].late]
             released == Acks = "atomic" /\ got /\ ~passive /\ ~ackLost
         IN  /\ ackLost => (got /\ ~passive)
             /\ LossOK(s, L, extra)
             /\ CommitH(S, E.V, E.VV, E.Dr, E.Fr, E.OW, E.SO, E.SV, s, H, E.GA)
             /\ FrameCounters(s, L, H, extra)
             /\ cp' = [mm \in Msgs |-> [k \in Nodes |->
                          IF mm = m /\ k = s THEN (IF released THEN NoCopy ELSE mine)
                          ELSE IF mm = m /\ k = d /\ got THEN atD
                          ELSE IF mm = m THEN Reshape(C1[k], S[k])
                          ELSE Reshape(cp[mm][k], S[k])]]
             /\ giver' = IF got /\ ~seen /\ d # Root
                         THEN [giver EXCEPT ![m][d] = IF Fix3 = "retake" THEN s ELSE d]
                         ELSE giver
             /\ delivered' = IF got /\ d = Root THEN [delivered EXCEPT ![m] = TRUE] ELSE delivered
             /\ rerr' = (rerr \/ (Ghosts /\ incons))
             /\ xv' = (xv \/ (Ghosts /\ got /\ ver[s] # ver[d]))
             /\ rfail' = IF ~ByReach(s) THEN rfail
                         ELSE [k \in Nodes |-> IF k # s /\ k # d /\ k \in H /\ waits(k)
                                               THEN [rfail[k] EXCEPT ![s] = 0] ELSE rfail[k]]
             /\ UNCHANGED <<alive, sub, err, errFrom, cut, kp, pb>>

\* An acknowledgement frame of h to k about m (Acks = "frame"): lost by k (k's
\* copy becomes NC), or heard (the copy goes; k selects again). On a dead link
\* it is lost, outside the loss bounds.
AckLost(h, k) == IF Severed(h, k) THEN {TRUE} ELSE BOOLEAN

AckOnAir(h, k, m, lostIt, NC) ==
    IF lostIt
    THEN /\ IF Severed(h, k) THEN UNCHANGED <<lost, consec>>
            ELSE LossOK(h, {k}, 0) /\ FrameCounters(h, {k}, {}, 0)
         \* a frame of h on air, lost by its destination
         /\ air' = IF TrackAir THEN [air EXCEPT ![h] = rank[h]] ELSE air
         /\ inc' = [inc EXCEPT ![h] = FALSE]
         /\ cp' = [cp EXCEPT ![m][k] = NC]
         /\ UNCHANGED <<routing0, dc, rises, loops, rl>>
    ELSE LET E == Effect(h, {k}, FALSE, Keep(h), fresh[h], FALSE, FALSE)
         IN  /\ CommitH(E.S, E.V, E.VV, E.Dr, E.Fr, E.OW, E.SO, E.SV, h, {k}, E.GA)
             /\ FrameCounters(h, {}, {k}, 0)
             /\ cp' = [mm \in Msgs |-> [cp[mm] EXCEPT ![k] =
                          IF mm = m THEN NoCopy ELSE Reshape(cp[mm][k], E.S[k])]]

(***************************************************************************)
(* Explicit acknowledgement of k's waiting copy by its hop h: "exp" (the  *)
(* duplicate, held or delivered case), or owed by a relay that has not     *)
(* forwarded within half a timeout (reliable.py Reliable.owe,              *)
(* Reliable.tick: queue, duty cycle, the copy held after a detach). It may *)
(* be lost (then k times out). Acks "atomic": owed acknowledgements only,  *)
(* and they carry no rank. Acks "frame": the acknowledgement is a frame of *)
(* h heard by k: it updates k's entry of h (rank 255 if h is detached; its *)
(* version) and k selects again (other neighbours overhearing it are not   *)
(* modelled). Elig: an acknowledgement of h heard ends k's run of failed   *)
(* samples towards h where that link is judged by reachability (the root   *)
(* for "reach", "reachetx"; any h for "reachall"); a lost one is a failed  *)
(* sample at the timeout.                                                  *)
(***************************************************************************)
AckFrame(k, m) ==
    /\ alive[k] /\ cp[m][k].st = "p"
    /\ LET c == cp[m][k]
           h == c.hop
       IN  /\ alive[h]
           /\ \/ c.acc = "exp"
              \/ c.acc = "pas" /\ cp[m][h].st \in {"q", "h"}
           /\ \E lostIt \in AckLost(h, k) :
                /\ rfail' = IF ~lostIt THEN Acked(k, h) ELSE rfail
                /\ IF Acks = "atomic"
                   THEN IF lostIt
                        THEN /\ lost < MaxLoss /\ lost' = lost + 1 /\ UNCHANGED <<consec, air, inc>>
                             /\ cp' = [cp EXCEPT ![m][k] = [c EXCEPT !.acc = "no"]]
                             /\ UNCHANGED <<routing0, dc, rises, loops, rl>>
                        ELSE /\ cp' = [cp EXCEPT ![m][k] = NoCopy]
                             /\ UNCHANGED <<routing, lost, consec, loops, rl>>
                   ELSE AckOnAir(h, k, m, lostIt, [c EXCEPT !.acc = "no"])
    /\ UNCHANGED <<alive, sub, giver, delivered, err, errFrom, rerr, xv, cut, kp, pb>>

(***************************************************************************)
(* Late root acknowledgement (LateAck = "accept", Reliable.on_ack): the    *)
(* root's acknowledgement of an earlier transmission of k's copy comes,    *)
(* whatever the copy's state (queued for its retry, waiting for the        *)
(* retry's acknowledgement, held), and removes it; or it is lost. Elig     *)
(* "etx", "reach": heard, it ends k's run of failed samples ("reach");     *)
(* lost, the earlier transmission is a failed sample (decided now).        *)
(***************************************************************************)
LateAckFrame(k, m) ==
    /\ LateAck = "accept" /\ alive[k] /\ cp[m][k].late
    /\ \E lostIt \in AckLost(Root, k) :
         /\ rfail' = IF ~lostIt THEN Acked(k, Root)
                     ELSE IF Elig = "none" THEN rfail ELSE Fail(k, Root)
         /\ AckOnAir(Root, k, m, lostIt, [cp[m][k] EXCEPT !.late = FALSE])
    /\ UNCHANGED <<alive, sub, giver, delivered, err, errFrom, rerr, xv, cut, kp, pb>>

(***************************************************************************)
(* Presence probe of the link to the root (Probe = "presence"; "none":    *)
(* the code before, every configuration before this option). A root child *)
(* sends its presence to the root, a frame without class 1 message        *)
(* (reports.py Reporter._sent); the root acknowledges it (link.py         *)
(* _receive, an entry of its batch, reliable.py acknowledge with lazy:    *)
(* sent with its next acknowledgement frame or beacon). The presence is   *)
(* one sample of the root link: heard by the root, the acknowledgement is *)
(* on its way ("exp") and comes as a frame of the root heard by the node  *)
(* (it ends the run of failed samples, Elig "reach") or is lost (a failed *)
(* sample); lost at the root, or over a dead uplink, the failure comes    *)
(* at the deadline ("no", ProbeTimeout). What the abstraction keeps of    *)
(* the timers: the acknowledgement (at the latest with the root's next    *)
(* beacon, half a period) or the failure comes before the node's next     *)
(* presence (a period later): one probe at a time. A presence is one      *)
(* frame of the node among its others (Announce); its probe is weakly     *)
(* fair, as the presence period. Elig "none": only a failure of CutChild  *)
(* towards the root after the cut counts, as for Timeout. Each failed     *)
(* sample on a live link costs one loss (the presence lost at the root,   *)
(* or the root's acknowledgement lost at the node), so UNREACH = MaxLoss  *)
(* + 1 still keeps a live root link reachable.                            *)
(***************************************************************************)
ProbeCounted(k) == IF Elig = "none" THEN cut /\ k = CutChild /\ CutParent = Root ELSE TRUE

Presence(s) ==
    /\ Probe = "presence" /\ s # Root /\ alive[s]
    /\ rank[s] # INF /\ pref[s] = Root /\ pb[s] = "none"
    /\ HeaderFrameP(s, Keep(s), fresh[s], FALSE, TRUE, TRUE)

\* The root's acknowledgement of k's presence: a frame of the root heard by k, or lost.
ProbeAnswer(k) ==
    /\ alive[k] /\ pb[k] = "exp"
    /\ pb' = [pb EXCEPT ![k] = "none"]
    /\ \E lostIt \in AckLost(Root, k) :
         /\ rfail' = IF ~lostIt THEN Acked(k, Root)
                     ELSE IF ProbeCounted(k) THEN Fail(k, Root) ELSE rfail
         /\ IF lostIt
            THEN /\ IF Severed(Root, k) THEN UNCHANGED <<lost, consec>>
                    ELSE LossOK(Root, {k}, 0) /\ FrameCounters(Root, {k}, {}, 0)
                 /\ air' = IF TrackAir THEN [air EXCEPT ![Root] = rank[Root]] ELSE air
                 /\ inc' = [inc EXCEPT ![Root] = FALSE]
                 /\ UNCHANGED <<routing0, dc, rises, loops, rl, cp>>
            ELSE LET E == Effect(Root, {k}, FALSE, Keep(Root), fresh[Root], FALSE, FALSE)
                 IN  /\ CommitH(E.S, E.V, E.VV, E.Dr, E.Fr, E.OW, E.SO, E.SV, Root, {k}, E.GA)
                     /\ FrameCounters(Root, {}, {k}, 0)
                     /\ cp' = [m \in Msgs |-> [cp[m] EXCEPT ![k] = Reshape(cp[m][k], E.S[k])]]
    /\ UNCHANGED <<alive, sub, giver, delivered, err, errFrom, rerr, xv, cut, kp>>

\* No acknowledgement on its way: the failed sample at the deadline.
ProbeTimeout(k) ==
    /\ alive[k] /\ pb[k] = "no"
    /\ pb' = [pb EXCEPT ![k] = "none"]
    /\ rfail' = IF ProbeCounted(k) THEN Fail(k, Root) ELSE rfail
    /\ UNCHANGED <<routing, lost, consec, msgvars, loops, rl, rerr, xv, cut, kp>>

\* Enabled in disjoint states of pb[k]: weak fairness of the disjunction is that of each.
ProbeStep(k) == ProbeAnswer(k) \/ ProbeTimeout(k)

(***************************************************************************)
(* Timeout (reliable.py Reliable._timeout): fewer than 3 attempts: retried *)
(* towards the same hop (txqueue.py TxQueue.retry); else the hop is        *)
(* dropped (reliable.py Reliable._exhausted;                               *)
(* parents.py Parents.next_parent), the node selects again, and the copy   *)
(* goes to the new preferred parent with fresh attempts, or is held (HOLD) *)
(* when there is none or it is the same.                                   *)
(* Towards the root (LateAck): "ignore", also while the root's             *)
(* acknowledgement is on its way, which is lost to the copy; "accept",     *)
(* also while it is on its way before the last attempt (it becomes late),  *)
(* never while a late one is expected (it comes within one root timeout),  *)
(* and the drop only once the last attempt's acknowledgement is out.       *)
(* Exhaust "keeproot", "keeplast", "keepboth": no drop while the hop is   *)
(* kept (KeepHop), the copy is queued towards it again with fresh          *)
(* attempts. The keep is decided at each exhaustion, from the state of    *)
(* that moment: a candidate heard since makes the next exhaustion drop the *)
(* hop. Elig "none": after a dead link (Cut), each timeout of CutChild     *)
(* towards CutParent is a failed sample (rfail); "etx", "reach": each      *)
(* timeout towards the root with no acknowledgement on its way (one        *)
(* becoming late is decided by LateAckFrame; LateAck = "ignore": an        *)
(* ignored one too); "reachetx", "reachall": the same towards any hop.     *)
(***************************************************************************)
\* h is still a candidate of s apart from drops (heard, eligible, of s's version or
\* its kept parent behind a version, within the bound).
Usable(s, h) == CandCost(s, h, view, vview, [dropped EXCEPT ![s][h] = FALSE], fresh, sv, Rec(s)) # NONE

\* h is s's preferred parent, still a candidate apart from drops, and its last
\* candidate: no other neighbour is a candidate (drops included), the drop of h
\* would detach s.
LastCand(s, h) ==
    /\ h = pref[s] /\ Usable(s, h)
    /\ \A c \in Nbr(s) \ {h} : CandCost(s, c, view, vview, dropped, fresh, sv, Rec(s)) = NONE

KeepHop(s, h) ==
    CASE Exhaust = "keeproot" -> h = Root /\ Usable(s, h)
      [] Exhaust = "keeplast" -> LastCand(s, h)
      [] Exhaust = "keepboth" -> (h = Root /\ Usable(s, h)) \/ LastCand(s, h)
      [] OTHER                -> FALSE

Timeout(s, m) ==
    /\ alive[s] /\ cp[m][s].st = "p"
    /\ LET c == cp[m][s]
           h == c.hop
           inflight == c.acc = "exp" /\ h = Root
       IN  /\ \/ c.acc = "no"
              \/ LateAck = "ignore" /\ inflight
              \/ LateAck = "accept" /\ inflight /\ c.att < ATTEMPTS
           /\ ~c.late
           /\ LET failed == IF Elig = "none" THEN cut /\ s = CutChild /\ h = CutParent
                            ELSE Counted(h) /\ (c.acc = "no" \/ (LateAck = "ignore" /\ inflight))
              IN  rfail' = IF failed THEN Fail(s, h) ELSE rfail
           \* an ungrounded node (Seq "babel") holds the copy: no retry, no drop
           /\ IF fl[s]
              THEN /\ cp' = [cp EXCEPT ![m][s] = [Held EXCEPT !.late = LateAck = "accept" /\ inflight]]
                   /\ UNCHANGED <<routing, loops, rl, kp>>
              ELSE IF c.att < ATTEMPTS
              THEN /\ cp' = [cp EXCEPT ![m][s] = [c EXCEPT !.st = "q", !.acc = "no",
                                                          !.late = (LateAck = "accept" /\ inflight)]]
                   /\ UNCHANGED <<routing, loops, rl, kp>>
              ELSE IF KeepHop(s, h)
              THEN /\ cp' = [cp EXCEPT ![m][s] = Queued(h)]
                   /\ kp' = IF Ghosts /\ h # Root THEN [kp EXCEPT ![s] = h] ELSE kp
                   /\ UNCHANGED <<routing, loops, rl>>
              ELSE LET Dr == [dropped EXCEPT ![s][h] = TRUE]
                       S  == [x \in Nodes |-> IF x = s THEN SelDrop(s, view, vview, Dr, fresh, sv, Rec(s))
                                              ELSE Keep(x)]
                       p  == S[s].pref
                   IN  /\ Commit(S, view, vview, Dr, fresh, OwKeep(S), SoKeep(S))
                       /\ UNCHANGED kp
                       /\ cp' = [mm \in Msgs |-> [cp[mm] EXCEPT ![s] =
                                   IF mm = m THEN (IF p = NONE \/ p = h THEN Held ELSE Queued(p))
                                   ELSE Reshape(cp[mm][s], S[s])]]
    /\ UNCHANGED <<alive, lost, consec, sub, giver, delivered, err, errFrom, rerr, xv, cut, pb>>

\* A held copy resumes once there is a route (reliable.py Reliable._resume_held), and with
\* Seq "babel" once the node is grounded again.
Resume(s, m) ==
    /\ alive[s] /\ cp[m][s].st = "h" /\ pref[s] # NONE /\ ~fl[s]
    /\ cp' = [cp EXCEPT ![m][s] = WithLate(Queued(pref[s]), cp[m][s])]
    /\ UNCHANGED <<routing, lost, consec, sub, giver, delivered, err, errFrom, loops, rl, rerr, xv,
                   linkvars>>

\* o is a neighbour heard by k within the silence limit (reliable.py Reliable._near):
\* alive, its entry present (removed for a dead node or over a dead link only,
\* Expire), fewer than QUIET of its last frames lost in a row by k. A dead origin is
\* never near (the code may still try it, not answered: the same end).
Near(k, o) == alive[o] /\ o \in Nbr(k) /\ view[k][o] # NONE /\ consec[o][k] < QUIET

\* Holding expired without route (reliable.py Reliable._resume_held), or ungrounded
\* (Seq "babel"): failure (reliable.py Reliable.fail): the origin's own message fails
\* to its application, a relay's makes an error (Errors "once", "retest": direct to an
\* origin near, otherwise upward, Reliable._send_error; "local": direct to an origin
\* near, otherwise held by the relay, never upward).
HoldExpire(s, m) ==
    /\ alive[s] /\ cp[m][s].st = "h" /\ (pref[s] = NONE \/ fl[s])
    \* the owed acknowledgements (half a timeout) precede the holding (2 periods)
    /\ \A k \in Nodes : ~(cp[m][k].st = "p" /\ cp[m][k].acc = "pas" /\ cp[m][k].hop = s)
    /\ cp' = [cp EXCEPT ![m][s] = NoCopy]
    /\ IF s = Orig(m)
       THEN err' = [err EXCEPT ![m] = "recv"] /\ UNCHANGED errFrom
       ELSE IF Errors = "arrive"
       THEN /\ err' = [err EXCEPT ![m] = IF err[m] = "recv" THEN "recv" ELSE "sent"]
            /\ errFrom' = [errFrom EXCEPT ![m] = s]
       \* one error per message: an error received or under way is kept
       ELSE IF err[m] \in {"recv", "up", "dir", "upd", "hl"} THEN UNCHANGED <<err, errFrom>>
       ELSE /\ err' = [err EXCEPT ![m] = IF Near(s, Orig(m)) THEN "dir"
                                        ELSE IF Errors = "local" THEN "hl" ELSE "up"]
            /\ errFrom' = [errFrom EXCEPT ![m] = s]
    /\ UNCHANGED <<routing, lost, consec, sub, giver, delivered, loops, rl, rerr, xv, linkvars>>

\* An upward error reaches the origin (abstraction: both ends connected to the root).
ErrorArrives(m) ==
    /\ err[m] \in {"sent", "up", "upd"} /\ Connected(errFrom[m]) /\ Connected(Orig(m))
    /\ err' = [err EXCEPT ![m] = "recv"]
    /\ UNCHANGED <<routing, lost, consec, sub, cp, giver, delivered, errFrom, loops, rl, rerr, xv,
                   linkvars>>

(***************************************************************************)
(* The error of a relay (Errors "once", "retest", "local"; header):        *)
(* direct, held (without route; "local": until its origin is near),        *)
(* expired.                                                                *)
(***************************************************************************)
\* MP5's accepted exception under Errors "local", at the drop of the error of relay k
\* (the failing relay): the origin o is not a neighbour of k, or k does not hear it:
\* dead, over a dead link (either way: a direct error is then not answered), or beyond
\* the silence limit (more than QUIET of its frames lost in a row). The re-test as soon
\* as o is near (Next) makes such an origin unheard since the failure, over the
\* error's whole holding. Whether o is cut off from the root plays no part.
ExemptLocal(k, o) == o \notin Nbr(k) \/ LinkDead(k, o) \/ consec[o][k] > QUIET

\* The direct error (link-local): heard by its origin, alive over a live link; or not
\* answered (a dead origin or link), then upward, never direct again ("local":
\* dropped once its attempts and fresh attempts are exhausted, Reliable._exhausted).
ErrDirect(m) ==
    LET k == errFrom[m]
        o == Orig(m)
    IN  /\ err[m] = "dir"
        /\ err' = [err EXCEPT ![m] = IF alive[o] /\ ~Severed(k, o) THEN "recv"
                                     ELSE IF Errors # "local" THEN "upd"
                                     ELSE IF ExemptLocal(k, o) THEN "drop" ELSE "lost"]
        /\ UNCHANGED <<routing, lost, consec, sub, cp, giver, delivered, errFrom, loops, rl, rerr,
                       xv, linkvars>>

\* The remedy ("retest"): a relay holding an upward error without route sends it direct
\* once its origin is near. "local": a relay holding an error, route or not, sends it
\* direct once its origin is near, as the next step (Next).
ErrRetest(m) ==
    LET k == errFrom[m] IN
    /\ \/ Errors = "retest" /\ err[m] = "up" /\ alive[k] /\ (pref[k] = NONE \/ fl[k])
       \/ Errors = "local" /\ err[m] = "hl" /\ alive[k]
    /\ Near(k, Orig(m))
    /\ err' = [err EXCEPT ![m] = "dir"]
    /\ UNCHANGED <<routing, lost, consec, sub, cp, giver, delivered, errFrom, loops, rl, rerr, xv,
                   linkvars>>

\* MP5's accepted exception (MESH_DESIGN §12) at the drop of the error of relay k: the
\* origin o is cut off from the root (no route) and cannot be told directly: dead, not
\* a neighbour of k, over a dead link, unheard beyond the silence limit, or its direct
\* error not answered.
Exempt(k, o, m) ==
    /\ ~Connected(o)
    /\ \/ err[m] = "upd" \/ ~alive[o] \/ o \notin Nbr(k) \/ Severed(o, k)
       \/ consec[o][k] > QUIET

\* The error's own holding (2 periods) ends while its relay has no route ("local": with
\* a route or without): dropped, never an error about an error
\* (reliable.py Reliable._resume_held, Reliable.fail), within the exception ("drop") or
\* not ("lost"); "retest", "local": sent direct instead to an origin near. Timing
\* (header): not just after QUIET frames of an origin alive over a live link were lost
\* by the relay (its next frame comes first, heard or lost).
ErrExpire(m) ==
    LET k == errFrom[m]
        o == Orig(m)
    IN  /\ Errors # "arrive"
        /\ \/ err[m] \in {"up", "upd"} /\ alive[k] /\ (pref[k] = NONE \/ fl[k])
           \/ err[m] = "hl" /\ alive[k]
        /\ ~(alive[o] /\ o \in Nbr(k) /\ ~Severed(o, k) /\ consec[o][k] = QUIET)
        /\ err' = [err EXCEPT ![m] = IF err[m] \in {"up", "hl"} /\ Errors # "once" /\ Near(k, o)
                                     THEN "dir"
                                     ELSE IF Errors = "local"
                                     THEN (IF ExemptLocal(k, o) THEN "drop" ELSE "lost")
                                     ELSE IF Exempt(k, o, m) THEN "drop" ELSE "lost"]
        /\ UNCHANGED <<routing, lost, consec, sub, cp, giver, delivered, errFrom, loops, rl, rerr,
                       xv, linkvars>>

(***************************************************************************)
(* Specification. Initial state: the formed DODAG (shortest paths, lower   *)
(* address on ties), every view exact, version 0 everywhere.               *)
(***************************************************************************)
InitPref(n) ==
    IF n = Root THEN NONE
    ELSE CHOOSE p \in Nbr(n) : /\ InitRank[p] + Cost(n, p) = InitRank[n]
                               /\ \A q \in Nbr(n) : InitRank[q] + Cost(n, q) = InitRank[n] => p <= q

Init ==
    /\ alive = [n \in Nodes |-> TRUE]
    /\ rank = InitRank
    /\ pref = [n \in Nodes |-> InitPref(n)]
    /\ low = InitRank
    /\ hold = [n \in Nodes |-> FALSE] /\ poisoned = [n \in Nodes |-> FALSE]
    /\ toSend = [n \in Nodes |-> 0]
    /\ view = [k \in Nodes |-> [c \in Nodes |-> IF c \in Nbr(k) THEN InitRank[c] ELSE NONE]]
    /\ fresh = [k \in Nodes |-> AllF] /\ dropped = [k \in Nodes |-> AllF]
    /\ ver = [n \in Nodes |-> 0] /\ vview = [k \in Nodes |-> [c \in Nodes |-> 0]]
    /\ behind = [n \in Nodes |-> FALSE] /\ sol = [n \in Nodes |-> FALSE]
    /\ owe = [n \in Nodes |-> FALSE]
    /\ win = [n \in Nodes |-> FALSE] /\ wh = [k \in Nodes |-> AllF] /\ rj = [n \in Nodes |-> NONE]
    /\ gated = FALSE
    /\ lost = 0 /\ consec = [s \in Nodes |-> [k \in Nodes |-> 0]]
    /\ sub = [m \in Msgs |-> FALSE] /\ cp = [m \in Msgs |-> [n \in Nodes |-> NoCopy]]
    /\ giver = [m \in Msgs |-> [n \in Nodes |-> NONE]]
    /\ delivered = [m \in Msgs |-> FALSE] /\ err = [m \in Msgs |-> "none"]
    /\ errFrom = [m \in Msgs |-> NONE]
    /\ loops = 0 /\ rl = FALSE /\ rerr = FALSE /\ xv = FALSE
    /\ dc = [k \in Nodes |-> [c \in Nodes |-> 0]] /\ rises = 0
    /\ air = InitRank /\ inc = [n \in Nodes |-> FALSE]
    /\ cut = FALSE /\ rfail = [k \in Nodes |-> [c \in Nodes |-> 0]]
    /\ kp = [n \in Nodes |-> NONE]
    /\ sq = [n \in Nodes |-> 0] /\ sv = [k \in Nodes |-> [c \in Nodes |-> 0]]
    /\ fl = [n \in Nodes |-> FALSE]
    /\ pb = [n \in Nodes |-> "none"]

Protocol ==
    \/ \E s \in Nodes : Announce(s) \/ HoldEnd(s) \/ BehindEnd(s) \/ WindowClose(s)
                        \/ Presence(s) \/ ProbeStep(s)
    \/ \E k, c \in Nodes : Expire(k, c)
    \/ \E s \in Nodes, m \in Msgs :
          SendData(s, m) \/ AckFrame(s, m) \/ Timeout(s, m) \/ Resume(s, m) \/ HoldExpire(s, m)
          \/ LateAckFrame(s, m)
    \/ \E m \in Msgs : ErrorArrives(m) \/ ErrDirect(m) \/ ErrRetest(m) \/ ErrExpire(m)

\* IncAdv: a node whose rank rose sends its frame before anything else happens.
Owed == {k \in Nodes : inc[k]}

\* Errors "local": a relay holding an error whose origin is near (heard again) sends it
\* direct before anything else happens (header: the origin stays near beyond the error's
\* remaining holding). Empty under the other values ("hl" is "local"'s only).
Due == {m \in Msgs : err[m] = "hl" /\ alive[errFrom[m]] /\ Near(errFrom[m], Orig(m))}

Next ==
    IF IncAdv /\ Owed # {}
    THEN \E k \in Owed : Announce(k)
    ELSE IF Due # {}
    THEN \E m \in Due : ErrRetest(m)
    ELSE \/ Protocol \/ Die \/ CutLink \/ NewVersion \/ \E m \in Msgs : Submit(m)
         \/ \E k, c \in Nodes : CostUp(k, c)
         \/ NewSeq \/ \E n \in Nodes : Float(n)

\* The class 1 actions of one copy are enabled in disjoint states of that copy
\* ("q", "p"/"pas", "p"/"no", "h" with or without route): weak fairness of their
\* disjunction is weak fairness of each. With LateAck, a copy waiting for the
\* root's acknowledgement ("p"/"exp") enables both AckFrame and Timeout: either
\* step moves the copy on. A late acknowledgement has its own fairness.
CopyStep(s, m) == SendData(s, m) \/ AckFrame(s, m) \/ Timeout(s, m) \/ Resume(s, m) \/ HoldExpire(s, m)

\* With versions: an owed DODAG information is eventually sent (Trickle after its
\* reset; the root beacon), and the 2 Imin behind a newer version end.
VNodes == IF Versions > 1 THEN Nodes ELSE {}
BNodes == IF Versions > 1 /\ Behind = "detach" THEN Nodes ELSE {}
\* The answer window closes.
WNodes == IF Track THEN Nodes ELSE {}
\* A late root acknowledgement comes or is lost.
LNodes == IF LateAck = "accept" THEN Nodes \ {Root} ELSE {}
\* Presence probes towards the root are sent, and answered or failed.
PNodes == IF Probe = "presence" THEN Nodes \ {Root} ELSE {}
\* The error of a relay moves on: direct, re-tested, expired (Errors "once", "retest",
\* "local").
EMsgs == IF Errors # "arrive" THEN Msgs ELSE {}

Fairness ==
    /\ \A s \in Nodes : WF_vars(Announce(s)) /\ WF_vars(HoldEnd(s))
    /\ \A k \in Nodes : \A c \in Nbr(k) : WF_vars(Expire(k, c))
    /\ \A s \in Nodes \ {Root}, m \in Msgs : WF_vars(CopyStep(s, m))
    /\ \A m \in Msgs : WF_vars(ErrorArrives(m))
    /\ \A s \in VNodes : WF_vars(owe[s] /\ Announce1(s, TRUE))
    /\ \A k \in BNodes : WF_vars(BehindEnd(k))
    /\ \A k \in WNodes : WF_vars(WindowClose(k))
    /\ \A k \in LNodes, m \in Msgs : WF_vars(LateAckFrame(k, m))
    /\ \A k \in PNodes : WF_vars(Presence(k)) /\ WF_vars(ProbeStep(k))
    /\ (Seq = "babel" /\ MaxSeq >= 2) => WF_vars(NewSeq)
    /\ \A m \in EMsgs : WF_vars(ErrDirect(m)) /\ WF_vars(ErrRetest(m)) /\ WF_vars(ErrExpire(m))

Spec == Init /\ [][Next]_vars
FairSpec == Spec /\ Fairness

(***************************************************************************)
(* Properties.                                                             *)
(***************************************************************************)
Holds(n, m) == alive[n] /\ cp[m][n].st # "no"

\* MP5, safety: a submitted message is delivered, failed (an error received, under way,
\* or dropped within MP5's exception: not "lost"), or held by a node (queued, held, or
\* sent and waiting: sent again after its timeout, or released only by the forward of
\* its next hop, which then holds it).
NoSilentLoss ==
    \A m \in Msgs : sub[m] => (delivered[m] \/ err[m] \notin {"none", "lost"}
                               \/ \E n \in Nodes : Holds(n, m))

\* MP5, liveness: delivered, or the origin learns the failure.
MP5Live == \A m \in Msgs : sub[m] ~> (delivered[m] \/ err[m] = "recv")

\* MP5, liveness within its accepted exception (Errors "once", "retest", "local"):
\* delivered, the origin learns the failure, or the error is dropped where the origin
\* cannot be told.
MP5Exempt == \A m \in Msgs : sub[m] ~> (delivered[m] \/ err[m] \in {"recv", "drop"})

\* Late root acknowledgements, exhausted attempts: no node drops the root after
\* failed attempts, unless its link to the root died (Cut). With Exhaust = "drop",
\* every such drop takes three timeouts of one copy towards the root, each after a
\* lost frame or acknowledgement, unless an acknowledgement on its way is ignored
\* (LateAck = "ignore"): with MaxLoss < ATTEMPTS it holds otherwise; with "keeproot"
\* "keeplast" or "keepboth", whatever the losses.
RootKept == \A n \in Nodes : dropped[n][Root] => cut /\ CutPair(n, Root)

\* Eligibility of the root link (Elig): no node's link to the root is made
\* ineligible, unless that link died (Cut). With "etx", every failed sample counts:
\* with MaxLoss >= INELIG collisions on a live link suffice; with "reach", a run of
\* consecutive failed samples beyond the loss budget (UNREACH) is needed.
RootReachable == \A n \in Nodes : Inel(n, Root) => cut /\ CutPair(n, Root)

\* Eligibility of every link (Elig "reachetx", "reachall"): no node's link to a live
\* neighbour over a live link is made ineligible. With "reachetx" collisions on a
\* relay link suffice (MaxLoss >= INELIG); with "reachall" a run beyond the budget.
LinksReachable == \A n, c \in Nodes : Inel(n, c) => LinkDead(n, c)

\* Rejoin through a stale node (rootless DODAG): no node rejoins (attaches from rank 255) through a
\* neighbour whose chain of preferred parents no longer reaches the root (a dead node,
\* a detached node or a cycle on it) and which holds no root sequence newer than the
\* node's own, i.e. knows nothing of the root the node did not know already (with Seq
\* "none" the sequence is a ghost). The chain is read after the step, over live nodes;
\* a dead link not yet detected (Cut) does not make it stale: no node can tell it yet,
\* and its detection is the link's reachability (Elig).
RECURSIVE ToRootP(_, _, _)
ToRootP(n, P, k) == n = Root \/ (k > 0 /\ alive[n] /\ P[n] # NONE /\ ToRootP(P[n], P, k - 1))
NoStaleRejoin ==
    [][\A k \in Nodes : (k # Root /\ rank[k] = INF /\ rank'[k] # INF)
                        => (ToRootP(pref'[k], pref', Cardinality(Nodes)) \/ sq[pref'[k]] > sq[k])]_vars

\* MP11.
NoCycle == ~Cycle(LiveP(pref))
NoRejoinLoop == ~rl
LoopsEnd == <>[]NoCycle
\* Ranks consistent along preferred-parent chains: every attached node's parent is
\* alive, of its version, of rank strictly lower, and seen with its actual rank.
Consistent ==
    \A n \in Nodes : (alive[n] /\ n # Root /\ pref[n] # NONE) =>
        (alive[pref[n]] /\ ver[pref[n]] = ver[n] /\ rank[pref[n]] < rank[n]
         /\ view[n][pref[n]] = rank[pref[n]])
RanksSettle == <>[]Consistent

\* MP10: once losses stop, every node connected to the root ends attached, and
\* (MP15) every node cut off ends detached.
AllAttached == \A n \in Nodes : (alive[n] /\ GraphConnected(n)) => Connected(n)
CutOffDetached == \A n \in Nodes : (alive[n] /\ ~GraphConnected(n)) => rank[n] = INF
MP10Live == <>[]AllAttached
CutOffLive == <>[]CutOffDetached
\* Link death without traffic is not probed (an idle node stays attached over a dead
\* uplink it still hears: DODAG_diamond_reach_cutup_idle): once CutChild has a message
\* queued after the link died (its transmissions are the probes), every node cut off
\* ends detached.
CutOffLiveTraffic == <>(cut /\ \E m \in Msgs : cp[m][CutChild].st = "q") => CutOffLive
\* MP5, partition: every submitted message ends delivered or failed by some node (its
\* error may not reach an origin cut off with it: under Errors "arrive",
\* DODAG_line_partition_MP5Live; the direct error reaches a neighbour origin,
\* DODAG_line_partitiononce_MP5Live): no copy is retried for ever.
MP5Decided == \A m \in Msgs : sub[m] ~> (delivered[m] \/ err[m] # "none")
\* Global repair: every node connected to the root ends in the root's version.
AllInVersion == \A n \in Nodes : (alive[n] /\ GraphConnected(n)) => ver[n] = ver[Root]
VersionSettle == <>[]AllInVersion

\* MP12 (no flapping): the preferred parents eventually stop changing.
RoutesSettle == <>[][pref' = pref]_vars

\* All the liveness properties at once (one tableau: faster than five).
Live == MP5Live /\ LoopsEnd /\ RanksSettle /\ MP10Live /\ CutOffLive

(***************************************************************************)
(* Stability (MP10, MP12): a node detaches only when its preferred parent  *)
(* is lost. Detaches(n): n goes from a finite rank to 255 in its version   *)
(* (a detach at an adoption is left out: an attached node adopting from    *)
(* its preferred parent while no neighbour is a candidate in the new       *)
(* version selects afresh, as the code intends, dodag.py Dodag._on_info).  *)
(* PLost(n): its preferred parent is gone (silent: entry removed),         *)
(* advertises 255, was dropped after failed attempts, or its link was made *)
(* ineligible while that parent or the link is dead (Elig "reachall": a    *)
(* dead relay left at its unreachability, before the silence limit).       *)
(* - KeepParent (rank following): a node whose preferred parent is not   *)
(*   lost and is of its version detaches only when the path cost through   *)
(*   it exceeds the bound L + MaxInc.                                      *)
(* - NoLagDetach (version lag): a node whose preferred parent is not lost  *)
(*   never detaches because that parent moved to a newer version (no      *)
(*   connected node detaches during a global repair).                     *)
(***************************************************************************)
Detaches(n) == n # Root /\ rank[n] # INF /\ rank'[n] = INF /\ ver'[n] = ver[n]
PLost(n) == \/ pref[n] = NONE \/ view'[n][pref[n]] \in {NONE, INF} \/ dropped'[n][pref[n]]
            \/ rfail'[n][pref[n]] >= LimOf(pref[n]) /\ LinkDead(n, pref[n])
OverBound(n) == view'[n][pref[n]] + LCost(n, pref[n]) > Bound(n)

KeepParent ==
    [][\A n \in Nodes : (Detaches(n) /\ ~PLost(n) /\ vview'[n][pref[n]] = ver[n]) => OverBound(n)]_vars

\* Last candidate kept (Exhaust "keepboth", Elig "reachall"): a node detaches while
\* its preferred parent, root or relay, is alive over a live link and heard at a
\* finite rank of its version only beyond the bound; unlike KeepParent, a drop after
\* failed attempts or an ineligible link is no excuse. Collisions alone never detach
\* a node from its last candidate.
LastKept ==
    [][\A n \in Nodes : (/\ Detaches(n) /\ pref[n] # NONE /\ ~LinkDead(n, pref[n])
                         /\ view'[n][pref[n]] \notin {NONE, INF} /\ vview'[n][pref[n]] = ver[n])
                        => OverBound(n)]_vars

\* The keep is not sticky: a copy gets fresh attempts towards a relay after its last
\* attempt only while that relay is the node's last candidate: no other neighbour is
\* then a candidate (heard, of its version, under the rank threshold, not dropped,
\* eligible, within the bound). The step changes that copy only (the keep).
KeepOnlyLast ==
    [][\A m \in Msgs, n \in Nodes :
         LET h == cp[m][n].hop IN
         (/\ cp[m][n].st = "p" /\ h \notin {Root, NONE} /\ cp[m][n].att = ATTEMPTS
          /\ cp'[m][n] = Queued(h) /\ \A k \in Nodes \ {n} : cp'[m][k] = cp[m][k])
         => \A c \in Nbr(n) \ {h} : CandCost(n, c, view, vview, dropped, fresh, sv, Rec(n)) = NONE]_vars
NoLagDetach ==
    [][\A n \in Nodes : (Detaches(n) /\ ~PLost(n)) => vview'[n][pref[n]] = ver[n]]_vars

(***************************************************************************)
(* Rejoin (answer window, Best): when a node's answer window closes with  *)
(* the node attached through a parent taken in that window (rj), the path *)
(* cost of that rejoin is minimal among the candidates heard in the window *)
(* (wh), each judged by its last frame heard: finite rank, of the node's  *)
(* version, not dropped, path cost within 254 (no L after a detach).       *)
(* Losses: a neighbour whose answers were all lost is not among them.      *)
(***************************************************************************)
WinBest(k) ==
    Min({INF} \cup {view[k][c] + LCost(k, c) :
                      c \in {c \in Nbr(k) : /\ wh[k][c] /\ view[k][c] \notin {NONE, INF}
                                            /\ vview[k][c] = ver[k] /\ ~dropped[k][c]
                                            /\ view[k][c] + LCost(k, c) <= MaxRank}})

RejoinBest ==
    [][\A k \in Nodes : (win[k] /\ ~win'[k] /\ rj'[k] # NONE) => rj'[k] <= WinBest(k)]_vars

\* Non-vacuity witnesses (each must be violated).
NeverDelivered == \A m \in Msgs : ~delivered[m]
NeverError == \A m \in Msgs : err[m] # "recv"
NeverDropped == \A m \in Msgs : err[m] # "drop"
\* Errors "retest", "local": no error held by its relay goes direct after a re-test (an
\* origin unheard at the failure, heard again while the error is held).
NeverRetested == [][\A m \in Msgs : ~(err[m] \in {"up", "hl"} /\ err'[m] = "dir")]_vars
NoRankError == ~rerr
\* A copy sent again while the root's acknowledgement of an earlier transmission
\* is still expected (LateAck = "accept").
NoLateRetry == \A m \in Msgs, n \in Nodes : ~(cp[m][n].late /\ cp[m][n].st = "p")
AtMostOneLoop == loops <= 1
\* Exhaust "keeproot", "keeplast": no copy gets fresh attempts towards the root after
\* exhausting its attempts there.
NoFreshRoot ==
    [][\A m \in Msgs, n \in Nodes : ~(/\ cp[m][n].st = "p" /\ cp[m][n].hop = Root
                                      /\ cp[m][n].att = ATTEMPTS
                                      /\ cp'[m][n] = Queued(Root))]_vars
\* Exhaust "keeplast", "keepboth": no copy gets fresh attempts towards a relay after
\* exhausting its attempts there.
NoFreshRelay ==
    [][\A m \in Msgs, n \in Nodes : ~(/\ cp[m][n].st = "p" /\ cp[m][n].hop \notin {Root, NONE}
                                      /\ cp[m][n].att = ATTEMPTS
                                      /\ cp'[m][n] = Queued(cp[m][n].hop))]_vars
\* No node whose preferred parent is the relay it kept as its last candidate (kp,
\* Ghosts) switches to another parent: a keep followed by a switch is reached.
NoSwitchAfterKeep ==
    [][\A n \in Nodes : ~(kp[n] # NONE /\ pref[n] = kp[n] /\ pref'[n] \notin {NONE, kp[n]})]_vars
\* Elig = "reach": no run of MaxLoss consecutive failed samples towards the root (a
\* run reaching the loss budget: UNREACH = MaxLoss + 1 is tight, with MaxConsec = 1).
ShortFailRuns == \A n \in Nodes : rfail[n][Root] < MaxLoss
\* Elig = "reachall": the same towards a relay.
ShortRelayRuns == \A n, c \in Nodes : c # Root => rfail[n][c] < MaxLoss
\* Rank following: no node keeps its preferred parent once it hears it, in its version,
\* at a rank not below its own.
NoFollow ==
    [][\A n \in Nodes : (n # Root /\ pref[n] # NONE /\ pref'[n] = pref[n]
                         /\ view'[n][pref[n]] \notin {NONE, INF} /\ vview'[n][pref[n]] = ver[n])
                        => view'[n][pref[n]] < rank[n]]_vars
\* The bound: no node detaches because the path cost through its parent exceeds L + MaxInc.
NoBoundDetach ==
    [][\A n \in Nodes : (Detaches(n) /\ ~PLost(n) /\ vview'[n][pref[n]] = ver[n]) => ~OverBound(n)]_vars
\* Version lag: no node is ever behind a newer version; no node is attached through a
\* parent of a newer version; no upward message crosses versions.
NeverBehind == \A n \in Nodes : ~behind[n]
NoLagParent ==
    ~\E n \in Nodes : /\ alive[n] /\ pref[n] # NONE /\ view[n][pref[n]] \notin {NONE, INF}
                      /\ vview[n][pref[n]] > ver[n]
NoCrossVersion == ~xv
\* The adoption gate: no attached node hearing a newer DODAG information is held back
\* from adopting it (neither from its preferred parent nor with a candidate in the new
\* version; ghost gated, Ghosts).
NeverGated == ~gated
\* Seq "babel": no ungrounded node holds a message while it has a parent (the floating
\* hold is reached).
NeverFloatHold == \A n \in Nodes, m \in Msgs : ~(alive[n] /\ fl[n] /\ pref[n] # NONE /\ cp[m][n].st = "h")
\* Answer window: no node rejoins in its window (Best).
NoWindowRejoin == [][\A k \in Nodes : (win[k] /\ ~win'[k]) => rj'[k] = NONE]_vars
=============================================================================
