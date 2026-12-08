"""Watcher saved snapshots, entry marks, watcher locks and first_look."""

from __future__ import annotations

import json
import os
import time
import unittest
from unittest import mock

from vcharon import charter, charter_state, entries, fsops, membership, platform
from vcharon.mailbox import snapshot, watch

from tests import util
from tests.util import (
    HELD_HERE,
    T0,
    Clock,
    Rounds,
    WatchCase,
    locked,
    never,
    show_pid,
    stop_child,
    take_in_child,
    watching,
    write_tree,
)


class SnapshotTest(WatchCase):
    def test_saved_after_each_round(self):
        write_tree(self.tree, {"mac/x": b"x"})

        def made():
            write_tree(self.tree, {"mac/y": b"yy"})

        self.run_dir(made)
        path = self.state()
        self.assertEqual(os.path.dirname(path), os.path.join(self.vcharon_home, "state"))
        name = os.path.basename(path)
        self.assertRegex(name, r"\Amailbox-watch-dir-debian-[0-9a-f]{12}\.json\Z")
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        files = watch.scan(self.tree, "debian")
        self.assertEqual(doc["version"], 2)
        self.assertEqual((doc["root"], doc["me"]), (self.tree, "debian"))
        self.assertEqual((doc["seen"], doc["heads"], doc["loose"]), ({}, {}, []))
        self.assertRegex(doc["saved"], r"\A\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\Z")
        self.assertEqual(doc["files"], {k: list(v) for k, v in files.items()})
        # another tree or another writer has its own file
        self.assertNotEqual(self.state(root=self.tree + "2"), path)
        self.assertNotEqual(self.state(me="mac"), path)
        # no temp file left
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), [name, name + ".lock"])

    def test_snapshot_lines_show_the_home_as_a_tilde(self):
        # agents quote these lines into channel entries: the home folder shows as ~
        home = self.tmp

        def short(path):
            return "~" + path[len(home):]

        write_tree(self.tree, {"mac/x": b"x"})
        path = self.state()
        with mock.patch.object(platform, "home", return_value=home):
            self.assertEqual(self.run_dir(rounds=0)[1], [watching(short(self.tree), 1)])
            # a start from the saved snapshot
            saved = self.saved_at(path)
            self.assertEqual(self.run_dir(rounds=0)[1],
                             [watching(short(self.tree), 1, ", since " + saved)])
            # one that can't be used
            with open(path, "wb") as f:
                f.write(b"not json")
            lines = self.run_dir(rounds=0)[1]
            self.assertTrue(lines[0].startswith("note: ignoring the saved snapshot %s: "
                                                % short(path)), lines)

            def full(*args):
                raise OSError(28, "No space left on device")

            with mock.patch.object(snapshot, "save_snapshot", full):
                lines = self.run_dir(rounds=0, fresh=True)[1]
        self.assertIn("ERROR can't save the snapshot %s: No space left on device" % short(path),
                      lines)

    def test_a_restart_prints_what_changed_while_stopped(self):
        write_tree(self.tree, {"mac/x": b"x", "mac/gone": b"g"})
        self.assertEqual(self.run_dir(rounds=0)[1], [watching(self.tree, 2)])
        saved = self.saved_at(self.state())
        write_tree(self.tree, {"mac/y": b"y", "mac/x": b"xx"})
        os.remove(os.path.join(self.tree, "mac", "gone"))
        # the first round comes at once, with no sleep
        _code, lines = self.run_dir(rounds=1)
        self.assertEqual(lines, [watching(self.tree, 2, ", since " + saved),
                                 "gone mac/gone", "changed mac/x", "new mac/y"])
        # and that round's snapshot is saved: nothing again
        self.assertEqual(self.run_dir(rounds=1)[1][1:], [])

    def test_unusable_snapshots_are_noted_and_ignored(self):
        write_tree(self.tree, {"mac/x": b"x"})
        self.run_dir(rounds=0)
        path = self.state()
        with open(path, encoding="utf-8") as f:
            good = json.load(f)
        os.utime(os.path.join(self.tree, "mac", "x"), ns=(1, 1))

        def other(**kw):
            doc = dict(good)
            doc.update(kw)
            return json.dumps(doc).encode("utf-8")

        bad_size = dict(good["files"])
        bad_size["mac/x"] = [True, 1]
        less = dict(good)
        del less["loose"]
        no_warnings = dict(good)
        del no_warnings["warnings"]
        for data, why in ((b"{", "it isn't JSON"), (b"\xff", "it isn't JSON"),
                          (b"[]", "it has another shape"),
                          (other(version=3), "it has another shape"),
                          (other(version=True), "it has another shape"),
                          (other(files={"a": [1]}), "it has another shape"),
                          (other(files=bad_size), "it has another shape"),
                          (other(extra=1), "it has another shape"),
                          (json.dumps(less).encode(), "it has another shape"),
                          (json.dumps(no_warnings).encode(), "it has another shape"),
                          (other(warnings=[1]), "it has another shape"),
                          (other(seen={"mac": {"low": 2, "more": [2]}}), "it has another shape"),
                          (other(seen={"mac": {"low": -1, "more": []}}), "it has another shape"),
                          (other(seen={"mac": {"low": 0}}), "it has another shape"),
                          (other(heads={"mac#1": "xyz"}), "it has another shape"),
                          (other(heads={"mac#1": ["mac/R.md"]}), "it has another shape"),
                          (other(heads={"mac#1": [1, "0123456789ab"]}),
                           "it has another shape"),
                          (other(heads={"mac#1": ["mac/R.md", "xyz"]}),
                           "it has another shape"),
                          (other(loose=[1]), "it has another shape"),
                          (other(root="/elsewhere"), "it is for /elsewhere"),
                          (other(me="mac"), "it is for the member mac")):
            with self.subTest(why=why, data=data[:30]):
                with open(path, "wb") as f:
                    f.write(data)
                # a fresh baseline: the changed mtime isn't printed
                _code, lines = self.run_dir(lambda: None)
                self.assertEqual(lines, ["note: ignoring the saved snapshot %s: %s" % (path, why),
                                         watching(self.tree, 1)])

    def test_the_optional_keys(self):
        # error, counted and fix: absent, null or empty when nothing is pending
        path = self.state()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        doc = {"version": 2, "root": self.tree, "me": "debian", "saved": "then", "files": {},
               "warnings": [], "seen": {}, "heads": {}, "loose": []}
        for extra, error, fix in (
                ({}, None, None), ({"error": None}, None, None), ({"counted": []}, None, None),
                ({"counted": None}, None, None), ({"error": None, "counted": []}, None, None),
                ({"error": "ERROR x"}, "ERROR x", None),
                ({"error": "ERROR x", "fix": None}, "ERROR x", None),
                ({"error": "ERROR x", "fix": "do y"}, "ERROR x", "do y")):
            with self.subTest(extra=extra):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(dict(doc, **extra), f)
                loaded = snapshot.load_snapshot(path, self.tree, "debian")
                self.assertEqual(loaded[:6], ({}, "then", None, [], error, []))
                self.assertEqual(loaded[6].doc(), {"seen": {}, "heads": {}, "loose": []})
                self.assertEqual(loaded[7], fix)
        # a value of another type is another shape
        for bad in ({"error": 1}, {"counted": "transport"}, {"counted": [1]}, {"counted": ""},
                    {"error": "ERROR x", "fix": 1}):
            with self.subTest(bad=bad):
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(dict(doc, **bad), f)
                self.assertEqual(snapshot.load_snapshot(path, self.tree, "debian")[2],
                                 "it has another shape")

    def test_fresh(self):
        write_tree(self.tree, {"mac/x": b"x"})
        self.run_dir(rounds=0)
        write_tree(self.tree, {"mac/y": b"y"})
        _code, lines = self.run_dir(lambda: None, fresh=True)
        self.assertEqual(lines, [watching(self.tree, 2, ", fresh start")])
        # the fresh baseline is saved
        self.assertEqual(self.run_dir(rounds=1)[1][1:], [])

    def test_the_save_comes_after_the_lines(self):
        write_tree(self.tree, {"mac/x": b"x"})
        self.run_dir(rounds=0)
        write_tree(self.tree, {"mac/y": b"y"})

        class Crash(Exception):
            pass

        def crash(*args):
            raise Crash

        # the process dies between the round's lines and its save
        lines = []
        with mock.patch.object(snapshot, "save_snapshot", crash), self.assertRaises(Crash):
            watch.watch_dir(self.tree, "debian", 10, out=lines.append, sleep=never, rounds=1)
        self.assertEqual(self.said(lines)[1:], ["new mac/y"])
        # printed again at the next start, never lost
        self.assertEqual(self.run_dir(rounds=1)[1][1:], ["new mac/y"])

    def test_an_unchanged_snapshot_isnt_written_again(self):
        # a streaming watch has a round every 2 s; a quiet one doesn't fsync each
        write_tree(self.tree, {"mac/x": b"x"})
        real = snapshot.save_snapshot
        saves = []

        def save(*args, **kw):
            saves.append(args[4])
            return real(*args, **kw)

        def made():
            write_tree(self.tree, {"mac/y": b"y"})

        clock = Clock()
        with mock.patch.object(snapshot, "save_snapshot", save):
            _code, lines = self.run_dir(lambda: None, lambda: None, made, lambda: None,
                                       clock=clock, timer=clock)
        self.assertEqual(lines, [watching(self.tree, 1), "new mac/y"])
        # the start's, then the change's; the quiet rounds wrote nothing
        self.assertEqual(len(saves), 2)
        # a restart says since the last change
        self.assertEqual(self.run_dir(rounds=0)[1], [watching(self.tree, 2, ", since "
                                                              + saves[-1])])

    def test_a_restart_with_nothing_new_keeps_since(self):
        # the snapshot is written only when it changed: a restart's first round that changes
        # nothing keeps its saved time, so since stays the last change's
        write_tree(self.tree, {"mac/x": b"x"})
        clock = Clock()
        self.run_dir(rounds=0, clock=clock, timer=clock)
        saved = self.saved_at(self.state())
        for hours in (1, 2):
            clock.t = T0 + 3600 * hours
            _code, lines = self.run_dir(rounds=1, clock=clock, timer=clock)
            self.assertEqual(lines, [watching(self.tree, 1, ", since " + saved)])
            self.assertEqual(self.saved_at(self.state()), saved)

    def test_a_replace_held_for_a_moment_on_windows(self):
        # a virus scanner holding the new file (32), or a program with the old one open
        # without delete sharing (5): tried again, as every other state file
        path = self.state()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        real = os.replace
        calls = []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) <= 2:
                e = PermissionError(13, "The process cannot access the file")
                e.winerror = (32, 5)[len(calls) - 1]
                raise e
            return real(src, dst)

        with mock.patch.object(fsops, "WINDOWS", True), \
                mock.patch.object(fsops, "RETRY_DELAY", 0), \
                mock.patch.object(os, "replace", replace):
            snapshot.save_snapshot(path, self.tree, "debian", {}, "then")
        self.assertEqual(calls, [path, path, path])
        self.assertEqual(snapshot.load_snapshot(path, self.tree, "debian")[1], "then")
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), [os.path.basename(path)])

    def test_an_older_snapshots_heads(self):
        # a head was a bare hash before it held its file: still read, and kept as it was
        # until its ID is seen again
        path = self.state()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        doc = {"version": 2, "root": self.tree, "me": "debian", "saved": "then", "files": {},
               "warnings": [], "seen": {"mac": {"low": 2, "more": []}},
               "heads": {"mac#2": "0123456789ab", "mac#1": ["mac/MEMBER.md", "ba9876543210"]},
               "loose": []}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        marks = snapshot.load_snapshot(path, self.tree, "debian")[6]
        self.assertEqual(marks.heads, {"mac#2": [None, "0123456789ab"],
                                       "mac#1": ["mac/MEMBER.md", "ba9876543210"]})
        self.assertEqual(marks.doc()["heads"], doc["heads"])

    def test_a_failed_save_is_shown_once(self):
        write_tree(self.tree, {"mac/x": b"x"})

        def full(*args):
            raise OSError(28, "No space left on device")

        def made():
            write_tree(self.tree, {"mac/y": b"y"})

        with mock.patch.object(snapshot, "save_snapshot", full):
            code, lines = self.run_dir(made, lambda: None)
        line = "ERROR can't save the snapshot %s: No space left on device" % self.state()
        # and a continuous watch goes on
        self.assertEqual((code, lines), (0, [watching(self.tree, 1), line, "new mac/y"]))

    def test_client_mode_restart(self):
        sync_args = self.write_config(self)
        brings = [lambda: self.post("debian", 2, "steps", to="@all", file="STEPS.md"),
                  lambda: None, lambda: self.post("debian", 4, "results", to="@windows")]

        def run(job, sync_args):
            brings.pop(0)()
            return 0, None, None

        lines = []
        watch.watch_job("mb.windows", sync_args, 30, out=lines.append, sleep=never, run=run,
                        rounds=1)
        self.assertEqual(self.said(lines), [watching(self.tree, 0),
                                            "to all: debian#2 — steps  (debian/STEPS.md)"])
        path = self.state(me="windows", job="mb.windows", root=self.tree)
        self.assertEqual(os.path.basename(path), "mailbox-watch-mb.windows.json")
        saved = self.saved_at(path)
        # a manual run while no watcher ran brought an entry
        self.post("debian", 3, "answers", to="@windows", file="ANSWERS.md")
        lines = []
        watch.watch_job("mb.windows", sync_args, 30, out=lines.append, sleep=Rounds(lambda: None),
                        run=run, rounds=2)
        self.assertEqual(self.said(lines), [
            watching(self.tree, 1, ", since " + saved),
            "to you: debian#3 — answers  (debian/ANSWERS.md)",
            "to you: debian#4 — results  (debian/RESULTS.md)"])


