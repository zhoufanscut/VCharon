"""vcharon watch: scans, the lines it prints, both modes; the time on each line,
the saved snapshot, its lock, --until-change and the limits; a channel's entries,
snapshot version 2."""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from vcharon import (
    channels,
    charter,
    cli,
    client_env,
    entries,
    install,
    kind,
    membership,
    platform,
    skill,
)
from vcharon.mailbox import read, snapshot, stop, watch
from vcharon.mailbox import stream as stream_mod
from vcharon.proto import VCharonError

from tests import util
from tests.util import (
    HELD_HERE,
    MAILBOX,
    SYNC,
    Clock,
    Rounds,
    WatchCase,
    locked,
    member_md,
    never,
    no_site_env,
    show_pid,
    watching,
    write_tree,
)


class ExitLineTest(unittest.TestCase):
    """Every EXIT line ends with the code the watcher exits with: an agent's tool may report
    another."""

    def ending(self, run):
        lines = []
        w = types.SimpleNamespace(say=lines.append, updated=False, closed=False, busy=None,
                                  error=None, stopped=False)
        code = run(w)
        m = re.fullmatch(r"EXIT [a-z0-9 ]+ \(exit (\d+)\)", lines[-1])
        self.assertIsNotNone(m, lines)
        self.assertEqual(int(m.group(1)), code, lines)
        return lines[-1]

    def test_the_line(self):
        self.assertEqual(watch.exit_line("quiet 1 min", watch.EXIT_QUIET),
                         "EXIT quiet 1 min (exit 10)")

    def test_each_ending_says_its_code(self):
        def once(changes=(), saved=True, **state):
            def run(w):
                vars(w).update(state)
                return watch._once(w, lambda: (list(changes), False, saved))
            return run

        self.assertEqual(self.ending(once()), "EXIT nothing new (exit 16)")
        self.assertEqual(self.ending(once(["to you: a#1"])), "EXIT change (exit 0)")
        self.assertEqual(self.ending(once(saved=False)), "EXIT error (exit 11)")
        self.assertEqual(self.ending(once(closed=True)), "EXIT closed (exit 13)")
        self.assertEqual(self.ending(once(updated=True)), "EXIT updated (exit 14)")
        self.assertEqual(self.ending(
            lambda w: watch._once(w, None, orphaned=lambda: True)), "EXIT orphaned (exit 15)")
        clock = Clock()

        def sleep(seconds):
            clock.t += seconds

        self.assertEqual(self.ending(lambda w: watch._loop(
            w, 10, sleep, lambda: ([], False, True), clock, False, False, 1, 10, None)),
            "EXIT quiet 1 min (exit 10)")
        self.assertEqual(self.ending(lambda w: watch._loop(
            w, 10, sleep, lambda: ([], False, True), clock, False, False, 1, 10, None,
            stopped=lambda: True)), "EXIT stopped (exit 17)")


class ScanTest(WatchCase):
    def test_what_it_skips(self):
        write_tree(self.tree, {"debian/STEPS.md": b"s", "debian/windows/x": b"x",
                               "windows/mine.md": b"m", ".vcharon-stage-0123/1": b"",
                               "mac/.VCHARON-STAGE-ab/2": b"", "mac/a b.md": b"ab", "empty/": None})
        if hasattr(os, "symlink"):
            try:
                os.symlink("debian", os.path.join(self.tree, "link"))
            except OSError:
                pass
        self.assertEqual(sorted(watch.scan(self.tree, "windows")),
                         ["debian/MEMBER.md", "debian/STEPS.md", "debian/windows/x",
                          "mac/a b.md"])
        # a missing root is an error, not an empty tree: every file would look gone
        with self.assertRaises(FileNotFoundError):
            watch.scan(os.path.join(self.tmp, "missing"), "windows")

    def test_fold(self):
        # a Windows or macOS client: Windows/ is the own folder there
        write_tree(self.tree, {"Windows/a": b"a", "debian/b": b"b"})
        self.assertEqual(sorted(watch.scan(self.tree, "windows", fold=True)),
                         ["debian/MEMBER.md", "debian/b"])
        self.assertEqual(sorted(watch.scan(self.tree, "windows")),
                         ["Windows/a", "debian/MEMBER.md", "debian/b"])

    def test_diff(self):
        old = {"a": (1, 1), "b": (1, 1), "c": (1, 1)}
        new = {"a": (1, 1), "b": (1, 2), "d": (1, 1)}
        self.assertEqual(watch.diff(old, new), ["changed b", "gone c", "new d"])
        self.assertEqual(watch.diff(new, new), [])
        # a member's .md files are read for entries, never shown as files; the top's are
        old = {"m/a.md": (1, 1), "m/b.md": (1, 1), "m/x.MD": (1, 1), "top.md": (1, 1)}
        new = {"m/a.md": (1, 2), "m/c.md": (1, 1), "m/x.MD": (1, 2), "top.md": (1, 2)}
        self.assertEqual(watch.diff(old, new), ["changed m/x.MD", "changed top.md"])


class ServerModeTest(WatchCase):
    def test_rounds(self):
        # files that aren't entry files; entries have their own tests (EntriesTest)
        write_tree(self.tree, {"windows/run.log": b"r", "debian/STEPS.md": b"s"})

        def change():
            write_tree(self.tree, {"windows/run.log": b"rr", "windows/new.patch": b"n",
                                   "mac/x": b"x"})
            os.utime(os.path.join(self.tree, "windows", "run.log"), ns=(1, 1))

        def own():
            # only the watcher's own folder changes: nothing to say
            write_tree(self.tree, {"debian/STEPS.md": b"s2", "debian/.vcharon-stage-1/x": b""})
            self.post("debian", 2, "own", to="@windows")

        def remove():
            shutil.rmtree(os.path.join(self.tree, "windows"))

        sleep = Rounds(lambda: None, change, own, remove)
        # --until-change prints each round's lines as it goes; they never end it
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=sleep,
                               rounds=4, until_change=True)
        self.assertEqual(code, 0)
        self.assertEqual(self.said(), [watching(self.tree, 1),
                                       "new mac/x", "new windows/new.patch",
                                       "changed windows/run.log",
                                       "gone windows/new.patch", "gone windows/run.log"])
        self.assertEqual(sleep.seconds, [10] * 4)

    def test_paths_under_the_home_print_with_a_tilde(self):
        # agents quote these lines into channel entries: the home folder shows as ~
        short = "~" + self.tree[len(self.tmp):]
        with mock.patch.object(platform, "home", return_value=self.tmp):
            code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                                   sleep=Rounds(lambda: shutil.rmtree(self.tree)), rounds=1)
        self.assertEqual(code, 13)
        said = self.said()
        self.assertEqual(said[0], watching(short, 0))
        self.assertTrue(said[1].startswith("ERROR can't read %s: " % short), said)


class HoldTest(WatchCase):
    """A watcher without --until-change or --once, whose every line is a turn under a Monitor,
    holds the lines that wake nobody (other entries, files that aren't entries) and prints them
    merged just before its next line, or its EXIT line (DESIGN, "The watcher in a channel")."""

    # what the first two rounds below hold, merged: 2 + 1 other entries, mac/a.log new then
    # changed, mac/old.log changed, mac/tmp new
    HELD = ("3 other entries (mac, win)", "new mac/a.log", "changed mac/old.log", "new mac/tmp")

    def setUp(self):
        WatchCase.setUp(self)
        write_tree(self.tree, {"mac/old.log": b"o"})
        # the lines printed before each step, from the third on
        self.before = []

    def first(self):
        self.post("mac", 1, "one", to="@win")
        self.post("mac", 2, "two", to="@win")
        write_tree(self.tree, {"mac/a.log": b"a", "mac/old.log": b"oo"})

    def second(self):
        self.post("win", 1, "three", to="@mac")
        write_tree(self.tree, {"mac/a.log": b"aa", "mac/tmp": b"t"})

    def look(self):
        self.before.append(self.said())

    def watch(self, *steps, **kw):
        """(exit code, lines without their time) of a local watcher whose rounds come after
        first, second and each of steps, each step after a look at what was printed."""
        def looking(step):
            return lambda: (self.look(), step())

        sleep = Rounds(self.first, self.second, *[looking(s) for s in steps],
                       clock=kw.pop("clock", None))
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=sleep,
                               **kw)
        return code, self.said()

    def test_nothing_prints_alone(self):
        code, lines = self.watch(lambda: None, lambda: None, rounds=4)
        self.assertEqual(code, 0)
        # two rounds of quiet lines printed nothing, nor a third that brought none
        self.assertEqual(self.before, [[watching(self.tree, 1)]] * 2)
        # a test's last round ends with no EXIT line: they come when the watch ends
        self.assertEqual(lines, [watching(self.tree, 1), *self.HELD])

    def test_merged_before_a_to_you_line(self):
        def third():
            os.remove(os.path.join(self.tree, "mac", "tmp"))
            os.remove(os.path.join(self.tree, "mac", "old.log"))
            self.post("win", 2, "four", to="@mac")
            self.post("mac", 3, "for you", to="@debian")

        code, lines = self.watch(third, rounds=3)
        self.assertEqual(code, 0)
        self.assertEqual(self.before, [[watching(self.tree, 1)]])
        # the third round's own quiet lines join them, before its to you line; a file new
        # and gone again is left out, one changed then gone is gone, one new then changed new
        self.assertEqual(lines, [watching(self.tree, 1), "4 other entries (mac, win)",
                                 "new mac/a.log", "gone mac/old.log",
                                 "to you: mac#3 — for you  (mac/RESULTS.md)"])

    def test_held_again_after_a_flush(self):
        def third():
            self.post("mac", 3, "for you", to="@debian")

        def fourth():
            self.post("mac", 4, "five", to="@win")

        _code, lines = self.watch(third, fourth, rounds=4)
        self.assertEqual(self.before[-1], [watching(self.tree, 1), *self.HELD]
                         + ["to you: mac#3 — for you  (mac/RESULTS.md)"])
        self.assertEqual(lines[len(self.before[-1]):], ["1 other entry (mac)"])

    def test_merged_before_to_all_and_next(self):
        # mac leads: its CLOSED to @all is to all, with its next: line
        self.member("debian", leader="mac")

        def third():
            self.post("mac", 3, "CLOSED", to="@all")

        _code, lines = self.watch(third, rounds=3)
        self.assertEqual(lines, [watching(self.tree, 1), *self.HELD] + [
            "to all: mac#3 — CLOSED  (mac/RESULTS.md)",
            watch.Nexts("mb", "debian").closed])

    def test_merged_before_a_warn(self):
        def third():
            write_tree(self.tree, {"stray.txt": b"s"})

        _code, lines = self.watch(third, rounds=3)
        # the stray file's own line is the third round's, held too
        self.assertEqual(lines[:-1], [watching(self.tree, 1), *self.HELD] + ["new stray.txt"])
        self.assertTrue(lines[-1].startswith("WARN stray.txt at the top"), lines)

    def test_merged_before_error_and_ok_again(self):
        real = watch.scan
        fail = [False]

        def scan(root, me, fold=False):
            if fail[0]:
                raise PermissionError(13, "Permission denied")
            return real(root, me, fold)

        def broken():
            fail[0] = True

        def fixed():
            fail[0] = False
            os.remove(os.path.join(self.tree, "mac", "tmp"))

        with mock.patch.object(watch, "scan", scan):
            _code, lines = self.watch(broken, fixed, rounds=4)
        error = "ERROR can't read %s: Permission denied" % self.tree
        self.assertEqual(self.before[-1], [watching(self.tree, 1), *self.HELD] + [error])
        # the round after: its file line, then ok again
        self.assertEqual(lines[len(self.before[-1]):], ["gone mac/tmp", "ok again"])

    def test_merged_before_exit_quiet(self):
        clock = Clock()
        code, lines = self.watch(*[lambda: None] * 4, clock=clock, timer=clock, max_minutes=1)
        self.assertEqual(code, watch.EXIT_QUIET)
        self.assertEqual(lines, [watching(self.tree, 1), *self.HELD]
                         + ["EXIT quiet 1 min (exit 10)"])
        # the held lines have the time they were printed: the EXIT line's
        self.assertEqual({line[:20] for line in self.lines[1:]},
                         {self.lines[-1][:20]})

    def test_merged_before_exit_stopped(self):
        def asked():
            open(self.state() + stop.STOP_SUFFIX, "wb").close()

        code, lines = self.watch(asked, rounds=3)
        self.assertEqual(code, watch.EXIT_STOPPED)
        self.assertEqual(lines, [watching(self.tree, 1), *self.HELD]
                         + ["EXIT stopped (exit 17)"])

    def test_merged_before_exit_closed(self):
        code, lines = self.watch(lambda: shutil.rmtree(self.tree), rounds=3)
        self.assertEqual(code, watch.EXIT_CLOSED)
        self.assertEqual(lines[:len(self.HELD) + 1], [watching(self.tree, 1), *self.HELD])
        self.assertTrue(lines[len(self.HELD) + 1].startswith("ERROR can't read "), lines)
        self.assertEqual(lines[-1], "EXIT closed (exit 13)")

    def test_merged_before_exit_interrupted(self):
        # a Ctrl-C, or a SIGTERM, during the wait: the watch unwinds, then command.py prints
        # its EXIT line
        self.local_record()
        steps = [self.first, self.second]

        def sleep(request, seconds):
            if not steps:
                raise KeyboardInterrupt
            steps.pop(0)()

        with mock.patch.object(stop.StopRequest, "sleep", sleep):
            code, out, err = self.cli()
        self.assertEqual((code, err), (130, "vcharon: interrupted\n"))
        self.assertEqual(self.said(out.splitlines()), [watching(self.tree, 1), *self.HELD]
                         + ["EXIT interrupted (exit 130)"])

    def test_a_remote_member_holds_too(self):
        # its watch ends here by a Ctrl-C in its second round: the held lines come first
        sync_args = self.write_config(self)
        runs = []

        def run(job, sync_args):
            runs.append(job)
            if len(runs) == 2:
                self.look()
                raise KeyboardInterrupt
            self.post("debian", 2, "x", to="@mac")
            write_tree(self.tree, {"mac/x": b"x"})
            return 0, None, None

        with self.assertRaises(KeyboardInterrupt):
            watch.watch_job("mb.windows", sync_args, 1, out=self.lines.append,
                            sleep=lambda s: None, run=run)
        self.assertEqual(self.before, [[watching(self.tree, 1)]])
        self.assertEqual(self.said(), [watching(self.tree, 1), "1 other entry (debian)",
                                       "new mac/x"])

    def test_until_change_and_once_print_each_round(self):
        # neither is read line by line: a round's lines come in its own order, at once
        def both():
            self.post("mac", 1, "for you", to="@debian")
            self.post("mac", 2, "other", to="@win")
            write_tree(self.tree, {"mac/x": b"x"})

        mine = ["to you: mac#1 — for you  (mac/RESULTS.md)", "1 other entry (mac)",
                "new mac/x"]
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                               sleep=Rounds(both), until_change=True)
        self.assertEqual((code, self.said()[1:]), (0, mine + ["EXIT change (exit 0)"]))
        shutil.rmtree(self.tree)
        os.remove(self.state())
        self.member()
        write_tree(self.tree, {"mac/old.log": b"o"})
        self.assertEqual(watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never,
                                         rounds=0), 0)
        both()
        lines = []
        code = watch.watch_dir(self.tree, "debian", 10, out=lines.append, sleep=never,
                               once=True)
        self.assertEqual((code, self.said(lines)[1:]), (0, mine + ["EXIT change (exit 0)"]))
        # a remote member, windows: its first --until-change round, then a --once check
        sync_args = self.write_config(self)

        def bringing(n, name):
            def run(job, sync_args):
                self.post("mac", n, "for you", to="@windows")
                self.post("mac", n + 1, "other", to="@debian")
                write_tree(self.tree, {"mac/" + name: b"x"})
                return 0, None, None
            return run

        def theirs(n, name):
            return ["to you: mac#%d — for you  (mac/RESULTS.md)" % n, "1 other entry (mac)",
                    "new mac/" + name, "EXIT change (exit 0)"]

        lines = []
        code = watch.watch_job("mb.windows", sync_args, 1, out=lines.append, sleep=never,
                               run=bringing(3, "y"), until_change=True)
        self.assertEqual((code, self.said(lines)[1:]), (0, theirs(3, "y")))
        lines = []
        code = watch.watch_job("mb.windows", sync_args, 1, out=lines.append, sleep=never,
                               run=bringing(5, "z"), once=True)
        self.assertEqual((code, self.said(lines)[1:]), (0, theirs(5, "z")))


class LocalStampTest(WatchCase):
    """A local member's rounds stamp its last-watched time beside the channel root, silently,
    and only for a channel in this machine's root."""

    def setUp(self):
        WatchCase.setUp(self)
        self.root = os.path.join(self.tmp, "channels")
        self.tree = os.path.join(self.root, "mb")
        self.member()
        patch = mock.patch.dict(os.environ, {"VCHARON_CHANNELS_ROOT": self.root})
        patch.start()
        self.addCleanup(patch.stop)
        self.stamp = os.path.join(self.tmp, "seen", "mb", "debian")

    def test_a_round_stamps(self):
        # a positive control: a file that isn't an entry still prints its line
        sleep = Rounds(lambda: write_tree(self.tree, {"windows/x.txt": b"x"}))
        code = watch.watch_dir(self.tree, "debian", 7, out=self.lines.append, sleep=sleep,
                               rounds=1)
        self.assertEqual(code, 0)
        self.assertEqual(self.said(), [watching(self.tree, 0), "new windows/x.txt"])
        with open(self.stamp, "rb") as f:
            self.assertEqual(f.read(), b"local 7\n")
        self.assertEqual(channels.list_seen(self.root, "mb")["debian"][1], "local 7")

    def test_a_failed_stamp_says_nothing(self):
        with open(os.path.join(self.tmp, "seen"), "wb") as f:
            f.write(b"not a folder")
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                               sleep=Rounds(lambda: None), rounds=1)
        self.assertEqual(code, 0)
        self.assertEqual(self.said(), [watching(self.tree, 0)])

    def test_a_failed_scan_isnt_stamped(self):
        # a round that couldn't read the channel isn't a watched round
        def scan(root, me, fold=False):
            raise PermissionError(13, "Permission denied")

        with mock.patch.object(watch, "scan", scan):
            watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                            sleep=Rounds(lambda: None), rounds=1)
        self.assertTrue(any("Permission denied" in line for line in self.said()))
        self.assertFalse(os.path.lexists(self.stamp))

    def test_a_folder_outside_the_root_isnt_stamped(self):
        # even with a channel of the same name and member there: the stamp would be that one's
        os.environ["VCHARON_CHANNELS_ROOT"] = os.path.join(self.tmp, "elsewhere")
        write_tree(os.path.join(self.tmp, "elsewhere"), {"mb/debian/": None})
        watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                        sleep=Rounds(lambda: None), rounds=1)
        self.assertFalse(os.path.lexists(os.path.join(self.tmp, "seen")))


