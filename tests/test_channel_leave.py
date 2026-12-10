"""vcharon leave and close: refusals, watcher locks, and membership cleanup."""

from __future__ import annotations

import json
import os
import shutil
import unittest
from unittest import mock

from vcharon import charter_state, client_env, entries, membership, platform, sync
from vcharon.channel_cmd import leave_cmd
from vcharon.mailbox import snapshot as snapshot_mod
from vcharon.mailbox import watch

from tests.util import (
    TEST_MACHINE_ID,
    ChannelCase,
    hold,
    read_tree,
    release,
    show_pid,
    take_in_child,
    write_tree,
)

OTHER_MACHINE = "fedcba9876543210fedcba9876543210"
# leave's fix for the leader, as written (before runnable)
LEADER_LEAVE_FIX = ("to leave, first offer the lead to a member (vcharon lead offer %s @NAME) "
                    "and wait until it takes it; or end the channel with CLOSED to @all after "
                    "every member's DONE, then a close; how: vcharon agent-guide end")
# a watcher's exit-12 line: another watcher, or a create, join, leave or close, holds its lock;
# here the holder is the test's own process, which wrote its PID
WATCHER_LOCKED = ("ERROR another watcher is running on this mailbox (%s.lock), or a create, "
                  "join, leave or close of this member (PID %d)")
# the fix line after it, for the membership's flags in channel game
WATCHER_LOCKED_FIX = ("  fix: the PID, if shown, holds the lock: this membership's watcher, or "
                      "its create, join, leave or close. Your watcher you still see: keep using "
                      "it. A command of yours: let it end. Not yours: ask your user. Your watcher "
                      "you lost: stop it, then start yours: vcharon unwatch game %s")


def watcher_locked(snapshot, flags):
    """A watcher's exit-12 lines, without their time, the test's own process holding the lock;
    the fix line's command as this box runs vcharon."""
    return [WATCHER_LOCKED % (snapshot, os.getpid()),
            client_env.runnable(WATCHER_LOCKED_FIX % flags)]


