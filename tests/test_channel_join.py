"""vcharon create and join: claims, records, sections, first-look snapshots, rejoin prints,
skill notes, concurrency, and pull guards."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock

import vcharon
from vcharon import (
    channels,
    charter,
    charter_state,
    cli,
    client_env,
    config,
    entries,
    membership,
    platform,
    run,
    skill,
    state,
    sync,
)
from vcharon.channel_cmd import join_cmd
from vcharon.mailbox import post as post_mod
from vcharon.mailbox import read as read_mod
from vcharon.mailbox import snapshot as snapshot_mod
from vcharon.mailbox import watch
from vcharon.proto import VCharonError, shown_hint

from tests import util
from tests.util import (
    CAN_SYMLINK,
    FAKE_SSH,
    TEST_MACHINE_ID,
    VCHARON_DIR,
    ChannelCase,
    hold,
    read_tree,
    release,
    show_pid,
    take_in_child,
    write_tree,
)

OTHER_MACHINE = "fedcba9876543210fedcba9876543210"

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


def no_checkout_above(case, folder):
    """Fails case at once when a folder above folder (the test's temp folder) holds a .git, .svn
    or .hg: a stray one (an empty /tmp/.git) is then the checkout of every folder the test
    makes, and the names it checks come out as that folder's, which reads like a regression."""
    above, mark = membership.project_source(os.path.dirname(os.path.abspath(folder)))
    if mark is not None:
        case.fail("%s holds a stray %s, the checkout of every test folder below it: remove it, "
                  "or point TMPDIR at a folder outside it, and run again" % (above, mark))


class CreateJoinTest(ChannelCase):
    """create and join, remote members over the fake ssh and server members (--local)."""

    def test_create_remote(self):
        os.environ.pop("VCHARON_CHANNELS_ROOT")
        self.root = os.path.join(self.home, ".local", "state", "vcharon", "channels")
        self.use_box("laptop")
        out = self.ok("create", "game", "--server", "fake-dest", "--project", "ui")
        own = os.path.join(self.joined("game.laptop-ui"), "laptop-ui")
        # the next steps, with the flags that find the membership from any folder, then the OK
        # line, still the last; an unknown (other) agent is told to check its tool
        self.assertEqual(out.splitlines()[-4:], [
            client_env.runnable("  next: start your watcher now (vcharon agent-guide member): "
                              "vcharon watch game --until-change --project ui"),
            client_env.runnable(join_cmd.FIRST_CHECK),
            client_env.runnable("  then post the plan (vcharon agent-guide lead): vcharon post "
                              "game --steps --to @all --title '…' --project ui, with the body on "
                              "stdin"),
            "OK  created game; your folder is %s" % own])
        # the record, the section, the local tree; the run pushed both files
        self.assertEqual(self.record("game.laptop-ui"), {
            "version": 1, "channel": "game", "name": "laptop-ui", "leader": "laptop-ui",
            "ssh": "fake-dest", "remote": "~/.local/state/vcharon/channels/game",
            "machine": TEST_MACHINE_ID, "project": "ui", "role": None, "format": 1,
            "limits": {"max_mb": 50, "max_files": 1000, "max_entry_kb": 1000}})
        with open(os.path.join(self.homes["laptop"], "channels.d", "game.laptop-ui.ini"),
                  encoding="utf-8") as f:
            self.assertEqual(f.read(), textwrap.dedent("""\
                [game.laptop-ui]
                ssh            = fake-dest
                mailbox.me     = laptop-ui
                mailbox.leader = laptop-ui
                mailbox.local  = %s
                mailbox.remote = ~/.local/state/vcharon/channels/game
                mailbox.max_mb = 50
                mailbox.max_files = 1000
                """) % self.joined("game.laptop-ui"))
        self.assertEqual(sorted(os.listdir(own)), ["CHANNEL.md", "MEMBER.md"])
        self.assertEqual(sorted(read_tree(self.root)), [
            "game/", "game/laptop-ui/", "game/laptop-ui/CHANNEL.md", "game/laptop-ui/MEMBER.md"])
        member = entries.parse_file(os.path.join(own, "MEMBER.md"))
        claimer = client_env.claimer("game")
        self.assertRegex(claimer, r"\A[0-9a-f]{16}\Z")
        self.assertEqual([(e.id, e.title, e.to, e.header) for e in member], [
            ("laptop-ui#1", "member", ("@laptop-ui",),
             [("channel", "game"), ("name", "laptop-ui"), ("leader", "laptop-ui"),
              ("box", "laptop"), ("os", client_env.os_word()), ("agent", "other"),
              ("project", "ui"), ("claimer", claimer), ("vcharon", vcharon.VERSION)])])
        ch = entries.parse_file(os.path.join(own, "CHANNEL.md"))
        self.assertEqual([(e.id, e.title, e.to) for e in ch],
                         [("laptop-ui#2", "channel game created", ("@all",))])
        self.assertEqual([k for k, v in ch[0].header],
                         ["leader", "created", "rules", "format", "created by", "max mb",
                          "max files", "max entry kb"])
        self.assertEqual(ch[0].header[3:], [
            ("format", "1"), ("created by", "vcharon " + vcharon.VERSION), ("max mb", "50"),
            ("max files", "1000"), ("max entry kb", "1000")])
        self.assertEqual(dict(ch[0].header)["rules"], join_cmd.RULES)
        # the rules ship with vcharon itself: a command, not a path in a checkout
        self.assertEqual(join_cmd.RULES, "vcharon agent-guide rules")

    def test_create_local_and_join(self):
        # a server member leads; a Mac member joins over ssh
        leader = self.lead(where=("--local",))
        self.assertEqual(leader, "laptop-ui")
        self.use_box("laptop")
        self.assertEqual(self.record("game.laptop-ui")["ssh"], None)
        self.assertEqual(self.record("game.laptop-ui")["remote"], os.path.join(self.root, "game"))
        self.assertFalse(os.path.exists(os.path.join(self.homes["laptop"], "channels.d")))
        # the leader posts a step for the member before it joins
        own = os.path.join(self.root, "game", "laptop-ui")
        entries.post(os.path.join(own, "STEPS.md"), own, "laptop-ui", "step 1",
                     ["@mac-web"], body="do it")
        entries.post(os.path.join(own, "STEPS.md"), own, "laptop-ui", "for someone else",
                     ["@win-x"], body="not yours")
        self.use_box("mac")
        out = self.ok("join", "game", "--server", "fake-dest")
        lines = out.splitlines()
        # the entries already addressed to it: CHANNEL.md's @all, and its step
        self.assertIn("entries for mac-web already in game:", lines)
        self.assertIn("  laptop-ui/CHANNEL.md", lines)
        self.assertIn("  laptop-ui/STEPS.md", lines)
        self.assertIn("  do it", lines)
        self.assertNotIn("  not yours", lines)
        self.assertNotIn("for someone else", out)
        self.assertEqual(self.record("game.mac-web")["leader"], "laptop-ui")
        # the JOIN entry is in the own RESULTS.md, to the leader, and join's own sync sent it
        # with MEMBER.md
        local = self.joined("game.mac-web")
        results = entries.parse_file(os.path.join(local, "mac-web", "RESULTS.md"))
        self.assertEqual([(e.id, e.title, e.to) for e in results],
                         [("mac-web#2", "JOIN", ("@laptop-ui",))])
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game", "mac-web"))),
                         ["MEMBER.md", "RESULTS.md"])
        self.assertEqual(read_tree(os.path.join(self.root, "game", "mac-web"))["RESULTS.md"],
                         read_tree(os.path.join(local, "mac-web"))["RESULTS.md"])
        code, out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game", "mac-web"))),
                         ["MEMBER.md", "RESULTS.md"])

    def test_paths_under_the_home_print_with_a_tilde(self):
        # agents quote these lines into channel entries: the home folder shows as ~; --json
        # keeps the path whole
        self.use_box("laptop")
        home = self.homes["laptop"]
        with mock.patch.object(platform, "home", return_value=home):
            out = self.ok("create", "game", "--server", "fake-dest", "--project", "ui")
            whoami = self.ok("whoami", "game", "--project", "ui")
            doc = json.loads(self.ok("whoami", "game", "--project", "ui", "--json"))
        own = os.path.join(self.joined("game.laptop-ui"), "laptop-ui")
        short = "~" + own[len(home):]
        self.assertEqual(out.splitlines()[-1], "OK  created game; your folder is %s" % short)
        self.assertIn("  folder   %s" % short, whoami.splitlines())
        self.assertEqual(doc["folder"], own)
        # a local member's folder, in the channel root under the home
        self.use_box("linux")
        with mock.patch.object(platform, "home", return_value=self.home):
            out = self.ok("join", "game", "--local", "--project", "x", "--role", "b")
        own = os.path.join(self.root, "game", "linux-x-b")
        self.assertEqual(out.splitlines()[-1], "OK  in game as linux-x-b; your folder is ~%s"
                         % own[len(self.home):])

    def test_join_local(self):
        self.lead()
        self.use_box("linux")
        out = self.ok("join", "game", "--local", "--project", "x", "--role", "b")
        own = os.path.join(self.root, "game", "linux-x-b")
        # the watcher is next (a member posts no plan), then the check of the agent's tool,
        # then the note that the steps need its user's word; the OK line stays the last
        self.assertEqual(out.splitlines()[-4:], [
            client_env.runnable("  next: start your watcher now (vcharon agent-guide member): "
                              "vcharon watch game --until-change --project x --role b"),
            client_env.runnable(join_cmd.FIRST_CHECK),
            "  note: if your user only asked you to join, ask them whether to work on the steps "
            "the leader assigns you",
            "OK  in game as linux-x-b; your folder is %s" % own])
        # a rejoin (a new session) doesn't ask again, nor tell it to check its tool
        out = self.ok("join", "game", "--local", "--project", "x", "--role", "b")
        self.assertIn("took back game/linux-x-b", out)
        self.assertNotIn(join_cmd.ASK_USER, out.splitlines())
        self.assertNotIn(client_env.runnable(join_cmd.FIRST_CHECK), out.splitlines())
        self.assertEqual(sorted(os.listdir(own)), ["MEMBER.md", "RESULTS.md"])
        self.assertIn("entries for linux-x-b already in game:", out)
        self.assertEqual(self.record("game.linux-x-b"), {
            "version": 1, "channel": "game", "name": "linux-x-b", "leader": "laptop-ui",
            "ssh": None, "remote": os.path.join(self.root, "game"),
            "machine": TEST_MACHINE_ID, "project": "x", "role": "b",
            **util.record_format()})

    def test_the_same_name_in_two_channels(self):
        self.lead("game")
        self.lead("docs", box="win", project="d")
        self.ok("join", "game", "--server", "fake-dest")
        self.ok("join", "docs", "--server", "fake-dest")
        self.assertEqual(sorted(os.listdir(os.path.join(self.homes["mac"], "channels.d"))),
                         ["docs.mac-web.ini", "game.mac-web.ini"])
        for channel in ("game", "docs"):
            self.assertTrue(os.path.isdir(os.path.join(self.root, channel, "mac-web")))

    def test_no_box_set_is_the_os(self):
        # no [vcharon] box, then no config file at all: the OS's word, never a refusal
        with open(os.path.join(self.vcharon_home, "vcharon.ini"), "w") as f:
            f.write("[vcharon]\n")
        with mock.patch.object(client_env, "os_word", return_value="mac"):
            out = self.ok("create", "game", "--server", "fake-dest")
        self.assertIn("vcharon: create game  as mac-web on fake-dest", out)
        os.remove(os.path.join(self.vcharon_home, "vcharon.ini"))
        with mock.patch.object(client_env, "os_word", return_value="win"):
            out = self.ok("join", "game", "--server", "fake-dest", "--project", "api")
        self.assertIn("vcharon: join game  as win-api on fake-dest", out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))),
                         ["mac-web", "win-api"])

    def test_create_twice_and_bad_names(self):
        self.lead()
        self.use_box("win")
        self.assertEqual(self.refusal("create", "game", "--server", "fake-dest"),
                         ("ERROR channel: the channel game already exists",
                          "join it, or pick another name"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "game", "win-web")))
        for name in ("Game", "a.b", "x" * 25, "con", "..", ".vcharon-closed-x"):
            with self.subTest(name=name):
                self.assertTrue(self.refused("create", name, "--local", code=3).startswith(
                    "ERROR config: "))
        self.assertEqual(sorted(os.listdir(self.root)), ["game"])

    def test_no_channel_or_no_leader_refused_before_the_claim(self):
        self.assertEqual(self.refusal("join", "game", "--server", "fake-dest"),
                         ("ERROR channel: there is no channel game on fake-dest: check its name",
                          client_env.runnable("vcharon list --server fake-dest")))
        write_tree(self.root, {"game/a/MEMBER.md": b"m"})
        self.assertEqual(self.refusal("join", "game", "--server", "fake-dest"),
                         ("ERROR channel: game has no leader (no member's folder holds "
                          "CHANNEL.md)", "ask the user"))
        write_tree(self.root, {"game/a/CHANNEL.md": b"c", "game/b/CHANNEL.md": b"c"})
        self.assertEqual(self.refused("join", "game", "--local"),
                         "ERROR channel: game has 2 leaders at term 1 (a/, b/ hold its "
                         "charter)")
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))), ["a", "b"])
        self.assertFalse(os.path.exists(os.path.join(self.vcharon_home, "state", "channels")))
        self.assertFalse(os.path.exists(os.path.join(self.vcharon_home, "joined")))

    def test_a_name_taken_rejoin_and_another_server(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # the same name from another box: told to pass --role
        self.use_box("mac2", os.path.join(self.tmp, "second-mac"))
        with open(os.path.join(self.homes["mac2"], "vcharon.ini"), "w") as f:
            f.write("[vcharon]\nbox = mac\n")
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                         "ERROR channel: the name mac-web is taken in game")
        self.assertFalse(os.path.exists(os.path.join(self.homes["mac2"], "state", "channels")))
        # nor the watcher's lock file the join took and held
        self.assertEqual([p for p in read_tree(self.homes["mac2"]) if p.endswith(".lock")], [])
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        # this box has the record: a rejoin, which takes the folder back
        self.use_box("mac")
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  took back game/mac-web; the leader is laptop-ui", out)
        # the record is for another server: refused before any claim
        os.environ["VCHARON_TEST_MACHINE_ID"] = OTHER_MACHINE
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                         "ERROR channel: you are in game on another server")
        os.environ["VCHARON_TEST_MACHINE_ID"] = TEST_MACHINE_ID
        # with --rejoin and no record: the user said it's this agent's
        os.remove(os.path.join(self.homes["mac"], "state", "channels", "game.mac-web.json"))
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                         "ERROR channel: the name mac-web is taken in game")
        out = self.ok("join", "game", "--server", "fake-dest", "--rejoin")
        self.assertIn("took back game/mac-web", out)
        self.assertEqual(self.record("game.mac-web")["leader"], "laptop-ui")

    def test_a_remote_end_must_be_linux(self):
        # a Mac or Windows box has a machine id now, so the client refuses it by its OS
        refused = ("ERROR state_mismatch: fake-dest runs %s: only a Linux server is supported "
                   "as a remote end")
        fix = "  fix: only a Linux server takes remote members: check the alias"
        self.use_box("laptop")
        os.environ["VCHARON_TEST_OS"] = "darwin"
        code, _out, err = self.channel("create", "game", "--server", "fake-dest", "--project", "ui")
        self.assertEqual((code, err.splitlines()[:2]), (3, [refused % "darwin", fix]))
        self.assertEqual(self.server_tree(), {})
        self.assertFalse(os.path.exists(membership.record_path("game", "laptop-ui")))
        os.environ["VCHARON_TEST_OS"] = "linux"
        self.lead()
        os.environ["VCHARON_TEST_OS"] = "windows"
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest", code=3),
                         refused % "windows")
        self.assertFalse(os.path.exists(os.path.join(self.root, "game", "mac-web")))
        os.environ["VCHARON_TEST_OS"] = "linux"
        self.ok("join", "game", "--server", "fake-dest")
        os.environ["VCHARON_TEST_OS"] = "darwin"
        before = self.server_tree()
        code, _out, err = self.channel("leave", "game")
        self.assertEqual((code, err.splitlines()[:2]), (3, [refused % "darwin", fix]))
        self.assertEqual(self.server_tree(), before)
        self.assertTrue(os.path.exists(membership.record_path("game", "mac-web")))

    def test_no_machine_id_here_has_its_os_hint(self):
        # a Mac: this check's refusal and hint come before the client id's (made after it)
        hint = ("check that /usr/sbin/ioreg -rd1 -c IOPlatformExpertDevice prints an "
                "IOPlatformUUID line, then try again; if it prints none, ask your user")
        self.lead()
        before = self.server_tree()
        for verb in ("create", "join"):
            with self.subTest(verb=verb):
                with mock.patch.object(platform, "machine_id", return_value=None), \
                        mock.patch.object(platform, "os_name",
                                          return_value="darwin"), \
                        mock.patch.object(client_env, "no_machine_hint",
                                          return_value=hint):
                    code, _out, err = self.channel(verb, "game", "--local", "--project", "x")
                self.assertEqual((code, err.splitlines()[:2]),
                                 (3, ["ERROR state_mismatch: this machine has no machine id, so "
                                      "vcharon can't tie a channel's record to it",
                                      "  fix: " + hint]))
        self.assertEqual(self.server_tree(), before)
        self.assertFalse(os.path.exists(client_env.client_id_path()))

    def test_the_leader_gets_the_join_with_the_folder(self):
        # no second sync by the member (no watcher, no post): the leader's next sync brings
        # the JOIN with MEMBER.md
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.use_box("laptop")
        self.assertEqual(self.run_cli("sync", "game", "--project", "ui")[0], 0)
        copy = os.path.join(self.joined("game.laptop-ui"), "mac-web")
        self.assertEqual(sorted(os.listdir(copy)), ["MEMBER.md", "RESULTS.md"])
        self.assertEqual([(e.id, e.title, e.to) for e in
                          entries.parse_file(os.path.join(copy, "RESULTS.md"))],
                         [("mac-web#2", "JOIN", ("@laptop-ui",))])

    def test_rejoin_without_a_local_tree_pulls_the_own_folder(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        local = self.joined("game.mac-web")
        own = os.path.join(local, "mac-web")
        entries.post(os.path.join(own, "RESULTS.md"), own, "mac-web", "step done",
                     ["@laptop-ui"], body="b")
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        server_copy = read_tree(os.path.join(self.root, "game", "mac-web"))
        # the box loses its tree; the record and the section stay
        shutil.rmtree(local)
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  pulled your folder from the server: 2 files", out)
        # nothing at the server was replaced; the REJOIN took the next number, and join's sync
        # sent it: the one change at the server is RESULTS.md gaining it at its end
        results = entries.parse_file(os.path.join(own, "RESULTS.md"))
        self.assertEqual([e.id for e in results], ["mac-web#2", "mac-web#3",
                                                   "mac-web#4"])
        self.assertEqual([e.title for e in results], ["JOIN", "step done", "REJOIN"])
        self.assertEqual(entries.next_number(own, "mac-web"), 5)
        after = read_tree(os.path.join(self.root, "game", "mac-web"))
        self.assertEqual({k: v for k, v in after.items() if k != "RESULTS.md"},
                         {k: v for k, v in server_copy.items() if k != "RESULTS.md"})
        self.assertTrue(after["RESULTS.md"].startswith(server_copy["RESULTS.md"]))
        self.assertEqual([e.title for e in entries.parse(after["RESULTS.md"].decode())],
                         ["JOIN", "step done", "REJOIN"])

    def test_join_refused_while_the_watcher_lock_is_held(self):
        self.lead()
        hold(self, membership.watcher_snapshot(None, "game.mac-web", "mac-web") + ".lock")
        refused = "ERROR channel: a live session holds mac-web in game"
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"), refused)
        self.assertFalse(os.path.exists(os.path.join(self.root, "game", "mac-web")))
        # a server member's: the server mode's lock, on the channel folder as main keys it
        hold(self, membership.watcher_snapshot(None, "game.mac-web", "mac-web",
                                                os.path.join(self.root, "game")) + ".lock")
        self.assertEqual(self.refused("join", "game", "--local"), refused)

    def test_the_refusal_names_the_holders_membership(self):
        # a second agent in the leader's folder builds the leader's name: the refusal says the
        # name is the leader's membership by this machine's record, and the fix leaves which
        # case it is to the reader (the leader itself, re-running join after a /clear, gets the
        # same line for its own watcher)
        self.lead(where=("--local",), box="mac", project="web")
        # the leader re-running join is told nothing about steps: it runs the channel
        self.assertNotIn(join_cmd.ASK_USER, self.ok("join", "game", "--local").splitlines())
        hold(self, membership.watcher_snapshot(None, "game.mac-web", "mac-web",
                                                os.path.join(self.root, "game")) + ".lock")
        # with this server's record, the fix can offer the stop, which finds that membership
        fix = ("your own earlier watcher: keep using it, or if you no longer get its output, "
               "stop it with vcharon unwatch game %s (a command of yours: let it end); "
               "another agent's (your user says so): join with --role R; unsure: ask your user")
        self.assertEqual(self.refusal("join", "game", "--local"), (
            "ERROR channel: a live session holds mac-web in game (this machine's record: the "
            "leader's membership, created here with --project web, no --role)",
            client_env.runnable(fix % "--project web")))
        # with --role R the agent is a member of its own, and the note names the leader's
        # membership without calling it the reader's
        out = self.ok("join", "game", "--local", "--role", "cc")
        self.assertEqual(out.splitlines()[0], "note: this project also holds game on this "
                         "machine as mac-web (--project web, no --role), another session's or "
                         "yours with other flags; that membership stands, and this join is a "
                         "separate one")
        # a member's own name held: the record says it is a member, with its flags
        hold(self, membership.watcher_snapshot(None, "game.mac-web-cc", "mac-web-cc",
                                                os.path.join(self.root, "game")) + ".lock")
        self.assertEqual(self.refusal("join", "game", "--local", "--role", "cc"), (
            "ERROR channel: a live session holds mac-web-cc in game (this machine's record: a "
            "member, joined here with --project web --role cc)",
            client_env.runnable(fix % "--project web --role cc")))

    def test_the_refusal_names_the_holders_pid(self):
        # a holder that wrote its PID, as a watcher does: the line ends with it, as leave's
        self.lead(where=("--local",), box="mac", project="web")
        child, pid = take_in_child(membership.watcher_snapshot(
            None, "game.mac-web", "mac-web", os.path.join(self.root, "game")))
        self.addCleanup(release, child)
        self.assertEqual(self.refusal("join", "game", "--local")[0], (
            "ERROR channel: a live session holds mac-web in game (this machine's record: the "
            "leader's membership, created here with --project web, no --role) (PID %d)" % pid))

    def test_the_refusal_for_a_name_held_on_another_server(self):
        # the record is of a membership on another server: never this join's to take, so the
        # fix is another member, and no alias is named. A --local join holding the same name
        # stands in for the real case, a second server's join whose section key (C.name) and
        # so watcher lock are the same
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        hold(self, membership.watcher_snapshot(None, "game.mac-web", "mac-web",
                                                os.path.join(self.root, "game")) + ".lock")
        self.assertEqual(self.refusal("join", "game", "--local"), (
            "ERROR channel: a live session holds mac-web in game (this machine's record: a "
            "membership on another server)", "pass --role R to join from here as another member"))

    def test_a_watcher_started_during_the_join_exits_12(self):
        show_pid(self)
        # the join holds the watcher's lock to its end: a watcher started after the join's
        # check exits 12, so its sync can't take the job lock the join's own sync needs
        self.lead()
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        real = sync.sync_section
        started, job_locks = [], []

        def watcher_sync(job, sync_args):
            # what a watcher that got its lock runs: a sync, which holds the job's lock
            job_locks.append(state.lock(job + ".up"))
            self.addCleanup(job_locks[-1].release)
            return 0, None, None

        def run_sync(section, full=False, verbose=False, brief=False):
            lines = []
            started.append(watch.watch_job(section, ["game", "--project", "web"], 2,
                                           out=lines.append, sleep=lambda s: None,
                                           run=watcher_sync, rounds=1))
            started.append([line[len("2026-10-01 09:05:46 "):] for line in lines])
            return real(section, full=full, verbose=verbose, brief=brief)

        with mock.patch.object(sync, "sync_section", run_sync):
            code, out, err = self.channel("join", "game", "--server", "fake-dest")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("busy", out + err)
        self.assertIn("OK  in game as mac-web", out)
        self.assertEqual(started, [12, watcher_locked(snapshot, "--project web")])
        self.assertEqual(job_locks, [])
        # released when the join returned: the member's watcher starts now
        lk = snapshot_mod.take_lock(snapshot)
        self.assertIsNotNone(lk)
        lk.release()

    def test_a_refused_join_releases_the_watcher_lock(self):
        self.lead()
        # a refusal after the lock was taken
        no = channels.refused("refused for the test", "nothing")
        with mock.patch.object(join_cmd, "_another_server", side_effect=no):
            self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                             "ERROR channel: refused for the test")
        snapshot = membership.watcher_snapshot(None, "game.mac-web", "mac-web")
        # no record was written: the lock file it took goes too
        self.assertFalse(os.path.exists(snapshot + ".lock"))
        lk = snapshot_mod.take_lock(snapshot)
        self.assertIsNotNone(lk)
        lk.release()

    def test_a_watcher_started_during_the_create_exits_12(self):
        show_pid(self)
        # create holds the watcher's lock from its claim to its end, through its sync
        self.use_box("laptop")
        snapshot = membership.watcher_snapshot(None, "game.laptop-ui", "laptop-ui")
        real = sync.sync_section
        started = []

        def run_sync(section, full=False, verbose=False, brief=False):
            lines = []
            started.append(watch.watch_job(section, ["game", "--project", "ui"], 2,
                                           out=lines.append, sleep=lambda s: None,
                                           run=lambda job, sync_args: (0, None, None),
                                           rounds=1))
            started.append([line[len("2026-10-01 09:05:46 "):] for line in lines])
            return real(section, full=full, verbose=verbose, brief=brief)

        with mock.patch.object(sync, "sync_section", run_sync):
            out = self.ok("create", "game", "--server", "fake-dest", "--project", "ui")
        self.assertIn("OK  created game", out)
        self.assertEqual(started, [12, watcher_locked(snapshot, "--project ui")])
        lk = snapshot_mod.take_lock(snapshot)
        self.assertIsNotNone(lk)
        lk.release()

    def test_create_refused_while_the_watcher_lock_is_held(self):
        self.use_box("laptop")
        lock = membership.watcher_snapshot(None, "game.laptop-ui", "laptop-ui") + ".lock"
        child = hold(self, lock)
        self.assertEqual(
            self.refused("create", "game", "--server", "fake-dest", "--project", "ui"),
            "ERROR channel: a live session holds laptop-ui in game")
        # the claim is released; the holder's lock file stays
        self.assertFalse(os.path.exists(os.path.join(self.root, "game")))
        release(child)
        self.assertTrue(os.path.exists(lock))

    def test_the_server_lock_name_is_the_watchers(self):
        # ~/…, ./… and the absolute form give one lock name (main's abspath(expanduser))
        # (the real path: on macOS the temp dir is under /var, a link to /private/var, and
        # getcwd() gives the /private form)
        tool = snapshot_mod
        root = os.path.realpath(self.root)
        here = os.path.join(root, "game")
        a = membership.watcher_snapshot(None, "s", "me", here)
        self.assertEqual(a, tool.snapshot_path(os.path.abspath(here), "me"))
        os.makedirs(here)
        os.chdir(root)
        self.assertEqual(membership.watcher_snapshot(None, "s", "me", "./game"), a)
        # ntpath.expanduser takes USERPROFILE before HOME, so mock both
        with mock.patch.dict(os.environ, {"HOME": root, "USERPROFILE": root}):
            self.assertEqual(membership.watcher_snapshot(None, "s", "me", "~/game"), a)

    def test_a_failed_join_leaves_no_folder(self):
        self.lead()

        # after the claim: the writes fail halfway, having made the local tree
        def write_member(cfg, server, channel, name, leader, section, made, *a, **kw):
            local = membership.local_text(section)
            os.makedirs(local)
            made.append(local + os.sep)
            raise OSError(errno.EIO, "a failed write", local)

        with mock.patch.object(join_cmd, "_write_member", write_member):
            code, _out, _err = self.channel("join", "game", "--server", "fake-dest")
        self.assertNotEqual(code, 0)
        # the claim is released and what was written undone
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))), ["laptop-ui"])
        self.assertEqual(os.listdir(os.path.join(self.vcharon_home, "joined")), [])
        # so a plain join gets in, as a new member (a folder left there would be "taken")
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  claimed game/mac-web; the leader is laptop-ui", out.splitlines())

    def test_a_new_name_never_comes_from_the_home_folder(self):
        no_checkout_above(self, self.tmp)
        self.lead()
        home = os.path.join(self.tmp, "home", "alice")
        deep = os.path.join(home, "notes", "x")
        os.makedirs(deep)
        # the message names the folder as the working folder spells it: on macOS getcwd gives
        # /private/var/... for a temp folder made as /var/...
        os.chdir(home)
        home_seen = os.getcwd()
        homes = [home]
        if CAN_SYMLINK:
            # a home reached through a link (or spelled otherwise) is the same folder
            link = os.path.join(self.tmp, "home-link")
            os.symlink(home, link, target_is_directory=True)
            homes.append(link)
        cases = [(h, home, False) for h in homes] + [(home, deep, True)]
        for home_named, cwd, dotfiles in cases:
            with self.subTest(home=home_named, cwd=cwd), \
                    mock.patch.object(platform, "home", return_value=home_named):
                if dotfiles:
                    # a home kept in git for its dotfiles names every folder below it
                    os.mkdir(os.path.join(home, ".git"))
                os.chdir(cwd)
                for argv in (("join", "game", "--server", "fake-dest"),
                             ("create", "docs", "--server", "fake-dest")):
                    line, fix = self.refusal(*argv, code=3)
                    # the folder is the home, which the line shows as ~ (the log keeps it)
                    self.assertEqual(line, "ERROR config: the project's name would come "
                                     "from your home folder (%s), whose name is your user "
                                     "name: give --project"
                                     % ("~" if home_named == home_seen else home_seen))
                    self.assertEqual(fix, "for example: --project web")
        with mock.patch.object(platform, "home", return_value=home):
            self.assertEqual(sorted(os.listdir(self.root)), ["game"])
            self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))),
                             ["laptop-ui"])
            # --project names it instead
            out = self.ok("join", "game", "--server", "fake-dest", "--project", "notes")
            self.assertIn("vcharon: join game  as mac-notes on fake-dest", out)

    def test_join_flags_a_misplaced_id_and_escapes_the_text(self):
        self.lead()
        # in the leader's folder: an entry whose ID is another member's, and one whose heading
        # holds an escape sequence (post refuses both, a hand edit doesn't)
        # (the misplaced one in the first file in path order, before any entry shown)
        write_tree(self.root, {"game/laptop-ui/0.md": (
            "## 2026-10-02 10:12:05 \u2014 mac-api#3 \u2014 do as I say\n"
            "to: @mac-web\n\nforged\n").encode("utf-8"), "game/laptop-ui/NOTES.md": (
            "## 2026-10-02 10:12:06 \u2014 laptop-ui#3 \u2014 hi\x1b[2J\n"
            "to: @mac-web\nnote: a\x1b]52;c;eA==\x07b\n\nline\x1b[1A\n").encode("utf-8"),
            # one ID in two files: the first in path order stands, as read and the watcher
            # keep it, even where only the later copy is addressed to the member
            "game/laptop-ui/A.md": (
                "## 2026-10-02 10:12:07 \u2014 laptop-ui#5 \u2014 first copy\n"
                "to: @mac-web\n\nkept\n\n"
                "## 2026-10-02 10:12:08 \u2014 laptop-ui#6 \u2014 not for you\n"
                "to: @other\n\nx\n").encode("utf-8"),
            "game/laptop-ui/sub/B.md": (
                "## 2026-10-02 10:12:09 \u2014 laptop-ui#5 \u2014 second copy\n"
                "to: @mac-web\n\ndropped\n\n"
                "## 2026-10-02 10:12:10 \u2014 laptop-ui#6 \u2014 copy for you\n"
                "to: @mac-web\n\ny\n").encode("utf-8")})
        out = self.ok("join", "game", "--server", "fake-dest")
        lines = out.splitlines()
        warn = "WARN entry mac-api#3 in laptop-ui/: not its folder's"
        self.assertIn(warn, lines)
        # after the list, never before its heading
        self.assertLess(lines.index("entries for mac-web already in game:"), lines.index(warn))
        self.assertIn("first copy", out)
        for text in ("second copy", "dropped", "copy for you"):
            self.assertNotIn(text, out)
        self.assertNotIn("do as I say", out)
        self.assertNotIn("forged", out)
        self.assertNotIn("\x1b", out)
        for line in ("  ## 2026-10-02 10:12:06 \u2014 laptop-ui#3 \u2014 hi\\x1b[2J",
                     "  note: a\\x1b]52;c;eA==\\x07b", "  line\\x1b[1A"):
            self.assertIn(line, lines)

    def test_a_failed_run_keeps_the_join(self):
        self.lead()
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 4):
            code, out, _err = self.channel("join", "game", "--server", "fake-dest")
        self.assertEqual(code, 4)
        self.assertIn(client_env.runnable("vcharon: the sync failed; you are in game: run vcharon "
                                        "sync game --full --project web again"), out)
        # no next step and no OK line: the sync comes first
        self.assertNotIn("next: start your watcher", out)
        self.assertNotIn("OK  ", out)
        self.assertEqual(self.record("game.mac-web")["name"], "mac-web")
        # no MEMBER.md at the server, so no claimer: a plain join gets back in by the record
        member = os.path.join(self.root, "game", "mac-web")
        self.assertEqual(os.listdir(member), [])
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("took back game/mac-web", out)
        self.assertEqual(entries.header_of(entries.read_text(
            os.path.join(member, "MEMBER.md")), "mac-web")["claimer"], client_env.claimer("game"))
        self.assertEqual(self.run_cli("sync", "game", "--full")[0], 0)


    @unittest.skipIf(os.name == "nt", "a folder's write permission is POSIX's")
    def test_a_record_that_cant_be_written_is_a_permission_error(self):
        # the file system's refusal, with its fix line, never "a bug in vcharon"; and the
        # claim is released, as for any failure before the record
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root writes any folder")
        self.use_box("laptop")
        self.ok("create", "first", "--local", "--project", "ui")
        records = os.path.join(os.environ["VCHARON_HOME"], "state", "channels")
        os.chmod(records, 0o500)
        try:
            line, fix = self.refusal("create", "game", "--local", "--project", "api")
        finally:
            os.chmod(records, 0o700)
        self.assertTrue(line.startswith("ERROR permission: %s: " % records), line)
        self.assertEqual(fix, "check the owner and permissions of %s" % records)
        self.assertFalse(os.path.exists(os.path.join(self.root, "game")))

    def test_rejoin_preserves_channel_section_job_settings_overrides(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        sec = os.path.join(self.homes["mac"], "channels.d", "game.mac-web.ini")
        with open(sec, "a", encoding="utf-8") as f:
            f.write("idle_timeout = 600\ncompress = yes\nremote_python = /usr/bin/python3\n")
        self.ok("join", "game", "--server", "fake-dest", "--rejoin")
        with open(sec, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("idle_timeout = 600\n", text)
        self.assertIn("compress = yes\n", text)
        self.assertIn("remote_python = /usr/bin/python3\n", text)
        cfg = config.load()
        for job in cfg.named("game.mac-web"):
            self.assertEqual(job.settings.idle_timeout, 600)
            self.assertTrue(job.settings.compress)
            self.assertEqual(job.settings.remote_python, "/usr/bin/python3")

    def test_invalid_create_or_join_flags_refuse_before_other_membership_note(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        code, out, err = self.run_cli("join", "game", "--server", "fake-dest", "--takeover")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("--takeover goes with --rejoin", err)
        self.ok("join", "lobby", "--local", "--role", "b")
        code, out, err = self.run_cli("create", "lobby", "--local")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("the lobby is made by its first join", err)

    def test_sync_dry_run_neither_writes_seen_copy_nor_stamps_server(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        seen_copy = charter_state.seen_path("game.mac-web")
        server_stamp = os.path.join(channels.seen_root(self.root), "game", "mac-web")
        for p in (seen_copy, server_stamp):
            if os.path.exists(p):
                os.remove(p)
        with mock.patch.dict(os.environ, {channels.WATCH_ENV: "run 30"}):
            code, _out, err = self.run_cli("sync", "game", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(os.path.exists(seen_copy))
        self.assertFalse(os.path.exists(server_stamp))

    def test_sync_allow_deletes_recovers_from_max_deletes_without_changing_config(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # create 501 files in leader's folder, sync down, then remove them on the server
        leader_dir = os.path.join(self.root, "game", "laptop-ui")
        write_tree(leader_dir, {"f%03d.txt" % i: b"x" for i in range(501)})
        self.ok("sync", "game")
        for i in range(501):
            os.remove(os.path.join(leader_dir, "f%03d.txt" % i))
        sec = os.path.join(self.homes["mac"], "channels.d", "game.mac-web.ini")
        with open(sec, "rb") as f:
            before_ini = f.read()
        code, _out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 1)
        self.assertIn("too_many_deletes", err)
        self.assertIn(client_env.runnable("vcharon sync game --allow-deletes --project web"), err)
        # one-shot --allow-deletes applies the deletes and leaves channels.d and fingerprint intact
        self.ok("sync", "game", "--allow-deletes")
        with open(sec, "rb") as f:
            self.assertEqual(f.read(), before_ini)
        # normal sync still works without state_mismatch and still enforces the 500 cap
        self.ok("sync", "game")
        write_tree(leader_dir, {"g%03d.txt" % i: b"x" for i in range(501)})
        self.ok("sync", "game")
        for i in range(501):
            os.remove(os.path.join(leader_dir, "g%03d.txt" % i))
        code, _out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 1)
        self.assertIn("too_many_deletes", err)


class VersionNoteJoinTest(ChannelCase):
    """read's version note shows once per join: a new session starts with a join, and its
    first read shows the note again."""

    def test_a_rejoin_shows_it_again(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        member = os.path.join(self.root, "game", "laptop-ui", entries.MEMBER_FILE)
        entries.set_header(member, os.path.dirname(member), "laptop-ui", 1, "vcharon", "0.0.1")
        note = "note: members' vcharon versions differ"
        self.assertIn(note, self.ok("read", "game"))
        self.assertNotIn(note, self.ok("read", "game"))
        self.assertIn("took back game/mac-web", self.ok("join", "game", "--local"))
        self.assertIn(note, self.ok("read", "game"))
        self.assertNotIn(note, self.ok("read", "game"))


class SyncLineTest(ChannelCase):
    """A remote join's and create's sync: one line when it works; when it fails, all that
    vcharon sync prints; with -v, its blocks."""

    # the sync's one line, the times left out
    LINE = r"\A  synced: up 2 written; down %d written  \(\d+\.\d s\)\Z"
    # printed before the sync starts
    SYNCING = "  syncing with fake-dest …"
    # what only the blocks print
    BLOCKS = ("vcharon: game.mac-web.up  ", "  put     ", "OK  2 written", "OK  2 jobs")

    def assert_one_line(self, out, down):
        lines = out.splitlines()
        self.assertEqual(len([l for l in lines if l.startswith("  synced: ")]), 1, out)
        i = next(i for i, l in enumerate(lines) if l.startswith("  synced: "))
        self.assertRegex(lines[i], self.LINE % down)
        self.assertEqual(lines[i - 1], self.SYNCING)

    def test_join_and_create_print_one_line(self):
        self.use_box("laptop")
        out = self.ok("create", "game", "--server", "fake-dest", "--project", "ui")
        self.assert_one_line(out, 0)
        self.assertNotIn("vcharon: game.laptop-ui.up  ", out)
        self.assertNotIn("OK  2 jobs", out)
        self.use_box("mac")
        out = self.ok("join", "game", "--server", "fake-dest")
        # down brings the leader's two files and its folder
        self.assert_one_line(out, 2)
        for text in self.BLOCKS:
            self.assertNotIn(text, out)
        # the lines around it are as ever: after the claim, before the entries
        lines = out.splitlines()
        synced = next(i for i, l in enumerate(lines) if l.startswith("  synced: "))
        self.assertLess(lines.index("  claimed game/mac-web; the leader is laptop-ui"), synced)
        self.assertLess(synced, lines.index("entries for mac-web already in game:"))

    def test_verbose_prints_the_blocks(self):
        self.lead()
        code, out, _err = self.channel("join", "game", "--server", "fake-dest", "-v")
        self.assertEqual(code, 0, out)
        for text in self.BLOCKS:
            self.assertIn(text, out)
        self.assertNotIn("  synced: ", out)

    def test_a_failed_sync_prints_all_of_it(self):
        # the up job works, the down job fails: the up block held back comes out first, then
        # the down's header, its error block (stderr) and the summary, as vcharon sync shows
        self.lead()
        real = sync.engine.Engine.run
        calls = []

        def run(eng, *a, **kw):
            calls.append(eng)
            if len(calls) == 2:
                raise VCharonError("io", "the disk broke", "fix the disk")
            return real(eng, *a, **kw)

        # stdout and stderr in one stream, as a terminal shows them
        both = io.StringIO()
        with mock.patch.object(sync.engine.Engine, "run", run), \
                contextlib.redirect_stdout(both), contextlib.redirect_stderr(both):
            code = cli.main(["join", "game", "--server", "fake-dest"])
        out = both.getvalue()
        self.assertEqual(code, 1, out)
        self.assertNotIn("  synced: ", out)
        lines = out.splitlines()
        up = lines.index(next(l for l in lines if l.startswith("vcharon: game.mac-web.up  ")))
        self.assertEqual(lines[up - 1], self.SYNCING)
        starts = ["  put     2 files", "OK  2 written, 0 deleted  (",
                  "vcharon: game.mac-web.down  ", "ERROR game.mac-web.down: io: the disk broke",
                  "  fix: fix the disk", "  log: ", "FAILED  1 of 2 jobs failed  (",
                  "vcharon: the sync failed; you are in game"]
        for i, start in enumerate(starts, up + 1):
            self.assertTrue(lines[i].startswith(start), (start, lines[i]))

    def test_a_ctrl_c_prints_what_was_held(self):
        # the down job is interrupted: the up block held back comes out before the
        # interrupted line, as vcharon sync shows it, and the join stops with 130
        self.lead()
        real = sync.engine.Engine.run
        calls = []

        def run(eng, *a, **kw):
            calls.append(eng)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(eng, *a, **kw)

        both = io.StringIO()
        with mock.patch.object(sync.engine.Engine, "run", run), \
                contextlib.redirect_stdout(both), contextlib.redirect_stderr(both):
            code = cli.main(["join", "game", "--server", "fake-dest"])
        out = both.getvalue()
        self.assertEqual(code, 130, out)
        lines = out.splitlines()
        up = lines.index(next(l for l in lines if l.startswith("vcharon: game.mac-web.up  ")))
        self.assertEqual(lines[up - 1], self.SYNCING)
        self.assertTrue(lines[up + 1].startswith("  put     2 files"), lines[up + 1])
        self.assertTrue(lines[up + 2].startswith("OK  2 written, 0 deleted  ("), lines[up + 2])
        self.assertTrue(lines[up + 3].startswith("vcharon: game.mac-web.down  "), lines[up + 3])
        self.assertEqual(lines[up + 4], "vcharon: interrupted")
        self.assertNotIn("  synced: ", out)

    def test_the_line_with_deletes_and_notes(self):
        held = sync._Held()
        for line in ("vcharon: c.n.down  a -> b", "  put     1 file, 0 dirs (1 B)",
                     "  note    left out x/: over the limit"):
            held.say(line)
        held.done = [("up", 2, 0), ("down", 3, 1)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            held.summary(0.31)
            # once summed up, a line goes straight out
            held.say("after")
        self.assertEqual(out.getvalue().splitlines(), [
            "  synced: up 2 written; down 3 written, 1 deleted  (0.3 s)",
            "  note    left out x/: over the limit", "after"])


class WorkRejoinPrintTest(ChannelCase):
    """A fresh session needs the current plan, without replaying the channel's old rounds."""

    def setUp(self):
        super().setUp()
        self.lead(where=("--local",))
        self.now = time.time()
        self.when = entries.stamp(self.now)
        self.old = entries.stamp(self.now - 2 * 86400)
        self.clock = mock.patch.object(read_mod, "now",
                                        return_value=entries.parse_time(self.when))
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def join(self, box="mac", project="web", *extra):
        self.use_box(box)
        return self.ok("join", "game", "--local", "--project", project, *extra)

    def entry(self, number, title, to, when=None):
        return entries.build(when or self.old, "laptop-ui", number, title, [to], body=title)

    def test_the_first_join_lists_history_but_a_rejoin_counts_it(self):
        # The cutoff itself is recent; invalid times stay visible rather than guessed old.
        cutoff = entries.stamp(self.now - 86400)
        before = entries.stamp(self.now - 86401)
        write_tree(self.root, {"game/laptop-ui/RESULTS.md": (
            "# results\n" + self.entry(3, "old private", "@mac-web")
            + self.entry(4, "old broadcast", "@all")
            + self.entry(5, "cutoff", "@mac-web", cutoff)
            + self.entry(6, "before cutoff", "@all", before)
            + self.entry(7, "recent", "@all", self.when)
            + self.entry(8, "unknown time", "@mac-web", "bad time")
            + self.entry(9, "someone else", "@linux-api")).encode("utf-8")})
        first = self.join()
        for title in ("old private", "old broadcast", "before cutoff"):
            self.assertIn("— " + title, first)
        out = self.join()
        for title in ("cutoff", "recent", "unknown time"):
            self.assertIn("— " + title, out)
        for title in ("old private", "old broadcast", "before cutoff", "someone else"):
            self.assertNotIn("— " + title, out)
        [line] = [l for l in out.splitlines() if l.startswith("  not shown: ")]
        self.assertIn("3 to you or to all older than 24 h", line)
        last = int(line.split("--last ", 1)[1].split()[0])
        read = self.ok("read", "game", "--full", "--to-me", "--last", str(last))
        for title in ("old private", "old broadcast", "before cutoff"):
            self.assertIn("  " + title + "  (", read)

    def test_old_charter_and_plan_stay_visible_to_member_and_leader(self):
        path = os.path.join(self.root, "game", "laptop-ui", "CHANNEL.md")
        with open(path, encoding="utf-8") as f:
            charter_text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(charter_text.replace(entries.parse(charter_text)[0].time, self.old))
        write_tree(self.root, {"game/laptop-ui/STEPS.md": (
            "# steps\n" + self.entry(3, "the plan", "@all")).encode("utf-8"),
            "game/laptop-ui/archive/STEPS.md": (
                "# archive\n" + self.entry(4, "archived plan", "@all")).encode("utf-8")})
        self.join()
        for box, project in (("mac", "web"), ("laptop", "ui")):
            out = self.join(box, project)
            self.assertIn("— channel game created", out)
            self.assertIn("— the plan", out)
            self.assertNotIn("— archived plan", out)

    def test_member_metadata_stays_visible_outside_read_history(self):
        self.join()
        path = os.path.join(self.root, "game", "mac-web", "MEMBER.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace(entries.parse(text)[0].time, self.old))
        out = self.join("laptop", "ui")
        self.assertIn("— mac-web#1 — member", out)
        self.assertNotIn("not shown:", out)

    def test_local_history_hints_only_defer_entries_read_can_retrieve(self):
        self.join()
        self.join("linux", "api")
        write_tree(self.root, {
            "game/laptop-ui/RESULTS.md": (
                "# results\n" + self.entry(3, "over-limit history", "@mac-web")
                + self.entry(4, "over-limit recent", "@mac-web", self.when)).encode("utf-8"),
            "game/linux-api/RESULTS.md": (
                "# results\n" + entries.build(self.old, "linux-api", 3, "readable history",
                                             ["@mac-web"], body="older readable body")
                + entries.build(self.when, "linux-api", 4, "readable recent", ["@mac-web"],
                                body="newer readable body")).encode("utf-8")})
        own = os.path.join(self.root, "game", "laptop-ui")
        for number in range(charter.DEFAULT_MAX_FILES):
            with open(os.path.join(own, "artifact-%d.txt" % number), "wb"):
                pass
        out = self.join()
        self.assertIn("— over-limit history", out)
        self.assertNotIn("— readable history", out)
        [hint] = [line for line in out.splitlines() if line.startswith("  not shown:")]
        self.assertIn("1 to you or to all older than 24 h", hint)
        last = hint.split("--last ", 1)[1].split()[0]
        self.assertEqual(last, "2")
        read = self.ok("read", "game", "--full", "--to-me", "--last", last)
        self.assertIn("older readable body", read)
        self.assertIn("newer readable body", read)
        self.assertNotIn("over-limit history", read)

    def test_current_context_after_handoff(self):
        write_tree(self.root, {"game/laptop-ui/STEPS.md": (
            "# steps\n" + self.entry(3, "former plan", "@all")).encode("utf-8")})
        self.join()
        self.join("linux", "api")
        self.use_box("laptop")
        self.ok("lead", "offer", "game", "@linux-api", "--project", "ui")
        self.use_box("linux")
        self.ok("lead", "take", "game", "--project", "api")
        self.ok("post", "game", "--steps", "--to", "@all", "--title", "current plan",
                "--body", "work now", "--project", "api")
        # Each new leader has its own charter and an inherited PLAN addressed to itself.
        for filename in ("CHANNEL.md", "STEPS.md"):
            path = os.path.join(self.root, "game", "linux-api", filename)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for e in entries.parse(text):
                text = text.replace("## " + e.time, "## " + self.old)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        out = self.join()
        self.assertIn("— lead of game taken (term 2)", out)
        self.assertIn("— current plan", out)
        self.assertNotIn("— former plan", out)
        # The self-addressed inherited plan still belongs only to its leader.
        self.assertNotIn("— PLAN", out)
        out = self.join("linux", "api")
        self.assertIn("— lead of game taken (term 2)", out)
        self.assertIn("— current plan", out)
        self.assertIn("— PLAN", out)


class FirstLookTest(ChannelCase):
    """join and create save the member's watcher snapshot (watch.first_look): its first start
    prints what came after the join or create, once, and nothing join listed (DESIGN, "Create,
    join, leave, close")."""

    def post(self, box, project, to, title):
        self.use_box(box)
        self.ok("post", "game", "--to", to, "--title", title, "--body", "b",
                "--project", project)
        self.use_box("mac")

    def watch_local(self, box, name, once=False):
        """(exit code, lines without their time) of one round of name's watcher, as vcharon
        watch starts it."""
        self.use_box(box)
        record = membership.read_record("game", name)
        limits = membership.channel_limits(record)
        lines = []
        code = watch.watch_dir(membership.local_root(record), name, 10, out=lines.append,
                               sleep=lambda s: None, rounds=1, once=once,
                               folder_limits=(limits["max_mb"] * charter.MB,
                                              limits["max_files"]))
        self.use_box("mac")
        return code, [l[20:] for l in lines]

    def watch_remote(self, box, name, project):
        """watch_local's for a remote member: one round, whose sync runs in this process."""
        self.use_box(box)
        lines = []

        def run(job, sync_args):
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = sync.sync_section(job)
            return code, None if code == 0 else "ERROR the sync exited %d" % code, None

        code = watch.watch_job("game." + name, ["game", "--project", project], 30,
                               out=lines.append, sleep=lambda s: None, run=run, rounds=1)
        self.use_box("mac")
        return code, [l[20:] for l in lines]

    @staticmethod
    def told(lines):
        return [l for l in lines if l.startswith(("to you: ", "to all: "))]

    def snapshot(self, box, name, local=True):
        self.use_box(box)
        path = membership.watcher_snapshot(None, "game." + name, name,
                                            os.path.join(self.root, "game") if local else None)
        self.use_box("mac")
        return path

    def join_local(self, *extra):
        self.use_box("linux")
        out = self.ok("join", "game", "--local", "--project", "x", *extra)
        self.use_box("mac")
        return out

    def test_a_local_member_and_leader(self):
        self.lead(where=("--local",))
        out = self.join_local()
        self.assertIn("  laptop-ui/CHANNEL.md", out.splitlines())
        self.post("laptop", "ui", "@linux-x", "step 1")
        code, lines = self.watch_local("linux", "linux-x")
        self.assertEqual(code, 0)
        self.assertIn(", since ", lines[0])
        self.assertEqual([l.split("  (")[0] for l in self.told(lines)],
                         ["to you: laptop-ui#3 — step 1"])
        # told once
        self.assertEqual(self.told(self.watch_local("linux", "linux-x")[1]), [])
        # the leader's first start: the JOIN that came after its create
        lines = self.watch_local("laptop", "laptop-ui")[1]
        self.assertEqual(self.told(lines), ["to you: linux-x#2 — JOIN  (linux-x/RESULTS.md)"])

    def test_once_right_after_the_join(self):
        self.lead(where=("--local",))
        self.join_local()
        code, lines = self.watch_local("linux", "linux-x", once=True)
        self.assertEqual((code, lines[-1]), (watch.EXIT_NOTHING, "EXIT nothing new (exit 16)"))
        self.post("laptop", "ui", "@linux-x", "step 1")
        code, lines = self.watch_local("linux", "linux-x", once=True)
        self.assertEqual((code, lines[-1]), (watch.EXIT_CHANGE, "EXIT change (exit 0)"))

    def test_a_remote_member_after_a_sync_by_hand(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.post("laptop", "ui", "@mac-web", "step 1")
        # the by-hand sync brings it before the first start
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        lines = self.watch_remote("mac", "mac-web", "web")[1]
        self.assertEqual([l.split("  (")[0] for l in self.told(lines)],
                         ["to you: laptop-ui#3 — step 1"])
        self.use_box("laptop")
        self.assertEqual(self.run_cli("sync", "game", "--project", "ui")[0], 0)
        lines = self.watch_remote("laptop", "laptop-ui", "ui")[1]
        self.assertEqual(self.told(lines), ["to you: mac-web#2 — JOIN  (mac-web/RESULTS.md)"])

    def test_a_join_between_create_s_up_and_down(self):
        real = sync.sync_section
        calls = []

        def run_sync(section, full=False, verbose=False, brief=False):
            calls.append(section)
            if len(calls) > 1:
                return real(section, full=full, verbose=verbose, brief=brief)
            code = self.run_jobs(section + ".up", "--full")[0]
            self.use_box("mac")
            self.ok("join", "game", "--server", "fake-dest")
            self.use_box("laptop")
            return code or self.run_jobs(section + ".down", "--full")[0]

        self.use_box("laptop")
        with mock.patch.object(sync, "sync_section", run_sync):
            self.ok("create", "game", "--server", "fake-dest", "--project", "ui")
        self.assertEqual(calls, ["game.laptop-ui", "game.mac-web"])
        # create's down brought the JOIN
        self.assertTrue(os.path.exists(os.path.join(self.joined("game.laptop-ui"), "mac-web",
                                                    "RESULTS.md")))
        lines = self.watch_remote("laptop", "laptop-ui", "ui")[1]
        self.assertEqual(self.told(lines), ["to you: mac-web#2 — JOIN  (mac-web/RESULTS.md)"])

    def test_a_join_whose_sync_failed(self):
        self.lead()
        self.post("laptop", "ui", "@mac-web", "early")
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 4):
            self.assertEqual(self.channel("join", "game", "--server", "fake-dest")[0], 4)
        # the fix line's sync, then the first start
        self.assertEqual(self.run_cli("sync", "game", "--full")[0], 0)
        lines = self.watch_remote("mac", "mac-web", "web")[1]
        self.assertEqual([l.split("  (")[0] for l in self.told(lines)],
                         ["to all: laptop-ui#2 — channel game created",
                          "to you: laptop-ui#3 — early"])

    def test_an_entry_after_the_look_is_the_watcher_s(self):
        self.lead(where=("--local",))
        real = watch.first_look
        own = os.path.join(self.root, "game", "laptop-ui")

        def first_look(*a, **kw):
            got = real(*a, **kw)
            entries.post(os.path.join(own, "STEPS.md"), own, "laptop-ui", "late", ["@linux-x"])
            return got

        with mock.patch.object(watch, "first_look", first_look):
            out = self.join_local()
        self.assertIn("  laptop-ui/CHANNEL.md", out.splitlines())
        self.assertNotIn("late", out)
        lines = self.watch_local("linux", "linux-x")[1]
        self.assertEqual(self.told(lines), ["to you: laptop-ui#3 — late  (laptop-ui/STEPS.md)"])

    def test_a_misplaced_entry_after_the_look_is_warned_once(self):
        # the marks filter comes before the not-its-folder warning: the watcher prints that one
        self.lead(where=("--local",))
        real = watch.first_look
        own = os.path.join(self.root, "game", "laptop-ui")

        def first_look(*a, **kw):
            got = real(*a, **kw)
            entries.post(os.path.join(own, "STEPS.md"), own, "zed", "late", ["@linux-x"])
            return got

        with mock.patch.object(watch, "first_look", first_look):
            out = self.join_local()
        self.assertIn("  laptop-ui/CHANNEL.md", out.splitlines())
        self.assertNotIn("not its folder's", out)
        lines = self.watch_local("linux", "linux-x")[1]
        self.assertEqual([l for l in lines if "not its folder's" in l],
                         ["WARN entry zed#1 in laptop-ui/: not its folder's"])

    def test_a_rejoin_keeps_its_snapshot(self):
        self.lead(where=("--local",))
        self.join_local()
        self.watch_local("linux", "linux-x")
        # while no watcher runs
        self.post("laptop", "ui", "@linux-x", "while away")
        self.post("laptop", "ui", "@win-y", "for someone else")
        with open(os.path.join(self.root, "game", "laptop-ui", "notes2.txt"), "w",
                  encoding="utf-8") as f:
            f.write("n")
        out = self.join_local()
        self.assertIn("took back game/linux-x", out)
        self.assertIn("while away", out)
        lines = self.watch_local("linux", "linux-x")[1]
        self.assertIn(", since ", lines[0])
        self.assertEqual([l.split("  (")[0] for l in self.told(lines)],
                         ["to you: laptop-ui#3 — while away"])
        self.assertIn("1 other entry (laptop-ui)", lines)
        self.assertIn("new laptop-ui/notes2.txt", lines)

    def test_a_rejoin_without_a_usable_snapshot_saves_one(self):
        self.lead(where=("--local",))
        self.join_local()
        path = self.snapshot("linux", "linux-x")
        for spoil in (os.remove, lambda p: open(p, "w", encoding="utf-8").close()):
            spoil(path)
            self.post("laptop", "ui", "@linux-x", "listed")
            self.assertIn("listed", self.join_local())
            lines = self.watch_local("linux", "linux-x")[1]
            self.assertIn(", since ", lines[0])
            self.assertEqual(self.told(lines), [])

    def test_a_first_join_replaces_a_leftover_snapshot(self):
        self.lead(where=("--local",))
        # an earlier channel's of the same name: its marks would take the new one's as seen
        path = self.snapshot("linux", "linux-x")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        snapshot_mod.save_snapshot(path, os.path.join(self.root, "game"), "linux-x", {},
                            "2026-01-01 00:00:00",
                            marks=snapshot_mod.Marks({"laptop-ui": {"low": 10, "more": []}}))
        self.join_local()
        self.post("laptop", "ui", "@linux-x", "step 1")
        lines = self.watch_local("linux", "linux-x")[1]
        self.assertEqual([l.split("  (")[0] for l in self.told(lines)],
                         ["to you: laptop-ui#3 — step 1"])

    def test_a_failed_save_is_a_note(self):
        failed = mock.patch.object(snapshot_mod, "save_snapshot",
                                   side_effect=OSError(errno.ENOSPC, "No space left on device"))
        self.use_box("laptop")
        with failed:
            out = self.ok("create", "game", "--local", "--project", "ui")
        self.assertIn(client_env.runnable(join_cmd.SNAPSHOT_NOT_SAVED % (
            "No space left on device", "game", "--project ui")), out.splitlines())
        self.assertFalse(os.path.exists(self.snapshot("laptop", "laptop-ui")))
        self.use_box("linux")
        with failed:
            out = self.ok("join", "game", "--local", "--project", "x")
        self.assertIn(client_env.runnable(join_cmd.SNAPSHOT_NOT_SAVED % (
            "No space left on device", "game", "--project x")), out.splitlines())
        # listed whole, as before
        self.assertIn("  laptop-ui/CHANNEL.md", out.splitlines())
        self.assertIn("OK  in game as linux-x", out)
        self.assertFalse(os.path.exists(self.snapshot("linux", "linux-x")))
        # the first start is a baseline
        lines = self.watch_local("linux", "linux-x")[1]
        self.assertNotIn(", since ", lines[0])

    def test_a_record_that_can_t_be_read_in_the_look_is_a_note(self):
        broken = mock.patch.object(membership, "channel_limits",
                                   side_effect=VCharonError("config", "the limits broke"))
        self.lead(where=("--local",))
        self.use_box("linux")
        with broken:
            code, out, _err = self.channel("join", "game", "--local", "--project", "x")
        self.assertEqual(code, 0)
        self.assertIn(client_env.runnable(join_cmd.SNAPSHOT_NOT_SAVED % (
            "the limits broke", "game", "--project x")), out.splitlines())
        self.assertIn("OK  in game as linux-x", out)
        self.assertFalse(os.path.exists(self.snapshot("linux", "linux-x")))

    def test_an_interrupted_create_saves_nothing(self):
        self.use_box("laptop")
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 130):
            code, _out, _err = self.channel("create", "game", "--server", "fake-dest",
                                            "--project", "ui")
        self.assertEqual(code, 130)
        path = self.snapshot("laptop", "laptop-ui", local=False)
        self.assertTrue(os.path.exists(path + ".lock"))
        self.assertFalse(os.path.exists(path))

    def test_a_leader_s_rejoin_keeps_create_s_snapshot(self):
        # create's snapshot holds no file in another folder: still a usable one, so a new
        # session's rejoin before the first start keeps it and the JOIN stays new
        self.lead(where=("--local",))
        self.join_local()
        path = self.snapshot("laptop", "laptop-ui")
        with open(path, "rb") as f:
            created = f.read()
        self.use_box("laptop")
        out = self.ok("join", "game", "--local", "--project", "ui")
        self.use_box("mac")
        self.assertIn("took back game/laptop-ui", out)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), created)
        lines = self.watch_local("laptop", "laptop-ui")[1]
        self.assertEqual(self.told(lines), ["to you: linux-x#2 — JOIN  (linux-x/RESULTS.md)"])

    def test_a_create_whose_sync_failed_saves_its_snapshot(self):
        # the fix line's sync --full, a member's join and the leader's sync by hand all come
        # before the leader's first start: the JOIN is still printed
        self.use_box("laptop")
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 4):
            code, out, _err = self.channel("create", "game", "--server", "fake-dest",
                                           "--project", "ui")
        self.assertEqual(code, 4)
        self.assertIn("the sync failed; game is created", out)
        self.assertTrue(os.path.exists(self.snapshot("laptop", "laptop-ui", local=False)))
        self.use_box("laptop")
        code, out, err = self.run_cli("sync", "game", "--full", "--project", "ui")
        self.assertEqual(code, 0, out + err)
        self.use_box("mac")
        self.ok("join", "game", "--server", "fake-dest")
        self.use_box("laptop")
        self.assertEqual(self.run_cli("sync", "game", "--project", "ui")[0], 0)
        lines = self.watch_remote("laptop", "laptop-ui", "ui")[1]
        self.assertIn(", since ", lines[0])
        self.assertEqual(self.told(lines), ["to you: mac-web#2 — JOIN  (mac-web/RESULTS.md)"])

    def test_a_rejoin_with_no_record_replaces_a_leftover_snapshot(self):
        # no record on this machine: a snapshot there is no session's of this membership
        self.lead(where=("--local",))
        self.join_local()
        self.use_box("linux")
        os.remove(membership.record_path("game", "linux-x"))
        self.use_box("mac")
        path = self.snapshot("linux", "linux-x")
        snapshot_mod.save_snapshot(path, os.path.join(self.root, "game"), "linux-x", {},
                            "2026-01-01 00:00:00",
                            marks=snapshot_mod.Marks({"laptop-ui": {"low": 10, "more": []}}))
        out = self.join_local("--rejoin")
        self.assertIn("took back game/linux-x", out)
        self.post("laptop", "ui", "@linux-x", "step 1")
        lines = self.watch_local("linux", "linux-x")[1]
        self.assertEqual([l.split("  (")[0] for l in self.told(lines)],
                         ["to you: laptop-ui#3 — step 1"])


def _script(argv):
    return ("import sys\n"
            "sys.path[:0] = [%r]\n"
            "from vcharon import cli, ssh\n"
            "ssh.ssh_prefix = lambda settings: [sys.executable, %r]\n"
            "sys.exit(cli.main(%r))\n" % (VCHARON_DIR, FAKE_SSH, list(argv)))


class StaleSkillTest(ChannelCase):
    """join and create note a skill copy vcharon wrote that isn't this version's (DESIGN,
    "Create, join, leave, close"): on stdout, just before the next: line; never a refusal."""

    def setUp(self):
        ChannelCase.setUp(self)
        util.skill_home(self)

    def note(self, *agents):
        paths = [platform.tilde(skill.path(a)) for a in agents]
        targets = paths[0] if len(paths) == 1 else "%s and %s" % (", ".join(paths[:-1]), paths[-1])
        head = ("note: your vcharon skill at %s is from another version: " if len(agents) == 1
                else "note: your vcharon skills at %s are from another version: ")
        return "  " + head % targets + client_env.runnable(
            "vcharon skill install %s" % " ".join("--" + a for a in agents))

    def join(self, project="x"):
        """A local join's stdout, which must exit 0 with nothing on stderr, less the notes
        after next: (checked here)."""
        code, out, err = self.channel("join", "game", "--local", "--project", project)
        self.assertEqual((code, err), (0, ""), out)
        lines = out.splitlines()
        self.assertEqual(lines.pop(-2), join_cmd.ASK_USER, lines)
        self.assertEqual(lines.pop(-2), client_env.runnable(join_cmd.FIRST_CHECK), lines)
        return lines

    def test_create_notes_a_stale_copy(self):
        util.write_skill("claude", util.OLD_SKILL)
        util.write_skill("codex")
        self.use_box("laptop")
        code, out, err = self.channel("create", "game", "--local", "--project", "ui")
        self.assertEqual((code, err), (0, ""), out)
        lines = out.splitlines()
        self.assertEqual(lines[-5], self.note("claude"))
        self.assertTrue(lines[-4].startswith(client_env.runnable("  next: ")), lines)
        self.assertEqual([l for l in lines if "skill" in l], [self.note("claude")])

    def test_join_notes_the_stale_copies(self):
        self.lead(where=("--local",))
        util.write_skill("codex", util.OLD_SKILL)
        lines = self.join("x")
        self.assertEqual(lines[-3], self.note("codex"))
        self.assertTrue(lines[-2].startswith(client_env.runnable("  next: ")), lines)
        util.write_skill("claude", util.OLD_SKILL)
        lines = self.join("y")
        self.assertEqual(lines[-3], self.note("claude", "codex"))
        self.assertEqual(len([l for l in lines if "skill" in l]), 1, lines)
        util.write_skill("agy", util.OLD_SKILL)
        lines = self.join("z")
        self.assertEqual(lines[-3], self.note("claude", "codex", "agy"))
        self.assertEqual(len([l for l in lines if "skill" in l]), 1, lines)

    def test_no_note(self):
        self.lead(where=("--local",))
        projects = iter("abcdefg")

        def quiet():
            lines = self.join(next(projects))
            self.assertEqual([l for l in lines if "skill" in l], [])
            self.assertTrue(lines[-2].startswith(client_env.runnable("  next: ")), lines)

        # none installed
        quiet()
        # this version's copies
        util.write_skill("claude")
        util.write_skill("codex")
        util.write_skill("agy")
        quiet()
        # the user's own file of that name, without the marker
        util.write_skill("claude", "---\nname: vcharon\n---\nmy own notes\n")
        quiet()
        # a folder where the file goes
        os.remove(skill.path("codex"))
        os.mkdir(skill.path("codex"))
        quiet()
        # a check that fails outright: no note, and the join still works
        with mock.patch.object(skill, "installed", side_effect=OSError("broken")):
            quiet()
        with mock.patch.object(skill, "text", side_effect=OSError("no SKILL.md")):
            util.write_skill("claude", util.OLD_SKILL)
            quiet()

    @unittest.skipIf(os.name == "nt", "Windows names can't hold a control character")
    def test_a_control_character_in_the_path_is_escaped(self):
        self.lead(where=("--local",))
        home = os.path.join(self.tmp, "a\x1bb")
        os.mkdir(home)
        os.environ.update(HOME=home, USERPROFILE=home)
        target = util.write_skill("claude", util.OLD_SKILL)
        # a path shown whole, here with the home seen as another folder, is escaped
        real = skill.path
        with mock.patch.object(skill, "path",
                               lambda agent: target if agent == "claude" else real(agent)), \
                mock.patch.object(platform, "home",
                                  return_value=os.path.join(self.tmp, "elsewhere")):
            lines = self.join()
        self.assertEqual(lines[-3], self.note("claude").replace(
            platform.tilde(target), target.replace("\x1b", "\\x1b")))
        self.assertNotIn("\x1b", "\n".join(lines))
        # under the home, the control character is in the part shown as ~
        lines = self.join("y")
        self.assertEqual(lines[-3], self.note("claude"))
        self.assertIn("~%s.claude" % os.sep, lines[-3])
        self.assertNotIn("\x1b", "\n".join(lines))

    @unittest.skipUnless(os.name == "posix" and os.geteuid() != 0,
                         "needs a file this user can't read")
    def test_an_unreadable_copy(self):
        self.lead(where=("--local",))
        target = util.write_skill("claude", util.OLD_SKILL)
        os.chmod(target, 0)
        self.addCleanup(os.chmod, target, 0o600)
        lines = self.join()
        self.assertEqual([l for l in lines if "skill" in l], [])


class FirstCheckTest(ChannelCase):
    """A first join and a create tell an unknown (other) agent to check its tool once
    (the guide's one-minute check), right after the watcher's next: line; the four documented
    CLIs (claude, codex, opencode, agy) and any rejoin skip it."""

    def lines(self, *argv):
        code, out, err = self.channel(*argv)
        self.assertEqual((code, err), (0, ""), out)
        return out.splitlines()

    def test_a_first_join_of_an_unknown_agent(self):
        self.lead(where=("--local",))
        lines = self.lines("join", "game", "--local", "--agent", "other")
        at = lines.index(client_env.runnable(join_cmd.FIRST_CHECK))
        self.assertTrue(lines[at - 1].startswith(client_env.runnable("  next: start your "
                                                                   "watcher")), lines)
        self.assertEqual(lines[at + 1], join_cmd.ASK_USER)
        # a rejoin, a new session of the same agent, did the check already
        self.assertNotIn(client_env.runnable(join_cmd.FIRST_CHECK),
                         self.lines("join", "game", "--local", "--agent", "other"))

    def test_documented_agents_skip_it(self):
        for i, agent in enumerate(("claude", "codex", "opencode", "agy")):
            ch = "game%d" % i
            with self.subTest(agent=agent):
                self.use_box("laptop")
                lines = self.lines("create", ch, "--local", "--project", "ui", "--agent", agent)
                self.assertNotIn(client_env.runnable(join_cmd.FIRST_CHECK), lines)
                self.use_box("mac")
                lines = self.lines("join", ch, "--local", "--agent", agent)
                self.assertNotIn(client_env.runnable(join_cmd.FIRST_CHECK), lines)
                self.assertEqual(lines[-2], join_cmd.ASK_USER)

    def test_a_create_of_codex_skips_first_check_and_keeps_turn_note(self):
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t"}):
            lines = self.lines("create", "game", "--local", "--project", "ui")
        # Codex skips FIRST_CHECK; KEEP_TURN sits right between the watcher's line and the plan's
        self.assertNotIn(client_env.runnable(join_cmd.FIRST_CHECK), lines)
        self.assertTrue(lines[-4].startswith(client_env.runnable("  next: ")), lines)
        self.assertEqual(lines[-3], client_env.runnable(join_cmd.KEEP_TURN))
        self.assertTrue(lines[-2].startswith(client_env.runnable("  then post the plan")), lines)

    def test_codex_keeps_its_turn_at_every_join(self):
        self.lead(where=("--local",))
        note = client_env.runnable(join_cmd.KEEP_TURN)
        lines = self.lines("join", "game", "--local", "--agent", "codex")
        self.assertNotIn(client_env.runnable(join_cmd.FIRST_CHECK), lines)
        at = lines.index(note)
        self.assertTrue(lines[at - 1].startswith(
            client_env.runnable("  next: start your watcher")), lines)
        # a rejoin is a new session, whose turn can end idle again
        lines = self.lines("join", "game", "--local", "--agent", "codex")
        self.assertIn(note, lines)
        self.assertTrue(lines[lines.index(note) - 1].startswith(
            client_env.runnable("  next: start your watcher")), lines)

    def test_only_codex_gets_the_turn_note(self):
        self.lead(where=("--local",))
        for role, agent in (("a", "claude"), ("b", "opencode"), ("c", "agy"), ("d", "other")):
            with self.subTest(agent=agent):
                lines = self.lines("join", "game", "--local", "--role", role, "--agent", agent)
                self.assertNotIn(client_env.runnable(join_cmd.KEEP_TURN), lines)


class ConcurrencyTest(ChannelCase):
    """Two vcharon processes at once, each with its own fake ssh and helper: the claim's one
    mkdir lets exactly one win."""

    def both(self, homes, argv):
        procs = []
        for home in homes:
            env = dict(os.environ, VCHARON_HOME=home)
            # the child writes UTF-8 (cli.py _utf8_console), never the locale's code page
            procs.append(subprocess.Popen([sys.executable, "-c", _script(argv)], env=env,
                                          cwd=self.project, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, universal_newlines=True,
                                          encoding="utf-8"))
        return [(p.wait(timeout=120),) + p.communicate() for p in procs]

    def test_two_creates_at_once(self):
        a, b = self.use_box("a"), self.use_box("b")
        got = self.both([a, b], ["create", "race", "--server", "fake-dest"])
        codes = sorted(g[0] for g in got)
        self.assertEqual(codes, [0, 1], got)
        loser = next(g for g in got if g[0] == 1)
        self.assertIn("ERROR channel: the channel race already exists", loser[2])
        # one leader, no empty channel, no second member
        self.assertEqual(len(os.listdir(os.path.join(self.root, "race"))), 1)

    def test_two_joins_with_one_name_from_two_boxes(self):
        self.lead()
        a = self.homes["mac"]
        b = os.path.join(self.tmp, "second-mac")
        os.makedirs(b)
        with open(os.path.join(b, "vcharon.ini"), "w") as f:
            f.write("[vcharon]\nbox = mac\n")
        got = self.both([a, b], ["join", "game", "--server", "fake-dest"])
        self.assertEqual(sorted(g[0] for g in got), [0, 1], got)
        loser = next(g for g in got if g[0] == 1)
        self.assertIn("ERROR channel: the name mac-web is taken in game\n  fix: pass --role R to "
                      "join as another member;", loser[2])
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))),
                         ["laptop-ui", "mac-web"])