class LockTest(WatchCase):
    @unittest.skipIf(os.name == "nt", "Windows can't delete an open file")
    def test_a_lock_file_deleted_under_the_taker(self):
        # leave and close delete the lock file while they hold it: a taker that opened it just
        # before holds a lock on a deleted file, while the next one locks a new file
        state = self.state()
        real = snapshot.Lock.open
        opened = []

        def deleted_first(path, *args, **kw):
            lk = real(path, *args, **kw)
            opened.append(path)
            if len(opened) == 1:
                os.unlink(path)
            return lk

        with mock.patch.object(snapshot.Lock, "open", deleted_first):
            lk = snapshot.take_lock(state)
        self.assertIsNotNone(lk)
        self.addCleanup(lk.release)
        self.assertEqual(len(opened), 2)
        st, held = os.stat(state + ".lock"), os.fstat(lk.fd)
        self.assertEqual((st.st_dev, st.st_ino), (held.st_dev, held.st_ino))
        self.assertIsNone(snapshot.take_lock(state))
        lk.release()

        # deleted under it every time: none, after a few tries
        def always(path, *args, **kw):
            lk = real(path, *args, **kw)
            opened.append(path)
            os.unlink(path)
            return lk

        del opened[:]
        with mock.patch.object(snapshot.Lock, "open", always):
            self.assertIsNone(snapshot.take_lock(state))
        self.assertEqual(len(opened), snapshot.LOCK_TRIES)

    def test_a_second_watcher_exits(self):
        show_pid(self)
        write_tree(self.tree, {"mac/x": b"x"})
        other_tree = os.path.join(self.tmp, "other")
        self.member(root=other_tree)
        self.member("mac")
        seen = []

        def second():
            lines = []
            seen.append(watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                                        sleep=never, rounds=0))
            seen.append(self.said(lines))
            # another mailbox, or another writer, has its own lock
            seen.append(watch.watch_dir(other_tree, "debian", 10, out=[].append, sleep=never,
                                        rounds=0))
            seen.append(watch.watch_dir(self.tree, "mac", 10, out=[].append, sleep=never,
                                        rounds=0))

        watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=Rounds(second),
                        rounds=1)
        self.assertEqual(seen, [12, locked(self.state(), HELD_HERE), 0, 0])
        # the lock goes with the first watcher
        self.assertEqual(watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never,
                                         rounds=0), 0)

    def test_the_line_names_the_holder_by_its_pid(self):
        show_pid(self)
        # the holder writes its PID after byte 0, the byte Windows locks: here a child that
        # holds the lock as a watcher does, read from this process
        state = self.state()
        child, pid = take_in_child(state)
        self.addCleanup(lambda: child.poll() is None and stop_child(child))
        lines = []
        self.assertEqual(watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                                         sleep=never, rounds=0), 12)
        self.assertEqual(self.said(lines), locked(state, " (PID %d)" % pid))
        # killed, it leaves its PID behind; the next taker locks the same file and writes
        # over it
        stop_child(child)
        lk = snapshot.take_lock(state)
        self.assertIsNotNone(lk)
        self.addCleanup(lk.release)
        self.assertEqual(snapshot.Lock.holder_pid(state + ".lock"), os.getpid())

    def test_the_line_names_no_pid_but_a_decimal_one(self):
        # an older vcharon's hold writes none; anything else in the file is never printed
        show_pid(self)
        state = self.state()
        os.makedirs(os.path.dirname(state), exist_ok=True)
        for data, end in ((b"", ""), (b"\0", ""), (b"\x0042\n", " (PID 42)"),
                          (b"x42\n", " (PID 42)"), (b"\x00abc\n", ""), (b"\x000\n", ""),
                          (b"\x00-5\n", ""), (b"\x00 42\n", ""), (b"\x0042", ""),
                          (b"\x0042\n\n", ""), (b"\x00" + b"1" * 11 + b"\n", "")):
            with self.subTest(data=data):
                with open(state + ".lock", "wb") as f:
                    f.write(data)
                lk = snapshot.Lock.open(state + ".lock")
                self.assertTrue(lk.try_acquire())
                lines = []
                try:
                    code = watch.watch_dir(self.tree, "debian", 10, out=lines.append,
                                           sleep=never, rounds=0)
                finally:
                    lk.release()
                self.assertEqual((code, self.said(lines)), (12, locked(state, end)))

    def test_the_command_exits_12(self):
        show_pid(self)
        write_tree(self.tree, {"mac/x": b"x"})
        # the fix line's flags are the record's, --role too
        self.local_record(role="r")
        codes = []

        def second():
            # a lock that let it through fails here, not by watching for 25 minutes
            ran = AssertionError("the second watch started")
            with mock.patch.object(watch, "_loop", side_effect=ran):
                code, out, _err = self.cli("--until-change", "--role", "r")
            codes.extend([code, out])

        watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=Rounds(second), rounds=1)
        self.assertEqual(codes[0], 12)
        self.assertEqual(self.said(codes[1].splitlines()),
                         locked(self.state(), HELD_HERE, "--project q --role r"))


