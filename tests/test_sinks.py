"""The dir sink (DESIGN, "The dir sink"), through the Stager on a real file system."""

from __future__ import annotations

import io
import os
import shutil
import tempfile
import unittest
from unittest import mock

POSIX = os.name != "nt"

from vcharon import pathrules, plan, platform, proto, sink, stage
from vcharon.plan import Plan, delete, put_dir, put_file
from vcharon.proto import VCharonError

from tests.util import patch_stats, read_tree, write_tree

MTIME = 1790000000.25


class SinkCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="vcharon-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        os.mkdir(self.root)

    def sink(self, end="local", **kw):
        s = sink.DirSink(plan.Ctx(end, home=self.tmp), sink.SinkConfig(**kw))
        self.addCleanup(s.close)
        return s

    def assert_mtime(self, path):
        # to the microsecond: the Stager's float arithmetic is off by up to 256 ns here
        self.assertLess(abs(os.stat(path).st_mtime_ns - MTIME * 1e9), 1000)

    def refused_at_check(self, s, plan, code):
        with self.assertRaises(VCharonError) as cm:
            s.check(plan)
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        return cm.exception


class DirSinkTest(SinkCase):
    def test_check_stage_commit(self):
        write_tree(self.root, {"old.txt": b"o"})
        s = self.sink(path=self.root)
        p = Plan([put_dir("d"), put_file("d/x.txt", 1, MTIME), delete("old.txt")])
        self.assertEqual(s.check(p), stage.Checked(root=self.root, notes=[], deletes=1))
        s.stage(1, io.BytesIO(b"x"))
        done = s.commit()
        self.assertEqual(done, stage.Done(written=["d", "d/x.txt"], deleted=1, notes=[],
                                          deletes_done=["old.txt"]))
        self.assertEqual(s.done, done)
        self.assertEqual(read_tree(self.root), {"d/": None, "d/x.txt": b"x"})
        self.assert_mtime(os.path.join(self.root, "d", "x.txt"))

    def test_create(self):
        missing = os.path.join(self.tmp, "new", "root")
        p = Plan([put_file("x", 1, MTIME)])
        e = self.refused_at_check(self.sink(path=missing), p, "not_found")
        self.assertEqual(e.hint, "create it first")
        s = self.sink(path=missing, create=True)
        self.assertEqual(s.check(p).root, missing)
        s.stage(0, io.BytesIO(b"x"))
        s.commit()
        self.assertEqual(read_tree(missing), {"x": b"x"})

    def test_max_deletes(self):
        write_tree(self.root, {"t/1": b"", "t/2": b""})
        p = Plan([delete("t/1"), delete("t/2"), delete("t")])
        e = self.refused_at_check(self.sink(path=self.root, max_deletes=2), p,
                                  "too_many_deletes")
        self.assertIn("max_deletes (2)", e.message)
        self.assertEqual(self.sink(path=self.root, max_deletes=0).check(p).deletes, 3)
        self.assertEqual(self.sink(path=self.root).config.max_deletes, 500)

    def test_relative_path(self):
        p = Plan([put_file("x", 1, MTIME)])
        # on the remote end: under ctx.home, never the current directory
        s = self.sink(end="remote", path="root")
        self.assertEqual(s.check(p).root, self.root)
        s.stage(0, io.BytesIO(b"x"))
        s.commit()
        self.assertEqual(read_tree(self.root), {"x": b"x"})
        e = self.refused_at_check(self.sink(end="local", path="root"), p, "bad_options")
        self.assertEqual(e.message, "to.path: must be an absolute path or start with ~")
        s = self.sink(end="local", path="~/root")
        self.assertEqual(s.check(p).root, self.root)

    def test_check_runs_once(self):
        s = self.sink(path=self.root)
        s.check(Plan([]))
        self.refused_at_check(s, Plan([]), "internal")


