"""vcharon list and the helper's channel.* calls."""

from __future__ import annotations

import errno
import os
import unittest
from unittest import mock

from vcharon import channels, client_env, entries, membership
from vcharon.proto import VCharonError

from tests.util import (
    CAN_SYMLINK,
    NO_READ_ONLY,
    SPELLED,
    TEST_MACHINE_ID,
    ChannelCase,
    read_only,
    read_tree,
    write_tree,
)


class ServerCallsTest(ChannelCase):
    """The channel root's functions, in-process and through the helper: names checked again,
    only directly below the root, never through a symlink."""

    def test_names_refused_on_every_call(self):
        os.makedirs(os.path.join(self.root, "game"))
        for channel, name in (("..", "a"), ("", "a"), (".", "a"), ("game", ".."),
                              ("game", ""), ("a/b", "c"), ("game", "a/b"), ("Game", "a"),
                              ("game", "A"), ("x" * 25, "a"), ("con", "a"), ("game", "nul")):
            for fn in ("claim", "release", "remove"):
                with self.subTest(channel=channel, name=name, fn=fn):
                    args = (self.root, channel, name) + ((False,) if fn == "claim" else ())
                    with self.assertRaises(VCharonError) as cm:
                        getattr(channels, fn)(*args)
                    self.assertEqual(cm.exception.code, "channel")
        self.assertEqual(os.listdir(os.path.join(self.root, "game")), [])

    def test_over_the_wire(self):
        s = self.session()
        s.open()
        self.assertEqual(s.call("channel.list", {}), {"channels": [], "others": [],
                                                      "missing": True})
        got = s.call("channel.claim", {"channel": "game", "name": "a", "create": True})
        # no host name in the reply: its values go into the channel's files
        # a new channel has no CHANNEL.md yet: no format
        none = {"max_mb": None, "max_files": None, "max_entry_kb": None}
        self.assertEqual(got, {"existed": False, "machine": TEST_MACHINE_ID,
                               "root": self.root, "claimer": None, "format": None,
                               "limits": none})
        # an existing folder: its MEMBER.md's claimer:, read at the server
        entries.post(os.path.join(self.root, "game", "a", "MEMBER.md"),
                     os.path.join(self.root, "game", "a"), "a", "member", ["@a"],
                     header=[("leader", "a"), ("claimer", "0123456789abcdef")], number=1)
        got = s.call("channel.claim", {"channel": "game", "name": "a", "create": False})
        self.assertEqual((got["existed"], got["claimer"]), (True, "0123456789abcdef"))
        with self.assertRaises(VCharonError) as cm:
            s.call("channel.claim", {"channel": "..", "name": "a", "create": False})
        self.assertEqual(cm.exception.code, "channel")
        with self.assertRaises(VCharonError) as cm:
            s.call("channel.claim", {"channel": "game", "name": "a"})
        self.assertEqual(cm.exception.code, "protocol")

    def test_member_fields_come_from_the_members_own_first_entry(self):
        # another member's #1 first in the file (copied in by hand): the claim and the list
        # read a#1, as set_header and the rejoin do
        text = ("# MEMBER\n\n## t \u2014 b#1 \u2014 member\nto: @b\nbox: bbb\n"
                "claimer: %s\n\n## t \u2014 a#1 \u2014 member\nto: @a\nbox: aaa\n"
                "claimer: %s\n" % ("b" * 16, "a" * 16))
        write_tree(self.root, {"game/a/MEMBER.md": text.encode("utf-8")})
        got = channels.claim(self.root, "game", "a", False)
        self.assertEqual((got["existed"], got["claimer"]), (True, "a" * 16))
        [ch] = channels.list_channels(self.root)["channels"]
        self.assertEqual(ch["fields"]["a"]["box"], "aaa")
        # no a#1 at all: nothing
        write_tree(self.root, {"game/c/MEMBER.md": text.replace("a#1", "a#2").encode("utf-8")})
        self.assertIsNone(channels.claim(self.root, "game", "c", False)["claimer"])
        [ch] = channels.list_channels(self.root)["channels"]
        self.assertEqual(ch["fields"]["c"], {"box": None, "os": None, "agent": None,
                                             "project": None, "vcharon": None})

    def test_member_fields_skip_lines_they_dont_know(self):
        # a newer vcharon's MEMBER.md may hold more header lines: each field is still read, the
        # rest left alone; the version only in a version's shape
        text = ("# MEMBER\n\n## t — a#1 — member\nto: @a\nbox: aaa\nnewer: 1\n"
                "a line without a colon\nvcharon: %s\nclaimer: %s\n" % ("%s", "a" * 16))
        for version, want in (("0.1.0", "0.1.0"), ("0.2.0rc1", "0.2.0rc1"),
                              ("1.0.0+local.2", "1.0.0+local.2"), ("0.2 beta", None),
                              ("v0.1.0", None), ("", None)):
            with self.subTest(version=version):
                found = channels.member_fields((text % version).encode("utf-8"), "a")
                self.assertEqual(found, {"box": "aaa", "os": None, "agent": None,
                                         "project": None, "claimer": "a" * 16,
                                         "vcharon": want})
        # vcharon list shows its four fields, never the version; the listing carries it for
        # vcharon lead offer (charter.lacks_lead)
        write_tree(self.root, {"game/a/MEMBER.md": (text % "0.1.0").encode("utf-8")})
        [ch] = channels.list_channels(self.root)["channels"]
        self.assertEqual(ch["fields"]["a"], {"box": "aaa", "os": None, "agent": None,
                                             "project": None, "vcharon": "0.1.0"})
        self.assertEqual(channels.claim(self.root, "game", "a", False)["claimer"], "a" * 16)

    @unittest.skipUnless(CAN_SYMLINK, "no symlinks here")
    def test_symlinks_refused(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        write_tree(elsewhere, {"lead/CHANNEL.md": b"c"})
        os.makedirs(self.root)
        os.symlink(elsewhere, os.path.join(self.root, "game"))
        for fn, args in (("claim", (False,)), ("claim", (True,)), ("release", ()),
                         ("remove", ())):
            with self.subTest(fn=fn, args=args):
                with self.assertRaises(VCharonError) as cm:
                    getattr(channels, fn)(self.root, "game", "lead", *args)
                self.assertEqual(cm.exception.code, "channel", cm.exception.message)
        # a symlinked member folder
        os.remove(os.path.join(self.root, "game"))
        os.makedirs(os.path.join(self.root, "docs"))
        os.symlink(os.path.join(elsewhere, "lead"), os.path.join(self.root, "docs", "lead"))
        for fn in ("claim", "release", "remove"):
            with self.subTest(fn=fn):
                with self.assertRaises(VCharonError) as cm:
                    getattr(channels, fn)(self.root, "docs", "lead",
                                          *((False,) if fn == "claim" else ()))
                self.assertEqual(cm.exception.code, "channel", cm.exception.message)
        self.assertEqual(read_tree(elsewhere), {"lead/": None, "lead/CHANNEL.md": b"c"})
        listing = channels.list_channels(self.root)
        self.assertEqual([c["name"] for c in listing["channels"]], ["docs"])
        self.assertEqual(listing["channels"][0]["members"], [])

    def test_release_only_what_a_failed_join_made(self):
        write_tree(self.root, {"game/lead/CHANNEL.md": b"c", "game/a/MEMBER.md": b"m",
                               "game/b/MEMBER.md": b"m", "game/b/RESULTS.md": b"r"})
        self.assertEqual(channels.release(self.root, "game", "a"), {"removed": True})
        self.assertEqual(channels.release(self.root, "game", "b"), {"removed": False})
        self.assertEqual(channels.release(self.root, "game", "zz"), {"removed": False})
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "game"))), ["b", "lead"])
        # the last member's release removes the channel too
        write_tree(self.root, {"solo/lead/MEMBER.md": b"m", "solo/lead/CHANNEL.md": b"c"})
        self.assertEqual(channels.release(self.root, "solo", "lead"), {"removed": True})
        self.assertEqual(os.listdir(self.root), ["game"])

    def test_list(self):
        write_tree(self.root, {"game/lead/CHANNEL.md": b"c", "game/a/MEMBER.md": b"m",
                               "game/notes.md": b"n", "two/x/CHANNEL.md": b"c",
                               "two/y/CHANNEL.md": b"c", "empty/": None, "file": b"f",
                               "Bad/": None, ".vcharon-closed-old-1/": None})
        self.lead("docs", where=("--local",))
        out = self.ok("list", "--server", "fake-dest")
        lines = out.splitlines()
        self.assertEqual(lines[0], "vcharon: list  (fake-dest)")
        game = next(l for l in lines if l.startswith("  game  "))
        self.assertIn("  leader lead  members a, lead  newest ", game)
        self.assertIn("    note: notes.md at its top isn't a member's folder", lines)
        self.assertTrue(any(l.startswith("  two  leader ?") for l in lines), out)
        self.assertIn("    note: two has 2 leaders at term 1 (x/, y/ hold its charter): ask the "
                      "user", lines)
        self.assertTrue(any(l.startswith("  empty  leader ?  members none  newest -")
                            for l in lines), out)
        self.assertIn("  note: .vcharon-closed-old-1: a closed channel that wasn't deleted", lines)
        self.assertIn("  note: Bad: not a channel's folder", lines)
        self.assertIn("  note: file: not a channel's folder", lines)
        self.assertTrue(any(l.startswith("  docs  leader laptop-ui") for l in lines), out)
        self.assertEqual(self.ok("list", "--local"), out.replace("(fake-dest)",
                                                                 "(this machine)"))

    def test_list_selected_channels_and_root_flags(self):
        import json
        self.lead("game", where=("--local",))
        self.lead("docs", where=("--local",), box="win", project="d")
        out = self.ok("list", "--local", "docs", "docs")
        self.assertIn("  docs  ", out)
        self.assertNotIn("  game  ", out)
        # duplicate names appear once
        self.assertEqual(sum(1 for l in out.splitlines() if l.startswith("  docs  ")), 1)
        doc = json.loads(self.ok("list", "--local", "docs", "--home", "--json"))
        self.assertEqual(doc["root"], "home")
        self.assertEqual([c["name"] for c in doc["channels"]], ["docs"])
        self.assertIsNone(doc["shared"])
        # unknown named channel fails with not_found
        with mock.patch.object(client_env, "self_command", lambda *a, **kw: SPELLED):
            self.assertEqual(self.refusal("list", "--local", "docs", "nope"),
                             ("ERROR not_found: there is no channel nope",
                              "check the name: %s list --local" % SPELLED))
        # --home and --shared are mutually exclusive
        self.assertEqual(self.refusal("list", "--local", "--home", "--shared", code=3),
                         ("ERROR config: argument --shared: not allowed with argument --home",
                          client_env.runnable("vcharon list --help")))


