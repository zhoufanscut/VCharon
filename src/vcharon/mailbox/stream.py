"""Sync child process management for remote watchers: run_sync, Stream and stderr parsing;
client."""

from __future__ import annotations

import collections
import os
import queue
import re
import signal
import subprocess
import threading
import time

from .. import channels, client_env, config, install, platform
from .. import proc as proc_mod
from ..command import EXIT_PREFIX
from . import snapshot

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
# the waits before starting the vcharon sync --repeat child again after it exited; back to the
# first after a round that worked
BACKOFF = (2, 4, 8, 16, 30)
# how long the child may take to end after its stdin closes, before it's killed
STOP_WAIT = 10
# the child's line that ends one round: the sync's exit code for it
_ROUND = re.compile(r"\AROUND (\d+)\Z")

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

# POSIX: the streaming child gets a session of its own, so Stream can end its whole process
# group (_end)
GROUP = os.name != "nt"
# how long a child that didn't end after its stdin closed gets after SIGTERM, before the kill;
# also a --no-stream round's sync, after its timeout or a Ctrl-C (run_sync)
TERM_WAIT = proc_mod.TERM_WAIT

# Stream._next_line's answers besides a line and None
_LATE = object()
_STUCK = object()
_STOPPED = object()
# Stream.next_round's answer for a child that exited because vcharon was updated
UPDATED = object()
# and for a stop request that came while it waited (StopRequest)
STOPPED = object()


def sync_argv(sync_args, repeat=None):
    """The child's argv: vcharon sync <sync_args>, started as this vcharon is (self_argv),
    never through PATH (DESIGN, "Launch rules"); with repeat, --repeat <repeat>. sync_args: the
    channel, and the --project and --role that find this membership."""
    argv = client_env.self_argv() + ["sync"] + list(sync_args)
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
    logs = client_env.log_dir()
    # printed only (the watcher's fix line), with the home as ~
    return ("look at %s, %s and %s; if it happens again, tell your user"
            % tuple(platform.tilde(os.path.join(logs, name)) for name in
                    [job + suffix + ".log" for suffix in config.MAILBOX_JOBS] + ["vcharon.log"]))


def run_sync(job, sync_args, pace=None, once=False):
    """(exit code, its error line, that line's fix) of one sync of the section job, from its
    stderr (parse_failure). All but the code are None on success. Through proc.run, in a
    session of its own: past RUN_TIMEOUT, or on Ctrl-C, its whole process group is ended on
    POSIX, and in a binary that is the bootloader and the Python process it starts, which would
    otherwise run on holding the job's locks, so every later round would be busy. SIGTERM
    first, up to TERM_WAIT before the SIGKILL, so the bootloader removes its unpack folder.
    Windows kills the bootloader alone; a binary's Python process then ends itself
    (install.exit_with_parent) (DESIGN, "Running watchers"). pace: the watcher's, for
    channels.WATCH_ENV. once: a --once check's, capped at ONCE_TIMEOUT, its fixes ONCE_*_FIX; else
    RUN_TIMEOUT as it is at the call."""
    timeout = ONCE_TIMEOUT if once else RUN_TIMEOUT
    again = (sync_args[0], " ".join(sync_args[1:]))
    env = client_env.child_env()
    if pace is not None:
        env[channels.WATCH_ENV] = pace
    try:
        ran = proc_mod.run(sync_argv(sync_args), timeout, new_session=True, env=env,
                           term_wait=TERM_WAIT)
    except OSError as e:
        return (1, "ERROR couldn't start vcharon: %s" % (e.strerror or e),
                client_env.runnable(ONCE_START_FIX % again if once else START_FIX))
    if ran.rc is None:
        return (1, "ERROR vcharon sync of %s didn't finish within %d s" % (job, timeout),
                client_env.runnable(ONCE_TIMEOUT_FIX % again if once else SYNC_TIMEOUT_FIX))
    return parse_failure(ran.rc, ran.err.decode("utf-8", "replace").splitlines(), job)