class SinkDoctorTest(SinkCase):
    """The dir sink's doctor: it only reads."""

    def doctor(self, **kw):
        s = self.sink(**kw)
        return s.doctor()

    def assert_untouched(self):
        # no root or parent made, and no stage dir anywhere
        self.assertEqual(read_tree(self.tmp), {"root/": None})

    def test_dir_writable(self):
        what = ("a directory you can write" if POSIX
                else "a directory (write access isn't checked on Windows)")
        self.assertEqual(self.doctor(path=self.root),
                         [("ok", "to.path %s: %s" % (self.root, what), None)])
        self.assert_untouched()

    def test_dir_on_windows(self):
        # os.access ignores ACLs there, and a real write would break "only reads": the row
        # says write access isn't checked, even for a root os.access refuses
        with mock.patch.object(sink, "WINDOWS", True), \
                mock.patch.object(pathrules, "win_long_path", lambda p: p), \
                mock.patch.object(os, "access", return_value=False):
            self.assertEqual(self.doctor(path=self.root),
                             [("ok", "to.path %s: a directory (write access isn't checked on "
                               "Windows)" % self.root, None)])
            missing = os.path.join(self.root, "new")
            self.assertEqual(self.doctor(path=missing, create=True),
                             [("ok", "to.path %s doesn't exist yet; the first run creates it"
                               % missing, None)])
        self.assert_untouched()

    def test_windows_root_check_uses_long_path(self):
        long_root = "C:\\" + "\\".join("d%02d-%s" % (i, "x" * 60) for i in range(5))
        seen = []

        def fake_isdir(p):
            seen.append(p)
            return True

        with mock.patch.object(sink, "WINDOWS", True), \
                mock.patch.object(os.path, "isdir", side_effect=fake_isdir):
            got = sink.root_check(long_root, "ok text", "missing text")
        self.assertEqual(got, ("ok", "ok text", None))
        self.assertEqual(seen, [pathrules.win_long_path(long_root)])

    @unittest.skipUnless(POSIX, "needs POSIX modes")
    def test_dir_read_only(self):
        if os.geteuid() == 0:
            self.skipTest("root can write anywhere")
        os.chmod(self.root, 0o555)
        self.addCleanup(os.chmod, self.root, 0o755)
        self.assertEqual(self.doctor(path=self.root),
                         [("FAIL", "you can't write in %s" % self.root, "fix its permissions")])

    def test_dir_missing(self):
        missing = os.path.join(self.root, "a", "b")
        [(level, message, _hint)] = self.doctor(path=missing)
        self.assertEqual((level, message), ("FAIL", "the root %s doesn't exist" % missing))
        self.assertEqual(self.doctor(path=missing, create=True),
                         [("ok", "to.path %s doesn't exist yet; the first run creates it"
                           % missing, None)])
        self.assert_untouched()

    @unittest.skipUnless(POSIX, "the owner rule is POSIX only")
    def test_dir_owned_by_another_user(self):
        patch_stats(self, self.root, st_uid=os.geteuid() + 1)
        [(level, message, _hint)] = self.doctor(path=self.root)
        self.assertEqual(level, "FAIL")
        self.assertEqual(message, "the root %s is owned by another user" % self.root)
        self.assert_untouched()

    @unittest.skipUnless(POSIX, "needs POSIX modes")
    def test_missing_root_under_a_read_only_parent(self):
        # the first run couldn't create it
        if os.geteuid() == 0:
            self.skipTest("root can write anywhere")
        ro = os.path.join(self.root, "ro")
        os.mkdir(ro, 0o555)
        self.addCleanup(os.chmod, ro, 0o755)
        new = os.path.join(ro, "new")
        fix = "fix its permissions, or create %s yourself" % new
        self.assertEqual(self.doctor(path=new, create=True),
                         [("FAIL", "can't create %s: you can't write in %s" % (new, ro), fix)])
        deeper = os.path.join(new, "deeper")
        self.assertEqual(self.doctor(path=deeper, create=True),
                         [("FAIL", "can't create %s: you can't write in %s" % (deeper, ro),
                           "fix its permissions, or create %s yourself" % deeper)])
        # the root is prose in the fix: printed with the home as ~
        with mock.patch.object(platform, "home", return_value=self.root):
            [(_level, _message, hint)] = self.doctor(path=new, create=True)
        self.assertEqual(proto.shown_hint(hint), "fix its permissions, or create %s yourself"
                         % os.path.join("~", "ro", "new"))

if __name__ == "__main__":
    unittest.main()
