"""The membership a command means (DESIGN, "Which membership"), whoami, list --json, sync,
and fix lines that parse back into the command line (DESIGN, "Fix lines")."""

from __future__ import annotations

import ast
import collections
import datetime
import glob
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from vcharon import (
    VERSION,
    channels,
    charter,
    cli,
    client_env,
    config,
    entries,
    fsops,
    keys,
    membership,
    platform,
    sync,
)
from vcharon.channel_cmd import list_cmd
from vcharon.mailbox import read, stop
from vcharon.proto import VCharonError

from tests.util import CAN_SYMLINK, PACKAGE_DIR, ChannelCase, commands, parse, read_tree, write_tree

# whoami C's last-watched part for a member of this version that never watched
UNWATCHED = "watched -"


class IdentityTest(ChannelCase):
    """post, read, watch, sync, leave, close and whoami find the member by channel + project +
    role, through this box's join records; join and create look there first too."""

    def name_of(self, *argv):
        code, out, err = self.run_cli("whoami", "game", "--json", *argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)["name"]

    def test_by_channel_project_and_role(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        self.assertEqual(self.name_of(), "mac-web")
        self.assertEqual(self.name_of("--role", "b"), "mac-web-b")
        # from elsewhere: --project says which
        os.chdir(self.tmp)
        self.assertEqual(self.name_of("--project", "web"), "mac-web")
        self.assertEqual(self.name_of("--project", "Web", "--role", "b"), "mac-web-b")

    def test_only_role_memberships(self):
        self.lead()
        for role in ("c", "b"):
            self.ok("join", "game", "--server", "fake-dest", "--role", role)
        for verb in (["sync", "game"], ["read", "game"], ["watch", "game"], ["leave", "game"],
                     ["whoami", "game"],
                     ["post", "game", "--to", "@laptop-ui", "--title", "t", "--body", "b"]):
            with self.subTest(verb=verb):
                self.assertEqual(self.refusal(*verb), (
                    "ERROR channel: you are in game from web only with a role",
                    "pass --role b or --role c"))

    def test_none(self):
        self.lead()
        self.assertEqual(self.refusal("sync", "game"), (
            "ERROR channel: you aren't in game as --project web (no join record on this box)",
            client_env.runnable("join it first, with --server ALIAS (or --local on the machine "
                              "that holds the channel): vcharon join game --server ALIAS "
                              "--project web")))
        self.ok("join", "game", "--server", "fake-dest", "--project", "api", "--role", "x")
        self.assertEqual(self.refusal("sync", "game")[1], "pass the --project and --role you "
                         "joined with: --project api --role x")
        # a bad --role or channel is a usage error, before any record is read
        self.assertTrue(self.refused("sync", "game", "--role", "B", code=3).startswith(
            "ERROR config: --role B: 1 to 6 characters"))
        self.assertTrue(self.refused("sync", "Game", code=3).startswith("ERROR config: "))

    def test_a_join_notes_the_other_roles(self):
        # only step 1 runs at join: a forgotten --role makes another member, and says so
        self.lead()
        out = self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        self.assertNotIn("also holds", out)
        # named by its member name and flags, never called the reader's: it may be another
        # session's in this folder (the leader's, say)
        also = ("note: this project also holds game on this machine as %s, another session's "
                "or yours with other flags; that membership stands, and this join is a "
                "separate one")
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertEqual(out.splitlines()[0], also % "mac-web-b (--project web --role b)")
        self.assertEqual(out.splitlines()[1], "vcharon: join game  as mac-web on fake-dest")
        out = self.ok("join", "game", "--server", "fake-dest", "--role", "c")
        self.assertEqual(out.splitlines()[:2], [
            also % "mac-web-b (--project web --role b)",
            also % "mac-web (--project web, no --role)"])
        # a rejoin of a membership found by its record notes them too: a session that joins
        # again with the other agent's flags learns it only here
        out = self.ok("join", "game", "--server", "fake-dest", "--role", "c")
        self.assertEqual(out.splitlines()[:3], [
            also % "mac-web-b (--project web --role b)",
            also % "mac-web (--project web, no --role)",
            "vcharon: join game  as mac-web-c on fake-dest"])
        # another project's memberships aren't this one's
        out = self.ok("join", "game", "--server", "fake-dest", "--project", "api")
        self.assertNotIn("also holds", out)

    def test_a_box_renamed_after_the_join(self):
        # the record keeps the name it joined with: a join after the box changed takes the
        # membership back, and makes no second one
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        out = self.ok("setup", "--box", "macbook")
        self.assertIn("  note: your channels keep the names you joined with", out)
        self.assertEqual(self.name_of(), "mac-web")
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("vcharon: join game  as mac-web on fake-dest", out)
        self.assertIn("  took back game/mac-web; the leader is laptop-ui", out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))),
                         ["laptop-ui", "mac-web"])
        self.assertEqual(sorted(f for f in os.listdir(membership.records_dir())),
                         ["game.mac-web.json"])
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        # whoami without a channel: the name a new join would take, and the one kept
        _code, out, _err = self.run_cli("whoami", "--json")
        doc = json.loads(out)
        self.assertEqual((doc["box"], doc["name"], [c["name"] for c in doc["channels"]]),
                         ("macbook", "macbook-web", ["mac-web"]))
        # create looks too: the leader, renamed, closes as itself
        self.use_box("laptop")
        with open(os.path.join(self.homes["laptop"], "vcharon.ini"), "w") as f:
            f.write("[vcharon]\nbox = lap\n")
        self.assertEqual(self.refusal("create", "game", "--server", "fake-dest", "--project",
                                      "ui")[0],
                         "ERROR channel: the channel game already exists")
        self.assertFalse(os.path.exists(os.path.join(self.root, "game", "lap-ui")))

    def test_two_records_for_one_membership(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        doc = dict(self.record("game.mac-web"), name="mac2-web")
        membership.write_record(doc)
        self.assertEqual(self.refusal("sync", "game"), (
            "ERROR channel: 2 records on this box are for game --project web: mac-web, mac2-web",
            "ask the user which membership is this one"))

    def test_a_broken_record_is_an_error(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        with open(membership.record_path("game", "x"), "w") as f:
            f.write("{")
        line = self.refused("sync", "game", code=3)
        self.assertTrue(line.startswith("ERROR config: the record %s can't be read"
                                        % membership.record_path("game", "x")), line)


class WhoamiTest(ChannelCase):
    def test_the_other_memberships_of_the_project(self):
        # two agents in one folder: a plain whoami is the role-less one's, and names the
        # other, with the flags that find it; that one's names the role-less one
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.ok("join", "game", "--server", "fake-dest", "--role", "codex")
        # another project's membership isn't this one's
        self.ok("join", "game", "--server", "fake-dest", "--project", "api")
        lines = self.run_cli("whoami", "game")[1].splitlines()
        self.assertEqual(lines[2], "  name     mac-web  (--project web)")
        self.assertEqual([line for line in lines if line.startswith("  also ")], [
            "  also     mac-web-codex  (--project web --role codex): this project's other "
            "membership of game here"])
        self.assertTrue(lines[lines.index("  folder   %s" % os.path.join(
            self.joined("game.mac-web"), "mac-web")) + 1].startswith("  also "), lines)
        lines = self.run_cli("whoami", "game", "--role", "codex")[1].splitlines()
        self.assertEqual([line for line in lines if line.startswith("  also ")], [
            "  also     mac-web  (--project web, no --role): this project's other membership "
            "of game here"])
        lines = self.run_cli("whoami", "game", "--project", "api")[1].splitlines()
        self.assertEqual([line for line in lines if line.startswith("  also ")], [])

    def test_a_membership(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        code, out, err = self.run_cli("whoami", "game", "--role", "b", "--json")
        self.assertEqual((code, err), (0, ""))
        tree = self.joined("game.mac-web-b")
        doc = json.loads(out)
        members = doc.pop("members")
        self.assertEqual(doc, {
            "schema": 1, "ok": True,
            "channel": "game", "name": "mac-web-b", "project": "web", "role": "b",
            "leader": "laptop-ui", "term": 1, "founder": None, "leads": False,
            "mode": "remote", "server": "fake-dest", "shared": False,
            "folder": os.path.join(tree, "mac-web-b"), "tree": tree, "kind": "work",
            "box": "mac", "box_source": "config"})
        # a remote member's: this box's copy, the leader's folder as the last sync brought it
        newest = [m.pop("newest") for m in members]
        self.assertEqual(members, [
            {"name": "laptop-ui", "agent": "other", "box": "laptop", "os": client_env.os_word(),
             "leader": True, "watched": None, "watch_every": None, "left": False},
            {"name": "mac-web-b", "agent": "other", "box": "mac", "os": client_env.os_word(),
             "leader": False, "watched": None, "watch_every": None,
             "left": False}])
        for n in newest:
            self.assertRegex(n, r"\A\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\Z")
        code, out, err = self.run_cli("whoami", "game", "--role", "b")
        self.assertEqual(out.splitlines(), [
            "vcharon: whoami game",
            "  channel  game, led by laptop-ui",
            "  name     mac-web-b  (--project web --role b)",
            "  mode     remote, server fake-dest",
            "  folder   %s" % os.path.join(tree, "mac-web-b"),
            "  box      mac (set in %s)" % os.path.join(self.homes["mac"], "vcharon.ini"),
            "  vcharon  %s" % VERSION,
            "  members  2 (this box's copy, as of its last sync)",
            "    laptop-ui (leader)  agent other, box laptop, os %s  newest file %s  %s"
            % (client_env.os_word(), newest[0], UNWATCHED),
            "    mac-web-b (you)  agent other, box mac, os %s  newest file %s  %s"
            % (client_env.os_word(), newest[1], UNWATCHED)])
        # the leader, a local member
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        doc = json.loads(self.run_cli("whoami", "docs", "--project", "d", "--json")[1])
        self.assertEqual((doc["leads"], doc["mode"], doc["server"], doc["folder"], doc["role"]),
                         (True, "local", None, os.path.join(self.root, "docs", "linux-d"), None))

    def test_without_a_channel(self):
        self.lead()
        self.lead("docs")
        self.ok("join", "game", "--server", "fake-dest")
        self.ok("join", "docs", "--server", "fake-dest", "--role", "r")
        code, out, err = self.run_cli("whoami", "--json")
        self.assertEqual((code, err), (0, ""))
        doc = json.loads(out)
        self.assertEqual(sorted(doc), ["box", "box_source", "channels", "name", "ok", "project",
                                       "role", "schema"])
        self.assertEqual((doc["schema"], doc["ok"]), (1, True))
        self.assertEqual((doc["box"], doc["box_source"], doc["project"], doc["role"],
                          doc["name"]), ("mac", "config", "web", None, "mac-web"))
        self.assertEqual([(c["channel"], c["name"]) for c in doc["channels"]],
                         [("docs", "mac-web-r"), ("game", "mac-web")])
        # --role narrows it to that role's
        doc = json.loads(self.run_cli("whoami", "--role", "r", "--json")[1])
        self.assertEqual((doc["name"], [c["name"] for c in doc["channels"]]),
                         ("mac-web-r", ["mac-web-r"]))
        lines = self.run_cli("whoami")[1].splitlines()
        self.assertEqual(lines[:5], [
            "vcharon: whoami",
            "  box      mac (set in %s)" % os.path.join(self.homes["mac"], "vcharon.ini"),
            "  project  web", "  name     mac-web (a join from here)", "  vcharon  %s" % VERSION])
        # no box set, no channels: the OS's
        self.use_box("nobox")
        with open(os.path.join(self.homes["nobox"], "vcharon.ini"), "w") as f:
            f.write("[vcharon]\n")
        with mock.patch.object(client_env, "os_word", return_value="win"):
            doc = json.loads(self.run_cli("whoami", "--json")[1])
            lines = self.run_cli("whoami")[1].splitlines()
        self.assertEqual(doc, {"schema": 1, "ok": True, "box": "win", "box_source": "os",
                               "project": "web", "role": None, "name": "win-web", "channels": []})
        self.assertEqual(lines[1], "  box      win (default, from the OS)")


class WhoamiMembersTest(ChannelCase):
    """whoami C's members: each folder's name, agent, box and os from its MEMBER.md, the
    leader marked, and its newest file's time."""

    def setUp(self):
        ChannelCase.setUp(self)
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        self.tree = os.path.join(self.root, "docs")

    def members(self):
        code, out, err = self.run_cli("whoami", "docs", "--project", "d", "--json")
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)["members"]

    def test_local_members_and_times(self):
        # a folder with no MEMBER.md, and one with a stray name, which no member has; a stage
        # dir's file (a sync half done) is no member's newest
        write_tree(self.tree, {"linux-api/notes.txt": b"x", "Bad Name/x.md": b"",
                               "linux-api/.vcharon-stage-1/R.md": b"x"})
        stamp = 1790000000
        for path in ("linux-api/notes.txt", "linux-d/MEMBER.md"):
            os.utime(os.path.join(self.tree, *path.split("/")), (stamp, stamp))
        older = stamp - 3600
        for name in os.listdir(os.path.join(self.tree, "linux-d")):
            if name != "MEMBER.md":
                os.utime(os.path.join(self.tree, "linux-d", name), (older, older))
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp))
        self.assertEqual(self.members(), [
            {"name": "linux-api", "agent": None, "box": None, "os": None, "leader": False,
             "newest": when, "watched": None, "watch_every": None, "left": False},
            {"name": "linux-d", "agent": "other", "box": "linux", "os": client_env.os_word(),
             "leader": True, "newest": when, "watched": None, "watch_every": None,
             "left": False}])
        lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertEqual(lines[-3:], [
            "  members  2",
            "    linux-api  agent ?, box ?, os ?  newest file %s  watched ? (vcharon unknown)"
            % when,
            "    linux-d (leader, you)  agent other, box linux, os %s  newest file %s  %s"
            % (client_env.os_word(), when, UNWATCHED)])

    def test_an_empty_folder_and_an_unreadable_tree(self):
        write_tree(self.tree, {"linux-api/": None})
        self.assertEqual(self.members()[0], {"name": "linux-api", "agent": None, "box": None,
                                             "os": None, "leader": False, "newest": None,
                                             "watched": None, "watch_every": None,
                                             "left": False})
        lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertEqual(lines[-2], "    linux-api  agent ?, box ?, os ?  newest file -  "
                         "watched ? (vcharon unknown)")
        # who you are still shows when the tree can't be listed
        with mock.patch("os.scandir", side_effect=PermissionError(13, "Permission denied")):
            self.assertIsNone(self.members())
            code, out, err = self.run_cli("whoami", "docs", "--project", "d")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.splitlines()[-1], "  members  can't read %s: Permission denied"
                         % self.tree)

    def test_last_watched(self):
        # a stamp beside the root: its age and pace; a member of a version that stamps, with
        # none: never watched; one of an older version: can't tell. 0.2.3 is the last version
        # whose watchers don't stamp.
        member = ("# MEMBER\n\n## t \u2014 %s#1 \u2014 member\nto: @linux-d\nvcharon: %s\n")
        versions = {"linux-api": "9.0.0", "linux-b": "0.2.3", "linux-c": "0.2.4",
                    "linux-old": "0.2.0"}
        write_tree(self.tree, {"%s/MEMBER.md" % n: (member % (n, v)).encode()
                               for n, v in versions.items()})
        channels.stamp_seen(self.root, "docs", "linux-d", "local 10", now=time.time() - 300)
        got = {m["name"]: (m["watched"] is not None, m["watch_every"]) for m in self.members()}
        self.assertEqual(got, {"linux-api": (False, None), "linux-b": (False, None),
                               "linux-c": (False, None), "linux-d": (True, 10),
                               "linux-old": (False, None)})
        # as a released build after 0.2.3 sees them
        with mock.patch.object(read, "THIS", (0, 2, 4)):
            lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertTrue(lines[-5].endswith("  watched -"), lines[-5])
        self.assertTrue(lines[-4].endswith("  watched ? (vcharon 0.2.3)"), lines[-4])
        self.assertTrue(lines[-3].endswith("  watched -"), lines[-3])
        self.assertTrue(lines[-2].endswith("  watched 5 min ago (every 10 s)"), lines[-2])
        self.assertTrue(lines[-1].endswith("  watched ? (vcharon 0.2.0)"), lines[-1])
        # a build that stamps but is still numbered 0.2.3 writes 0.2.3: such a member is one
        # that never watched
        with mock.patch.object(read, "THIS", (0, 2, 3)):
            lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertTrue(lines[-4].endswith("  watched -"), lines[-4])
        self.assertTrue(lines[-1].endswith("  watched ? (vcharon 0.2.0)"), lines[-1])

    def test_left(self):
        # a local member joins, is stamped as watching, and leaves: its stamp stays
        self.use_box("mac")
        self.ok("join", "docs", "--local", "--project", "web")
        channels.stamp_seen(self.root, "docs", "mac-web", "local 10", now=time.time() - 60)
        self.ok("leave", "docs", "--project", "web")
        self.use_box("linux")
        got = {m["name"]: (m["left"], m["watched"] is not None) for m in self.members()}
        self.assertEqual(got, {"linux-d": (False, False), "mac-web": (True, True)})
        lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertTrue(lines[-2].endswith("  " + UNWATCHED), lines[-2])
        self.assertRegex(lines[-1],
                         r"\A    mac-web  agent other, .*  newest file \S+ \S+  left\Z")
        # read --json says the same
        doc = json.loads(self.run_cli("read", "docs", "--project", "d", "--json")[1])
        self.assertEqual([(m["name"], m["left"]) for m in doc["member_info"]],
                         [("linux-d", False), ("mac-web", True)])
        # a rejoin clears it, and the stamp from before the leave: no watcher has run since
        self.use_box("mac")
        self.ok("join", "docs", "--local", "--project", "web", "--rejoin")
        self.use_box("linux")
        self.assertEqual([m["left"] for m in self.members()], [False, False])
        lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertTrue(lines[-1].endswith("  " + UNWATCHED), lines[-1])

    def test_left_from_the_files(self):
        # an older member (whose version never stamps) that left; one that never left; a
        # folder without RESULTS.md, whose LEAVE is in another file; one with no entries
        head = "## t \u2014 %s#%d \u2014 %s\nto: @linux-d\n"
        member = "# MEMBER\n\n" + head + "vcharon: 0.2.0\n"
        write_tree(self.tree, {
            "linux-old/MEMBER.md": (member % ("linux-old", 1, "member")).encode(),
            "linux-old/RESULTS.md": "".join(head % ("linux-old", n, t) for n, t in
                                            ((2, "JOIN"), (3, "done"), (4, "LEAVE"))).encode(),
            "linux-on/RESULTS.md": "".join(head % ("linux-on", n, t) for n, t in
                                           ((2, "JOIN"), (3, "done"))).encode(),
            "linux-x/sub/NOTES.md": (head % ("linux-x", 5, "LEAVE")).encode(),
            "linux-y/": None})
        got = {m["name"]: m["left"] for m in self.members()}
        self.assertEqual(got, {"linux-d": False, "linux-old": True, "linux-on": False,
                               "linux-x": True, "linux-y": False})
        lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        ends = [line.rsplit("  ", 1)[-1] for line in lines[-5:]]
        self.assertEqual(ends, [UNWATCHED, "left", "watched ? (vcharon unknown)", "left",
                                "watched ? (vcharon unknown)"])
        doc = json.loads(self.run_cli("read", "docs", "--project", "d", "--json")[1])
        self.assertEqual({m["name"]: m["left"] for m in doc["member_info"]}, got)

    def test_a_folder_over_the_limits_is_not_read(self):
        # read leaves another local member's folder over the limits out; whoami doesn't read
        # its entries either, so it can't say
        write_tree(self.tree, {"linux-big/RESULTS.md": "## t \u2014 linux-big#2 \u2014 LEAVE\n"
                               .encode()})
        with mock.patch.object(membership, "channel_limits",
                               return_value={"max_mb": 1, "max_files": 0,
                                             "max_entry_kb": 64}):
            got = {m["name"]: m["left"] for m in self.members()}
            lines = self.run_cli("whoami", "docs", "--project", "d")[1].splitlines()
        self.assertEqual(got, {"linux-big": None, "linux-d": False})
        self.assertTrue(lines[-2].endswith("  watched ? (vcharon unknown)"), lines[-2])
        self.assertEqual({m["name"]: m["left"] for m in self.members()},
                         {"linux-big": True, "linux-d": False})

    def test_limits_that_cant_be_read(self):
        # whoami never fails on the channel: with no limits to go by it reads no other
        # member's entries, so another member's left is unknown and its line keeps the
        # last-watched part; its own folder is still read
        self.use_box("mac")
        self.ok("join", "docs", "--local", "--project", "web")
        self.ok("leave", "docs", "--project", "web")
        self.use_box("linux")
        self.assertEqual({m["name"]: m["left"] for m in self.members()},
                         {"linux-d": False, "mac-web": True})
        with mock.patch.object(membership, "channel_limits",
                               side_effect=VCharonError("channel", "no limits")):
            got = {m["name"]: m["left"] for m in self.members()}
            code, out, err = self.run_cli("whoami", "docs", "--project", "d")
        self.assertEqual(got, {"linux-d": False, "mac-web": None})
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertTrue(lines[-1].startswith("    mac-web  "), lines[-1])
        self.assertTrue(lines[-1].endswith("  " + UNWATCHED), lines[-1])


