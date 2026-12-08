"""Remote watcher sync child: run_sync, Stream, backoff, stderr parsing and --once remote."""

from __future__ import annotations

import io
import json
import os
import queue
import subprocess
import sys
import textwrap
import time
import types
import unittest
from unittest import mock

from vcharon import channels, charter, charter_state, cli, client_env, membership, platform, proc
from vcharon.mailbox import snapshot, watch
from vcharon.mailbox import stream as stream_mod
from vcharon.proto import VCharonError

from tests.util import (
    FAKE_CHILD,
    HELD_HERE,
    SYNC,
    Clock,
    Rounds,
    StreamCase,
    WatchCase,
    end_pid,
    gone,
    locked,
    never,
    no_site_env,
    show_pid,
    silent_fix,
    watching,
    write_tree,
)


class ClientModeTest(WatchCase):
    def test_a_member_left_out_by_the_pull(self):
        # --no-stream: the same WARN, from the file the sync's down saved
        note = charter.skipped_note("debian", "2.0 kB in 3 files, 1.0 kB over the limit of "
                                    "1.0 kB and 10 files")
        steps = [[note], [note.replace("2.0 kB in 3", "3.0 kB in 4")], []]
        path = charter_state.left_out_path("mb.windows")
        seen = []

        def run(job, sync_args):
            charter_state.save_left_out("mb.windows", steps.pop(0), 1000, 10)
            if os.path.exists(path):
                st = os.stat(path)
                seen.append((st.st_ino, st.st_mtime_ns))
            return 0, None, None

        watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                        sleep=Rounds(*[lambda: None] * 2), run=run, rounds=3)
        warn = ("left out debian/: over the channel's limit of 1.0 kB and 10 files; this box's "
                "copy of it stays as it was until it is back under")
        # one warning while the folder grows, cleared once the pull takes it again
        self.assertEqual(self.said(), [watching(self.tree, 0), "WARN " + warn,
                                       "WARN cleared: " + warn])
        self.assertFalse(os.path.exists(charter_state.left_out_path("mb.windows")))
        # the file holds names only: not written again while the folder grows
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], seen[1])

    def setUp(self):
        WatchCase.setUp(self)
        self.sync_args = self.write_config(self)

    def test_the_command_exits_12(self):
        # a remote member's fix line names its stop with the record's flags, --role too
        show_pid(self)
        record = membership.read_record("mb", "windows")
        membership.write_record(dict(record, role="r"))
        lk = snapshot.take_lock(self.state("windows", "mb.windows"))
        self.addCleanup(lk.release)
        out, err = io.StringIO(), io.StringIO()
        # a lock that let it through fails here, not by syncing
        ran = AssertionError("the watch synced")
        with mock.patch.object(stream_mod, "run_sync", side_effect=ran), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(["watch", "mb", "--project", "p", "--role", "r", "--no-stream"])
        self.assertEqual((code, err.getvalue()), (12, ""))
        self.assertEqual(self.said(out.getvalue().splitlines()),
                         locked(self.state("windows", "mb.windows"), HELD_HERE,
                                "--project p --role r"))

    def test_rounds(self):
        # a fake sync: each round's result, and what it brings
        def steps():
            self.post("debian", 2, "steps", to="@all", file="STEPS.md")
            # the own folder: never told
            self.post("windows", 2, "mine", to="@debian")

        results = [
            (0, None, steps),
            (1, "ERROR lost: the connection closed", {}),
            (1, "ERROR lost: the connection closed",
             lambda: self.post("debian", 3, "answers", to="@windows", file="ANSWERS.md")),
            (4, "ERROR connect: couldn't reach devbox", {}),
            (0, None, lambda: self.post("windows", 3, "more", to="@debian")),
            (0, None, {}),
        ]
        runs = []

        def run(job, sync_args):
            runs.append((job, sync_args))
            code, line, spec = results.pop(0)
            spec() if callable(spec) else write_tree(self.tree, spec)
            return code, line, None

        sleep = Rounds(*[lambda: None] * 5)
        watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append, sleep=sleep,
                        run=run, rounds=6)
        self.assertEqual(self.said(), [watching(self.tree, 0),
                                       "to all: debian#2 — steps  (debian/STEPS.md)",
                                       "ERROR lost: the connection closed",
                                       "to you: debian#3 — answers  (debian/ANSWERS.md)",
                                       "ERROR connect: couldn't reach devbox",
                                       "ok again"])
        self.assertEqual(runs, [("mb.windows", self.sync_args)] * 6)
        # no sleep before the first run
        self.assertEqual(sleep.seconds, [30] * 5)

    def test_not_a_mailbox(self):
        with self.assertRaises(VCharonError) as cm:
            watch.watch_job("nope", self.sync_args, 30, out=self.lines.append, rounds=0)
        self.assertEqual((cm.exception.code, cm.exception.message),
                         ("config", "%s has no channel section [nope]"
                          % os.path.join(self.vcharon_home, "channels.d")))

    def test_a_fake_vcharon_command(self):
        # run_sync runs self_argv() sync <args>, as a child; here self_argv runs a folder with
        # a __main__.py. What its stderr's lines mean is parse_failure's (StreamTest)
        fake = os.path.join(self.tmp, "fake-vcharon")
        os.mkdir(fake)
        with open(os.path.join(fake, "__main__.py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent("""
                import sys
                print("some output")
                assert sys.argv[1] == "sync", sys.argv
                if sys.argv[2] == "gone":
                    # the sync's block for a closed channel, as measured, after a
                    # line that isn't an ERROR
                    sys.stderr.write("note: x\\nERROR mb.w.up: not_found: no root\\n"
                                     "  fix: the channel is closed: leave it\\n  log: l\\n")
                    sys.exit(1)
                assert sys.argv[2:] == ["mb", "--project", "p"], sys.argv
                """))
        with mock.patch.object(client_env, "self_argv", lambda: [sys.executable, fake]):
            self.assertEqual(stream_mod.sync_argv(SYNC), [sys.executable, fake, "sync"] + SYNC)
            self.assertEqual(stream_mod.sync_argv(SYNC, repeat=3),
                             [sys.executable, fake, "sync"] + SYNC + ["--repeat", "3"])
            self.assertEqual(stream_mod.run_sync("mb.windows", SYNC), (0, None, None))
            self.assertEqual(stream_mod.run_sync("gone", ["gone"]),
                             (1, "ERROR mb.w.up: not_found: no root",
                              "the channel is closed: leave it\nl"))

    def test_the_child_is_this_vcharon(self):
        # --no-stream's child each round: self_argv, -P and all; a binary's unpacks its own copy;
        # through proc.run, in a session of its own, so a timeout or Ctrl-C ends its whole
        # group, with SIGTERM first so a binary's bootloader removes its unpack folder
        ran = []

        def run(argv, timeout, new_session=False, env=None, term_wait=0):
            self.assertEqual((timeout, new_session, term_wait),
                             (stream_mod.RUN_TIMEOUT, True, stream_mod.TERM_WAIT))
            ran.append((argv, env))
            return proc.Ran(0, b"", b"")

        with mock.patch.object(proc, "run", run):
            self.assertEqual(stream_mod.run_sync("mb.windows", SYNC), (0, None, None))
            binary = os.path.join(self.tmp, "vcharon")
            with mock.patch.object(sys, "frozen", True, create=True), \
                    mock.patch.object(sys, "_MEIPASS", self.tmp, create=True), \
                    mock.patch.object(sys, "executable", binary):
                self.assertEqual(stream_mod.run_sync("mb.windows", SYNC), (0, None, None))
        (argv, env), (frozen_argv, frozen_env) = ran
        self.assertEqual(argv, [sys.executable, "-P", "-m", "vcharon", "sync"] + SYNC)
        self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", env)
        self.assertEqual(env["VCHARON_HOME"], self.vcharon_home)
        self.assertEqual(frozen_argv, [binary, "sync"] + SYNC)
        self.assertEqual(frozen_env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        # not a watcher's child: its pull stamps nothing
        self.assertNotIn(channels.WATCH_ENV, env)

    def test_a_watchers_child_carries_its_pace(self):
        # --no-stream: each round's sync is marked with the watcher's pace, so its down plan
        # stamps the member's last-watched time at the server
        envs = []

        def run(argv, timeout, new_session=False, env=None, term_wait=0):
            envs.append(env)
            return proc.Ran(0, b"", b"")

        with mock.patch.object(proc, "run", run):
            watch.watch_job("mb.windows", self.sync_args, 45, out=self.lines.append,
                            sleep=Rounds(lambda: None), rounds=2)
        self.assertEqual([env[channels.WATCH_ENV] for env in envs], ["run 45"] * 2)

    def test_a_stuck_vcharon_run(self):
        # proc.run's rc None: its timeout killed the run
        stuck = proc.Ran(None, b"", b"ERROR half a line")
        with mock.patch.object(proc, "run", return_value=stuck):
            self.assertEqual(stream_mod.run_sync("mailbox", ["mb"]),
                             (1, "ERROR vcharon sync of mailbox didn't finish within 900 s",
                              client_env.runnable(stream_mod.SYNC_TIMEOUT_FIX)))
        # its fix names doctor as this install runs it
        with mock.patch.object(proc, "run", return_value=stuck), \
                mock.patch.object(client_env, "self_command", return_value="/opt/vc/bin/vcharon"):
            fix = stream_mod.run_sync("mailbox", ["mb"])[2]
        self.assertIn("run /opt/vc/bin/vcharon doctor (it checks", fix)

    def test_a_stuck_vcharon_run_is_killed_with_what_it_started(self):
        # past the timeout, the sync and the processes it started end: in a binary those are
        # the bootloader and its Python process, which would run on holding the job's locks
        fake = os.path.join(self.tmp, "stuck-vcharon")
        os.mkdir(fake)
        pidfile = os.path.join(self.tmp, "grandchild.pid")
        with open(os.path.join(fake, "__main__.py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent("""
                import os, subprocess, sys, time
                if os.name != "nt":
                    g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                         stdin=subprocess.DEVNULL)
                    with open(%r, "w") as f:
                        f.write(str(g.pid))
                time.sleep(30)
                """ % pidfile))
        with mock.patch.object(client_env, "self_argv", lambda: [sys.executable, fake]), \
                mock.patch.object(stream_mod, "RUN_TIMEOUT", 3):
            self.assertEqual(stream_mod.run_sync("mb.windows", SYNC),
                             (1, "ERROR vcharon sync of mb.windows didn't finish within 3 s",
                              client_env.runnable(stream_mod.SYNC_TIMEOUT_FIX)))
        if os.name != "nt":
            with open(pidfile, encoding="utf-8") as f:
                pid = int(f.read())
            self.addCleanup(end_pid, pid)
            self.assertTrue(gone(pid), "the sync's own child still runs")

    def test_a_vcharon_run_that_cant_start(self):
        # --no-stream: a sync that can't be started is that round's error, not a crash
        missing = FileNotFoundError(2, "No such file or directory")
        with mock.patch.object(proc, "run", side_effect=missing):
            self.assertEqual(stream_mod.run_sync("mailbox", ["mb"]),
                             (1, "ERROR couldn't start vcharon: No such file or directory",
                              client_env.runnable(stream_mod.START_FIX)))
        with mock.patch.object(proc, "run", side_effect=missing), \
                mock.patch.object(client_env, "self_command", return_value="/opt/vc/bin/vcharon"):
            fix = stream_mod.run_sync("mailbox", ["mb"])[2]
        self.assertIn("run /opt/vc/bin/vcharon doctor (it runs", fix)


# A child that leaves a grandchild (sleeping 30 s) holding its stdout, the grandchild's pid in
# argv[1]; "detached" in argv[2] puts it in a session of its own on POSIX, out of the child's
# process group. Then one round, and it ignores the end of its stdin.
GRANDCHILD = """
import os, subprocess, sys, time
kw = {"start_new_session": True} if sys.argv[2] == "detached" and os.name != "nt" else {}
g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                     stdin=subprocess.DEVNULL, stdout=sys.stdout, **kw)
with open(sys.argv[1], "w") as f:
    f.write(str(g.pid))