class TimeTest(WatchCase):
    def test_every_line_starts_with_the_local_time(self):
        write_tree(self.tree, {"mac/x": b"x"})
        real = watch.scan
        fail = [False]

        def scan(root, me, fold=False):
            if fail[0]:
                raise PermissionError(13, "Permission denied")
            return real(root, me, fold)

        def made():
            write_tree(self.tree, {"mac/y": b"y"})

        def broken():
            fail[0] = True

        def fixed():
            fail[0] = False

        clock = Clock()
        with mock.patch.object(watch, "scan", scan):
            code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                                   sleep=Rounds(made, broken, fixed, *[lambda: None] * 3,
                                                clock=clock),
                                   clock=clock, timer=clock, max_minutes=1)
        # a minute after the start, between rounds; the file line, held from 09:05:56, has
        # the time it was printed, just before the ERROR line
        self.assertEqual(code, 10)
        self.assertEqual(self.lines, [
            "2026-10-01 09:05:46 " + watching(self.tree, 1),
            "2026-10-01 09:06:06 new mac/y",
            "2026-10-01 09:06:06 ERROR can't read %s: Permission denied" % self.tree,
            "2026-10-01 09:06:16 ok again",
            "2026-10-01 09:06:46 EXIT quiet 1 min (exit 10)"])

class RootTest(WatchCase):
    def test_missing_at_the_start_is_empty(self):
        # in client mode, before the first run (server mode's tree holds the member's
        # MEMBER.md, so it's there); what the first run brings is all new
        sync_args = self.write_config(self)
        shutil.rmtree(self.tree)

        def run(job, sync_args):
            self.post("debian", 2, "first", to="@windows")
            write_tree(self.tree, {"mac/x": b"x"})
            return 0, None, None

        watch.watch_job("mb.windows", sync_args, 1, out=self.lines.append, sleep=never, run=run,
                        rounds=1)
        # the file line is held, then printed just before the round's to you line
        self.assertEqual(self.said(), [watching(self.tree, 0), "new mac/x",
                                       "to you: debian#2 — first  (debian/RESULTS.md)"])


class KeyTest(WatchCase):
    @unittest.skipUnless(util.CAN_SYMLINK, "no symlinks here")
    def test_two_spellings_of_one_dir_take_one_lock(self):
        show_pid(self)
        # the snapshot and lock name come from normcase(realpath(--dir)), so a watcher
        # started through a link sees the one already running (exit 12)
        alias = os.path.join(self.tmp, "alias")
        os.symlink(self.tree, alias)
        self.assertEqual(snapshot.snapshot_path(alias, "debian"), self.state())
        seen = []

        def second():
            lines = []
            seen.append(watch.watch_dir(alias, "debian", 10, out=lines.append, sleep=never,
                                        rounds=0))
            seen.append(self.said(lines))

        watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=Rounds(second), rounds=1)
        # the channel's name in the fix is the folder's, as the watcher was given it
        self.assertEqual(seen, [12, locked(self.state(), HELD_HERE, channel="alias")])

    @unittest.skipUnless(os.name == "posix", "normcase folds case on Windows")
    def test_a_plain_path_keeps_its_name(self):
        # with no links the name is the sha256 of the path as main passed it, so a running
        # watcher keeps its snapshot
        real = os.path.realpath(self.tree)
        old = hashlib.sha256(os.fsencode(real)).hexdigest()[:12]
        self.assertTrue(snapshot.snapshot_path(real, "debian")
                        .endswith("mailbox-watch-dir-debian-%s.json" % old))

    @unittest.skipUnless(util.CAN_SYMLINK, "no symlinks here")
    def test_a_restart_under_another_spelling_goes_on(self):
        # the saved snapshot is the same folder's under either spelling: what came while no
        # watcher ran is printed, both ways (A -> B -> A)
        alias = os.path.join(self.tmp, "alias")
        os.symlink(self.tree, alias)

        def start(root, rounds=1):
            # a restart from a saved snapshot runs its first round at once; a fresh start
            # would sleep first, and never() fails the test
            lines = []
            watch.watch_dir(root, "debian", 10, out=lines.append, sleep=never, rounds=rounds)
            return self.said(lines)

        start(self.tree, rounds=0)
        self.post("mac", 2, "one")
        lines = start(alias)
        self.assertFalse(any(l.startswith("note: ignoring") for l in lines), lines)
        self.assertIn("to you: mac#2 — one  (mac/RESULTS.md)", lines)
        self.post("mac", 3, "two")
        lines = start(self.tree)
        self.assertFalse(any(l.startswith("note: ignoring") for l in lines), lines)
        self.assertIn("to you: mac#3 — two  (mac/RESULTS.md)", lines)
        self.assertNotIn("to you: mac#2 — one  (mac/RESULTS.md)", lines)


class WarnTest(WatchCase):
    """Server mode's WARN lines: names clients leave out at the top, and case
    twins in a writer's folder."""

    @unittest.skipIf(util.folds_case(), util.FOLDS_CASE)
    def test_the_checks(self):
        write_tree(self.tree, {"debian/STEPS.md": b"s", "debian/Notes.md": b"N",
                               "debian/notes.md": b"n", "mac/Sub/a": b"a", "mac/sub/b": b"b",
                               "mac/X.md": b"x", "mac/x.md/": None, "Mac/CASE.md": b"c",
                               "Debian/": None, "notes.md": b"n", "con/": None,
                               "README": b"r", "windows/ok.md": b"o",
                               # a stray's own twins don't matter: clients leave it out
                               "Stray/a": b"a", "Stray/A": b"A",
                               # composed and decomposed: one name on macOS only
                               "windows/\u00e9.md": b"1", "windows/e\u0301.md": b"2",
                               ".vcharon-stage-x/": None, "debian/.vcharon-stage-a/A": b"a",
                               "debian/.vcharon-stage-a/a": b"a",
                               # deeper in a writer's folder
                               "debian/sub/deep/A.md": b"a", "debian/sub/deep/a.md": b"a",
                               # names a Windows client can't hold
                               "mac/CON.md": b"c", "mac/a:b.md": b"c", "mac/dot./": None})
        os.symlink("mac", os.path.join(self.tree, "link"))
        os.symlink("x.md", os.path.join(self.tree, "mac", "inner"))
        os.mkfifo(os.path.join(self.tree, "debian", "pipe"))
        with open(os.path.join(os.fsencode(self.tree), b"debian", b"\xff.md"), "wb"):
            pass
        self.assertEqual(watch.warnings(self.tree, "debian"), sorted([
            "Debian/ at the top isn't a writer's folder: clients leave it out",
            "Mac/ at the top isn't a writer's folder: clients leave it out",
            "README at the top isn't a writer's folder: clients leave it out",
            "Stray/ at the top isn't a writer's folder: clients leave it out",
            "con/ at the top isn't a writer's folder: clients leave it out",
            "link at the top isn't a writer's folder: clients leave it out",
            "notes.md at the top isn't a writer's folder: clients leave it out",
            "case twins debian/Notes.md and debian/notes.md: macOS and Windows clients get "
            "nothing until one is removed",
            "case twins mac/Sub/ and mac/sub/: macOS and Windows clients get nothing until "
            "one is removed",
            "case twins mac/X.md and mac/x.md/: macOS and Windows clients get nothing until "
            "one is removed",
            "case twins windows/e\u0301.md and windows/\u00e9.md: macOS clients get nothing "
            "until one is removed",
            "case twins debian/sub/deep/A.md and debian/sub/deep/a.md: macOS and Windows "
            "clients get nothing until one is removed",
            "mac/CON.md: CON.md is a reserved name on Windows: Windows clients get nothing "
            "until it's renamed",
            "mac/a:b.md: a name holds \":\", which Windows doesn't allow: Windows clients get "
            "nothing until it's renamed",
            "mac/dot./: a name ends with a dot or a space, which Windows drops: Windows "
            "clients get nothing until it's renamed",
            "mac/inner is a symlink: every client gets nothing until it's removed",
            "debian/pipe is a special file: every client gets nothing until it's removed",
            "debian/\\xff.md isn't valid UTF-8: every client gets nothing until it's renamed"]))

    @unittest.skipIf(util.folds_case(), util.FOLDS_CASE)
    def test_a_failed_start_takes_the_warnings_as_a_baseline(self):
        # the start's scan failed (not a missing root): the first good round shows what's
        # there, files, entries and warnings alike, and none of it is a change. The old post
        # is the bait: a normal start's baseline throws away what read_entries tells, so only
        # here would a baseline that tells something show
        write_tree(self.tree, {"debian/STEPS.md": b"s", "Debian/": None, "mac/x": b"x"})
        self.post("mac", 1, "old", to="@debian")
        real = watch.scan
        calls = []

        def scan(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(13, "Permission denied")
            return real(*a, **kw)

        with mock.patch.object(watch, "scan", scan):
            code, lines = self.run_dir(lambda: None, lambda: None, fresh=True,
                                       until_change=True, max_minutes=25)
        # rounds ran out: no EXIT change on the baseline round, nor for the "ok again" of an
        # error that never counted
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            "ERROR can't read %s: Permission denied" % self.tree,
            watching(self.tree, 0, ", fresh start"),
            "WARN Debian/ at the top isn't a writer's folder: clients leave it out",
            "ok again"])

    def test_a_clean_tree_warns_nothing(self):
        write_tree(self.tree, {"debian/STEPS.md": b"s", "mac/x": b"x", "debian/mac/a": b"a",
                               "mac/Mac/b": b"b"})
        self.assertEqual(watch.warnings(self.tree, "debian"), [])
        _code, lines = self.run_dir(lambda: None)
        self.assertEqual(lines, [watching(self.tree, 2)])

    def test_once_while_it_lasts_then_cleared(self):
        write_tree(self.tree, {"debian/STEPS.md": b"s"})

        def stray():
            write_tree(self.tree, {"Mac/CASE.txt": b"c"})

        def removed():
            shutil.rmtree(os.path.join(self.tree, "Mac"))

        _code, lines = self.run_dir(stray, lambda: None, removed, lambda: None)
        text = "Mac/ at the top isn't a writer's folder: clients leave it out"
        self.assertEqual(lines, [watching(self.tree, 0), "new Mac/CASE.txt",
                                 "WARN " + text, "gone Mac/CASE.txt", "WARN cleared: " + text])

    @unittest.skipIf(util.folds_case(), util.FOLDS_CASE)
    def test_until_change_wakes_on_a_new_warning(self):
        write_tree(self.tree, {"debian/STEPS.md": b"s"})

        def twin():
            # an empty folder: no new, changed or gone line, only the WARN
            write_tree(self.tree, {"Debian/": None})

        code, lines = self.run_dir(lambda: None, twin, rounds=None, until_change=True,
                                   max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [watching(self.tree, 0),
                                 "WARN Debian/ at the top isn't a writer's folder: clients "
                                 "leave it out", "EXIT change (exit 0)"])

    @unittest.skipIf(util.folds_case(), util.FOLDS_CASE)
    def test_a_restart_shows_them_again_but_isnt_a_change(self):
        write_tree(self.tree, {"debian/STEPS.md": b"s", "Debian/": None})
        text = "Debian/ at the top isn't a writer's folder: clients leave it out"
        # a fresh start shows what's there already, as its file count
        code, lines = self.run_dir(rounds=0)
        self.assertEqual(lines, [watching(self.tree, 0), "WARN " + text])
        with open(self.state(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["warnings"], [text])
        saved = self.saved_at(self.state())
        # a restart shows it again, and its first round doesn't count it as a change
        clock = Clock()
        lines = []
        code = watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                               sleep=Rounds(*[lambda: None] * 6, clock=clock), clock=clock,
                               timer=clock, until_change=True, max_minutes=1)
        lines = self.said(lines)
        self.assertEqual(lines, [watching(self.tree, 0, ", since " + saved),
                                 "WARN " + text, "EXIT quiet 1 min (exit 10)"])
        self.assertEqual(code, 10)
        # gone while no watcher ran: the next start shows it, its first round clears it
        os.rmdir(os.path.join(self.tree, "Debian"))
        code, lines = self.run_dir(rounds=1)
        self.assertEqual(lines[1:], ["WARN " + text, "WARN cleared: " + text])

    def test_client_mode_warns_nothing(self):
        sync_args = self.write_config(self)

        def run(job, sync_args):
            write_tree(self.tree, {"debian/Notes.md": b"N", "Debian/x": b"x", "notes.md": b"n"})
            return 0, None, None

        watch.watch_job("mb.windows", sync_args, 30, out=self.lines.append, sleep=never, run=run,
                        rounds=1)
        self.assertFalse(any("WARN" in line for line in self.said()), self.lines)


