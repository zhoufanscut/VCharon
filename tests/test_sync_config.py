"""SourceConfig, SinkConfig, Ctx, DirSink pre-check invariants and doctor check JSON
(DESIGN, "Source and sink interface")."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from vcharon import plan, platform, sink, source
from vcharon.proto import VCharonError


class SyncConfigCase(unittest.TestCase):
    def refused(self, code, fn, *args, **kw):
        with self.assertRaises(VCharonError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        return cm.exception


class SourceConfigTest(SyncConfigCase):
    def test_defaults_and_round_trip(self):
        cfg = source.SourceConfig(path="~/src")
        self.assertEqual((cfg.path, cfg.keep_name, cfg.prune, cfg.mailbox_me,
                          cfg.max_bytes, cfg.max_files),
                         ("~/src", False, False, None, None, None))
        cfg.validate()
        wire = cfg.to_json()
        self.assertEqual(source.SourceConfig.from_json(wire), cfg)
        # minimal dict with only path gets defaults
        self.assertEqual(source.SourceConfig.from_json({"path": "~/src"}), cfg)

    def test_full_round_trip(self):
        cfg = source.SourceConfig(path="~/mb", keep_name=False, prune=True, mailbox_me="mac",
                                  max_bytes=1000, max_files=50)
        cfg.validate()
        self.assertEqual(source.SourceConfig.from_json(cfg.to_json()), cfg)

    def test_validate_refusals(self):
        cases = [
            (source.SourceConfig(path=""), "from.path: can't be empty", "fix from.path"),
            (source.SourceConfig(path=None), "from.path: can't be empty", "fix from.path"),
            (source.SourceConfig(path="p", keep_name=1), "from.keep_name: must be yes or no",
             "fix from.keep_name"),
            (source.SourceConfig(path="p", prune="yes"), "from.prune: must be yes or no",
             "fix from.prune"),
            (source.SourceConfig(path="p", mailbox_me=1), "from.mailbox_me: must be a string",
             "fix mailbox.me"),
            (source.SourceConfig(path="p", mailbox_me="Windows"),
             "from.mailbox_me: a writer's name has only lowercase letters", "fix mailbox.me"),
            (source.SourceConfig(path="p", mailbox_me="nul"),
             "from.mailbox_me: nul is a reserved name on Windows", "fix mailbox.me"),
            (source.SourceConfig(path="p", mailbox_me="mac", keep_name=True),
             "from.mailbox_me can't go with keep_name", "leave out keep_name"),
            (source.SourceConfig(path="p", max_bytes=100),
             "from.max_bytes and from.max_files must be set together",
             "set both limits, or neither"),
            (source.SourceConfig(path="p", max_files=10),
             "from.max_bytes and from.max_files must be set together",
             "set both limits, or neither"),
            (source.SourceConfig(path="p", max_bytes=-1, max_files=10),
             "from.max_bytes: must be a whole number, 0 or more", "fix from.max_bytes"),
            (source.SourceConfig(path="p", max_bytes=10, max_files=-1),
             "from.max_files: must be a whole number, 0 or more", "fix from.max_files"),
            (source.SourceConfig(path="p", max_bytes=True, max_files=10),
             "from.max_bytes: must be a whole number, 0 or more", "fix from.max_bytes"),
            (source.SourceConfig(path="p", max_bytes=10, max_files=False),
             "from.max_files: must be a whole number, 0 or more", "fix from.max_files"),
        ]
        for cfg, prefix, hint in cases:
            with self.subTest(cfg=cfg):
                e = self.refused("bad_options", cfg.validate)
                self.assertTrue(e.message.startswith(prefix), e.message)
                self.assertEqual(e.hint, hint)
                self.assertEqual(e.exit_code, 3)

    def test_from_json_wire_refusals(self):
        # malformed shapes and wrong JSON types are protocol errors
        bad_proto = [
            None, [], "x", {}, {"keep_name": True},
            {"path": "p", "extra": 1}, {"path": "p", "symlinks": "error"},
            {"path": "p", "allow_empty": True},
            {"path": 1}, {"path": None}, {"path": "p", "keep_name": "yes"},
            {"path": "p", "prune": 1}, {"path": "p", "mailbox_me": 1},
            {"path": "p", "max_bytes": "10", "max_files": 10},
            {"path": "p", "max_bytes": True, "max_files": 10},
            {"path": "p", "max_bytes": 10, "max_files": False},
        ]
        for obj in bad_proto:
            with self.subTest(obj=obj):
                e = self.refused("protocol", source.SourceConfig.from_json, obj)
                self.assertIn("a malformed source config", e.message)
        # valid JSON shape with invalid semantic values fails as bad_options
        for obj in ({"path": ""}, {"path": "p", "mailbox_me": "Windows"},
                    {"path": "p", "max_bytes": 10}, {"path": "p", "max_bytes": -1,
                                                     "max_files": 5}):
            with self.subTest(obj=obj):
                self.refused("bad_options", source.SourceConfig.from_json, obj)

    def test_path_source_rejects_bad_end(self):
        self.refused("internal", source.PathSource, plan.Ctx("moon"), source.SourceConfig("p"))


class SinkConfigTest(SyncConfigCase):
    def test_defaults_and_round_trip(self):
        cfg = sink.SinkConfig(path="~/dst")
        self.assertEqual((cfg.path, cfg.create, cfg.max_deletes), ("~/dst", False, 500))
        cfg.validate()
        self.assertEqual(sink.SinkConfig.from_json(cfg.to_json()), cfg)
        self.assertEqual(sink.SinkConfig.from_json({"path": "~/dst"}), cfg)

    def test_validate_refusals(self):
        cases = [
            (sink.SinkConfig(path=""), "to.path: can't be empty", "fix to.path"),
            (sink.SinkConfig(path=None), "to.path: can't be empty", "fix to.path"),
            (sink.SinkConfig(path="p", create="yes"), "to.create: must be yes or no",
             "fix to.create"),
            (sink.SinkConfig(path="p", max_deletes=-1),
             "to.max_deletes: must be a whole number, 0 or more", "fix to.max_deletes"),
            (sink.SinkConfig(path="p", max_deletes=True),
             "to.max_deletes: must be a whole number, 0 or more", "fix to.max_deletes"),
        ]
        for cfg, msg, hint in cases:
            with self.subTest(cfg=cfg):
                e = self.refused("bad_options", cfg.validate)
                self.assertEqual(e.message, msg)
                self.assertEqual(e.hint, hint)
                self.assertEqual(e.exit_code, 3)

    def test_from_json_wire_refusals(self):
        bad_proto = [
            None, [], "x", {}, {"create": True},
            {"path": "p", "extra": 1}, {"path": 1}, {"path": None},
            {"path": "p", "create": "yes"}, {"path": "p", "max_deletes": "500"},
            {"path": "p", "max_deletes": True}, {"path": "p", "max_deletes": None},
        ]
        for obj in bad_proto:
            with self.subTest(obj=obj):
                e = self.refused("protocol", sink.SinkConfig.from_json, obj)
                self.assertIn("a malformed sink config", e.message)
        for obj in ({"path": ""}, {"path": "p", "max_deletes": -1}):
            with self.subTest(obj=obj):
                self.refused("bad_options", sink.SinkConfig.from_json, obj)

    def test_dir_sink_before_check_and_bad_end(self):
        self.refused("internal", sink.DirSink, plan.Ctx("moon"), sink.SinkConfig("/x"))
        s = sink.DirSink(plan.Ctx("local"), sink.SinkConfig("/x"))
        self.assertEqual(s.done.written, [])
        # the engine may abort a sink whose source failed to plan
        s.abort()
        s.close()
        s.close()
        self.refused("internal", s.stage, 0, None)
        self.refused("internal", s.commit)


class CtxTest(unittest.TestCase):
    def test_defaults(self):
        ctx = plan.Ctx("local")
        self.assertEqual((ctx.end, ctx.os, ctx.home), ("local", platform.os_name(),
                                                        platform.home()))
        ctx.log("nobody listens")
        ctx.tick()

    def test_log_never_raises(self):
        def failing(msg):
            raise OSError(5, "Input/output error")

        seen = []
        plan.Ctx("remote", log=failing).log("x")
        plan.Ctx("remote", log=seen.append).log("y")
        self.assertEqual(seen, ["y"])

    def test_tick_raises(self):
        def lost():
            raise VCharonError("lost", "the controller closed the connection")

        with self.assertRaises(VCharonError):
            plan.Ctx("remote", tick=lost).tick()

    def test_resolve(self):
        cwd = os.getcwd()
        for end in ("local", "remote"):
            ctx = plan.Ctx(end, home="/home/me", osn="linux")
            with self.subTest(end=end):
                self.assertEqual(ctx.resolve("~", "to.path"), "/home/me")
                self.assertEqual(ctx.resolve("~/x/y", "to.path"), "/home/me/x/y")
                self.assertEqual(ctx.resolve("~//x", "to.path"), "/home/me/x")
                # the trailing separator stays
                self.assertEqual(ctx.resolve("~/", "to.path"), "/home/me/")
                self.assertEqual(ctx.resolve("/srv/x", "to.path"), "/srv/x")
        remote = plan.Ctx("remote", home="/home/me", osn="linux")
        # relative to the home, never the current directory
        self.assertEqual(remote.resolve("inbox/a", "to.path"), "/home/me/inbox/a")
        # "~x" is another user's home only when this end is this machine's (on a Linux client a
        # user named x could exist); on any other host the text stays a name under the home
        if platform.os_name() == "linux":
            want = (os.path.expanduser("~x") if os.path.isabs(os.path.expanduser("~x"))
                    else "/home/me/~x")
        else:
            want = "/home/me/~x"
        self.assertEqual(remote.resolve("~x", "to.path"), want)
        self.assertNotIn(cwd, remote.resolve("a", "to.path"))
        local = plan.Ctx("local", home="/home/me", osn="linux")
        with self.assertRaises(VCharonError) as cm:
            local.resolve("inbox", "to.path")
        self.assertEqual(cm.exception.code, "bad_options")
        self.assertEqual(cm.exception.message, "to.path: must be an absolute path or start "
                                               "with ~")
        self.assertEqual(cm.exception.exit_code, 3)

    def test_resolve_other_users_home(self):
        user = platform.user()
        other = os.path.expanduser("~" + user)
        if not user or not os.path.isabs(other):
            self.skipTest("no home for ~%s here" % user)
        ctx = plan.Ctx("local", home="/elsewhere", osn=platform.os_name())
        self.assertEqual(ctx.resolve("~%s/x" % user, "from.path"), os.path.join(other, "x"))

    def test_resolve_backslash(self):
        # ~\x is ~ and then x on a Windows end, whichever way the home reads, and the end's own
        # separator joins; on any other end \ is part of a name, so the text stays one name
        # under that end's home. Every OS runs this (DESIGN, "Tests").
        windows = plan.Ctx("remote", home="C:\\Users\\me", osn="windows")
        self.assertEqual(windows.resolve("~\\x", "to.path"), "C:\\Users\\me\\x")
        linux = plan.Ctx("remote", home="/home/me", osn="linux")
        self.assertEqual(linux.resolve("~\\x", "to.path"), "/home/me/~\\x")

    def test_resolve_by_the_end_s_rules(self):
        # The end's join, isabs and ~user on any host (DESIGN, "Source and sink interface",
        # "Tests"); each of these fails if resolve used this host's instead.
        win = plan.Ctx("remote", home="C:\\Users\\me", osn="windows")
        self.assertEqual(win.resolve("~/x/y", "to.path"), "C:\\Users\\me\\x\\y")
        self.assertEqual(win.resolve("~/", "to.path"), "C:\\Users\\me\\")
        self.assertEqual(win.resolve("inbox/a", "to.path"), "C:\\Users\\me\\inbox\\a")
        self.assertEqual(win.resolve("C:x", "to.path"), "C:\\Users\\me\\x")
        if os.name == "nt":
            with mock.patch.dict(os.environ, {"USERPROFILE": "C:\\Users\\me", "USERNAME": "me"}):
                self.assertEqual(win.resolve("~root", "to.path"), "C:\\Users\\root")
        else:
            self.assertEqual(win.resolve("~root", "to.path"), "C:\\Users\\me\\~root")
        local = plan.Ctx("local", home="C:\\Users\\me", osn="windows")
        self.assertEqual(local.resolve("C:\\data\\x", "to.path"), "C:\\data\\x")
        for bad in ("inbox", "/srv/x", "\\x", "C:x", "~/D:x"):
            with self.subTest(bad=bad), self.assertRaises(VCharonError):
                local.resolve(bad, "to.path")
        linux = plan.Ctx("local", home="/home/me", osn="linux")
        self.assertEqual(linux.resolve("/srv/x", "to.path"), "/srv/x")
        self.assertEqual(linux.resolve("~/a\\b", "to.path"), "/home/me/a\\b")


class DoctorChecksJsonTest(SyncConfigCase):
    def test_json_round_trip(self):
        checks = [("ok", "a", None), ("warn", "b", "fix b"), ("FAIL", "c", "fix c")]
        obj = plan.checks_to_json(checks)
        self.assertEqual(obj, {"checks": [["ok", "a", None], ["warn", "b", "fix b"],
                                          ["FAIL", "c", "fix c"]]})
        self.assertEqual(plan.checks_from_json(obj, "source.doctor"), checks)
        self.assertEqual(plan.checks_from_json({"checks": []}, "sink.doctor"), [])

    def test_json_refused(self):
        for obj in ({"checks": [["OK", "a", None]]}, {"checks": [["ok", "a"]]},
                    {"checks": [["ok", 1, None]]}, {"checks": [["ok", "a", 2]]},
                    {"checks": [], "more": 1}, {"checks": "x"}, {}, [], None,
                    {"checks": [("ok", "a", None)]}):
            with self.subTest(obj=obj):
                e = self.refused("protocol", plan.checks_from_json, obj, "sink.doctor")
                self.assertIn("a malformed sink.doctor result:", e.message)


if __name__ == "__main__":
    unittest.main()