class LeaveCloseTest(ChannelCase):
    """leave and close: their refusals change nothing; their removal takes exactly the
    membership's own files on this box."""

    TEMPLATE = True

    def setUp(self):
        ChannelCase.setUp(self)
        self.from_template(self.two_members)

    def two_members(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # a second member on the same box, in the same channel, and its run's files
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        self.assertEqual(self.run_cli("sync", "game", "--role", "b")[0], 0)

    def box_files(self, box="mac"):
        return sorted(p for p in read_tree(self.homes[box]) if not p.startswith("logs/vcharon.log"))

    def everything(self):
        return self.box_files("mac"), self.box_files("laptop"), self.server_tree()

    def test_leave(self):
        # a watcher ran: its snapshot and lock, and a stop's request left by a stop that was
        # killed; the posts made the own folder's post lock
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        write_tree(self.homes["mac"], {os.path.relpath(snapshot, self.homes["mac"]): b"{}",
                                       os.path.relpath(snapshot, self.homes["mac"]) + ".lock":
                                       b"",
                                       os.path.relpath(snapshot, self.homes["mac"]) + ".stop":
                                       b""})
        post_lock = entries.lock_path(os.path.join(self.joined("game.mac-web"),
                                                   "mac-web"))
        self.assertTrue(os.path.isfile(post_lock))
        # a read that found the members' versions differing kept its note
        copy = os.path.join(self.joined("game.mac-web"), "laptop-ui", entries.MEMBER_FILE)
        entries.set_header(copy, os.path.dirname(copy), "laptop-ui", 1, "vcharon", "0.0.1")
        self.assertIn("vcharon versions differ", self.ok("read", "game"))
        self.assertTrue(os.path.isfile(charter_state.version_note_path("game.mac-web")))
        before = set(self.box_files())
        out = self.ok("leave", "game")
        self.assertIn("OK  left game", out)
        # the LEAVE entry reached the server before the removal
        results = entries.parse_file(os.path.join(self.root, "game", "mac-web",
                                                  "RESULTS.md"))
        self.assertIn("  posted LEAVE %s into RESULTS.md, to @laptop-ui\n" % results[-1].id, out)
        self.assertEqual([(e.title, e.to) for e in results],
                         [("JOIN", ("@laptop-ui",)), ("LEAVE", ("@laptop-ui",))])
        gone = sorted(before - set(self.box_files()))
        self.assertEqual(sorted(set(self.box_files()) - before), [])
        # exactly its own: the tree (which holds its copy of the other members' folders), the
        # section, the record, state, logs, locks
        self.assertTrue(all("mac-web-b" not in p for p in gone
                            if not p.startswith("joined/game.mac-web/")), gone)
        for path in ("channels.d/game.mac-web.ini", "state/channels/game.mac-web.json",
                     "state/game.mac-web.up.json", "state/game.mac-web.down.json",
                     "state/game.mac-web.up.lock", "logs/game.mac-web.up.log",
                     "joined/game.mac-web/", "state/mailbox-watch-game.mac-web.json",
                     "state/mailbox-watch-game.mac-web.json.lock",
                     "state/mailbox-watch-game.mac-web.json.stop",
                     "state/game.mac-web.version-note.json",
                     os.path.relpath(post_lock, self.homes["mac"]).replace(os.sep, "/")):
            self.assertIn(path, gone)
        # one line for each: the tree, and each file outside it
        removed = sorted(os.path.relpath(l[len("  removed "):], self.homes["mac"])
                         .replace(os.sep, "/") for l in out.splitlines()
                         if l.startswith("  removed "))
        self.assertEqual(removed, sorted(["joined/game.mac-web"] +
                                         [p for p in gone if not p.startswith("joined/")]))
        self.assertFalse(any(p.startswith("joined/game.mac-web/") for p in self.box_files()))
        # the second member is untouched and still runs
        for path in ("channels.d/game.mac-web-b.ini", "state/channels/game.mac-web-b.json",
                     "state/game.mac-web-b.up.json", "joined/game.mac-web-b/"):
            self.assertIn(path, self.box_files())
        self.assertEqual(self.run_cli("sync", "game", "--role", "b")[0], 0)
        # the server folder stays: the member's history, its name taken
        self.assertTrue(os.path.isdir(os.path.join(self.root, "game", "mac-web")))
        got, out, err = self.channel("leave", "game")
        self.assertEqual(got, 1)
        # only the role member is left from this project: it names the role (DESIGN, "Which
        # membership")
        self.assertEqual(err.splitlines()[:2], [
            "ERROR channel: you are in game from web only with a role",
            "  fix: pass --role b"])

    def test_refusals_change_nothing(self):
        # leave's: the leader, and a lock held
        locks = (membership.watcher_snapshot(None, "game.mac-web", "mac-web"),
                 os.path.join(self.homes["mac"], "state", "game.mac-web.down"))
        for lock in locks:
            open(lock + ".lock", "ab").close()
        self.use_box("laptop")
        lock = membership.watcher_snapshot(None, "game.laptop-ui", "laptop-ui") + ".lock"
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        open(lock, "ab").close()
        before = self.everything()
        got, _out, err = self.channel("leave", "game", "--project", "ui")
        self.assertEqual(got, 1)
        self.assertEqual(err.splitlines()[:2], [
            "ERROR channel: you lead game: hand the lead over, or close it",
            "  fix: " + client_env.runnable(LEADER_LEAVE_FIX % "game")])
        # text, never a close to run: that would skip CLOSED and the members' DONE
        self.assertNotIn("vcharon close", err)
        # its own watcher running: still close, not "stop the watcher", which would stop the
        # watcher of a channel it still leads
        child = hold(self, lock)
        got, _out, err = self.channel("leave", "game", "--project", "ui")
        self.assertEqual(got, 1)
        self.assertEqual(err.splitlines()[:2], [
            "ERROR channel: you lead game: hand the lead over, or close it",
            "  fix: " + client_env.runnable(LEADER_LEAVE_FIX % "game")])
        release(child)
        self.use_box("mac")
        # the watcher's lock names the watcher; a job's names a sync
        for held, text in zip(locks, ("your watcher of mac-web in game is running, or a create, "
                                      "join, leave or close of it (%s.lock is held)",
                                      "a sync of mac-web in game is running (%s.lock is held)")):
            with self.subTest(lock=held):
                child = hold(self, held + ".lock")
                self.assertEqual(self.refused("leave", "game"), "ERROR channel: " + text % held)
                release(child)
        # a holder that wrote its PID, as a watcher does: the line ends with it
        child, pid = take_in_child(locks[0])
        self.addCleanup(release, child)
        self.assertEqual(self.refused("leave", "game"), "ERROR channel: your watcher of mac-web "
                         "in game is running, or a create, join, leave or close of it (%s.lock is "
                         "held) (PID %d)" % (locks[0], pid))
        release(child)
        # close's: not the leader; its fix is text too (a member leaves after CLOSED)
        self.assertEqual(self.refusal("close", "game"),
                         ("ERROR channel: only the leader closes game, and that is laptop-ui",
                          client_env.runnable("members leave after the leader's CLOSED; how: "
                                            "vcharon agent-guide end")))
        self.use_box("laptop")
        # the watcher lock held: refused before anything on the server changes
        child = hold(self, lock)
        self.assertEqual(self.refusal("close", "game", "--project", "ui")[1],
                         client_env.runnable("stop the watcher with vcharon unwatch game "
                                           "--project ui (a create, join, leave or close: let "
                                           "it end), then run this again"))
        release(child)
        # another server than the record's
        os.environ["VCHARON_TEST_MACHINE_ID"] = OTHER_MACHINE
        self.assertEqual(self.refusal("close", "game", "--project", "ui"),
                         ("ERROR channel: fake-dest isn't the server game is on (its machine id "
                          "is %s, the record's %s, both hashed)"
                          % (client_env.shown_machine(OTHER_MACHINE),
                             client_env.shown_machine(TEST_MACHINE_ID)),
                          "check the alias"))
        self.assertNotIn(OTHER_MACHINE, self.refusal("close", "game", "--project", "ui")[0])
        os.environ["VCHARON_TEST_MACHINE_ID"] = TEST_MACHINE_ID
        # a second CHANNEL.md, then a stray file at the top: the server refuses
        write_tree(self.root, {"game/mac-web/CHANNEL.md": b"c"})
        self.assertEqual(self.refusal("close", "game", "--project", "ui"),
                         ("ERROR channel: game has 2 leaders at term 1 (laptop-ui/, mac-web/ "
                          "hold its charter)", "ask the user"))
        os.remove(os.path.join(self.root, "game", "mac-web", "CHANNEL.md"))
        write_tree(self.root, {"game/notes.md": b"n"})
        self.assertEqual(self.refusal("close", "game", "--project", "ui"),
                         ("ERROR channel: game holds notes.md at its top, not a member's folder",
                          "ask the user, and remove it first"))
        os.remove(os.path.join(self.root, "game", "notes.md"))
        self.assertEqual(self.everything(), before)

    def test_a_watcher_started_during_the_leave_exits_12(self):
        show_pid(self)
        # leave holds the watcher's lock to its end, through its sync; the lock file goes last
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        real = sync.sync_section
        started = []

        def run_sync(section, full=False, verbose=False, brief=False):
            lines = []
            started.append(watch.watch_job(section, ["game", "--project", "web"], 2,
                                           out=lines.append, sleep=lambda s: None,
                                           run=lambda job, sync_args: (0, None, None),
                                           rounds=1))
            started.append([line[len("2026-10-01 09:05:46 "):] for line in lines])
            return real(section, full=full, verbose=verbose, brief=brief)

        with mock.patch.object(sync, "sync_section", run_sync):
            out = self.ok("leave", "game")
        self.assertEqual(started, [12, watcher_locked(snapshot, "--project web")])
        self.assertEqual(out.splitlines()[-2:], ["  removed %s.lock" % snapshot, "OK  left game"])
        self.assertFalse(os.path.exists(snapshot + ".lock"))

    def test_paths_under_the_home_print_with_a_tilde(self):
        # agents quote these lines into channel entries: the home folder shows as ~
        show_pid(self)
        home = self.homes["mac"]
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        real = sync.sync_section
        started = []

        def run_sync(section, full=False, verbose=False, brief=False):
            lines = []
            watch.watch_job(section, ["game", "--project", "web"], 2, out=lines.append,
                            sleep=lambda s: None, run=lambda job, sync_args: (0, None, None),
                            rounds=1)
            started.extend(lines)
            return real(section, full=full, verbose=verbose, brief=brief)

        with mock.patch.object(sync, "sync_section", run_sync), \
                mock.patch.object(platform, "home", return_value=home):
            out = self.ok("leave", "game")
        short = "~" + snapshot[len(home):] + ".lock"
        self.assertIn("ERROR another watcher is running on this mailbox (%s), or a create, "
                      "join, leave or close of this member (PID %d)" % (short, os.getpid()),
                      [line[len("2026-10-01 09:05:46 "):] for line in started])
        removed = [line for line in out.splitlines() if line.startswith("  removed ")]
        self.assertIn("  removed %s" % short, removed)
        self.assertIn("  removed ~%sjoined%sgame.mac-web" % (os.sep, os.sep), removed)
        self.assertTrue(all(line.startswith("  removed ~" + os.sep) for line in removed),
                        removed)

    def test_a_refusal_prints_the_home_as_a_tilde(self):
        # the ERROR line and its log line show the home as ~; the log keeps the path whole
        home = self.homes["mac"]
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        child = hold(self, snapshot + ".lock")
        with mock.patch.object(platform, "home", return_value=home):
            got, _out, err = self.channel("leave", "game")
        release(child)
        self.assertEqual(got, 1, err)
        lines = err.splitlines()
        self.assertEqual(lines[0], "ERROR channel: your watcher of mac-web in game is running, "
                         "or a create, join, leave or close of it (~%s.lock is held)"
                         % snapshot[len(home):])
        log = os.path.join(home, "logs", "vcharon.log")
        self.assertIn("  log: ~%s" % log[len(home):], lines)
        with open(log, encoding="utf-8") as f:
            self.assertIn("(%s.lock is held)" % snapshot, f.read())

    def test_a_lock_file_that_wont_go_doesnt_fail_the_leave(self):
        # on Windows a watcher opening the lock file at that instant makes its delete fail
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        real = os.unlink

        def unlink(path, *a, **kw):
            if path == snapshot + ".lock":
                raise PermissionError(13, "in use", path)
            return real(path, *a, **kw)

        with mock.patch.object(os, "unlink", unlink):
            out = self.ok("leave", "game")
        self.assertEqual(out.splitlines()[-1], "OK  left game")
        self.assertNotIn("  removed %s.lock" % snapshot, out.splitlines())
        self.assertTrue(os.path.exists(snapshot + ".lock"))

    def test_a_failed_leave_releases_the_watcher_lock(self):
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 4):
            code, _out, _err = self.channel("leave", "game")
        self.assertEqual(code, 4)
        lk = snapshot_mod.take_lock(snapshot)
        self.assertIsNotNone(lk)
        lk.release()

    def test_close_holds_the_watcher_lock(self):
        self.use_box("laptop")
        snapshot = membership.watcher_snapshot(None, "game.laptop-ui", "laptop-ui")
        real = leave_cmd._told_closed
        tries = []

        def told_closed(*a):
            # mid-close, just before the removal (the listing comes first: a former leader is
            # refused by it, not told to stop its watcher): a watcher's start finds the lock held
            tries.append(snapshot_mod.take_lock(snapshot))
            return real(*a)

        with mock.patch.object(leave_cmd, "_told_closed", told_closed):
            out = self.ok("close", "game", "--project", "ui")
        self.assertEqual(tries, [None])
        self.assertIn("  removed %s.lock" % snapshot, out.splitlines())
        self.assertFalse(os.path.exists(snapshot + ".lock"))

    def test_leave_after_the_channel_is_gone(self):
        # a post running in the own folder: its lock isn't taken from under it (a leave posts
        # no LEAVE once the channel is gone)
        post_lock = entries.lock_path(os.path.join(self.joined("game.mac-web"),
                                                   "mac-web"))
        holder = hold(self, post_lock)
        shutil.rmtree(os.path.join(self.root, "game"))
        out = self.ok("leave", "game")
        self.assertNotIn("  removed %s" % post_lock, out.splitlines())
        self.assertTrue(os.path.isfile(post_lock))
        # the lock's checks are done; Windows refuses to read a locked file, and read_tree
        # below reads every file
        release(holder)
        self.assertFalse(os.path.exists(self.joined("game.mac-web")))
        self.assertIn("  note    game is gone on the server", out)
        self.assertNotIn("channels.d/game.mac-web.ini", self.box_files())
        self.assertFalse(os.path.exists(os.path.join(self.root, "game")))
        # what the guide's end topic tells an agent: nothing of the channel stays here
        # this box's other membership of game is named, since it stays
        self.assertEqual(out.splitlines()[-2:], [
            "  note    nothing of game as mac-web is left on this machine; still here: mac-web-b "
            "(leave each on its own)", "OK  left game"])
        # (this box's other membership, mac-web-b, stays)
        self.assertEqual([p for p in self.box_files() if "game.mac-web" in p
                          and "game.mac-web-b" not in p], [])

    def test_close(self):
        self.use_box("laptop")
        # a CLOSED to one member only isn't the end the members' watchers see
        own = os.path.join(self.joined("game.laptop-ui"), "laptop-ui")
        entries.post(os.path.join(own, "RESULTS.md"), own, "laptop-ui", "CLOSED", ["@mac-web"])
        out = self.ok("close", "game", "--project", "ui")
        self.assertIn("OK  closed game", out)
        # the members weren't told: a note after the closed line, the close done all the same
        lines = out.splitlines()
        self.assertEqual(lines[2], client_env.runnable(leave_cmd.CLOSE_UNTOLD_NOTE % "game"))
        self.assertTrue(lines[1].startswith("  closed game: "), lines[1])
        # close says it too; the laptop box has no other membership of game
        self.assertIn("  note    nothing of game as laptop-ui is left on this machine",
                      out.splitlines())
        self.assertEqual(os.listdir(self.root), [])
        self.assertFalse(any("game.laptop-ui" in p for p in self.box_files("laptop")),
                         self.box_files("laptop"))
        # a member's post and run make no channel again: up never creates
        self.use_box("mac")
        own = os.path.join(self.joined("game.mac-web"), "mac-web")
        entries.post(os.path.join(own, "RESULTS.md"), own, "mac-web", "late", ["@laptop-ui"],
                     body="x")
        code, out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 1)
        self.assertEqual(os.listdir(self.root), [])
        fixes = [l for l in err.splitlines() if l.startswith("  fix: ")]
        # the leave command as this box runs vcharon
        self.assertEqual(fixes, ["  fix: " + client_env.runnable(
            "the channel is closed, or your folder in it is gone: in a work channel with no "
            "CLOSED, ask your user first (vcharon agent-guide end); then run: vcharon leave game "
            "--project web")] * 2)
        self.assertNotIn("create it", err)
        # its sign to leave
        out = self.ok("leave", "game")
        self.assertIn("game is gone on the server", out)
        self.assertEqual(os.listdir(self.root), [])

    def test_close_of_a_server_led_channel(self):
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        self.assertEqual(self.refusal("leave", "docs", "--project", "d"),
                         ("ERROR channel: you lead docs: hand the lead over, or close it",
                          client_env.runnable(LEADER_LEAVE_FIX % "docs")))
        # its watcher ran (server mode, keyed by the channel folder) and it posted
        snapshot = membership.watcher_snapshot(None, "docs.linux-d", "linux-d",
                                                os.path.join(self.root, "docs"))
        write_tree(self.homes["linux"], {os.path.relpath(snapshot, self.homes["linux"]): b"{}",
                                        os.path.relpath(snapshot, self.homes["linux"]) + ".lock":
                                        b""})
        own = os.path.join(self.root, "docs", "linux-d")
        entries.post(os.path.join(own, "STEPS.md"), own, "linux-d", "steps", ["@all"])
        entries.post(os.path.join(own, "RESULTS.md"), own, "linux-d", "CLOSED", ["@all"])
        post_lock = entries.lock_path(own)
        out = self.ok("close", "docs", "--project", "d")
        self.assertIn("OK  closed docs", out)
        # its CLOSED to @all told the members: no note
        self.assertNotIn("posted no CLOSED", out)
        self.assertEqual(sorted(os.listdir(self.root)), ["game"])
        record = os.path.join(self.homes["linux"], "state", "channels", "docs.linux-d.json")
        for path in (record, snapshot, snapshot + ".lock", post_lock):
            self.assertFalse(os.path.exists(path), path)
            self.assertIn("  removed %s" % path, out.splitlines())
        # the client-id file stays: it's this machine's, not the channel's
        self.assertEqual(sorted(os.listdir(os.path.join(self.homes["linux"], "state"))),
                         ["channels", "client-id"])

    def test_close_of_a_server_led_channel_without_closed(self):
        # a local leader's folder goes with the channel: close reads it before the removal
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        own = os.path.join(self.root, "docs", "linux-d")
        entries.post(os.path.join(own, "STEPS.md"), own, "linux-d", "steps", ["@all"])
        lines = self.ok("close", "docs", "--project", "d").splitlines()
        self.assertTrue(lines[1].startswith("  closed docs: "), lines[1])
        self.assertEqual(lines[2], client_env.runnable(leave_cmd.CLOSE_UNTOLD_NOTE % "docs"))

    def test_close_with_missing_channel_md_reports_no_leader(self):
        self.lead("docs", where=("--local",), box="linux", project="d")
        os.remove(os.path.join(self.root, "docs", "linux-d", "CHANNEL.md"))
        self.use_box("linux")
        line, fix = self.refusal("close", "docs", "--project", "d")
        self.assertEqual(line, "ERROR channel: docs has no leader (no member's folder holds "
                         "CHANNEL.md)")
        self.assertEqual(fix, "ask the user")