class UntilChangeTest(WatchCase):
    def setUp(self):
        WatchCase.setUp(self)
        self.sync_args = self.write_config(self)

    def fake_runs(self, results):
        # the client's tree is there: a failed scan would count as an error too
        os.makedirs(self.tree, exist_ok=True)
        runs = []

        def run(job, sync_args):
            # (code, line, what it brings) and, if given, the fix line's text
            result = results.pop(0)
            code, line, spec = result[:3]
            runs.append(code)
            # what the run brings: files, or a call that posts entries
            spec() if callable(spec) else write_tree(self.tree, spec)
            return code, line, result[3] if len(result) > 3 else None

        return run, runs

    def saved_error(self, error, saved="then", counted=None):
        """A client snapshot saved by a watcher that showed error last, and woke for it."""
        path = self.state(me="windows", job="mb.windows")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        doc = {"version": 2, "root": self.tree, "me": "windows", "saved": saved, "files": {},
               "warnings": [], "seen": {}, "heads": {}, "loose": []}
        if error is not None:
            doc["error"] = error
            doc["counted"] = [watch.error_key(error)] if counted is None else counted
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        return path

    def snapshot(self):
        with open(self.state(me="windows", job="mb.windows"), encoding="utf-8") as f:
            return json.load(f)

    def until_change(self, results, rounds=None, max_errors=10):
        """A client watch with --until-change over the fake runs: (exit code, the lines
        without the watching line, the runs made)."""
        run, runs = self.fake_runs(results)
        lines = []
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=lines.append,
                               sleep=Rounds(*[lambda: None] * (len(results) - 1)), run=run,
                               until_change=True, max_minutes=25, max_errors=max_errors,
                               rounds=rounds)
        return code, self.said(lines)[1:], runs

    def never_counted(self, results, **kw):
        """A client watch whose start's scan fails with T, an error that then never counts:
        the fake runs fail with T (results' None) or as given. (exit code, lines, runs)."""
        os.makedirs(self.tree, exist_ok=True)
        t = "ERROR can't read %s: Permission denied" % self.tree
        real = watch.scan
        calls = []

        def scan(root, me, fold=False):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(13, "Permission denied")
            return real(root, me, fold)

        run, runs = self.fake_runs([(1, t, {}) if r is None else r for r in results])
        with mock.patch.object(watch, "scan", scan):
            code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                                   sleep=Rounds(*[lambda: None] * (len(results) - 1)), run=run,
                                   until_change=True, max_minutes=25, fresh=True, **kw)
        return code, self.said(), runs, t

    def test_a_long_block_never_ends_with_error(self):
        # the agent was woken for it: its rounds don't feed --max-errors
        d = "ERROR collision: debian/N.md and debian/n.md are the same path on Windows"
        self.saved_error(d)
        code, lines, runs = self.until_change([(1, d, {})] * 12, rounds=12, max_errors=3)
        self.assertEqual((code, lines), (0, [d]))
        # an uncounted blip inside it still counts toward the limit, and isn't reset by d
        lost = "ERROR lost: the connection closed"
        code, lines, runs = self.until_change([(1, lost, {}), (1, d, {})] * 3, max_errors=3)
        self.assertEqual((code, lines, runs), (11, [lost, d, lost, d, lost, "EXIT error (exit 11)"],
                                               [1] * 5))

    def test_busy_is_neither_error_nor_change(self):
        lost = "ERROR lost: the connection closed"
        busy = "ERROR busy: another run of mailbox.up is in progress"
        self.saved_error(lost)
        run, _runs = self.fake_runs([(1, lost, {}), (2, busy, {}), (2, busy, {}),
                                    (2, busy, lambda: self.post("debian", 2, "steps",
                                                                to="@all", file="STEPS.md"))])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=Rounds(*[lambda: None] * 3), run=run, until_change=True,
                               max_minutes=25, max_errors=2)
        # two busy rounds after an error: no line, no error count, no "ok again"; the scan
        # still runs, and what the other run brought is a change
        self.assertEqual(code, 0)
        self.assertEqual(self.said(), [watching(self.tree, 0, ", since then"), lost,
                                       "to all: debian#2 — steps  (debian/STEPS.md)",
                                       "EXIT change (exit 0)"])
        # a busy first round after a restart keeps the saved error, and the next shows it
        self.lines = []
        os.remove(os.path.join(self.tree, "debian", "STEPS.md"))
        self.saved_error(lost)
        run, _runs = self.fake_runs([(2, busy, {}), (1, lost, {})])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=Rounds(lambda: None), run=run, until_change=True,
                               max_minutes=25, rounds=2)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], [lost])

    def test_busy_doesnt_reset_the_error_count(self):
        busy = "ERROR busy: another run of mailbox.up is in progress"
        code, lines, runs, t = self.never_counted([None, (2, busy, {}), None], max_errors=2)
        self.assertEqual(code, 11)
        self.assertEqual(runs, [1, 2, 1])
        self.assertEqual(lines, [t, watching(self.tree, 0, ", fresh start"),
                                 "EXIT error (exit 11)"])

    def test_a_new_error_is_a_change(self):
        # a blocked down printed its ERROR and the watcher kept going
        collision = ("ERROR collision: debian/twin/Notes.md and debian/twin/notes.md are the "
                     "same path on Windows")
        run, runs = self.fake_runs([(0, None, {}), (1, collision, {}), (1, collision, {})])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=Rounds(*[lambda: None] * 2), run=run, until_change=True,
                               max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(runs, [0, 1])
        self.assertEqual(self.said(), [watching(self.tree, 0), collision,
                                       "EXIT change (exit 0)"])
        path = self.state(me="windows", job="mb.windows")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["error"], collision)
        # restarted, the same error: shown again, not a change; it keeps running
        self.lines = []
        run, runs = self.fake_runs([(1, collision, {})] * 2
                                   + [(1, collision, lambda: self.post("debian", 2, "a",
                                                                       to="@windows"))])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=Rounds(*[lambda: None] * 2), run=run, until_change=True,
                               max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(runs, [1, 1, 1])
        self.assertEqual(self.said()[1:], [collision,
                                           "to you: debian#2 — a  (debian/RESULTS.md)",
                                           "EXIT change (exit 0)"])
        # restarted again, still blocked: the saved text is still the error
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["error"], collision)
        # a different error after a restart is new: shown and counted
        self.lines = []
        other = "ERROR unsafe_path: debian/lnk: a symlink"
        run, runs = self.fake_runs([(1, other, {})])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=never, run=run, until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], [other, "EXIT change (exit 0)"])
        # and the good round after it, from the saved error too: "ok again" is a change
        self.lines = []
        run, runs = self.fake_runs([(0, None, {})])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=never, run=run, until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], ["ok again", "EXIT change (exit 0)"])
        # nothing pending: the keys aren't written, so an older watcher can read it
        self.assertEqual(sorted(self.snapshot()), ["files", "heads", "loose", "me", "root",
                                                   "saved", "seen", "version", "warnings"])
        # no error saved: a good round says nothing
        self.lines = []
        run, runs = self.fake_runs([(0, None, {})])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=never, run=run, until_change=True, max_minutes=25,
                               rounds=1)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], [])

    def test_a_new_error_is_a_change_in_server_mode(self):
        self.member()
        write_tree(self.tree, {"mac/x": b"x"})
        real = watch.scan
        fail = [False]

        def scan(root, me, fold=False):
            if fail[0]:
                raise PermissionError(13, "Permission denied")
            return real(root, me, fold)

        def broken():
            fail[0] = True

        error = "ERROR can't read %s: Permission denied" % self.tree
        clock = Clock()
        with mock.patch.object(watch, "scan", scan):
            code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                                   sleep=Rounds(broken, clock=clock), clock=clock, timer=clock,
                                   until_change=True, max_minutes=25)
            self.assertEqual(code, 0)
            self.assertEqual(self.said(), [watching(self.tree, 1), error,
                                           "EXIT change (exit 0)"])
            # the failed scan saved the error, but not the files' time
            with open(self.state(), encoding="utf-8") as f:
                doc = json.load(f)
            self.assertEqual(doc["error"], error)
            self.assertEqual(sorted(doc["files"]), ["mac/x"])
            self.assertEqual(doc["saved"], "2026-10-01 09:05:46")
            # restarted, still failing: shown again, and never an EXIT error, since it woke
            # the agent already
            again = []
            code = watch.watch_dir(self.tree, "debian", 10, out=again.append,
                                   sleep=Rounds(*[lambda: None] * 4, clock=clock), clock=clock,
                                   timer=clock, until_change=True, max_minutes=25,
                                   max_errors=2, rounds=5)
            self.assertEqual(code, 0)
            self.assertEqual(self.said(again)[1:], [error])
            self.assertEqual(self.saved_at(self.state()), doc["saved"])
            fail[0] = False
            back = []
            code = watch.watch_dir(self.tree, "debian", 10, out=back.append, sleep=never,
                                   until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said(back), [watching(self.tree, 1, ", since " + doc["saved"]),
                                           "ok again", "EXIT change (exit 0)"])

    def test_a_fresh_starts_error_isnt_printed_again(self):
        self.member()
        write_tree(self.tree, {"mac/x": b"x"})

        def scan(root, me, fold=False):
            raise PermissionError(13, "Permission denied")

        with mock.patch.object(watch, "scan", scan):
            code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                                   sleep=Rounds(lambda: None, lambda: None), fresh=True,
                                   until_change=True, max_minutes=25, max_errors=2)
        # a baseline: shown once, never a change; the error count ends it
        self.assertEqual(code, 11)
        self.assertEqual(self.said(), ["ERROR can't read %s: Permission denied" % self.tree,
                                       watching(self.tree, 0, ", fresh start"),
                                       "EXIT error (exit 11)"])

    def test_a_failed_first_save_then_a_failed_scan(self):
        self.member()
        # no saved time yet when the scan fails: the save uses the round's
        write_tree(self.tree, {"mac/x": b"x"})
        real = snapshot.save_snapshot
        calls = []
        fail = [False]

        def save(*args):
            calls.append(1)
            if len(calls) == 1:
                raise OSError(28, "No space left on device")
            return real(*args)

        real_scan = watch.scan

        def scan(root, me, fold=False):
            if fail[0]:
                raise PermissionError(13, "Permission denied")
            return real_scan(root, me, fold)

        def broken():
            fail[0] = True

        clock = Clock()
        with mock.patch.object(snapshot, "save_snapshot", save), \
                mock.patch.object(watch, "scan", scan):
            watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                            sleep=Rounds(broken, clock=clock), clock=clock, rounds=1)
        self.assertEqual(len(calls), 2)
        with open(self.state(), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["saved"], "2026-10-01 09:05:56")
        self.assertEqual(sorted(doc["files"]), ["mac/x"])

    def test_continuous_mode_shows_the_saved_error_again(self):
        lost = "ERROR lost: the connection closed"
        self.saved_error(lost)
        run, _runs = self.fake_runs([(1, lost, {}), (1, lost, {}),
                                    (4, "ERROR connect: x", {}), (0, None, {})])
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                               sleep=Rounds(*[lambda: None] * 3), run=run, rounds=4)
        self.assertEqual(code, 0)
        self.assertEqual(self.said(), [watching(self.tree, 0, ", since then"), lost,
                                       "ERROR connect: x", "ok again"])

    def test_the_keys(self):
        for line, key in (
                ("ERROR connect: couldn't reach devbox", "transport"),
                ("ERROR lost: the connection closed", "transport"),
                ("ERROR timeout: no answer in 60 s", "transport"),
                ("ERROR vcharon sync of mailbox didn't finish within 900 s", "transport"),
                ("ERROR couldn't start vcharon: No such file", "transport"),
                ("ERROR too_many_deletes: the plan deletes 612 files and directories, more "
                 "than max_deletes (500)", "too_many_deletes"),
                ("ERROR unsafe_path: debian/a: a symlink (and 3 more; see the log)",
                 "ERROR unsafe_path: debian/a: a symlink"),
                ("ERROR collision: debian/N.md and debian/n.md are the same path on macOS",
                 "ERROR collision: debian/N.md and debian/n.md are the same path on macOS"),
                ("ERROR vcharon sync of mailbox exited with 9",
                 "ERROR vcharon sync of mailbox exited with 9"),
                ("ERROR lostness: x", "ERROR lostness: x"),
                ("ERROR vanished: debian/a.md changed while it was being listed", "vanished"),
                ("ERROR aborted: couldn't read file 12: x", "aborted"),
                # a sync names the failing job; the connection's errors and the retry and
                # too_many_deletes codes are keyed as without it, a content error keeps it
                ("ERROR mailbox.up: connect: couldn't reach devbox", "transport"),
                ("ERROR Mail-Box_9.up: connect: x", "transport"),
                ("ERROR mailbox.down: lost: the connection closed", "transport"),
                ("ERROR mb4c.up: timeout: no answer in 60 s", "transport"),
                ("ERROR my..box.down: too_many_deletes: the plan deletes 612 files and "
                 "directories, more than max_deletes (500)", "too_many_deletes"),
                ("ERROR mailbox.down: vanished: debian/a.md changed while it was being listed",
                 "vanished"),
                ("ERROR mailbox.up: aborted: couldn't read file 12: x", "aborted"),
                ("ERROR mailbox.up: unsafe_path: lnk: a symlink (and 3 more; see the log)",
                 "ERROR mailbox.up: unsafe_path: lnk: a symlink"),
                # a name that looks like a code is a path, in either form
                ("ERROR unsafe_path: timeout: a symlink", "ERROR unsafe_path: timeout: a symlink"),
                ("ERROR mailbox.up: unsafe_path: lost: a symlink",
                 "ERROR mailbox.up: unsafe_path: lost: a symlink"),
                # only a mailbox job's name (S.up, S.down) is read as one
                ("ERROR mailbox.side: lost: x", "ERROR mailbox.side: lost: x")):
            with self.subTest(line=line):
                self.assertEqual(watch.error_key(line), key)
        # the same content error in up and in down: two problems, two keys
        self.assertNotEqual(watch.error_key("ERROR mailbox.up: unsafe_path: a: a symlink"),
                            watch.error_key("ERROR mailbox.down: unsafe_path: a: a symlink"))

    def test_an_error_saved_before_the_job_names(self):
        # a snapshot saved by an older watcher: read as ever; its content error's new text
        # is another key, one extra wake, and then no more
        old = "ERROR collision: debian/N.md and debian/n.md are the same path on Windows"
        new = "ERROR mailbox.down: collision: debian/N.md and debian/n.md are the same path on " \
              "Windows"
        self.saved_error(old)
        code, lines, runs = self.until_change([(1, new, {}), (1, new, {})], rounds=2)
        self.assertEqual((code, lines, runs), (0, [new, "EXIT change (exit 0)"], [1]))
        code, lines, runs = self.until_change([(1, new, {}), (1, new, {})], rounds=2)
        self.assertEqual((code, lines, runs), (0, [new], [1, 1]))
        # a saved connection error: the same key, no extra wake
        lost = "ERROR lost: the connection closed"
        self.saved_error(lost)
        new_lost = "ERROR mailbox.up: lost: the connection closed"
        code, lines, runs = self.until_change([(1, new_lost, {}), (1, new_lost, {})], rounds=2)
        self.assertEqual((code, lines, runs), (0, [new_lost], [1, 1]))

    def test_a_network_blip_wakes_nobody(self):
        lost = "ERROR lost: the connection closed"
        # one failed round: printed, and its "ok again", but no exit
        code, lines, runs = self.until_change([(1, lost, {}), (0, None, {})], rounds=2)
        self.assertEqual((code, lines), (0, [lost, "ok again"]))
        self.assertNotIn("error", self.snapshot())
        # two in a row: the second wakes the agent, though its line was printed already
        code, lines, runs = self.until_change([(1, lost, {}), (1, lost, {}), (0, None, {})])
        self.assertEqual((code, lines, runs), (0, [lost, "EXIT change (exit 0)"], [1, 1]))
        self.assertEqual(self.snapshot()["counted"], ["transport"])
        # a blip saved by a watcher that stopped right after it: the outage still wakes once
        self.saved_error(lost, counted=[])
        code, lines, runs = self.until_change([(1, lost, {}), (1, lost, {}), (0, None, {})])
        self.assertEqual((code, lines, runs), (0, [lost, "EXIT change (exit 0)"], [1, 1]))

    def test_vanished_and_aborted_need_two_rounds(self):
        for first, second in (("ERROR vanished: debian/a.md changed while it was being listed",
                               "ERROR vanished: debian/b.md changed while it was being listed"),
                              ("ERROR aborted: couldn't read file 3: x",
                               "ERROR aborted: couldn't read file 7: x")):
            with self.subTest(first=first):
                self.lines = []
                code, lines, _runs = self.until_change([(1, first, {}), (0, None, {})],
                                                      rounds=2)
                self.assertEqual((code, lines), (0, [first, "ok again"]))
                code, lines, _runs = self.until_change([(1, first, {}), (1, second, {})])
                self.assertEqual((code, lines), (0, [first, second, "EXIT change (exit 0)"]))
                code, lines, _runs = self.until_change([(0, None, {})])
                self.assertEqual(lines, ["ok again", "EXIT change (exit 0)"])

    def test_a_blip_right_after_a_recovery(self):
        lost = "ERROR lost: the connection closed"
        w = watch._Watch(self.tree, "windows", self.lines.append, Clock())
        self.assertEqual([w.status(lost), w.status(lost), w.status(None)], [0, 1, 1])
        # the next streak starts afresh: its first round is a blip again
        self.assertEqual([w.status(lost), w.status(None)], [0, 0])

    def test_two_retry_keys_in_a_row_are_two_blips(self):
        w = watch._Watch(self.tree, "windows", self.lines.append, Clock())
        self.assertEqual([w.status("ERROR lost: x"), w.status("ERROR vanished: a changed"),
                          w.status("ERROR aborted: couldn't read file 1: x")], [0, 0, 0])

    def test_a_start_error_counts_once_it_has_cleared(self):
        t = "ERROR can't read x: Permission denied"
        w = watch._Watch(self.tree, "windows", self.lines.append, Clock())
        self.assertEqual([w.status(t, baseline=True), w.status(t), w.status(None)], [0, 0, 0])
        self.assertEqual(w.status(t), 1)

    def test_alternating_connection_errors_wake_once_per_streak(self):
        a = "ERROR connect: couldn't reach devbox"
        b = "ERROR lost: the connection closed"
        code, lines, _runs = self.until_change([(4, a, {}), (1, b, {}), (4, a, {})])
        self.assertEqual((code, lines), (0, [a, b, "EXIT change (exit 0)"]))
        # restarted, still flapping: every new text printed, none a change
        code, lines, _runs = self.until_change([(4, a, {}), (1, b, {}), (4, a, {}), (1, b, {})],
                                              max_errors=2, rounds=4)
        self.assertEqual((code, lines), (0, [a, b, a, b]))
        # the next good round ends the streak, and wakes
        code, lines, _runs = self.until_change([(0, None, {})])
        self.assertEqual((code, lines), (0, ["ok again", "EXIT change (exit 0)"]))

    def test_a_blip_inside_a_blocked_down_wakes_nobody(self):
        d = "ERROR collision: debian/N.md and debian/n.md are the same path on Windows"
        lost = "ERROR lost: the connection closed"
        code, lines, _runs = self.until_change([(1, d, {})])
        self.assertEqual((code, lines), (0, [d, "EXIT change (exit 0)"]))
        code, lines, _runs = self.until_change([(1, d, {}), (1, lost, {}), (1, d, {}),
                                               (0, None, {})])
        self.assertEqual((code, lines), (0, [d, lost, d, "ok again", "EXIT change (exit 0)"]))

    def test_a_growing_count_wakes_once(self):
        one = "ERROR unsafe_path: debian/a: a symlink (and 1 more; see the log)"
        two = "ERROR unsafe_path: debian/a: a symlink (and 2 more; see the log)"
        code, lines, _runs = self.until_change([(1, one, {}), (1, two, {}), (1, two, {})],
                                              rounds=3)
        self.assertEqual((code, lines), (0, [one, "EXIT change (exit 0)"]))
        code, lines, _runs = self.until_change([(1, one, {}), (1, two, {})], rounds=2)
        self.assertEqual((code, lines), (0, [one, two]))

    def test_a_b_a_counts_each_once(self):
        # up's error can hide down's (the watcher reads vcharon's first stderr line)
        a = "ERROR unsafe_path: lnk: a symlink"
        b = "ERROR collision: debian/N.md and debian/n.md are the same path on Windows"
        self.assertEqual(self.until_change([(1, a, {})])[:2], (0, [a, "EXIT change (exit 0)"]))
        self.assertEqual(self.until_change([(1, a, {}), (1, b, {})])[:2],
                         (0, [a, b, "EXIT change (exit 0)"]))
        self.assertEqual(sorted(self.snapshot()["counted"]), [b, a])
        self.assertEqual(self.until_change([(1, b, {}), (1, a, {}), (1, b, {})], rounds=3)[:2],
                         (0, [b, a, b]))

    def test_client_mode_saves_a_failed_scans_error(self):
        os.makedirs(self.tree, exist_ok=True)
        real = watch.scan

        def scan(root, me, fold=False):
            raise PermissionError(13, "Permission denied")

        error = "ERROR can't read %s: Permission denied" % self.tree
        with mock.patch.object(watch, "scan", real):
            watch.watch_job("mb.windows", self.sync_args, 30, out=[].append, sleep=never,
                            run=lambda job, sync_args: (0, None, None), rounds=1)
        with mock.patch.object(watch, "scan", scan):
            code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                                   sleep=never, run=lambda job, sync_args: (0, None, None),
                                   until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], [error, "EXIT change (exit 0)"])
        self.assertEqual(self.snapshot()["error"], error)

    def test_a_busy_round_whose_scan_fails(self):
        os.makedirs(self.tree, exist_ok=True)
        busy = "ERROR busy: another run of mailbox.up is in progress"
        calls = []

        def scan(root, me, fold=False):
            # the start's scan works, the round's doesn't
            calls.append(1)
            if len(calls) > 1:
                raise PermissionError(13, "Permission denied")
            return {}

        with mock.patch.object(watch, "scan", scan):
            code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append,
                                   sleep=never, run=lambda job, sync_args: (2, busy, None),
                                   until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], ["ERROR can't read %s: Permission denied"
                                           % self.tree, "EXIT change (exit 0)"])

    def test_a_failed_save_ends_it(self):
        self.member()
        write_tree(self.tree, {"mac/x": b"x"})
        real = snapshot.save_snapshot
        full = [False]

        def save(*args):
            if full[0]:
                raise OSError(28, "No space left on device")
            return real(*args)

        def made():
            full[0] = True
            write_tree(self.tree, {"mac/y": b"y"})

        line = "ERROR can't save the snapshot %s: No space left on device" % self.state()
        with mock.patch.object(snapshot, "save_snapshot", save):
            code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                                   sleep=Rounds(made), until_change=True, max_minutes=25)
            # the next start prints mac/y again, since it wasn't saved
            again = []
            code2 = watch.watch_dir(self.tree, "debian", 10, out=again.append,
                                    sleep=never, until_change=True, max_minutes=25)
            # with nothing new too: a quiet round that couldn't save ends it the same way
            quiet = []
            code3 = watch.watch_dir(self.tree, "debian", 10, out=quiet.append,
                                    sleep=Rounds(lambda: None), fresh=True, until_change=True,
                                    max_minutes=25)
        # exit 0 would have the agent restart it, and print mac/y again, for ever
        self.assertEqual(code, 11)
        self.assertEqual(self.said(), [watching(self.tree, 1), "new mac/y", line,
                                       "EXIT error (exit 11)"])
        self.assertEqual(code2, 11)
        self.assertEqual(self.said(again)[1:], ["new mac/y", line, "EXIT error (exit 11)"])
        self.assertEqual(code3, 11)
        self.assertEqual(self.said(quiet), [watching(self.tree, 2, ", fresh start"),
                                            line, "EXIT error (exit 11)"])

    def test_changes_pending_at_the_start(self):
        self.member()
        write_tree(self.tree, {"mac/x": b"x"})
        watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never, rounds=0)
        write_tree(self.tree, {"mac/y": b"y"})
        self.post("mac", 1, "y", to="@debian")
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=never,
                               until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said()[1:], ["to you: mac#1 — y  (mac/RESULTS.md)", "new mac/y",
                                           "EXIT change (exit 0)"])

    def test_max_minutes_waits_for_the_round(self):
        # continuous mode: a run that takes the clock past the limit finishes its round first
        clock = Clock()
        runs = []

        def run(job, sync_args):
            runs.append(job)
            clock.t += 70
            self.post("debian", 2, "steps", to="@all", file="STEPS.md")
            return 0, None, None

        code = watch.watch_job("mb.windows", self.sync_args, 30, out=self.lines.append, sleep=never,
                               run=run, clock=clock, timer=clock, max_minutes=1)
        self.assertEqual(code, 10)
        self.assertEqual(runs, ["mb.windows"])
        self.assertEqual(self.said(), [watching(self.tree, 0),
                                       "to all: debian#2 — steps  (debian/STEPS.md)",
                                       "EXIT quiet 1 min (exit 10)"])
        path = self.state(me="windows", job="mb.windows")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)["files"]), ["debian/STEPS.md"])


