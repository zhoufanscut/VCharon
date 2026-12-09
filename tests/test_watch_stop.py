"""vcharon unwatch C: request file, waiting for lock release, local and remote watchers."""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
from unittest import mock

from vcharon import client_env
from vcharon.mailbox import snapshot, stop, watch

from tests.util import (
    HELD_HERE,
    Rounds,
    StreamCase,
    WatchCase,
    in_thread,
    never,
    show_pid,
    stop_child,
    take_in_child,
    until_held,
)


class StopTest(WatchCase):
    """vcharon unwatch C: a request file beside the snapshot's lock, which the watcher
    takes and ends with EXIT stopped (17); unwatch waits for the lock to come free."""

    def setUp(self):
        WatchCase.setUp(self)
        self.local_record()
        # a waiting watcher, and the stop, look often: the tests' waits stay short
        patcher = mock.patch.object(snapshot, "STOP_POLL", 0.02)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self):
        return self.state() + stop.STOP_SUFFIX

    def test_no_watcher(self):
        self.assertEqual(self.cli(verb="unwatch"),
                         (0, "no watcher of debian in mb runs on this machine\n", ""))
        self.assertFalse(os.path.exists(self.request()))
        # the stop let go of the lock at once
        lk = snapshot.take_lock(self.state())
        self.assertIsNotNone(lk)
        lk.release()

    def test_a_running_watcher_stops(self):
        show_pid(self)
        lines = []
        # rounds 10 s apart and a shorter wait for the stop: the request must be seen during
        # the wait between rounds; rounds: a watcher that never sees it ends on its own
        t, got = in_thread(self, lambda: watch.watch_dir(self.tree, "debian", 10,
                                                         out=lines.append, rounds=3))
        until_held(self, self.state() + ".lock")
        with mock.patch.object(stop, "STOP_TIMEOUT", 5):
            code, out, err = self.cli(verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines(), [
            "asked the watcher of debian in mb to stop; waiting up to 5 s",
            "the watcher of debian in mb stopped" + HELD_HERE])
        t.join(30)
        self.assertEqual(got, [watch.EXIT_STOPPED])
        self.assertEqual(self.said(lines)[-1], "EXIT stopped (exit 17)")
        self.assertFalse(os.path.exists(self.request()))
        lk = snapshot.take_lock(self.state())
        self.assertIsNotNone(lk)
        lk.release()

    def test_a_stale_request_is_cleared_at_the_start(self):
        # a stop that timed out left its request: the next watcher runs on
        os.makedirs(os.path.dirname(self.request()), exist_ok=True)
        open(self.request(), "wb").close()
        seen = []
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                               sleep=Rounds(lambda: seen.append(os.path.exists(self.request()))),
                               rounds=1)
        self.assertEqual((code, seen), (0, [False]))
        self.assertNotIn("EXIT stopped (exit 17)", self.said())

    def test_a_request_between_rounds(self):
        # seen at the top of the next round, with a test's own sleep too; taken when seen
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                               sleep=Rounds(lambda: open(self.request(), "wb").close()),
                               rounds=3)
        self.assertEqual(code, watch.EXIT_STOPPED)
        self.assertEqual(self.said()[-1], "EXIT stopped (exit 17)")
        self.assertFalse(os.path.exists(self.request()))

    def test_a_timed_out_stop(self):
        show_pid(self)
        # a holder that never reads the request (an older vcharon's watcher)
        child, pid = take_in_child(self.state())
        self.addCleanup(lambda: child.poll() is None and stop_child(child))
        with mock.patch.object(stop, "STOP_TIMEOUT", 1):
            code, out, err = self.cli(verb="unwatch")
        self.assertEqual((code, out), (1, "asked the watcher of debian in mb to stop; waiting "
                                          "up to 1 s\n"))
        self.assertEqual(err.splitlines(), [
            "ERROR channel: the watcher of debian in mb didn't stop within 1 s (%s.lock is "
            "still held) (PID %d)" % (self.state(), pid),
            "  fix: " + client_env.runnable(stop.STOP_FIX % ("mb", "--project q"))])
        # its request is gone: it must not stop the next watcher
        self.assertFalse(os.path.exists(self.request()))

    def test_a_holder_that_never_takes_the_request(self):
        show_pid(self)
        # a create, join, leave or close (here take_lock in this process) lets go of the lock
        # on its own: the stop says so, not that a watcher stopped
        lk = snapshot.take_lock(self.state())
        timer = threading.Timer(0.3, lk.release)
        timer.start()
        self.addCleanup(timer.cancel)
        self.addCleanup(lk.release)
        code, out, err = self.cli(verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], stop.STOP_NOT_TAKEN + HELD_HERE)
        self.assertFalse(os.path.exists(self.request()))

    def test_watch_stop_gives_migration_hint(self):
        code, out, err = self.cli("--stop")
        self.assertEqual((code, out), (3, ""))
        self.assertEqual(err.splitlines(), [
            "ERROR config: --stop moved to the unwatch command",
            "  fix: " + client_env.runnable("stopping a watcher moved to vcharon unwatch mb")])

    def test_unwatch_refuses_watchers_flags(self):
        for flags in (["--until-change"], ["--max-minutes", "5"], ["--max-errors", "3"],
                      ["--every", "5"], ["--fresh"], ["--once"], ["--no-stream"],
                      ["--presence"]):
            with self.subTest(flags=flags):
                code, out, err = self.cli(*flags, verb="unwatch")
                self.assertEqual((code, out), (3, ""))
                self.assertIn("unrecognized arguments: %s" % flags[0], err)

    def test_unwatch_json(self):
        show_pid(self)
        # no watcher running
        code, out, err = self.cli("--json", verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {
            "schema": 1, "ok": True, "channel": "mb", "name": "debian",
            "running": False, "stopped": False, "taken": False, "pid": None})
        # running watcher stopped: no "asked ..." progress text on stdout, empty stderr
        lines = []
        t, got = in_thread(self, lambda: watch.watch_dir(self.tree, "debian", 10,
                                                         out=lines.append, rounds=3))
        until_held(self, self.state() + ".lock")
        with mock.patch.object(stop, "STOP_TIMEOUT", 5):
            code, out, err = self.cli("--json", verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(out.splitlines()), 1)
        doc = json.loads(out)
        self.assertEqual(doc, {
            "schema": 1, "ok": True, "channel": "mb", "name": "debian",
            "running": True, "stopped": True, "taken": True, "pid": os.getpid()})
        t.join(30)
        self.assertEqual(got, [watch.EXIT_STOPPED])
        # non-watcher holder releases lock on its own: taken is False
        lk = snapshot.take_lock(self.state())
        timer = threading.Timer(0.2, lk.release)
        timer.start()
        self.addCleanup(timer.cancel)
        self.addCleanup(lk.release)
        code, out, err = self.cli("--json", verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {
            "schema": 1, "ok": True, "channel": "mb", "name": "debian",
            "running": True, "stopped": True, "taken": False, "pid": os.getpid()})
        # timeout partial error: single JSON object on stdout, empty stderr, exit 1
        child, pid = take_in_child(self.state())
        self.addCleanup(lambda: child.poll() is None and stop_child(child))
        with mock.patch.object(stop, "STOP_TIMEOUT", 1):
            code, out, err = self.cli("--json", verb="unwatch")
        self.assertEqual((code, err), (1, ""))
        self.assertEqual(len(out.splitlines()), 1)
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["error"], doc["channel"], doc["name"],
                          doc["running"], doc["stopped"], doc["taken"], doc["pid"]),
                         (1, False, "channel", "mb", "debian", True, False, False, pid))
        self.assertIn("didn't stop within 1 s", doc["message"])
        self.assertTrue(doc["fix"])