class LeaderOnlyTest(ChannelCase):
    """leave and close with only the leader made: LeaveCloseTest's members aren't needed."""

    def test_local_leave_after_the_channel_is_gone(self):
        # a local member: its server is this machine, not "the server"
        self.lead()
        self.use_box("linux")
        self.ok("join", "game", "--local", "--project", "x")
        shutil.rmtree(os.path.join(self.root, "game"))
        out = self.ok("leave", "game", "--project", "x")
        self.assertIn("  note    game is gone on this machine", out.splitlines())
        self.assertNotIn("on the server", out)
        self.assertFalse(os.path.exists(os.path.join(self.homes["linux"], "state", "channels",
                                                     "game.linux-x.json")))

    def test_close_after_the_channel_is_gone(self):
        for where in (("--server", "fake-dest"), ("--local",)):
            with self.subTest(where=where):
                self.lead(where=where)
                self.use_box("laptop")
                shutil.rmtree(os.path.join(self.root, "game"))
                out = self.ok("close", "game", "--project", "ui")
                lines = out.splitlines()
                self.assertIn("  note    there is no channel game", lines)
                self.assertIn("  note    nothing of game as laptop-ui is left on this machine",
                              lines)
                self.assertEqual(lines[-1], "OK  closed game")
                self.assertEqual([p for p in read_tree(self.homes["laptop"])
                                  if "game.laptop-ui" in p], [])
                self.assertEqual(os.listdir(self.root), [])
                self.use_box("mac")

    def test_a_leader_whose_box_lost_its_record(self):
        self.lead()
        self.use_box("laptop")
        os.remove(os.path.join(self.homes["laptop"], "state", "channels", "game.laptop-ui.json"))
        self.ok("join", "game", "--server", "fake-dest", "--project", "ui", "--rejoin")
        self.assertEqual(self.record("game.laptop-ui")["leader"], "laptop-ui")
        self.ok("close", "game", "--project", "ui")
        self.assertEqual(os.listdir(self.root), [])