class EntriesTest(WatchCase):
    """A channel's entries ("The watcher in a channel"). Server mode, as the
    member mac of the channel mb, led by debian (setUp's debian/MEMBER.md)."""

    def setUp(self):
        WatchCase.setUp(self)
        self.member("mac", "debian")
        self.member("windows", "debian")

    def run_mac(self, *steps, rounds=None, **kw):
        """SnapshotTest.run_dir as the member mac; the same count of rounds."""
        lines = []
        code = watch.watch_dir(self.tree, "mac", 10, out=lines.append,
                               sleep=Rounds(*steps) if steps else never,
                               rounds=len(steps) if rounds is None else rounds, **kw)
        return code, self.said(lines)

    def snapshot(self):
        with open(self.state(me="mac"), encoding="utf-8") as f:
            return json.load(f)

    def test_to_you_and_to_all_in_time_order(self):
        def posted():
            self.post("debian", 2, "the steps", to="@all", file="STEPS.md",
                      when="2026-10-01 09:10")
            self.post("windows", 2, "for mac", to="@mac @debian", when="2026-10-01 09:05")
            self.post("windows", 3, "for debian", to="@debian", when="2026-10-01 09:06")
            self.post("windows", 4, "everyone", to="@all", when="2026-10-01 09:07")

        code, lines = self.run_mac(posted, until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            watching(self.tree, 2),
            "to you: windows#2 — for mac  (windows/RESULTS.md)",
            "to all: debian#2 — the steps  (debian/STEPS.md)",
            "1 other entry (windows)",
            "note: @all from windows, not the leader: ignored",
            "EXIT change (exit 0)"])
        # each one once
        self.assertEqual(self.run_mac(lambda: None)[1][1:], [])

    def test_what_doesnt_count(self):
        # entries to others, without an ID, or with another member's ID, and a member's
        # @all: shown, summed, and none wakes --until-change
        def posted():
            self.post("windows", 2, "for debian", to="@debian")
            self.post("windows", 3, "everyone", to="@all")
            self.post("debian", 2, "for windows", to="@windows")
            with open(os.path.join(self.tree, "windows", "NOTES.md"), "ab") as f:
                f.write("# NOTES\n\n## 2026-10-01 09:00 — hand-written\n\n"
                        "## 2026-10-01 09:01 — debian#9 — copied\nto: @mac\n".encode())

        code, lines = self.run_mac(posted, lambda: None, until_change=True, max_minutes=25)
        # the rounds ran out: no EXIT
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            watching(self.tree, 2),
            "WARN entry debian#9 in windows/: not its folder's",
            "4 other entries (debian, windows)",
            "note: @all from windows, not the leader: ignored"])
        # told once, also after a restart
        self.assertEqual(self.run_mac(rounds=1)[1][1:], [])
        self.assertEqual(len(self.snapshot()["loose"]), 2)

    def test_a_join_wakes_the_leader_once(self):
        # MEMBER.md's #1 is addressed to the leader by design; only the JOIN wakes it
        def joined():
            self.member("linux", "debian")
            self.post("linux", 2, "JOIN", to="@debian")

        lines = []
        code = watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                               sleep=Rounds(joined), rounds=1, until_change=True,
                               max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(self.said(lines), [
            watching(self.tree, 2),
            "to you: linux#2 — JOIN  (linux/RESULTS.md)",
            "1 other entry (linux)",
            "EXIT change (exit 0)"])

    def test_the_leader_is_the_records_until_a_charter(self):
        # a server member's leader is its record's (vcharon join --local wrote it), not
        # MEMBER.md's, while no folder holds a CHANNEL.md; once one does, the charters' terms
        # say who leads (DESIGN, "Leader handoff")
        membership.write_record({"version": 1, "channel": "mb", "name": "mac",
                                  "leader": "windows", "ssh": None, "remote": self.tree,
                                  "machine": util.TEST_MACHINE_ID, "project": "p",
                                  "role": None, **util.record_format()})

        def posted():
            self.post("debian", 2, "from debian", to="@all")
            self.post("windows", 2, "from windows", to="@all")

        _code, lines = self.run_mac(posted)
        self.assertEqual(lines[1:], ["to all: windows#2 — from windows  (windows/RESULTS.md)",
                                     "note: @all from debian, not the leader: ignored"])
        self.lines.clear()
        write_tree(self.tree, {"debian/CHANNEL.md": b"# CHANNEL\n"})

        def more():
            self.post("debian", 3, "again debian", to="@all")
            self.post("windows", 3, "again windows", to="@all")

        # a restart from the saved snapshot: its first round comes at once, the posts after it
        _code, lines = self.run_mac(more, rounds=2)
        self.assertEqual(lines[1:], ["to all: debian#3 — again debian  (debian/RESULTS.md)",
                                     "note: @all from windows, not the leader: ignored"])

    def test_the_client_leader_is_the_sections(self):
        sync_args = self.write_config(self)
        os.remove(os.path.join(self.tree, "mac", "MEMBER.md"))

        def run(job, sync_args):
            self.post("debian", 2, "from debian", to="@all")
            self.post("mac", 2, "from mac", to="@all")
            return 0, None, None

        watch.watch_job("mb.windows", sync_args, 30, out=self.lines.append, sleep=never, run=run,
                        rounds=1)
        self.assertEqual(self.said()[1:], ["to all: debian#2 — from debian  (debian/RESULTS.md)",
                                           "note: @all from mac, not the leader: ignored"])

    def test_a_later_entry_can_come_a_round_first(self):
        # two files, and one run moves them in name order: #3 can come a round before #2
        def three():
            self.post("windows", 3, "three", to="@mac", file="B.md")

        def two():
            self.post("windows", 2, "two", to="@mac", file="A.md")

        _code, lines = self.run_mac(three, two, lambda: None)
        self.assertEqual(lines[1:], ["to you: windows#3 — three  (windows/B.md)",
                                     "to you: windows#2 — two  (windows/A.md)"])
        self.assertEqual(self.snapshot()["seen"]["windows"], {"low": 3, "more": []})
        # half way: what's seen is kept as low and more
        marks = snapshot.Marks({"windows": {"low": 1, "more": [3]}})
        self.assertEqual([marks.has("windows", n) for n in (1, 2, 3, 4)],
                         [True, False, True, False])
        marks.add("windows", 2)
        self.assertEqual(marks.doc()["seen"], {"windows": {"low": 3, "more": []}})

    def test_a_restart_tells_each_entry_once(self):
        self.run_mac(rounds=0)
        # while no watcher ran
        self.post("windows", 2, "two", to="@mac", when="2026-10-01 09:01")
        self.post("debian", 2, "steps", to="@all", file="STEPS.md", when="2026-10-01 09:02")
        _code, lines = self.run_mac(rounds=1)
        self.assertEqual(lines[1:], ["to you: windows#2 — two  (windows/RESULTS.md)",
                                     "to all: debian#2 — steps  (debian/STEPS.md)"])
        self.assertEqual(self.run_mac(rounds=1)[1][1:], [])
        # a file that changed with no new entry: nothing either
        with open(os.path.join(self.tree, "windows", "RESULTS.md"), "ab") as f:
            f.write(b"\na line under the last entry\n")
        self.assertEqual(self.run_mac(rounds=1)[1][1:], [])

    def test_an_edited_entry_is_warned_once(self):
        path = self.post("windows", 2, "two", to="@mac")
        self.run_mac(rounds=0)

        def edit(old, new):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.replace(old, new))

        code, lines = self.run_mac(lambda: edit("— two", "— 2"), lambda: None,
                                   until_change=True, max_minutes=25)
        self.assertEqual((code, lines[1:]), (0, ["WARN entry windows#2 was edited",
                                                 "EXIT change (exit 0)"]))
        # once: not again after a restart
        self.assertEqual(self.run_mac(rounds=1)[1][1:], [])
        # edited again while no watcher ran: told at the restart, once
        edit("— 2", "— II")
        self.assertEqual(self.run_mac(rounds=1)[1][1:], ["WARN entry windows#2 was edited"])
        self.assertEqual(self.run_mac(rounds=1)[1][1:], [])
        # the same ID twice in one file: the first stands, nothing is told
        self.post("windows", 2, "a copy", to="@mac")
        self.assertEqual(self.run_mac(rounds=1)[1][1:], [])

    def test_an_id_in_two_files_is_noted_once(self):
        # an entry copied into a file that sorts later, and retitled: the first in path order
        # stands, as in read; the copy is noted once, counts for nothing, is never "edited"
        self.post("windows", 2, "two", to="@mac", file="STEPS.md")
        self.run_mac(rounds=0)
        note = ("note: duplicate entry windows#2 in windows/WORK.md: the one in "
                "windows/STEPS.md stands")
        code, lines = self.run_mac(
            lambda: self.post("windows", 2, "two, retitled", to="@mac", file="WORK.md"),
            lambda: self.post("windows", 3, "three", to="@debian", file="STEPS.md"),
            lambda: self.post("windows", 4, "four", to="@debian", file="WORK.md"),
            rounds=4, until_change=True, max_minutes=25)
        self.assertEqual((code, lines[1:]), (0, [note, "1 other entry (windows)",
                                                 "1 other entry (windows)"]))
        self.assertEqual(self.snapshot()["heads"]["windows#2"][0], "windows/STEPS.md")

    def test_a_copy_in_a_file_that_sorts_first_stands(self):
        # read orders the copy first in path order, so the watcher checks that one: retitled,
        # it was edited, and the file seen first is now the duplicate
        self.post("windows", 2, "two", to="@mac", file="STEPS.md")
        self.run_mac(rounds=0)
        code, lines = self.run_mac(
            lambda: self.post("windows", 2, "two, retitled", to="@mac", file="A.md"),
            lambda: self.post("windows", 3, "three", to="@debian", file="STEPS.md"),
            rounds=3, until_change=True, max_minutes=25)
        self.assertEqual((code, lines[1:]), (0, [
            "WARN entry windows#2 was edited",
            "note: duplicate entry windows#2 in windows/STEPS.md: the one in windows/A.md "
            "stands", "EXIT change (exit 0)"]))
        self.assertEqual(self.snapshot()["heads"]["windows#2"][0], "windows/A.md")
        # as read has it
        _folders, items, _notes = read.read_tree(self.tree)
        # naive, as read's own clock is: headings carry local time with no zone
        ordered, _ = read.order(items, datetime.datetime(2026, 10, 2))  # noqa: DTZ001
        notes = [n for item in ordered for n in item.notes]
        self.assertIn("note: windows#2 again in windows/STEPS.md: the one in windows/A.md is "
                      "ordered", notes)

    def test_a_copy_takes_over_when_the_heads_file_is_gone(self):
        # the file seen first with the ID is deleted: the copy left is checked for edits, and
        # no note names the file that is gone
        self.post("windows", 2, "two", to="@mac", file="A.md")
        self.post("windows", 2, "two", to="@mac", file="STEPS.md")
        self.run_mac(rounds=0)
        self.assertEqual(self.snapshot()["heads"]["windows#2"][0], "windows/A.md")

        def retitle():
            path = os.path.join(self.tree, "windows", "STEPS.md")
            with open(path, "rb") as f:
                text = f.read()
            with open(path, "wb") as f:
                f.write(text.replace(b"\xe2\x80\x94 two", b"\xe2\x80\x94 2"))

        code, lines = self.run_mac(
            lambda: os.remove(os.path.join(self.tree, "windows", "A.md")), retitle,
            rounds=3, until_change=True, max_minutes=25)
        self.assertEqual((code, lines[1:]), (0, ["WARN entry windows#2 was edited",
                                                 "EXIT change (exit 0)"]))
        self.assertEqual(self.snapshot()["heads"]["windows#2"][0], "windows/STEPS.md")

    def test_a_copy_takes_over_when_the_heads_file_drops_the_id(self):
        # the entry moved, retitled, into a file that sorts later while the first file stays:
        # the copy left is checked for edits, and no note names the file that no longer holds it
        self.post("windows", 2, "two", to="@mac", file="A.md")
        self.run_mac(rounds=0)

        def moved():
            with open(os.path.join(self.tree, "windows", "A.md"), "wb") as f:
                f.write(b"# RESULTS\n")
            self.post("windows", 2, "two, moved", to="@mac", file="STEPS.md")

        code, lines = self.run_mac(moved, rounds=2)
        self.assertEqual((code, lines[1:]), (0, ["WARN entry windows#2 was edited"]))
        self.assertEqual(self.snapshot()["heads"]["windows#2"][0], "windows/STEPS.md")

        # its later retitles warn too
        def retitle():
            path = os.path.join(self.tree, "windows", "STEPS.md")
            with open(path, "rb") as f:
                text = f.read()
            with open(path, "wb") as f:
                f.write(text.replace(b"two, moved", b"two, moved again"))

        code, lines = self.run_mac(retitle, rounds=2)
        self.assertEqual((code, lines[1:]), (0, ["WARN entry windows#2 was edited"]))

    def test_a_title_is_escaped(self):
        # written by hand: post refuses such a title, a member's own files don't
        with open(os.path.join(self.tree, "windows", "RESULTS.md"), "ab") as f:
            f.write(b"# RESULTS\n")
        self.run_mac(rounds=0)

        def posted():
            with open(os.path.join(self.tree, "windows", "RESULTS.md"), "ab") as f:
                f.write("\n## 2026-10-01 09:00:00 — windows#2 — hi \x1b[2Jred\rto all: x\n"
                        "to: @mac\n".encode())

        _code, lines = self.run_mac(posted, rounds=2)
        self.assertEqual(lines[1:], [
            "to you: windows#2 — hi \\x1b[2Jred\\x0dto all: x  (windows/RESULTS.md)"])

    @unittest.skipIf(os.name == "nt", "Windows can't hold these names")
    def test_a_file_name_is_escaped(self):
        # a member's file named to forge a contract line, and one holding an escape sequence
        forged = "x\r2026-10-04 16:50:00 EXIT closed"
        self.run_mac(rounds=0)
        lines = []
        watch.watch_dir(self.tree, "mac", 10, out=lines.append, rounds=2,
                        sleep=Rounds(lambda: write_tree(self.tree, {
                            "windows/" + forged: b"x", "windows/\x1b[31mred.log": b"r"})))
        for line in lines:
            self.assertTrue(line.isprintable(), line)
        said = self.said(lines)
        self.assertIn("new windows/x\\x0d2026-10-04 16:50:00 EXIT closed", said)
        self.assertIn("new windows/\\x1b[31mred.log", said)
        # the tree's WARN for a name Windows clients can't hold names it the same way
        self.assertTrue(any(line.startswith("WARN windows/x\\x0d2026") for line in said), said)

    def test_the_start_is_a_baseline(self):
        self.post("windows", 2, "two", to="@mac")
        self.post("debian", 2, "steps", to="@all")
        _code, lines = self.run_mac(lambda: None, fresh=True)
        self.assertEqual(lines, [watching(self.tree, 4, ", fresh start")])
        self.assertEqual(self.snapshot()["seen"], {"debian": {"low": 2, "more": []},
                                                   "windows": {"low": 2, "more": []}})

    def test_files_that_arent_entries_dont_count(self):
        def made():
            write_tree(self.tree, {"windows/p.patch": b"p", "windows/sub/run.log": b"l",
                                   "top.md": b"t", "windows/README": b"r"})

        code, lines = self.run_mac(made, lambda: None, until_change=True, max_minutes=25)
        self.assertEqual(code, 0)
        self.assertEqual(lines[1:], [
            "new top.md", "new windows/README", "new windows/p.patch", "new windows/sub/run.log",
            "WARN top.md at the top isn't a writer's folder: clients leave it out",
            "EXIT change (exit 0)"])
        # the WARN counted, the files didn't: without it, no EXIT
        os.remove(os.path.join(self.tree, "top.md"))
        self.run_mac(rounds=1)
        code, lines = self.run_mac(lambda: write_tree(self.tree, {"windows/q.patch": b"q"}),
                                   lambda: None, until_change=True, max_minutes=25)
        self.assertEqual((code, lines[1:]), (0, ["new windows/q.patch"]))

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "POSIX modes, not root")
    def test_an_unreadable_file_is_read_again(self):
        self.run_mac(rounds=0)
        path = self.post("windows", 2, "two", to="@mac")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o644)

        def readable():
            os.chmod(path, 0o644)

        # the restart's first round comes at once, and can't read it; the next can
        _code, lines = self.run_mac(readable, rounds=2)
        self.assertEqual(lines[1:], ["to you: windows#2 — two  (windows/RESULTS.md)"])

    def test_server_mode_needs_member_md(self):
        os.remove(os.path.join(self.tree, "mac", "MEMBER.md"))
        write_tree(self.tree, {"mac/RESULTS.md": b"r", "solo/MEMBER.md/": None})
        for me in ("mac", "solo"):
            with self.subTest(me=me):
                member = os.path.join(self.tree, me, "MEMBER.md")
                with self.assertRaises(VCharonError) as cm:
                    watch.watch_dir(self.tree, me, 10, out=self.lines.append, sleep=never,
                                    rounds=0)
                self.assertEqual((cm.exception.code, cm.exception.message, cm.exception.hint), (
                    "channel", "%s isn't there: your folder in the channel holds it, once "
                    "vcharon join --local has written it" % member,
                    "ask the user: your folder in mb lost its MEMBER.md"))
        # no own folder at all: join refuses that record, so the fix is the leave, as post's
        with self.assertRaises(VCharonError) as cm:
            watch.watch_dir(self.tree, "nobody", 10, out=self.lines.append, sleep=never,
                            rounds=0)
        self.assertEqual((cm.exception.code, cm.exception.message, cm.exception.hint), (
            "not_found", "your folder %s in the channel is gone"
            % os.path.join(self.tree, "nobody"), watch.gone_fix(self.tree, "nobody")))
        self.assertIn("vcharon leave mb", cm.exception.hint)
        # refused before any line, lock or snapshot
        self.assertEqual(self.lines, [])
        self.assertFalse(os.path.exists(os.path.join(self.vcharon_home, "state")))
        # the command: exit 1, the ERROR and fix lines on stderr
        self.local_record("mac")
        code, out, err = self.cli()
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("ERROR channel: %s isn't there: "
                                       % os.path.join(self.tree, "mac", "MEMBER.md")), err)
        self.assertIn("\n  fix: ask the user: ", err)
        os.remove(membership.record_path("mb", "mac"))
        # a MEMBER.md without a leader, and no record: refused too
        write_tree(self.tree, {"mac/MEMBER.md": b"# MEMBER\n"})
        with self.assertRaises(VCharonError) as cm:
            watch.watch_dir(self.tree, "mac", 10, out=self.lines.append, sleep=never, rounds=0)
        self.assertEqual(cm.exception.message, "%s names no leader, and there's no record of "
                         "mac in mb" % os.path.join(self.tree, "mac", "MEMBER.md"))