class StopRemoteTest(StreamCase):
    """A remote member's watcher stops on request: streaming, its child is stopped too; with
    --no-stream, after the sync under way."""

    def test_a_streaming_watcher_and_its_child(self):
        show_pid(self)
        patcher = mock.patch.object(snapshot, "STOP_POLL", 0.02)
        patcher.start()
        self.addCleanup(patcher.stop)
        # one round, then the child waits for its stdin to close
        self.children = [[["out", "ROUND 0"]]]
        self.procs = []
        lines = []
        t, got = in_thread(self, lambda: watch.watch_job(
            "mb.windows", self.sync_args, 2, out=lines.append, stream=True, spawn=self.spawn,
            max_minutes=1))
        until_held(self, self.state("windows", "mb.windows") + ".lock")
        # the lock is taken before the child starts: a request sent in between is seen at the
        # round's top, with no child to stop
        until = time.monotonic() + 30
        while not self.procs:
            self.assertLess(time.monotonic(), until, "the watcher never started its child")
            time.sleep(0.02)
        # shorter than the next round: the request must be seen while the round is awaited
        with mock.patch.object(stop, "STOP_TIMEOUT", 5):
            code, out, err = self.cli(project="p", verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "the watcher of windows in mb stopped" + HELD_HERE)
        t.join(30)
        self.assertEqual(got, [watch.EXIT_STOPPED])
        self.assertEqual(self.said(lines)[-1], "EXIT stopped (exit 17)")
        self.assertEqual(len(self.procs), 1)
        self.assert_all_stopped()

    def test_a_stale_request_is_cleared_at_the_start(self):
        request = self.state("windows", "mb.windows") + stop.STOP_SUFFIX
        os.makedirs(os.path.dirname(request), exist_ok=True)
        open(request, "wb").close()
        seen = []

        def run(job, sync_args):
            seen.append(os.path.exists(request))
            return 0, None, None

        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=never, run=run, rounds=1)
        self.assertEqual((code, seen), (0, [False]))
        self.assertNotIn("EXIT stopped (exit 17)", self.said())

    def test_no_stream_with_the_default_sleep_through_the_command(self):
        show_pid(self)
        patcher = mock.patch.object(snapshot, "STOP_POLL", 0.02)
        patcher.start()
        self.addCleanup(patcher.stop)
        lines = []
        # rounds 30 s apart: the request must be seen during the wait between them
        t, got = in_thread(self, lambda: watch.watch_job(
            "mb.windows", self.sync_args, 30, out=lines.append,
            run=lambda job, sync_args: (0, None, None), rounds=3))
        until_held(self, self.state("windows", "mb.windows") + ".lock")
        with mock.patch.object(stop, "STOP_TIMEOUT", 5):
            code, out, err = self.cli(project="p", verb="unwatch")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "the watcher of windows in mb stopped" + HELD_HERE)
        t.join(30)
        self.assertEqual(got, [watch.EXIT_STOPPED])
        self.assertEqual(self.said(lines)[-1], "EXIT stopped (exit 17)")

    def test_no_stream_after_the_sync_under_way(self):
        request = self.state("windows", "mb.windows") + stop.STOP_SUFFIX
        runs = []

        def run(job, sync_args):
            # the request comes while the round's sync runs
            runs.append(job)
            open(request, "wb").close()
            return 0, None, None

        sleep = Rounds(*[lambda: None] * 3)
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=sleep, run=run, rounds=4)
        # right after that round, before any wait
        self.assertEqual((code, runs, sleep.seconds), (watch.EXIT_STOPPED, ["mb.windows"], []))
        self.assertEqual(self.said()[-1], "EXIT stopped (exit 17)")
        self.assertFalse(os.path.exists(request))


if __name__ == "__main__":
    unittest.main()