class ListFixTest(ChannelCase):
    """The server's fix lines that point at list's output name list's command for that root,
    as the client knows it: --server ALIAS, or --local."""

    def setUp(self):
        ChannelCase.setUp(self)
        patcher = mock.patch.object(client_env, "self_command", lambda *a, **kw: SPELLED)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fix(self, *argv):
        got, out, err = self.channel(*argv)
        self.assertEqual(got, 1, out + err)
        return [l[len("  fix: "):] for l in err.splitlines() if l.startswith("  fix: ")]

    def test_a_failed_delete_at_close(self):
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        with mock.patch.object(channels.fsops, "remove_tree",
                               side_effect=OSError(13, "Permission denied")):
            fixes = self.fix("close", "docs", "--project", "d")
        self.assertEqual(fixes, ["delete it by hand; until then it shows in: %s list --local"
                                 % SPELLED])

    @unittest.skipIf(NO_READ_ONLY, "a read-only folder: POSIX, not as root")
    def test_a_failed_delete_at_close_over_ssh(self):
        self.lead()
        read_only(self, os.path.join(self.root, "game", "laptop-ui"))
        self.use_box("laptop")
        fixes = self.fix("close", "game", "--project", "ui")
        self.assertEqual(fixes, ["delete it by hand; until then it shows in: %s list --server "
                                 "fake-dest" % SPELLED])

    def test_a_folder_gone_during_the_close(self):
        self.lead("docs", where=("--local",), box="linux", project="d")
        self.use_box("linux")
        with mock.patch.object(channels, "_check_leader",
                               side_effect=FileNotFoundError(errno.ENOENT, "gone")):
            fixes = self.fix("close", "docs", "--project", "d")
        self.assertEqual(fixes, ["check it: %s list --local ; then run the close again"
                                 % SPELLED])

    def test_each_server_call_names_the_root(self):
        # the helper's errors, as Session.call raises them, and this machine's own
        texts = {channels.NO_CHANNEL_FIX: "check the name: vcharon list %s",
                 channels.DELETE_LEFT_FIX: "delete it by hand; until then it shows in: "
                                           "vcharon list %s",
                 channels.VANISHED_FIX: "check it: vcharon list %s ; then run the close again",
                 "ask the user": "ask the user"}
        for sent, want in texts.items():
            def call(fn, args, sent=sent):
                raise VCharonError("not_found", "x", sent)

            session = mock.Mock(call=call)
            remote = membership.RemoteServer(session, "devbox", {"machine": "m"}, None)
            for server in (remote, remote.shared_root()):
                with self.subTest(sent=sent, shared=server.shared), \
                        self.assertRaises(VCharonError) as cm:
                    server.prune("game", "linux-web", 14, 450)
                self.assertEqual(cm.exception.hint, want.replace("%s", "--server devbox"))
            with self.subTest(sent=sent, local=True), self.assertRaises(VCharonError) as cm, \
                    mock.patch.object(channels, "prune", lambda *a: call(None, None)):
                membership.LocalServer(None).prune("game", "linux-web", 14, 450)
            self.assertEqual(cm.exception.hint, want.replace("%s", "--local"))

    def test_no_channel_at_this_machine(self):
        with self.assertRaises(VCharonError) as cm:
            membership.LocalServer(None).claim("nope", "mac-web", False)
        self.assertEqual((cm.exception.code, cm.exception.hint),
                         ("not_found", "check the name: vcharon list --local"))

    def test_the_unknown_channel_of_prune(self):
        self.lead()
        self.assertEqual(self.refusal("prune", "--server", "fake-dest", "nope"),
                         ("ERROR not_found: there is no channel nope",
                          "check the name: %s list --server fake-dest" % SPELLED))


if __name__ == "__main__":
    unittest.main()