class ClosingTest(WatchCase):
    """The leader's CLOSED to @all: right after its line, the leave command for this membership
    (vcharon agent-guide end). Server mode, as the member mac of mb, led by debian."""

    def setUp(self):
        WatchCase.setUp(self)
        self.member("mac", "debian")
        self.member("windows", "debian")
        membership.write_record({"version": 1, "channel": "mb", "name": "mac",
                                 "leader": "debian", "ssh": None, "remote": self.tree,
                                 "machine": util.TEST_MACHINE_ID, "project": "web",
                                 "role": "b", **util.record_format()})

    @staticmethod
    def next_line(flags):
        return client_env.runnable("  next: the leader closed the channel: don't start your "
                                 "watcher again, stop it if it runs (vcharon unwatch mb "
                                 "%s), then run: vcharon leave mb %s" % (flags, flags))

    def watch(self, me, posted, **kw):
        lines = []
        code = watch.watch_dir(self.tree, me, 10, out=lines.append, sleep=Rounds(posted),
                               rounds=1, **kw)
        return code, self.said(lines)[1:]

    def test_the_leaders_closed_to_all(self):
        def posted():
            self.post("debian", 2, "CLOSED", to="@all", when="2026-10-01 09:10")
            self.post("windows", 2, "later", to="@mac", when="2026-10-01 09:11")

        # one change, as before: the next line follows its entry's, in time order, and the
        # watcher ends as for any change (its exit code and EXIT line unchanged)
        self.assertEqual(self.watch("mac", posted, until_change=True, max_minutes=25), (
            watch.EXIT_CHANGE, ["to all: debian#2 — CLOSED  (debian/RESULTS.md)",
                                self.next_line("--project web --role b"),
                                "to you: windows#2 — later  (windows/RESULTS.md)",
                                "EXIT change (exit 0)"]))
        # told once: a restart from the snapshot prints neither again
        self.assertEqual(self.watch("mac", lambda: None), (0, []))
        # with @mac too it prints as to you, and is still the leader's end of the channel
        self.post("debian", 3, "CLOSED", to="@all @mac")
        self.assertEqual(self.watch("mac", lambda: None), (0, [
            "to you: debian#3 — CLOSED  (debian/RESULTS.md)",
            self.next_line("--project web --role b")]))

    def test_the_flags_come_from_the_record(self):
        # windows has no record here: the placeholder gone_fix uses too, never made-up flags
        self.assertEqual(self.watch("windows", lambda: self.post("debian", 2, "CLOSED",
                                                               to="@all"))[1],
                         ["to all: debian#2 — CLOSED  (debian/RESULTS.md)",
                          self.next_line("<the --project and --role that make windows>")])

    def test_no_next_line(self):
        cases = [
            # a member's @all is ignored: only the leader ends the channel
            ("windows", 2, "CLOSED", "@all",
             ["note: @all from windows, not the leader: ignored"]),
            ("windows", 3, "CLOSED", "@all @mac",
             ["to you: windows#3 — CLOSED  (windows/RESULTS.md)"]),
            # the leader's CLOSED to one member, and a member's to mac
            ("debian", 2, "CLOSED", "@mac", ["to you: debian#2 — CLOSED  (debian/RESULTS.md)"]),
            ("windows", 4, "CLOSED", "@mac",
             ["to you: windows#4 — CLOSED  (windows/RESULTS.md)"]),
            # the title whole and exact, but for the spaces around it
            ("debian", 3, "Closed", "@all", ["to all: debian#3 — Closed  (debian/RESULTS.md)"]),
            ("debian", 4, "CLOSED soon", "@all",
             ["to all: debian#4 — CLOSED soon  (debian/RESULTS.md)"]),
            ("debian", 5, "NOT CLOSED", "@all",
             ["to all: debian#5 — NOT CLOSED  (debian/RESULTS.md)"])]
        for folder, n, title, to, want in cases:
            with self.subTest(folder=folder, title=title, to=to):
                # fresh: the round comes after the post, not at once from the saved snapshot
                def posted(folder=folder, n=n, title=title, to=to):
                    self.post(folder, n, title, to=to)

                self.assertEqual(self.watch("mac", posted, fresh=True)[1], want)

    def test_spaces_around_the_title(self):
        def posted():
            # by hand: a heading with spaces around its title
            with open(os.path.join(self.tree, "debian", "RESULTS.md"), "ab") as f:
                f.write("# RESULTS\n\n## 2026-10-01 09:00 — debian#2 —  CLOSED \nto: @all\n"
                        .encode())

        self.assertEqual(self.watch("mac", posted)[1], [
            "to all: debian#2 —  CLOSED   (debian/RESULTS.md)",
            self.next_line("--project web --role b")])

    def test_not_for_the_leader(self):
        # the leader closes instead; its own folder, which holds its CLOSED, is never read
        self.assertEqual(self.watch("debian", lambda: self.post("debian", 2, "CLOSED",
                                                              to="@all"))[1], [])

    def test_a_remote_member(self):
        # its flags from its record (no --server: leave reads it there), in every round of
        # a --no-stream watch as in a streaming one (StreamTest)
        sync_args = self.write_config(self)

        def run(job, sync_args):
            self.post("debian", 2, "CLOSED", to="@all")
            return 0, None, None

        watch.watch_job("mb.windows", sync_args, 30, out=self.lines.append, sleep=never,
                        run=run, rounds=1)
        self.assertEqual(self.said()[1:], ["to all: debian#2 — CLOSED  (debian/RESULTS.md)",
                                           self.next_line("--project p")])


class ClosedTest(WatchCase):
    """A closed channel says so in the watcher: the fix line after the ERROR
    line."""

    # the fix as the watcher prints it: the leave command as this box runs vcharon
    GONE = client_env.runnable("the channel is closed, or your folder in it is gone: in a work "
                             "channel with no CLOSED, ask your user first (vcharon agent-guide "
                             "end); then run: vcharon leave mb --project web --role b")

    def record(self):
        membership.write_record({"version": 1, "channel": "mb", "name": "debian",
                                 "leader": "debian", "ssh": None, "remote": self.tree,
                                 "machine": util.TEST_MACHINE_ID, "project": "web",
                                 "role": "b", **util.record_format()})

    def test_is_gone(self):
        # by the hint's start, after runnable() and run_vcharon's log part
        self.assertTrue(membership.CHANNEL_GONE_HINT.startswith(membership.CHANNEL_GONE_PREFIX))
        self.assertTrue(watch.is_gone(self.GONE))
        self.assertTrue(watch.is_gone(self.GONE + "\n/x/mb.windows.log"))
        self.assertTrue(watch.is_gone(membership.CHANNEL_GONE_HINT % ("mb", "--project p")))
        for fix in (None, "", "the channel is closed: leave it", "vcharon channel leave mb",
                    "x " + self.GONE):
            with self.subTest(fix=fix):
                self.assertFalse(watch.is_gone(fix))

    def test_dir_a_removed_channel_folder(self):
        write_tree(self.tree, {"mac/x": b"x"})
        why = []

        def closed():
            # close's rename: every member's next round sees the folder gone. Into a new
            # name in a fresh folder: on Windows os.rename can't replace a folder
            os.rename(self.tree, os.path.join(
                tempfile.mkdtemp(prefix=".vcharon-closed-mb-", dir=self.tmp), "mb"))
            # the OS's own message, from a real error on the same path: it's localized
            # (Chinese Windows says 系统找不到指定的路径。)
            try:
                os.scandir(self.tree).close()
            except OSError as e:
                why.append(e.strerror)

        # a member with no record: its fix has a placeholder for the flags
        nameless = client_env.runnable("the channel is closed, or your folder in it is gone: "
                                     "in a work channel with no CLOSED, ask your user first "
                                     "(vcharon agent-guide end); then run: vcharon leave mb <the "
                                     "--project and --role that make debian>")
        for record, until_change in ((False, False), (True, True), (True, False)):
            with self.subTest(record=record, until_change=until_change):
                if record:
                    self.record()
                if not os.path.isdir(self.tree):
                    write_tree(self.tree, {"mac/x": b"x", "debian/MEMBER.md":
                                           member_md("debian", "debian")})
                del self.lines[:]
                code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append,
                                       sleep=Rounds(closed), until_change=until_change,
                                       max_minutes=25, fresh=True)
                self.assertTrue(why[-1])
                error = "ERROR can't read %s: %s" % (self.tree, why[-1])
                fix = self.GONE if record else nameless
                # the fix right after the ERROR line, then EXIT closed, in both modes
                self.assertEqual((code, self.said()), (
                    watch.EXIT_CLOSED, [watching(self.tree, 1, ", fresh start"), error,
                                        "  fix: " + fix, "EXIT closed (exit 13)"]))
                with open(self.state(), encoding="utf-8") as f:
                    doc = json.load(f)
                self.assertEqual((doc["error"], doc["fix"]), (error, fix))
        # a restart while it's gone: the same three lines, before any lock or snapshot
        del self.lines[:]
        os.remove(self.state())
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=never,
                               rounds=0)
        self.assertEqual((code, self.said()), (watch.EXIT_CLOSED, [
            error, "  fix: " + self.GONE, "EXIT closed (exit 13)"]))
        self.assertFalse(os.path.exists(self.state()))

    def test_dir_missing_at_the_start_through_the_command(self):
        self.record()
        shutil.rmtree(self.tree)
        for argv in ([], ["--until-change"]):
            with self.subTest(argv=argv):
                code, out, err = self.cli("--role", "b", *argv, project="web")
                lines = self.said(out.splitlines())
                self.assertEqual((code, err), (13, ""))
                self.assertEqual(lines[1:], ["  fix: " + self.GONE, "EXIT closed (exit 13)"])
                self.assertTrue(lines[0].startswith("ERROR can't read %s: " % self.tree), lines)
        # a channel folder that's there without <me>/: refused, exit 1, with the leave fix
        write_tree(self.tree, {"mac/x": b"x"})
        code, out, err = self.cli("--role", "b", project="web")
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines(), [
            "ERROR not_found: your folder %s in the channel is gone"
            % os.path.join(self.tree, "debian"), "  fix: " + self.GONE])
        # <me>/ there without its MEMBER.md: still refused, exit 1
        write_tree(self.tree, {"debian/x": b"x"})
        code, out, err = self.cli("--role", "b", project="web")
        self.assertEqual(code, 1)
        self.assertIn("isn't there", err)

    def job_watch(self, results, rounds, until_change, fresh=False):
        """watch_job on a fake sync: (exit code, the lines without their time but the
        watching line)."""
        def run(job, sync_args):
            return results.pop(0)

        lines = []
        code = watch.watch_job("mb.windows", self.sync_args, 30, out=lines.append,
                               sleep=Rounds(*[lambda: None] * (rounds - 1)), run=run,
                               until_change=until_change, max_minutes=25, rounds=rounds,
                               fresh=fresh)
        return code, self.said(lines)[1:]

    def test_job_the_gone_fix_ends_it(self):
        self.sync_args = self.write_config(self)
        os.makedirs(self.tree, exist_ok=True)
        error = "ERROR mb.windows.up: not_found: the root x doesn't exist"
        fix = self.GONE + "\nl"
        for until_change in (True, False):
            with self.subTest(until_change=until_change):
                # a good round first; the gone round ends it, with rounds to spare
                results = [(0, None, None), (1, error, fix), (0, None, None)]
                self.assertEqual(self.job_watch(results, 3, until_change, fresh=True), (
                    watch.EXIT_CLOSED,
                    [error, "  fix: " + self.GONE, "  log: l", "EXIT closed (exit 13)"]))
                # a restart from the saved snapshot: shown again, and EXIT closed again,
                # though the saved error doesn't count again
                results = [(1, error, fix), (0, None, None)]
                self.assertEqual(self.job_watch(results, 2, until_change), (
                    watch.EXIT_CLOSED,
                    [error, "  fix: " + self.GONE, "  log: l", "EXIT closed (exit 13)"]))

    def test_job_another_fix_goes_on(self):
        self.sync_args = self.write_config(self)
        os.makedirs(self.tree, exist_ok=True)
        error = "ERROR mb.windows.up: not_found: the root x doesn't exist"
        for fix in ("restore the folder", None):
            with self.subTest(fix=fix):
                results = [(1, error, fix), (1, error, fix)]
                code, lines = self.job_watch(results, 2, False, fresh=True)
                self.assertEqual(code, 0)
                self.assertFalse(any(l.startswith("EXIT closed") for l in lines), lines)
                self.assertEqual(lines[0], error)

    def test_job_the_fix_shown_with_its_error(self):
        sync_args = self.write_config(self)
        os.makedirs(self.tree, exist_ok=True)
        error = "ERROR mb.windows.up: not_found: the root x doesn't exist"
        fix = "the channel is closed: vcharon leave mb --project web"
        results = [(1, error, {}, fix), (1, error, {}, fix), (1, error, {}, "another text")]

        def run(job, sync_args):
            code, line, _spec, why = results.pop(0)
            return code, line, why

        def watch_it(rounds, until_change=True):
            lines = []
            code = watch.watch_job("mb.windows", sync_args, 30, out=lines.append,
                                   sleep=Rounds(*[lambda: None] * (rounds - 1)), run=run,
                                   until_change=until_change, max_minutes=25, rounds=rounds)
            return code, self.said(lines)[1:]

        # once with its ERROR, which alone counts
        self.assertEqual(watch_it(1), (0, [error, "  fix: " + fix, "EXIT change (exit 0)"]))
        path = self.state(me="windows", job="mb.windows")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual((doc["error"], doc["fix"], doc["counted"]),
                         (error, fix, [watch.error_key(error)]))
        # a restart: both again, not a change; a new fix text with the same ERROR line is
        # neither shown nor counted
        self.assertEqual(watch_it(2), (0, [error, "  fix: " + fix]))
        # a good round: "ok again", and no fix kept
        results[:] = [(0, None, {}, None)]
        self.assertEqual(watch_it(1, until_change=False), (0, ["ok again"]))
        with open(path, encoding="utf-8") as f:
            self.assertNotIn("fix", json.load(f))

class CommandTest(WatchCase):
    """vcharon watch C: its options, the membership it watches, its exit codes."""

    def setUp(self):
        WatchCase.setUp(self)
        # debian, a local member of the project q; windows, a remote one of p
        self.local_record()
        self.client = self.write_config(self)
        self.member()

    def test_usage_errors(self):
        for project, argv in (
                ("q", ["--dir", "x"]), ("q", ["--job", "y"]), ("q", ["--me", "d"]),
                ("q", ["--config", "c"]), ("q", ["--every", "0"]), ("q", ["--every", "²"]),
                ("q", ["--max-minutes", "0"]), ("q", ["--max-minutes", "1441"]),
                ("q", ["--until-change", "--max-errors", "0"]),
                ("q", ["--until-change", "--max-errors", "1001"]),
                ("q", ["--max-errors", "3"]),
                # a streaming watch's --every is vcharon sync --repeat's, 1 to 300
                ("p", ["--every", "301"]), ("p", ["--every", "0"]),
                # a local member has no sync to stream
                ("q", ["--no-stream"])):
            with self.subTest(project=project, argv=argv):
                # never a watch loop: an argument that got through fails here, not by hanging
                ran = AssertionError("the watch started")
                with mock.patch.object(watch, "watch_dir", side_effect=ran), \
                        mock.patch.object(watch, "watch_job", side_effect=ran):
                    code, out, err = self.cli(*argv, project=project)
                self.assertEqual((code, out), (3, ""))
                self.assertTrue(err.startswith("ERROR config: "), err)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            self.assertEqual(cli.main(["watch"]), 3)

    # the last line a stopped watcher prints, after its time
    INTERRUPTED = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d EXIT interrupted \(exit %d\)"

    def test_ctrl_c_ends_with_exit_interrupted(self):
        for target, project in (("watch_dir", "q"), ("watch_job", "p")):
            with self.subTest(target=target), \
                    mock.patch.object(watch, target, side_effect=KeyboardInterrupt):
                code, out, err = self.cli(project=project)
                self.assertEqual((code, err), (130, "vcharon: interrupted\n"))
                self.assertRegex(out.splitlines()[-1], self.INTERRUPTED % 130)

    @unittest.skipIf(os.name == "nt", "Windows has no SIGTERM to catch")
    def test_sigterm_ends_with_exit_interrupted(self):
        # the test's own handler: a SIGTERM the watch doesn't catch fails the test, not the
        # whole run, and the watch must put it back when it ends
        def uncaught(signum, frame):
            raise AssertionError("SIGTERM reached the test's handler")

        before = signal.signal(signal.SIGTERM, uncaught)
        self.addCleanup(signal.signal, signal.SIGTERM, before)
        stops = []

        def terminated(*args, **kw):
            try:
                os.kill(os.getpid(), signal.SIGTERM)
                # the handler runs at the next bytecode; never reached
                time.sleep(5)
            except KeyboardInterrupt:
                # a second SIGTERM, while the watch stops its child, changes nothing
                os.kill(os.getpid(), signal.SIGTERM)
                stops.append(signal.getsignal(signal.SIGTERM))
                raise

        for target, project in (("watch_dir", "q"), ("watch_job", "p")):
            with self.subTest(target=target), mock.patch.object(watch, target, terminated):
                code, out, err = self.cli(project=project)
                self.assertEqual((code, err), (143, "vcharon: interrupted\n"))
                self.assertRegex(out.splitlines()[-1], self.INTERRUPTED % 143)
                # SIG_IGN stays to the exit: a second SIGTERM can't cut the EXIT line short.
                # The next run's must reach the test's handler again
                self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
                signal.signal(signal.SIGTERM, uncaught)
        self.assertEqual(stops, [signal.SIG_IGN] * 2)
        # a run that got no SIGTERM puts the handler before it back
        with mock.patch.object(watch, "watch_dir", side_effect=KeyboardInterrupt):
            self.assertEqual(self.cli()[0], 130)
        self.assertIs(signal.getsignal(signal.SIGTERM), uncaught)
        # the run ended: a later command's Ctrl-C is 130 again
        with mock.patch.object(watch, "watch_dir", side_effect=KeyboardInterrupt):
            self.assertEqual(self.cli()[0], 130)

    def test_no_second_exit_line(self):
        # a Ctrl-C while the watch stops its child after its own EXIT line: that line stays
        # the last one, with the code of the interrupt
        def ended_then_interrupted(*args, out, **kw):
            out("2026-10-08 12:00:00 EXIT change (exit 0)")
            raise KeyboardInterrupt

        with mock.patch.object(watch, "watch_job", ended_then_interrupted):
            code, out, err = self.cli(project="p")
        self.assertEqual((code, err), (130, "vcharon: interrupted\n"))
        self.assertEqual(out.splitlines()[-1], "2026-10-08 12:00:00 EXIT change (exit 0)")

    def test_modes_and_ctrl_c(self):
        calls = []

        def interrupted(*args, **kw):
            # each gets the watchdog's check for its rounds (UpdatedTest), and the orphan
            # check, false outside a binary
            self.assertIsInstance(kw.pop("updated").__self__, install.Watchdog)
            self.assertFalse(kw.pop("orphaned")())
            # the run's printer, which notes an EXIT line (test_no_second_exit_line)
            self.assertTrue(callable(kw.pop("out")))
            self.assertIsNone(kw.pop("note"))
            self.assertTrue(callable(kw.pop("on_start")))
            if "record" in kw:
                self.assertEqual(kw.pop("record")["name"], "debian")
                self.assertEqual(kw.pop("flags"), "--project q")
            calls.append((args, kw))
            raise KeyboardInterrupt

        with mock.patch.object(watch, "watch_dir", interrupted):
            code, _out, err = self.cli()
            self.assertEqual((code, err), (130, "vcharon: interrupted\n"))
            self.assertEqual(self.cli("--until-change")[0], 130)
        with mock.patch.object(watch, "watch_job", interrupted):
            for argv in (["--every", "5"], ["--until-change", "--fresh"],
                         ["--until-change", "--max-minutes", "5", "--max-errors", "3"],
                         ["--max-minutes", "29"], ["--no-stream"],
                         ["--no-stream", "--every", "3600"], ["--every", "300"]):
                with self.subTest(argv=argv):
                    self.assertEqual(self.cli(*argv, project="p")[0], 130)
        # the local member's channel folder, from its record; the remote member's section,
        # and the sync's arguments that find it again
        plain = {"fresh": False, "until_change": False, "max_minutes": None, "max_errors": 10,
                 "once": False}
        # a remote member streams by default, every 2 s; --no-stream syncs every 30 s
        streams = dict(plain, stream=True)
        self.assertEqual(calls, [
            # a local member's watch holds another folder over the channel's limits
            ((self.tree, "debian", 2), dict(plain, folder_limits=(50 * 1000 * 1000, 1000))),
            ((self.tree, "debian", 2), dict(plain, until_change=True, max_minutes=25,
                                             folder_limits=(50 * 1000 * 1000, 1000))),
            (("mb.windows", SYNC, 5), streams),
            (("mb.windows", SYNC, 2), dict(streams, fresh=True, until_change=True,
                                           max_minutes=25)),
            (("mb.windows", SYNC, 2), dict(streams, until_change=True, max_minutes=5,
                                           max_errors=3)),
            (("mb.windows", SYNC, 2), dict(streams, max_minutes=29)),
            (("mb.windows", SYNC, 30), dict(plain, stream=False)),
            (("mb.windows", SYNC, 3600), dict(plain, stream=False)),
            (("mb.windows", SYNC, 300), streams)])

    def test_once(self):
        # --once and --until-change are mutually exclusive in argparse
        for project, flag in (("q", ["--until-change"]), ("p", ["--until-change", "--fresh"])):
            with self.subTest(flag=flag):
                ran = AssertionError("the watch started")
                with mock.patch.object(watch, "watch_dir", side_effect=ran), \
                        mock.patch.object(watch, "watch_job", side_effect=ran):
                    code, out, err = self.cli("--once", *flag, project=project)
                self.assertEqual((code, out), (3, ""))
                self.assertIn("not allowed with argument --once", err)
        for project, flag in (("q", ["--max-minutes", "1"]), ("q", ["--max-errors", "3"]),
                              ("q", ["--every", "5"]), ("p", ["--fresh"])):
            with self.subTest(flag=flag):
                ran = AssertionError("the watch started")
                with mock.patch.object(watch, "watch_dir", side_effect=ran), \
                        mock.patch.object(watch, "watch_job", side_effect=ran):
                    code, out, err = self.cli("--once", *flag, project=project)
                self.assertEqual((code, out), (3, ""))
                self.assertEqual(err.splitlines(), ["ERROR config: --once doesn't go with %s"
                                                    % flag[0], "  fix: leave out %s" % flag[0]])
        # a local member keeps its --no-stream refusal; a remote one never streams a check,
        # with or without --no-stream, at --no-stream's pace
        self.assertEqual(self.cli("--once", "--no-stream")[0], 3)
        calls = []
        with mock.patch.object(watch, "watch_dir", lambda *a, **kw: calls.append((a, kw)) or 16):
            self.assertEqual(self.cli("--once")[0], 16)
        with mock.patch.object(watch, "watch_job", lambda *a, **kw: calls.append((a, kw)) or 16):
            self.assertEqual(self.cli("--once", project="p")[0], 16)
            self.assertEqual(self.cli("--once", "--no-stream", project="p")[0], 16)
        self.assertEqual([(a, kw["once"], kw.get("stream")) for a, kw in calls], [
            ((self.tree, "debian", 2), True, None),
            (("mb.windows", SYNC, 30), True, False),
            (("mb.windows", SYNC, 30), True, False)])
        # the real check with no snapshot: the fix runs as printed
        code, out, err = self.cli("--once")
        self.assertEqual((code, out), (3, ""))
        self.assertEqual(err.splitlines(), [
            "ERROR config: --once needs your watcher's saved snapshot: there is none for debian "
            "on this machine (a join or create by an older vcharon or one stopped early, or a "
            "snapshot that couldn't be saved or was removed)",
            "  fix: " + client_env.runnable("run vcharon read mb --to-me --project q (what came to "
                                          "you may not all have been printed), then vcharon "
                                          "watch mb --until-change --max-minutes 1 --project q "
                                          "(the one-minute check)")])

    def test_a_role_is_part_of_the_sync_args(self):
        membership.write_record({"version": 1, "channel": "mb", "name": "windows-b",
                                  "leader": "debian", "ssh": "devbox", "remote": "r",
                                  "machine": util.TEST_MACHINE_ID, "project": "p",
                                  "role": "b", **util.record_format()})
        write_tree(self.vcharon_home, {"channels.d/mb.windows-b.ini": MAILBOX.format(
            local=os.path.join(self.tmp, "b")).replace("windows", "windows-b").encode()})
        calls = []
        with mock.patch.object(watch, "watch_job", lambda *a, **kw: calls.append(a) or 0):
            self.assertEqual(self.cli("--role", "b", project="p")[0], 0)
        self.assertEqual(calls, [("mb.windows-b", ["mb", "--project", "p", "--role", "b"], 2)])

    def test_exit_codes(self):
        for code in (0, 10, 11, 12, 13, 14, 15, 16, 17):
            with self.subTest(code=code), \
                    mock.patch.object(watch, "watch_dir", return_value=code):
                self.assertEqual(self.cli()[0], code)

    def test_not_a_member(self):
        code, out, err = self.cli(project="nope")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err.splitlines()[0], "ERROR channel: you aren't in mb as --project nope "
                                              "(no join record on this box)")

    def test_utf8_whatever_the_console(self):
        # a console whose code page can't hold ñ (PYTHONIOENCODING stands in for Windows' 936)
        code = ("import sys\n"
                "from vcharon import cli\n"
                "from vcharon.mailbox import watch as w\n"
                "w.watch_dir = lambda *a, **k: w.say('new mañana.md')\n"
                "sys.exit(cli.main(['watch', 'mb', '--project', 'q']))\n")
        env = dict(os.environ, PYTHONIOENCODING="gbk")
        ran = subprocess.run([sys.executable, "-c", code], env=env,
                             capture_output=True, timeout=60, check=False)
        want = "new mañana.md\n".encode().replace(b"\n", os.linesep.encode())
        self.assertEqual((ran.returncode, ran.stdout), (0, want), ran.stderr)


