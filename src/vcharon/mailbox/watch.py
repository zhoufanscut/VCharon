"""vcharon watch C: print what reached you in a channel, one line per entry (the guide's
watch topic).

Two ways to run it. Continuous, the default, for a Claude Code Monitor: it prints only when
something changed and runs until --max-minutes, a usage error or Ctrl-C. --until-change, for a
session without a Monitor (a background command, which notifies only when it exits): it exits
after the first round that printed something that counts, or whose error counts (see
status()).

A local member (joined with --local, on the machine that holds the channel root) watches the
channel's folder as plain files; its own folder <dir>/<me>/ must hold MEMBER.md. Every 2 s by
default (watch_dir).

A remote member: each round is a sync of the channel (its section's up and down jobs), then a
comparison of this box's copy of the channel with the round before (watch_job). It streams by
default: one long-lived child, `vcharon sync C --repeat <every>`, keeps one
ssh connection and prints `ROUND <code>` after each round; each ROUND line is one round here.
When the child exits it is started again after 2, 4, 8, 16, 30, 30… s (back to 2 after a round
that worked); every way out of the watch closes its stdin, waits up to 10 s, then ends it
(Stream.stop).
Streaming, the wake rules count time: an error of RETRY_KEYS counts once it has held 60 s in a
row, and --until-change's EXIT error comes after --max-errors × 30 s of failing that woke
nobody. --no-stream runs `vcharon sync C` each round, every 30 s by default, with the rules in
rounds.

Both skip the member's own folder <me>/ and vcharon's stage dirs. In the other members' folders
it reads the entries of every .md file (vcharon/entries.py's format) and prints the new ones
addressed to <me>, or to @all from the leader by the charters' terms in the tree, read each
round (charter.chain; while the tree holds no charter, the section's mailbox.leader, in server
mode the record's, else MEMBER.md's), in a lobby from any member. In a lobby an entry addressed
only to its own poster (a JOIN, REJOIN, LEAVE, a MEMBER.md #1) prints nothing at all. Every
line starts with the local time, `YYYY-mm-dd HH:MM:SS `, and goes through pathrules.printable:
titles, IDs and file names come from other members, and a control character in one could forge
a line or drive the terminal.
Lines; * marks the ones that count for --until-change:

    watching <dir>, <n> files in other folders
                                   at the start; <n> counts the files outside <me>/; `, since
                                   <time>` when it goes on from a saved snapshot (the last
                                   round that changed it), `, fresh
                                   start` with --fresh; then `, syncing every <n> s` for a
                                   streaming remote member
    note: ignoring the saved snapshot <path>: <why>
                                   at the start, for a snapshot it can't use
  * to you: <id> — <title>  (<path>)
  * to all: <id> — <title>  (<path>)
                                   a new entry, in the entries' own time order
      next: the leader closed the channel: don't start your watcher again, stop it if it
          runs (vcharon watch C --stop <flags>), then run: vcharon leave C <flags>
                                   right after the leader's entry to @all titled CLOSED, for a
                                   member (never the leader); with the flags from its record
      next: <leader> offers you the lead of C: stop your watcher if it runs (vcharon watch C
          --stop <flags>), then run: vcharon lead C <flags> ; then tell your user
                                   right after the leader's HANDOFF to the member, whose lead:
                                   header names it
      next: <name> leads C now: send reports, DONE and requests to @<name>
                                   right after the leader's LEADER to all; a former leader's
                                   line goes on `; you are a member now; only <name> closes`
  * WARN entry <id> was edited     a heading seen before with another text, in the same file;
                                   once
    WARN entry <id> in <folder>/: not its folder's
                                   an ID whose name isn't its folder's
    note: duplicate entry <id> in <path>: the one in <file> stands
                                   an ID in two files of its folder: the one first in path
                                   order stands, as in read, and the other is skipped; once
                                   per file
    <n> other entries (<folders>)  new entries addressed to others, without an ID, in the
                                   wrong folder, or a member's MEMBER.md (its #1, addressed to
                                   the leader, wakes nobody); `1 other entry (<folder>)` for
                                   one; one line a round, or held (below)
    note: @all from <folders>, not the leader: ignored
                                   one line a round; in a work channel only
    new | changed | gone <path>    a file that isn't a .md file in a member's folder; held
                                   (below)
  * WARN <text>                    server mode: another member's folder over the
                                   channel's limits, held as it was until it is back under;
                                   a name clients leave out; in a member's
                                   folder, two names that are one on macOS or Windows, a name
                                   such a client can't hold, a symlink or a special file;
                                   a remote member: another member's folder its last sync
                                   left out for the same reason; once, while it lasts
    WARN cleared: <text>           that problem is gone
  * ERROR ...                      a failed round's first error line, once, and again only
                                   when it changes (status() says when it counts)
      fix: <text>                  what to do, right after its ERROR line when there is one:
                                   the sync's fix line, or for a local member the channel-gone
                                   steps (ask first, then leave) for a channel folder that's
                                   gone; a command in it is as this box runs vcharon
    ok again                       the first good round after a failed one
    EXIT change | EXIT quiet <n> min | EXIT error | EXIT closed | EXIT updated | EXIT orphaned
    | EXIT nothing new | EXIT stopped
                                   the last line, when it exits on its own (exit 0, 10, 11,
                                   13, 14, 15, 16, 17), each followed by ` (exit <code>)`, that
                                   code (exit_line); EXIT nothing new: a --once check that
                                   found nothing; EXIT closed right after the ERROR and fix
                                   (and log) lines of a
                                   channel that's gone, in every mode and on every start while
                                   it stays gone: don't restart, do what the fix line says;
                                   EXIT updated when vcharon was replaced while it ran (an
                                   update), seen at the top of a round, from the streaming
                                   child's exit 14, or after an unexpected error in a binary
                                   (cli.py): start it again, which runs the new one;
                                   EXIT orphaned when a binary's bootloader process is gone
                                   (killed with SIGKILL): no one is left to read the watcher;
                                   EXIT stopped when vcharon watch C --stop asked it to end
                                   (StopRequest): don't start it again
    EXIT interrupted               the last line after a Ctrl-C (exit 130) or, on POSIX, a
                                   SIGTERM (exit 143), once the sync child is stopped
                                   (command.py); a SIGKILL prints nothing

Without --until-change or --once, where every line is an agent's turn under a Monitor, the
other entries and file lines print nothing alone: they are held (_Watch.flush) and printed,
merged, just before the next line, whatever it is, the EXIT line too, with that time; one
other entries line for all of them, then a line for each file whose state differs from the
last file lines printed. A Ctrl-C, a SIGTERM or a crash prints them as the watch ends, before
command.py's line. An end that stops the process at once loses them, and the snapshot already has
them seen: a SIGKILL or TerminateProcess, and a Windows binary whose bootloader is gone, whose
EXIT orphaned comes from another thread (install.follow). --until-change and --once print each
round's lines in it.

The snapshot (version 2) is saved in vcharon's state dir at the start and after every round whose
scan worked (a failed sync doesn't stop that), after the round's lines are printed, so a
restart prints what came while no watcher ran. Join and create save the first one
(first_look), so the first start, too, prints what came since: a start that has none takes
what is there as seen and prints none of it (a baseline). A round that changed nothing in it
(its saved time aside) doesn't write it again, so its saved time, the watching line's `since`, is
that of the last round that changed it. Per member folder it holds the entry numbers
seen (every number up to "low", and those in "more": a member's #8 can arrive before its #7),
each ID's file and heading hash for the edit check, and the hashes of the entries that have no
ID of their folder ("loose"), so each is told once. A lobby never ends, so its watcher keeps them
short (_Watch._prune): the heads of entries whose file is gone are dropped, and each folder's
numbers below the smallest still in its day files are taken as seen. It holds the warnings shown
too: a restart prints them again right after the watching line, and only a new one counts. It
holds the ERROR line shown and its fix line, and the keys of the errors that counted in the
failing streak: a restart whose first round fails with the saved text prints it again without
counting it, so a blocked client isn't woken in a loop. With --until-change, a round whose save
failed ends the watch with EXIT error (exit 11). A lock on it keeps a second watcher of the same
membership from starting (exit 12).

Each round that read the channel stamps the member's last-watched time at the channel's
machine (channels.stamp_seen, beside the channel root, never in the channel): a local member's
round after its scan worked; a remote member's sync child, marked by WATCH_ENV, through its
down plan. At most one metadata write every 30 s, best effort, and never a line here: whoami C
shows the ages.

vcharon watch C --stop (ask_stop) writes a request file beside the snapshot's lock and waits
for the lock to come free. The watcher clears a stale one at its start, under the lock, and
looks for one at the top of each round, after each round and every STOP_POLL s while it waits
(between rounds; for its streaming child's next round or restart); it then removes it and ends
through its normal way out with EXIT stopped (exit 17). A --once check only clears it: its one
round ends soon anyway.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import queue
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

# Imported here, not in the functions: a long-running watch has every module it needs loaded
# before anything can change the files under it (DESIGN, "Running watchers").
from .. import (
    channel_cmd,
    channels,
    charter,
    charter_state,
    config,
    entries,
    fsops,
    install,
    pathrules,
    platform,
    plugin,
)
from .. import kind as kinds
from ..lock import Lock
from ..proto import VCharonError

# vcharon's stage dirs, in any case (DESIGN, "Staging and commit")
STAGE_PREFIX = ".vcharon-stage-"
# how the sync's fix and log lines start, among its ERROR line's own (command.py's show_error)
FIX = "  fix: "
LOG = "  log: "
# between a fix's text and its log path, in the fix that run_sync returns and the snapshot
# keeps; status() prints them as two lines
LOG_SEP = "\n"
# the fix parse_failure makes for an error that has a log but no fix of its own
LOG_ONLY_FIX = "the job's log has the rest: "
# A round's sync has its own timeouts; this only keeps a stuck one from stopping the watch.
RUN_TIMEOUT = 900
# A --once check's sync: a foreground agent waits for it between its steps, so a stuck one
# must not hold the agent for RUN_TIMEOUT (a minute is a guess, not measured over real ssh)
ONCE_TIMEOUT = 60
# a remote member's default seconds between rounds: streaming, and with --no-stream
STREAM_EVERY, RUN_EVERY = 2, 30
# a local member's
DIR_EVERY = 2
# a streaming watch's --every, which is vcharon sync --repeat's SECONDS: 1 to this
STREAM_EVERY_MAX = 300
# Streaming, a round is seconds, so the wake rules count time, not rounds: an error of
# RETRY_KEYS counts once it has held this long in a row (as its second 30-s round did), and
# with --until-change each --max-errors round is this many seconds of failing that woke nobody.
STREAM_HOLD = 60
STREAM_ERROR_ROUND = 30
# the waits before starting the vcharon sync --repeat child again after it exited; back to the
# first after a round that worked
BACKOFF = (2, 4, 8, 16, 30)
# how long the child may take to end after its stdin closes, before it's killed
STOP_WAIT = 10
# Set in a remote member's sync child's environment to the watcher's pace (channels.parse_pace's
# shape, as "stream 2"): its down plan then stamps the member's last-watched time at the server.
# A by-hand sync has none, so it never makes a member look watched.
WATCH_ENV = "VCHARON_WATCHER"
# the child's line that ends one round: the sync's exit code for it
_ROUND = re.compile(r"\AROUND (\d+)\Z")
# Windows and macOS clients ignore case in names, so Windows/ there is the own folder.
FOLDS = sys.platform in ("win32", "darwin")
# vcharon's exit code for busy: another run of the job holds its lock (DESIGN, "Lock")
BUSY = 2
# exit codes of the watcher itself (vcharon guide watch)
EXIT_CHANGE, EXIT_QUIET, EXIT_ERROR, EXIT_LOCKED, EXIT_CLOSED = 0, 10, 11, 12, 13
# a --once check that found nothing new: not 10, whose rule is "start it again at once", which
# would make a check between steps a loop
EXIT_NOTHING = 16
# vcharon watch C --stop asked it to end: not 130 or 143, so an agent can tell it from a stop
# it didn't ask for, and its rule is "don't start it again"
EXIT_STOPPED = 17
EXIT_UPDATED = install.EXIT_UPDATED
EXIT_ORPHANED = install.EXIT_ORPHANED
# the saved snapshot's format: 2 since channels, whose entries it keeps
SNAPSHOT_VERSION = 2
# the hex digits of a heading's sha256 kept for the edit check
HEAD_HEX = 12
# The key an ERROR line counts under for --until-change (error_key)
TRANSPORT = "transport"
# keys that count only in their second failed round in a row: a one-round blip wakes nobody
RETRY_KEYS = frozenset([TRANSPORT, "vanished", "aborted"])
# ERROR <code>: ..., or ERROR <job>: <code>: ... from a sync of a section's two jobs. A
# mailbox job's name, S.up or S.down, holds a dot; a code never does.
_CODE = re.compile(r"\AERROR (?:[A-Za-z0-9][A-Za-z0-9._-]*\.(?:up|down): )?([a-z_]+): ")
_MORE = re.compile(r" \(and \d+ more; see the log\)")
# The title the guide gives the leader's last entry to @all (vcharon guide end), matched whole
# and exact but for spaces around it: a looser match ("Closed", "CLOSED soon") could tell a
# member to leave a channel that goes on, while a miss only leaves it to the guide's example.
CLOSED_TITLE = "CLOSED"
# The line after that entry's: the stop and leave commands for this membership, as this box runs
# vcharon (Nexts). Stop first: leave refuses while the watcher holds the member's lock,
# and a streaming watcher (a Monitor's) doesn't end on its own.
CLOSED_NEXT = ("  next: the leader closed the channel: don't start your watcher again, stop it if "
               "it runs (vcharon watch %s --stop %s), then run: vcharon leave %s %s")
# The lines after the leader's offer of the lead to a member (vcharon lead C --to @<name>, the
# header lead: <name>) and after the taker's word to all once it leads (channel_cmd.LEADER_TITLE),
# their titles matched whole and exact but for spaces around them: the offered member takes it
# at once (its user's word isn't needed to take an offer; it tells its user after), with the
# flags from its record, its watcher stopped first, as CLOSED_NEXT's, since the takeover refuses
# while it runs; each member is told where its reports go now, and a former leader that it
# closes nothing now (Nexts)
HANDOFF_NEXT = ("  next: %s offers you the lead of %s: stop your watcher if it runs (vcharon "
                "watch %s --stop %s), then run: vcharon lead %s %s ; then tell your user")
LEADER_NEXT = "  next: %s leads %s now: send reports, DONE and requests to @%s"
LEADER_NEXT_FORMER = "; you are a member now; only %s closes"
# The titles of the entries join, a rejoin and leave post (in a lobby, to their poster only),
# which a --presence watcher prints: matched whole and exact, as join and leave write them.
PRESENCE_TITLES = ("JOIN", "REJOIN", "LEAVE")
# The fix after the watcher's own "didn't finish within" line: a stuck sync is ended by the
# watcher, not by the user, and the next try comes by itself; doctor checks the servers
SYNC_TIMEOUT_FIX = ("the watcher ended it (on POSIX its whole process group); the next round "
                    "or check syncs again. If it happens again, run vcharon doctor (it checks "
                    "the servers of your channels)")
# The fix after "couldn't start vcharon": a start can fail for a while (EAGAIN, EMFILE, ENOMEM)
# and the watcher tries again by itself (error_key counts it as the connection's, the stream
# backs off); one that keeps failing may be a gone install: the watcher starts its syncs as this
# install runs (sync_argv), so a doctor that can't start either means the install is gone
START_FIX = ("the next round or check tries again by itself (a start can fail while the system "
             "is short of processes, open files or memory). If it keeps failing, run vcharon "
             "doctor (it runs this same install): if that can't start either, the install was "
             "moved or removed; ask your user to install it again")
# The same two for a --once check (%s: the channel, then its flags): it runs one round and
# exits, so nothing tries again by itself; the agent checks again, as after a busy one
ONCE_TIMEOUT_FIX = ("the check ended it (on POSIX its whole process group); nothing tries "
                    "again by itself: run vcharon watch %s --once %s again after your next "
                    "step. If it happens again, run vcharon doctor (it checks the servers of "
                    "your channels)")
ONCE_START_FIX = ("nothing tries again by itself (a start can fail while the system is short "
                  "of processes, open files or memory): run vcharon watch %s --once %s again "
                  "after your next step. If it keeps failing, run vcharon doctor (it runs this "
                  "same install): if that can't start either, the install was moved or removed; "
                  "ask your user to install it again")
# A --once check needs a saved snapshot: without one its round would be a baseline, which takes
# what is there as seen and prints none of it, so an entry to the member would be lost for good.
# Join and create save one (first_look), so a missing one means a join or create by an older
# vcharon or one stopped early, or a snapshot that couldn't be saved or was removed: something
# may already have been missed, and the fix is ONCE_BAD_FIX's, read --to-me first.
ONCE_NO_SNAPSHOT = ("--once needs your watcher's saved snapshot: there is none for %s on this "
                    "machine (a join or create by an older vcharon or one stopped early, or a "
                    "snapshot that couldn't be saved or was removed)")
# A snapshot that is there but can't be used: a start would take a baseline in its place, and
# what came since the last look would never be printed, so the check refuses and points at it
ONCE_BAD_SNAPSHOT = "--once can't use your watcher's saved snapshot %s: %s"
ONCE_BAD_FIX = ("run vcharon read %s --to-me %s (what came to you may not all have been printed), "
                "then vcharon watch %s --until-change --max-minutes 1 %s (the one-minute check)")
# A --once check whose sync found the job busy synced nothing, so "nothing new" would be a guess;
# a post's own sync is short, so the next check most likely gets through
ONCE_BUSY = ("ERROR busy: a sync of %s is running (a post's, or one a stopped watcher left): "
             "nothing was synced")
ONCE_BUSY_FIX = ("run vcharon watch %s --once %s again after your next step; 3 times in a row, "
                 "tell your user")
# The fix line after exit 12's ERROR line, which stays as it was (Stable): the line alone reads
# as if its PID could be some other command's, and it named nothing to run
LOCKED_FIX = ("the PID, if shown, holds the lock: this membership's watcher, or its create, join, "
              "leave or close. Your watcher you still see: keep using it. A command of yours: let "
              "it end. Not yours: ask your user. Your watcher you lost: stop it, then start "
              "yours: vcharon watch %s --stop %s")


def error_key(line):
    """What an ERROR line is about, for --until-change: one wake per key and failing streak.
    The connection's errors are one key, whatever their text; too_many_deletes, vanished (a
    file changed during the run) and aborted (its text can hold a file's index) are their code,
    since their text changes from run to run; anything else is the text without its "(and N
    more; see the log)" part, which can grow while the cause stays the same. The job's name in
    the line splits none of the first two kinds: up and down losing the connection are
    one problem. It stays in the text key: a content error in up and one in down are two."""
    m = _CODE.match(line)
    code = m.group(1) if m else None
    if (code in ("connect", "timeout", "lost") or line.startswith("ERROR couldn't start vcharon")
            or (line.startswith("ERROR vcharon sync of ") and " didn't finish within " in line)):
        return TRANSPORT
    if code in ("too_many_deletes", "vanished", "aborted"):
        return code
    return _MORE.sub("", line)


def scan(root, me, fold=False):
    """{path: (size, mtime_ns)} for every regular file under root, paths relative with "/";
    leaves out <me>/ at the top (in any case with fold), stage dirs anywhere, and symlinks.
    An error on the root itself, a missing root too, raises OSError: every file would look
    gone. Below it, an entry that vanishes during the scan is left out."""
    files = {}
    with os.scandir(root) as it:
        top = list(it)
    stack = [("", None, top)]
    while stack:
        rel, full, entries = stack.pop()
        if entries is None:
            try:
                with os.scandir(full) as it:
                    entries = list(it)
            except (FileNotFoundError, NotADirectoryError):
                continue
        for entry in entries:
            name = entry.name
            if name.casefold().startswith(STAGE_PREFIX):
                continue
            if not rel and (name.casefold() == me.casefold() if fold else name == me):
                continue
            path = rel + name
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append((path + "/", entry.path, None))
                elif entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    files[path] = (st.st_size, st.st_mtime_ns)
            except FileNotFoundError:
                continue
    return files


def _twins(rel, names, fold):
    """The warnings for names in one directory that are one name on macOS or Windows."""
    groups = {}
    for name, is_dir in names:
        shown = rel + name + ("/" if is_dir else "")
        for osn in ("darwin", "windows"):
            groups.setdefault((osn, fold(name, osn)), []).append(shown)
    ons = {}
    for (osn, _), shown in groups.items():
        if len(shown) > 1:
            ons.setdefault(tuple(sorted(shown)), set()).add(osn)
    out = []
    for shown, osns in ons.items():
        who = " and ".join(n for o, n in (("darwin", "macOS"), ("windows", "Windows"))
                           if o in osns)
        out.append("case twins %s: %s clients get nothing until one is removed"
                   % (", ".join(shown[:-1]) + " and " + shown[-1], who))
    return out


def warnings(root, me):
    """Server mode's checks of the tree (DESIGN, "The watcher in a channel"), as the texts of WARN
    lines: every name at the top that isn't a writer's folder, which clients leave out; and in a
    writer's folder, <me>'s too, every two names that fold together on macOS or Windows and every
    name such a client can't hold, which make that client refuse the whole run, and every symlink or
    special file, which fails every client's run. Stage dirs and symlinks are never entered. An
    error on the root raises OSError, as scan's does; below it, an entry that vanishes is left
    out."""
    out = []
    with os.scandir(root) as it:
        top = sorted(it, key=lambda e: e.name)
    stack = []
    for entry in top:
        name = entry.name
        if name.casefold().startswith(STAGE_PREFIX):
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except FileNotFoundError:
            continue
        if not is_dir or pathrules.writer_problem(name) is not None:
            out.append("%s at the top isn't a writer's folder: clients leave it out"
                       % (name + ("/" if is_dir else "")))
        else:
            stack.append((name + "/", entry.path))
    while stack:
        rel, full = stack.pop()
        try:
            with os.scandir(full) as it:
                entries = list(it)
        except (FileNotFoundError, NotADirectoryError):
            continue
        names = []
        for entry in entries:
            if entry.name.casefold().startswith(STAGE_PREFIX):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
                is_link = entry.is_symlink()
            except FileNotFoundError:
                continue
            path = rel + entry.name + ("/" if is_dir else "")
            names.append((entry.name, is_dir))
            if is_dir:
                stack.append((path, entry.path))
            elif not is_file:
                # the path source refuses them below the top (DESIGN, "The path source")
                out.append("%s is a %s: every client gets nothing until it's removed"
                           % (path, "symlink" if is_link else "special file"))
            try:
                entry.name.encode("utf-8")
            except UnicodeEncodeError:
                # the path source refuses it (DESIGN, "The path source"); shown with \xNN escapes,
                # so the line itself prints anywhere
                out.append("%s isn't valid UTF-8: every client gets nothing until it's renamed"
                           % os.fsencode(path).decode("utf-8", "backslashreplace"))
                continue
            # Windows only: macOS's rule adds only a length limit, which a name from this
            # Linux server (255 bytes at most) never passes
            problem = pathrules.part_problem(entry.name, "windows")
            if problem:
                out.append("%s: %s: Windows clients get nothing until it's renamed"
                           % (path, problem))
        out.extend(_twins(rel, names, pathrules.fold))
    return sorted(out)


def over_limit(files, max_bytes, max_files):
    """{member: the WARN line's text} for each member folder among files (scan's) that holds
    more than the channel's limits. The text names the limit, not the folder's size, so it
    stays one warning while the folder grows."""
    totals = {}
    for path, (size, _) in files.items():
        top, sep, _ = path.partition("/")
        if sep:
            total = totals.setdefault(top, [0, 0])
            total[0] += size
            total[1] += 1
    out = {}
    for member, (size, n) in sorted(totals.items()):
        if size > max_bytes or n > max_files:
            out[member] = charter.skipped_note(
                member, "over the channel's limit of %s"
                % charter.limit_text(max_bytes, max_files), pulled=False)
    return out


def hold_over(new, old, over):
    """new (scan's), with each member folder in over as it was in old: nothing new or gone
    from it is told while it is over the limit."""
    out = {p: v for p, v in new.items() if p.partition("/")[0] not in over}
    out.update((p, v) for p, v in old.items() if p.partition("/")[0] in over)
    return out


def is_entry_file(path):
    """Whether path (relative, with "/") is read for entries: a .md file in a member's
    folder, not at the top."""
    return "/" in path and path.endswith(".md")


def diff(old, new):
    """The lines for what changed from old to new, sorted by path; entry files left out."""
    lines = []
    for path in sorted(set(old) | set(new)):
        if is_entry_file(path):
            continue
        if path not in old:
            lines.append("new %s" % path)
        elif path not in new:
            lines.append("gone %s" % path)
        elif old[path] != new[path]:
            lines.append("changed %s" % path)
    return lines


def _hex(text):
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:HEAD_HEX]


class Marks:
    """The entries told so far: per member folder, the numbers of its own IDs
    seen, every one up to low plus those in more; each ID's [file, heading hash], for the edit
    check (the file None for a head from an older snapshot, which kept the hash only: the
    first file seen with the ID then takes it); the hashes of the entries without an ID of their
    folder (loose), each told once; and the (ID, file) pairs noted as duplicates, kept for this
    run only."""

    def __init__(self, seen=None, heads=None, loose=(), renewed=None):
        self.seen = {f: [s["low"], set(s["more"])] for f, s in (seen or {}).items()}
        self.heads = {i: list(h) if isinstance(h, list) else [None, h]
                      for i, h in (heads or {}).items()}
        self.loose = set(loose)
        self.dups = set()
        # {folder: [the highest number seen of it, the numbers up to it read since]} for each
        # folder whose MEMBER.md #1 heading changed (renew): each of its entries up to that
        # number, read the first time since, is told when its heading differs from the one
        # seen, as a new member's; once all are read, the folder is as any other
        self.renewed = {f: [r["high"], set(r["done"])] for f, r in (renewed or {}).items()}

    def raise_low(self, folder, n):
        """Every number of folder up to n taken as seen."""
        s = self.seen.setdefault(folder, [0, set()])
        if n <= s[0]:
            return
        s[0] = n
        s[1] = {k for k in s[1] if k > n}
        while s[0] + 1 in s[1]:
            s[0] += 1
            s[1].discard(s[0])

    def has(self, folder, n):
        s = self.seen.get(folder)
        return s is not None and (n <= s[0] or n in s[1])

    def add(self, folder, n):
        s = self.seen.setdefault(folder, [0, set()])
        if n <= s[0]:
            return
        s[1].add(n)
        while s[0] + 1 in s[1]:
            s[0] += 1
            s[1].discard(s[0])

    def forget(self, folder):
        """Drops everything seen of folder's own entries: its numbers, its IDs' heads, its
        duplicate notes and its renewal. For a member folder gone from a scan that worked
        (removed as idle, or by hand): one that comes back starts again at #1."""
        self.seen.pop(folder, None)
        self.renewed.pop(folder, None)
        for i in [i for i in self.heads if (entries.parse_id(i) or (None,))[0] == folder]:
            del self.heads[i]
        self.dups = {d for d in self.dups if d[1].partition("/")[0] != folder}

    def renew(self, folder):
        """folder's MEMBER.md holds a #1 with another heading than the one seen: a member of
        that name joined again (its folder removed and made again, or its MEMBER.md made
        again in place). Its numbers seen so far stay, but an entry among them whose heading
        isn't the one seen is new (renewed), not edited; one whose heading is the same stays
        seen, so an old entry kept in place isn't told twice."""
        s = self.seen.get(folder)
        high = max([s[0]] + list(s[1])) if s else 0
        if high:
            self.renewed[folder] = [high, set()]

    def is_renewed(self, folder, n):
        r = self.renewed.get(folder)
        return r is not None and n <= r[0] and n not in r[1]

    def settle(self, folder, n):
        """n of the renewed folder was read again, told as new or kept as seen: an edit of it
        later is an edit again."""
        r = self.renewed[folder]
        r[1].add(n)
        if len(r[1]) >= r[0]:
            del self.renewed[folder]

    def doc(self):
        return {"seen": {f: {"low": s[0], "more": sorted(s[1])}
                         for f, s in sorted(self.seen.items())},
                # a head whose file isn't known yet stays a bare hash, as it came
                "heads": {i: h if h[0] is not None else h[1]
                          for i, h in sorted(self.heads.items())},
                "loose": sorted(self.loose),
                # only when there is one: a snapshot without stays as before
                **({"renewed": {f: {"high": r[0], "done": sorted(r[1])}
                                for f, r in sorted(self.renewed.items())}}
                   if self.renewed else {})}


def others_line(folders):
    """The line for the entries addressed elsewhere, one folder each (with repeats)."""
    n = len(folders)
    return "%d other %s (%s)" % (n, "entry" if n == 1 else "entries",
                                 ", ".join(sorted(set(folders))))


class Told:
    """One round's entry lines: the ones that count, in the entries' time order, and the
    ones that don't."""

    def __init__(self):
        self.entries = []     # (time, path, line number, [line, the lines after it])
        self.edited = []      # the WARN lines for edited entries: they count, once
        self.misplaced = []   # the WARN lines for IDs in another member's folder
        self.duplicates = []  # the notes for an ID already seen in another file
        self.others = []      # the folders of the entries addressed elsewhere
        self.all_from = []    # the folders whose @all was ignored
        self.unread = []      # the entry files that couldn't be read: tried again next round

    def lines(self):
        out = [line for e in sorted(self.entries, key=lambda e: e[:3]) for line in e[3]]
        out += self.edited + self.misplaced + self.duplicates
        if self.others:
            out.append(others_line(self.others))
        if self.all_from:
            out.append("note: @all from %s, not the leader: ignored"
                       % ", ".join(sorted(set(self.all_from))))
        return out

    def counted(self):
        return len(self.entries) + len(self.edited)


class Nexts:
    """The next: lines a work channel's watcher prints right after an entry's line, with the
    flags from me's record (a placeholder without one, as gone_fix), as this box runs vcharon:
    after the leader's CLOSED to @all (CLOSED_NEXT, never to the leader, who closes instead),
    after the leader's HANDOFF to me naming me (HANDOFF_NEXT), and after the leader's LEADER to
    all (LEADER_NEXT). The leader is the chain's of the round: a handoff moves it while a
    watcher runs."""

    def __init__(self, channel, me):
        self.channel = channel
        self.me = me
        flags = channel_cmd.name_flags(channel, me)
        self.closed = platform.runnable(CLOSED_NEXT % (channel, flags, channel, flags))
        self.flags = flags

    def after(self, e, folder, chain):
        """The lines after e's (read in folder, whose @all counts by chain), or []."""
        title = e.title.strip()
        to_all = entries.ALL in e.to and chain.counts_all(folder, e.number)
        if title == CLOSED_TITLE and to_all and folder == chain.leader and self.me != chain.leader:
            return [self.closed]
        top = chain.top()
        low = 0 if top is None or top.term == charter.FIRST_TERM else top.number
        if (title == channels.HANDOFF_TITLE and "@" + self.me in e.to
                and folder == chain.leader and e.number > low
                and dict(reversed(e.header)).get(channels.HANDOFF_KEY) == self.me):
            return [platform.runnable(HANDOFF_NEXT % (folder, self.channel, self.channel,
                                                      self.flags, self.channel, self.flags))]
        if title == channel_cmd.LEADER_TITLE and to_all and folder == chain.leader:
            line = LEADER_NEXT % (folder, self.channel, folder)
            if chain.former(self.me):
                line += LEADER_NEXT_FORMER % folder
            return [line]
        return []


def read_entries(root, paths, marks, me, leader, baseline=False, present=None, closing=None,
                 kind_=kinds.WORK, presence=False):
    """Reads the entries of the entry files paths (relative to root) into marks; returns the
    round's Told. baseline: marks them seen, tells nothing. leader: the round's
    charter.Chain, or the leader's name for a tree that holds no charter: the leader's @all
    is to all, by the charters' terms and entry numbers (kind.Work.may_post_all); a member's
    is ignored, since any member can write anything into its own folder; in a lobby (kind_)
    any member's is to all, and an entry addressed only to its poster is told to nobody, not
    even as an other entry (kind_.silent). present:
    every file in the tree now (None: all those the marks name); an ID's head in a file gone
    from it, or in a file that no longer holds the ID, gives way to the next copy seen.
    closing: the Nexts whose lines follow an entry's (a CLOSED, HANDOFF or LEADER's), or None
    for none. presence: of the entries told to nobody, a JOIN, REJOIN or LEAVE (PRESENCE_TITLES)
    outside MEMBER.md and CHANNEL.md is told as a presence line, which counts."""
    chain = leader if isinstance(leader, charter.Chain) else charter.Chain([], leader)
    told = Told()
    ids = set()
    for path in sorted(paths):
        folder = path.split("/", 1)[0]
        try:
            found = entries.parse_file(os.path.join(root, *path.split("/")))
        except FileNotFoundError:
            continue
        except OSError:
            told.unread.append(path)
            continue
        # an entry moved out of its head's file into one that sorts later: the head lets go,
        # so the copy left takes over and its heading is compared with the one told
        held = {e.id for e in found if e.name == folder}
        for i, h in marks.heads.items():
            if h[0] == path and i not in held:
                h[0] = None
        for e in found:
            head = _hex(e.heading)
            if e.name != folder:
                key = _hex(folder + "/\0" + e.heading)
                if key in marks.loose:
                    continue
                marks.loose.add(key)
                if baseline:
                    continue
                told.others.append(folder)
                if e.name is not None:
                    told.misplaced.append("WARN entry %s in %s/: not its folder's"
                                          % (e.id, folder))
                continue
            known = marks.heads.get(e.id)
            if known is not None and known[0] is None:
                marks.dups.discard((e.id, path))
            if known is not None and known[0] is not None and known[0] != path:
                # one ID in two files: the first in path order stands, the copy read orders;
                # the other's heading is never compared with it, else every change to either
                # file would warn again that it was edited
                stays = present is None or known[0] in present
                if stays and known[0] < path:
                    if (e.id, path) not in marks.dups:
                        marks.dups.add((e.id, path))
                        if not baseline:
                            told.duplicates.append("note: duplicate entry %s in %s: the one in "
                                                   "%s stands" % (e.id, path, known[0]))
                    continue
                # this copy takes the head: it sorts first, or the head's file is gone; below,
                # a heading other than the one told so far warns that it was edited
                marks.dups.discard((e.id, path))
                if stays and (e.id, known[0]) not in marks.dups:
                    marks.dups.add((e.id, known[0]))
                    if not baseline:
                        told.duplicates.append("note: duplicate entry %s in %s: the one in %s "
                                               "stands" % (e.id, known[0], path))
            if e.id in ids:
                # the same ID twice in one file: the first one stands
                continue
            ids.add(e.id)
            # a renewed folder's entry with another heading than the one seen, or with none
            # kept (a lobby drops the heads of day files deleted after 30 days): a new
            # member's; with the same heading, the old one kept in place
            renewed = False
            if marks.is_renewed(folder, e.number):
                renewed = known is None or known[1] != head
                marks.settle(folder, e.number)
            if not renewed and marks.has(folder, e.number):
                if known is not None and known[1] != head and not baseline:
                    told.edited.append("WARN entry %s was edited" % e.id)
                marks.heads[e.id] = [path, head]
                continue
            marks.add(folder, e.number)
            marks.heads[e.id] = [path, head]
            if baseline:
                continue
            where = "%s — %s  (%s)" % (e.id, e.title, path)
            # the leader's end of the channel, its offer of the lead, a new leader's word (to
            # @all with @<me> too, it prints as to you)
            after = closing.after(e, folder, chain) if closing is not None else []
            if kind_.silent(e, folder):
                # every agent rejoins at each session: a wake is a turn for every member, so
                # only a watcher that asked for them (--presence) tells who came and went
                if (presence and e.title in PRESENCE_TITLES
                        and path not in ("%s/%s" % (folder, entries.MEMBER_FILE),
                                         "%s/%s" % (folder, entries.CHANNEL_FILE))):
                    told.entries.append((e.time or "", path, e.line, ["presence: " + where]))
                continue
            if path == "%s/%s" % (folder, entries.MEMBER_FILE):
                # a member's #1, addressed to the leader by design: its JOIN is what tells
                told.others.append(folder)
            elif "@" + me in e.to:
                told.entries.append((e.time or "", path, e.line, ["to you: " + where] + after))
            elif entries.ALL in e.to and kind_.may_post_all(folder, e.number, chain):
                told.entries.append((e.time or "", path, e.line, ["to all: " + where] + after))
            elif entries.ALL in e.to:
                told.all_from.append(folder)
            else:
                told.others.append(folder)
    return told


def stamp(t):
    """A line's time: local, to the second, no zone (entry headings are dated that way)."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def say(line):
    print(line)
    # a Monitor reads a pipe, a background command a file: every line at once
    sys.stdout.flush()


def _root_key(root):
    return os.path.normcase(os.path.realpath(root))


def snapshot_path(root, me, job=None):
    """Where the saved snapshot lives: vcharon's state dir, one file per mailbox job on a client,
    one per writer and tree on the server."""
    if job is not None:
        name = "mailbox-watch-%s.json" % job
    else:
        # normcase(realpath), as the post lock: two spellings of one folder (a link, and on
        # Windows another case) get one lock, so exit 12 and leave's and close's lock checks see
        # every watcher of it. Keep the name: it is v0.1.0's, so a change would lose saved
        # snapshots, and a running watcher's lock.
        key = _root_key(root)
        digest = hashlib.sha256(os.fsencode(key)).hexdigest()[:12]
        name = "mailbox-watch-dir-%s-%s.json" % (me, digest)
    return os.path.join(platform.state_dir(), name)


def _why(e):
    return e.strerror or str(e)


def load_snapshot(path, root, me):
    """(files, saved, note, warnings, error, counted, marks, fix). files and saved are None
    when there is no usable snapshot; note is the line for one that's there but can't be used,
    else None; warnings the texts of the WARN lines shown; error the ERROR line shown last and
    still holding, or None; counted the keys (error_key) that woke --until-change in that
    failing streak; marks the entries told (Marks); fix the text of the fix line shown with
    error, or None. A snapshot without error, counted or fix has none."""
    nothing = [], None, [], None, None
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return (None, None, None) + nothing
    except OSError as e:
        return (None, None, "can't read it: %s" % _why(e)) + nothing
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return (None, None, "it isn't JSON") + nothing
    if not _snapshot_shape(doc):
        return (None, None, "it has another shape") + nothing
    # by the key snapshot_path names it with, not as typed: a restart under another spelling
    # of the same folder (a link, another case) goes on from it
    if _root_key(doc["root"]) != _root_key(root):
        return (None, None, "it is for %s" % doc["root"]) + nothing
    if doc["me"] != me:
        return (None, None, "it is for the member %s" % doc["me"]) + nothing
    return ({k: (v[0], v[1]) for k, v in doc["files"].items()}, doc["saved"], None,
            list(doc["warnings"]), doc.get("error"), list(doc.get("counted") or []),
            Marks(doc["seen"], doc["heads"], doc["loose"], doc.get("renewed")), doc.get("fix"))


def _int(v):
    # JSON's true and false are ints to Python
    return isinstance(v, int) and not isinstance(v, bool)


_SNAPSHOT_KEYS = {"version", "root", "me", "saved", "files", "warnings", "seen", "heads",
                  "loose"}
# keys a snapshot may lack: "error" and "counted" are written only while a round fails, "fix"
# only while its error has one, "renewed" only while a folder is (Marks.renew)
_SNAPSHOT_OPTIONAL = {"error", "counted", "fix", "renewed"}
_HEX = re.compile(r"\A[0-9a-f]{%d}\Z" % HEAD_HEX)


def _strings(v):
    return isinstance(v, list) and all(isinstance(w, str) for w in v)


def _marks_shape(doc):
    seen, heads, loose = doc["seen"], doc["heads"], doc["loose"]
    if not (isinstance(seen, dict) and isinstance(heads, dict) and _strings(loose)):
        return False
    renewed = doc.get("renewed", {})
    if not isinstance(renewed, dict) or not all(
            isinstance(r, dict) and set(r) == {"high", "done"} and _int(r["high"])
            and isinstance(r["done"], list) and all(_int(n) for n in r["done"])
            for r in renewed.values()):
        return False
    for s in seen.values():
        if not (isinstance(s, dict) and set(s) == {"low", "more"} and _int(s["low"])
                and s["low"] >= 0 and isinstance(s["more"], list)
                and all(_int(n) and n > s["low"] for n in s["more"])):
            return False
    return (all(_head_shape(h) for h in heads.values())
            and all(_HEX.match(h) for h in loose))


def _head_shape(h):
    # [file, hash]; an older snapshot's bare hash is taken too (Marks)
    if isinstance(h, list) and len(h) == 2 and isinstance(h[0], str):
        h = h[1]
    return isinstance(h, str) and _HEX.match(h) is not None


def _snapshot_shape(doc):
    if not isinstance(doc, dict) or set(doc) - _SNAPSHOT_OPTIONAL != _SNAPSHOT_KEYS:
        return False
    # null and [] are what "absent" means
    if not (isinstance(doc.get("error"), (str, type(None)))
            and isinstance(doc.get("fix"), (str, type(None)))
            and (doc.get("counted") is None or _strings(doc["counted"]))):
        return False
    if not _strings(doc["warnings"]):
        return False
    if not (_int(doc["version"]) and doc["version"] == SNAPSHOT_VERSION):
        return False
    if not all(isinstance(doc[k], str) for k in ("root", "me", "saved")):
        return False
    files = doc["files"]
    if not isinstance(files, dict):
        return False
    return (all(isinstance(v, list) and len(v) == 2 and _int(v[0]) and _int(v[1])
                for v in files.values()) and _marks_shape(doc))


def snapshot_doc(root, me, files, saved, warns=(), error=None, counted=(), marks=None,
                 fix=None):
    """The snapshot's JSON object, as save_snapshot writes it."""
    doc = {"version": SNAPSHOT_VERSION, "root": root, "me": me, "saved": saved,
           "files": {k: [v[0], v[1]] for k, v in sorted(files.items())},
           "warnings": sorted(warns)}
    doc.update((marks if marks is not None else Marks()).doc())
    if error is not None:
        doc["error"] = error
        if fix is not None:
            doc["fix"] = fix
    if counted:
        doc["counted"] = sorted(counted)
    return doc


def save_snapshot(path, root, me, files, saved, warns=(), error=None, counted=(), marks=None,
                  fix=None):
    """Writes the snapshot atomically: a temp file in the same dir, then os.replace."""
    doc = snapshot_doc(root, me, files, saved, warns, error, counted, marks, fix)
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            # ASCII escapes: a name that isn't valid UTF-8 (a surrogate escape on POSIX) comes
            # back the same
            f.write(json.dumps(doc).encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        if fsops.WINDOWS:
            # a virus scanner may hold the new file open for a moment (32), a program the old
            # one (5), as for every other state file; unretried, --until-change would end with
            # EXIT error
            fsops.retry_in_use(os.replace, tmp, path, codes=fsops.HELD_CODES)
        else:
            os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# how many times take_lock opens the lock file again after it was deleted under it
LOCK_TRIES = 3


def take_lock(path):
    """The held lock on <snapshot>.lock, or None if another watcher holds it. vcharon's own
    lock: the OS drops it when the process dies (DESIGN, "Lock"). On POSIX, the lock is held on
    the file the path names once it is taken: leave and close delete the file while they hold
    it (channel_cmd.drop_held), so one opened just before that would be a lock on a deleted
    file, while the next taker locks a new one. Such a lock is let go and the file opened
    again; still not the path's file after LOCK_TRIES opens, None. The lock taken, this
    process's PID goes into the file when it may (Lock.write_pid), for _locked's line to
    name."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    name = path + ".lock"
    for _ in range(LOCK_TRIES):
        lk = Lock.open(name)
        try:
            held = lk.try_acquire()
            if held and not _same_file(lk.fd, name):
                lk.release()
                continue
        except BaseException:
            lk.release()
            raise
        if not held:
            lk.release()
            return None
        lk.write_pid()
        return lk
    return None


def _same_file(fd, path):
    """Whether the open fd is the file path names now. Windows can't delete an open file, so
    there it always is."""
    if fsops.WINDOWS:
        return True
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return False
    held = os.fstat(fd)
    return (st.st_dev, st.st_ino) == (held.st_dev, held.st_ino)


# vcharon watch C --stop's request: a file beside the snapshot's lock, in the state dir, never
# in a channel (StopRequest)
STOP_SUFFIX = ".stop"
# how often a waiting watcher looks for a request, and the stop for the lock coming free: a
# watcher between rounds sees one within this
STOP_POLL = 0.5
# how long the stop waits for the lock to come free: a streaming child gets STOP_WAIT after its
# stdin closes, then TERM_WAIT after a SIGTERM; a --no-stream round's sync under way, or a
# --once check's, runs to its end first, which may take longer
STOP_TIMEOUT = 30
# the stop's line when the lock came free with the request still there: its holder ended on
# its own, never having read it
STOP_NOT_TAKEN = ("the lock's holder ended without taking the request (a create, join, leave or "
                  "close, a --once check, or an older vcharon's watcher)")
# the stop's fix when the lock is still held after STOP_TIMEOUT; the guide's section it names
# has each CLI's own way to stop a background command
STOP_FIX = ("a watcher of an older version doesn't read the request, and one may still be in a "
            "sync: stop it in its own session (Ctrl-C, or your CLI's way to stop a background "
            "command), or by the PID if one is shown once you checked it is vcharon's watcher "
            "(vcharon guide watch, \"Stopping it\"); or run vcharon watch %s --stop %s again")


class StopRequest:
    """A stop asked by vcharon watch C --stop: a file at <snapshot>.stop. A file, not a signal:
    it reaches a watcher in another PID namespace (Codex's Linux sandbox runs each command in
    its own), and gives every OS the watcher's EXIT line (DESIGN, "The watcher in a channel").
    The watcher drops a stale one under its lock at its start (clear), looks for one at the top
    of each round and while it waits (asked, sleep), and removes it when it sees it."""

    def __init__(self, state):
        self.path = state + STOP_SUFFIX
        self.seen = False

    def clear(self):
        """Removes a request left from before this start (a stop that timed out, or was
        killed): it must not end this watcher."""
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def asked(self):
        """True once a request was seen; the file is removed then. A request that can't be
        removed (another error than its absence) is looked for again next time."""
        if not self.seen:
            try:
                os.unlink(self.path)
            except OSError:
                return False
            self.seen = True
        return True

    def sleep(self, seconds):
        """time.sleep(seconds), cut short by a request: looked for every STOP_POLL s. The
        default sleep of the watch and of its streaming child's backoff; a test's own sleep
        leaves only the checks between rounds."""
        end = time.monotonic() + seconds
        while not self.asked():
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, STOP_POLL))


def ask_stop(state, timer=time.monotonic, sleep=time.sleep, asked=None):
    """vcharon watch C --stop on the snapshot path state: None when no watcher holds its lock
    (nothing written: the check takes the lock and lets go of it at once); else (pid, stopped,
    taken): the PID the holder wrote into its lock (Lock.holder_pid), or None; whether the lock
    came free within STOP_TIMEOUT; and whether the holder took the request (a watcher removes it
    when it sees it), so a lock let go by a holder that ended on its own isn't told as a stop.
    asked(pid): called once the request is written. The request is
    removed on every way out, a timed-out one too: a holder that isn't a watcher (a create,
    join, leave or close, a --once check, an older vcharon's watcher) never takes it, and the
    next start would only clear it."""
    lock = state + ".lock"
    if not channel_cmd.held(lock):
        return None
    pid = Lock.holder_pid(lock)
    request = state + STOP_SUFFIX
    try:
        try:
            os.close(os.open(request, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                             0o600))
        except OSError as e:
            raise fsops.error(e, request) from None
        if asked is not None:
            asked(pid)
        end = timer() + STOP_TIMEOUT
        while channel_cmd.held(lock):
            if timer() >= end:
                return pid, False, False
            sleep(STOP_POLL)
        try:
            os.unlink(request)
        except FileNotFoundError:
            # the watcher took it
            return pid, True, True
        except OSError:
            pass
        return pid, True, False
    finally:
        try:
            os.unlink(request)
        except OSError:
            pass


def output_in_tree(tree, streams=None):
    """The path, inside the channel tree and with "/", of the regular file one of streams
    (sys.stdout and sys.stderr by default: where the watcher's lines go) writes to, or None.
    A watcher's output in the channel goes to every member, its watching line puts this
    machine's path there, and each of its writes is a change line in the other watchers.
    Pipes, terminals, devices and files elsewhere are fine. Files are told by (st_dev, st_ino),
    which os.lstat fills on Windows too (DirEntry.stat leaves them 0 there); a 0 st_ino
    can't be compared. The walk follows no link, and runs once, at the start."""
    wanted = set()
    for stream in (sys.stdout, sys.stderr) if streams is None else streams:
        try:
            st = os.fstat(stream.fileno())
        except (AttributeError, TypeError, ValueError, OSError):
            # no file descriptor (a test's StringIO, a closed stream, pythonw's None, a
            # stand-in whose fileno isn't an int)
            continue
        if stat.S_ISREG(st.st_mode) and st.st_ino:
            wanted.add((st.st_dev, st.st_ino))
    if not wanted:
        return None
    for top, _dirs, files in os.walk(tree):
        for name in files:
            path = os.path.join(top, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode) and (st.st_dev, st.st_ino) in wanted:
                return os.path.relpath(path, tree).replace(os.sep, "/")
    return None


class _Watch:
    """One channel tree's snapshots, the entries told, the error shown last, and the saved
    snapshot."""

    def __init__(self, root, me, out, clock, fold=False, state=None, check=None, leader=None,
                 gone=None, timer=time.monotonic, hold=None, suffix="", folder_limits=None,
                 closing=None, kind_=kinds.WORK, presence=False, hold_quiet=False):
        self.root = root
        self.me = me
        # a watcher without --until-change or --once, whose every line is an agent's turn
        # under a Monitor: the lines that wake nobody (the other entries, the files that
        # aren't entries) are held, and printed merged just before the next line (flush).
        # The folders of the other entries held, one each; and the files as of the last
        # file lines printed (None: none held) and as of the last round
        self.hold_quiet = hold_quiet
        self.held_others = []
        self.held_base = None
        self.held_files = None
        # the channel's kind: whose @all is to all, what is told to nobody, and whether the
        # marks are kept short (_prune)
        self.kind = kind_
        # --presence: other members' JOIN, REJOIN and LEAVE are told (read_entries)
        self.presence = presence
        # a local member's: (max bytes, max files) of each other member's folder; one over
        # them is held as it was (hold_over), with a WARN line while it lasts
        self.folder_limits = folder_limits
        # streaming: an error of RETRY_KEYS counts once it has held hold seconds in a
        # row by timer, not in its second round; and the watching line's end
        self.timer = timer
        self.hold = hold
        self.key_since = None
        self.suffix = suffix
        # whose @all is to all while the tree holds no charter (a remote member before its
        # first pull): the record's; else the charters' chain, read each round
        self.leader = leader
        # the next: lines after a CLOSED, HANDOFF or LEADER entry (Nexts), or None
        self.closing = closing
        self.marks = Marks()
        self.out = out
        self.clock = clock
        self.fold = fold
        # server mode: warnings(root, me), and the texts of the WARN lines shown and still
        # holding
        self.check = check
        self.warns = set()
        # the saved snapshot's path; None keeps nothing
        self.state = state
        # the ERROR line shown last and still holding, and whether it came from the saved
        # snapshot and the first round hasn't shown it again yet
        self.error = None
        self.restored = False
        # the fix line's text shown with that error, or None; and server mode's fix for a
        # channel folder that's gone, printed after its ERROR line
        self.fix = None
        self.gone = gone
        # whether the last round's error was the channel gone (its fix is CHANNEL_GONE_HINT's):
        # the watch ends with EXIT closed
        self.closed = False
        # whether the streaming child exited because vcharon was updated: EXIT updated
        self.updated = False
        # whether a stop request came while the streaming child's round was awaited: EXIT
        # stopped
        self.stopped = False
        # a --once check's round whose sync found the job busy: the lines it ends with
        self.busy = None
        # In the failing streak: the keys (error_key) that counted as a change, saved with the
        # snapshot; the keys that never count in it (the start's own error); and the key of
        # the round before, for a TRANSPORT error's second round.
        self.counted = set()
        self.quiet = set()
        self.last_key = None
        self.save_error = None
        self.snap = None
        # the saved time of the last snapshot whose scan worked
        self.saved_at = None
        # what the last save wrote, its saved time aside (save)
        self._written = None

    def say(self, line):
        self.flush()
        self._print(line)

    def _print(self, line):
        # every line, not only the fields from the tree: a name or title can reach a line by
        # many ways (an entry line, a file line, a WARN, a sync's error)
        self.out("%s %s" % (stamp(self.clock()), pathrules.printable(line)))

    def flush(self):
        """Prints the quiet lines held (hold_quiet), merged, in a round's order: one other
        entries line for them all, then a file line for each file whose state differs from
        the last file lines printed, as one round's diff would give it (a file new and gone
        again since then gives none)."""
        others, base, files = self.held_others, self.held_base, self.held_files
        # cleared first: a line that fails to print is not printed again by the next
        self.held_others, self.held_base, self.held_files = [], None, None
        if others:
            self._print(others_line(others))
        if base is not None:
            for line in diff(base, files):
                self._print(line)

    def start(self, fresh=False):
        """The first snapshot: the saved one, or a scan. True if it came from the saved one,
        so the first round comes at once."""
        if self.state is not None and not fresh:
            files, saved, note, warns, error, counted, marks, fix = load_snapshot(
                self.state, self.root, self.me)
            if note is not None:
                self.say("note: ignoring the saved snapshot %s: %s"
                         % (platform.tilde(self.state), note))
            if files is not None:
                self.snap = files
                self.marks = marks
                self.saved_at = saved
                # shown again by the first round if it still holds, then not a change
                self.error = error
                self.fix = fix
                self.restored = error is not None
                # its key, if it woke the agent, doesn't again; a saved network blip's second
                # round in a row still does
                self.counted = set(counted)
                # what is on disk now, as save() would build it, so a first round that changes
                # nothing doesn't write it again: its saved time stays the watching line's since
                self.warns = set(warns)
                self._written = self._doc()
                self.say("watching %s, %d files in other folders, since %s%s"
                         % (platform.tilde(self.root), len(files), saved, self.suffix))
                # shown again, as a reminder; the first round clears what's gone
                for text in sorted(self.warns):
                    self.say("WARN %s" % text)
                return True
        try:
            warns = self._baseline()
        except OSError as e:
            # the start's own error, like its warnings, is a baseline: not a change
            self.status(*self._error(e), baseline=True)
            warns = []
        self.say("watching %s, %d files in other folders%s%s"
                 % (platform.tilde(self.root), len(self.snap or {}),
                    ", fresh start" if fresh else "", self.suffix))
        self.warns = set(warns)
        for text in sorted(self.warns):
            self.say("WARN %s" % text)
        self.save()
        return False

    def _baseline(self):
        """The no-snapshot start's look, which join's first_look shares, so the snapshot join
        saves is the one a start would: the tree as it is now into snap, its entries into the
        marks, told to nobody. Returns the WARN texts. A root that isn't there gives an empty
        snap; any other error on it raises OSError."""
        try:
            # a folder over the limits already is a baseline too: held as it is now, its
            # entries seen, so once it's back under only what came since is told
            first = scan(self.root, self.me, self.fold)
            self.snap, over = self._limited(first, first)
            # the entries there already are a baseline: told to nobody
            self.entries(self.snap, list(self.snap), baseline=True)
            warns = self.check(self.root, self.me) if self.check is not None else []
            return list(warns) + list(over)
        except FileNotFoundError:
            # not there yet: the first sync makes it
            self.snap = {}
            return []

    def _created(self):
        """create's look: only the files at the top of the tree into snap, no entry marked,
        and the check's WARN texts (returned). Every member folder is newer than the claim, so
        each one's entries, a member's JOIN that create's own down sync brought too, are new to
        the leader's first start; the top's files and warnings are not, else that start would
        show them as new and count the warnings as a change."""
        try:
            self.snap = {p: v for p, v in scan(self.root, self.me, self.fold).items()
                         if "/" not in p}
            warns = self.check(self.root, self.me) if self.check is not None else []
            return list(warns)
        except FileNotFoundError:
            self.snap = {}
            return []

    def entries(self, files, paths, baseline=False):
        """Reads the entry files among paths into the marks; returns the round's Told. A file
        that couldn't be read leaves files, so the next round reads it again."""
        # each folder's highest number seen before this round: the cap of _prune's floor
        prior = {f: max([s[0]] + list(s[1])) for f, s in self.marks.seen.items()}
        # each round: a handoff moves the lead while the watcher runs. The own folder's
        # CHANNEL.md counts too (a former leader's, or the taker's own)
        told = read_entries(self.root, [p for p in paths if is_entry_file(p)], self.marks,
                            self.me, charter.chain(self.root, self.leader), baseline, files,
                            self.closing, self.kind, self.presence)
        for path in told.unread:
            files.pop(path, None)
        if self.kind.prune_heads:
            self._prune(files, told.unread, prior)
        return told

    def _prune(self, files, unread, prior):
        """A lobby's marks kept short, for a channel that never ends (DESIGN, "The lobby"):
        the head of an entry whose file isn't in files (the whole tree now) is dropped, since a
        day file deleted after 30 days doesn't come back; and in each folder, the numbers below
        the smallest one in its day files, up to the highest one seen before this round
        (prior), are taken as seen. The cleanup deletes the oldest day files first, so a gap it
        leaves closes one round after the watcher first sees past it; the cap lets an entry that
        lags one round behind a higher-numbered day-file entry still be printed. A folder with
        a file that couldn't be read (unread) is skipped. Only day files count: a founder's
        CHANNEL.md #2, or an old --file file, stays for good and would pin the low mark. Else a
        member that joins after another's cleanup keeps every later number of that folder in
        its list for good."""
        low = {}
        for i, head in list(self.marks.heads.items()):
            path = head[0]
            if path is None:
                continue
            if path not in files and path not in unread:
                # a file that couldn't be read is still there: dropping its heads would have
                # a renewed folder tell its entries as new once it reads again
                del self.marks.heads[i]
                continue
            folder, _, name = path.partition("/")
            if kinds.day_of(name) is None:
                continue
            found = entries.parse_id(i)
            if found is not None and (folder not in low or found[1] < low[folder]):
                low[folder] = found[1]
        skip = {path.partition("/")[0] for path in unread}
        for folder, n in low.items():
            if folder not in skip:
                self.marks.raise_low(folder, min(n - 1, prior.get(folder, 0)))

    def round(self):
        """Prints what reached the member since the last good scan. Returns (the error line of
        a scan that failed, which keeps the last snapshot, or None; its fix line's text, or
        None; the number of lines that count)."""
        try:
            new, over = self._limited(scan(self.root, self.me, self.fold), self.snap or {})
            warns = set(self.check(self.root, self.me)) if self.check is not None else set()
            warns |= over
        except OSError as e:
            return self._error(e) + (0,)
        if self.gone is not None:
            # a local member's own folder, which the scan leaves out: removed (as idle, or by
            # hand) while the channel stays, the watch ends as for a closed channel
            own = os.path.join(self.root, self.me)
            try:
                os.lstat(own)
            except FileNotFoundError:
                return "ERROR your folder %s is gone" % platform.tilde(own), self.gone, 0
            except OSError:
                pass
        baseline = self.snap is None
        old = self.snap or {}
        changed = [p for p in new if p not in old or old[p] != new[p]]
        self._forget_members(new, changed)
        told = self.entries(new, changed, baseline)
        added = ["WARN %s" % text for text in sorted(warns - self.warns)]
        # what isn't an entry, a non-.md file, is shown but wakes nobody: in a channel an
        # entry announces it
        files = diff(old, new) if not baseline else []
        if self.hold_quiet and not baseline:
            # held, for the next line to print (flush, which say calls)
            self.held_others += told.others
            told.others = []
            if files and self.held_base is None:
                self.held_base = old
            if self.held_base is not None:
                self.held_files = new
            files = []
        lines = told.lines() + files
        counted = told.counted()
        if not baseline:
            # a new warning is a change: --until-change wakes the agent for it
            counted += len(added)
        for line in lines + added:
            # on a baseline (the start's scan failed) only the warnings are shown, and they
            # aren't a change
            self.say(line)
        for text in sorted(self.warns - warns):
            self.say("WARN cleared: %s" % text)
        self.snap = new
        self.warns = warns
        return None, None, counted

    def _forget_members(self, files, changed):
        """Drops the marks (Marks.forget) of each member folder gone from files, a scan that
        worked (a folder with no file left is gone too: it holds no entry to mark), and renews
        (Marks.renew) each whose MEMBER.md, among changed, holds a <folder>#1 with another
        heading than the one seen: a member of that name joined again, so its entries with a
        heading not seen are told as new, not taken as seen or as edited."""
        present = {p.partition("/")[0] for p in files if "/" in p}
        for folder in [f for f in self.marks.seen if f not in present]:
            self.marks.forget(folder)
        for path in changed:
            folder, _, rest = path.partition("/")
            if rest != entries.MEMBER_FILE:
                continue
            try:
                found = entries.parse_file(os.path.join(self.root, folder, rest))
            except OSError:
                continue
            first = next((e for e in found if e.name == folder and e.number == 1), None)
            known = self.marks.heads.get(first.id) if first is not None else None
            if known is not None and known[1] != _hex(first.heading):
                self.marks.renew(folder)

    def _limited(self, new, old):
        """(new with the folders over the limits held as in old, the WARN texts of those)."""
        if self.folder_limits is None:
            return new, set()
        over = over_limit(new, *self.folder_limits)
        if not over:
            return new, set()
        return hold_over(new, old, over), set(over.values())

    def status(self, error, fix=None, baseline=False):
        """A failed round's error line once, until its text changes, with its fix line (fix,
        the text) right after it; "ok again" after it.
        Returns 1 if this round is a change for --until-change, else 0. An error counts once
        per key (error_key) in a failing streak, and one of RETRY_KEYS only in its second failed
        round in a row, so a one-round network blip wakes nobody; "ok again" counts only if an
        error of the streak counted. The keys counted are saved, so the saved error, which the
        first round after a restart prints again if it still holds, doesn't count again: else
        every restart would wake the agent while a down stays blocked. The
        start's own error never counts. The fix line is shown with its error, and never
        counts or decides when the error is shown again. Streaming (hold set), "its
        second failed round in a row" is "once it has held hold seconds in a row"."""
        change = 0
        if error is not None:
            if error != self.error or self.restored:
                self.say(error)
                if fix is not None:
                    # the fix's own line, then the log's, kept apart so the fix's command
                    # can be run as printed
                    text, _, log = fix.partition(LOG_SEP)
                    self.say("  fix: %s" % text)
                    if log:
                        self.say("  log: %s" % platform.tilde(log))
            key = error_key(error)
            again = self.last_key == key
            if not again:
                self.key_since = self.timer()
            held = again and (self.hold is None or self.timer() - self.key_since >= self.hold)
            if baseline:
                self.quiet.add(key)
            elif (key not in self.counted and key not in self.quiet
                  and (key not in RETRY_KEYS or held)):
                self.counted.add(key)
                change = 1
            self.last_key = key
        else:
            if self.error is not None:
                self.say("ok again")
                change = 1 if self.counted else 0
            self.counted = set()
            self.quiet = set()
            self.last_key = None
            self.key_since = None
        self.error = error
        self.fix = fix if error is not None else None
        self.closed = error is not None and is_gone(fix)
        self.restored = False
        return change

    def told(self):
        """Whether the error shown counted already in this streak: the agent was woken for
        it, so its rounds don't feed --max-errors, and a long block ends only by a change,
        "ok again" or --max-minutes."""
        return self.error is not None and error_key(self.error) in self.counted

    def save(self, scanned=True):
        """Saves the snapshot, after the round's lines: a crash in between prints them again
        at the next start, never loses them. scanned False: the round's scan failed, so the
        files and their saved time stay as they were; only the error shown changes. A failed
        save is shown once, until it works. Returns False if it failed. A snapshot that
        holds what the last save wrote, its saved time aside, isn't written again (a
        streaming watch has a round every 2 s), so its saved time is that of the last round
        that changed it: what it holds is still true for every round since."""
        if self.state is None or self.snap is None:
            return True
        same = self._doc()
        if same == self._written and self.save_error is None:
            return True
        saved = stamp(self.clock()) if scanned or self.saved_at is None else self.saved_at
        try:
            save_snapshot(self.state, self.root, self.me, self.snap, saved, self.warns,
                          self.error, self.counted, self.marks, self.fix)
        except OSError as e:
            line = "ERROR can't save the snapshot %s: %s" % (platform.tilde(self.state), _why(e))
            if line != self.save_error:
                self.say(line)
            self.save_error = line
            return False
        self.save_error = None
        self.saved_at = saved
        self._written = same
        return True

    def _doc(self):
        """The snapshot as save would write it, its saved time aside, as compared text."""
        return json.dumps(snapshot_doc(self.root, self.me, self.snap, None, self.warns,
                                       self.error, self.counted, self.marks, self.fix),
                          sort_keys=True)

    def _error(self, e):
        """(the ERROR line, the fix's text or None) of an error on the scan: the fix for
        server mode's channel folder gone, which is how a closed channel looks there (close
        renames the folder, then deletes it). Not for an error below it, which scan skips,
        nor for any other error on it (permission, ...)."""
        fix = self.gone if isinstance(e, FileNotFoundError) else None
        return "ERROR can't read %s: %s" % (platform.tilde(self.root), _why(e)), fix


def _loop(w, every, sleep, step, timer, at_once, until_change, max_minutes, max_errors, rounds,
          error_seconds=None, start=None, updated=None, orphaned=None, stopped=None):
    """Runs rounds; returns the exit code. step() runs one round and returns (change lines,
    failed, saved): failed is None for a skipped (busy) round; saved is False if the snapshot
    couldn't be saved. The limits are checked between rounds, never during one. error_seconds
    (streaming): --until-change's EXIT error comes after that many seconds of failed
    rounds, by timer, in place of max_errors rounds. start: the timer's value the limits count
    from, if the caller took it (a streaming child's --max-minutes deadline counts from it
    too). updated(): whether vcharon's code changed since the start (install.Watchdog),
    asked at the top of each round, before any other work: EXIT updated (DESIGN, "Running
    watchers"); orphaned(): whether a binary's bootloader parent is gone, asked next: EXIT
    orphaned. stopped(): whether vcharon watch C --stop asked it to end (StopRequest.asked),
    asked first at the top of each round and again after each round: EXIT stopped."""
    start = timer() if start is None else start
    errors = 0
    # error_seconds: the time of the failed rounds in a row, each from the end of the round
    # before; a told or busy round neither adds nor resets, as it neither counts nor resets
    # errors
    failing = 0.0
    last = start
    done = 0
    while rounds is None or done < rounds:
        if done or not at_once:
            sleep(every)
        # first: a watcher asked to stop is not to be started again, whatever else happened
        if stopped is not None and stopped():
            return _exit_as(w, "stopped", EXIT_STOPPED)
        if updated is not None and updated():
            return _exit_as(w, "updated", EXIT_UPDATED)
        if orphaned is not None and orphaned():
            return _exit_as(w, "orphaned", EXIT_ORPHANED)
        changes, failed, saved = step()
        done += 1
        if w.stopped or (stopped is not None and stopped()):
            # a request that came during the round (a --no-stream sync is a wait nothing cuts
            # short): the round's lines are printed and saved by now; first, as at the top
            return _exit_as(w, "stopped", EXIT_STOPPED)
        if w.updated:
            # the streaming child saw it first: its round brought nothing
            return _exit_as(w, "updated", EXIT_UPDATED)
        if w.closed:
            # in every mode, before the rules below: a closed channel's rule is "don't
            # restart; leave", not a change's "restart, then read"; nor is it counted, so a
            # restart from the saved error ends the same way
            return _exit_as(w, "closed", EXIT_CLOSED)
        now = timer()
        if failed:
            errors += 1
            failing += now - last
        elif failed is not None:
            errors = 0
            failing = 0.0
        last = now
        if until_change and not saved:
            # the change lines, if any, and the save's ERROR came before. Unsaved, every
            # restart would print the same changes again: a loop of EXIT change.
            return _exit_as(w, "error", EXIT_ERROR)
        if until_change and changes:
            return _exit_as(w, "change", EXIT_CHANGE)
        if until_change and (errors >= max_errors if error_seconds is None
                             else failing >= error_seconds):
            # the error line came before: a failed round's, shown when it first came
            return _exit_as(w, "error", EXIT_ERROR)
        if max_minutes is not None and timer() - start >= max_minutes * 60:
            return _exit_as(w, "quiet %d min" % max_minutes, EXIT_QUIET)
    return 0


# how every EXIT line starts (exit_line)
EXIT_PREFIX = "EXIT "


def exit_line(kind, code):
    """The watcher's last line, `EXIT <kind> (exit <code>)`, and sync --repeat's EXIT updated
    and orphaned: the code is the process's own, since an agent's tool may report another
    (DESIGN, "The watcher in a channel"). Readers match on the `EXIT <kind>` start."""
    return "%s%s (exit %d)" % (EXIT_PREFIX, kind, code)


def _exit_as(w, kind, code):
    """Prints the EXIT line of kind, then returns code, the watcher's exit code."""
    w.say(exit_line(kind, code))
    return code


def _once(w, step, updated=None, orphaned=None):
    """A --once check: one round, at once, then the exit code. Its ending, after the round's
    lines: updated, orphaned and closed as in _loop; an unsaved snapshot, EXIT error (the next
    check would print the same lines again); a change, EXIT change; a busy sync (w.busy, its
    lines), EXIT error; an error that still holds, EXIT error, never "nothing new": one round
    can't wait out a network blip, so a check during an outage must not look quiet; else EXIT
    nothing new."""
    if updated is not None and updated():
        return _exit_as(w, "updated", EXIT_UPDATED)
    if orphaned is not None and orphaned():
        return _exit_as(w, "orphaned", EXIT_ORPHANED)
    changes, _failed, saved = step()
    if w.updated:
        return _exit_as(w, "updated", EXIT_UPDATED)
    if w.closed:
        return _exit_as(w, "closed", EXIT_CLOSED)
    if not saved:
        return _exit_as(w, "error", EXIT_ERROR)
    if changes:
        return _exit_as(w, "change", EXIT_CHANGE)
    if w.busy is not None:
        for line in w.busy:
            w.say(line)
        return _exit_as(w, "error", EXIT_ERROR)
    if w.error is not None:
        # its ERROR line came before: the round printed it, as a restored error is printed
        # again by the first round
        return _exit_as(w, "error", EXIT_ERROR)
    return _exit_as(w, "nothing new", EXIT_NOTHING)


def _not_restored(w, channel, flags):
    """A --once check whose start found no saved snapshot it could use (its note line says
    why), though _need_snapshot found one under the lock (a read that failed only the second
    time): the start took a baseline, so the round can't tell what came before it, and the next
    check would find that baseline. So ONCE_BAD_FIX's line, as _need_snapshot's refusal
    gives it."""
    w.say(FIX + platform.runnable(ONCE_BAD_FIX % (channel, flags, channel, flags)))
    return _exit_as(w, "error", EXIT_ERROR)


def _locked(w, state, channel, flags_of):
    """The lock on the saved snapshot, or None after the ERROR and fix lines if another watcher
    has it. flags_of: the membership's flags for the fix's stop command, called only then."""
    try:
        lk = take_lock(state)
    except OSError as e:
        raise fsops.error(e, state + ".lock")
    if lk is None:
        # create, join, leave and close hold this lock while they run (DESIGN, "Create, join,
        # leave, close"). The text up to `mailbox (` stays the line's start: the exit-12 line is
        # matched on it. The holder's PID, when it wrote one, so the user (or agent) can find
        # that process
        pid = Lock.holder_pid(state + ".lock")
        # The lock's path with the home as ~: agents quote this line into channel entries.
        w.say("ERROR another watcher is running on this mailbox (%s), or a create, join, "
              "leave or close of this member%s"
              % (platform.tilde(state + ".lock"), " (PID %d)" % pid if pid else ""))
        w.say(FIX + platform.runnable(LOCKED_FIX % (channel, flags_of())))
    return lk


def watch_dir(root, me, every, out=say, sleep=None, rounds=None, clock=time.time,
              timer=time.monotonic, fresh=False, until_change=False, max_minutes=None,
              max_errors=10, folder_limits=None, updated=None, orphaned=None, once=False,
              kind_=None, presence=False, note=None, on_start=None):
    """Server mode: a server member's channel as it is on disk; root is the channel's
    folder, as main passes it. rounds: stop after that many (tests). folder_limits: (max
    bytes, max files) of each other member's folder; one over them is held as it was, with a
    WARN line. updated, orphaned: _loop's. once: a --once check (_once), refused (VCharonError)
    with no usable saved snapshot. kind_: the channel's, from the caller's record; None reads
    it as the leader is read (server_kind). presence: --presence's (read_entries). sleep: the
    wait between rounds, StopRequest.sleep unless a test gives one. Returns the exit code.
    Refused (VCharonError) unless root/me/ holds MEMBER.md; root gone (a closed channel) is the
    ERROR and fix lines and EXIT closed, before any lock or snapshot."""
    gone = gone_fix(root, me)
    try:
        os.scandir(root).close()
    except FileNotFoundError as e:
        # as a round that finds it gone: the OS's own (localized) text
        w = _Watch(root, me, out, clock, gone=gone)
        w.status(*w._error(e))
        return _exit_as(w, "closed", EXIT_CLOSED)
    except OSError:
        # there, but not a folder or not readable: server_leader says what's wrong
        pass
    leader = server_leader(root, me)
    if kind_ is None:
        kind_ = server_kind(root, me, leader)
    state = snapshot_path(root, me)
    # only a check prints them (its refusal and fix lines)
    flags = channel_cmd.name_flags(os.path.basename(root), me) if once else None
    if once:
        _need_snapshot(state, root, me, os.path.basename(root), flags)
    w = _dir_watch(root, me, out, clock, leader, folder_limits, gone=gone, kind_=kind_,
                   presence=presence, hold_quiet=not (until_change or once))
    request = StopRequest(state)
    if sleep is None:
        sleep = request.sleep
    lk = _locked(w, state, os.path.basename(root),
                 lambda: flags or channel_cmd.name_flags(os.path.basename(root), me))
    if lk is None:
        return EXIT_LOCKED
    try:
        # under the lock: a request from before this start is stale
        request.clear()
        if once:
            # again under the lock, where no writer can change it: one spoilt since the check
            # above is refused before the start saves a baseline over it
            _need_snapshot(state, root, me, os.path.basename(root), flags)
        if note is not None:
            out("%s %s" % (stamp(clock()), pathrules.printable(note)))
        if on_start is not None:
            on_start()
        at_once = w.start(fresh)

        def step():
            error, fix, changes = w.round()
            changes += w.status(error, fix)
            # a failed scan saves too: the error shown must survive a restart
            saved = w.save(scanned=error is None)
            if error is None:
                stamp_local(root, me, every)
            return changes, None if w.told() else error is not None, saved

        if once:
            if not at_once:
                return _not_restored(w, os.path.basename(root), flags)
            return _once(w, step, updated, orphaned)
        return _loop(w, every, sleep, step, timer, at_once, until_change, max_minutes,
                     max_errors, rounds, updated=updated, orphaned=orphaned,
                     stopped=request.asked)
    finally:
        try:
            _last_flush(w)
        finally:
            lk.release()


def _dir_watch(root, me, out, clock, leader, folder_limits, gone=None, kind_=kinds.WORK,
               presence=False, hold_quiet=False):
    """A local member's _Watch, for its watcher and for first_look: one place for the choices
    the saved snapshot depends on (the check, the folder limits, the kind), so join saves the
    snapshot the watcher's start would. A difference there isn't caught when it loads: the
    first round would show a false WARN or held folder, and count it as a change."""
    return _Watch(root, me, out, clock, state=snapshot_path(root, me), check=warnings,
                  leader=leader, gone=gone, folder_limits=folder_limits,
                  closing=_nexts(os.path.basename(root), me, kind_), kind_=kind_,
                  presence=presence, hold_quiet=hold_quiet)


def _job_watch(job, local, me, leader, channel, out, clock, timer=time.monotonic, hold=None,
               suffix="", kind_=kinds.WORK, presence=False, hold_quiet=False):
    """A remote member's _Watch, for its watcher and for first_look (_dir_watch says why
    one place): the fold, and the check, which is the members its last pull left out for
    their size, as the sync saved them after its down (a WARN each while it lasts, in both
    modes: a streaming sync prints no notes)."""
    return _Watch(local, me, out, clock, fold=FOLDS, state=snapshot_path(local, me, job),
                  leader=leader, timer=timer, hold=hold, suffix=suffix,
                  check=lambda root, me: charter_state.left_out_notes(job),
                  closing=_nexts(channel, me, kind_), kind_=kind_,
                  presence=presence, hold_quiet=hold_quiet)


def _last_flush(w):
    """The quiet lines still held (_Watch.flush) when the watch ends with no EXIT line of its
    own: a Ctrl-C or SIGTERM, whose EXIT interrupted command.py prints after this, a crash, or a
    test's last round. A stdout that is gone drops them, as it drops that line, and the error
    that ends the watch stays the one cli.py sees."""
    try:
        w.flush()
    except (OSError, ValueError):
        pass


def _discard(line):
    pass


def first_look(record, section, created=False, keep=False):
    """join's and create's snapshot for the member's watcher, saved before its first start, so
    that start goes on from the join (or create) and prints what came in between, even after a
    sync by hand; with a start's own baseline it would be taken as seen and never printed.
    Called with the watcher's lock held (join and create hold it to their end). record: the
    member's; section its remote section (unused for a local member). A join's is the look a
    start without a snapshot takes (_Watch._baseline); create's, _created's. keep: a rejoin's,
    whose snapshot, if usable, is kept as it is, so its start still prints what came while no
    watcher ran. Returns the Marks saved (the entries the snapshot takes as seen), or None when
    it kept one. Raises OSError for a scan or a save that failed, VCharonError for a record or
    section that can't be read. It never stamps the member's last-watched time: no watcher
    ran."""
    me = record["name"]
    kind_ = kinds.of(record)
    if record["ssh"] is None:
        root = channel_cmd.local_root(record)
        limits = channel_cmd.channel_limits(record)
        w = _dir_watch(root, me, _discard, time.time, record["leader"],
                       (limits["max_mb"] * charter.MB, limits["max_files"]), kind_=kind_)
    else:
        local, me, leader, channel = mailbox_of(section)
        w = _job_watch(section, local, me, leader, channel, _discard, time.time, kind_=kind_)
    if keep and load_snapshot(w.state, w.root, w.me)[0] is not None:
        return None
    warns = w._created() if created else w._baseline()
    # save_snapshot itself, not w.save(), which shows a failure as a watcher's ERROR line
    save_snapshot(w.state, w.root, w.me, w.snap, stamp(w.clock()), warns, marks=w.marks)
    return w.marks


def marked(marks, folder, entry):
    """Whether marks (first_look's) take entry, read in folder's files, as seen: by its number
    when it is folder's own, else by the key read_entries keeps for an entry without an ID of
    its folder."""
    if entry.name == folder:
        return marks.has(folder, entry.number)
    return _hex(folder + "/\0" + entry.heading) in marks.loose


def _need_snapshot(state, root, me, channel, flags):
    """A --once check's refusal, before the lock (so a watcher holding it doesn't hide it) and
    again under it, before a start could save a baseline over it, when the snapshot state was
    never saved, or is there but can't be used for root and me (load_snapshot's note)."""
    files, _saved, note = load_snapshot(state, root, me)[:3]
    if files is not None:
        return
    if note is None:
        raise VCharonError("config", ONCE_NO_SNAPSHOT % me,
                           ONCE_BAD_FIX % (channel, flags, channel, flags))
    raise VCharonError("config", ONCE_BAD_SNAPSHOT % (state, note),
                       ONCE_BAD_FIX % (channel, flags, channel, flags))


def stamp_local(root, me, every):
    """A local member's round read its channel folder root: the member's last-watched stamp,
    when root is a channel in this machine's channel root or its shared root (channels.root_of,
    as the helper finds it); else, and on any failure, nothing: a stamp never stops or delays a
    watch, nor prints a line (DESIGN, "The watcher in a channel")."""
    try:
        top = channels.root_of(root)
        if top is None:
            return
        channels.stamp_seen(top, os.path.basename(os.path.normpath(root)), me,
                            "local %d" % every)
    except (OSError, VCharonError):
        pass


def sync_argv(sync_args, repeat=None):
    """The child's argv: vcharon sync <sync_args>, started as this vcharon is (self_argv),
    never through PATH (DESIGN, "Launch rules"); with repeat, --repeat <repeat>. sync_args: the
    channel, and the --project and --role that find this membership."""
    argv = platform.self_argv() + ["sync"] + list(sync_args)
    if repeat is not None:
        argv += ["--repeat", str(repeat)]
    return argv


def parse_failure(code, lines, job):
    """(exit code, its error line, that line's fix) of a sync's output lines: the first
    line that starts with ERROR, else the first that isn't blank; the fix is the text of that
    ERROR line's "  fix: " line, with its "  log: " path after it, since a fix can point
    at lines the watcher doesn't show (ssh's other messages); a log with no fix gives one
    that names the log; else None. No line at all: the exit code, with silent_fix's logs.
    Both are None for code 0. One parser for a sync's stderr and a streamed round's lines."""
    if code == 0:
        return 0, None, None
    for i, line in enumerate(lines):
        if line.startswith("ERROR"):
            fix = log = None
            # the error's own lines are indented: the connection's last words ("  | ") and
            # the done line can come between it and its fix (command.py's show_error)
            for after in lines[i + 1:]:
                if not after.startswith("  "):
                    break
                if after.startswith(FIX) and fix is None:
                    fix = after[len(FIX):].strip() or None
                elif after.startswith(LOG) and log is None:
                    log = after[len(LOG):].strip() or None
            if log is not None:
                fix = fix + LOG_SEP + log if fix else LOG_ONLY_FIX + log
            return code, line.strip(), fix
    for line in lines:
        if line.strip():
            return code, line.strip(), None
    return code, "ERROR vcharon sync of %s exited with %d" % (job, code), silent_fix(job)


def silent_fix(job):
    """The fix for a sync child that exited without a word (killed from outside: on Windows a
    process ended that way exits 1): the logs it and its jobs write, which hold what it did
    up to then."""
    logs = platform.log_dir()
    # printed only (the watcher's fix line, post's WARN), with the home as ~
    return ("look at %s, %s and %s; if it happens again, tell your user"
            % tuple(platform.tilde(os.path.join(logs, name)) for name in
                    [job + suffix + ".log" for suffix in config.MAILBOX_JOBS] + ["vcharon.log"]))


def run_sync(job, sync_args, pace=None, once=False):
    """(exit code, its error line, that line's fix) of one sync of the section job, from its
    stderr (parse_failure). All but the code are None on success. Through fsops.run, in a
    session of its own: past RUN_TIMEOUT, or on Ctrl-C, its whole process group is ended on
    POSIX, and in a binary that is the bootloader and the Python process it starts, which would
    otherwise run on holding the job's locks, so every later round would be busy. SIGTERM
    first, up to TERM_WAIT before the SIGKILL, so the bootloader removes its unpack folder.
    Windows kills the bootloader alone; a binary's Python process then ends itself
    (install.exit_with_parent) (DESIGN, "Running watchers"). pace: the watcher's, for
    WATCH_ENV. once: a --once check's, capped at ONCE_TIMEOUT, its fixes ONCE_*_FIX; else
    RUN_TIMEOUT as it is at the call."""
    timeout = ONCE_TIMEOUT if once else RUN_TIMEOUT
    again = (sync_args[0], " ".join(sync_args[1:]))
    env = platform.child_env()
    if pace is not None:
        env[WATCH_ENV] = pace
    try:
        ran = fsops.run(sync_argv(sync_args), timeout, new_session=True, env=env,
                        term_wait=TERM_WAIT)
    except OSError as e:
        return (1, "ERROR couldn't start vcharon: %s" % (e.strerror or e),
                platform.runnable(ONCE_START_FIX % again if once else START_FIX))
    if ran.rc is None:
        return (1, "ERROR vcharon sync of %s didn't finish within %d s" % (job, timeout),
                platform.runnable(ONCE_TIMEOUT_FIX % again if once else SYNC_TIMEOUT_FIX))
    return parse_failure(ran.rc, ran.err.decode("utf-8", "replace").splitlines(), job)


# POSIX: the streaming child gets a session of its own, so Stream can end its whole process
# group (_end)
GROUP = os.name != "nt"
# how long a child that didn't end after its stdin closed gets after SIGTERM, before the kill;
# also a --no-stream round's sync, after its timeout or a Ctrl-C (run_sync)
TERM_WAIT = fsops.TERM_WAIT


def _spawn(argv, env):
    """The streaming child: stdin, stdout and stderr as pipes, bytes (decoded by the
    readers); on POSIX the leader of a new session (_end). Not fsops.run, the one way vcharon
    runs other programs elsewhere: the child's rounds are read line by line while it runs,
    and fsops.run gives a program's output only once it has ended (DESIGN, "Rules for the
    code")."""
    extra = {"start_new_session": True} if GROUP else {}
    return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, **extra)


def _end(proc, term_wait=TERM_WAIT):
    """Ends a child that didn't end on its own, and waits for it. In a binary the child is
    the bootloader, and a kill of it alone leaves the Python process it started running,
    holding the pipes and the job's locks (DESIGN, "Running watchers"). So on POSIX: SIGTERM
    first, which the bootloader passes on, so both end the usual way and the unpack folder
    goes; then, after it ended or term_wait passed, SIGKILL to what is left of the process
    group, when the child leads one (_spawn's session). The group is killed before the child
    is reaped: until then its pid, the group's id, can't go to another process. Windows:
    TerminateProcess ends the bootloader alone, and a binary's Python process ends itself at
    once (install.exit_with_parent); _close doesn't wait for it."""
    if GROUP:
        leads = _leads_group(proc)
        # os.kill, not proc.terminate, which reaps a child that has just exited
        if proc.returncode is None:
            try:
                os.kill(proc.pid, signal.SIGTERM)
            except OSError:
                pass
        fsops.exited(proc, term_wait)
        if leads:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
            return
    try:
        proc.kill()
    except OSError:
        pass
    proc.wait()


def _leads_group(proc):
    """Whether the running child leads its own process group: a child started without a
    session of its own (a test's) shares this process's group."""
    try:
        return proc.returncode is None and os.getpgid(proc.pid) == proc.pid
    except OSError:
        return False


def _lines_of(stream):
    """stream's lines, as bytes with their line end, read from its file descriptor: a thread
    blocked in a buffered reader holds that reader's lock, so closing it would wait for the
    thread, and the interpreter can abort at exit."""
    fd = stream.fileno()
    rest = b""
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        rest += chunk
        *done, rest = rest.split(b"\n")
        for line in done:
            yield line + b"\n"
    if rest:
        yield rest


class _ErrTail:
    """One child's stderr: its last 20 lines, and how many it has had. Each child has its own,
    so a slow reader of an old child can't leak lines into the next one's."""

    def __init__(self):
        self.lines = collections.deque(maxlen=20)
        self.count = 0

    def since(self, mark):
        """The lines after the first mark of them (as many as are kept)."""
        n = self.count - mark
        return list(self.lines)[-n:] if n > 0 else []


class Stream:
    """A streaming watch's child: one long-lived `vcharon sync C --repeat
    <every>`. A reader thread puts its stdout's lines in a queue, another keeps stderr's last
    20. Each ROUND <code> line ends one round; when the child exits, it's started again after
    BACKOFF's wait. spawn, sleep and timer are the tests' to replace."""

    def __init__(self, job, sync_args, every, spawn=_spawn, sleep=time.sleep,
                 timer=time.monotonic, stop_wait=STOP_WAIT, pace=None, stopped=None):
        self.job = job
        # StopRequest.asked of the watcher: looked for while a round is awaited (next_round)
        self.stopped = stopped
        # the watcher's pace, for WATCH_ENV
        self.pace = pace
        self.argv = sync_argv(sync_args, repeat=every)
        self.every = every
        self.spawn = spawn
        self.sleep = sleep
        self.timer = timer
        self.stop_wait = stop_wait
        self.proc = None
        # the child's exits since the last round that worked: picks the wait before the next
        self.exits = 0
        self._lines = None
        self._threads = []
        self._err = _ErrTail()
        # the current child's stderr lines that came before its last round
        self._err_mark = 0
        # the mark of the round before the last, None before the second round
        self._prev_mark = None
        # the current child's ROUND lines, and the code of its last one: a child that exits
        # with it, saying nothing more, exited by design (next_round)
        self._rounds = 0
        self._last_code = None

    def _start(self):
        # vcharon's own prints in UTF-8, on Windows too (the gbk lesson); a binary's child
        # unpacks its own copy (platform.child_env)
        env = platform.child_env(dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
        if self.pace is not None:
            env[WATCH_ENV] = self.pace
        proc = self.spawn(self.argv, env)
        self.proc = proc
        self._lines = queue.Queue()
        self._err = _ErrTail()
        self._err_mark = 0
        self._prev_mark = None
        self._rounds = 0
        self._last_code = None
        # each reader with the pipe it reads: _close leaves a pipe open while its reader runs
        self._threads = [(threading.Thread(target=self._read_out, args=(proc.stdout, self._lines),
                                           name="watch-stdout", daemon=True), proc.stdout),
                         (threading.Thread(target=self._read_err, args=(proc.stderr, self._err),
                                           name="watch-stderr", daemon=True), proc.stderr)]
        for t, _ in self._threads:
            t.start()

    @staticmethod
    def _read_out(stream, lines):
        try:
            for raw in _lines_of(stream):
                lines.put(raw.decode("utf-8", "replace").rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        finally:
            lines.put(None)

    @staticmethod
    def _read_err(stream, tail):
        try:
            for raw in _lines_of(stream):
                tail.lines.append(raw.decode("utf-8", "replace").rstrip("\r\n"))
                tail.count += 1
        except (OSError, ValueError):
            pass

    def next_round(self, deadline=None):
        """(code, error line, fix) of the child's next round, as run_sync gives them, after
        starting the child if none runs; None when deadline (by timer, --max-minutes) passes
        before the round: during the wait before a start, or before its ROUND line, when the
        child is stopped. A child that exits with the code of its last ROUND line, a failed
        one, saying nothing more on stdout or stderr, is started again without a round of its
        own: vcharon sync --repeat exits so after a round that left its session unusable, and
        the round said why. Its own rule decides, not the error's text (DESIGN, "Repeated
        syncs"). An exit with EXIT_UPDATED is UPDATED: vcharon was replaced. STOPPED: a stop
        request came during the wait before a start, or before the ROUND line; the child is
        left running for the watch's way out to stop. Any other exit (a round cut off, an exit
        before its first round, a crash after a round) is one round, with its error line from
        stdout or stderr (never the child's own EXIT line)."""
        pending = []
        while True:
            if self.proc is None:
                if self.exits:
                    wait = BACKOFF[min(self.exits, len(BACKOFF)) - 1]
                    left = None if deadline is None else deadline - self.timer()
                    if left is not None and left < wait:
                        # --max-minutes ends the watch during the wait
                        if left > 0:
                            self.sleep(left)
                        return None
                    self.sleep(wait)
                    if self.stopped is not None and self.stopped():
                        # asked during the wait: no child to start
                        return STOPPED
                try:
                    self._start()
                except OSError as e:
                    self.exits += 1
                    return (1, "ERROR couldn't start vcharon: %s" % (e.strerror or e),
                            platform.runnable(START_FIX))
            line = self._next_line(deadline)
            if line is _LATE:
                # --max-minutes: on time, whatever the round under way does (a dying link
                # can take 45 s, a hung helper idle_timeout)
                self.stop()
                return None
            if line is _STOPPED:
                # the watch's way out stops the child (watch_job)
                return STOPPED
            if line is _STUCK:
                # no round for too long: the child is stuck; vcharon's own timeouts didn't end it
                self.stop()
                self.exits += 1
                return 1, ("ERROR vcharon sync of %s didn't finish within %d s"
                           % (self.job, RUN_TIMEOUT)), platform.runnable(SYNC_TIMEOUT_FIX)
            if line is None:
                err = self._err
                code = self._reap()
                self.exits += 1
                if code == EXIT_UPDATED:
                    # vcharon sync --repeat saw vcharon replaced under it
                    return UPDATED
                if not self._rounds:
                    # an exit before the first round: a config error, say, on stderr
                    return parse_failure(code, pending + err.since(0), self.job)
                if (pending or err.since(self._err_mark) or not code
                        or code != self._last_code):
                    # stderr and stdout are two pipes: lines written after the last ROUND may
                    # have been read before it was, so with none after its mark, those after
                    # the round before's; never what came before the first round (a note on
                    # a skipped channels.d/ file), else the generic line
                    late = err.since(self._err_mark)
                    if not late and self._prev_mark is not None:
                        late = err.since(self._prev_mark)
                    return parse_failure(code, pending + late, self.job)
                continue
            m = _ROUND.match(line)
            if m is None:
                # the child's own EXIT updated or orphaned: its exit code tells this watch
                # what happened, and the line relayed as a round's error would read as this
                # watcher's last line
                if not line.startswith(EXIT_PREFIX):
                    pending.append(line)
                continue
            code = int(m.group(1))
            self._prev_mark = self._err_mark if self._rounds else None
            self._rounds += 1
            self._err_mark = self._err.count
            got = parse_failure(code, pending, self.job)
            self._last_code = code
            if code == 0:
                self.exits = 0
            return got

    def _next_line(self, deadline=None):
        """The child's next stdout line; None at its end; _STOPPED once a stop request came
        (stopped), _LATE once deadline passes, _STUCK after RUN_TIMEOUT and a wait with no line
        (both by timer). Waits in short steps, so a Ctrl-C gets through on Windows too, and a
        request is seen within STOP_POLL."""
        since = self.timer()
        while True:
            try:
                return self._lines.get(timeout=STOP_POLL)
            except queue.Empty:
                if self.stopped is not None and self.stopped():
                    return _STOPPED
                now = self.timer()
                if deadline is not None and now >= deadline:
                    return _LATE
                if now - since >= RUN_TIMEOUT + self.every:
                    return _STUCK

    def _reap(self):
        """The ended child's exit code, once its readers have caught up."""
        proc, self.proc = self.proc, None
        try:
            code = proc.wait(self.stop_wait)
        except subprocess.TimeoutExpired:
            # stdout ended but the child didn't: a leftover holds nothing we need
            _end(proc)
            code = proc.returncode
        self._close(proc)
        return code

    def _close(self, proc):
        """Closes the child's pipes, once their readers are done. A pipe whose reader still
        runs after the wait stays open, left to the reader (a daemon thread): something the
        child left behind holds its other end, and closing it under the reader could read a
        file that reuses its descriptor next."""
        for t, _ in self._threads:
            t.join(2)
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        for t, stream in self._threads:
            if stream is None or t.is_alive():
                continue
            try:
                stream.close()
            except OSError:
                pass

    def stop(self):
        """Ends the child, on every way out of the watch: its stdin closed, so it ends after
        its round under way, then up to stop_wait seconds, then a kill (whose round's held
        log lines are lost; vcharon's session lines are in the job's log already), of its whole
        process group on POSIX (_end). A watcher that is killed closes the pipe the same way;
        the child then ends at its next wait."""
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(self.stop_wait)
        except subprocess.TimeoutExpired:
            _end(proc)
        self._close(proc)


# Stream._next_line's answers besides a line and None
_LATE = object()
_STUCK = object()
_STOPPED = object()
# Stream.next_round's answer for a child that exited because vcharon was updated
UPDATED = object()
# and for a stop request that came while it waited (StopRequest)
STOPPED = object()


def mailbox_of(job):
    """(local tree, me, leader, channel) of the channel section job, read through vcharon's own
    config code."""
    cfg = config.load()
    if job not in cfg.mailboxes:
        skip = cfg.skipped_for(job)
        if skip is not None:
            # a broken channels.d/ file: its own error, as the sync's
            raise skip.error
        raise VCharonError("config", "%s has no channel section [%s]"
                           % (config.channels_dir(cfg.path), job),
                           hint="join the channel again, with the --project and --role you "
                           "joined with: it writes the section")
    box = cfg.jobs[cfg.mailboxes[job][0]].mailbox
    return (plugin.Ctx("local").resolve(box.local, "mailbox.local"), box.me, box.leader,
            box.channel)


def server_leader(root, me):
    """The leader of a local member's channel: its record's (vcharon join --local wrote it),
    else its MEMBER.md's. Refused if root/me/ holds no MEMBER.md: a local member's watch reads
    a channel member's folder only."""
    member = os.path.join(root, me, entries.MEMBER_FILE)
    channel = os.path.basename(root)
    if not entries.own_folder(member, top=os.path.join(root, me)):
        # a root that's gone never gets here: watch_dir ends with EXIT closed. The own folder
        # gone is post's and read's not_found, with the leave fix: join refuses the record of
        # a folder the channel no longer has, so neither a rejoin nor the user brings it back
        try:
            os.lstat(os.path.join(root, me))
        except FileNotFoundError:
            raise VCharonError("not_found", "your folder %s in the channel is gone"
                               % os.path.join(root, me), gone_fix(root, me)) from None
        except OSError:
            pass
        raise VCharonError("channel", "%s isn't there: your folder in the channel holds it, once "
                           "vcharon join --local has written it" % member,
                           "ask the user: your folder in %s lost its %s"
                           % (channel, entries.MEMBER_FILE))
    record = None if pathrules.writer_problem(channel) else channel_cmd.read_record(channel, me)
    if record is not None:
        return record["leader"]
    try:
        found = entries.parse_file(member)
    except OSError as e:
        raise fsops.error(e, member)
    for key, value in (found[0].header if found else []):
        if key == "leader" and pathrules.writer_problem(value) is None:
            return value
    raise VCharonError("channel", "%s names no leader, and there's no record of %s in %s"
                       % (member, me, channel), "ask the user")


def server_kind(root, me, leader):
    """The kind of a local member's channel: its record's, else (no record: server_leader
    read the leader from MEMBER.md) the one the leader's CHANNEL.md says."""
    channel = os.path.basename(root)
    record = None if pathrules.writer_problem(channel) else channel_cmd.read_record(channel, me)
    if record is not None:
        return kinds.of(record)
    return kinds.of_name(charter.read(os.path.join(root, leader), leader).get("kind"))


def gone_fix(root, me):
    """A local member's fix line for a channel folder that's gone: the sync's text for a
    closed channel, with the leave command's flags from me's record (a placeholder without
    one: name_flags never raises), and the command as this box runs vcharon."""
    channel = os.path.basename(root)
    return platform.runnable(channel_cmd.CHANNEL_GONE_HINT
                             % (channel, channel_cmd.name_flags(channel, me)))


def _nexts(channel, me, kind_):
    """A work channel's Nexts for me; None in a lobby, where a CLOSED is chat and nobody
    leads."""
    return Nexts(channel, me) if kind_.closing_line else None


def is_gone(fix):
    """Whether a fix line is the one for a channel that's gone: CHANNEL_GONE_HINT's,
    told by its start, which neither platform.runnable nor run_sync's log part changes.
    The sync swaps that hint in only for a channel job's not_found on up's sink root or
    down's source root; a local member's scan gives it only for FileNotFoundError on
    the channel's folder."""
    if not fix:
        return False
    return fix.startswith(channel_cmd.CHANNEL_GONE_PREFIX)


def watch_job(job, sync_args, every, out=say, sleep=None, run=None, rounds=None,
              clock=time.time, timer=time.monotonic, fresh=False, until_change=False,
              max_minutes=None, max_errors=10, stream=False, spawn=_spawn, stop_wait=STOP_WAIT,
              updated=None, orphaned=None, once=False, kind_=kinds.WORK, presence=False,
              note=None, on_start=None):
    """A remote member: sync the channel section job, then compare the local tree with the
    round before. Returns the exit code. sync_args: what follows `vcharon sync` for this
    membership. stream: the rounds are those of one long-lived `vcharon sync C --repeat
    <every>` (Stream; spawn starts it, sleep waits before a restart), in place of a
    run(job, sync_args) every `every` seconds; the wake rules then count time by timer.
    updated: _loop's; a streaming child's exit with EXIT_UPDATED ends the watch the same
    way. orphaned: _loop's. once: a --once check (_once): one sync, never streamed, capped at
    ONCE_TIMEOUT; refused (VCharonError) with no usable saved snapshot. run: run_sync with the
    watcher's pace, unless a test gives one. kind_: the channel's, from the caller's record.
    presence: --presence's (read_entries). sleep: the wait between --no-stream's rounds and
    before a streaming child's restart, StopRequest.sleep unless a test gives one."""
    stream = stream and not once
    if run is None:
        def run(job, sync_args):
            return run_sync(job, sync_args, pace="run %d" % every, once=once)
    local, me, leader, channel = mailbox_of(job)
    state = snapshot_path(local, me, job)
    flags = " ".join(sync_args[1:])
    if once:
        _need_snapshot(state, local, me, sync_args[0], flags)
    w = _job_watch(job, local, me, leader, channel, out, clock, timer=timer,
                   hold=STREAM_HOLD if stream else None,
                   suffix=", syncing every %d s" % every if stream else "", kind_=kind_,
                   presence=presence, hold_quiet=not (until_change or once))
    request = StopRequest(state)
    if sleep is None:
        sleep = request.sleep
    lk = _locked(w, state, sync_args[0], lambda: flags)
    if lk is None:
        return EXIT_LOCKED
    child = None
    try:
        # under the lock: a request from before this start is stale
        request.clear()
        if once:
            # again under the lock, where no writer can change it: one spoilt since the check
            # above is refused before the start saves a baseline over it
            _need_snapshot(state, local, me, sync_args[0], flags)
        if note is not None:
            out("%s %s" % (stamp(clock()), pathrules.printable(note)))
        if on_start is not None:
            on_start()
        # before the first run, so what it brings shows as new
        restored = w.start(fresh)
        if once and not restored:
            return _not_restored(w, sync_args[0], flags)
        error_seconds = None
        # one value for the loop's limits and the child's deadline: the loop can't go round
        # again at the deadline
        start = timer()
        if stream:
            child = Stream(job, sync_args, every, spawn=spawn, sleep=sleep, timer=timer,
                           stop_wait=stop_wait, pace="stream %d" % every,
                           stopped=request.asked)
            deadline = None if max_minutes is None else start + max_minutes * 60
            error_seconds = max_errors * STREAM_ERROR_ROUND

            def run(job, sync_args):
                return child.next_round(deadline)

            # the child waits between rounds itself
            def sleep(seconds):
                return None

        def step():
            got = run(job, sync_args)
            if got is None:
                # --max-minutes passed before the child's round: no round
                return 0, None, True
            if got is UPDATED:
                w.updated = True
                return [], None, True
            if got is STOPPED:
                w.stopped = True
                return [], None, True
            code, line, fix = got
            if once and code == BUSY:
                w.busy = [ONCE_BUSY % sync_args[0], FIX + platform.runnable(
                    ONCE_BUSY_FIX % (sync_args[0], " ".join(sync_args[1:])))]
            # a failed run may still have brought files, so the scan comes either way; a
            # failed run's error line is the one shown, not the scan's
            error, scan_fix, changes = w.round()
            if code == BUSY:
                # the agent's own run holds the job's lock: a skipped round, not an error,
                # unless the scan failed too
                if error is not None:
                    changes += w.status(error, scan_fix)
                failed = None if error is None else True
            else:
                changes += w.status(*((line, fix) if code != 0 else (error, scan_fix)))
                failed = code != 0 or error is not None
            if failed and w.told():
                # the agent was woken for this error: not one for --max-errors
                failed = None
            # a failed scan saves too: the error shown must survive a restart
            saved = w.save(scanned=error is None)
            return changes, failed, saved

        if once:
            return _once(w, step, updated, orphaned)
        # the client's first round runs at once, as it always did
        return _loop(w, every, sleep, step, timer, True, until_change, max_minutes,
                     max_errors, rounds, error_seconds, start=start, updated=updated,
                     orphaned=orphaned, stopped=request.asked)
    finally:
        # every way out: any EXIT, Ctrl-C, a crash; the lock even if the stop fails
        try:
            if child is not None:
                child.stop()
        finally:
            try:
                # after the child's stop, so they come just before EXIT interrupted
                _last_flush(w)
            finally:
                lk.release()


def utf8_output():
    """Every line in UTF-8, whatever the console's code page (a Windows client's may be 936):
    a name the code page can't hold must not stop the watch."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass
