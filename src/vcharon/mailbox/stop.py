"""vcharon watch C --stop: request file beside a watcher's lock and polling helper; client."""

from __future__ import annotations

import os
import time

from .. import fsops
from ..lock import Lock
from . import snapshot

# vcharon watch C --stop's request: a file beside the snapshot's lock, in the state dir, never
# in a channel (StopRequest)
STOP_SUFFIX = ".stop"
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
            time.sleep(min(left, snapshot.STOP_POLL))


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
    if not snapshot.held(lock):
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
        while snapshot.held(lock):
            if timer() >= end:
                return pid, False, False
            sleep(snapshot.STOP_POLL)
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