class OnceTest(WatchCase):
    """vcharon watch C --once: one round at once from the saved snapshot, then an ending of its
    own (DESIGN, "The watcher in a channel")."""

    def setUp(self):
        WatchCase.setUp(self)
        self.member("mac")

    def baseline(self):
        """A watcher's first start: what --once needs, its saved snapshot."""
        self.assertEqual(watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never,
                                         rounds=0), 0)
        self.assertTrue(os.path.exists(self.state()))

    def once(self, **kw):
        """(exit code, lines without their time) of one local --once check."""
        lines = []
        code = watch.watch_dir(self.tree, "debian", 10, out=lines.append, sleep=never,
                               once=True, **kw)
        return code, self.said(lines)

    def test_nothing_new_then_a_change(self):
        # the code is in Stable: 10's rule, "start it again at once", would make a check a loop
        self.assertEqual(watch.EXIT_NOTHING, 16)
        self.baseline()
        since = "since %s" % self.saved_at(self.state())
        self.assertEqual(self.once(), (watch.EXIT_NOTHING, [
            watching(self.tree, 1, ", " + since), "EXIT nothing new (exit 16)"]))
        self.post("mac", 2, "go")
        code, lines = self.once()
        self.assertEqual((code, lines[1:]), (watch.EXIT_CHANGE, [
            "to you: mac#2 — go  (mac/RESULTS.md)", "EXIT change (exit 0)"]))
        # told once: the next check prints it no more
        self.assertEqual(self.once()[0], watch.EXIT_NOTHING)

    def test_no_snapshot_is_refused(self):
        # a first start is a baseline: what came since the join would be lost for good, so
        # the fix reads it first
        self.local_record(project="web")
        self.post("mac", 2, "go")
        with self.assertRaises(VCharonError) as cm:
            self.once()
        e = cm.exception
        self.assertEqual((e.code, e.message, e.hint), (
            "config", "--once needs your watcher's saved snapshot: there is none for debian on "
            "this machine (a join or create by an older vcharon or one stopped early, or a "
            "snapshot that couldn't be saved or was removed)",
            "run vcharon read mb --to-me --project web "
            "(what came to you may not all have been printed), then vcharon watch mb "
            "--until-change --max-minutes 1 --project web (the one-minute check)"))
        self.assertFalse(os.path.exists(self.state()))
        self.assertFalse(os.path.exists(self.state() + ".lock"))

    def test_an_unusable_snapshot_is_refused(self):
        # a start would save a baseline over it: what came since the last look would be lost
        self.baseline()
        self.local_record(project="web")
        self.post("mac", 2, "go")
        # before the lock: refused even while a watcher holds it
        lk = snapshot.take_lock(self.state())
        self.addCleanup(lk.release)
        for text, why in (("{", "it isn't JSON"), ("[]", "it has another shape")):
            with open(self.state(), "w", encoding="utf-8") as f:
                f.write(text)
            with self.assertRaises(VCharonError) as cm:
                self.once()
            e = cm.exception
            self.assertEqual((e.code, e.message, e.hint), (
                "config", "--once can't use your watcher's saved snapshot %s: %s"
                % (self.state(), why), "run vcharon read mb --to-me --project web (what came "
                "to you may not all have been printed), then vcharon watch mb --until-change "
                "--max-minutes 1 --project web (the one-minute check)"))
            # left as it was
            with open(self.state(), encoding="utf-8") as f:
                self.assertEqual(f.read(), text)

    def test_a_snapshot_spoilt_before_the_lock(self):
        # between the first check and the lock: checked again under it, so it is refused
        # before the start saves a baseline over it
        self.baseline()
        self.local_record(project="web")
        taken = watch._locked

        def spoil(w, state, *fix):
            with open(state, "w", encoding="utf-8") as f:
                f.write("{")
            return taken(w, state, *fix)

        with mock.patch.object(watch, "_locked", spoil), \
                self.assertRaises(VCharonError) as cm:
            self.once()
        self.assertEqual(cm.exception.message, "--once can't use your watcher's saved snapshot "
                         "%s: it isn't JSON" % self.state())
        self.assertTrue(cm.exception.hint.startswith("run vcharon read mb --to-me"))
        with open(self.state(), encoding="utf-8") as f:
            self.assertEqual(f.read(), "{")
        # and the lock was let go
        snapshot.take_lock(self.state()).release()

    def test_a_snapshot_spoilt_after_the_check(self):
        # the start can't use it though both checks could: its baseline can't tell what came
        # before, so the read fix comes before EXIT error
        self.baseline()
        self.local_record(project="web")
        with open(self.state(), "w", encoding="utf-8") as f:
            f.write("{")
        with mock.patch.object(snapshot, "need_snapshot", lambda *a: None):
            code, lines = self.once()
        self.assertEqual(code, watch.EXIT_ERROR)
        self.assertTrue(lines[0].startswith("note: ignoring the saved snapshot "), lines)
        self.assertEqual(lines[-2:], ["  fix: " + client_env.runnable(
            "run vcharon read mb --to-me --project web (what came to you may not all have been "
            "printed), then vcharon watch mb --until-change --max-minutes 1 --project web (the "
            "one-minute check)"), "EXIT error (exit 11)"])

    def test_another_watcher(self):
        show_pid(self)
        self.baseline()
        lk = snapshot.take_lock(self.state())
        self.addCleanup(lk.release)
        self.assertEqual(self.once(),
                         (watch.EXIT_LOCKED, locked(self.state(), HELD_HERE)))

    def test_another_watcher_in_its_own_pid_namespace(self):
        # its PID would name another process here: it writes none, and the line ends as an
        # older vcharon's
        show_pid(self, False)
        self.baseline()
        lk = snapshot.take_lock(self.state())
        self.addCleanup(lk.release)
        self.assertEqual(self.once(), (watch.EXIT_LOCKED, locked(self.state())))

    def test_closed(self):
        self.baseline()
        shutil.rmtree(self.tree)
        code, lines = self.once()
        self.assertEqual((code, lines[-1]), (watch.EXIT_CLOSED, "EXIT closed (exit 13)"))

    def test_a_failed_save(self):
        self.baseline()
        self.post("mac", 2, "go")
        with mock.patch.object(snapshot, "save_snapshot", side_effect=OSError(28, "No space")):
            code, lines = self.once()
        self.assertEqual(code, watch.EXIT_ERROR)
        self.assertEqual(lines[-3:], ["to you: mac#2 — go  (mac/RESULTS.md)",
                                      "ERROR can't save the snapshot %s: No space"
                                      % self.state(), "EXIT error (exit 11)"])

    def test_updated_first(self):
        self.baseline()
        self.post("mac", 2, "go")
        code, lines = self.once(updated=lambda: True)
        self.assertEqual((code, lines[1:]), (watch.EXIT_UPDATED, ["EXIT updated (exit 14)"]))
        # nothing read: the next check tells it
        self.assertEqual(self.once()[0], watch.EXIT_CHANGE)

    def test_orphaned_first(self):
        self.baseline()
        self.post("mac", 2, "go")
        code, lines = self.once(orphaned=lambda: True)
        self.assertEqual((code, lines[1:]), (watch.EXIT_ORPHANED, ["EXIT orphaned (exit 15)"]))
        # nothing read: the next check tells it
        code, lines = self.once()
        self.assertEqual((code, lines[1:]), (watch.EXIT_CHANGE, [
            "to you: mac#2 — go  (mac/RESULTS.md)", "EXIT change (exit 0)"]))


class OutputInChannelTest(WatchCase):
    """A watcher whose stdout or stderr is a file in the channel tree is refused before it
    writes anything: that file would go to every member (DESIGN, "The watcher in a
    channel")."""

    def setUp(self):
        WatchCase.setUp(self)
        # debian, a local member of the project q; windows, a remote one of p; both trees are
        # self.tree
        self.local_record()
        self.write_config(self)
        self.member()
        write_tree(self.tree, {"windows/MEMBER.md": member_md("windows", "debian")})

    def files(self):
        """Every file under the tree, and the state dir's, with its bytes."""
        out = {}
        for root in (self.tree, self.vcharon_home):
            for top, _dirs, names in os.walk(root):
                for name in names:
                    with open(os.path.join(top, name), "rb") as f:
                        out[os.path.join(top, name)] = f.read()
        return out

    def open_file(self, *parts):
        return self.enterContext(open(os.path.join(*parts), "w", encoding="utf-8"))

    def run_watch(self, stdout=None, stderr=None, project="q"):
        """(exit code, stdout's text if a StringIO, stderr's likewise, whether a watch
        started)."""
        out = io.StringIO() if stdout is None else stdout
        err = io.StringIO() if stderr is None else stderr
        started = []
        with mock.patch.object(watch, "watch_dir", lambda *a, **kw: started.append(a) or 0), \
                mock.patch.object(watch, "watch_job", lambda *a, **kw: started.append(a) or 0), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(["watch", "mb", "--project", project])
        text = [s.getvalue() if isinstance(s, io.StringIO) else None for s in (out, err)]
        return code, text[0], text[1], bool(started)

    def refused(self, rel, named=None):
        """The refusal's lines; named: the fix's name of the file, rel in backticks unless
        given."""
        return ("ERROR config: the watcher's output goes to %s, a file in the channel: every "
                "member gets that file\n  fix: send the watcher's output to a file outside the "
                "channel; if your redirect created %s, delete it\n"
                % (rel, "`%s`" % rel if named is None else named))

    def test_stdout_in_the_own_folder(self):
        f = self.open_file(self.tree, "debian", "vcharon-watch.log")
        before = self.files()
        code, _out, err, started = self.run_watch(stdout=f)
        self.assertEqual((code, err, started),
                         (3, self.refused("debian/vcharon-watch.log"), False))
        self.assertNotIn(self.tmp, err)
        # no MEMBER.md refresh, no snapshot, no lock, nothing in the file
        self.assertEqual(self.files(), before)

    def test_stderr_in_the_own_folder(self):
        f = self.open_file(self.tree, "debian", "vcharon-watch.log")
        before = self.files()
        code, out, _err, started = self.run_watch(stderr=f)
        self.assertEqual((code, out, started), (3, "", False))
        f.flush()
        # the refusal goes where stderr goes, the file itself: no path of this machine in it
        path = os.path.join(self.tree, "debian", "vcharon-watch.log")
        # written in text mode: os.linesep line ends
        before[path] = self.refused("debian/vcharon-watch.log").encode("utf-8").replace(
            b"\n", os.linesep.encode())
        self.assertEqual(self.files(), before)

    def test_a_file_in_another_members_folder(self):
        f = self.open_file(self.tree, "windows", "out.log")
        code, _out, err, started = self.run_watch(stdout=f)
        self.assertEqual((code, err, started), (3, self.refused("windows/out.log"), False))

    def test_a_remote_members_copy(self):
        f = self.open_file(self.tree, "windows", "vcharon-watch.log")
        code, _out, err, started = self.run_watch(stdout=f, project="p")
        self.assertEqual((code, err, started),
                         (3, self.refused("windows/vcharon-watch.log"), False))

    def test_appended_to_an_entry_file(self):
        # >> RESULTS.md: the file was there before the redirect, so the fix doesn't say to
        # delete it outright
        path = self.post("debian", 2, "results")
        with open(path, "rb") as f:
            text = f.read()
        f = self.enterContext(open(path, "a", encoding="utf-8"))
        code, _out, err, started = self.run_watch(stdout=f)
        self.assertEqual((code, err, started), (3, self.refused("debian/RESULTS.md"), False))
        self.assertIn("if your redirect created", err)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), text)

    @unittest.skipIf(os.name == "nt", "Windows can't hold the name")
    def test_a_control_character_in_the_name_is_escaped(self):
        f = self.open_file(self.tree, "debian", "a\x1bb.log")
        code, _out, err, _started = self.run_watch(stdout=f)
        self.assertEqual((code, err), (3, self.refused("debian/a\\x1bb.log")))
        self.assertNotIn("\x1b", err)

    def test_a_command_in_the_name_isnt_respelled(self):
        f = self.open_file(self.tree, "debian", "x vcharon post y.log")
        with mock.patch.object(client_env, "self_command", return_value="/opt/vc/bin/vcharon"):
            code, _out, err, _started = self.run_watch(stdout=f)
        self.assertEqual((code, err), (3, self.refused("debian/x vcharon post y.log",
                                                       named="that file")))

    def test_the_same_inode_on_another_device(self):
        f = self.open_file(self.tree, "debian", "vcharon-watch.log")
        real = os.fstat
        mine = real(f.fileno())

        def fstat(fd):
            st = real(fd)
            if (st.st_dev, st.st_ino) != (mine.st_dev, mine.st_ino):
                return st
            fields = list(st)
            fields[stat.ST_DEV] = st.st_dev + 1
            return os.stat_result(fields)

        with mock.patch.object(os, "fstat", fstat):
            self.assertEqual(self.run_watch(stdout=f)[0::3], (0, True))

    def test_a_file_outside_the_channel(self):
        f = self.open_file(self.tmp, "vcharon-watch.log")
        for project in ("q", "p"):
            with self.subTest(project=project):
                self.assertEqual(self.run_watch(stdout=f, stderr=f, project=project)[0::3],
                                 (0, True))

    def test_a_pipe(self):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        f = self.enterContext(open(w, "w", encoding="utf-8"))
        self.assertEqual(self.run_watch(stdout=f, stderr=f)[0::3], (0, True))