sys.stdout.write("ROUND 0\\n")
sys.stdout.flush()
time.sleep(60)
"""


class StreamTest(StreamCase):
    """A streaming watch: one long-lived vcharon sync --repeat child, its rounds
    as steps, its restarts with the backoff, the wake rules in time, and the child stopped on
    every way out. The child is FAKE_CHILD."""

    def test_a_real_streaming_watcher_imports_nothing_after_its_start(self):
        # the watcher in a child, its sync child FAKE_CHILD: rounds with an entry and an
        # error, then the child's exit 14 (DESIGN, "Running watchers")
        imported = os.path.join(self.tmp, "imported.json")
        acts = [["out", "ROUND 0"], self.entry("debian", 1, "hello"), ["out", "ROUND 0"],
                ["out", "ERROR mb.windows.down: lost: the connection closed"],
                ["out", "  fix: run it again"], ["out", "ROUND 1"], ["pause", 0.5],
                ["out", "ROUND 0"], ["pause", 0.5], ["exit", 14]]
        code = ("import json, sys\n"
                "from vcharon import cli, install\n"
                "from vcharon.mailbox import stream\n"
                "stream.sync_argv = lambda sync_args, repeat=None: "
                "[sys.executable, '-c', %r, %r]\n"
                "start = []\n"
                "init = install.Watchdog.__init__\n"
                "def watched(self, *args, **kwargs):\n"
                "    init(self, *args, **kwargs)\n"
                "    start.append(set(sys.modules))\n"
                "install.Watchdog.__init__ = watched\n"
                "code = cli.main(sys.argv[1:])\n"
                "with open(%r, 'w') as f:\n"
                "    json.dump(sorted(set(sys.modules) - start[0]), f)\n"
                "sys.exit(code)\n" % (FAKE_CHILD, json.dumps(acts), imported))
        child = subprocess.Popen([sys.executable, "-S", "-c", code, "watch", "mb", "--project",
                                  "p", "--fresh"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 env=no_site_env())
        try:
            out, err = child.communicate(timeout=60)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        lines = self.said(out.decode("utf-8").splitlines())
        self.assertEqual(child.returncode, 14, (lines, err))
        self.assertIn("to you: debian#1 — hello  (debian/RESULTS.md)", lines)
        self.assertEqual(lines[-1], "EXIT updated (exit 14)")
        with open(imported, encoding="utf-8") as f:
            self.assertEqual(json.load(f), [])

    def test_a_child_that_exits_updated(self):
        # vcharon sync --repeat saw vcharon replaced under it: no restart, EXIT updated
        code, lines = self.watch([["out", "ROUND 0"], ["out", "EXIT updated (exit 14)"],
                                  ["exit", 14]],
                                 [["out", "ROUND 0"]])
        self.assertEqual((code, lines[-1]), (14, "EXIT updated (exit 14)"))
        self.assertNotIn("ERROR", " ".join(lines))
        self.assertEqual(len(self.spawned), 1)
        self.assert_all_stopped()

    def test_a_childs_exit_line_is_never_relayed(self):
        # a Windows child whose bootloader was killed from outside prints its EXIT orphaned,
        # and the parent reaps another code: the watcher's only EXIT line is its own last one
        code, lines = self.watch([["out", "ROUND 0"], ["out", "EXIT orphaned (exit 15)"],
                                  ["exit", 1]],
                                 [["out", "ROUND 0"]], until_change=True, rounds=2)
        self.assertFalse(any(l.startswith("EXIT orphaned") for l in lines), lines)
        self.assertEqual([l for l in lines if l.startswith("EXIT ")], lines[-1:], lines)
        # the round's error is a silent exit's, and the last line says the code returned
        self.assertIn("ERROR vcharon sync of mb.windows exited with 1", lines)
        self.assertTrue(lines[-1].endswith("(exit %d)" % code), (code, lines))
        self.assert_all_stopped()

    def test_a_member_left_out_by_the_pull(self):
        # the streaming sync prints no notes: the members its down left out reach the
        # watcher through the file the sync saves, a WARN each while it lasts
        path = charter_state.left_out_path("mb.windows")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        doc = json.dumps({"limit": "1.0 kB and 10 files", "members": ["debian"]})
        warn = ("left out debian/: over the channel's limit of 1.0 kB and 10 files; this box's "
                "copy of it stays as it was until it is back under")
        # the child doesn't wait for the watcher's rounds: the WARN comes in round 1 or 2, and
        # once (its clearing is ClientModeTest's)
        code, lines = self.watch(
            [["out", "ROUND 0"], ["append", path, doc], ["out", "ROUND 0"], ["out", "ROUND 0"]],
            rounds=3)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [watching(self.tree, 0, ", syncing every 2 s"),
                                 "WARN " + warn])
        os.remove(path)
        # it counts as a change once
        self.children = []
        code, lines = self.watch([["append", path, doc], ["out", "ROUND 0"]],
                                 until_change=True, fresh=True)
        self.assertEqual((code, lines[-2:]), (0, ["WARN " + warn, "EXIT change (exit 0)"]))

    def test_rounds_from_one_child(self):
        up = "ERROR mb.windows.up: unsafe_path: lnk: a symlink"
        code, lines = self.watch(
            [["out", "ROUND 0"], self.entry("debian", 2, "steps", to="@all"), ["out", "ROUND 0"],
             ["out", up], ["out", "  fix: remove or rename it"], ["out", "  log: l"],
             ["out", "ROUND 1"], ["out", "ROUND 0"]],
            rounds=4)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [watching(self.tree, 0, ", syncing every 2 s"),
                                 "to all: debian#2 — steps  (debian/RESULTS.md)",
                                 up, "  fix: remove or rename it", "  log: l", "ok again"])
        # one child, as vcharon sync C --project P --repeat <every>, its prints in UTF-8
        self.assertEqual(len(self.spawned), 1)
        argv, env = self.spawned[0]
        self.assertEqual(argv, [sys.executable, "-P", "-m", "vcharon", "sync", "mb",
                                "--project", "p", "--repeat", "2"])
        self.assertEqual((env["PYTHONIOENCODING"], env["PYTHONUTF8"]), ("utf-8", "1"))
        self.assertEqual(env["VCHARON_HOME"], self.vcharon_home)
        self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", env)
        # the watcher's pace: the child's down plans stamp the member's last-watched time
        self.assertEqual(env[channels.WATCH_ENV], "stream 2")
        self.assertEqual(self.slept, [])
        self.assert_all_stopped()

    def test_the_leaders_closed(self):
        # streaming: the leave command right after the leader's CLOSED to @all, and the
        # watch runs on until it is stopped
        code, lines = self.watch(
            [["out", "ROUND 0"], self.entry("debian", 2, "CLOSED", to="@all"),
             ["out", "ROUND 0"], ["out", "ROUND 0"]], rounds=3)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            watching(self.tree, 0, ", syncing every 2 s"),
            "to all: debian#2 — CLOSED  (debian/RESULTS.md)",
            client_env.runnable("  next: the leader closed the channel: don't start your watcher "
                              "again, stop it if it runs (vcharon watch mb --stop --project p), "
                              "then run: vcharon leave mb --project p")])
        self.assert_all_stopped()

    def test_a_binarys_child(self):
        # a PyInstaller binary starts itself, and its child unpacks its own copy (it outlives
        # the parent's unpacked folder)
        binary = os.path.join(self.tmp, "vcharon")
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", self.tmp, create=True), \
                mock.patch.object(sys, "executable", binary):
            code, _lines = self.watch([["out", "ROUND 0"]], rounds=1)
        self.assertEqual(code, 0)
        argv, env = self.spawned[0]
        self.assertEqual(argv, [binary, "sync", "mb", "--project", "p", "--repeat", "2"])
        self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_utf8_lines(self):
        line = "ERROR mb.windows.down: unsafe_path: mac/中文: x"
        _code, lines = self.watch(
            [["raw", (line + "\n").encode("utf-8").hex()],
             ["raw", b"ERROR mb.windows.down: lost: \xff\r\n".hex()], ["out", "ROUND 1"],
             ["out", "ROUND 0"]], rounds=2)
        self.assertEqual(lines[1:], [line, "ok again"])
        _code, lines = self.watch(
            [["raw", b"ERROR mb.windows.down: lost: \xff\r\n".hex()], ["out", "ROUND 1"]],
            rounds=1, fresh=True)
        self.assertEqual(lines[1:], ["ERROR mb.windows.down: lost: �"])

    def test_the_child_restarts_with_the_backoff(self):
        connect = "ERROR mb.windows.up: connect: ssh couldn't reach devbox"
        broken = [["out", connect], ["out", "ROUND 4"], ["exit", 4]]
        # a child that says something on stderr after such a round crashed on its way out:
        # that is a round of its own, with its line
        # (the pause orders the two pipes)
        loud = [["out", connect], ["out", "ROUND 4"], ["pause", 0.5],
                ["err", "Fatal Python error: x"], ["exit", 134]]
        children = ([[["err", "ERROR config: no such file"], ["exit", 3]], loud] + [broken] * 4
                    + [[["out", "ROUND 0"], ["exit", 1]], [["out", "ROUND 0"], ["exit", 0]]])
        code, lines = self.watch(*children, rounds=10)
        self.assertEqual(code, 0)
        # the exit before any round is a step of its own, with stderr's line; a silent exit
        # with the code of the round before isn't: the round said why; an exit after a good
        # round is (a crash)
        self.assertEqual(lines[1:], ["ERROR config: no such file", connect,
                                     "Fatal Python error: x", connect, "ok again",
                                     "ERROR vcharon sync of mb.windows exited with 1",
                                     "  fix: " + silent_fix(), "ok again"])
        self.assertEqual(self.slept, [2, 4, 8, 16, 30, 30, 2])
        self.assertEqual(len(self.spawned), 8)
        self.assert_all_stopped()

    def test_a_round_cut_off(self):
        lost = "ERROR mb.windows.down: lost: the connection closed"
        _code, lines = self.watch(
            [["out", "ROUND 0"], ["out", lost], ["out", "  fix: run again"], ["exit", 1]],
            [["out", "ROUND 0"]], rounds=3)
        self.assertEqual(lines[1:], [lost, "  fix: run again", "ok again"])
        self.assertEqual(self.slept, [2])

    def test_a_child_is_stuck_after_run_timeout_and_one_wait(self):
        # the limit itself: a line can take RUN_TIMEOUT plus one wait between rounds
        limit = stream_mod.RUN_TIMEOUT + 2
        times = iter([0, limit - 0.1, limit])
        lines = mock.Mock(get=mock.Mock(side_effect=queue.Empty))
        fake = types.SimpleNamespace(_lines=lines, timer=lambda: next(times), every=2,
                                     stopped=None)
        self.assertIs(stream_mod.Stream._next_line(fake), stream_mod._STUCK)
        self.assertEqual(list(times), [])

    def test_a_silent_child_is_stopped_and_started_again(self):
        # no round within 900 s plus --every (DESIGN, "The watcher in a channel"): the child
        # is stuck, so it is stopped, the round is an error, and a new child starts after the
        # first wait of the backoff. The timer jumps 451 s a reading while the first child
        # runs, so the limit passes in two of _next_line's 0.5 s waits, not 900 real seconds.
        clock = Clock()
        readings = []

        def timer():
            readings.append(clock.t)
            if len(readings) > 20:
                raise AssertionError("the silent child was never stopped")
            if len(self.spawned) == 1:
                clock.t += 451
            return clock.t

        # the fix as this install runs vcharon
        with mock.patch.object(client_env, "self_command", return_value="/opt/vc/bin/vcharon"):
            code, lines = self.watch([], [["out", "ROUND 0"]], clock=clock, rounds=2,
                                     max_minutes=None, timer=timer)
        self.assertEqual((code, lines[1:]), (0, [
            "ERROR vcharon sync of mb.windows didn't finish within 900 s",
            "  fix: " + client_env.runnable(stream_mod.SYNC_TIMEOUT_FIX, "/opt/vc/bin/vcharon"),
            "ok again"]))
        self.assertIn("run /opt/vc/bin/vcharon doctor (it checks", lines[2])
        self.assertEqual(self.slept, [2])
        self.assertEqual(len(self.spawned), 2)
        self.assert_all_stopped()
        # stopped by the end of its stdin, as on every way out, not killed
        self.assertEqual(self.procs[0].returncode, 0)

    def test_a_child_that_cant_start(self):
        # spawn's OSError is that round's error line; the next start waits the backoff
        def spawn(argv, env):
            if not self.spawned:
                self.spawned.append((argv, env))
                raise FileNotFoundError(2, "No such file or directory")
            return StreamTest.spawn(self, argv, env)

        self.spawn = spawn
        with mock.patch.object(client_env, "self_command", return_value="/opt/vc/bin/vcharon"):
            code, lines = self.watch([["out", "ROUND 0"]], rounds=2)
        self.assertEqual((code, lines[1:]), (0, [
            "ERROR couldn't start vcharon: No such file or directory",
            "  fix: " + client_env.runnable(stream_mod.START_FIX, "/opt/vc/bin/vcharon"),
            "ok again"]))
        self.assertIn("run /opt/vc/bin/vcharon doctor (it runs", lines[2])
        self.assertEqual(self.slept, [2])
        self.assertEqual(len(self.procs), 1)
        self.assert_all_stopped()

    def test_max_minutes_during_the_wait(self):
        connect = "ERROR mb.windows.up: connect: no"
        clock = Clock()
        # the first round takes the clock to 50 s before the limit; the restart's wait of
        # 2 s fits, the second's 4 s doesn't
        code, lines = self.watch([["out", connect], ["out", "ROUND 4"], ["exit", 4]],
                                 [["out", connect], ["out", "ROUND 4"], ["exit", 4]],
                                 clock=clock, steps=[10, 45], max_minutes=1)
        self.assertEqual((code, lines[1:]),
                         (watch.EXIT_QUIET, [connect, "EXIT quiet 1 min (exit 10)"]))
        self.assertEqual(self.slept, [2, 3])
        self.assertEqual(len(self.spawned), 2)
        self.assert_all_stopped()

    def test_a_blip_under_60_s_wakes_nobody(self):
        lost = "ERROR mb.windows.up: lost: the connection closed"
        down = [["out", lost], ["out", "ROUND 1"]]
        # three failed rounds 20 s apart: held 40 s, not 60; ok again counts nothing
        code, lines = self.watch(down + down + down + [["out", "ROUND 0"]], clock=Clock(),
                                 steps=[20, 20, 20, 20], until_change=True, rounds=4)
        self.assertEqual((code, lines[1:]), (0, [lost, "ok again"]))
        # held 60 s in a row: it counts, once
        code, lines = self.watch(down * 4, clock=Clock(), steps=[30, 30, 30, 30],
                                 until_change=True)
        self.assertEqual((code, lines[1:]), (watch.EXIT_CHANGE, [lost, "EXIT change (exit 0)"]))
        self.assert_all_stopped()
        # --no-stream keeps the round count: its second round counts
        self.assertEqual(watch._Watch(self.tree, "windows", [].append, Clock()).hold, None)

    def test_300_s_of_failing_that_woke_nobody(self):
        t = "ERROR can't read %s: Permission denied" % self.tree

        def scan(root, me, fold=False):
            raise PermissionError(13, "Permission denied")

        with mock.patch.object(watch, "scan", scan):
            code, lines = self.watch([["out", "ROUND 0"]] * 5, clock=Clock(),
                                     steps=[100] * 5, until_change=True, fresh=True)
        # each failed round adds its time, from the end of the round before: 300 s at the third
        self.assertEqual((code, lines), (watch.EXIT_ERROR, [
            t, watching(self.tree, 0, ", fresh start, syncing every 2 s"), "EXIT error (exit 11)"]))
        self.assert_all_stopped()

    def test_exit_closed_from_a_streamed_round(self):
        error = "ERROR mb.windows.up: not_found: the root x doesn't exist"
        gone = membership.CHANNEL_GONE_PREFIX + "vcharon leave mb --role w"
        code, lines = self.watch([["out", "ROUND 0"], ["out", error], ["out", "  fix: " + gone],
                                  ["out", "  log: l"], ["out", "ROUND 1"], ["out", "ROUND 0"]])
        self.assertEqual((code, lines[1:]), (watch.EXIT_CLOSED, [
            error, "  fix: " + gone, "  log: l", "EXIT closed (exit 13)"]))
        self.assert_all_stopped()

    def test_the_child_is_stopped_on_every_way_out(self):
        # EXIT change, quiet and closed above; here a change, a Ctrl-C, a crash, and a child
        # that ignores the end of its stdin
        code, lines = self.watch([self.entry("debian", 2, "hi"), ["out", "ROUND 0"]],
                                 until_change=True)
        self.assertEqual((code, lines[-1]), (watch.EXIT_CHANGE, "EXIT change (exit 0)"))
        self.assert_all_stopped()
        for error in (KeyboardInterrupt, RuntimeError):
            with self.subTest(error=error):
                def out(line, error=error):
                    if "to you:" in line:
                        raise error()

                self.children = [[self.entry("debian", 3 + len(self.spawned), "hi"),
                                  ["out", "ROUND 0"]]]
                self.procs = []
                with self.assertRaises(error):
                    watch.watch_job("mb.windows", self.sync_args, 2, out=out, sleep=never,
                                    stream=True, spawn=self.spawn)
                self.assert_all_stopped()
        started = time.monotonic()
        code, lines = self.watch([["out", "ROUND 0"], self.entry("debian", 9, "hi"),
                                  ["out", "ROUND 0"], ["deaf"]], until_change=True,
                                 stop_wait=0.2)
        self.assertEqual((code, lines[-1]), (watch.EXIT_CHANGE, "EXIT change (exit 0)"))
        self.assert_all_stopped()
        self.assertNotEqual(self.procs[0].returncode, 0)
        self.assertLess(time.monotonic() - started, 30)

    def test_a_mixed_round_that_broke(self):
        # up's content error first, then down's lost: the round broke the
        # connection, so the child's exit is no step of its own (no "exited with" key)
        up = "ERROR mb.windows.up: unsafe_path: lnk: a symlink"
        lost = "ERROR mb.windows.down: lost: the connection closed"
        mixed = [["out", up], ["out", "  fix: remove or rename it"], ["out", lost],
                 ["out", "ROUND 1"], ["exit", 1]]
        code, lines = self.watch(mixed, mixed, rounds=2)
        self.assertEqual(lines[1:], [up, "  fix: remove or rename it"])
        self.assertEqual(self.slept, [2])
        self.assert_all_stopped()
        # with --until-change: the up error was told before; the blip wakes nobody
        self.saved_error(up)
        code, lines = self.watch(mixed, mixed, until_change=True, rounds=2)
        self.assertEqual((code, lines[1:]), (0, [up, "  fix: remove or rename it"]))

    def test_a_child_that_exits_with_its_rounds_code(self):
        # vcharon sync --repeat exits with the round's code after any round that left its
        # session unusable, an internal error too: by design, no line of its own
        internal = "ERROR mb.windows.down: internal: TypeError: boom"
        fix = "  fix: this is a bug in vcharon; tell your user"
        _code, lines = self.watch([["out", internal], ["out", fix], ["out", "ROUND 1"],
                                   ["exit", 1]], [["out", "ROUND 0"]], rounds=2)
        self.assertEqual(lines[1:], [internal, fix, "ok again"])
        self.assertEqual(self.slept, [2])
        # another code after a round whose error broke the connection is a crash: told
        connect = "ERROR mb.windows.up: connect: no route"
        # (the second child's exit 0 is a third round where the crash goes untold)
        _code, lines = self.watch([["out", connect], ["out", "ROUND 4"], ["exit", 9]],
                                  [["out", "ROUND 0"], ["exit", 0]], rounds=3, fresh=True)
        self.assertEqual(lines[1:], [connect, "ERROR vcharon sync of mb.windows exited with 9",
                                     "  fix: " + silent_fix(), "ok again"])
        self.assert_all_stopped()

    def test_a_crash_with_its_rounds_code_is_told(self):
        # Python's uncaught exception exits 1, as a round with a content error does: stderr
        # after that round tells the crash, a round of its own with its line (the pause orders
        # the two pipes)
        up = "ERROR mb.windows.up: unsafe_path: lnk: a symlink"
        fix = "  fix: remove or rename it"
        crash = "Traceback (most recent call last):"
        _code, lines = self.watch([["out", up], ["out", fix], ["out", "ROUND 1"],
                                   ["pause", 0.5], ["err", crash], ["exit", 1]],
                                  [["out", "ROUND 0"]], rounds=2)
        self.assertEqual((lines[1:], len(self.spawned)), ([up, fix, crash], 1))
        self.assert_all_stopped()

    def test_an_exit_0_after_a_good_round_is_a_round(self):
        # vcharon sync --repeat never ends by itself after a good round: its exit is a round of
        # its own (a good one, by its code), not a silent restart
        _code, lines = self.watch([["out", "ROUND 0"], ["exit", 0]], [["out", "ROUND 0"]],
                                  rounds=2)
        self.assertEqual((lines[1:], self.slept, len(self.spawned)), ([], [], 1))
        self.assert_all_stopped()

    def test_a_grandchild_holding_the_pipes_doesnt_hold_stop(self):
        # a child that ignores the end of its stdin and leaves a process holding its stdout,
        # as a binary's bootloader leaves its Python process: stop ends it all on POSIX (its
        # process group), and returns on every OS
        for detached in (False, True):
            with self.subTest(detached=detached):
                pidfile = os.path.join(self.tmp, "grandchild-%d.pid" % detached)
                stream = stream_mod.Stream("mb.windows", self.sync_args, 2, stop_wait=0.2)
                stream.argv = [sys.executable, "-c", GRANDCHILD, pidfile,
                               "detached" if detached else "group"]
                self.addCleanup(self.close_stream, stream)
                self.assertEqual(stream.next_round(), (0, None, None))
                with open(pidfile, encoding="utf-8") as f:
                    pid = int(f.read())
                self.addCleanup(end_pid, pid)
                started = time.monotonic()
                stream.stop()
                self.assertLess(time.monotonic() - started, 0.2 + stream_mod.TERM_WAIT + 2 + 5)
                if stream_mod.GROUP and not detached:
                    self.assertTrue(gone(pid), "the child's own child still runs")

    @staticmethod
    def close_stream(stream):
        # after end_pid (cleanups run last first): the readers have their end of input
        for t, pipe in stream._threads:
            t.join(10)
            pipe.close()

    def test_a_note_before_the_first_round_is_no_crash_line(self):
        # stderr from before round 1 is never a later crash's error line
        _code, lines = self.watch(
            [["err", "note: skipped channels.d/x.ini"], ["pause", 0.5], ["out", "ROUND 0"],
             ["exit", 1]],
            [["out", "ROUND 0"]], rounds=3)
        self.assertEqual(lines[1:], ["ERROR vcharon sync of mb.windows exited with 1",
                                     "  fix: " + silent_fix(), "ok again"])

    def test_a_crash_after_a_good_round_is_a_round(self):
        _code, lines = self.watch(
            [["out", "ROUND 0"], ["pause", 0.5], ["err", "Traceback (most recent call last):"],
             ["err", "RuntimeError: x"], ["exit", 1]],
            [["out", "ROUND 0"]], rounds=3)
        self.assertEqual(lines[1:], ["Traceback (most recent call last):", "ok again"])
        self.assertEqual(self.slept, [2])

    def test_told_rounds_dont_add_to_the_300_s(self):
        # a short blip, then an error that woke the agent before (told) for 6 minutes, then the
        # blip again: 20 s of failing that woke nobody, no EXIT error
        lost = "ERROR mb.windows.up: lost: the connection closed"
        d = "ERROR mb.windows.down: collision: debian/N.md and debian/n.md are one name"
        self.saved_error(d)
        down = [["out", lost], ["out", "ROUND 1"]]
        told = [["out", d], ["out", "ROUND 1"]]
        code, lines = self.watch(down + told + told + down, clock=Clock(),
                                 steps=[10, 180, 180, 10], until_change=True, rounds=4)
        self.assertEqual((code, lines[1:]), (0, [lost, d, lost]))
        self.assert_all_stopped()

    def test_max_minutes_cuts_a_round_off(self):
        # a round that doesn't come (a dying link, a hung helper): the watch ends on time
        class Ticking(Clock):
            def __call__(self):
                self.t += 30
                return self.t

        lines = []
        self.children = [[]]
        self.procs = []
        code = watch.watch_job("mb.windows", self.sync_args, 2, out=lines.append, sleep=never,
                               clock=Clock(), timer=Ticking(), stream=True, spawn=self.spawn,
                               max_minutes=1)
        self.assertEqual((code, self.said(lines)[1:]),
                         (watch.EXIT_QUIET, ["EXIT quiet 1 min (exit 10)"]))
        self.assert_all_stopped()

    def test_parse_failure_is_run_vcharons(self):
        lines = ["ERROR mb.windows.up: connect: no", "  | ssh: refused", "  fix: check",
                 "  log: l", "ERROR other"]
        busy = "ERROR busy: another run of busy.up is in progress"
        for code, got, want in (
                # the connection's last words come between the ERROR line and its fix
                (4, lines, (4, "ERROR mb.windows.up: connect: no", "check\nl")),
                (0, lines, (0, None, None)),
                # nothing said (killed from outside): the logs to look at
                (2, [], (2, "ERROR vcharon sync of mb.windows exited with 2", silent_fix())),
                (1, ["", "ERROR lost: gone", "  fix: run again"],
                 (1, "ERROR lost: gone", "run again")),
                # the first ERROR's block holds no fix: its log, never a later line's fix
                (1, ["ERROR lost: gone", "  log: l", "ERROR other: x", "  fix: other's"],
                 (1, "ERROR lost: gone", "the job's log has the rest: l")),
                (2, [busy], (2, busy, None)),
                # no ERROR line: the first that isn't blank
                (1, ["", "Traceback (most recent call last):", "RuntimeError: x"],
                 (1, "Traceback (most recent call last):", None))):
            with self.subTest(got=got):
                self.assertEqual(stream_mod.parse_failure(code, got, "mb.windows"), want)

    def test_silent_fix_shows_the_home_as_tilde(self):
        # the logs it names are prose, only printed: the home as ~
        home = os.path.join(os.sep, "home", "me")
        logs = os.path.join(home, "state", "logs")
        with mock.patch.object(platform, "home", return_value=home), \
                mock.patch.object(client_env, "log_dir", return_value=logs):
            fix = stream_mod.silent_fix("mb.windows")
        short = os.path.join("~", "state", "logs", "")
        self.assertEqual(fix, "look at %smb.windows.up.log, %smb.windows.down.log and "
                         "%svcharon.log; if it happens again, tell your user"
                         % (short, short, short))


class OnceRemoteTest(WatchCase):
    """A remote member's --once: one sync, never streamed, capped at ONCE_TIMEOUT."""

    def setUp(self):
        WatchCase.setUp(self)
        self.sync_args = self.write_config(self)

    def no_spawn(self, argv, env):
        raise AssertionError("a --once check streamed")

    def job(self, results, once=True, rounds=None):
        """(exit code, lines without their time) of a watch_job whose syncs give results."""
        lines, runs = [], []

        def run(job, sync_args):
            runs.append(sync_args)
            return results.pop(0)

        # streaming asked for: --once overrides it
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=lines.append, sleep=never,
                               run=run, once=once, rounds=rounds, stream=once,
                               spawn=self.no_spawn)
        self.assertEqual(results, [])
        return code, self.said(lines)

    def baseline(self):
        self.assertEqual(self.job([], once=False, rounds=0), (0, [watching(self.tree, 0)]))

    def test_one_sync(self):
        self.baseline()
        code, lines = self.job([(0, None, None)])
        self.assertEqual((code, lines[1:]), (watch.EXIT_NOTHING, ["EXIT nothing new (exit 16)"]))
        self.assertIn(", since ", lines[0])

    def test_no_snapshot_is_refused(self):
        with self.assertRaises(VCharonError) as cm:
            self.job([])
        self.assertEqual(cm.exception.hint, "run vcharon read mb --to-me --project p (what "
                         "came to you may not all have been printed), then vcharon watch mb "
                         "--until-change --max-minutes 1 --project p (the one-minute check)")

    def test_an_unusable_snapshot_is_refused(self):
        self.baseline()
        state = self.state("windows", "mb.windows")
        with open(state, "w", encoding="utf-8") as f:
            f.write("{")
        with self.assertRaises(VCharonError) as cm:
            self.job([])
        self.assertEqual((cm.exception.message, cm.exception.hint), (
            "--once can't use your watcher's saved snapshot %s: it isn't JSON" % state,
            "run vcharon read mb --to-me --project p (what came to you may not all have been "
            "printed), then vcharon watch mb --until-change --max-minutes 1 --project p (the "
            "one-minute check)"))

    def test_a_snapshot_spoilt_before_the_lock(self):
        # checked again under the lock: refused before the start saves a baseline over it
        self.baseline()
        state = self.state("windows", "mb.windows")
        taken = watch._locked

        def spoil(w, state, *fix):
            with open(state, "w", encoding="utf-8") as f:
                f.write("{")
            return taken(w, state, *fix)

        with mock.patch.object(watch, "_locked", spoil), \
                self.assertRaises(VCharonError) as cm:
            self.job([])
        self.assertEqual(cm.exception.message, "--once can't use your watcher's saved snapshot "
                         "%s: it isn't JSON" % state)
        with open(state, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{")
        snapshot.take_lock(state).release()

    def test_a_snapshot_spoilt_after_the_check(self):
        # the start can't use it though both checks could: no sync runs, and the read fix
        # comes before EXIT error
        self.baseline()
        with open(self.state("windows", "mb.windows"), "w", encoding="utf-8") as f:
            f.write("{")
        with mock.patch.object(snapshot, "need_snapshot", lambda *a: None):
            code, lines = self.job([])
        self.assertEqual(code, watch.EXIT_ERROR)
        self.assertTrue(lines[0].startswith("note: ignoring the saved snapshot "), lines)
        self.assertEqual(lines[-2:], ["  fix: " + client_env.runnable(
            "run vcharon read mb --to-me --project p (what came to you may not all have been "
            "printed), then vcharon watch mb --until-change --max-minutes 1 --project p (the "
            "one-minute check)"), "EXIT error (exit 11)"])

    def test_a_closed_channel(self):
        # the sync's fix is the closed channel's: EXIT closed (don't start it again), not
        # EXIT change
        self.baseline()
        code, lines = self.job([(1, "ERROR not_found: no channel mb",
                                 membership.CHANNEL_GONE_PREFIX + " x")])
        self.assertEqual((code, lines[-1]), (watch.EXIT_CLOSED, "EXIT closed (exit 13)"))

    def test_busy_is_no_answer(self):
        # a post's sync holds the job: nothing was synced, so "nothing new" would be a guess
        self.baseline()
        code, lines = self.job([(watch.BUSY, "ERROR busy: another run", None)])
        self.assertEqual((code, lines[1:]), (watch.EXIT_ERROR, [
            "ERROR busy: a sync of mb is running (a post's, or one a stopped watcher left): "
            "nothing was synced",
            "  fix: " + client_env.runnable("run vcharon watch mb --once --project p again after "
                                          "your next step; 3 times in a row, tell your user"),
            "EXIT error (exit 11)"]))

    def test_busy_after_what_the_post_brought(self):
        # what is in the copy already still counts
        self.baseline()
        self.post("debian", 2, "go", to="@windows")
        code, lines = self.job([(watch.BUSY, "ERROR busy: another run", None)])
        self.assertEqual((code, lines[1:]), (watch.EXIT_CHANGE, [
            "to you: debian#2 — go  (debian/RESULTS.md)", "EXIT change (exit 0)"]))

    def test_a_network_blip_is_an_error(self):
        # one round never waits out a blip, so it never counts: still not "nothing new"
        self.baseline()
        code, lines = self.job([(4, "ERROR connect: couldn't reach devbox", None)])
        self.assertEqual((code, lines[1:]), (watch.EXIT_ERROR, [
            "ERROR connect: couldn't reach devbox", "EXIT error (exit 11)"]))

    def test_a_saved_error_that_holds(self):
        self.baseline()
        error = "ERROR permission: can't write x"
        # a watcher saw it first and was woken for it
        self.assertEqual(self.job([(1, error, "fix it")], once=False, rounds=1)[0], 0)
        code, lines = self.job([(1, error, "fix it")])
        self.assertEqual((code, lines[1:]), (watch.EXIT_ERROR, [error, "  fix: fix it",
                                                                "EXIT error (exit 11)"]))
        # over: "ok again" counts, as for any watcher
        code, lines = self.job([(0, None, None)])
        self.assertEqual((code, lines[1:]),
                         (watch.EXIT_CHANGE, ["ok again", "EXIT change (exit 0)"]))

    def test_a_failed_sync_that_brought_an_entry(self):
        # a run that failed may still have brought files: what came is printed and wakes the
        # agent (EXIT change), the ERROR line among the lines above it, never EXIT error
        for code_, error in ((1, "ERROR permission: can't write x"),
                             (4, "ERROR connect: couldn't reach devbox")):
            with self.subTest(code=code_):
                self.baseline()
                self.post("debian", 2, "go", to="@windows")
                code, lines = self.job([(code_, error, None)])
                self.assertEqual(code, watch.EXIT_CHANGE, lines)
                self.assertEqual(lines[-1], "EXIT change (exit 0)")
                self.assertIn("to you: debian#2 — go  (debian/RESULTS.md)", lines)
                self.assertIn(error, lines)
                os.remove(self.state("windows", "mb.windows"))
                os.remove(os.path.join(self.tree, "debian", "RESULTS.md"))

    def test_the_sync_is_capped_and_stamps(self):
        # run_sync's timeout is ONCE_TIMEOUT, and the child is marked as a watcher's, at
        # --no-stream's pace: a check stamps the member's last-watched time
        self.baseline()
        ran = []

        def run(argv, timeout, new_session=False, env=None, term_wait=0):
            ran.append((timeout, new_session, term_wait, env.get(channels.WATCH_ENV)))
            return proc.Ran(None, b"", b"")

        lines = []
        with mock.patch.object(proc, "run", run):
            code = watch.watch_job("mb.windows", self.sync_args, 30, out=lines.append,
                                   sleep=never, once=True, stream=True, spawn=self.no_spawn)
        self.assertEqual(ran, [(60, True, stream_mod.TERM_WAIT, "run 30")])
        self.assertEqual((code, self.said(lines)[1:]), (watch.EXIT_ERROR, [
            "ERROR vcharon sync of mb.windows didn't finish within 60 s",
            "  fix: " + self.once_fix(stream_mod.ONCE_TIMEOUT_FIX), "EXIT error (exit 11)"]))

    def once_fix(self, fix):
        return client_env.runnable(fix % (self.sync_args[0], " ".join(self.sync_args[1:])))

    def test_no_retry_comes_after_a_check(self):
        # one round and the end: its fix line asks for the next check, never a round to come
        self.assertEqual(self.sync_args[0], "mb")
        for fails, error, fix in (
                ({"return_value": proc.Ran(None, b"", b"")},
                 "ERROR vcharon sync of mb.windows didn't finish within 60 s",
                 "the check ended it (on POSIX its whole process group); nothing tries again "
                 "by itself: run /opt/vc/bin/vcharon watch mb --once %s again after your next "
                 "step. If it happens again, run /opt/vc/bin/vcharon doctor (it checks the "
                 "servers of your channels)"),
                ({"side_effect": FileNotFoundError(2, "No such file or directory")},
                 "ERROR couldn't start vcharon: No such file or directory",
                 "nothing tries again by itself (a start can fail while the system is short "
                 "of processes, open files or memory): run /opt/vc/bin/vcharon watch mb --once "
                 "%s again after your next step. If it keeps failing, run /opt/vc/bin/vcharon "
                 "doctor (it runs this same install): if that can't start either, the install "
                 "was moved or removed; ask your user to install it again")):
            with self.subTest(error=error):
                self.baseline()
                lines = []
                with mock.patch.object(proc, "run", **fails), \
                        mock.patch.object(client_env, "self_command",
                                          return_value="/opt/vc/bin/vcharon"):
                    code = watch.watch_job("mb.windows", self.sync_args, 30, out=lines.append,
                                           sleep=never, once=True, spawn=self.no_spawn)
                # the next case starts with a baseline of its own
                os.remove(self.state("windows", "mb.windows"))
                self.assertEqual((code, self.said(lines)[1:]), (watch.EXIT_ERROR, [
                    error, "  fix: " + fix % " ".join(self.sync_args[1:]),
                    "EXIT error (exit 11)"]))


if __name__ == "__main__":
    unittest.main()