def spawn(argv, env):
    """The streaming child: stdin, stdout and stderr as pipes, bytes (decoded by the
    readers); on POSIX the leader of a new session (_end). Not proc.run, the one way vcharon
    runs other programs elsewhere: the child's rounds are read line by line while it runs,
    and proc.run gives a program's output only once it has ended (DESIGN, "Rules for the
    code")."""
    extra = {"start_new_session": True} if GROUP else {}
    return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, **extra)


def _end(p, term_wait=TERM_WAIT):
    """Ends a child that didn't end on its own, and waits for it. In a binary the child is
    the bootloader, and a kill of it alone leaves the Python process it started running,
    holding the pipes and the job's locks (DESIGN, "Running watchers"). So on POSIX: SIGTERM
    first, then, after it ended or term_wait passed, SIGKILL to what is left of the process
    group, when the child leads one (spawn's session, via proc.end). The group is killed before
    the child is reaped: until then its pid, the group's id, can't go to another process.
    Windows: TerminateProcess ends the bootloader alone, and a binary's Python process ends
    itself at once (install.exit_with_parent); _close doesn't wait for it."""
    if GROUP and proc_mod.leads_group(p):
        proc_mod.end(p, True, term_wait)
        p.wait()
        return
    try:
        if GROUP and term_wait and p.returncode is None:
            # A test child without a session of its own shares this process's group:
            # signal only it.
            try:
                os.kill(p.pid, signal.SIGTERM)
            except OSError:
                pass
            else:
                proc_mod.exited(p, term_wait)
    finally:
        try:
            p.kill()
        except OSError:
            pass
        p.wait()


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

    def __init__(self, job, sync_args, every, spawn=spawn, sleep=time.sleep,
                 timer=time.monotonic, stop_wait=STOP_WAIT, pace=None, stopped=None):
        self.job = job
        # StopRequest.asked of the watcher: looked for while a round is awaited (next_round)
        self.stopped = stopped
        # the watcher's pace, for channels.WATCH_ENV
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
        # unpacks its own copy (client_env.child_env)
        env = client_env.child_env(dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
        if self.pace is not None:
            env[channels.WATCH_ENV] = self.pace
        p = self.spawn(self.argv, env)
        self.proc = p
        self._lines = queue.Queue()
        self._err = _ErrTail()
        self._err_mark = 0
        self._prev_mark = None
        self._rounds = 0
        self._last_code = None
        # each reader with the pipe it reads: _close leaves a pipe open while its reader runs
        self._threads = [(threading.Thread(target=self._read_out, args=(p.stdout, self._lines),
                                           name="watch-stdout", daemon=True), p.stdout),
                         (threading.Thread(target=self._read_err, args=(p.stderr, self._err),
                                           name="watch-stderr", daemon=True), p.stderr)]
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
                            client_env.runnable(START_FIX))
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
                           % (self.job, RUN_TIMEOUT)), client_env.runnable(SYNC_TIMEOUT_FIX)
            if line is None:
                err = self._err
                code = self._reap()
                self.exits += 1
                if code == install.EXIT_UPDATED:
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
                return self._lines.get(timeout=snapshot.STOP_POLL)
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
        p, self.proc = self.proc, None
        try:
            code = p.wait(self.stop_wait)
        except subprocess.TimeoutExpired:
            # stdout ended but the child didn't: a leftover holds nothing we need
            _end(p)
            code = p.returncode
        self._close(p)
        return code

    def _close(self, p):
        """Closes the child's pipes, once their readers are done. A pipe whose reader still
        runs after the wait stays open, left to the reader (a daemon thread): something the
        child left behind holds its other end, and closing it under the reader could read a
        file that reuses its descriptor next."""
        for t, _ in self._threads:
            t.join(2)
        try:
            if p.stdin is not None:
                p.stdin.close()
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
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(self.stop_wait)
        except subprocess.TimeoutExpired:
            _end(p)
        self._close(p)
