"""vcharon membership records, naming, project notes, claimer checks, MEMBER.md fields,
and take-back notes."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import tempfile
import textwrap
import time
import unittest
from unittest import mock

import vcharon
from vcharon import (
    channels,
    client_env,
    config,
    entries,
    membership,
    platform,
)
from vcharon.channel_cmd import join_cmd
from vcharon.mailbox import watch
from vcharon.proto import VCharonError, shown_hint

from tests import util
from tests.util import (
    CAN_SYMLINK,
    OTHER_CLIENT,
    TEST_MACHINE_ID,
    ChannelCase,
    commands,
    hold,
    parse,
    read_tree,
    write_tree,
)

OTHER_MACHINE = "fedcba9876543210fedcba9876543210"


def no_checkout_above(case, folder):
    """Fails case at once when a folder above folder (the test's temp folder) holds a .git, .svn
    or .hg: a stray one (an empty /tmp/.git) is then the checkout of every folder the test
    makes, and the names it checks come out as that folder's, which reads like a regression."""
    above, mark = membership.project_source(os.path.dirname(os.path.abspath(folder)))
    if mark is not None:
        case.fail("%s holds a stray %s, the checkout of every test folder below it: remove it, "
                  "or point TMPDIR at a folder outside it, and run again" % (above, mark))


class NamesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def cfg(self, box="mac"):
        return config.Config("/x/vcharon.ini", True, config.Settings(), box=box)

    def test_project_from_git(self):
        no_checkout_above(self, self.tmp)
        repo = os.path.join(self.tmp, "My Repo.v2")
        deep = os.path.join(repo, "src", "a")
        os.makedirs(deep)
        os.mkdir(os.path.join(repo, ".git"))
        self.assertEqual(membership.project_of(deep), "My Repo.v2")
        self.assertEqual(membership.member_name(self.cfg(), cwd=deep), "mac-my-repo-v2")
        # a worktree's .git is a file
        tree = os.path.join(self.tmp, "wt")
        os.makedirs(os.path.join(tree, "x"))
        with open(os.path.join(tree, ".git"), "w") as f:
            f.write("gitdir: elsewhere\n")
        self.assertEqual(membership.project_of(os.path.join(tree, "x")), "wt")
        # no .git: the current directory's own name
        plain = os.path.join(self.tmp, "plain", "Here")
        os.makedirs(plain)
        self.assertEqual(membership.project_of(plain), "Here")

    def test_project_from_svn_or_hg(self):
        no_checkout_above(self, self.tmp)
        # an SVN (1.7 and later) or Mercurial checkout's root, from any folder below it: a
        # member that changes folders keeps its name
        for mark in (".svn", ".hg"):
            with self.subTest(mark=mark):
                root = os.path.join(self.tmp, mark[1:], "Core")
                deep = os.path.join(root, "RPC", "x")
                os.makedirs(deep)
                os.mkdir(os.path.join(root, mark))
                self.assertEqual(membership.project_of(deep), "Core")
                self.assertEqual(membership.project_of(root), "Core")
        # only a directory counts: a file named .svn or .hg is no checkout
        plain = os.path.join(self.tmp, "files", "Top")
        here = os.path.join(plain, "Here")
        os.makedirs(here)
        for mark in (".svn", ".hg"):
            with open(os.path.join(plain, mark), "w") as f:
                f.write("x\n")
        self.assertEqual(membership.project_of(here), "Here")
        # the nearest marker wins: a git repo inside an SVN checkout is its own project
        outer = os.path.join(self.tmp, "nested", "outer")
        inner = os.path.join(outer, "inner")
        os.makedirs(os.path.join(inner, "src"))
        os.mkdir(os.path.join(outer, ".svn"))
        os.mkdir(os.path.join(inner, ".git"))
        self.assertEqual(membership.project_of(os.path.join(inner, "src")), "inner")

    def test_project_source(self):
        no_checkout_above(self, self.tmp)
        # the folder and the mark that made it the project, for join's and create's note
        for mark in (".git", ".svn", ".hg"):
            with self.subTest(mark=mark):
                root = os.path.join(self.tmp, "src" + mark)
                deep = os.path.join(root, "a", "b")
                os.makedirs(deep)
                os.mkdir(os.path.join(root, mark))
                self.assertEqual(membership.project_source(deep), (root, mark))
                self.assertEqual(membership.project_source(root), (root, mark))
        # a worktree's .git file
        tree = os.path.join(self.tmp, "wt")
        os.makedirs(os.path.join(tree, "x"))
        with open(os.path.join(tree, ".git"), "w", encoding="utf-8", newline="") as f:
            f.write("gitdir: elsewhere\n")
        self.assertEqual(membership.project_source(os.path.join(tree, "x")), (tree, ".git"))
        # none: the folder itself, and no mark
        plain = os.path.join(self.tmp, "plain", "Here")
        os.makedirs(plain)
        self.assertEqual(membership.project_source(plain), (plain, None))

    def test_project_note(self):
        no_checkout_above(self, self.tmp)
        root = os.path.join(self.tmp, "src")
        deep = os.path.join(root, "a")
        os.makedirs(deep)
        os.mkdir(os.path.join(root, ".svn"))
        plain = os.path.join(self.tmp, "Here")
        os.mkdir(plain)
        # the undo, by verb, with the flags the record will hold; spelled as this box runs
        # vcharon
        self.assertEqual(membership.project_note("join", "game", "src", None, deep),
                         "  note: project src is the checkout %s (.svn); " % root
                         + client_env.runnable("if that is the wrong project: vcharon leave game "
                                             "--project src (then join again with --project "
                                             "P)"))
        self.assertEqual(membership.project_note("create", "game", "here", "b", plain),
                         "  note: project here is this folder's name (no .git, .svn or .hg "
                         "here or above); " + client_env.runnable(
                             "if that is the wrong project: vcharon close game --project here "
                             "--role b (then create it again with --project P)"))

        # without the undo (a rejoin): where the name came from only
        self.assertEqual(membership.project_note("join", "game", "src", None, deep,
                                                  undo=False),
                         "  note: project src is the checkout %s (.svn)" % root)

    @unittest.skipIf(os.name == "nt", "Windows names can't hold a control character")
    def test_the_note_escapes_the_path(self):
        root = os.path.join(self.tmp, "a\x1bb")
        os.makedirs(os.path.join(root, ".git"))
        note = membership.project_note("join", "game", "ab", None, root)
        self.assertTrue(note.startswith("  note: project ab is the checkout %s (.git); "
                                        % root.replace("\x1b", "\\x1b")), note)
        self.assertNotIn("\x1b", note)

    def test_runnable_never_sees_the_path(self):
        # a folder named like a command stays as it is; only the undo is respelled
        root = os.path.join(self.tmp, "x vcharon leave y")
        os.makedirs(os.path.join(root, ".git"))
        with mock.patch.object(client_env, "self_command", return_value="/opt/vc"):
            note = membership.project_note("join", "game", "y", None, root)
        self.assertEqual(note, "  note: project y is the checkout %s (.git); if that is the "
                         "wrong project: /opt/vc leave game --project y (then join again with "
                         "--project P)" % root)

    def test_cleaning_and_cutting(self):
        for text, want in (("Web", "web"), ("a  b--c", "a-b-c"), ("-x-", "x"),
                           ("游戏_ui", "_ui"), ("abcdefghijklmnopq", "abcdefghijklmn"),
                           ("abcdefghijklm-op", "abcdefghijklm"), ("...", ""), ("Ä", "")):
            with self.subTest(text=text):
                self.assertEqual(membership.clean_project(text), want)

    def test_member_names(self):
        cfg = self.cfg()
        self.assertEqual(membership.member_name(cfg, project="UI"), "mac-ui")
        self.assertEqual(membership.member_name(cfg, project="UI", role="b2"), "mac-ui-b2")
        # the longest: 10 + 1 + 14 + 1 + 6
        name = membership.member_name(self.cfg("x" * 10), project="p" * 20, role="r" * 6)
        self.assertEqual(len(name), 32)
        for role in ("", "abcdefg", "A", "a-b"):
            with self.subTest(role=role):
                with self.assertRaises(VCharonError) as cm:
                    membership.member_name(cfg, project="ui", role=role)
                self.assertEqual(cm.exception.code, "config")
        with self.assertRaises(VCharonError) as cm:
            membership.member_name(cfg, project="...")
        self.assertEqual(cm.exception.message, "the project's name comes out empty: give "
                                               "--project")
        # over 32 (a box that config would refuse)
        with self.assertRaises(VCharonError) as cm:
            membership.member_name(self.cfg("x" * 11), project="p" * 14, role="r" * 6)
        self.assertIn("at most 32 characters", cm.exception.message)

    def test_the_box_defaults_to_the_os(self):
        for osn, word in (("linux", "linux"), ("darwin", "mac"), ("windows", "win")):
            with (self.subTest(osn=osn),
                  mock.patch.object(platform, "os_name", return_value=osn)):
                self.assertEqual(client_env.os_word(), word)
                cfg = self.cfg(None)
                self.assertEqual((cfg.box_name, cfg.box_source), (word, "os"))
                self.assertEqual(cfg.box_text(), "%s (default, from the OS)" % word)
                self.assertEqual(membership.member_name(cfg, project="UI"), word + "-ui")
        cfg = self.cfg("laptop")
        self.assertEqual((cfg.box_name, cfg.box_source), ("laptop", "config"))
        self.assertEqual(cfg.box_text(), "laptop (set in /x/vcharon.ini)")


class ProjectNoteTest(ChannelCase):
    """join and create say where a project part they derived came from, and how to undo the
    membership (DESIGN, "Member names"): one note line right after their `vcharon: join|create`
    line, never with --project, and never in a channel file (it may name a path)."""

    def run_in(self, cwd, *argv):
        """stdout's lines of argv run from cwd, which must exit 0 with nothing on stderr; and
        the folder as the process sees it (macOS's getcwd gives /private/var for /var)."""
        os.chdir(cwd)
        code, out, err = self.channel(*argv)
        self.assertEqual((code, err), (0, ""), out)
        return out.splitlines(), os.getcwd()

    def undo(self, verb, flags_):
        return client_env.runnable("if that is the wrong project: vcharon %s game %s (then %s "
                                 "again with --project P)" % (
                                     "close" if verb == "create" else "leave", flags_,
                                     "create it" if verb == "create" else "join"))

    def test_a_workspace_of_checkouts(self):
        no_checkout_above(self, self.tmp)
        # a folder that isn't a checkout, holding checkouts: the name depends on where the
        # agent starts, so each start says which it was
        ws = os.path.join(self.tmp, "ws")
        src = os.path.join(ws, "server", "src")
        deep = os.path.join(src, "deep")
        os.makedirs(deep)
        os.mkdir(os.path.join(src, ".svn"))
        self.use_box("laptop")
        lines, _ = self.run_in(ws, "create", "game", "--local")
        self.assertEqual(lines[:2], [
            "vcharon: create game  as laptop-ws on this machine",
            "  note: project ws is this folder's name (no .git, .svn or .hg here or above); "
            + self.undo("create", "--project ws")])
        self.use_box("mac")
        lines, here = self.run_in(deep, "join", "game", "--local", "--role", "b")
        self.assertEqual(lines[:2], [
            "vcharon: join game  as mac-src-b on this machine",
            "  note: project src is the checkout %s (.svn); " % os.path.dirname(here)
            + self.undo("join", "--project src --role b")])
        # the path is this box's only: no channel file holds it
        files = {rel: data for rel, data in self.server_tree().items() if data is not None}
        self.assertIn("game/mac-src-b/MEMBER.md", files)
        for rel, data in files.items():
            self.assertNotIn(os.path.dirname(here).encode("utf-8"), data, rel)
            self.assertNotIn(b"note: project", data, rel)

    def test_a_checkout_in_the_current_folder(self):
        self.lead(where=("--local",))
        for mark in (".git", ".hg"):
            with self.subTest(mark=mark):
                repo = os.path.join(self.tmp, "co" + mark[1:])
                os.makedirs(os.path.join(repo, mark))
                lines, here = self.run_in(repo, "join", "game", "--local")
                self.assertEqual(lines[1], "  note: project co%s is the checkout %s (%s); "
                                 % (mark[1:], here, mark)
                                 + self.undo("join", "--project co" + mark[1:]))

    def test_a_rejoin_notes_it_without_the_undo(self):
        # the record is found by the project the folder gives, so the second join is a rejoin
        # of the same name: still from the folder, so still noted, but its name is settled:
        # no leave offered at each session
        self.lead(where=("--local",))
        lines, here = self.run_in(self.project, "join", "game", "--local")
        where = "  note: project web is the checkout %s (.git)" % here
        self.assertEqual(lines[1], where + "; " + self.undo("join", "--project web"))
        lines, _ = self.run_in(self.project, "join", "game", "--local")
        self.assertEqual(lines[1], where)
        self.assertIn("  took back game/mac-web; the leader is laptop-ui", lines)

    def test_a_join_that_takes_back_its_folder_has_no_undo(self):
        # after a leave there is no record, but the folder this machine left is still in the
        # channel: the join takes it back, its name settled at the first join, so no leave
        # is offered. The lobby gives it back by itself, a work channel with --rejoin
        lines, here = self.run_in(self.project, "join", "lobby", "--local")
        where = "  note: project web is the checkout %s (.git)" % here
        self.assertEqual(lines[1], where + "; " + client_env.runnable(
            "if that is the wrong project: vcharon leave lobby --project web (then join again "
            "with --project P)"))
        self.run_in(self.project, "leave", "lobby")
        lines, _ = self.run_in(self.project, "join", "lobby", "--local")
        self.assertEqual(lines[1], where)
        self.assertTrue(lines[2].startswith("  took back lobby/mac-web"), lines)
        self.lead(where=("--local",))
        self.run_in(self.project, "join", "game", "--local")
        self.run_in(self.project, "leave", "game")
        # refused before anything is written: no note, and no undo for a join that didn't
        # happen
        code, out, _ = self.channel("join", "game", "--local")
        self.assertEqual(code, 1)
        self.assertNotIn("note: project", out)
        lines, _ = self.run_in(self.project, "join", "game", "--local", "--rejoin")
        self.assertEqual(lines[1], where)
        self.assertIn("  took back game/mac-web; the leader is laptop-ui", lines)

    def test_a_note_comes_after_the_also_hold_one(self):
        # "note: this project also holds" comes before the vcharon: line; the project note after it
        self.lead(where=("--local",))
        self.run_in(self.project, "join", "game", "--local", "--role", "b")
        lines, here = self.run_in(self.project, "join", "game", "--local")
        self.assertEqual(lines[:3], [
            "note: this project also holds game on this machine as mac-web-b (--project web "
            "--role b), another session's or yours with other flags; that membership stands, "
            "and this join is a separate one",
            "vcharon: join game  as mac-web on this machine",
            "  note: project web is the checkout %s (.git); " % here
            + self.undo("join", "--project web")])

    def test_no_note_with_project(self):
        for argv in (("create", "game", "--local", "--project", "ui"),
                     ("join", "game", "--local", "--project", "api")):
            with self.subTest(argv=argv):
                lines, _ = self.run_in(self.project, *argv)
                self.assertEqual([l for l in lines if "note: project" in l], [])


class StaleMembershipTest(ChannelCase):
    """A membership kept after its channel ended (no leave after the close), or after its folder
    at the server went: join and create refuse it, leave clears it."""

    def closed_without_leave(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.use_box("laptop")
        self.ok("close", "game", "--project", "ui")
        self.use_box("mac")

    def leave_fix(self, verb):
        return client_env.runnable(
            "run vcharon leave game --project web (it posts nothing, and removes this machine's "
            "files of that membership), then %s again" % verb)

    def test_join_after_the_channel_was_made_again(self):
        self.closed_without_leave()
        self.lead(box="linux", project="ui")
        before = self.server_tree()
        self.assertEqual(self.refusal("join", "game", "--server", "fake-dest"), (
            "ERROR channel: your join record of game as mac-web is of an earlier channel: game on "
            "fake-dest has no folder mac-web (the channel was made again, or the folder removed)",
            self.leave_fix("join")))
        # a folder of the name there (made by hand), but another leader than the record's
        write_tree(self.root, {"game/mac-web/": None})
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                         "ERROR channel: your join record of game as mac-web is of an earlier "
                         "channel: game on fake-dest is led by linux-ui, not laptop-ui (the "
                         "channel was made again)")
        out = self.ok("leave", "game")
        lines = out.splitlines()
        self.assertIn("  note    game on the server is led by linux-ui, not laptop-ui (the "
                      "channel was made again)", lines)
        self.assertIn("  note    nothing of game as mac-web is left on this machine", lines)
        # no LEAVE went into the new channel; nothing of the old membership is left here
        os.rmdir(os.path.join(self.root, "game", "mac-web"))
        self.assertEqual(self.server_tree(), before)
        self.assertEqual([p for p in read_tree(self.homes["mac"]) if "game.mac-web" in p], [])
        # a new member now, led by the new leader
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  claimed game/mac-web; the leader is linux-ui", out.splitlines())
        member = entries.header_of(entries.read_text(
            os.path.join(self.root, "game", "mac-web", "MEMBER.md")), "mac-web")
        self.assertEqual(member["leader"], "linux-ui")

    def test_create_after_a_close_without_leave(self):
        self.closed_without_leave()
        self.assertEqual(self.refusal("create", "game", "--server", "fake-dest"), (
            "ERROR channel: your join record of game as mac-web is of an earlier channel: game is "
            "gone from fake-dest", self.leave_fix("create")))
        self.assertEqual(os.listdir(self.root), [])
        self.ok("leave", "game")
        self.ok("create", "game", "--server", "fake-dest")
        found = entries.parse_file(os.path.join(self.root, "game", "mac-web", "CHANNEL.md"))
        self.assertEqual([(e.name, e.number) for e in found], [("mac-web", 2)])

    def test_a_leader_s_record_of_a_gone_channel(self):
        # the leader's own record: its leave refusal is for a live channel only, or the leave
        # fix below would send it to a close, which can't remove what isn't there
        self.lead()
        shutil.rmtree(os.path.join(self.root, "game"))
        self.use_box("laptop")
        fix = client_env.runnable(
            "run vcharon leave game --project ui (it posts nothing, and removes this machine's "
            "files of that membership), then create again")
        self.assertEqual(self.refusal("create", "game", "--server", "fake-dest", "--project",
                                      "ui"),
                         ("ERROR channel: your join record of game as laptop-ui is of an "
                          "earlier channel: game is gone from fake-dest", fix))
        out = self.ok("leave", "game", "--project", "ui")
        self.assertIn("  note    game is gone on the server", out.splitlines())
        self.assertEqual([p for p in read_tree(self.homes["laptop"]) if "game.laptop-ui" in p],
                         [])
        self.ok("create", "game", "--server", "fake-dest", "--project", "ui")

    def test_a_leader_s_record_of_a_channel_made_again(self):
        self.lead()
        shutil.rmtree(os.path.join(self.root, "game"))
        self.lead(box="linux", project="ui")
        before = self.server_tree()
        self.use_box("laptop")
        line, fix = self.refusal("join", "game", "--server", "fake-dest", "--project", "ui")
        self.assertEqual(line, "ERROR channel: your join record of game as laptop-ui is of an "
                         "earlier channel: game on fake-dest has no folder laptop-ui (the "
                         "channel was made again, or the folder removed)")
        self.assertIn(client_env.runnable("vcharon leave game --project ui"), fix)
        out = self.ok("leave", "game", "--project", "ui")
        self.assertIn("  note    game on the server has no folder laptop-ui (the channel was "
                      "made again, or the folder removed)", out.splitlines())
        # nothing posted into, or removed from, the new channel
        self.assertEqual(self.server_tree(), before)
        out = self.ok("join", "game", "--server", "fake-dest", "--project", "ui")
        self.assertIn("  claimed game/laptop-ui; the leader is linux-ui", out.splitlines())

    def test_leave_when_the_own_folder_at_the_server_is_gone(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        shutil.rmtree(os.path.join(self.root, "game", "mac-web"))
        before = self.server_tree()
        out = self.ok("leave", "game")
        lines = out.splitlines()
        self.assertIn("  note    game on the server has no folder mac-web (the channel was made "
                      "again, or the folder removed)", lines)
        self.assertEqual(lines[-2:], [
            "  note    nothing of game as mac-web is left on this machine", "OK  left game"])
        self.assertEqual(self.server_tree(), before)
        self.assertEqual([p for p in read_tree(self.homes["mac"]) if "game.mac-web" in p], [])

    def test_a_local_member_s_folder_gone(self):
        self.lead()
        self.use_box("linux")
        self.ok("join", "game", "--local", "--project", "x")
        shutil.rmtree(os.path.join(self.root, "game", "linux-x"))
        out = self.ok("leave", "game", "--project", "x")
        self.assertIn("  note    game on this machine has no folder linux-x (the channel was "
                      "made again, or the folder removed)", out.splitlines())
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))), ["laptop-ui"])
        self.assertEqual(os.listdir(os.path.join(self.homes["linux"], "state", "channels")), [])

    def test_leave_when_the_local_tree_is_gone(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        own = os.path.join(self.joined("game.mac-web"), "mac-web")
        shutil.rmtree(own)
        line, fix = self.refusal("leave", "game")
        self.assertEqual(line, "ERROR not_found: your own folder %s has no MEMBER.md on this "
                         "machine" % own)
        self.assertEqual(fix, client_env.runnable(membership.rejoin_hint("game", "fake-dest",
                                                                        "mac-web")))
        self.assertTrue(os.path.isfile(membership.record_path("game", "mac-web")))
        self.assertFalse(os.path.exists(own))
        # the rejoin brings it back; the leave then goes as usual
        self.ok("join", "game", "--server", "fake-dest")
        self.ok("leave", "game")
        results = entries.parse_file(os.path.join(self.root, "game", "mac-web", "RESULTS.md"))
        self.assertEqual([e.title for e in results], ["JOIN", "REJOIN", "LEAVE"])

    def test_a_local_member_without_its_member_file(self):
        self.lead()
        self.use_box("linux")
        self.ok("join", "game", "--local", "--project", "x")
        own = os.path.join(self.root, "game", "linux-x")
        os.remove(os.path.join(own, "MEMBER.md"))
        out = self.ok("leave", "game", "--project", "x")
        self.assertIn("  note    %s has no MEMBER.md: no LEAVE posted" % own, out.splitlines())
        results = entries.parse_file(os.path.join(own, "RESULTS.md"))
        self.assertEqual([e.title for e in results], ["JOIN"])
        self.assertEqual(os.listdir(os.path.join(self.homes["linux"], "state", "channels")), [])


class SkippedTest(ChannelCase):
    """channels.d/ files that are broken, through the commands."""

    PUSH = textwrap.dedent("""\
        [vcharon]
        box = mac

        [push]
        ssh       = fake-dest
        from      = local:path
        from.path = {src}
        to        = remote:dir
        to.path   = inbox
        to.create = yes
        """)

    def setUp(self):
        ChannelCase.setUp(self)
        util.use_test_jobs(self)
        self.src = os.path.join(self.tmp, "src")
        write_tree(self.src, {"a.txt": b"hi"})
        with open(os.path.join(self.vcharon_home, "vcharon.ini"), "w") as f:
            f.write(self.PUSH.format(src=self.src))
        write_tree(self.vcharon_home, {"channels.d/game.mac-x.ini": b"[game.mac-x]\nssh = \n"})

    def vcharon_log(self):
        with open(os.path.join(self.vcharon_home, "logs", "vcharon.log"), encoding="utf-8") as f:
            return f.read()

    def test_other_jobs_run(self):
        code, _out, err = self.run_jobs("push")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("skipped channels.d/game.mac-x.ini: [game.mac-x]: holds only a channel "
                      "section, with mailbox keys", self.vcharon_log())

    def test_naming_one_fails_with_its_error(self):
        code, _out, err = self.run_jobs("game.mac-x.down")
        self.assertEqual(code, 3)
        self.assertTrue(err.startswith("ERROR config: channels.d/game.mac-x.ini [game.mac-x]: "
                                       "holds only a channel section"), err)
        self.assertIn("  fix: fix %s, or delete it" % os.path.join(
            self.vcharon_home, "channels.d", "game.mac-x.ini"), err)
        # the file is prose in the fix: printed with the home as ~
        with mock.patch.object(platform, "home", return_value=self.vcharon_home):
            _code, _out, err = self.run_jobs("game.mac-x.down")
        self.assertIn("  fix: fix %s, or delete it"
                      % os.path.join("~", "channels.d", "game.mac-x.ini"), err)
        # through the command line: the membership's record finds the broken section
        self.write_record("game", "mac-x", "laptop-ui", project="x")
        for argv in (["sync", "game"], ["watch", "game"], ["read", "game"]):
            with self.subTest(argv=argv):
                code, _out, err = self.run_cli(*argv + ["--project", "x"])
                self.assertEqual(code, 3)
                self.assertTrue(err.startswith("ERROR config: channels.d/game.mac-x.ini "
                                               "[game.mac-x]: holds only a channel section"), err)

    def test_doctor_lists_them(self):
        os.environ.pop("SSH_AUTH_SOCK", None)
        code, out, _err = self.run_cli("doctor")
        self.assertEqual(code, 0, out)
        warns = [" ".join(l.split()) for l in out.splitlines() if l.startswith("  warn  config")]
        self.assertEqual([w.split(":")[0] for w in warns],
                         ["warn config skipped channels.d/game.mac-x.ini"])


class ClaimerTest(ChannelCase):
    """Whose a member folder is: MEMBER.md's claimer:, a hash of the channel's name and this
    machine's id; another machine's is refused, --takeover the only way past it."""

    def another_machine(self, cid=OTHER_CLIENT, key="mac2", box="mac"):
        """A second machine with box box: a VCHARON_HOME of its own and its own client id."""
        home = self.use_box(key)
        with open(os.path.join(home, "vcharon.ini"), "w") as f:
            f.write("[vcharon]\nbox = %s\n" % box)
        patcher = mock.patch.object(client_env, "client_id", return_value=(cid, "machine id"))
        patcher.start()
        # a patch the test stopped already is a no-op here
        self.addCleanup(patcher.stop)
        return patcher

    def server_member(self, name="mac-web"):
        return entries.header_of(entries.read_text(
            os.path.join(self.root, "game", name, "MEMBER.md")), name)

    def test_the_claimer_id(self):
        mine = client_env.claimer("game")
        cid = hashlib.sha256(("vcharon:" + TEST_MACHINE_ID).encode()).hexdigest()[:32]
        self.assertEqual(client_env.client_id(), (cid, "from the machine id"))
        self.assertEqual(mine, hashlib.sha256(("game:" + cid).encode()).hexdigest()[:16])
        # another channel, another id; no raw id in it
        self.assertNotEqual(client_env.claimer("docs"), mine)
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.assertEqual(self.server_member()["claimer"], mine)
        self.assertNotIn(TEST_MACHINE_ID, entries.read_text(
            os.path.join(self.root, "game", "mac-web", "MEMBER.md")))

    def test_another_machine_is_refused(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        before = self.server_tree()
        self.another_machine()
        for extra in ((), ("--rejoin",)):
            with self.subTest(extra=extra):
                line, fix = self.refusal("join", "game", "--server", "fake-dest", *extra)
                self.assertEqual(line, "ERROR channel: another machine holds mac-web in game")
                self.assertEqual(fix, client_env.runnable(
                    "on this machine, run: vcharon setup --box NAME (ask your user for one), then "
                    "join again; only if your user confirms that this machine made that folder "
                    "(its state was wiped), run: vcharon join game --server fake-dest --rejoin "
                    "--takeover --project web"))
        self.assertEqual(self.server_tree(), before)
        self.assertFalse(os.path.exists(os.path.join(self.homes["mac2"], "state", "channels")))
        # its own box name: another member
        with open(os.path.join(self.homes["mac2"], "vcharon.ini"), "w") as f:
            f.write("[vcharon]\nbox = mac2\n")
        self.ok("join", "game", "--server", "fake-dest")
        self.assertEqual(self.server_member("mac2-web")["claimer"],
                         hashlib.sha256(
                             ("game:" + OTHER_CLIENT).encode()).hexdigest()[:16])

    def test_a_local_member_too(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        self.another_machine()
        self.assertEqual(self.refusal("join", "game", "--local", "--rejoin")[0],
                         "ERROR channel: another machine holds mac-web in game")

    def test_with_a_record_here(self):
        # the folder was taken over from elsewhere: this box's record doesn't take it back
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        with mock.patch.object(client_env, "client_id", return_value=(OTHER_CLIENT, "x")):
            line, fix = self.refusal("join", "game", "--server", "fake-dest")
        self.assertEqual(line, "ERROR channel: another machine holds mac-web in game, though "
                               "this box has a join record of it")
        self.assertTrue(fix.startswith("ask your user; only if they confirm"), fix)

    def test_no_claimer_is_the_record_or_rejoin(self):
        # the same claimer without a record is CreateJoinTest's name-taken test
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        # no claimer: (a MEMBER.md from before it): the record, or --rejoin, as before
        srv = os.path.join(self.root, "game", "mac-web", "MEMBER.md")
        with open(srv, encoding="utf-8") as f:
            text = f.read()
        with open(srv, "w", encoding="utf-8") as f:
            f.write("\n".join(l for l in text.split("\n") if not l.startswith("claimer:")))
        self.another_machine(key="mac3")
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                         "ERROR channel: the name mac-web is taken in game")
        self.ok("join", "game", "--server", "fake-dest", "--rejoin")

    def test_takeover(self):
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        own = os.path.join(self.joined("game.mac-web"), "mac-web")
        entries.post(os.path.join(own, "RESULTS.md"), own, "mac-web", "work", ["@laptop-ui"],
                     body="b")
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        srv = os.path.join(self.root, "game", "mac-web", "MEMBER.md")
        with open(srv, "rb") as f:
            old = f.read()
        mine = client_env.claimer("game")
        # this machine, its state wiped: a new client id
        other = self.another_machine()
        theirs = client_env.claimer("game")
        # --takeover only with --rejoin
        self.assertEqual(self.refusal("join", "game", "--server", "fake-dest", "--takeover",
                                      code=3)[0], "ERROR config: --takeover goes with --rejoin")
        out = self.ok("join", "game", "--server", "fake-dest", "--rejoin", "--takeover")
        self.assertIn("  took over game/mac-web: its claimer is this machine's now", out)
        # only the claimer: line changed, at the server too; the old entries are kept
        with open(srv, "rb") as f:
            new = f.read()
        self.assertEqual(new, old.replace(("claimer: %s" % mine).encode(),
                                          ("claimer: %s" % theirs).encode()))
        self.assertIn("work", entries.read_text(
            os.path.join(self.root, "game", "mac-web", "RESULTS.md")))
        # the first machine is now the other one
        self.use_box("mac")
        other.stop()
        self.assertEqual(self.refused("join", "game", "--server", "fake-dest"),
                         "ERROR channel: another machine holds mac-web in game, though this "
                         "box has a join record of it")

    def test_takeover_local(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        self.another_machine()
        self.ok("join", "game", "--local", "--rejoin", "--takeover")
        self.assertEqual(self.server_member()["claimer"], client_env.claimer("game"))

    def test_set_header(self):
        own = os.path.join(self.tmp, "own")
        os.makedirs(own)
        path = os.path.join(own, "MEMBER.md")
        entries.post(path, own, "a", "member", ["@a"], header=[("box", "x")], number=1)
        entries.post(path, own, "a", "two", ["@a"], header=[("claimer", "keep")])
        with open(path, "rb") as f:
            before = f.read()
        os.chmod(path, 0o640)
        # added at the header's end, then replaced; the other entry's line untouched
        entries.set_header(path, own, "a", 1, "claimer", "1" * 16)
        self.assertEqual(entries.header_of(entries.read_text(path), "a"),
                         {"box": "x", "claimer": "1" * 16})
        entries.set_header(path, own, "a", 1, "claimer", "2" * 16)
        with open(path, "rb") as f:
            after = f.read()
        self.assertEqual(after, before.replace(b"box: x\n", b"box: x\nclaimer: " + b"2" * 16
                                               + b"\n", 1))
        if os.name != "nt":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)
        with self.assertRaises(VCharonError):
            entries.set_header(path, own, "b", 1, "claimer", "x")
        # CRLF kept
        with open(path, "wb") as f:
            f.write(b"# MEMBER\r\n\r\n## t \xe2\x80\x94 a#1 \xe2\x80\x94 member\r\nto: @a\r\n"
                    b"claimer: old\r\n\r\nbody\r\n")
        entries.set_header(path, own, "a", 1, "claimer", "new")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"# MEMBER\r\n\r\n## t \xe2\x80\x94 a#1 \xe2\x80\x94 "
                             b"member\r\nto: @a\r\nclaimer: new\r\n\r\nbody\r\n")

    def test_set_header_stops_at_the_next_heading(self):
        own = os.path.join(self.tmp, "own2")
        os.makedirs(own)
        path = os.path.join(own, "MEMBER.md")
        text = ("# MEMBER\n\n## t \u2014 a#1 \u2014 member\nto: @a\nbox: x\n"
                "## t \u2014 a#2 \u2014 two\nto: @a\nagent: keep\n")
        # newline="": the file holds \n on every host (set_header keeps a file's line ends)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        entries.set_header(path, own, "a", 1, "agent", "codex")
        found = entries.parse_file(path)
        self.assertEqual([e.header for e in found], [[("box", "x"), ("agent", "codex")],
                                                     [("agent", "keep")]])
        self.assertEqual(entries.read_text(path), text.replace(
            "box: x\n", "box: x\nagent: codex\n"))

    def test_the_client_id_file(self):
        # a Linux box with no machine id: a random id, made once in the state folder, used for
        # the claimer. Linux is declared only around client_id: over a whole command it would
        # also give this host's paths Linux's rules (a Windows host's C:\ isn't absolute there).
        self.lead()
        with mock.patch.object(platform, "machine_id", return_value=None):
            with mock.patch.object(platform, "os_name", return_value="linux"):
                self.assertEqual(client_env.client_id(make=False), (None, "random"))
                self.assertIsNone(client_env.claimer("game", make=False))
                made = client_env.client_id()
            path = client_env.client_id_path()
            with open(path, "rb") as f:
                before = f.read()
            cid, origin = before.decode("ascii").split("\n")[:2]
            self.assertEqual(made, (cid, origin))
            self.assertEqual(origin, "random")
            self.assertRegex(cid, r"\A[0-9a-f]{32}\Z")
            self.ok("join", "game", "--server", "fake-dest")
            with open(path, "rb") as f:
                self.assertEqual(f.read(), before)
            self.assertEqual(client_env.client_id(), (cid, "random"))
            self.assertEqual(self.server_member()["claimer"], hashlib.sha256(
                ("game:" + cid).encode()).hexdigest()[:16])
        # a machine id that turns up later, or fails once, changes nothing: the file counts
        self.assertEqual(client_env.client_id(), (cid, "random"))
        with mock.patch.object(platform, "machine_id", side_effect=[None, "1" * 32]):
            self.assertEqual(client_env.client_id(), (cid, "random"))
        # a broken file is refused, never replaced: a new id would look like another machine
        with open(path, "w") as f:
            f.write("x\n")
        line = self.refused("join", "game", "--server", "fake-dest", "--role", "b", code=3)
        self.assertEqual(line, "ERROR config: %s isn't a client id (32 hex digits)" % path)

    def test_a_wiped_state_folder_gets_the_same_id(self):
        # from the machine id: made again the same; it stays after the machine id is gone
        cid, origin = client_env.client_id()
        self.assertEqual(origin, "from the machine id")
        os.remove(client_env.client_id_path())
        self.assertEqual(client_env.client_id(), (cid, origin))
        # whatever the OS: the file counts, so not even a Mac's failed read refuses
        for osn in ("linux", "darwin"):
            with mock.patch.object(platform, "machine_id", return_value=None), \
                    mock.patch.object(platform, "os_name", return_value=osn):
                self.assertEqual(client_env.client_id(), (cid, origin))
        os.environ["VCHARON_TEST_MACHINE_ID"] = OTHER_MACHINE
        self.assertEqual(client_env.client_id(), (cid, origin))

    def test_an_empty_client_id_file(self):
        # read again a few times (a writer racing), then refused; never written over
        path = client_env.client_id_path()
        os.makedirs(os.path.dirname(path))
        open(path, "wb").close()
        sleeps = []
        with (mock.patch.object(client_env.time, "sleep", sleeps.append),
              self.assertRaises(VCharonError) as cm):
            client_env.client_id()
        self.assertEqual(cm.exception.message, "%s isn't a client id (32 hex digits)" % path)
        self.assertEqual(sleeps, [client_env.CLIENT_ID_PAUSE] * (client_env.CLIENT_ID_TRIES - 1))
        self.assertEqual(os.path.getsize(path), 0)
        # filled in by the other writer between two reads: taken
        calls = []

        def fill(seconds):
            calls.append(seconds)
            with open(path, "w") as f:
                f.write("a" * 32 + "\nrandom\n")
        with mock.patch.object(client_env.time, "sleep", fill):
            self.assertEqual(client_env.client_id(), ("a" * 32, "random"))
        self.assertEqual(len(calls), 1)
        # no temp file left beside it
        self.assertEqual(os.listdir(os.path.dirname(path)), ["client-id"])

    def test_no_hard_links_falls_back_to_an_exclusive_create(self):
        # FAT, exFAT, some SMB and FUSE mounts: os.link fails with EPERM and the like. The
        # link path on every host: NTFS has os.link too, though a Windows host renames.
        windows = mock.patch.object(client_env.fsops, "WINDOWS", False)
        windows.start()
        self.addCleanup(windows.stop)

        def no_link(src, dst):
            raise OSError(errno.EPERM, "Operation not permitted")
        with mock.patch.object(client_env.os, "link", no_link):
            cid, origin = client_env.client_id()
            self.assertEqual(origin, "from the machine id")
            path = client_env.client_id_path()
            self.assertEqual(os.listdir(os.path.dirname(path)), ["client-id"])
            with open(path) as f:
                self.assertEqual(f.read(), "%s\nfrom the machine id\n" % cid)
            # another run's file there: kept, and read
            os.remove(path)
            with open(path, "w") as f:
                f.write("c" * 32 + "\nrandom\n")
            self.assertEqual(client_env.client_id(), ("c" * 32, "random"))
        # any other link error is an error
        with mock.patch.object(client_env.os, "link",
                               side_effect=OSError(errno.EIO, "I/O error")):
            os.remove(path)
            with self.assertRaises(VCharonError):
                client_env.client_id()
        self.assertFalse(os.path.exists(path))

    def test_the_rename_path_keeps_another_run_s_file(self):
        # Windows' way: a rename, which fails when another run's file is there. A fake rename
        # on every host, since a POSIX one would replace that file.
        path = client_env.client_id_path()
        folder = os.path.dirname(path)

        def lost_race(src, dst):
            with open(dst, "wb") as f:
                f.write(b"c" * 32 + b"\nrandom\n")
            raise FileExistsError(errno.EEXIST, "File exists", dst)
        with mock.patch.object(client_env.fsops, "WINDOWS", True):
            with mock.patch.object(client_env.os, "rename", lost_race):
                self.assertEqual(client_env.client_id(), ("c" * 32, "random"))
            self.assertEqual(os.listdir(folder), ["client-id"])
            # any other rename error is an error, and leaves no file behind
            os.remove(path)
            with (mock.patch.object(client_env.os, "rename",
                                    side_effect=OSError(errno.EIO, "I/O error")),
                  self.assertRaises(VCharonError)):
                client_env.client_id()
        self.assertEqual(os.listdir(folder), [])

    @unittest.skipUnless(os.name == "nt", "only Windows' rename refuses an existing file")
    def test_windows_rename_never_replaces_a_file(self):
        # the real rename: another run's file turns up after the first read; kept, and read
        path = client_env.client_id_path()
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)

        def other_run_first():
            with open(path, "wb") as f:
                f.write(b"c" * 32 + b"\nrandom\n")
            return "1" * 32
        with mock.patch.object(platform, "machine_id", other_run_first):
            self.assertEqual(client_env.client_id(), ("c" * 32, "random"))
        self.assertEqual(os.listdir(folder), ["client-id"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"c" * 32 + b"\nrandom\n")

    def test_the_host_os_picks_link_or_rename(self):
        # a test that declares Windows on a POSIX host still links: a POSIX rename would
        # replace another run's file
        if os.name == "nt":
            self.skipTest("this host renames")
        with mock.patch.object(platform, "os_name", return_value="windows"), \
                mock.patch.object(client_env.os, "rename",
                                  side_effect=AssertionError("renamed")):
            self.assertEqual(client_env.client_id()[1], "from the machine id")

    def test_a_mac_or_windows_without_its_id_is_refused(self):
        # those always have one: a missing id is a failed read, never a random id kept
        for osn in ("darwin", "windows"):
            with (self.subTest(osn=osn),
                  mock.patch.object(platform, "os_name", return_value=osn),
                  mock.patch.object(platform, "machine_id", return_value=None)):
                path = client_env.client_id_path()
                for make in (True, False):
                    with self.assertRaises(VCharonError) as cm:
                        client_env.client_id(make)
                    self.assertTrue(cm.exception.message.startswith(
                        "couldn't read this machine's id ("), cm.exception.message)
                    self.assertEqual(cm.exception.hint, "run the command again; if it "
                                     "keeps failing, your user can write %s by hand: 32 "
                                     "hex digits (0-9, a-f), then a line: random" % path)
                # the file is prose in the fix: printed with the home as ~
                home = os.path.dirname(os.path.dirname(path))
                with (mock.patch.object(platform, "home", return_value=home),
                      self.assertRaises(VCharonError) as cm):
                    client_env.client_id(False)
                self.assertIn(" can write ~%s by hand" % path[len(home):],
                              shown_hint(cm.exception.hint))
                self.assertFalse(os.path.exists(path))
                # the way out the fix names: a file written by hand is taken
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w") as f:
                    f.write("d" * 32 + "\nrandom\n")
                self.assertEqual(client_env.client_id(), ("d" * 32, "random"))
                os.remove(path)
        with mock.patch.object(platform, "machine_id", return_value=None), \
                mock.patch.object(platform, "os_name", return_value="linux"):
            self.assertEqual(client_env.client_id()[1], "random")

    @unittest.skipIf(os.name == "nt", "a hard link here; Windows renames")
    def test_two_first_runs_one_id(self):
        # the second run's link fails: it reads the first one's id, and drops its temp file
        path = client_env.client_id_path()
        os.makedirs(os.path.dirname(path))
        real_link = os.link

        def first_wins(src, dst):
            with open(dst, "w") as f:
                f.write("b" * 32 + "\nrandom\n")
            return real_link(src, dst)
        with mock.patch.object(client_env.os, "link", first_wins):
            self.assertEqual(client_env.client_id(), ("b" * 32, "random"))
        self.assertEqual(os.listdir(os.path.dirname(path)), ["client-id"])


class MemberFieldsTest(ChannelCase):
    """MEMBER.md's fields, the agent, and no host name or path in a channel's files."""

    def test_agent_flag_and_detection(self):
        self.lead(where=("--local",))
        own = os.path.join(self.root, "game")
        self.ok("join", "game", "--local", "--agent", "codex")
        self.assertEqual(entries.header_of(entries.read_text(
            os.path.join(own, "mac-web", "MEMBER.md")), "mac-web")["agent"], "codex")
        # one detected agent, and none; test_detect_agent has the whole table
        for env, want in (({"CLAUDECODE": "1"}, "claude"), ({}, "other")):
            with self.subTest(env=env):
                role = "r%d" % len(os.listdir(own))
                with mock.patch.dict(os.environ, env):
                    self.ok("join", "game", "--local", "--role", role)
                self.assertEqual(entries.header_of(entries.read_text(
                    os.path.join(own, "mac-web-" + role, "MEMBER.md")),
                    "mac-web-" + role)["agent"], want)
        # --agent wins over the environment; agy is accepted; an unknown name is a usage error
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--local", "--role", "x", "--agent", "opencode")
        self.assertEqual(entries.header_of(entries.read_text(
            os.path.join(own, "mac-web-x", "MEMBER.md")), "mac-web-x")["agent"], "opencode")
        self.ok("join", "game", "--local", "--role", "a", "--agent", "agy")
        self.assertEqual(entries.header_of(entries.read_text(
            os.path.join(own, "mac-web-a", "MEMBER.md")), "mac-web-a")["agent"], "agy")
        self.assertIn("mac-web-a", self.ok("list", "--local"))
        self.assertIn("agent agy", self.ok("list", "--local"))
        self.assertEqual(self.channel("join", "game", "--local", "--agent", "vim")[0], 3)

    def test_detect_agent(self):
        self.assertIsNone(client_env.detect_agent({}))
        self.assertEqual(client_env.detect_agent({"CLAUDECODE": "1"}), "claude")
        self.assertEqual(client_env.detect_agent({"CODEX_THREAD_ID": "x"}), "codex")
        self.assertEqual(client_env.detect_agent({"OPENCODE": "1"}), "opencode")
        self.assertIsNone(client_env.detect_agent({"CLAUDECODE": "", "OPENCODE": ""}))
        self.assertIsNone(client_env.detect_agent({"CLAUDECODE": "1", "CODEX_THREAD_ID": "x"}))

    def test_no_host_name_or_path_in_channel_files(self):
        host = "zz-host-7f3q"
        with mock.patch("socket.gethostname", return_value=host), \
                mock.patch("platform.node", return_value=host):
            self.lead(where=("--local",))
            self.ok("join", "game", "--local", "--project", "local")
            self.ok("join", "game", "--server", "fake-dest")
            self.assertEqual(self.run_cli("post", "game", "--to", "@laptop-ui", "--title", "t",
                                          "--body", "b")[0], 0)
            self.assertEqual(self.run_cli("sync", "game")[0], 0)
        import socket
        words = [host, socket.gethostname(), self.tmp, os.path.realpath(self.tmp),
                 self.home, os.path.expanduser("~"), TEST_MACHINE_ID]
        tree = read_tree(self.root)
        files = [p for p, data in tree.items() if data is not None]
        self.assertEqual(sorted(p.rsplit("/", 1)[1] for p in files),
                         ["CHANNEL.md", "MEMBER.md", "MEMBER.md", "MEMBER.md", "RESULTS.md",
                          "RESULTS.md"])
        for path in files:
            text = tree[path].decode("utf-8")
            self.assertNotIn("server host", text, path)
            for word in words:
                self.assertNotIn(word, text, (path, word))
        header = entries.header_of(tree["game/mac-web/MEMBER.md"].decode("utf-8"), "mac-web")
        self.assertEqual(sorted(header), ["agent", "box", "channel", "claimer", "leader", "name",
                                          "os", "project", "vcharon"])
        self.assertEqual((header["box"], header["os"], header["project"]),
                         ("mac", client_env.os_word(), "web"))

    def test_a_rejoin_updates_the_agent(self):
        # one checkout, Claude Code one day and Codex the next: the folder keeps its name
        self.lead()
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--server", "fake-dest")
        self.assertEqual(self.member_header()["agent"], "claude")
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t"}):
            out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  agent: codex (your MEMBER.md said claude)", out)
        # sent by the rejoin's sync
        self.assertEqual(self.member_header()["agent"], "codex")
        out = self.ok("join", "game", "--server", "fake-dest", "--agent", "codex")
        self.assertNotIn("  agent: ", out)
        # a local member, --agent; and with the pull of a lost tree first
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.ok("join", "docs", "--local")
        self.ok("join", "docs", "--local", "--agent", "opencode")
        self.assertEqual(self.member_header("docs")["agent"], "opencode")
        shutil.rmtree(self.joined("game.mac-web"))
        os.remove(os.path.join(os.environ["VCHARON_HOME"], "state", "game.mac-web.up.json"))
        out = self.ok("join", "game", "--server", "fake-dest", "--agent", "claude")
        self.assertIn("pulled your folder from the server", out)
        self.assertIn("  agent: claude (your MEMBER.md said codex)", out)
        self.assertEqual(self.member_header()["agent"], "claude")

    def test_a_rejoin_from_a_plain_terminal_keeps_the_agent(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local", "--agent", "codex")
        out = self.ok("join", "game", "--local")
        self.assertNotIn("  agent: ", out)
        self.assertEqual(self.member_header()["agent"], "codex")

    def test_a_rejoin_updates_the_version(self):
        # a member that joined with another vcharon: the rejoin says which one runs now
        self.lead()
        self.ok("join", "game", "--server", "fake-dest")
        self.assertEqual(self.member_header()["vcharon"], vcharon.VERSION)
        own = os.path.join(self.joined("game.mac-web"), "mac-web")
        path = os.path.join(own, "MEMBER.md")
        entries.set_header(path, own, "mac-web", 1, "vcharon", "0.0.9")
        out = self.ok("join", "game", "--server", "fake-dest")
        # what happened, and that nothing is left to do
        self.assertIn("  vcharon: %s (your MEMBER.md said 0.0.9; join updated it, so there is "
                      "nothing for you to do)" % vcharon.VERSION, out)
        # sent by the rejoin's sync
        self.assertEqual(self.member_header()["vcharon"], vcharon.VERSION)
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertNotIn("  vcharon: ", out)
        # a MEMBER.md written before the line existed: added at the header's end, the rest kept
        with open(path, "rb") as f:
            text = f.read()
        old = text.replace(b"vcharon: %s\n" % vcharon.VERSION.encode(), b"")
        with open(path, "wb") as f:
            f.write(old)
        out = self.ok("join", "game", "--server", "fake-dest")
        self.assertIn("  vcharon: %s (your MEMBER.md had none; join added it, so there is "
                      "nothing for you to do)" % vcharon.VERSION, out)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), text)

    def test_a_watcher_start_updates_the_version(self):
        # an update without a rejoin (a leader never rejoins; EXIT updated restarts the watcher
        # alone): the watcher's start sets the line, in place, and prints nothing
        self.lead(where=("--local",))
        self.use_box("laptop")
        own = os.path.join(self.root, "game", "laptop-ui")
        path = os.path.join(own, "MEMBER.md")
        entries.set_header(path, own, "laptop-ui", 1, "vcharon", "0.0.9")
        with open(path, "rb") as f:
            stale = f.read()
        def run_hook(*a, on_start=None, **kw):
            started.append(a)
            if on_start is not None:
                on_start()
            return 0

        started = []
        with mock.patch.object(watch, "watch_dir", run_hook):
            code, out, err = self.run_cli("watch", "game", "--project", "ui")
        self.assertEqual((code, out, err, len(started)), (0, "", "", 1))
        with open(path, "rb") as f:
            # one line changed; the heading stays, so no watcher takes the entry for edited
            self.assertEqual(f.read(), stale.replace(b"vcharon: 0.0.9",
                                                     b"vcharon: " + vcharon.VERSION.encode()))
        # a MEMBER.md from before the line: added
        with open(path, "wb") as f:
            f.write(stale.replace(b"vcharon: 0.0.9\n", b""))
        with mock.patch.object(watch, "watch_dir", run_hook):
            self.assertEqual(self.run_cli("watch", "game", "--project", "ui")[:2], (0, ""))
        self.assertEqual(entries.header_of(entries.read_text(path), "laptop-ui")["vcharon"],
                         vcharon.VERSION)
        # a remote member: its local tree's copy, which the next sync sends
        self.use_box("mac")
        self.ok("join", "game", "--server", "fake-dest")
        own = os.path.join(self.joined("game.mac-web"), "mac-web")
        entries.set_header(os.path.join(own, "MEMBER.md"), own, "mac-web", 1, "vcharon", "0.0.9")
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        self.assertEqual(self.member_header()["vcharon"], "0.0.9")
        with mock.patch.object(watch, "watch_job", run_hook):
            self.assertEqual(self.run_cli("watch", "game")[:2], (0, ""))
        self.assertEqual(self.run_cli("sync", "game")[0], 0)
        self.assertEqual(self.member_header()["vcharon"], vcharon.VERSION)

    def test_a_failed_version_update_never_stops_the_watch(self):
        self.lead(where=("--local",))
        self.use_box("laptop")
        own = os.path.join(self.root, "game", "laptop-ui")
        entries.set_header(os.path.join(own, "MEMBER.md"), own, "laptop-ui", 1, "vcharon",
                           "0.0.9")
        # a post holds the own folder's lock (another process): one try, skipped at once
        hold(self, entries.lock_path(own))
        started = time.monotonic()

        def run_hook(*a, on_start=None, **kw):
            if on_start is not None:
                on_start()
            return 0

        with mock.patch.object(watch, "watch_dir", run_hook):
            self.assertEqual(self.run_cli("watch", "game", "--project", "ui"), (0, "", ""))
        self.assertLess(time.monotonic() - started, entries.LOCK_WAIT / 3)
        self.assertEqual(self.member_header_of(own, "laptop-ui")["vcharon"], "0.0.9")
        # any other failure: the same
        busy = VCharonError("io", "can't open the post lock")
        with mock.patch.object(entries, "set_header", side_effect=busy), \
                mock.patch.object(watch, "watch_dir", run_hook):
            self.assertEqual(self.run_cli("watch", "game", "--project", "ui"), (0, "", ""))
        self.assertEqual(self.member_header_of(own, "laptop-ui")["vcharon"], "0.0.9")

    def member_header_of(self, own, name):
        return entries.header_of(entries.read_text(os.path.join(own, "MEMBER.md")), name)

    @unittest.skipUnless(CAN_SYMLINK, "no symlinks here")
    def test_a_symlinked_member_md_is_refused_before_the_record(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        path = os.path.join(self.root, "game", "mac-web", "MEMBER.md")
        elsewhere = os.path.join(self.tmp, "elsewhere.md")
        shutil.move(path, elsewhere)
        os.symlink(elsewhere, path)
        with open(elsewhere, "rb") as f:
            before = f.read()
        record = membership.record_path("game", "mac-web")
        os.remove(record)
        for extra in ((), ("--agent", "claude"), ("--takeover",)):
            with self.subTest(extra=extra):
                line, fix = self.refusal("join", "game", "--local", "--rejoin", *extra)
                self.assertEqual(line, "ERROR unsafe_path: %s isn't a regular file (a symlink, "
                                 "or a folder): vcharon writes MEMBER.md itself, and never "
                                 "through a link" % path)
                self.assertEqual(fix, "remove it by hand, then join again")
                self.assertFalse(os.path.exists(record))
        with open(elsewhere, "rb") as f:
            self.assertEqual(f.read(), before)

    def member_header(self, channel="game"):
        return entries.header_of(entries.read_text(
            os.path.join(self.root, channel, "mac-web", "MEMBER.md")), "mac-web")

    def test_member_file_reads_only_a_plain_small_file(self):
        folder = os.path.join(self.tmp, "m")
        os.makedirs(folder)
        path = os.path.join(folder, "MEMBER.md")
        body = b"# MEMBER\n\n## t \xe2\x80\x94 m#1 \xe2\x80\x94 member\nto: @m\nbox: x\n"
        self.assertIsNone(channels._member_file(folder))
        with open(path, "wb") as f:
            f.write(body)
        self.assertEqual(channels._member_file(folder), body)
        # over 64 KiB: not vcharon's, not read
        with open(path, "wb") as f:
            f.write(body + b"x" * channels.MEMBER_READ_MAX)
        self.assertIsNone(channels._member_file(folder))
        with open(path, "wb") as f:
            f.write(body.ljust(channels.MEMBER_READ_MAX, b"x"))
        self.assertEqual(len(channels._member_file(folder)), channels.MEMBER_READ_MAX)
        os.remove(path)
        if CAN_SYMLINK:
            other = os.path.join(self.tmp, "other.md")
            with open(other, "wb") as f:
                f.write(body)
            os.symlink(other, path)
            self.assertIsNone(channels._member_file(folder))
            os.remove(path)
        if hasattr(os, "mkfifo"):
            os.mkfifo(path)
            self.assertIsNone(channels._member_file(folder))
            os.remove(path)
        os.mkdir(path)
        self.assertIsNone(channels._member_file(folder))

    def test_the_box_of_a_name_kept_after_a_box_change(self):
        # the record keeps mac-web; a MEMBER.md made again says box mac, not the new box
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        with open(os.path.join(self.homes["mac"], "vcharon.ini"), "w") as f:
            f.write("[vcharon]\nbox = laptop2\n")
        os.remove(os.path.join(self.root, "game", "mac-web", "MEMBER.md"))
        out = self.ok("join", "game", "--local")
        self.assertIn("took back game/mac-web", out)
        self.assertEqual(entries.header_of(entries.read_text(
            os.path.join(self.root, "game", "mac-web", "MEMBER.md")), "mac-web")["box"], "mac")


class TakeBackAgentTest(ChannelCase):
    """A join that takes back this machine's folder with no --rejoin, while its MEMBER.md names
    another agent than this run's: a note asks whose membership it is, with the join of a
    member of its own."""

    def note(self, out):
        return [l for l in out.splitlines() if "before this join" in l]

    def member_agent(self, channel):
        return entries.header_of(entries.read_text(
            os.path.join(self.root, channel, "mac-web", "MEMBER.md")), "mac-web")["agent"]

    def test_another_agent_in_a_work_channel(self):
        # Claude Code joined; a second agent started in its folder, found by nothing
        self.lead(where=("--local",))
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--local")
        out = self.ok("join", "game", "--local")
        [note] = self.note(out)
        self.assertEqual(note, client_env.runnable(join_cmd.OTHER_AGENT_NOTE % (
            "game", "mac-web", "claude", "other", "game", "--local", "web")))
        self.assertIn("said agent: claude before this join, and this run's agent is other", note)
        # after the take-back's line, before the entries
        lines = out.splitlines()
        self.assertLess(lines.index("  took back game/mac-web; the leader is laptop-ui"),
                        lines.index(note))
        # the join it names, as this box runs vcharon
        argv = commands(join_cmd.OTHER_AGENT_NOTE % (
            "game", "mac-web", "claude", "other", "game", "--local", "web"))[0]
        self.assertEqual(argv[:7], ["join", "game", "--local", "--project", "web", "--role",
                                    "R,"])
        parse(self, argv[:6] + ["r"])
        # MEMBER.md keeps its agent: none was found or given
        self.assertEqual(self.member_agent("game"), "claude")

    def test_the_same_agent_has_no_note(self):
        # a new session of the same agent: the normal case
        self.lead(where=("--local",))
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--local")
            out = self.ok("join", "game", "--local")
        self.assertIn("took back game/mac-web", out)
        self.assertEqual(self.note(out), [])
        # a plain terminal both times, and --agent naming the one MEMBER.md has
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.ok("join", "docs", "--local")
        self.assertEqual(self.note(self.ok("join", "docs", "--local")), [])
        self.assertEqual(self.note(self.ok("join", "docs", "--local", "--agent", "other")), [])

    def test_another_agent_given_or_found(self):
        # --agent, or another agent's variable: the note names the old one, and the rejoin
        # updates agent: as it always does
        self.lead(where=("--local",))
        self.ok("join", "game", "--local", "--agent", "opencode")
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t"}):
            out = self.ok("join", "game", "--local")
        self.assertIn("  agent: codex (your MEMBER.md said opencode)", out)
        [note] = self.note(out)
        self.assertIn("said agent: opencode before this join, and this run's agent is codex",
                      note)
        self.assertEqual(self.member_agent("game"), "codex")

    def test_the_lobby_after_a_leave(self):
        # the lobby takes this machine's folder back after a leave, with no record here
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "lobby", "--local")
        self.ok("leave", "lobby")
        out = self.ok("join", "lobby", "--local")
        self.assertIn("  took back lobby/mac-web, this machine's folder; in the lobby", out)
        [note] = self.note(out)
        self.assertEqual(note, client_env.runnable(join_cmd.OTHER_AGENT_NOTE % (
            "lobby", "mac-web", "claude", "other", "lobby", "--local", "web")))
        self.assertEqual(self.member_agent("lobby"), "claude")

    def test_a_member_md_with_no_agent_has_no_note(self):
        # nothing to compare: not taken for another agent
        self.lead(where=("--local",))
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--local")
        path = os.path.join(self.root, "game", "mac-web", "MEMBER.md")
        with open(path, "rb") as f:
            text = f.read()
        self.assertEqual(text.count(b"agent: claude\n"), 1)
        with open(path, "wb") as f:
            f.write(text.replace(b"agent: claude\n", b""))
        out = self.ok("join", "game", "--local")
        self.assertIn("took back game/mac-web", out)
        self.assertEqual(self.note(out), [])

    def test_a_remote_member_gets_its_server(self):
        self.lead()
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--server", "fake-dest")
        out = self.ok("join", "game", "--server", "fake-dest")
        [note] = self.note(out)
        self.assertEqual(note, client_env.runnable(join_cmd.OTHER_AGENT_NOTE % (
            "game", "mac-web", "claude", "other", "game", "--server fake-dest", "web")))

    def test_rejoin_has_no_note(self):
        # --rejoin is the user's word that the folder is this agent's
        self.lead(where=("--local",))
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ok("join", "game", "--local")
        self.assertEqual(self.note(self.ok("join", "game", "--local", "--rejoin")), [])