class LeaveCloseJsonTest(ChannelCase):
    """leave --json and close --json: schema-1 payloads, gone channels, sync failure partial
    JSON, and whole paths in removed."""

    KEYS = ("action", "channel", "deleted", "leave_entry_id", "name", "notes", "ok", "removed",
            "schema", "synced")

    def test_local_leave_and_close_json(self):
        self.lead("loc", where=("--local",), box="laptop", project="ui")
        self.use_box("mac")
        self.ok("join", "loc", "--local")
        code, out, err = self.run_cli("leave", "loc", "--json", "-v")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual(sorted(doc), list(self.KEYS))
        self.assertEqual((doc["schema"], doc["ok"], doc["action"], doc["channel"], doc["name"],
                          doc["synced"], doc["deleted"]),
                         (1, True, "leave", "loc", "mac-web", None, None))
        self.assertTrue(doc["leave_entry_id"].startswith("mac-web#"))
        self.assertTrue(any(p.endswith("loc.mac-web.json") for p in doc["removed"]))
        self.use_box("laptop")
        code, out, err = self.run_cli("close", "loc", "--project", "ui", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual(sorted(doc), list(self.KEYS))
        self.assertEqual((doc["schema"], doc["ok"], doc["action"], doc["channel"], doc["name"],
                          doc["leave_entry_id"], doc["synced"]),
                         (1, True, "close", "loc", "laptop-ui", None, None))
        self.assertIsInstance(doc["deleted"], int)
        self.assertGreater(doc["deleted"], 0)
        self.assertTrue(any("CLOSED" in n for n in doc["notes"]))

    def test_remote_leave_sync_failure_and_gone_json(self):
        self.lead()
        self.use_box("mac")
        self.ok("join", "game", "--server", "fake-dest")
        # real sync_section(..., quiet=True) failure: fail ssh only when sync runs (after list)
        real_sync = sync.sync_section

        def fail_sync(*a, **kw):
            os.environ["FAKE_SSH_EXIT"] = "255"
            os.environ["FAKE_SSH_STDERR"] = "Connection reset by peer\n"
            try:
                return real_sync(*a, **kw)
            finally:
                del os.environ["FAKE_SSH_EXIT"], os.environ["FAKE_SSH_STDERR"]

        with mock.patch.object(sync, "sync_section", side_effect=fail_sync):
            code, out, err = self.run_cli("leave", "game", "--json")
        self.assertEqual((code, err), (4, ""))
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["error"], doc["action"], doc["channel"],
                          doc["name"], doc["synced"], doc["removed"]),
                         (1, False, "connect", "leave", "game", "mac-web", False, []))
        self.assertTrue(doc["leave_entry_id"].startswith("mac-web#"))
        self.assertTrue(doc["message"])
        self.assertTrue(doc["fix"])
        # retry succeeds without posting a second LEAVE
        code, out, err = self.run_cli("leave", "game", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["ok"], doc["synced"], doc["leave_entry_id"]), (True, True, None))
        self.assertTrue(doc["removed"])
        # leave on a gone channel: leave_entry_id and synced are null, notes explain it
        self.use_box("pc")
        self.ok("join", "game", "--local", "--project", "api")
        shutil.rmtree(os.path.join(self.root, "game"))
        code, out, err = self.run_cli("leave", "game", "--project", "api", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["ok"], doc["action"], doc["leave_entry_id"], doc["synced"]),
                         (True, "leave", None, None))
        self.assertTrue(any("game is gone" in n for n in doc["notes"]))
        # close when channel is already gone: deleted is null, notes explain it
        self.use_box("laptop")
        code, out, err = self.run_cli("close", "game", "--project", "ui", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["ok"], doc["action"], doc["deleted"]), (True, "close", None))
        self.assertTrue(any("there is no channel game" in n for n in doc["notes"]))
        # close lobby --yes --json deletes the lobby
        self.ok("join", "lobby", "--local", "--project", "ui")
        code, out, err = self.run_cli("close", "lobby", "--yes", "--project", "ui", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["action"], doc["channel"],
                          doc["leave_entry_id"], doc["synced"]),
                         (1, True, "close", "lobby", None, None))
        self.assertGreater(doc["deleted"], 0)


if __name__ == "__main__":
    unittest.main()