class FirstLookTest(WatchCase):
    """join's and create's snapshot for the member's watcher (first_look): the first start goes
    on from it, and it is the snapshot a start without one would save (DESIGN, "Create, join,
    leave, close")."""

    def setUp(self):
        WatchCase.setUp(self)
        self.member("mac")

    def doc(self, path):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        del doc["saved"]
        return doc

    def test_the_start_goes_on_from_it(self):
        self.local_record()
        self.post("mac", 2, "before the look")
        before = entries.stamp(time.time())
        marks = watch.first_look(membership.read_record("mb", "debian"), None)
        after = entries.stamp(time.time())
        self.assertTrue(marks.has("mac", 2))
        self.assertFalse(marks.has("mac", 3))
        # the time of the look itself: the watching line's since says when what follows began
        saved = self.saved_at(self.state())
        self.assertTrue(before <= saved <= after, (before, saved, after))
        since = "since %s" % saved
        # between the look and the first start: printed once, by that start's first round
        self.post("mac", 3, "after the look")
        code = watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=never,
                               rounds=1)
        self.assertEqual((code, self.said()), (0, [
            watching(self.tree, 2, ", " + since),
            "to you: mac#3 — after the look  (mac/RESULTS.md)"]))
        lines = []
        watch.watch_dir(self.tree, "debian", 10, out=lines.append, sleep=never, rounds=1)
        self.assertEqual([l for l in self.said(lines) if l.startswith("to ")], [])

    def test_a_local_member_s_is_the_start_s(self):
        # warnings of both kinds: a name at the top, and a folder over the limits, which the
        # snapshot holds as it was
        limits = {"max_mb": 1, "max_files": 10, "max_entry_kb": 1}
        self.local_record(project="q")
        membership.write_record(dict(membership.read_record("mb", "debian"),
                                     **util.record_format(limits)))
        self.post("mac", 2, "for you")
        self.post("mac", 3, "not its folder's", name="zed")
        write_tree(self.tree, {"stray.txt": b"x"})
        write_tree(self.tree, {"big/f%02d.txt" % i: b"y" for i in range(11)})
        watch.first_look(membership.read_record("mb", "debian"), None)
        looked = self.doc(self.state())
        self.assertEqual(len(looked["warnings"]), 2, looked["warnings"])
        self.assertTrue(looked["loose"])
        os.remove(self.state())
        watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never, rounds=0,
                        folder_limits=(1 * charter.MB, 10))
        self.assertEqual(self.doc(self.state()), looked)

    def test_a_remote_member_s_is_the_start_s(self):
        sync_args = self.write_config(self)
        self.post("debian", 2, "steps", to="@all", file="STEPS.md")
        self.post("mac", 2, "for you", to="@windows")
        write_tree(self.tree, {"stray.txt": b"x"})
        # the members the last pull left out: a WARN each
        charter_state.save_left_out("mb.windows", [charter.skipped_note(
            "big", "2.0 kB in 3 files, 1.0 kB over the limit of 1.0 kB and 10 files")],
            1000, 10)
        state = self.state("windows", "mb.windows")
        watch.first_look(membership.read_record("mb", "windows"), "mb.windows")
        looked = self.doc(state)
        self.assertEqual(len(looked["warnings"]), 1, looked["warnings"])
        self.assertEqual(sorted(looked["seen"]), ["debian", "mac"])
        os.remove(state)
        watch.watch_job("mb.windows", sync_args, 30, out=[].append, sleep=never,
                        run=lambda job, args: (0, None, None), rounds=0)
        self.assertEqual(self.doc(state), looked)

    def test_create_s_marks_nothing_in_a_member_s_folder(self):
        self.local_record()
        self.post("mac", 2, "JOIN")
        write_tree(self.tree, {"stray.txt": b"x"})
        marks = watch.first_look(membership.read_record("mb", "debian"), None, created=True)
        self.assertEqual(marks.doc(), snapshot.Marks().doc())
        looked = self.doc(self.state())
        self.assertEqual(sorted(looked["files"]), ["stray.txt"])
        self.assertEqual(looked["warnings"], [
            "stray.txt at the top isn't a writer's folder: clients leave it out"])
        # the JOIN is new to the first start; the top's file and warning are not
        watch.watch_dir(self.tree, "debian", 10, out=self.lines.append, sleep=never, rounds=1)
        lines = self.said()
        self.assertIn("to you: mac#2 — JOIN  (mac/RESULTS.md)", lines)
        self.assertNotIn("new stray.txt", lines)
        self.assertEqual(lines.count("WARN stray.txt at the top isn't a writer's folder: "
                                     "clients leave it out"), 1)

    def test_keep_keeps_a_usable_snapshot(self):
        self.local_record()
        record = membership.read_record("mb", "debian")
        watch.watch_dir(self.tree, "debian", 10, out=[].append, sleep=never, rounds=0)
        with open(self.state(), "rb") as f:
            before = f.read()
        self.post("mac", 2, "while away")
        self.assertIsNone(watch.first_look(record, None, keep=True))
        with open(self.state(), "rb") as f:
            self.assertEqual(f.read(), before)
        # one it can't use is replaced
        with open(self.state(), "w", encoding="utf-8") as f:
            f.write("{")
        self.assertTrue(watch.first_look(record, None, keep=True).has("mac", 2))
        self.assertIsNotNone(snapshot.load_snapshot(self.state(), self.tree, "debian")[0])

    def test_marked(self):
        self.local_record()
        self.post("mac", 2, "own")
        self.post("mac", 3, "not its folder's", name="zed")
        marks = watch.first_look(membership.read_record("mb", "debian"), None)
        found = entries.parse_file(os.path.join(self.tree, "mac", "RESULTS.md"))
        self.assertEqual([snapshot.marked(marks, "mac", e) for e in found], [True, True])
        self.post("mac", 4, "later")
        self.post("mac", 5, "later, not its folder's", name="zed")
        found = entries.parse_file(os.path.join(self.tree, "mac", "RESULTS.md"))
        self.assertEqual([snapshot.marked(marks, "mac", e) for e in found],
                         [True, True, False, False])

    def test_marks_noop_zero_preserves_doc_and_version(self):
        marks = snapshot.Marks()
        before = marks.doc()
        marks.raise_low("mac", 0)
        marks.add("mac", 0)
        self.assertEqual((marks.version, marks.doc()), (0, before))
        marks.raise_low("mac", 3)
        self.assertEqual(marks.version, 1)
        self.assertEqual(marks.doc()["seen"]["mac"], {"low": 3, "more": []})


if __name__ == "__main__":
    unittest.main()