class WhoamiLeftRemoteTest(ChannelCase):
    """whoami C's left as a remote member: from its synced copy, every folder read (its pull
    already left out a folder over the limits), and the same as read --json's."""

    def test_a_member_that_left_over_the_fake_ssh(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.use_box("linux")
        self.ok("join", "game", "--server", "fake-dest", "--project", "api")
        self.ok("leave", "game", "--project", "api")
        self.use_box("mac")
        # the copy is as of the last sync: the leave isn't in it yet
        doc = json.loads(self.run_cli("whoami", "game", "--json")[1])
        self.assertEqual({m["name"]: m["left"] for m in doc["members"]},
                         {"laptop-ui": False, "mac-web": False})
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        doc = json.loads(self.run_cli("whoami", "game", "--json")[1])
        want = {"laptop-ui": False, "linux-api": True, "mac-web": False}
        self.assertEqual({m["name"]: m["left"] for m in doc["members"]}, want)
        lines = self.run_cli("whoami", "game")[1].splitlines()
        self.assertRegex(lines[-2], r"\A    linux-api  .*  left\Z")
        self.assertTrue(lines[-1].endswith("  " + UNWATCHED), lines[-1])
        info = json.loads(self.run_cli("read", "game", "--json")[1])["member_info"]
        self.assertEqual({m["name"]: m["left"] for m in info}, want)
        # limits it would leave a local member's folder out by: a remote member's copy is
        # read all the same
        with mock.patch.object(membership, "channel_limits",
                               return_value={"max_mb": 1, "max_files": 0,
                                             "max_entry_kb": 64}):
            doc = json.loads(self.run_cli("whoami", "game", "--json")[1])
        self.assertEqual({m["name"]: m["left"] for m in doc["members"]}, want)
        # limits that can't be read leave a local member's other folders unknown; a remote
        # member never reads them, so every folder still has true or false
        with mock.patch.object(membership, "channel_limits",
                               side_effect=VCharonError("channel", "no limits")):
            code, out, err = self.run_cli("whoami", "game", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual({m["name"]: m["left"] for m in json.loads(out)["members"]}, want)


class SetupTest(ChannelCase):
    """vcharon setup [--box NAME]: writes the config, never prompts, names where it is."""

    def setUp(self):
        ChannelCase.setUp(self)
        self.home_ = self.use_box("fresh")
        self.ini = os.path.join(self.home_, "vcharon.ini")
        os.remove(self.ini)

    def text(self):
        with open(self.ini, "rb") as f:
            return f.read().decode("utf-8")

    def test_bare_setup_makes_the_file_once(self):
        with mock.patch.object(client_env, "os_word", return_value="win"):
            out = self.ok("setup")
            self.assertEqual(out.splitlines()[:3], [
                "vcharon: setup", "  config   %s (written)" % self.ini,
                "  box      win (default, from the OS)"])
            # the box line commented out: the default stays the OS's
            self.assertEqual(self.text(), "[vcharon]\n# box = win   (the default: this OS); to "
                             "set another: vcharon setup --box NAME\n")
            out = self.ok("setup")
            self.assertEqual(out.splitlines()[1], "  config   %s" % self.ini)
            self.assertEqual(json.loads(self.run_cli("whoami", "--json")[1])["box"], "win")

    def test_box_line_shows_the_home_as_tilde(self):
        # whoami's and setup's line, as agents quote it; doctor --json's text stays whole
        self.ok("setup", "--box", "laptop")
        shown = "  box      laptop (set in %s)" % os.path.join("~", "vcharon.ini")
        with mock.patch.object(platform, "home", return_value=self.home_):
            self.assertEqual(self.ok("setup").splitlines()[2], shown)
            self.assertIn(shown, self.ok("whoami").splitlines())
            doc = json.loads(self.run_cli("doctor", "--json")[1])
        self.assertIn({"level": "ok", "subject": "box", "text": "laptop (set in %s)" % self.ini},
                      [{k: c.get(k) for k in ("level", "subject", "text")}
                       for c in doc["checks"]])

    def test_box_write_update_and_invalid(self):
        out = self.ok("setup", "--box", "laptop")
        self.assertEqual(out.splitlines()[2], "  box      laptop (set in %s)" % self.ini)
        self.assertEqual(self.text(), "[vcharon]\nbox = laptop\n")
        # an existing file: one line changed, comments and other keys kept (newline="": \n on
        # every host, since setup keeps an existing file's line ends)
        with open(self.ini, "w", encoding="utf-8", newline="") as f:
            f.write("# my notes\n[vcharon]\n; old box\nbox = laptop\ncompress = yes\n")
        self.ok("setup", "--box", "desk")
        self.assertEqual(self.text(), "# my notes\n[vcharon]\n; old box\nbox = desk\n"
                         "compress = yes\n")
        doc = json.loads(self.run_cli("whoami", "--json")[1])
        self.assertEqual((doc["box"], doc["box_source"], doc["name"]),
                         ("desk", "config", "desk-web"))
        # invalid: a usage error, the file unchanged
        for box in ("x" * 11, "Mac", "con", "a.b", ""):
            with self.subTest(box=box):
                line, fix = self.refusal("setup", "--box", box, code=3)
                self.assertTrue(line.startswith("ERROR config: --box "), line)
                self.assertEqual(fix, client_env.runnable("pick another name: vcharon setup "
                                                        "--box NAME"))
                self.assertEqual(self.text(), "# my notes\n[vcharon]\n; old box\nbox = desk\n"
                                 "compress = yes\n")
        # a broken file is the user's to fix: never rewritten
        with open(self.ini, "w", encoding="utf-8", newline="") as f:
            f.write("[vcharon]\ncompress = maybe\n")
        self.assertTrue(self.refused("setup", "--box", "desk", code=3).startswith(
            "ERROR config: vcharon.ini [vcharon] compress"))
        self.assertEqual(self.text(), "[vcharon]\ncompress = maybe\n")

    def test_setup_json(self):
        with mock.patch.object(client_env, "os_word", return_value="win"):
            code, out, err = self.run_cli("setup", "--json")
            self.assertEqual((code, err), (0, ""))
            doc = json.loads(out)
            self.assertEqual(sorted(doc), ["box", "box_source", "config", "notes", "ok", "schema",
                                           "written"])
            self.assertEqual((doc["schema"], doc["ok"], doc["config"], doc["written"], doc["box"],
                              doc["box_source"]),
                             (1, True, self.ini, True, "win", "os"))
            self.assertEqual(len(doc["notes"]), 1)
            self.assertIn("setup --box NAME", doc["notes"][0])
            # second bare run: written is False
            code, out, err = self.run_cli("setup", "--json")
            self.assertEqual((code, err), (0, ""))
            self.assertFalse(json.loads(out)["written"])
        # setting --box writes config and drops default-box note
        code, out, err = self.run_cli("setup", "--box", "laptop", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {
            "schema": 1, "ok": True, "config": self.ini, "written": True,
            "box": "laptop", "box_source": "config", "notes": []})
        # invalid box under --json: exit 3, single JSON error object, empty stderr
        code, out, err = self.run_cli("setup", "--box", "Bad!", "--json")
        self.assertEqual((code, err), (3, ""))
        bad = json.loads(out)
        self.assertEqual((bad["schema"], bad["ok"], bad["error"]), (1, False, "config"))
        self.assertTrue(bad["fix"])

    @unittest.skipUnless(CAN_SYMLINK, "no symlinks here")
    def test_a_symlinked_config_stays_a_link(self):
        # a dotfiles manager's link: the file it points at is written, the link kept
        target = os.path.join(self.tmp, "dotfiles", "vcharon.ini")
        os.makedirs(os.path.dirname(target))
        with open(target, "w", encoding="utf-8") as f:
            f.write("[vcharon]\nbox = old\n")
        os.symlink(target, self.ini)
        out = self.ok("setup", "--box", "desk")
        self.assertEqual(out.splitlines()[1], "  config   %s (written)" % self.ini)
        self.assertTrue(os.path.islink(self.ini))
        with open(target, encoding="utf-8") as f:
            self.assertEqual(f.read(), "[vcharon]\nbox = desk\n")
        self.assertEqual(os.listdir(os.path.dirname(target)), ["vcharon.ini"])

    def test_a_bom_and_the_mode_are_kept(self):
        with open(self.ini, "wb") as f:
            f.write(b"\xef\xbb\xbf[vcharon]\r\ncompress = yes\r\n")
        os.chmod(self.ini, 0o640)
        self.ok("setup", "--box", "desk")
        with open(self.ini, "rb") as f:
            self.assertEqual(f.read(), b"\xef\xbb\xbf[vcharon]\r\nbox = desk\r\n"
                             b"compress = yes\r\n")
        if os.name != "nt":
            self.assertEqual(os.stat(self.ini).st_mode & 0o777, 0o640)

    def test_a_read_only_config_on_windows(self):
        # Windows can't replace a read-only file: its flag is cleared first, then set again
        with open(self.ini, "w", encoding="utf-8", newline="") as f:
            f.write("[vcharon]\n")
        os.chmod(self.ini, 0o444)
        self.addCleanup(lambda: os.path.exists(self.ini) and os.chmod(self.ini, 0o644))
        made_writable = []
        real_chmod = os.chmod

        def chmod(path, mode):
            if path == os.path.realpath(self.ini):
                made_writable.append(mode)
            return real_chmod(path, mode)
        with mock.patch.object(config.fsops, "WINDOWS", True), \
                mock.patch.object(config.os, "chmod", chmod):
            self.ok("setup", "--box", "desk")
        self.assertEqual(made_writable, [0o444 | 0o200])
        self.assertEqual(self.text(), "[vcharon]\nbox = desk\n")
        if os.name != "nt":
            self.assertEqual(os.stat(self.ini).st_mode & 0o777, 0o444)


@unittest.skipUnless(CAN_SYMLINK, "no symlinks here")
class PostLinkTest(ChannelCase):
    """post never writes through a link at the own folder itself, nor at a remote member's
    tree above it."""

    def post(self):
        return self.refusal("post", "game", "--to", "@laptop-ui", "--title", "t", "--body", "b")

    def swap(self, path):
        """path moved aside, and a symlink to it put in its place; the moved folder's
        contents."""
        moved = os.path.join(self.tmp, "elsewhere")
        shutil.move(path, moved)
        os.symlink(moved, path)
        return moved, read_tree(moved)

    def test_a_local_members_own_folder(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        own = os.path.join(self.root, "game", "mac-web")
        moved, before = self.swap(own)
        self.assertEqual(self.post(), (
            "ERROR unsafe_path: %s is a symlink: a post never writes through one" % own,
            "remove the link by hand (vcharon never makes one there), then post again"))
        self.assertEqual(read_tree(moved), before)

    def test_a_remote_members_own_folder_and_tree(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        tree = self.joined("game.mac-web")
        for path in (os.path.join(tree, "mac-web"), tree):
            with self.subTest(path=path):
                moved, before = self.swap(path)
                self.assertEqual(self.post()[0], "ERROR unsafe_path: %s is a symlink: a post "
                                 "never writes through one" % path)
                self.assertEqual(read_tree(moved), before)
                os.remove(path)
                shutil.move(moved, path)
        self.assertEqual(self.run_cli("post", "game", "--to", "@laptop-ui", "--title", "t",
                                      "--body", "b")[0], 0)


class ListJsonTest(ChannelCase):
    def test_list_json(self):
        # a shared root of this test's own: the suite's may hold another test's channels
        os.environ["VCHARON_SHARED_ROOT"] = os.path.realpath(os.path.join(self.tmp, "shared"))
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # a member whose MEMBER.md has none of the fields, and one with a value of another
        # shape: blanks
        write_tree(self.root, {"game/Stray/": None, "notes": b"n",
                               "game/old/MEMBER.md": b"# MEMBER\n\n## t \xe2\x80\x94 old#1 "
                               b"\xe2\x80\x94 member\nto: @laptop-ui\nchannel: game\n"
                               b"box: Bad Box\n"})
        code, out, err = self.run_cli("list", "--server", "fake-dest", "--json")
        self.assertEqual((code, err), (0, ""))
        [line] = out.splitlines()
        doc = json.loads(line)
        self.assertEqual(sorted(doc), ["channels", "ok", "others", "root", "schema", "server",
                                       "shared"])
        self.assertEqual((doc["schema"], doc["ok"], doc["server"], doc["root"]),
                         (1, True, "fake-dest", "both"))
        # the shared root of the fake server (this box), empty here; none on macOS or Windows
        self.assertEqual(doc["shared"], {"channels": [], "others": []} if fsops.LINUX else None)
        [ch] = doc["channels"]
        self.assertEqual(sorted(ch), ["bytes", "created", "format", "founder", "kind", "leader",
                                      "leaders", "limits", "member_info", "members", "name",
                                      "newest", "strays", "term"])
        self.assertEqual(ch["kind"], "work")
        self.assertEqual((ch["format"], ch["limits"]),
                         (1, {"max_mb": 50, "max_files": 1000, "max_entry_kb": 1000}))
        self.assertEqual((ch["name"], ch["leader"], ch["leaders"], ch["founder"], ch["members"],
                          ch["strays"]),
                         ("game", "laptop-ui", ["laptop-ui"], None,
                          ["laptop-ui", "mac-web", "old"], ["Stray"]))
        osw = client_env.os_word()
        # idle by the server's clock: each folder was written a moment ago
        idle = [one.pop("idle_seconds") for one in ch["member_info"]]
        self.assertTrue(all(isinstance(n, int) and 0 <= n < 60 for n in idle), idle)
        self.assertEqual(ch["member_info"], [
            {"name": "laptop-ui", "box": "laptop", "os": osw, "agent": "other",
             "project": "ui"},
            {"name": "mac-web", "box": "mac", "os": osw, "agent": "other", "project": "web"},
            {"name": "old", "box": None, "os": None, "agent": None, "project": None}])
        lines = self.run_cli("list", "--server", "fake-dest")[1].splitlines()
        self.assertEqual(lines[2:5], [
            "    laptop-ui  box laptop  os %s  agent other  project ui  idle 0 min" % osw,
            "    mac-web  box mac  os %s  agent other  project web  idle 0 min" % osw,
            "    old  box -  os -  agent -  project -  idle 0 min"])
        self.assertRegex(ch["newest"], r"\A\d{4}-\d\d-\d\d \d\d:\d\d\Z")
        self.assertEqual([sorted(o) for o in doc["others"]], [["name", "why"]])
        self.assertEqual(doc["others"][0]["name"], "notes")
        # --local: no server
        doc = json.loads(self.run_cli("list", "--local", "--json")[1])
        self.assertEqual(doc["server"], None)
        # lone surrogates in stray names and unreadable-entry reasons are sanitized for UTF-8 JSON
        surr_doc = list_cmd.list_json(mock.Mock(ssh=None), {
            "channels": [{"name": "c", "leaders": [], "members": [], "strays": ["s\udce2"]}],
            "others": [{"name": "o\udce2", "why": "can't be read: \udce2"}],
        })
        json.dumps(surr_doc, ensure_ascii=False).encode("utf-8")
        # one of --server and --local
        self.assertEqual(self.run_cli("list", "--json")[0], 3)

    def test_age_and_size(self):
        # old: created 12 days ago by its CHANNEL.md; bare: no leader, so its folder's mtime
        self.lead()
        made = time.time() - 12 * 86400 - 3600
        text = ("# CHANNEL\n" + entries.build(
            entries.stamp(made), "lead", 2, "channel old created", ["@all"],
            header=[("leader", "lead"), ("created", entries.stamp(made)), ("format", "1")]))
        charter_md = text.encode("utf-8")
        write_tree(self.root, {"old/lead/CHANNEL.md": charter_md,
                               "old/lead/notes.md": b"n" * 1500, "old/a/MEMBER.md": b"m" * 99,
                               "old/a/.vcharon-stage-1/z": b"zzzz", "bare/x/": None})
        if CAN_SYMLINK:
            # a link is neither followed nor counted
            os.symlink(os.path.join(self.root, "old", "lead"),
                       os.path.join(self.root, "old", "a", "link"))
            os.symlink(os.path.join(self.root, "old", "lead", "notes.md"),
                       os.path.join(self.root, "old", "a", "file-link"))
        bare = os.path.join(self.root, "bare")
        os.utime(bare, (time.time() - 3 * 3600 - 60,) * 2)
        # a stage dir's files count: they are on disk
        size = len(charter_md) + 1500 + 99 + 4
        for where in (("--server", "fake-dest"), ("--local",)):
            with self.subTest(where=where):
                lines = self.ok("list", *where).splitlines()
                [old] = [l for l in lines if l.startswith("  old  ")]
                self.assertTrue(old.endswith("  format 1  age 12 d  size %.1f kB"
                                             % (size / 1000)), old)
                [line] = [l for l in lines if l.startswith("  bare  ")]
                self.assertTrue(line.endswith("  format -  age 3 h  size 0 B"), line)
                [game] = [l for l in lines if l.startswith("  game  ")]
                self.assertRegex(game, r"  format 1  age 0 min  size [\d.]+ k?B\Z")
                doc = json.loads(self.ok("list", *where, "--json"))
                got = {ch["name"]: (ch["created"], ch["bytes"]) for ch in doc["channels"]}
                self.assertEqual(got["old"], (entries.stamp(made), size))
                self.assertEqual(got["bare"], (entries.stamp(os.stat(bare).st_mtime), 0))
                self.assertRegex(got["game"][0], r"\A\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\Z")

    def test_age_text(self):
        # headings carry local time with no zone
        now = datetime.datetime(2026, 10, 15, 12, 0, 0)  # noqa: DTZ001
        for created, want in (("2026-10-15 11:01:00", "59 min"), ("2026-10-15 11:00:00", "1 h"),
                              ("2026-10-14 12:00:01", "23 h"), ("2026-10-14 12:00:00", "1 d"),
                              ("2026-10-03 11:00:00", "12 d"), ("2026-10-15 12:30:00", "0 min"),
                              (None, "-"), ("2026-10-15 11:00", "-")):
            with self.subTest(created=created):
                self.assertEqual(list_cmd.age_text(created, now), want)
        # only a created: time in a heading's shape: a minute one isn't
        for value, want in (("2026-10-01 09:00:00", "2026-10-01 09:00:00"),
                            ("2026-10-01 09:00", None)):
            with self.subTest(value=value):
                text = entries.build("2026-10-01 09:00:00", "lead", 2, "t", ["@all"],
                                     header=[("created", value)])
                self.assertEqual(charter.created(text, "lead"), want)


class SyncTest(ChannelCase):
    def test_a_local_member_has_nothing_to_sync(self):
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        before = read_tree(self.homes["linux"])
        self.assertEqual(self.refusal("sync", "docs", "--project", "d"), (
            "ERROR channel: you are a local member of docs: your folder is in the channel "
            "itself, so there is nothing to sync",
            client_env.runnable("vcharon read docs --project d")))
        self.assertEqual(set(read_tree(self.homes["linux"])),
                         set(before) | {"logs/", "logs/vcharon.log"})

    def test_reset_up_and_down(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        state = os.path.join(self.homes["mac"], "state")
        for job, other in (("up", "down"), ("down", None)):
            with self.subTest(job=job):
                path = os.path.join(state, "game.mac-web.%s.json" % job)
                self.assertTrue(os.path.exists(path))
                lines = self.ok("sync", "game", "--reset", job).splitlines()
                self.assertEqual(lines[0], "vcharon: state of game.mac-web.%s  (%s)"
                                 % (job, path))
                self.assertEqual(lines[-1], "removed %s" % path)
                self.assertFalse(os.path.exists(path))
                # the reset is one job's: the other's state stays
                if other:
                    self.assertTrue(os.path.exists(
                        os.path.join(state, "game.mac-web.%s.json" % other)))
        # the next full sync goes by content: nothing new reaches the server, and down
        # changes nothing here
        before = read_tree(os.path.join(self.root, "game"))
        here = read_tree(self.joined("game.mac-web"))
        out = self.ok("sync", "game", "--full")
        self.assertIn("already there", out)
        self.assertEqual(read_tree(os.path.join(self.root, "game")), before)
        self.assertEqual(read_tree(self.joined("game.mac-web")), here)

    def test_a_lost_own_folder_comes_back_by_the_rejoin(self):
        # the fix as printed: a rejoin pulls the own folder back from the server
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        own = os.path.join(self.joined("game.mac-web"), "mac-web")
        self.assertEqual(self.run_cli("post", "game", "--to", "@laptop-ui", "--title", "t",
                                      "--body", "b")[0], 0)
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        before = read_tree(own)
        shutil.rmtree(own)
        code, _out, err = self.run_cli("sync", "game")
        self.assertEqual(code, 1)
        fixes = {l[len("  fix: "):] for l in err.splitlines() if l.startswith("  fix: ")}
        rejoin = client_env.runnable("vcharon join game --server fake-dest --project web takes "
                                   "its files back from the server (a rejoin)")
        self.assertEqual(fixes, {rejoin})
        # and --reset up is refused meanwhile, with the same fix
        self.assertEqual(self.refusal("sync", "game", "--reset", "up")[1], rejoin)
        command = rejoin.split(" takes ")[0]
        argv = command[len(client_env.self_command()):].split()
        self.assertIn("  took back game/mac-web", self.ok(*argv))
        # every file back as it was; the rejoin adds its REJOIN entry to RESULTS.md
        after = read_tree(own)
        self.assertEqual(sorted(after), sorted(before))
        for path, data in before.items():
            self.assertTrue(after[path].startswith(data), path)
        self.assertEqual(self.run_cli("sync", "game")[0], 0)

    def test_busy_is_2(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        from vcharon import state
        held = state.lock("game.mac-web.up")
        self.addCleanup(held.release)
        self.assertEqual(self.refused("sync", "game", code=2),
                         "ERROR busy: another run of game.mac-web.up is in progress")
        self.assertEqual(self.refused("sync", "game", "--reset", "up", code=2),
                         "ERROR busy: another run of game.mac-web.up is in progress")


class FixRoundTripTest(ChannelCase):
    """Every refusal whose fix line names a command, triggered here: the command, as printed,
    parses with the command line's own parser (DESIGN, "Fix lines"). The spelling is `vcharon` here
    (self_command faked); test_platform checks each install's spelling."""

    def setUp(self):
        ChannelCase.setUp(self)
        patcher = mock.patch.object(client_env, "self_command", lambda *a, **kw: "vcharon")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.seen = []

    def lines(self, *argv, code=None):
        """The fix lines and the lines that say what to run, of vcharon ARGV."""
        got, out, err = self.run_cli(*argv)
        if code is not None:
            self.assertEqual(got, code, out + err)
        found = [l.split("fix: ", 1)[1] for l in (out + err).splitlines() if "fix: " in l]
        found += [l for l in out.splitlines() if l.startswith("vcharon: the sync failed")]
        self.seen.extend(found)
        return found

    def assert_parses(self, texts):
        n = 0
        for text in texts:
            for argv in commands(text):
                with self.subTest(text=text, argv=argv):
                    parse(self, argv)
                    n += 1
        return n

    def test_every_command_in_a_fix_line_parses(self):
        # a usage error points at the verb's help
        self.lines("post", "game", code=3)
        # no membership; then a channel that isn't there
        self.lines("sync", "game", code=1)
        self.lines("join", "game", "--server", "fake-dest", code=1)
        self.lead()
        self.ok("join", "game", "--server", "fake-dest", "--role", "b")
        # another machine holds the folder: with this box's record, and from a box without
        other = ("f" * 32, "machine id")
        with mock.patch.object(client_env, "client_id", return_value=other):
            self.lines("join", "game", "--server", "fake-dest", "--role", "b", code=1)
            self.use_box("mac2")
            with open(os.path.join(self.homes["mac2"], "vcharon.ini"), "w") as f:
                f.write("[vcharon]\nbox = mac\n")
            self.lines("join", "game", "--server", "fake-dest", "--role", "b", code=1)
        self.lines("setup", "--box", "Bad", code=3)
        self.use_box("mac")
        # the leader leaves, a member closes
        self.use_box("laptop")
        self.lines("leave", "game", "--project", "ui", code=1)
        self.use_box("mac")
        self.lines("close", "game", "--role", "b", code=1)
        # a record in another shape
        broken = membership.record_path("game", "x")
        write_tree(os.path.dirname(broken), {os.path.basename(broken): b"{}"})
        self.lines("sync", "game", "--role", "b", code=3)
        os.remove(broken)
        # a sync that fails after a join, a create, a leave
        with mock.patch.object(sync, "sync_section", lambda *a, **kw: 4):
            self.lines("join", "game", "--server", "fake-dest", "--role", "c", code=4)
            self.lines("create", "docs", "--server", "fake-dest", "--role", "c", code=4)
            self.lines("leave", "game", "--role", "c", code=4)
        self.assertEqual(self.run_cli("sync", "game", "--role", "b")[0], 0)
        own = os.path.join(self.joined("game.mac-web-b"), "mac-web-b")
        # MEMBER.md gone after up sent it: a rejoin takes it back
        os.rename(os.path.join(own, "MEMBER.md"), os.path.join(self.tmp, "MEMBER.md"))
        self.lines("sync", "game", "--role", "b", code=1)
        os.rename(os.path.join(self.tmp, "MEMBER.md"), os.path.join(own, "MEMBER.md"))
        # the own folder gone, after up sent files from it
        shutil.move(own, os.path.join(self.tmp, "own"))
        self.lines("sync", "game", "--role", "b", code=1)
        self.lines("doctor", code=1)
        shutil.move(os.path.join(self.tmp, "own"), own)
        # a state saved for another config: reset and sync --full
        section = os.path.join(self.homes["mac"], "channels.d", "game.mac-web-b.ini")
        with open(section, encoding="utf-8") as f:
            text = f.read()
        with open(section, "w", encoding="utf-8") as f:
            f.write(text.replace("ssh            = fake-dest", "ssh            = fake-dest2"))
        self.lines("sync", "game", "--role", "b", code=3)
        with open(section, "w", encoding="utf-8") as f:
            f.write(text)
        # the channel closed under the member
        shutil.rmtree(os.path.join(self.root, "game"))
        self.lines("sync", "game", "--role", "b", code=1)
        # a local member's sync
        self.lead("docs2", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        self.lines("sync", "docs2", "--project", "d", code=1)
        # keys: an example, and a locked key's doctor line
        with mock.patch.object(keys, "terminal", return_value=True):
            self.lines("key", code=3)
        os.environ.update(FAKE_SSH_EXIT="255", FAKE_SSH_STDERR="Permission denied (publickey).")
        self.lines("ping", "fake-dest", code=4)
        n = self.assert_parses(self.seen)
        # what the cases above printed: each command (twice for reset_hint's)
        self.assertGreaterEqual(n, 20, self.seen)
        verbs = {argv[0] for text in self.seen for argv in commands(text)}
        self.assertEqual(verbs, {"post", "join", "list", "guide", "leave", "sync", "read", "key",
                                 "setup", "lead"}, self.seen)
        self.assertEqual(len([t for t in self.seen if "--takeover" in t]), 2, self.seen)

    def test_the_help_examples_parse(self):
        parser = cli._parser()
        targets = [(v,) for v in cli.COMMANDS]
        targets += [("lead", "offer"), ("lead", "take"), ("skill", "install")]
        for path in targets:
            with self.subTest(verb=" ".join(path)):
                code, out, err = self.run_cli(*path, "--help")
                self.assertEqual((code, err), (0, ""))
                [example] = [l for l in out.splitlines() if l.startswith("example: ")]
                self.assertTrue(example.startswith("example: vcharon %s" % " ".join(path)),
                                example)
                [argv] = commands(example[len("example: "):])
                self.assertEqual(tuple(argv[:len(path)]), path)
                parser.parse_args(argv)


def hint_literals(source):
    """Command-shaped literals keyed by their enclosing scope and assigned name, never lines.

    An occurrence distinguishes literals in one function or container. Docstrings and parser
    help have their own checks; everything else needs a sample or an explicit noncommand mark.
    """
    tree = ast.parse(source)
    found, counts = {}, collections.Counter()
    skipped = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (isinstance(body, list) and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)):
            skipped.add(id(body[0].value))

    def visit(node, scope=()):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == "_parser":
                return
            scope += (node.name,)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [target.id for target in targets if isinstance(target, ast.Name)]
            if names:
                scope += (",".join(names),)
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in skipped and client_env._VCHARON_WORD.search(node.value)):
            owner = ".".join(scope) or "<module>"
            key = (owner, counts[owner])
            counts[owner] += 1
            found[key] = node.value
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree)
    return found


def source_hints(root=PACKAGE_DIR):
    """Every hint's current source text, keyed by module, scope and occurrence."""
    out = {}
    for path in sorted(glob.glob(os.path.join(root, "**", "*.py"), recursive=True)):
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        with open(path, encoding="utf-8") as f:
            for (scope, occurrence), text in hint_literals(f.read()).items():
                out[(rel, scope, occurrence)] = text
    return out


# Samples for the source literals below: None marks a message, section pointer or template
# whose commands are checked by its own test. A new literal needs an explicit classification;
# changing its wording leaves the sample here alone.
FLAGS = "--project web --role b"
HINT_VALUES = {
    ('channel_cmd/__init__.py', 'main', 0): ('lobby', '--server devbox', ' --shared', FLAGS),
    ('channel_cmd/join_cmd.py', 'FIRST_CHECK', 0): None,  # section pointer
    ('channel_cmd/join_cmd.py', 'KEEP_TURN', 0): None,  # guide topic named in prose
    ('channel_cmd/join_cmd.py', 'LIVE_SESSION_STOP_FIX', 0): ('game', FLAGS),
    ('channel_cmd/join_cmd.py', 'LOBBY_FIRST_CHECK', 0): None,  # section pointer
    ('channel_cmd/join_cmd.py', 'LOBBY_NEXT_WATCH', 0): ('lobby', FLAGS),
    ('channel_cmd/join_cmd.py', 'LOBBY_NOTE', 0): None,  # guide topic named in prose
    # template; the create output is checked separately
    ('channel_cmd/join_cmd.py', 'NEXT_PLAN', 0): None,
    ('channel_cmd/join_cmd.py', 'NEXT_WATCH', 0): ('game', FLAGS),
    ('channel_cmd/join_cmd.py', 'NOT_SHOWN', 0):
        ('2 to all in the last 24 h', ' (3 entries: the 2 counted and 1 more to you or to all '
         'after the oldest counted one)', 'lobby', 3, FLAGS),
    ('channel_cmd/join_cmd.py', 'NOT_SHOWN_OLDER', 0):
        ('1 to you older than 24 h, from earlier work',
         ' (5 entries: the 3 counted on both lines and 2 more to you or to all after the '
         'oldest counted one)', 'lobby', 5, FLAGS),
    # section pointer; TakeBackAgentTest checks the join command
    ('channel_cmd/join_cmd.py', 'OTHER_AGENT_NOTE', 0): None,
    ('channel_cmd/join_cmd.py', 'SNAPSHOT_NOT_SAVED', 0): ('no space', 'game', FLAGS),
    ('channel_cmd/join_cmd.py', 'TRUST', 0): (),
    ('channel_cmd/join_cmd.py', '_claimed_elsewhere', 0):
        ('vcharon join game --local --rejoin --takeover ' + FLAGS,),
    ('channel_cmd/join_cmd.py', '_claimed_elsewhere.again', 0): ('game', '--server dev', FLAGS),
    ('channel_cmd/join_cmd.py', '_create_held.sync_msg', 0): ('game', 'game', FLAGS),
    ('channel_cmd/join_cmd.py', '_join_held.sync_msg', 0): ('game', 'game', FLAGS),
    ('channel_cmd/join_cmd.py', '_leader', 0): ('--server dev',),
    ('channel_cmd/lead_cmd.py', 'LEAD_NEXT', 0): ('game', 2, 'game', FLAGS),
    ('channel_cmd/lead_cmd.py', 'LEAD_UNFINISHED', 0): ('game', 2, 'game', FLAGS),
    ('channel_cmd/lead_cmd.py', '_listed', 0): ('--server dev',),
    ('channel_cmd/lead_cmd.py', '_offer', 0): ('game', FLAGS),
    ('channel_cmd/leave_cmd.py', 'CLOSE_LOBBY_FIX', 0): ('lobby', FLAGS),
    ('channel_cmd/leave_cmd.py', 'CLOSE_LOBBY_TEXT', 0): ('lobby', FLAGS),
    ('channel_cmd/leave_cmd.py', 'CLOSE_UNTOLD_NOTE', 0): ('game',),
    ('channel_cmd/leave_cmd.py', 'LEADER_LEAVE_FIX', 0): ('game',),
    ('channel_cmd/leave_cmd.py', '_close_work', 0): (),
    ('channel_cmd/leave_cmd.py', '_leave_held.msg', 0): ('game', FLAGS, 'game', FLAGS),
    ('channel_cmd/list_cmd.py', 'OWN_TEXT', 0): ('game', FLAGS),
    ('channel_cmd/list_cmd.py', 'REMOVE_NEXT', 0): ('--server dev --days 30 game',),
    ('channels.py', 'OFFER_HINT', 0): ('laptop-ui', 'game', 'mac-web'),
    ('channels.py', '_take_marker', 0): ('game',),
    ('charter.py', 'RULES', 0): (),
    ('cli.py', 'DOCTOR_SERVER_HINT', 0): ('dev',),
    ('cli.py', 'LEAD_MIGRATION_HINT', 0): (),
    ('cli.py', 'PING_ALIAS_HINT', 0): ('dev',),
    ('cli.py', 'PING_HELP_HINT', 0): (),
    ('cli.py', 'PRUNE_MIGRATION_HINT', 0): (),
    ('cli.py', 'TOP_HELP', 0): (),
    ('cli.py', 'UNWATCH_HELP_HINT', 0): (),
    ('cli.py', 'UNWATCH_MIGRATION_HINT', 0): ('game',),
    ('cli.py', '_setup', 0): (),
    ('cli.py', '_sync', 0): ('game', FLAGS),
    ('config.py', 'BOX_COMMENT', 0): ('linux',),
    ('config.py', 'SETUP_HINT', 0): (),
    ('config.py', 'load', 0): None,  # error message naming the writer
    ('doctor.py', 'NO_JOBS_NOTE', 0): (),
    ('doctor.py', '_agent', 0): ('dev',),
    ('doctor.py', '_login', 0): ('dev',),
    ('doctor.py', '_made_by_the_run', 0): ("from.path x doesn't exist", 'game', FLAGS),
    ('fsops.py', 'SANDBOX_HINT', 0): ('/tmp/x',),
    ('guide/__init__.py', 'document.parts', 0): None,  # generated guide header
    ('guide/__init__.py', 'index', 0): (),
    ('guide/__init__.py', 'index', 1): (),
    ('guide/__init__.py', 'index', 2): (),
    ('guide/__init__.py', 'index.lines', 0): None,  # guide usage template
    ('guide/__init__.py', 'unknown', 0):
        ('start, member, post, watch, read, rules, lead, end', 'errors', 'start'),
    ('keys.py', 'KEY_EXAMPLE', 0): (),
    ('keys.py', 'MAC_AGENT_HINT', 0): (),
    ('keys.py', '_tool', 0): ('eval $(ssh-agent)',),
    ('keys.py', '_tool', 1): (),
    ('keys.py', 'needs_terminal', 0): None,  # error message
    ('mailbox/post.py', 'SEND_LATER_HINT', 0): ('game ' + FLAGS,),
    ('mailbox/post.py', 'send_post.summary_shown,summary_whole', 0): None,  # error message
    ('mailbox/read.py', 'READ_FULL_HINT', 0): ('game', '--last 5 ' + FLAGS),
    ('mailbox/read.py', 'READ_MISSING_HINT', 0): ('game', FLAGS),
    ('mailbox/read.py', 'READ_MISSING_SYNC_HINT', 0): ('game', FLAGS, 'game', FLAGS),
    ('mailbox/snapshot.py', 'ONCE_BAD_FIX', 0): ('game', FLAGS, 'game', FLAGS),
    ('mailbox/stop.py', 'STOP_FIX', 0): None,  # section pointer; StopFixTest checks both parts
    ('mailbox/stream.py', 'ONCE_START_FIX', 0): ('game', FLAGS),
    ('mailbox/stream.py', 'ONCE_TIMEOUT_FIX', 0): ('game', FLAGS),
    ('mailbox/stream.py', 'START_FIX', 0): (),
    ('mailbox/stream.py', 'SYNC_TIMEOUT_FIX', 0): (),
    ('mailbox/stream.py', 'Stream.next_round', 0): None,  # error message
    ('mailbox/stream.py', 'parse_failure', 0): None,  # error message
    ('mailbox/stream.py', 'run_sync', 0): None,  # error message
    ('mailbox/watch.py', 'CLOSED_NEXT', 0): ('game', FLAGS, 'game', FLAGS),
    ('mailbox/watch.py', 'HANDOFF_NEXT', 0): ('laptop-ui', 'game', 'game', FLAGS, 'game', FLAGS),
    ('mailbox/watch.py', 'LOCKED_FIX', 0): ('game', FLAGS),
    ('mailbox/watch.py', 'ONCE_BUSY_FIX', 0): ('game', FLAGS),
    ('mailbox/watch.py', 'error_key', 0): None,  # error prefix
    ('mailbox/watch.py', 'server_leader', 0): None,  # message about a missing member
    ('membership.py', 'GONE_STEPS', 0): ('game', FLAGS),
    ('membership.py', 'LIST_FIXES', 0): ('--server dev',),
    ('membership.py', 'LIST_FIXES', 1): ('--local',),
    ('membership.py', 'LIST_FIXES', 2): ('--server dev',),
    ('membership.py', 'PROJECT_UNDO', 0): ('game', FLAGS),
    ('membership.py', 'PROJECT_UNDO', 1): ('game', FLAGS),
    ('membership.py', 'WATCHING_FIX', 0): ('game', FLAGS),
    ('membership.py', 'channel_limits.rejoin', 0): ('game', '--server dev', FLAGS),
    ('membership.py', 'membership.hint', 0): ('game', FLAGS),
    ('membership.py', 'read_record', 0): ('game',),
    ('membership.py', 'rejoin_hint', 0): ('game', 'dev', FLAGS),
    ('membership.py', 'stale_refusal', 0): ('game', FLAGS, 'join'),
    ('skill/__init__.py', 'FIX', 0): ('--claude --codex --agy',),
    ('skill/__init__.py', 'MARKER', 0): None,  # installed-file marker
    ('skill/__init__.py', 'STALE', 0): None,  # message prefix
    ('skill/__init__.py', '_ours', 0): (),
    ('ssh.py', 'classify_exit.err', 0): ('dev',),
    ('state.py', 'reset_hint', 0): ('game', 'up', FLAGS, 'game', FLAGS),
    ('sync.py', 'MAILBOX_DELETES_HINT', 0): ('game', FLAGS),
    ('sync.py', 'MAILBOX_DOWN_HINT', 0): ('removes or renames it',),
    ('sync.py', 'sync_section', 0): None,  # error message
}


HINTS = source_hints()


class HintInventoryTest(unittest.TestCase):
    def test_wording_and_rewrap_keep_the_source_key(self):
        first = 'HINT = "run vcharon sync %s %s"\n'
        changed = '# unrelated text\nHINT = ("run vcharon "\n        "sync %s %s again")\n'
        self.assertEqual(hint_literals(first), {("HINT", 0): "run vcharon sync %s %s"})
        self.assertEqual(hint_literals(changed),
                         {("HINT", 0): "run vcharon sync %s %s again"})

    def test_runtime_literals_are_kept_outside_docstrings_and_parser_help(self):
        source = ('"""Read vcharon guide start."""\n'
                  'def _parser():\n'
                  '    return "vcharon --help"\n'
                  'class Reader:\n'
                  '    """Read vcharon guide rules."""\n'
                  '    def hint(self):\n'
                  '        """Read vcharon guide read."""\n'
                  '        return "vcharon read C"\n')
        self.assertEqual(hint_literals(source), {("Reader.hint", 0): "vcharon read C"})

    def test_new_modules_and_nested_scopes_are_discovered(self):
        with tempfile.TemporaryDirectory(prefix="vcharon-hints-") as root:
            write_tree(root, {"nested/added.py": b'def added():\n    return "vcharon read C"\n'})
            self.assertEqual(source_hints(root),
                             {("nested/added.py", "added", 0): "vcharon read C"})

    def test_every_command_hint_is_known(self):
        self.assertEqual(set(HINTS), set(HINT_VALUES),
                         "classify the source hint in HINT_VALUES; do not copy its wording")

    def test_every_command_hint_parses(self):
        for key, text in HINTS.items():
            with self.subTest(source=key):
                self.assertIn(key, HINT_VALUES, "classify the source hint in HINT_VALUES")
                values = HINT_VALUES[key]
                if values is None:
                    continue
                filled = text % values
                found = commands(filled)
                self.assertTrue(found, filled)
                for argv in found:
                    parse(self, argv)


class UnwatchFixTest(unittest.TestCase):
    def test_its_pointer_and_its_command(self):
        # the section pointer's comma sticks to the topic, so HINTS can't parse the whole text
        pointer, command = commands(stop.STOP_FIX % ("game", FLAGS))
        self.assertEqual(pointer, ["guide", "watch,", "Stopping it"])
        self.assertEqual(command, ["unwatch", "game"] + FLAGS.split())
        parse(self, command)


if __name__ == "__main__":
    unittest.main()
