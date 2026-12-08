"""Running other programs with timeouts, process-group cleanup and output decoding; both ends."""

from __future__ import annotations

import codecs
import collections
import locale
import os
import signal
import subprocess
import time

WINDOWS = os.name == "nt"

# What proc.run gives back: the exit code (None when the timeout killed the program), and
# stdout and stderr as bytes.
Ran = collections.namedtuple("Ran", "rc out err")

# How long run() waits for a killed program's output after its timeout.
KILL_WAIT = 5
# The grace a caller passes as run()'s term_wait for a program that may be a one-file binary:
# up to this long after SIGTERM, so its bootloader removes its unpack folder before the kill.
TERM_WAIT = 3


def _kill(proc, group):
    """Kills proc; with group (POSIX, a new session), its whole process group, so a child it
    started, such as ssh's ProxyCommand, can't hold the pipes open."""
    if group:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def leads_group(proc):
    """Whether the running child leads its own process group: a child started without a
    session of its own (a test's) shares this process's group."""
    try:
        return proc.returncode is None and os.getpgid(proc.pid) == proc.pid
    except OSError:
        return False


def exited(proc, timeout):
    """Waits up to timeout seconds for the child to exit, without reaping it."""
    if WINDOWS:
        return
    until = time.monotonic() + timeout
    while proc.returncode is None:
        try:
            if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                return
        except ChildProcessError:
            return
        if time.monotonic() >= until:
            return
        time.sleep(0.05)


def end(proc, group, term_wait):
    """Kills proc as _kill does; with term_wait and group, SIGTERM to the process group first,
    then up to term_wait seconds for proc to exit, so a binary's bootloader can remove its
    unpack folder, which it can't after a SIGKILL (DESIGN, "Running watchers"). The leader
    isn't reaped before the SIGKILL: until then its pid, the group's id, can't go to another
    process. The SIGKILL is in a finally, so a second Ctrl-C during the wait still sends it."""
    try:
        if term_wait and group and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
            else:
                exited(proc, term_wait)
    finally:
        _kill(proc, group)


def run(argv, timeout, new_session=False, env=None, term_wait=0):
    """Runs argv, an argument list and never a shell line, with an empty pipe closed at once as
    stdin and stdout and stderr captured; returns a Ran. env: the program's environment, as
    Popen takes it; None inherits this process's. After timeout seconds it kills the
    program and returns what it had printed, with rc None, or the exit code if the program
    itself had already exited. An OSError from starting it propagates. The one way vcharon runs
    another program, apart from the session's own ssh and vcharon key's ssh-add (run_terminal).

    term_wait (POSIX, with new_session): on the timeout and on Ctrl-C, the program's process
    group gets SIGTERM and up to term_wait seconds to end before the SIGKILL (end). 0, the
    default, kills at once. Windows always kills the program alone, at once.

    The empty pipe, not the null device: a program that reads stdin must see the end of input.
    Win32-OpenSSH 9.5p2 never signals it for a null-device stdin, so a probe's ssh, whose
    remote command reads a loader line that a probe never sends, blocked until the timeout
    killed it (measured 2026-09-28 on Windows 11 26200); with a pipe it ends at once."""
    group = new_session and not WINDOWS
    extra = {"start_new_session": True} if group else {}
    proc = subprocess.Popen(list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, **extra)
    stuck = False
    try:
        try:
            # The empty input closes stdin at once; a later communicate passes none (the pipe is
            # closed, and Python refuses input twice).
            out, err = proc.communicate(input=b"", timeout=timeout)
            return Ran(proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            pass
        # The program may have exited, and only a child it left behind holds the pipes: then
        # its exit code stands.
        rc = proc.poll()
        end(proc, group, term_wait)
        try:
            out, err = proc.communicate(timeout=KILL_WAIT)
        except subprocess.TimeoutExpired as e:
            # Something that outlived the kill still holds the pipes: keep what came.
            stuck = True
            out, err = e.stdout, e.stderr
        return Ran(rc, out or b"", err or b"")
    except BaseException:
        # Ctrl-C, or a bug: never leave the program running.
        end(proc, group, term_wait)
        raise
    finally:
        # communicate() closes stdin, but a Ctrl-C can come before it does.
        try:
            proc.stdin.close()
        except OSError:
            pass
        # On Windows a reader thread of communicate() still holds stuck pipes, and close()
        # would block until it's done: leave them to it, as Session.close does.
        if not (stuck and WINDOWS):
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except OSError:
                    pass
        try:
            proc.wait(KILL_WAIT)
        except subprocess.TimeoutExpired:
            pass


def _ansi_cp():
    """The ANSI code page as a codec name ("cp936" on a Chinese Windows), or None. UTF-8 mode
    doesn't change it."""
    try:
        return locale.getencoding()
    except (AttributeError, OSError, ValueError):
        return None


def child_encodings():
    """The codecs child_text() tries on Windows after UTF-8: the ANSI code page's, or none
    when it is UTF-8 (a code page without a codec of its own reads through mbcs).
    Win32-OpenSSH writes the system's text of some errors (a host name it can't resolve) in
    the ANSI code page. Not the console's
    code page: ssh sets it to UTF-8 for its run, and an OEM one (cp437, cp850, cp866) decodes
    any byte, so it would hide the ANSI text (DESIGN, "Launch rules"). Never raises."""
    try:
        name = codecs.lookup(_ansi_cp()).name
    except (LookupError, TypeError, ValueError, OSError):
        return []
    return [] if name == "utf-8" else [name]


# Looked up once at start, codecs and all: a long-running command imports nothing later
# (DESIGN, "Running watchers").
CHILD_ENCODINGS = child_encodings() if WINDOWS else []


def child_text(data):
    """Another program's output (bytes) as text to show or log: UTF-8 if it is valid UTF-8; on
    Windows, else the first of CHILD_ENCODINGS that decodes it all; else UTF-8 with U+FFFD for
    the bad bytes. Never raises."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if WINDOWS:
        for name in CHILD_ENCODINGS:
            try:
                return data.decode(name)
            except (UnicodeDecodeError, LookupError):
                pass
    return data.decode("utf-8", "replace")


def run_terminal(argv):
    """Runs argv on this terminal: stdin, stdout and stderr stay the terminal's, so a person
    can type into it; returns its exit code. No timeout. Only vcharon key uses it, for ssh-add,
    which asks for the passphrase itself: vcharon never sees it (DESIGN, "Rules for the code")."""
    return subprocess.call(list(argv))