class StaleSkillTest(WatchCase):
    """A watcher's start notes a skill copy vcharon wrote that isn't this version's, once, as
    a status line that wakes nobody (DESIGN, "The watcher in a channel")."""

    def setUp(self):
        WatchCase.setUp(self)
        util.skill_home(self)
        # debian, a local member of the project q; windows, a remote one of p
        self.local_record()
        self.write_config(self)
        self.member()
        write_tree(self.tree, {"windows/MEMBER.md": member_md("windows", "debian")})
        util.write_skill("claude", util.OLD_SKILL)
        util.write_skill("codex", util.OLD_SKILL)
        util.write_skill("agy", util.OLD_SKILL)
        self.note = ("note: your vcharon skills at %s, %s and %s are from another version: %s"
                     % (platform.tilde(skill.path("claude")), platform.tilde(skill.path("codex")),
                        platform.tilde(skill.path("agy")),
                        client_env.runnable("vcharon skill install --claude --codex --agy")))

    def watch(self, *argv, step=lambda: None):
        """vcharon watch mb --project q --until-change --max-minutes 1 --every 60 ARGV, one
        round on a fake clock, step run in its sleep: (exit code, the lines without their time,
        stderr)."""
        real = watch.watch_dir
        clock = Clock()

        def one_round(*a, **kw):
            return real(*a, sleep=Rounds(step, clock=clock), clock=clock, timer=clock,
                        rounds=1, **kw)

        with mock.patch.object(watch, "watch_dir", one_round):
            code, out, err = self.cli("--until-change", "--max-minutes", "1", "--every", "60",
                                      *argv)
        return code, self.said(out.splitlines()), err

    def test_once_at_the_start_and_it_wakes_nobody(self):
        code, lines, err = self.watch()
        self.assertEqual((code, err), (watch.EXIT_QUIET, ""))
        self.assertEqual(lines, [self.note, watching(self.tree, 1), "EXIT quiet 1 min (exit 10)"])
        # an entry in that round wakes it, and the note is still printed once
        os.remove(self.state())
        code, lines, err = self.watch(step=lambda: self.post("windows", 2, "go"))
        self.assertEqual((code, err), (watch.EXIT_CHANGE, ""))
        self.assertEqual([l for l in lines if "skill" in l], [self.note])
        self.assertEqual(lines[-1], "EXIT change (exit 0)")

    def watch_remote(self, *argv):
        real = watch.watch_job
        clock = Clock()
        started = []

        def zero_rounds(*a, **kw):
            started.append(a)
            return real(*a, run=lambda *_: (0, None, None), sleep=lambda _: None, clock=clock,
                        timer=clock, rounds=0, **kw)

        with mock.patch.object(watch, "watch_job", zero_rounds):
            code, out, err = self.cli(*argv, project="p")
        return code, self.said(out.splitlines()), err, len(started)

    def test_a_remote_member(self):
        code, lines, err, count = self.watch_remote("--until-change")
        self.assertEqual((code, err, count), (0, "", 1))
        self.assertEqual(lines[0], self.note)

    def test_not_in_a_check(self):
        # a --once check runs between every two steps: join and every watcher start say it
        started = []
        with mock.patch.object(watch, "watch_job", lambda *a, **kw: started.append(a) or 16):
            code, out, err = self.cli("--once", project="p")
        self.assertEqual((code, out, err, len(started)), (16, "", "", 1))

    def test_refused_and_locked_starts_emit_no_note_and_leave_member_md_untouched(self):
        # stale version in MEMBER.md must stay untouched on refused exit-3 and locked exit-12 runs
        local_member = os.path.join(self.tree, "debian", "MEMBER.md")
        entries.set_header(local_member, os.path.join(self.tree, "debian"), "debian", 1,
                           "vcharon", "0.0.9")
        with open(local_member, "rb") as f:
            before = f.read()
        # exit 3: --no-stream on local, --every > 300 streaming, --once without snapshot
        for argv, project in ((("--no-stream",), "q"), (("--every", "301"), "p"),
                              (("--once",), "q")):
            with self.subTest(argv=argv, project=project):
                code, out, err = self.cli(*argv, project=project)
                self.assertEqual((code, out), (3, ""), err)
                self.assertNotIn("skill", err)
        with open(local_member, "rb") as f:
            self.assertEqual(f.read(), before)
        # exit 12: watcher lock already held
        lock = snapshot.snapshot_path(self.tree, "debian") + ".lock"
        child = util.hold(self, lock)
        try:
            code, out, err = self.cli("--until-change", project="q")
        finally:
            util.release(child)
        self.assertEqual((code, err), (watch.EXIT_LOCKED, ""))
        self.assertNotIn("skill", out)
        with open(local_member, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_no_note(self):
        # this version's copies, and the user's own file
        util.write_skill("claude")
        util.write_skill("codex", "---\nname: vcharon\n---\nmy own notes\n")
        util.write_skill("agy")
        code, lines, err = self.watch()
        self.assertEqual((code, err), (watch.EXIT_QUIET, ""))
        self.assertEqual(lines, [watching(self.tree, 1), "EXIT quiet 1 min (exit 10)"])
        # a check that fails: the watch runs as ever (a fresh start again, so it sleeps)
        util.write_skill("codex", util.OLD_SKILL)
        os.remove(self.state())
        with mock.patch.object(skill, "installed", side_effect=OSError("broken")):
            code, lines, err = self.watch()
        self.assertEqual((code, err), (watch.EXIT_QUIET, ""))
        self.assertEqual(lines, [watching(self.tree, 1), "EXIT quiet 1 min (exit 10)"])

    @unittest.skipIf(os.name == "nt", "Windows names can't hold a control character")
    def test_a_control_character_in_the_path_is_escaped(self):
        home = os.path.join(self.tmp, "a\x1bb")
        os.mkdir(home)
        os.environ.update(HOME=home, USERPROFILE=home)
        target = util.write_skill("claude", util.OLD_SKILL)
        self.assertIn("\x1b", target)
        code, lines, err, _ = self.watch_remote("--until-change")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("\x1b", "\n".join(lines))
        # under the home, the control character is in the part shown as ~
        self.assertEqual(lines[0],
            "note: your vcharon skill at %s is from another version: %s"
            % (os.path.join("~", ".claude", "skills", "vcharon", "SKILL.md"),
               client_env.runnable("vcharon skill install --claude")))
        # a path shown whole, here with the home seen as another folder, is escaped
        real = skill.path
        with mock.patch.object(skill, "path",
                               lambda agent: target if agent == "claude" else real(agent)), \
                mock.patch.object(platform, "home",
                                  return_value=os.path.join(self.tmp, "elsewhere")):
            code, lines, err, _ = self.watch_remote("--until-change")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("\x1b", "\n".join(lines))
        self.assertEqual(lines[0],
            "note: your vcharon skill at %s is from another version: %s"
            % (target.replace("\x1b", "\\x1b"),
               client_env.runnable("vcharon skill install --claude")))

    def test_never_into_the_channel(self):
        # stdout in the channel: refused before the note, which names this machine's home
        path = os.path.join(self.tree, "debian", "vcharon-watch.log")
        f = self.enterContext(open(path, "w", encoding="utf-8"))
        err = io.StringIO()
        with mock.patch("sys.stdout", f), mock.patch("sys.stderr", err):
            code = cli.main(["watch", "mb", "--project", "q"])
        f.flush()
        self.assertEqual(code, 3)
        with open(path, encoding="utf-8") as g:
            self.assertEqual(g.read(), "")
        self.assertNotIn("skill", err.getvalue())


class UpdatedTest(WatchCase):
    """EXIT updated (exit 14): vcharon's code changed under a running watcher (DESIGN,
    "Running watchers"), seen at the top of a round, or in a binary after an unexpected
    error. The streaming child's exit 14 is StreamTest's."""

    def setUp(self):
        WatchCase.setUp(self)
        self.local_record()
        # the file whose identity the watchdog compares: a stand-in for the binary
        self.code = os.path.join(self.tmp, "vcharon-binary")
        with open(self.code, "wb") as f:
            f.write(b"old")
        patcher = mock.patch.object(install, "code_path", return_value=self.code)
        patcher.start()
        self.addCleanup(patcher.stop)

    def swap(self):
        """The binary replaced as an update does: a new file moved over it."""
        new = self.code + ".new"
        with open(new, "wb") as f:
            f.write(b"new!")
        os.replace(new, self.code)

    def watch_with(self, sleep=None, fail=None):
        """vcharon watch mb through the command line, its rounds with sleep (no wait), and
        fail, if given, raised by the watch itself."""
        real = watch.watch_dir

        def watch_dir(*args, **kw):
            if fail is not None:
                raise fail()
            return real(*args, sleep=sleep, **kw)

        with mock.patch.object(watch, "watch_dir", watch_dir):
            return self.cli()

    def test_at_the_top_of_a_round(self):
        # the check comes before the round's work: what came meanwhile waits for the next
        # watcher, which goes on from the saved snapshot
        checks = iter([False, True])

        def sleep(seconds):
            write_tree(self.tree, {"windows/x": b"x"})

        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=sleep,
                               updated=lambda: next(checks))
        self.assertEqual(code, watch.EXIT_UPDATED)
        self.assertEqual(self.said(), [watching(self.tree, 0), "new windows/x",
                                       "EXIT updated (exit 14)"])

    def test_an_orphan_exits_after_the_update_check(self):
        # a binary's bootloader killed: the round top ends the watch, and the lock is freed
        def sleep(seconds):
            write_tree(self.tree, {"windows/x": b"x"})

        checks = iter([False, True])
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=sleep,
                               updated=lambda: False, orphaned=lambda: next(checks))
        self.assertEqual(code, watch.EXIT_ORPHANED)
        self.assertEqual(self.said(), [watching(self.tree, 0), "new windows/x",
                                       "EXIT orphaned (exit 15)"])
        # free: another watcher starts
        self.lines.clear()
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=sleep,
                               rounds=1)
        self.assertEqual(code, 0)

    def test_an_orphan_through_the_command_line(self):
        # a frozen binary whose bootloader parent went after the start; the log says why. The
        # parent is faked (OrphanTest has its POSIX and Windows checks), on Windows too, where
        # exit_with_parent builds it: with no handle it starts no thread, so the round's check
        # is what sees this test's parent go
        gone = []
        rounds = []

        class Parent:
            pid = 4242
            handle = None
            followed = False

            def gone(self):
                return bool(gone)

        def sleep(seconds):
            rounds.append(seconds)
            if len(rounds) == 2:
                gone.append(True)
            if len(rounds) > 10:
                raise AssertionError("the orphan check never ended the watch")

        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(install, "Parent", Parent):
            code, out, err = self.watch_with(sleep=sleep)
        self.assertEqual((code, err), (15, ""))
        self.assertEqual(self.said(out.splitlines()),
                         [watching(self.tree, 0), "EXIT orphaned (exit 15)"])
        with open(os.path.join(client_env.log_dir(), "vcharon.log"), encoding="utf-8") as f:
            self.assertIn("watch: the process that started this one (pid 4242) is gone; "
                          "exiting with 15", f.read())

    def test_through_the_command_line(self):
        rounds = []

        def sleep(seconds):
            rounds.append(seconds)
            if len(rounds) == 3:
                self.swap()

        code, out, err = self.watch_with(sleep=sleep)
        self.assertEqual((code, err), (14, ""))
        self.assertEqual(self.said(out.splitlines()),
                         [watching(self.tree, 0), "EXIT updated (exit 14)"])
        self.assertEqual(len(rounds), 3)
        self.assertEqual(install.EXIT_UPDATED, 14)

    def test_a_real_watcher_imports_nothing_after_its_start(self):
        # in a child, as an agent runs it: entries and files come, then the binary is swapped;
        # every module the rounds needed was there at the start (DESIGN, "Running watchers")
        imported = os.path.join(self.tmp, "imported.json")
        code = ("import json, os, sys\n"
                "from vcharon import cli, install\n"
                "install.code_path = lambda: %r\n"
                "start = []\n"
                "init = install.Watchdog.__init__\n"
                "def watched(self, *args, **kwargs):\n"
                "    init(self, *args, **kwargs)\n"
                "    start.append(set(sys.modules))\n"
                "install.Watchdog.__init__ = watched\n"
                "code = cli.main(sys.argv[1:])\n"
                "with open(%r, 'w') as f:\n"
                "    json.dump(sorted(set(sys.modules) - start[0]), f)\n"
                "sys.exit(code)\n" % (self.code, imported))
        child = subprocess.Popen([sys.executable, "-S", "-c", code, "watch", "mb", "--project",
                                  "q", "--every", "1"], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=no_site_env(), bufsize=0)
        # unbuffered: a buffered readline reads ahead, and communicate() reads the pipe
        # itself, so the lines read ahead would be lost
        try:
            lines = [util.readline(child.stdout).decode("utf-8")]
            self.post("mac", 1, "first", to="@debian")
            write_tree(self.tree, {"mac/run.log": b"x", "mac/A.md": b"a", "mac/a.md": b"a"})
            lines.append(util.readline(child.stdout).decode("utf-8"))
            self.swap()
            out, err = child.communicate(timeout=60)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        lines = [line.rstrip("\r\n") for line in lines] + out.decode("utf-8").splitlines()
        self.assertEqual(child.returncode, 14, err)
        said = self.said(lines)
        # the entry and the files may come in one round or two: a round between the post and
        # the files prints the to you line alone, and the swap then ends the watch before a
        # round sees the files, so their lines may not come
        self.assertEqual((said[0], said[-1]), (watching(self.tree, 0), "EXIT updated (exit 14)"))
        self.assertIn("to you: mac#1 — first  (mac/RESULTS.md)", said)
        with open(imported, encoding="utf-8") as f:
            self.assertEqual(json.load(f), [])

    def test_an_unexpected_error_in_a_binary_after_a_swap(self):
        # a read of the new file at the old offsets can be any exception
        def fail():
            self.swap()
            return ImportError("bad marshal data (unknown type code)")

        with mock.patch.object(client_env, "is_frozen", return_value=True):
            code, out, err = self.watch_with(fail=fail)
        self.assertEqual((code, err), (14, ""))
        self.assertEqual(self.said(out.splitlines()), ["EXIT updated (exit 14)"])
        with open(os.path.join(self.vcharon_home, "logs", "vcharon.log"),
                  encoding="utf-8") as f:
            self.assertIn("vcharon changed under this process (ImportError: bad marshal data "
                          "(unknown type code)); exiting with 14", f.read())

    def test_an_unexpected_error_without_a_swap_is_a_bug(self):
        # a package's files are whole files either way: an error is the error, swap or not
        def fail():
            self.swap()
            return ImportError("no module named x")

        for frozen, error in ((True, lambda: ImportError("no module named x")), (False, fail)):
            with self.subTest(frozen=frozen):
                with mock.patch.object(client_env, "is_frozen", return_value=frozen):
                    code, out, err = self.watch_with(fail=error)
                self.assertEqual((code, out), (1, ""))
                self.assertTrue(err.startswith("ERROR internal: ImportError: no module named "
                                               "x\n"), err)


# Runs cli.main as a Windows binary's Python child would, on Linux: _winapi's wait on the
# bootloader backed by a pidfd, and "a Windows binary" answered only to cli.main's check and to
# install.Parent, so the rest runs as on this OS. _exit is wrapped to say which thread ended
# the process (the real os._exit still ends it); FILL_STDOUT fills stdout from a thread once
# the start is done, as a pipe no one reads would.
BOOTLOADER_CHILD = """\
import os, select, sys, threading, time
from vcharon import cli, client_env, install, platform


class PidfdWinapi:
    WAIT_OBJECT_0 = 0
    WAIT_TIMEOUT = 258
    INFINITE = 0xFFFFFFFF

    def OpenProcess(self, access, inherit, pid):
        return os.pidfd_open(pid)

    def WaitForSingleObject(self, handle, ms):
        ready = select.select([handle], [], [], None if ms == self.INFINITE else ms / 1000)[0]
        return self.WAIT_OBJECT_0 if ready else self.WAIT_TIMEOUT


install._winapi = PidfdWinapi()
install.sweep_old = lambda *args: None
real_os_name, real_frozen = platform.os_name, client_env.is_frozen
AS_WINDOWS = {("vcharon.cli", "main"), ("vcharon.install", "__init__"),
              ("vcharon.install", "gone")}


def caller():
    frame = sys._getframe(2)
    return frame.f_globals.get("__name__"), frame.f_code.co_name


platform.os_name = lambda: "windows" if caller() in AS_WINDOWS else real_os_name()
client_env.is_frozen = lambda: caller() == ("vcharon.cli", "main") or real_frozen()
real_exit = install._exit


def recorded_exit(code):
    with open(os.environ["EXITS"], "a") as f:
        f.write("%s %d\\n" % (threading.current_thread().name, code))
    real_exit(code)


install._exit = recorded_exit
with open(os.environ["PID_FILE"] + ".part", "w") as f:
    f.write(str(os.getpid()))
os.replace(os.environ["PID_FILE"] + ".part", os.environ["PID_FILE"])
if os.environ.get("FILL_STDOUT"):
    def fill():
        # after main has started its thread: what comes before it reconfigures stdout
        time.sleep(0.5)
        sys.stdout.write("x" * (4 << 20))
        sys.stdout.flush()

    threading.Thread(target=fill, daemon=True).start()
sys.exit(cli.main(sys.argv[1:]))
"""


