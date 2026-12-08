"""Last-watched stamps, quiet repeat rounds, and live watcher/--once child processes."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

from vcharon import channels, charter_state, plan, remote, run, ssh, state, sync
from vcharon.proto import VCharonError

from tests import util
from tests.util import (
    CAN_SYMLINK,
    FAKE_SSH,
    VCHARON_DIR,
    Between,
    ChannelCase,
    read_tree,
    write_tree,
)


class SeenTest(ChannelCase):
    """The members' last-watched stamps: seen/<channel>/<member> beside the root, stamped by a
    watcher's pull, its age back in the down's plan reply, kept on the client and shown by
    whoami C; swept with the channel."""

    def seen(self, *parts):
        return os.path.join(self.home, "seen", *parts)

    def test_stamp_and_list(self):
        write_tree(self.root, {"game/a/": None, "game/b/": None})
        self.assertTrue(channels.stamp_seen(self.root, "game", "a", "stream 2", now=1000))
        path = self.seen("game", "a")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"stream 2\n")
        self.assertEqual(os.stat(path).st_mtime, 1000)
        # under SEEN_EVERY: no write; at it: the time, set as given
        self.assertFalse(channels.stamp_seen(self.root, "game", "a", "stream 2", now=1029))
        self.assertEqual(os.stat(path).st_mtime, 1000)
        self.assertTrue(channels.stamp_seen(self.root, "game", "a", "stream 2", now=1030))
        self.assertEqual(os.stat(path).st_mtime, 1030)
        # a clock set back writes it again
        self.assertTrue(channels.stamp_seen(self.root, "game", "a", "stream 2", now=900))
        # another pace is written at once
        self.assertTrue(channels.stamp_seen(self.root, "game", "a", "run 30", now=901))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"run 30\n")
        # a stamp of a name with no member folder, and stray files, are left out
        write_tree(self.home, {"seen/game/zz": b"local 10\n", "seen/game/b": b"what\n",
                               "seen/game/.x.tmp": b"run 30\n"})
        self.assertEqual(channels.list_seen(self.root, "game", now=961), {"a": [60, "run 30"]})
        self.assertEqual(channels.list_seen(self.root, "nope"), {})
        # no channel folder: no stamp, nothing made
        self.assertFalse(channels.stamp_seen(self.root, "nope", "a", "run 30"))
        self.assertFalse(os.path.exists(self.seen("nope")))
        for pace in ("walk 2", "run 0", "run 86401", "run 2 ", ""):
            with self.subTest(pace=pace), self.assertRaises(VCharonError):
                channels.stamp_seen(self.root, "game", "a", pace)
        with self.assertRaises(VCharonError):
            channels.stamp_seen(self.root, "..", "a", "run 30")

    def test_a_close_between_the_check_and_the_mkdir(self):
        # the channel goes after the stamp saw it: the seen/<channel>/ it made goes too
        write_tree(self.root, {"game/a/": None})
        real = channels._mkdir

        def mkdir(path):
            made = real(path)
            if path == self.seen("game"):
                shutil.rmtree(os.path.join(self.root, "game"))
            return made

        with mock.patch.object(channels, "_mkdir", mkdir):
            self.assertFalse(channels.stamp_seen(self.root, "game", "a", "run 30"))
        self.assertEqual(os.listdir(self.seen()), [])

    def test_swept_with_the_channel(self):
        write_tree(self.home, {"seen/old/a": b"run 30\n",
                               # not what a stamp makes: left
                               "seen/odd/a/x": b"", "seen/big/a": b"x" * 100,
                               "seen/game/c": b"run 30\n", "seen/game/a": b"run 30\n"})
        write_tree(self.root, {"game/a/MEMBER.md": b"m"})
        # a claim sweeps, and a new member's name loses an earlier member's stamp
        channels.claim(self.root, "game", "c", False)
        channels.claim(self.root, "game", "a", False)
        self.assertEqual(sorted(read_tree(self.seen())),
                         ["big/", "big/a", "game/", "game/a", "odd/", "odd/a/", "odd/a/x"])
        # a failed create's undo (release)
        write_tree(self.root, {"solo/lead/MEMBER.md": b"m"})
        write_tree(self.home, {"seen/solo/lead": b"run 30\n"})
        self.assertEqual(channels.release(self.root, "solo", "lead"), {"removed": True})
        self.assertFalse(os.path.exists(self.seen("solo")))
        # a close
        write_tree(self.root, {"docs/lead/CHANNEL.md": b"c"})
        write_tree(self.home, {"seen/docs/lead": b"local 10\n"})
        channels.remove(self.root, "docs", "lead")
        self.assertFalse(os.path.exists(self.seen("docs")))
        self.assertTrue(os.path.exists(self.seen("game", "a")))

    def test_a_join_drops_its_own_stamp(self):
        # this machine's join of its own folder holds its watcher lock, so no watcher of it
        # runs: a stamp from before a leave would read "here" after the rejoin
        self.ok("join", "lobby", "--server", "fake-dest")
        channels.stamp_seen(self.root, "lobby", "mac-web", "stream 2")
        self.ok("leave", "lobby")
        self.assertTrue(os.path.exists(self.seen("lobby", "mac-web")))
        self.assertIn("took back lobby/mac-web", self.ok("join", "lobby", "--server", "fake-dest"))
        self.assertFalse(os.path.exists(self.seen("lobby", "mac-web")))
        # another machine's claim of the folder (refused by the join after it) leaves it
        channels.stamp_seen(self.root, "lobby", "mac-web", "stream 2")
        got = channels.claim(self.root, "lobby", "mac-web", False, claimer="0" * 16)
        self.assertNotEqual(got["claimer"], "0" * 16)
        self.assertTrue(os.path.exists(self.seen("lobby", "mac-web")))
        # the helper takes the claimer as an optional argument
        s = self.session()
        s.open()
        got = s.call("channel.claim", {"channel": "lobby", "name": "mac-web", "create": False,
                                       "claimer": got["claimer"]})
        self.assertTrue(got["existed"])
        self.assertFalse(os.path.exists(self.seen("lobby", "mac-web")))

    def plan(self, s, path, **more):
        args = {"plugin": "path", "options": {"path": path, "mailbox_me": "a", "prune": "yes",
                                              "allow_empty": "yes"},
                "state": {}, "full": False}
        args.update(more)
        got = s.call("source.plan", args)
        remote.reset(s)
        return got

    def test_the_helper_stamps_a_watchers_pull_only(self):
        write_tree(self.root, {"game/a/MEMBER.md": b"m", "game/b/MEMBER.md": b"m"})
        s = self.session()
        s.open()
        game = os.path.join(self.root, "game")
        # a pull without watch: the ages, no stamp
        got = self.plan(s, game)
        self.assertEqual(got["seen"], {})
        self.assertNotIn("seen_error", got)
        self.assertFalse(os.path.exists(self.seen()))
        got = self.plan(s, game, watch="stream 2")
        self.assertEqual(got["seen"], {"a": [0, "stream 2"]})
        with open(self.seen("game", "a"), "rb") as f:
            self.assertEqual(f.read(), b"stream 2\n")
        # the rest of the reply is the plan: from_json refuses a key it doesn't know
        with self.assertRaises(VCharonError):
            plan.from_json(dict(got))
        p = plan.from_json({k: v for k, v in got.items() if k != "seen"})
        self.assertEqual(sorted(e.path for e in p.entries), ["b", "b/MEMBER.md"])
        # a folder that isn't a channel in the root: nothing
        write_tree(self.tmp, {"other/a/x": b"x"})
        self.assertNotIn("seen", self.plan(s, os.path.join(self.tmp, "other"),
                                           watch="stream 2"))
        # a stamp that fails never fails the plan
        shutil.rmtree(self.seen())
        with open(self.seen(), "wb") as f:
            f.write(b"a file")
        got = self.plan(s, game, watch="run 30")
        self.assertIn("stamping a: ", got["seen_error"])
        self.assertEqual(got["seen"], {})
        self.assertIn("entries", got)
        # a pace in another shape: refused, as any malformed call
        with self.assertRaises(VCharonError) as cm:
            s.call("source.plan", {"plugin": "path", "options": {"path": game},
                                   "state": {}, "full": False, "watch": "fast"})
        self.assertEqual(cm.exception.code, "protocol")

    def test_seen_only_when_it_changed_or_was_asked(self):
        write_tree(self.root, {"game/a/MEMBER.md": b"m", "game/b/MEMBER.md": b"m"})
        s = self.session()
        s.open()
        game = os.path.join(self.root, "game")
        # the session's first plan of the channel brings them
        self.assertEqual(self.plan(s, game, watch="stream 2")["seen"], {"a": [0, "stream 2"]})
        # the same members and paces: only the ages could have moved, so none
        got = self.plan(s, game, watch="stream 2")
        self.assertNotIn("seen", got)
        self.assertIn("entries", got)
        # asked for, as the client does when its copy is due
        self.assertEqual(self.plan(s, game, watch="stream 2", want_seen=True)["seen"],
                         {"a": [0, "stream 2"]})
        self.assertNotIn("seen", self.plan(s, game, want_seen=False))
        # a new member's stamp
        channels.stamp_seen(self.root, "game", "b", "local 10")
        self.assertEqual(sorted(self.plan(s, game, watch="stream 2")["seen"]), ["a", "b"])
        self.assertNotIn("seen", self.plan(s, game, watch="stream 2"))
        # a pace changed
        self.assertEqual(self.plan(s, game, watch="run 30")["seen"]["a"], [0, "run 30"])
        # a stamp gone
        channels.drop_seen(self.root, "game", "b")
        self.assertEqual(self.plan(s, game, watch="run 30")["seen"], {"a": [0, "run 30"]})
        self.assertNotIn("seen", self.plan(s, game, watch="run 30"))
        # a new session's first plan
        other = self.session()
        other.open()
        self.assertEqual(self.plan(other, game, watch="run 30")["seen"], {"a": [0, "run 30"]})

    def test_the_client_asks_for_seen_when_its_copy_is_due(self):
        section = "game.mac-web"
        session = mock.Mock(seen_at={})
        # the session's first plan of the section
        self.assertEqual(sync._down_args(True, session, section), {"want_seen": True})
        self.assertIsNone(sync._down_args(False, session, None))
        now = time.monotonic()
        session.seen_at[section] = now
        self.assertIsNone(sync._down_args(True, session, section))
        # SEEN_SAVE_EVERY since they came, and no copy: asked
        session.seen_at[section] = now - charter_state.SEEN_SAVE_EVERY
        self.assertEqual(sync._down_args(True, session, section), {"want_seen": True})
        # a copy written since then (by another sync): not yet
        charter_state.save_seen(section, {"a": [0, "stream 2"]}, time.time())
        self.assertIsNone(sync._down_args(True, session, section))
        with mock.patch.dict(os.environ, {channels.WATCH_ENV: "stream 2"}):
            self.assertEqual(sync._down_args(True, session, section), {"watch": "stream 2"})
        # once it is as old
        old = time.time() - charter_state.SEEN_SAVE_EVERY
        os.utime(charter_state.seen_path(section), (old, old))
        self.assertEqual(sync._down_args(True, session, section), {"want_seen": True})

    def test_a_watchers_sync_and_whoami(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # a sync by hand stamps nothing, but brings the ages (none yet)
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        self.assertFalse(os.path.exists(self.seen("game")))
        with open(charter_state.seen_path("game.mac-web"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"members": {}})
        # a watcher's child: its environment carries the pace
        with mock.patch.dict(os.environ, {channels.WATCH_ENV: "stream 2"}):
            self.assertEqual(self.run_cli("sync", "game")[0], 0)
        with open(self.seen("game", "mac-web"), "rb") as f:
            self.assertEqual(f.read(), b"stream 2\n")
        # a pace in another shape is no watcher's: nothing stamped
        os.environ[channels.WATCH_ENV] = "fast"
        self.addCleanup(os.environ.pop, channels.WATCH_ENV, None)
        self.use_box("laptop")
        self.assertEqual(self.run_cli("sync", "game", "--project", "ui")[0], 0)
        self.assertEqual(os.listdir(self.seen("game")), ["mac-web"])
        self.use_box("mac")
        doc = json.loads(self.run_cli("whoami", "game", "--json")[1])
        got = {m["name"]: (m["watched"] is not None, m["watch_every"]) for m in doc["members"]}
        self.assertEqual(got, {"laptop-ui": (False, None), "mac-web": (True, 2)})
        self.assertNotIn("vcharon", doc["members"][0])
        lines = self.run_cli("whoami", "game")[1].splitlines()
        self.assertRegex(lines[-1], r"\A    mac-web \(you\)  .*  watched \d+ s ago "
                                    r"\(every 2 s\)\Z")
        self.assertTrue(lines[-2].endswith("  watched -"), lines[-2])
        # read --json carries them too
        doc = json.loads(self.run_cli("read", "game", "--json")[1])
        got = {m["name"]: (m["watched"] is not None, m["watch_every"])
               for m in doc["member_info"]}
        self.assertEqual(got, {"laptop-ui": (False, None), "mac-web": (True, 2)})
        # leave removes the kept ages with the membership's other files
        self.ok("leave", "game")
        self.assertFalse(os.path.exists(charter_state.seen_path("game.mac-web")))

    def test_a_servers_failed_stamp_is_logged(self):
        # only logged: the down log is the one place it shows
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        os.makedirs(os.path.dirname(self.seen()), exist_ok=True)
        with open(self.seen(), "wb") as f:
            f.write(b"a file")
        with mock.patch.dict(os.environ, {channels.WATCH_ENV: "stream 2"}):
            code, out, err = self.run_cli("sync", "game")
        self.assertEqual((code, err), (0, ""), out)
        with open(os.path.join(os.environ["VCHARON_HOME"], "logs", "game.mac-web.down.log"),
                  encoding="utf-8") as f:
            self.assertRegex(f.read(), r"  warn  the server couldn't give the members' "
                                       r"last-watched times: stamping mac-web: ")


class QuietRoundsTest(ChannelCase):
    """A remote member's sync --repeat rounds in this process: when the down asks for the
    members' ages, what a failed round does to them, and a member folder over the limits
    (DESIGN, "Calls")."""

    def rounds(self, *between, fail=None):
        """sync game --repeat 1 as a watcher's child, with the actions between its rounds:
        (its stdout's words, for each source.plan (want_seen sent, seen back, state_ref
        back)). The actions get the session as an argument. fail: a list; a round whose
        plan comes while it holds an item takes one and fails after the plan."""
        plans = []
        sessions = []
        real = ssh.Session.call

        def call(session, fn, args=None, **kw):
            sessions[:] = [session]
            result = real(session, fn, args, **kw)
            if fn == "source.plan":
                plans.append(("want_seen" in args, "seen" in result, "state_ref" in result))
            return result

        real_log_plan = run.Engine._log_plan

        def log_plan(eng, p):
            if fail and eng.source_side.end == "remote":
                fail.pop()
                raise VCharonError("vanished", "a file went between the plan and the send")
            return real_log_plan(eng, p)

        actions = [lambda f=f: f(sessions[0]) for f in between]
        with mock.patch.object(ssh.Session, "call", call), \
                mock.patch.object(run.Engine, "_log_plan", log_plan), \
                mock.patch.object(sync, "_watch_stdin", lambda ended: None), \
                mock.patch.object(sync, "_wait_or_end", Between(*actions)), \
                mock.patch.dict(os.environ, {channels.WATCH_ENV: "stream 2"}):
            code, out, err = self.run_cli("sync", "game", "--repeat", "1")
        self.assertEqual(code, 0, out + err)
        return out.split(), plans

    def copy(self):
        """The members in this box's copy of the ages."""
        with open(charter_state.seen_path("game.mac-web"), encoding="utf-8") as f:
            return sorted(json.load(f)["members"])

    def test_when_the_down_asks_for_the_ages(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")

        def due(session):
            # SEEN_SAVE_EVERY since the ages came, and the copy as old
            session.seen_at["game.mac-web"] -= charter_state.SEEN_SAVE_EVERY
            old = time.time() - charter_state.SEEN_SAVE_EVERY
            os.utime(charter_state.seen_path("game.mac-web"), (old, old))

        _, plans = self.rounds(lambda session: None, due)
        # asked at the session's first plan; not while the copy is fresh; again once due
        self.assertEqual([p[:2] for p in plans], [(True, True), (False, False), (True, True)])

    def test_a_failed_round_doesnt_hold_back_a_new_member(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        fail = []
        copies = []

        def stamp(session):
            copies.append(self.copy())
            channels.stamp_seen(self.root, "game", "laptop-ui", "stream 2")
            fail.append(1)

        words, plans = self.rounds(stamp, lambda session: copies.append(self.copy()),
                                   fail=fail)
        self.assertIn("vanished:", words)
        # the failed round got the new member's stamp and kept none of it; the next one asks
        self.assertEqual([p[:2] for p in plans], [(True, True), (False, True), (True, True)])
        self.assertEqual(copies, [["mac-web"], ["mac-web"]])
        self.assertEqual(self.copy(), ["laptop-ui", "mac-web"])

    def test_a_folder_over_the_limits_settles_by_reference(self):
        self.use_box("laptop")
        self.ok("create", "game", "--server", "fake-dest", "--project", "ui", "--max-files", "10")
        self.use_box("win")
        self.ok("join", "game", "--server", "fake-dest", "--project", "api")
        self.use_box("mac")
        self.ok("join", "game", "--server", "fake-dest")
        orders = []

        def order():
            with open(state.path("game.mac-web.down"), "rb") as f:
                orders.append(list(json.loads(f.read())["source"]["sent"]))

        def over(session):
            order()
            write_tree(self.root, {"game/laptop-ui/n%d.md" % i: b"x" for i in range(12)})

        _, plans = self.rounds(over, lambda session: order(), lambda session: order())
        order()
        # its entries kept, moved to the end: written once, then by reference again
        laptop = [p for p in orders[0] if p.startswith("laptop-ui")]
        self.assertEqual(orders[1], [p for p in orders[0] if p not in laptop] + laptop)
        self.assertEqual(orders[1:], [orders[1]] * 3)
        # the state came back by reference, then whole in the round that left it out, then
        # by reference again
        self.assertEqual([p[2] for p in plans], [True, False, True, True])


class SeenRoundsTest(ChannelCase):
    """The stamps across a watcher's sync --repeat rounds, in a real child over the fake ssh,
    and a seen/ that is a link."""

    def seen(self, *parts):
        return os.path.join(self.home, "seen", *parts)

    def down_log(self):
        try:
            with open(os.path.join(os.environ["VCHARON_HOME"], "logs", "game.mac-web.down.log"),
                      encoding="utf-8") as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def test_each_round_of_one_session_stamps_quietly(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        code = ("import sys\n"
                "sys.path.insert(0, %r)\n"
                "from vcharon import cli, ssh\n"
                "ssh.ssh_prefix = lambda settings: [sys.executable, %r]\n"
                "sys.exit(cli.main(sys.argv[1:]))\n" % (VCHARON_DIR, FAKE_SSH))
        env = dict(os.environ, **{channels.WATCH_ENV: "stream 2"})
        child = subprocess.Popen([sys.executable, "-c", code, "sync", "game", "--repeat", "1"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=env)
        stamp = self.seen("game", "mac-web")
        try:
            # round 0 pulls the channel; round 1 has nothing to do
            rounds = [util.readline(child.stdout) for _ in range(2)]
            self.assertEqual([r.rstrip(b"\r\n") for r in rounds], [b"ROUND 0"] * 2)
            with open(stamp, "rb") as f:
                self.assertEqual(f.read(), b"stream 2\n")
            logged = self.down_log()
            # a control: the round that pulled logged
            self.assertTrue(any("saved the state of game.mac-web.down" in line
                                for line in logged), logged)
            # an old stamp: a later round of the same session writes the time again
            old = time.time() - 100
            os.utime(stamp, (old, old))
            rounds = [util.readline(child.stdout) for _ in range(2)]
            self.assertEqual([r.rstrip(b"\r\n") for r in rounds], [b"ROUND 0"] * 2)
            self.assertGreater(os.stat(stamp).st_mtime, old + 90)
            # the stamp isn't a change: those rounds logged nothing
            self.assertEqual(self.down_log(), logged)
        finally:
            child.stdin.close()
            child.stdin = None
            if child.poll() is None:
                try:
                    child.communicate(timeout=60)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.communicate()
        self.assertEqual(child.returncode, 0)
        self.assertEqual(charter_state.load_seen("game.mac-web")["mac-web"][1], 2)
        # the leader never watched: no stamp
        self.assertEqual(os.listdir(self.seen("game")), ["mac-web"])

    @unittest.skipUnless(CAN_SYMLINK, "needs symlinks")
    def test_a_linked_seen_is_never_followed(self):
        write_tree(self.root, {"game/a/": None})
        elsewhere = os.path.join(self.tmp, "elsewhere")
        # what a stamp leaves, but outside the store: a sweep would take it for one
        write_tree(elsewhere, {"notes/alice": b"todo\n", "notes/bob": b"run 30\n"})
        os.symlink(elsewhere, self.seen())
        channels.sweep_seen(self.root)
        self.assertTrue(os.path.exists(os.path.join(elsewhere, "notes", "alice")))
        self.assertFalse(channels.stamp_seen(self.root, "game", "a", "run 30"))
        write_tree(self.root, {"notes/alice/": None, "notes/bob/": None})
        channels.drop_seen(self.root, "notes", "alice")
        self.assertEqual(channels.list_seen(self.root, "notes"), {})
        self.assertEqual(sorted(read_tree(elsewhere)), ["notes/", "notes/alice", "notes/bob"])

    @unittest.skipUnless(CAN_SYMLINK, "needs symlinks")
    def test_a_linked_channel_stamps_folder_is_never_followed(self):
        # seen/ real, seen/<channel> a link: one level down, the same rule
        write_tree(self.root, {"game/alice/": None})
        elsewhere = os.path.join(self.tmp, "elsewhere")
        write_tree(elsewhere, {"alice": b"todo\n", "bob": b"run 30\n"})
        os.mkdir(self.seen())
        os.symlink(elsewhere, self.seen("game"))
        self.assertFalse(channels.stamp_seen(self.root, "game", "alice", "run 30"))
        self.assertEqual(channels.list_seen(self.root, "game"), {})
        channels.drop_seen(self.root, "game", "alice")
        self.assertEqual(sorted(read_tree(elsewhere)), ["alice", "bob"])

    def test_a_junction_seen_is_a_link_not_an_error(self):
        # a Windows junction: fsops.kind says LINK, os.path.islink says False; faked here
        write_tree(self.root, {"game/a/": None})
        os.mkdir(self.seen())
        real_kind = channels.fsops.kind
        top = os.lstat(self.seen())

        def kind(st):
            if (st.st_dev, st.st_ino) == (top.st_dev, top.st_ino):
                return channels.fsops.LINK
            return real_kind(st)

        with mock.patch.object(channels.fsops, "kind", kind):
            self.assertFalse(channels.stamp_seen(self.root, "game", "a", "run 30"))
        self.assertEqual(os.listdir(self.seen()), [])


@unittest.skipIf(sys.platform == "win32", "the fake ssh is reached through a shell script")
class SeenWatchProcessTest(ChannelCase):
    """A real vcharon watch process of a remote member stamps the server: the pace goes from the
    watcher through its sync child's environment to the helper, streaming or not."""

    def seen(self, *parts):
        return os.path.join(self.home, "seen", *parts)

    def watch_until_stamped(self, *flags):
        """Runs vcharon watch game <flags> until seen/game/mac-web exists and the member's own
        copy of the ages holds it, then stops it with SIGTERM; (its text, the watcher's
        output). Its exit code is kept as self.watch_code."""
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # the sync children are new processes: they reach the fake server through ssh_path
        wrapper = os.path.join(self.tmp, "ssh.sh")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, FAKE_SSH))
        os.chmod(wrapper, 0o755)
        with open(os.path.join(self.homes["mac"], "vcharon.ini"), "a", encoding="utf-8") as f:
            f.write("ssh_path = %s\n" % wrapper)
        out_path = os.path.join(self.tmp, "watch.out")
        env = dict(os.environ, PYTHONPATH=VCHARON_DIR)
        env.pop(channels.WATCH_ENV, None)
        with open(out_path, "wb") as out:
            proc = subprocess.Popen([sys.executable, "-m", "vcharon", "watch", "game", *flags],
                                    stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, env=env, start_new_session=True)
        stamp = self.seen("game", "mac-web")

        # the server stamps during the plan, the client keeps the ages after it: a watcher
        # stopped in between leaves the copy without them
        def done():
            return os.path.exists(stamp) and "mac-web" in charter_state.load_seen("game.mac-web")

        try:
            deadline = time.monotonic() + 60
            while not done() and time.monotonic() < deadline:
                self.assertIsNone(proc.poll(), "the watcher ended early")
                time.sleep(0.2)
        finally:
            proc.terminate()
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, 9)
                proc.wait()
        self.watch_code = proc.returncode
        with open(out_path, encoding="utf-8", errors="replace") as f:
            said = f.read()
        self.assertTrue(os.path.exists(stamp), said)
        with open(stamp, "rb") as f:
            return f.read(), said

    def test_a_streaming_watcher_stamps(self):
        text, said = self.watch_until_stamped("--every", "3")
        self.assertEqual(text, b"stream 3\n")
        # the member's own copy of the ages came back with the same pull
        self.assertEqual(charter_state.load_seen("game.mac-web")["mac-web"][1], 3)
        # the leader's watcher never ran: no stamp of it
        self.assertEqual(os.listdir(self.seen("game")), ["mac-web"])
        self.assertNotIn("watched", said)

    def test_a_stopped_watcher_says_so(self):
        # SIGTERM, as a tool that stops a background command sends it: the sync child is
        # stopped first (its locks are free), then the last line says why, with the code
        _, said = self.watch_until_stamped("--every", "3")
        self.assertEqual(self.watch_code, 143, said)
        lines = said.splitlines()
        self.assertRegex(lines[-1], r" EXIT interrupted \(exit 143\)$")
        self.assertIn("vcharon: interrupted", lines)
        for job in ("game.mac-web.up", "game.mac-web.down"):
            state.lock(job).release()

    def test_a_no_stream_watcher_stamps(self):
        text, said = self.watch_until_stamped("--no-stream", "--every", "7")
        self.assertEqual(text, b"run 7\n")
        self.assertEqual(charter_state.load_seen("game.mac-web")["mac-web"][1], 7)
        self.assertNotIn("watched", said)


@unittest.skipIf(os.name == "nt", "no signal to send a child but the kill")
class StoppedWatchProcessTest(ChannelCase):
    """A real vcharon watch process of a local member whose output's reader is gone when it is
    stopped: the EXIT line can't be written, and the exit code is still the signal's."""

    def test_a_closed_stdout_keeps_the_code(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local", "--project", "web")
        env = dict(os.environ, PYTHONPATH=VCHARON_DIR)
        env.pop(channels.WATCH_ENV, None)
        for signum, code in ((signal.SIGTERM, 143), (signal.SIGINT, 130)):
            with self.subTest(signal=signum):
                proc = subprocess.Popen([sys.executable, "-m", "vcharon", "watch", "game",
                                         "--project", "web"], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
                try:
                    self.assertIn(b" watching ", util.readline(proc.stdout))
                    # the reader goes away; a quiet watch writes nothing until it is stopped
                    proc.stdout.close()
                    os.kill(proc.pid, signum)
                    proc.wait(60)
                    err = util.read_all(proc.stderr)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    proc.stderr.close()
                self.assertEqual((proc.returncode, err), (code, b"vcharon: interrupted\n"))


@unittest.skipIf(sys.platform == "win32", "the fake ssh is reached through a shell script")
class OnceProcessTest(ChannelCase):
    """Real vcharon watch --once processes of a remote member, each with its own sync child
    over the fake ssh: refused before a watcher ran, then a quiet check, a check that prints a
    post once, and a stalled sync cut off at the check's own cap."""

    def setUp(self):
        ChannelCase.setUp(self)
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # the sync children are new processes: they reach the fake server through ssh_path.
        # Each ssh's pid is kept: ssh runs in a session of its own, so a sync cut off at its
        # cap leaves it, and the test ends it
        self.pids = os.path.join(self.tmp, "ssh.pids")
        wrapper = os.path.join(self.tmp, "ssh.sh")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho $$ >> %s\nexec %s %s \"$@\"\n"
                    % (self.pids, sys.executable, FAKE_SSH))
        os.chmod(wrapper, 0o755)
        with open(os.path.join(self.homes["mac"], "vcharon.ini"), "a", encoding="utf-8") as f:
            f.write("ssh_path = %s\n" % wrapper)
        self.addCleanup(self.end_ssh)
        self.state = os.path.join(self.homes["mac"], "state", "mailbox-watch-game.mac-web.json")
        self.stamp = os.path.join(self.home, "seen", "game", "mac-web")

    def end_ssh(self):
        try:
            with open(self.pids, encoding="utf-8") as f:
                pids = [int(line) for line in f if line.strip()]
        except FileNotFoundError:
            return
        for pid in pids:
            # only a pid still running the fake ssh: one that ended may be reused by now
            if FAKE_SSH.encode() not in self.command_line(pid):
                continue
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass

    @staticmethod
    def command_line(pid):
        """pid's command line, b"" once it has ended: /proc where there is one (Linux), else
        ps (macOS has no /proc)."""
        if os.path.isdir("/proc/self"):
            try:
                with open("/proc/%d/cmdline" % pid, "rb") as f:
                    return f.read()
            except FileNotFoundError:
                return b""
        return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True,
                              check=False).stdout

    def env(self, **extra):
        env = dict(os.environ, PYTHONPATH=VCHARON_DIR, **extra)
        env.pop(channels.WATCH_ENV, None)
        return env

    def once(self, cap=None, **extra):
        """(exit code, stdout lines without their time, stderr, seconds) of one real check;
        cap: ONCE_TIMEOUT for it, set in its own process."""
        argv = [sys.executable, "-m", "vcharon"]
        if cap is not None:
            argv = [sys.executable, "-c", "import sys; from vcharon.mailbox import stream; "
                    "stream.ONCE_TIMEOUT = %d; from vcharon import cli; "
                    "sys.exit(cli.main(sys.argv[1:]))" % cap]
        started = time.monotonic()
        ran = subprocess.run(argv + ["watch", "game", "--once"], stdin=subprocess.DEVNULL,
                             capture_output=True, env=self.env(**extra), timeout=120,
                             check=False)
        took = time.monotonic() - started
        out = ran.stdout.decode("utf-8", "replace").splitlines()
        lines = [l[20:] if l[:4].isdigit() and l[19:20] == " " else l for l in out]
        return ran.returncode, lines, ran.stderr.decode("utf-8", "replace"), took

    def baseline(self):
        """A real --no-stream watcher (every 7 s), until its first round stamped the server
        and saved the snapshot."""
        out_path = os.path.join(self.tmp, "watch.out")
        with open(out_path, "wb") as out:
            proc = subprocess.Popen([sys.executable, "-m", "vcharon", "watch", "game",
                                     "--no-stream", "--every", "7"],
                                    stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, env=self.env(),
                                    start_new_session=True)
        try:
            deadline = time.monotonic() + 60
            while (not (os.path.exists(self.state) and os.path.exists(self.stamp))
                   and time.monotonic() < deadline):
                self.assertIsNone(proc.poll(), "the watcher ended early")
                time.sleep(0.2)
        finally:
            proc.terminate()
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, 9)
                proc.wait()
        self.assertTrue(os.path.exists(self.state))
        with open(self.stamp, "rb") as f:
            self.assertEqual(f.read(), b"run 7\n")

    def test_quiet_then_refused_then_a_post_once(self):
        # join saved the watcher's snapshot: a check works at once
        code, lines, err, _took = self.once()
        self.assertEqual((code, lines[-1]), (16, "EXIT nothing new (exit 16)"), (lines, err))
        self.assertEqual([l for l in lines if l.startswith("to ")], [])
        # the check stamped at its own pace, --no-stream's default
        with open(self.stamp, "rb") as f:
            self.assertEqual(f.read(), b"run 30\n")
        os.remove(self.state)
        code, lines, err, _took = self.once()
        self.assertEqual(code, 3, (lines, err))
        self.assertIn("ERROR config: --once needs your watcher's saved snapshot: there is none "
                      "for mac-web on this machine", err)
        # the refusal saved no baseline over the entries it would have hidden
        self.assertFalse(os.path.exists(self.state))
        # the watcher's own stamp, not the check's, tells baseline() its first round ran
        os.remove(self.stamp)
        self.baseline()
        code, lines, err, _took = self.once()
        self.assertEqual((code, lines[-1]), (16, "EXIT nothing new (exit 16)"), (lines, err))
        self.use_box("laptop")
        self.ok("post", "game", "--to", "@mac-web", "--title", "for web", "--body", "b",
                "--project", "ui")
        self.use_box("mac")
        code, lines, err, _took = self.once()
        self.assertEqual((code, lines[-1]), (0, "EXIT change (exit 0)"), (lines, err))
        told = [l for l in lines if "for web" in l]
        self.assertEqual(len(told), 1, lines)
        self.assertTrue(told[0].startswith("to you: laptop-ui#"), told)
        # seen once: the next check is quiet
        code, lines, err, _took = self.once()
        self.assertEqual((code, lines[-1]), (16, "EXIT nothing new (exit 16)"), (lines, err))
        self.assertNotIn("for web", "\n".join(lines))

    def test_a_stalled_sync_is_cut_off_at_the_cap(self):
        self.baseline()
        # the ssh hangs before the helper starts; the sync's own hello wait is 30 s, so a
        # cap of 3 s is what ends it
        code, lines, err, took = self.once(cap=3, FAKE_SSH_STALL="60")
        self.assertEqual(code, 11, (lines, err))
        # the fix as the child's own install spells vcharon, which this process can't tell
        self.assertEqual(lines[-3::2], ["ERROR vcharon sync of game.mac-web didn't finish within "
                                        "3 s", "EXIT error (exit 11)"])
        self.assertTrue(lines[-2].startswith("  fix: the check ended it"), lines)
        self.assertLess(took, 20)
        # the next check, with the ssh well again, reports the recovery, not a change
        code, lines, err, _took = self.once()
        self.assertEqual((code, lines[-2:]), (16, ["ok again", "EXIT nothing new (exit 16)"]),
                         (lines, err))