class MembershipLookupTest(ChannelCase):
    """Single-scan membership() lookup, shared-channel detection, and project/role collision."""

    def test_name_collision_refuses_without_hijacking_existing_record(self):
        # --project api-test and --project api --role test both produce mac-api-test: neither
        # join nor create may overwrite the existing membership's record
        for where in (("--local",), ("--server", "fake-dest")):
            with self.subTest(where=where):
                ch = "colloc" if where[0] == "--local" else "colrem"
                self.lead(ch, where=where)
                self.ok("join", ch, *where, "--project", "api-test")
                before = self.record("%s.mac-api-test" % ch)
                for argv in (("join", ch, *where, "--project", "api", "--role", "test"),
                             ("join", ch, *where, "--rejoin", "--project", "api", "--role",
                              "test"),
                             ("create", ch, *where, "--project", "api", "--role", "test")):
                    line, fix = self.refusal(*argv)
                    self.assertIn("mac-api-test", line)
                    self.assertIn("--project api-test, no --role", line)
                    self.assertIn("--project", fix)
                    self.assertEqual(self.record("%s.mac-api-test" % ch), before)

    def test_membership_scans_records_once(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local", "--project", "web")
        self.ok("join", "game", "--local", "--project", "api", "--role", "b")
        with mock.patch.object(membership, "records", wraps=membership.records) as spy:
            got = membership.membership("game", project="api", role="b")
        self.assertEqual(got["name"], "mac-api-b")
        self.assertEqual(spy.call_count, 1)

    def test_membership_single_match_and_missing_scan_once(self):
        self.lead(where=("--local",))
        self.ok("join", "game", "--local")
        with mock.patch.object(membership, "records", wraps=membership.records) as spy:
            got = membership.membership("game")
        self.assertEqual(got["name"], "mac-web")
        self.assertEqual(spy.call_count, 1)
        with mock.patch.object(membership, "records", wraps=membership.records) as spy, \
                self.assertRaises(VCharonError):
            membership.membership("game", project="nope")
        self.assertEqual(spy.call_count, 1)

    def test_is_shared_flag(self):
        self.assertFalse(membership.is_shared({"ssh": None, "remote": "/x/game"}))
        self.assertFalse(membership.is_shared({"ssh": "devbox", "shared": False}))
        self.assertTrue(membership.is_shared({"ssh": None, "shared": True}))
        self.assertTrue(membership.is_shared({"ssh": "devbox", "shared": True}))


if __name__ == "__main__":
    unittest.main()