@unittest.skipUnless(hasattr(os, "pidfd_open"), "a pidfd stands in for the bootloader's handle")
class BootloaderKillTest(WatchCase):
    """A Windows binary's watcher whose bootloader is killed alone, run for real on Linux: the
    bootloader a stand-in process, killed with SIGKILL, and its handle a pidfd. The watcher
    must end at once, not at its next round (300 s off), and free its lock."""

    def setUp(self):
        WatchCase.setUp(self)
        self.local_record()
        self.exits = os.path.join(self.tmp, "exits")
        self.pid_file = os.path.join(self.tmp, "pid")

    def kill_bootloader(self, fill=False):
        """Starts the watcher under a stand-in bootloader, kills the stand-in once the watcher
        runs: (seconds from the kill to the watcher's end, its stdout lines or None when
        filled, the exits it recorded)."""
        env = dict(no_site_env(), EXITS=self.exits, PID_FILE=self.pid_file)
        if fill:
            env["FILL_STDOUT"] = "1"
        stand_in = subprocess.Popen(
            [sys.executable, "-S", "-c", "import subprocess, sys; subprocess.run(sys.argv[1:])",
             sys.executable, "-S", "-c", BOOTLOADER_CHILD, "watch", "mb", "--project", "q",
             "--every", "300"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        self.addCleanup(stand_in.stdout.close)
        self.addCleanup(stand_in.wait)
        self.addCleanup(stand_in.kill)
        lines = None
        if fill:
            deadline = time.monotonic() + 30
            while not os.path.exists(self.pid_file):
                self.assertLess(time.monotonic(), deadline, "the watcher never started")
                time.sleep(0.05)
            # the fill is under way, and main's own first line is behind it
            time.sleep(1.5)
        else:
            lines = [util.readline(stand_in.stdout).decode("utf-8").rstrip("\n")]
            # the start prints its watching line before it saves the snapshot; a kill in
            # between leaves none, and the next start would take a baseline and sleep first
            deadline = time.monotonic() + 30
            while not os.path.exists(self.state()):
                self.assertLess(time.monotonic(), deadline, "the watcher never saved")
                time.sleep(0.05)
        with open(self.pid_file, encoding="utf-8") as f:
            pid = int(f.read())
        # opened while it runs: the pid can't be another process's yet
        handle = os.pidfd_open(pid)
        self.addCleanup(os.close, handle)
        start = time.monotonic()
        stand_in.kill()
        stand_in.wait()
        ended = select.select([handle], [], [], 30)[0]
        took = time.monotonic() - start
        if not ended:
            os.kill(pid, signal.SIGKILL)
            self.fail("the watcher still ran 30 s after its bootloader was killed")
        if not fill:
            lines += stand_in.stdout.read().decode("utf-8").splitlines()
        with open(self.exits, encoding="utf-8") as f:
            exits = f.read().splitlines()
        return took, lines, exits

    def gone_lines(self):
        with open(os.path.join(self.vcharon_home, "logs", "vcharon.log"),
                  encoding="utf-8") as f:
            return [line for line in f if "is gone; exiting with" in line]

    def test_the_watcher_ends_at_once_and_frees_its_lock(self):
        took, lines, exits = self.kill_bootloader()
        self.assertLess(took, 10)
        # the thread's exit, once; the round's check never ran, so one EXIT orphaned
        self.assertEqual(exits, ["bootloader-watch 15"])
        self.assertEqual(self.said(lines), [watching(self.tree, 0), "EXIT orphaned (exit 15)"])
        gone = self.gone_lines()
        self.assertEqual(len(gone), 1, gone)
        # the thread's line, not the round check's ("watch: the process ...")
        self.assertIn("  info  the process that started this one (pid ", gone[0])
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=never,
                               rounds=1)
        self.assertEqual(code, 0)

    def test_a_full_stdout_cant_hold_the_exit(self):
        took, _, exits = self.kill_bootloader(fill=True)
        # the timer's exit: the thread is stuck in its EXIT orphaned
        self.assertEqual(len(exits), 1, exits)
        self.assertNotIn("bootloader-watch", exits[0])
        self.assertTrue(exits[0].endswith(" 15"), exits)
        self.assertGreaterEqual(took, install.ORPHAN_WRITE_WAIT - 0.1)
        self.assertLess(took, 10)
        # the log line comes before the write that blocks
        self.assertEqual(len(self.gone_lines()), 1)


class LooseTest(WatchCase):
    def test_an_entry_without_its_folders_id_is_told_once(self):
        # loose entries are remembered by hash (a mutant other tests let survive)
        self.post("mac", 1, "no id", name="other")
        with open(os.path.join(self.tree, "mac", "RESULTS.md"), "a", encoding="utf-8") as f:
            f.write("\n## 2026-10-01 09:01 — an old heading\n\nbody\n")
        marks = snapshot.Marks()
        first = watch.read_entries(self.tree, ["mac/RESULTS.md"], marks, "debian", "debian")
        self.assertEqual(sorted(first.others), ["mac", "mac"])
        self.assertEqual(first.misplaced, ["WARN entry other#1 in mac/: not its folder's"])
        again = watch.read_entries(self.tree, ["mac/RESULTS.md"], marks, "debian", "debian")
        self.assertEqual((again.others, again.misplaced, again.counted()), ([], [], 0))



class RemovedFolderTest(WatchCase):
    """A member folder removed while the channel stays (as idle: vcharon prune --yes,
    or by hand): a local member's own ends its watcher; another's loses its marks, so a
    member that joins again under that name, restarting at #1, is told as new (DESIGN, "The
    watcher in a channel")."""

    GONE = ClosedTest.GONE

    def setUp(self):
        WatchCase.setUp(self)
        self.member("mac", "debian")
        self.post("mac", 2, "JOIN")
        self.post("mac", 3, "step 1 done")

    def run_debian(self, *steps):
        """debian's watcher until each step has had its round: a start from the saved
        snapshot has its first round at once, before the first step; one with none, after it,
        and then a round with nothing new."""
        lines = []
        code = watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                               sleep=Rounds(*steps, lambda: None), rounds=len(steps) + 1)
        return code, self.said(lines)

    def removed(self):
        shutil.rmtree(os.path.join(self.tree, "mac"))

    def snapshot(self):
        with open(self.state(), encoding="utf-8") as f:
            return json.load(f)

    def rejoined(self, when="2026-10-02 09:00"):
        write_tree(self.tree, {"mac/MEMBER.md": member_md("mac", "debian").replace(
            b"2026-10-01 09:00", when.encode("ascii"))})
        self.post("mac", 2, "JOIN", when=when)

    def test_a_local_members_own_folder_ends_its_watcher(self):
        ClosedTest.record(self)
        own = os.path.join(self.tree, "debian")
        for until_change in (False, True):
            with self.subTest(until_change=until_change):
                self.member()
                lines = []
                code = watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                                       sleep=Rounds(lambda: shutil.rmtree(own), lambda: None),
                                       rounds=2, until_change=until_change, max_minutes=25,
                                       fresh=True)
                self.assertEqual((code, self.said(lines)[1:]), (watch.EXIT_CLOSED, [
                    "ERROR your folder %s is gone" % own, "  fix: " + self.GONE,
                    "EXIT closed (exit 13)"]))
                # with no CLOSED, the fix names the guide's rule before its leave
                fix = self.said(lines)[2]
                self.assertIn(": in a work channel with no CLOSED, ask your user first (", fix)
                self.assertIn(" agent-guide end); then run: ", fix)
                self.assertLess(fix.index("ask your user first"), fix.index(" leave mb "))
        # a start while it is gone: refused, as before, with the same fix
        code, _out, err = self.cli("--role", "b", project="web")
        self.assertEqual((code, err.splitlines()), (1, [
            "ERROR not_found: your folder %s in the channel is gone" % own,
            "  fix: " + self.GONE]))

    def test_an_own_folder_that_cant_be_read_isnt_gone(self):
        # only its absence ends the watch: a permission error on it is no removal
        own = os.path.join(self.tree, "debian")
        real = os.lstat

        def lstat(path, *a, **kw):
            if path == own:
                raise PermissionError(13, "Permission denied", path)
            return real(path, *a, **kw)

        with mock.patch("os.lstat", lstat):
            code, lines = self.run_debian(lambda: self.post("mac", 4, "more"))
        self.assertEqual((code, lines[1:]), (0, ["to you: mac#4 — more  (mac/RESULTS.md)"]))

    def test_marks_go_with_a_folder_gone(self):
        self.assertEqual(self.run_debian(lambda: None)[0], 0)
        self.assertIn("mac", self.snapshot()["seen"])
        code, lines = self.run_debian(self.removed)
        self.assertEqual(lines[1:], [])
        doc = self.snapshot()
        self.assertNotIn("mac", doc["seen"])
        self.assertFalse([i for i in doc["heads"] if i.startswith("mac#")], doc["heads"])
        code, lines = self.run_debian(self.rejoined)
        self.assertEqual(code, watch.EXIT_CHANGE)
        # the other entry (MEMBER.md's #1) is held, and printed just before the next line
        self.assertEqual(lines[1:], ["1 other entry (mac)",
                                     "to you: mac#2 — JOIN  (mac/RESULTS.md)"])

    def test_marks_go_with_a_new_first_heading(self):
        # removed and back within one round, or while no watcher ran: MEMBER.md's #1 heading
        # (its time) tells a new member from an edit
        self.assertEqual(self.run_debian(lambda: None)[0], 0)

        def both():
            self.removed()
            self.rejoined()
            self.post("mac", 3, "hello again", when="2026-10-02 09:01")

        code, lines = self.run_debian(both)
        self.assertEqual(code, watch.EXIT_CHANGE)
        self.assertEqual(lines[1:], ["1 other entry (mac)",
                                     "to you: mac#2 — JOIN  (mac/RESULTS.md)",
                                     "to you: mac#3 — hello again  (mac/RESULTS.md)"])
        # an edit of another entry's heading still warns
        path = os.path.join(self.tree, "mac", "RESULTS.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("hello again", "hello once more"))
        self.assertEqual(self.run_debian(lambda: None)[1][1:], ["WARN entry mac#3 was edited"])

    def test_a_member_md_made_again_in_place(self):
        # a local member that lost its MEMBER.md joins again into its folder: a new #1, its
        # old entries kept as they were, and a REJOIN after them; only what is new is told
        self.assertEqual(self.run_debian(lambda: None)[0], 0)

        def made_again():
            write_tree(self.tree, {"mac/MEMBER.md": member_md("mac", "debian").replace(
                b"2026-10-01 09:00", b"2026-10-02 09:00")})
            self.post("mac", 4, "REJOIN", when="2026-10-02 09:00")

        _code, lines = self.run_debian(made_again)
        self.assertEqual(lines[1:], ["1 other entry (mac)",
                                     "to you: mac#4 — REJOIN  (mac/RESULTS.md)"])
        # every number read again: the folder is as any other, and an edit warns again
        self.assertNotIn("renewed", self.snapshot())
        path = os.path.join(self.tree, "mac", "RESULTS.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("step 1 done", "step 1 done twice"))
        self.assertEqual(self.run_debian(lambda: None)[1][1:], ["WARN entry mac#3 was edited"])

    def test_renewed_numbers_survive_a_restart(self):
        # the new #1 seen, the folder's other files not yet: the snapshot keeps the renewal
        self.assertEqual(self.run_debian(lambda: None)[0], 0)

        def first_only():
            write_tree(self.tree, {"mac/MEMBER.md": member_md("mac", "debian").replace(
                b"2026-10-01 09:00", b"2026-10-02 09:00")})

        self.run_debian(first_only)
        self.assertEqual(self.snapshot()["renewed"], {"mac": {"high": 3, "done": [1]}})

        def results_again():
            os.remove(os.path.join(self.tree, "mac", "RESULTS.md"))
            self.post("mac", 2, "JOIN", when="2026-10-02 09:00")

        self.assertEqual(self.run_debian(results_again)[1][1:],
                         ["to you: mac#2 — JOIN  (mac/RESULTS.md)"])

    def test_a_lobby_member_back_while_no_watcher_ran(self):
        # a lobby keeps no head of a day file deleted after 30 days, but keeps its numbers:
        # a renewed number with no head is a new member's too
        def run_lobby(*steps):
            lines = []
            code = watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                                   kind_=kind.LOBBY, sleep=Rounds(*steps, lambda: None),
                                   rounds=len(steps) + 1)
            return code, self.said(lines)

        write_tree(self.tree, {"x/MEMBER.md": member_md("x", "debian", "lobby")})
        for n in range(2, 7):
            self.post("x", n, "old %d" % n, to="@all", file="chat-2026-08-01.md",
                      when="2026-08-01 09:00")
        self.post("x", 7, "old 7", to="@all", file="chat-2026-09-15.md", when="2026-09-15 09:00")
        run_lobby(lambda: None)
        run_lobby(lambda: os.remove(os.path.join(self.tree, "x", "chat-2026-08-01.md")))
        doc = self.snapshot()
        self.assertEqual((doc["seen"]["x"]["low"], sorted(i for i in doc["heads"]
                                                         if i.startswith("x#"))),
                         (7, ["x#1", "x#7"]))
        # the watcher stopped: x removed, then back as a new member
        shutil.rmtree(os.path.join(self.tree, "x"))
        write_tree(self.tree, {"x/MEMBER.md": member_md("x", "debian", "lobby").replace(
            b"2026-10-01 09:00", b"2026-11-20 09:00")})
        day = "chat-2026-11-20.md"
        self.post("x", 2, "JOIN", to="@x", file=day, when="2026-11-20 09:00")
        self.post("x", 3, "hello all, new here", to="@all", file=day, when="2026-11-20 09:01")
        self.post("x", 4, "q for debian", to="@debian", file=day, when="2026-11-20 09:02")
        self.assertEqual(run_lobby(lambda: None)[1][1:], [
            "1 other entry (x)", "to all: x#3 — hello all, new here  (x/%s)" % day,
            "to you: x#4 — q for debian  (x/%s)" % day])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "POSIX modes, not root")
    def test_a_renewed_lobby_folder_read_again_tells_only_the_new(self):
        # a day file unread for a round keeps its heads, so its old entries stay seen
        def run_lobby(*steps):
            lines = []
            watch.watch_dir(self.tree, "debian", 10, out=lines.append, kind_=kind.LOBBY,
                            sleep=Rounds(*steps, lambda: None), rounds=len(steps) + 1)
            return self.said(lines)

        write_tree(self.tree, {"x/MEMBER.md": member_md("x", "debian", "lobby")})
        day = self.post("x", 2, "old 2", to="@all", file="chat-2026-10-01.md")
        self.post("x", 3, "old 3", to="@debian", file="chat-2026-10-01.md")
        run_lobby(lambda: None)
        self.addCleanup(os.chmod, day, 0o644)

        def made_again_and_unreadable():
            write_tree(self.tree, {"x/MEMBER.md": member_md("x", "debian", "lobby").replace(
                b"2026-10-01 09:00", b"2026-10-02 09:00")})
            self.post("x", 4, "new 4", to="@all", file="chat-2026-10-01.md",
                      when="2026-10-02 09:01")
            os.chmod(day, 0)

        run_lobby(made_again_and_unreadable)
        lines = run_lobby(lambda: os.chmod(day, 0o644))
        self.assertEqual([line for line in lines if "x#" in line],
                         ["to all: x#4 — new 4  (x/chat-2026-10-01.md)"])

    def test_a_damaged_renewal_is_another_shape(self):
        self.assertEqual(self.run_debian(lambda: None)[0], 0)
        doc = self.snapshot()
        for bad in ({"mac": 3}, {"mac": {"high": 3}}, {"mac": {"high": "3", "done": []}},
                    {"mac": {"high": 3, "done": ["1"]}}, ["mac"]):
            with self.subTest(bad=bad):
                with open(self.state(), "w", encoding="utf-8") as f:
                    json.dump(dict(doc, renewed=bad), f)
                self.assertEqual(snapshot.load_snapshot(self.state(), self.tree, "debian")[2],
                                 "it has another shape")
        with open(self.state(), "w", encoding="utf-8") as f:
            json.dump(dict(doc, renewed={"mac": {"high": 3, "done": [1]}}), f)
        marks = snapshot.load_snapshot(self.state(), self.tree, "debian")[6]
        self.assertEqual(marks.renewed, {"mac": [3, {1}]})

    def test_the_same_first_heading_keeps_the_marks(self):
        # MEMBER.md rewritten with its #1 as it was (a field refreshed below it): nothing new
        self.assertEqual(self.run_debian(lambda: None)[0], 0)

        def refreshed():
            path = os.path.join(self.tree, "mac", "MEMBER.md")
            with open(path, "ab") as f:
                f.write(b"vcharon: 0.8.6\n")

        self.assertEqual(self.run_debian(refreshed)[1][1:], [])


class HotPathTest(WatchCase):
    """Hot-path work skipped on quiet rounds, lobby rounds, and --once checks."""

    def test_charter_chain_skipped_when_no_md_changed_and_in_lobby(self):
        self.member("mac")
        with mock.patch.object(charter, "chain", wraps=charter.chain) as calls:
            # baseline + quiet round + non-.md change: never calls charter.chain
            self.run_dir(lambda: None, lambda: write_tree(self.tree, {"mac/note.txt": b"hi"}))
            self.assertEqual(calls.call_count, 0)
            # a .md entry in a work channel reads the charter chain once
            self.run_dir(lambda: self.post("mac", 2, "go"), rounds=2)
            self.assertEqual(calls.call_count, 1)
        # in a lobby, even a .md change never calls charter.chain
        with mock.patch.object(charter, "chain", wraps=charter.chain) as calls:
            self.run_dir(lambda: self.post("mac", 3, "hi", to="@all", file="chat-2026-10-01.md"),
                         rounds=2, kind_=kind.LOBBY)
            self.assertEqual(calls.call_count, 0)

    def test_dirty_flag_skips_repeat_error(self):
        # a restored error repeating unchanged on an unchanged tree writes nothing again
        self.saved_error("ERROR mb.windows.up: connect: no")
        sync_args = self.write_config(self)
        with mock.patch.object(snapshot, "save_snapshot", wraps=snapshot.save_snapshot) as calls:
            watch.watch_job("mb.windows", sync_args, 30, out=[].append, sleep=never,
                            run=lambda *a: (4, "ERROR mb.windows.up: connect: no", None),
                            rounds=1)
        self.assertEqual(calls.call_count, 0)

    def test_dirty_flag_saves_on_lobby_prune(self):
        # baseline sees only mac#1 (low=1). Restarting with 3 steps (rounds=4): round 1 is
        # quiet (no save); step 1 posts mac#5 so round 2 saves low=1, more=[5] (prior was 1);
        # round 3 has no file changes at all, only _prune closing the gap to low=5 (marks.version
        # flips so dirty flag saves); round 4 is quiet again (no save).
        self.member("mac")
        self.run_dir(rounds=0, kind_=kind.LOBBY)
        saves = []
        real_save = snapshot.save_snapshot

        def track(*a, **kw):
            marks = kw["marks"] if "marks" in kw else a[8]
            saves.append(marks.doc()["seen"]["mac"])
            return real_save(*a, **kw)

        with mock.patch.object(snapshot, "save_snapshot", track):
            self.run_dir(
                lambda: self.post("mac", 5, "new", to="@all", file="chat-2026-10-02.md"),
                lambda: None, lambda: None, rounds=4, kind_=kind.LOBBY)
        self.assertEqual(saves, [{"low": 1, "more": [5]}, {"low": 5, "more": []}])
        with open(self.state(), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["seen"]["mac"], {"low": 5, "more": []})

    def test_once_reads_snapshot_once_and_record_at_most_once(self):
        self.local_record(project="q")
        self.run_dir(rounds=0)
        # via cli.main: watch_dir gets record and flags already loaded -> 0 record reads in
        # watch_dir (1 total in cli) and 1 snapshot read
        with mock.patch.object(snapshot, "load_snapshot", wraps=snapshot.load_snapshot) as loads, \
                mock.patch.object(membership, "read_record", wraps=membership.read_record) as recs:
            code, _out, err = self.cli("--once", project="q")
        self.assertEqual((code, err), (watch.EXIT_NOTHING, ""))
        self.assertEqual(loads.call_count, 1)
        self.assertEqual(recs.call_count, 1)
        # direct watch_dir without record: 1 record read and 1 snapshot read
        with mock.patch.object(snapshot, "load_snapshot", wraps=snapshot.load_snapshot) as loads, \
                mock.patch.object(membership, "read_record", wraps=membership.read_record) as recs:
            code = watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never, once=True)
        self.assertEqual(code, watch.EXIT_NOTHING)
        self.assertEqual(loads.call_count, 1)
        self.assertEqual(recs.call_count, 1)
        # remote watch_job --once: 1 snapshot read and 0 record reads
        sync_args = self.write_config(self)
        watch.watch_job("mb.windows", sync_args, 30, out=[].append, sleep=never,
                        run=lambda *a: (0, None, None), rounds=0)
        with mock.patch.object(snapshot, "load_snapshot", wraps=snapshot.load_snapshot) as loads, \
                mock.patch.object(membership, "read_record", wraps=membership.read_record) as recs:
            code = watch.watch_job("mb.windows", sync_args, 30, out=[].append, sleep=never,
                                   run=lambda *a: (0, None, None), once=True)
        self.assertEqual(code, watch.EXIT_NOTHING)
        self.assertEqual(loads.call_count, 1)
        self.assertEqual(recs.call_count, 0)

    def test_watch_job_step_returns_int_on_updated_and_stopped(self):
        sync_args = self.write_config(self)
        real_loop = watch._loop
        for sentinel, want_code in ((stream_mod.UPDATED, watch.EXIT_UPDATED),
                                    (stream_mod.STOPPED, watch.EXIT_STOPPED)):
            with self.subTest(want_code=want_code):
                seen = []

                def capture(w, every, sleep, step, *a, _seen=seen, **kw):
                    def wrapped():
                        res = step()
                        _seen.append(res)
                        return res
                    return real_loop(w, every, sleep, wrapped, *a, **kw)

                def run_sentinel(*_a, _s=sentinel):
                    return _s

                with mock.patch.object(watch, "_loop", capture):
                    code = watch.watch_job("mb.windows", sync_args, 30, out=[].append,
                                           sleep=never, run=run_sentinel, rounds=1)
                self.assertEqual(code, want_code)
                self.assertEqual(seen, [(0, None, True)])
                self.assertIs(type(seen[0][0]), int)


if __name__ == "__main__":
    unittest.main()