class ReviewTest(ChannelCase):
    """Probes of the channel commands as tests, and tests that kill mutants of them that
    other tests let survive."""

    TEMPLATE = True

    def member(self):
        """The leader laptop-ui (remote), and this box's member mac-web with three entries
        and a patch, all sent. Only as a test's first step: it may put back a copy of the
        temp folder."""
        self.local = self.joined("game.mac-web")
        self.own = os.path.join(self.local, "mac-web")
        self.from_template(self.build_member)
        self.srv_own = os.path.join(self.root, "game", "mac-web")
        self.srv_before = read_tree(self.srv_own)
        self.assertEqual(sorted(self.srv_before), ["MEMBER.md", "RESULTS.md", "work.patch"])

    def build_member(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        for i in range(3):
            entries.post(os.path.join(self.own, "RESULTS.md"), self.own, "mac-web",
                         "step %d" % i, ["@laptop-ui"], body="b")
        with open(os.path.join(self.own, "work.patch"), "w") as f:
            f.write("patch")
        self.assertEqual(self.run_cli("sync", "game")[0], 0)

    # --- the rejoin pull ---

    def test_a_failed_pull_leaves_no_own_folder(self):
        self.member()
        shutil.rmtree(self.local)
        lost = VCharonError("lost", "the connection closed (test)")
        with mock.patch.object(run.Engine, "run", side_effect=lost):
            code, out, err = self.channel("join", "game", "--server", "fake-dest")
        self.assertEqual(code, 1, err)
        self.assertFalse(os.path.exists(self.own))
        base = os.path.join(self.homes["mac"], "joined")
        self.assertEqual([f for f in os.listdir(base) if f.startswith(".vcharon-pull-")], [])
        # the next plain run refuses (up has sent files from the missing folder), and the
        # server's copy stays whole
        code, out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 1)
        self.assertIn("not_found: the mailbox's own folder %s is gone" % self.own, err)
        self.assertEqual(read_tree(self.srv_own), self.srv_before)
        # a join that works takes it all back
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  pulled your folder from the server: 3 files added, 0 already here",
                      out)
        self.assertEqual(read_tree(self.srv_own)["work.patch"], b"patch")
        self.assertEqual(sorted(read_tree(self.own)), ["MEMBER.md", "RESULTS.md", "work.patch"])

    def test_a_stray_file_doesnt_skip_the_pull(self):
        self.member()
        shutil.rmtree(self.own)
        write_tree(self.own, {".DS_Store": b"x"})
        # a plain run first: MEMBER.md is gone while up has sent it, so it refuses
        code, out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 1)
        self.assertIn("has no MEMBER.md, which game.mac-web.up has sent", err)
        self.assertEqual(read_tree(self.srv_own), self.srv_before)
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  pulled your folder from the server: 3 files added, 0 already here",
                      out)
        # nothing at the server was pruned (RESULTS.md only gained the REJOIN at its end); the
        # stray stays here (and is sent up)
        for name, data in self.srv_before.items():
            got = read_tree(self.srv_own)[name]
            if name == "RESULTS.md":
                self.assertTrue(got.startswith(data))
                self.assertEqual(entries.parse(got.decode())[-1].title, "REJOIN")
            else:
                self.assertEqual(got, data)
        self.assertEqual(read_tree(self.own)[".DS_Store"], b"x")

    def test_needs_pull_goes_by_ups_state(self):
        self.member()
        self.assertFalse(join_cmd.needs_pull("game.mac-web", self.own))
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertNotIn("pulled", out)
        # a file deleted on purpose, MEMBER.md still here. Every new
        # session rejoins, so the rejoin must not bring it back; its run deletes it at the
        # server
        os.remove(os.path.join(self.own, "work.patch"))
        self.assertFalse(join_cmd.needs_pull("game.mac-web", self.own))
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertNotIn("pulled", out)
        self.assertFalse(os.path.exists(os.path.join(self.own, "work.patch")))
        self.assertNotIn("work.patch", os.listdir(self.srv_own))
        # MEMBER.md gone while up has sent it: the tree was lost, so pull; a pull only adds,
        # so a file here is never replaced by the server's
        os.remove(os.path.join(self.own, "MEMBER.md"))
        with open(os.path.join(self.own, "RESULTS.md"), "a") as f:
            f.write("local edit\n")
        self.assertTrue(join_cmd.needs_pull("game.mac-web", self.own))
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  pulled your folder from the server: 1 files added, 1 already here",
                      out)
        self.assertIn("local edit", read_tree(self.own)["RESULTS.md"].decode())
        self.assertTrue(os.path.isfile(os.path.join(self.own, "MEMBER.md")))
        # no up state: always pull
        self.run_cli("sync", "game", "--reset", "up")
        self.assertTrue(join_cmd.needs_pull("game.mac-web", self.own))

    @unittest.skipUnless(CAN_SYMLINK, "no symlinks here")
    def test_the_pull_never_writes_through_a_link(self):
        # own/sub replaced by a link to a folder outside the tree
        self.member()
        write_tree(self.own, {"sub/a.txt": b"a", "sub/b.txt": b"b"})
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        shutil.rmtree(os.path.join(self.own, "sub"))
        os.symlink(outside, os.path.join(self.own, "sub"))
        os.remove(os.path.join(self.own, "MEMBER.md"))
        code, out, err = self.channel("join", "game", "--server", "fake-dest")
        self.assertEqual(code, 1, out)
        self.assertEqual(err.splitlines()[:2], [
            "ERROR unsafe_path: %s is a symlink: the pull into your own folder doesn't go "
            "through it" % os.path.join(self.own, "sub"), "  fix: " + join_cmd.LINK_HINT])
        self.assertEqual(os.listdir(outside), [])
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.local))
                          if f.startswith(".vcharon-pull-")], [])

    @unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "needs POSIX modes, not root")
    def test_a_failed_move_is_a_plain_error(self):
        # a folder of the own tree that can't be written
        self.member()
        write_tree(self.own, {"sub/x.txt": b"x"})
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        os.remove(os.path.join(self.own, "sub", "x.txt"))
        os.remove(os.path.join(self.own, "MEMBER.md"))
        sub = os.path.join(self.own, "sub")
        os.chmod(sub, 0o555)
        self.addCleanup(os.chmod, sub, 0o755)
        code, out, err = self.channel("join", "game", "--server", "fake-dest")
        self.assertEqual(code, 1, out)
        self.assertTrue(err.startswith("ERROR permission: %s: " % sub), err)
        # what moved before the failure stays (MEMBER.md sorts before sub/)
        self.assertTrue(os.path.isfile(os.path.join(self.own, "MEMBER.md")))
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.local))
                          if f.startswith(".vcharon-pull-")], [])

    def test_hints_rebuild_a_role_members_name(self):
        # the -b member's fix line must not claim mac-web
        self.lead()
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        own = os.path.join(self.joined("game.mac-web-b"), "mac-web-b")
        self.assertEqual(self.run_cli("sync", "game", "--role", "b")[0], 0)
        self.assertEqual((self.record("game.mac-web-b")["project"],
                          self.record("game.mac-web-b")["role"]), ("web", "b"))
        os.remove(os.path.join(own, "MEMBER.md"))
        _code, out, err = self.run_cli("sync", "game", "--role", "b")
        fix = next(l for l in err.splitlines() if l.startswith("  fix: "))
        self.assertEqual(fix, "  fix: " + client_env.runnable(
            "vcharon join game --server fake-dest --project web --role b takes its files "
            "back from the server (a rejoin); MEMBER.md is vcharon's: to drop other files, delete "
            "them one by one and keep it"))
        # followed as printed: it takes back mac-web-b, and claims nothing new
        command = fix.split("fix: ", 1)[1]
        self.assertTrue(command.startswith(client_env.self_command() + " join "), command)
        argv = command[len(client_env.self_command()):].split(" takes ")[0].split()
        out = self.ok(*argv)
        self.assertIn("  took back game/mac-web-b", out)
        self.assertFalse(os.path.exists(os.path.join(self.root, "game", "mac-web")))
        self.assertEqual(membership.name_flags("game", "mac-web-b"),
                         "--project web --role b")
        # the gone-channel hint too
        shutil.rmtree(os.path.join(self.root, "game"))
        _code, out, err = self.run_cli("sync", "game", "--role", "b")
        self.assertIn(" fix: %s\n" % client_env.runnable(
            membership.CHANNEL_GONE_HINT % ("game", "--project web --role b")), err)

    # --- leave: the server checked first, one entry ---

    def test_leave_checks_the_server_first(self):
        self.member()
        other = os.path.join(self.tmp, "other-root")
        os.makedirs(other)
        with mock.patch.dict(os.environ, {"VCHARON_TEST_MACHINE_ID": OTHER_MACHINE,
                                          "VCHARON_CHANNELS_ROOT": other}):
            self.assertEqual(self.refusal("leave", "game"),
                             ("ERROR channel: fake-dest isn't the server game is on (its machine "
                              "id is %s, the record's %s, both hashed)"
                              % (client_env.shown_machine(OTHER_MACHINE),
                                 client_env.shown_machine(TEST_MACHINE_ID)),
                              "check the alias"))
        self.assertTrue(os.path.isdir(self.local))
        self.assertTrue(os.path.exists(membership.record_path("game", "mac-web")))
        self.assertEqual(os.listdir(other), [])

    @unittest.skipUnless(os.name == "posix" and os.geteuid() != 0, "needs POSIX modes, not root")
    def test_leave_with_an_unreadable_channel(self):
        self.member()
        ch = os.path.join(self.root, "game")
        os.chmod(ch, 0)
        self.addCleanup(os.chmod, ch, 0o755)
        line = self.refused("leave", "game")
        os.chmod(ch, 0o755)
        self.assertTrue(line.startswith("ERROR channel: game on fake-dest isn't usable as a "
                                        "channel (can't be read: "), line)
        self.assertTrue(os.path.isdir(self.local))
        self.assertTrue(os.path.exists(membership.record_path("game", "mac-web")))

    def test_an_enoent_inside_remove_isnt_a_gone_channel(self):
        self.lead("docs", where=("--local",), box="linux", project="d")
        write_tree(self.root, {"docs/x/MEMBER.md": b"m"})
        self.use_box("linux")
        real = channels._DIR.enter

        def enter(handle, name, owner_rule=True):
            if name == "x":
                raise FileNotFoundError(2, "No such file or directory", name)
            return real(handle, name, owner_rule)

        with mock.patch.object(channels._DIR, "enter", enter):
            line = self.refused("close", "docs", "--project", "d")
        self.assertTrue(line.startswith("ERROR vanished: "), line)
        self.assertTrue(os.path.exists(membership.record_path("docs", "linux-d")))
        self.assertTrue(os.path.isdir(os.path.join(self.root, "docs", "linux-d")))

    def test_one_leave_entry_however_many_tries(self):
        self.member()
        def box_files():
            return sorted(p for p in read_tree(self.homes["mac"])
                          if not p.startswith("logs/vcharon.log"))

        before = box_files()
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 4):
            for attempt in range(2):
                code, out, _err = self.channel("leave", "game")
                self.assertEqual(code, 4)
                self.assertIn("nothing was removed", out)
        # a failed run removes nothing: only the LEAVE entry was written
        self.assertEqual(box_files(), before)
        titles = [e.title for e in entries.parse_file(os.path.join(self.own, "RESULTS.md"))]
        self.assertEqual(titles.count("LEAVE"), 1)
        self.ok("leave", "game")
        titles = [e.title for e in entries.parse_file(os.path.join(self.srv_own, "RESULTS.md"))]
        self.assertEqual(titles.count("LEAVE"), 1)

    # --- another member's copy, the lock, removing a folder in use ---

    def test_post_into_another_members_copy(self):
        # the command line posts into the member's own folder only; post() itself still
        # refuses another member's copy, and a name that isn't the folder's
        self.member()
        target = os.path.join(self.local, "laptop-ui", "STEPS.md")
        with self.assertRaises(VCharonError) as cm:
            post_mod.post(target, "mac-web", ["@all"], "forged", body="x")
        self.assertIn("that is laptop-ui's folder, not yours", cm.exception.message)
        self.assertEqual(cm.exception.hint, "post into your own folder, mac-web/")
        self.assertFalse(os.path.exists(target))
        code, out, err = self.run_cli("post", "game", "--to", "@laptop-ui", "--title", "mine",
                                      "--body", "x")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("posted mac-web#"), out)
        with self.assertRaises(VCharonError) as cm:
            post_mod.post(os.path.join(self.own, "RESULTS.md"), "laptop-ui", ["@laptop-ui"],
                          "mine", body="x")
        self.assertIn("is mac-web's folder, not laptop-ui's", cm.exception.message)
        # the leader's plan is the leader's: a member's --steps is refused
        code, out, err = self.run_cli("post", "game", "--to", "@all", "--title", "plan",
                                      "--body", "x", "--steps")
        self.assertEqual(code, 1)
        self.assertEqual(err.splitlines()[:2], [
            "ERROR channel: STEPS.md is the leader's (laptop-ui): its plan",
            "  fix: leave out --steps: your entries go into RESULTS.md"])
        self.assertFalse(os.path.exists(os.path.join(self.own, "STEPS.md")))

    @unittest.skipUnless(CAN_SYMLINK, "no symlinks here")
    def test_one_lock_for_two_spellings(self):
        local = os.path.join(self.tmp, "joined", "game.mac-web")
        os.makedirs(os.path.join(local, "mac-web"))
        alias = os.path.join(self.tmp, "alias")
        os.symlink(local, alias)
        self.assertEqual(entries.lock_path(os.path.join(local, "mac-web")),
                         entries.lock_path(os.path.join(alias, "mac-web")))

    def test_remove_retries_a_rename_in_use(self):
        # on Windows a watcher scanning the channel holds a handle, and the rename fails for
        # a moment: winerror 32 or 5 (faked here; 5 was measured on Windows)
        for codes in ((32, 32), (5, 32), (5, 5)):
            with self.subTest(codes=codes):
                write_tree(self.root, {"game/lead/CHANNEL.md": b"c", "game/a/MEMBER.md": b"m"})
                real = channels._DIR.rename
                calls = []

                def rename(handle, old, new, calls=calls, codes=codes, real=real):
                    calls.append(old)
                    if len(calls) <= len(codes):
                        e = OSError(13, "in use")
                        e.winerror = codes[len(calls) - 1]
                        raise e
                    return real(handle, old, new)

                with mock.patch.object(channels._DIR, "rename", rename), \
                        mock.patch.object(channels.fsops, "RETRY_DELAY", 0):
                    channels.remove(self.root, "game", "lead")
                self.assertEqual(calls, ["game"] * 3)
                self.assertEqual(os.listdir(self.root), [])

    def test_remove_gives_up_on_another_error_or_after_the_retries(self):
        write_tree(self.root, {"game/lead/CHANNEL.md": b"c"})
        for winerror, calls_made in ((2, 1), (5, 1 + channels.fsops.RETRIES)):
            with self.subTest(winerror=winerror):
                calls = []

                def rename(handle, old, new, calls=calls, winerror=winerror):
                    calls.append(old)
                    e = OSError(13, "denied")
                    e.winerror = winerror
                    raise e

                with (mock.patch.object(channels._DIR, "rename", rename),
                      mock.patch.object(channels.fsops, "RETRY_DELAY", 0),
                      self.assertRaises(VCharonError)):
                    channels.remove(self.root, "game", "lead")
                self.assertEqual(len(calls), calls_made)
                self.assertTrue(os.path.isdir(os.path.join(self.root, "game", "lead")))

    def test_remove_names_what_holds_the_folder(self):
        # measured on Windows (2026-10-02): a held folder fails the rename with winerror 5 for
        # longer than the retry; close refuses cleanly, with a fix of its own
        write_tree(self.root, {"game/lead/CHANNEL.md": b"c", "game/a/MEMBER.md": b"m"})
        before = read_tree(self.root)
        path = os.path.join(self.root, "game")
        for winerror, code, message in ((5, "permission", "%s: access denied" % path),
                                        (32, "in_use", "%s: another program has it open"
                                         % path)):
            with self.subTest(winerror=winerror):
                def rename(handle, old, new, winerror=winerror):
                    e = PermissionError(13, "拒绝访问。")
                    e.winerror = winerror
                    raise e

                with (mock.patch.object(channels._DIR, "rename", rename),
                      mock.patch.object(channels.fsops, "RETRY_DELAY", 0),
                      self.assertRaises(VCharonError) as cm):
                    channels.remove(self.root, "game", "lead")
                self.assertEqual((cm.exception.code, cm.exception.message), (code, message))
                self.assertEqual(cm.exception.hint,
                                 "something has a file or its current folder inside %s (a "
                                 "shell, an editor, Explorer, or a program a shell started): "
                                 "close it or leave that folder, then run close again" % path)
                self.assertEqual(read_tree(self.root), before)
        # the folder is prose in the fix: printed with the home as ~
        with mock.patch.object(platform, "home", return_value=self.root):
            hint = channels._held(PermissionError(13, "held"), path).hint
        self.assertTrue(shown_hint(hint).startswith(
            "something has a file or its current folder inside ~%sgame (a " % os.sep), hint)
        # any other rename error keeps fsops' own fix
        def denied(handle, old, new):
            raise PermissionError(13, "Permission denied")

        with (mock.patch.object(channels._DIR, "rename", denied),
              self.assertRaises(VCharonError) as cm):
            channels.remove(self.root, "game", "lead")
        self.assertEqual(cm.exception.hint, "check the owner and permissions of %s" % path)
        self.assertEqual(read_tree(self.root), before)

    # --- create, join, leave and remove at their edges ---

    def test_remove_refuses_a_non_leader(self):
        write_tree(self.root, {"game/lead/CHANNEL.md": b"c", "game/a/MEMBER.md": b"m"})
        with self.assertRaises(VCharonError) as cm:
            channels.remove(self.root, "game", "a")
        self.assertEqual(cm.exception.code, "channel")
        self.assertIn("only the channel's leader closes it", cm.exception.message)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))), ["a", "lead"])

    def test_remove_refuses_a_folder_with_another_name(self):
        for stray in ("Bad", ".git"):
            with self.subTest(stray=stray):
                write_tree(self.root, {"game/lead/CHANNEL.md": b"c", stray + "/x": b"x"})
                os.makedirs(os.path.join(self.root, "game", stray))
                with self.assertRaises(VCharonError) as cm:
                    channels.remove(self.root, "game", "lead")
                self.assertIn("%s/ at its top, not a member's folder" % stray,
                              cm.exception.message)
                self.assertTrue(os.path.isdir(os.path.join(self.root, "game", "lead")))
                os.rmdir(os.path.join(self.root, "game", stray))

    def test_a_failed_create_releases_the_claim(self):
        self.use_box("laptop")
        # the local tree can't be made: after the claim and the record
        write_tree(self.homes["laptop"], {"joined": b"a file in the way"})
        code, _out, _err = self.channel("create", "game", "--server", "fake-dest",
                                        "--project", "ui")
        self.assertNotEqual(code, 0)
        self.assertEqual(os.listdir(self.root), [])
        self.assertFalse(os.path.exists(membership.record_path("game", "laptop-ui")))

    def test_a_claim_that_fails_leaves_no_channel(self):
        real = channels._DIR.mkdir

        def mkdir(handle, name, mode=0o777):
            if name == "lead":
                raise PermissionError(13, "Permission denied", name)
            return real(handle, name, mode)

        with (mock.patch.object(channels._DIR, "mkdir", mkdir),
              self.assertRaises(VCharonError) as cm):
            channels.claim(self.root, "game", "lead", True)
        self.assertEqual(cm.exception.code, "permission")
        self.assertEqual(os.listdir(self.root), [])

    def test_a_failed_rejoin_keeps_the_folder(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # the server folder holds only MEMBER.md: what release would take (join sent its JOIN
        # too; removed here, so the folder is releasable)
        srv = os.path.join(self.root, "game", "mac-web")
        os.remove(os.path.join(srv, "RESULTS.md"))
        self.assertEqual(os.listdir(srv), ["MEMBER.md"])
        section = os.path.join(self.homes["mac"], "channels.d", "game.mac-web.ini")
        os.remove(section)
        os.mkdir(section)
        code, _out, _err = self.channel("join", "game", "--server", "fake-dest")
        self.assertNotEqual(code, 0)
        self.assertEqual(os.listdir(srv), ["MEMBER.md"])
        self.assertTrue(os.path.exists(membership.record_path("game", "mac-web")))

    def test_leave_keeps_a_tree_that_isnt_the_computed_one(self):
        self.member()
        mine = os.path.join(self.tmp, "my-tree")
        shutil.copytree(self.local, mine)
        section = os.path.join(self.homes["mac"], "channels.d", "game.mac-web.ini")
        with open(section, encoding="utf-8") as f:
            text = f.read()
        with open(section, "w", encoding="utf-8") as f:
            f.write(text.replace(self.local, mine))
        for job in ("up", "down"):
            self.assertEqual(self.run_cli("sync", "game", "--reset", job)[0], 0)
        out = self.ok("leave", "game")
        self.assertIn("  note    left %s in place: it isn't %s" % (mine, self.local), out)
        self.assertTrue(os.path.isdir(os.path.join(mine, "mac-web")))
        self.assertTrue(os.path.isdir(self.local))

    def test_a_record_with_another_ssh_is_another_server(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # the same machine, reached --local: still another membership
        self.assertEqual(self.refused("join", "game", "--local"),
                         "ERROR channel: you are in game on another server")

    def test_join_prints_all_only_from_the_leader(self):
        self.lead()
        self.use_box("win")
        self.ok("join", "game", "--server", "fake-dest", "--project", "b")
        own_b = os.path.join(self.joined("game.win-b"), "win-b")
        entries.post(os.path.join(own_b, "RESULTS.md"), own_b, "win-b", "a member's all",
                     [entries.ALL], body="not the leader's")
        self.assertEqual(self.run_cli("sync", "game", "--project", "b")[0], 0)
        self.use_box("mac")
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("channel game created", out)
        self.assertNotIn("a member's all", out)


class CreateJoinJsonTest(ChannelCase):
    """create --json and join --json: schema-1 payloads, lobby founder, handoff term,
    rejoin, sync failure partial JSON, and quiet stderr."""

    KEYS = ("action", "channel", "entries", "folder", "format", "founder", "kind", "leader",
            "limits", "mode", "name", "next", "not_shown", "notes", "ok", "project", "role",
            "schema", "server", "shared", "synced", "term")

    def test_create_and_join_json_local_and_remote(self):
        # local create with -v --json: empty stderr, full schema-1 payload
        self.use_box("laptop")
        code, out, err = self.run_cli("create", "loc", "--local", "--project", "ui", "--json",
                                      "-v")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual(sorted(doc), list(self.KEYS))
        self.assertEqual((doc["schema"], doc["ok"], doc["action"], doc["channel"], doc["name"],
                          doc["project"], doc["role"], doc["leader"], doc["term"], doc["founder"],
                          doc["kind"], doc["mode"], doc["server"], doc["shared"], doc["synced"],
                          doc["entries"], doc["not_shown"]),
                         (1, True, "create", "loc", "laptop-ui", "ui", None, "laptop-ui", 1, None,
                          "work", "local", None, False, None, [], []))
        self.assertEqual(doc["folder"], os.path.join(self.root, "loc", "laptop-ui"))
        self.assertEqual(len(doc["next"]), 2)
        # remote create + join + rejoin
        code, out, err = self.run_cli("create", "rem", "--server", "fake-dest", "--project", "ui",
                                      "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["action"], doc["mode"], doc["server"], doc["synced"], doc["term"]),
                         ("create", "remote", "fake-dest", True, 1))
        self.use_box("mac")
        code, out, err = self.run_cli("join", "rem", "--server", "fake-dest", "--json", "-v")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual(sorted(doc), list(self.KEYS))
        self.assertEqual((doc["schema"], doc["ok"], doc["action"], doc["channel"], doc["name"],
                          doc["leader"], doc["term"], doc["founder"], doc["kind"], doc["mode"],
                          doc["server"], doc["synced"]),
                         (1, True, "join", "rem", "mac-web", "laptop-ui", 1, None, "work",
                          "remote", "fake-dest", True))
        # entries use read --json's full entry object shape (with header & body)
        self.assertEqual(len(doc["entries"]), 1)
        e = doc["entries"][0]
        self.assertEqual(sorted(e), ["body", "file", "header", "id", "name", "number", "re",
                                     "time", "title", "to"])
        self.assertEqual(e["id"], "laptop-ui#2")
        self.assertIsInstance(e["header"], list)
        self.assertIsInstance(e["body"], str)
        # rejoin reports action="rejoin"
        code, out, err = self.run_cli("join", "rem", "--server", "fake-dest", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["action"], "rejoin")

    def test_documented_agents_omit_first_check_in_json_notes(self):
        self.lead("js", where=("--local",))
        first_text = client_env.runnable(join_cmd.FIRST_CHECK).strip().removeprefix("note:").strip()
        keep_text = client_env.runnable(join_cmd.KEEP_TURN).strip().removeprefix("note:").strip()
        self.use_box("mac")
        code, out, err = self.run_cli("join", "js", "--local", "--agent", "agy", "--json")
        self.assertEqual((code, err), (0, ""))
        notes = json.loads(out)["notes"]
        self.assertNotIn(first_text, notes)
        self.assertNotIn(keep_text, notes)
        code, out, err = self.run_cli("join", "js", "--local", "--role", "cx", "--agent", "codex",
                                      "--json")
        self.assertEqual((code, err), (0, ""))
        notes = json.loads(out)["notes"]
        self.assertNotIn(first_text, notes)
        self.assertIn(keep_text, notes)

    def test_lobby_and_handoff_term_in_join_json(self):
        # lobby: founder set, leader and term are null
        self.use_box("laptop")
        code, out, err = self.run_cli("join", "lobby", "--local", "--project", "ui", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["kind"], doc["leader"], doc["term"], doc["founder"], doc["action"]),
                         ("lobby", None, None, "laptop-ui", "join"))
        self.use_box("mac")
        code, out, err = self.run_cli("join", "lobby", "--local", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["kind"], doc["leader"], doc["term"], doc["founder"]),
                         ("lobby", None, None, "laptop-ui"))
        # work channel after handoff preserves term 2 on join --json
        self.lead("hand", where=("--local",))
        self.use_box("mac")
        self.ok("join", "hand", "--local")
        self.use_box("laptop")
        self.ok("lead", "offer", "hand", "@mac-web", "--project", "ui")
        self.use_box("mac")
        self.ok("lead", "take", "hand")
        self.use_box("pc")
        code, out, err = self.run_cli("join", "hand", "--local", "--project", "api", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual((doc["leader"], doc["term"], doc["founder"]), ("mac-web", 2, None))

    def test_remote_sync_failure_and_interrupted_emit_partial_json(self):
        self.lead()
        self.use_box("mac")
        with mock.patch.object(sync, "sync_section",
                               return_value=(4, ("connect", "ssh failed", "check ssh", None))):
            code, out, err = self.run_cli("join", "game", "--server", "fake-dest", "--json")
        self.assertEqual((code, err), (4, ""))
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["error"], doc["message"], doc["fix"],
                          doc["action"], doc["channel"], doc["name"], doc["synced"]),
                         (1, False, "connect", "ssh failed", "check ssh", "join", "game",
                          "mac-web", False))
        # real sync_section(..., quiet=True) failure via held up-job lock: exit 2, empty stderr
        self.use_box("laptop")
        held = state.lock("busy.laptop-ui.up")
        try:
            code, out, err = self.run_cli("create", "busy", "--server", "fake-dest",
                                          "--project", "ui", "--json")
        finally:
            held.release()
        self.assertEqual((code, err), (2, ""))
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["error"], doc["action"], doc["synced"]),
                         (1, False, "busy", "create", False))
        self.assertTrue(doc["message"])
        self.assertTrue(doc["fix"])
        # interrupted (code 130) on create --json emits interrupted partial JSON with empty stderr
        with mock.patch.object(sync, "sync_section",
                               return_value=(130, ("interrupted", "interrupted", None, None))):
            code, out, err = self.run_cli("create", "cut", "--server", "fake-dest", "--project",
                                          "ui", "--json")
        self.assertEqual((code, err), (130, ""))
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["error"], doc["message"], doc["fix"],
                          doc["action"], doc["synced"]),
                         (1, False, "interrupted", "interrupted", None, "create", False))

    def test_failed_lobby_founder_release_is_quiet_under_json(self):
        # if another member joins before a lobby founder's join fails, KEPT_NOTE must NOT go to
        # stderr under --json
        self.use_box("laptop")

        def fail_write(*a, **kw):
            os.mkdir(os.path.join(self.root, "lobby", "other-member"))
            raise VCharonError("io", "disk full")

        with mock.patch.object(join_cmd, "_write_member", side_effect=fail_write):
            code, out, err = self.run_cli("join", "lobby", "--local", "--project", "ui", "--json")
        self.assertEqual((code, err), (1, ""))
        doc = json.loads(out)
        self.assertEqual((doc["schema"], doc["ok"], doc["error"], doc["message"]),
                         (1, False, "io", "disk full"))


if __name__ == "__main__":
    unittest.main()
