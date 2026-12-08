"""File kinds, OS errors, the directory rule, directory handles and tree walks."""

from __future__ import annotations

import contextlib
import errno
import os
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

from vcharon import client_env, fsops, pathrules, platform, proto
from vcharon import proc as proc_mod
from vcharon.proto import VCharonError

from tests.util import fd_count, patch_stats, read_tree, unblock_fifo, write_tree

POSIX = os.name != "nt"

if POSIX:
    import fcntl


def fake_st(mode=stat.S_IFDIR | 0o755, uid=None, gid=1000, dev=1, attrs=0, tag=0):
    if uid is None:
        uid = os.geteuid() if POSIX else 0
    return types.SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid, st_dev=dev,
                                 st_file_attributes=attrs, st_reparse_tag=tag)


def os_error(no, winerror=None):
    e = OSError(no, os.strerror(no))
    if winerror is not None:
        e.winerror = winerror
    return e


class KindTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(fsops.kind(fake_st(stat.S_IFLNK | 0o777)), fsops.LINK)
        self.assertEqual(fsops.kind(fake_st(stat.S_IFDIR | 0o755)), fsops.DIR)
        self.assertEqual(fsops.kind(fake_st(stat.S_IFREG | 0o644)), fsops.FILE)
        self.assertEqual(fsops.kind(fake_st(stat.S_IFIFO | 0o644)), fsops.OTHER)
        self.assertEqual(fsops.kind(fake_st(stat.S_IFSOCK | 0o644)), fsops.OTHER)
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY
        # a junction (IO_REPARSE_TAG_MOUNT_POINT) and a directory symlink: name surrogates
        for tag in (0xA0000003, 0xA000000C):
            self.assertEqual(fsops.kind(fake_st(stat.S_IFDIR, attrs=reparse, tag=tag)),
                             fsops.LINK)
        # a OneDrive cloud placeholder (IO_REPARSE_TAG_CLOUD_6) is a real directory
        cloud = fake_st(stat.S_IFDIR, attrs=reparse, tag=0x9000001A)
        self.assertEqual(fsops.kind(cloud), fsops.DIR)
        self.assertEqual(fsops.kind(fake_st(stat.S_IFLNK, attrs=reparse, tag=0x9000001A)),
                         fsops.LINK)
        # a POSIX stat result has no st_file_attributes
        self.assertEqual(fsops.kind(types.SimpleNamespace(st_mode=stat.S_IFDIR)), fsops.DIR)


class ErrorTest(unittest.TestCase):
    def test_table(self):
        edquot = getattr(errno, "EDQUOT", errno.ENOSPC)
        cases = [
            (os_error(errno.EACCES, 32), "in_use", "p: another program has it open"),
            (os_error(errno.EACCES, 33), "in_use", "p: another program has it open"),
            (os_error(errno.EACCES, 5), "permission", "p: access denied"),
            (os_error(errno.ENOENT), "not_found", "p: no such file or directory"),
            (os_error(errno.EACCES), "permission", "p: " + os.strerror(errno.EACCES)),
            (os_error(errno.EPERM), "permission", "p: " + os.strerror(errno.EPERM)),
            (os_error(errno.EROFS), "permission", "p: " + os.strerror(errno.EROFS)),
            (os_error(errno.ENOSPC), "no_space", "p: the disk is full"),
            (os_error(edquot), "no_space", "p: the disk is full"),
            (os_error(errno.ENOTDIR), "kind_change", "p: " + os.strerror(errno.ENOTDIR)),
            (os_error(errno.EISDIR), "kind_change", "p: " + os.strerror(errno.EISDIR)),
            (os_error(errno.ELOOP), "unsafe_path", "p: a symlink is in the way"),
            (os_error(errno.ENAMETOOLONG), "unsafe_path",
             "p: the name is too long for this file system"),
            (os_error(errno.EXDEV), "unsafe_dir", "p is on another file system"),
            (os_error(errno.EIO), "io", "p: " + os.strerror(errno.EIO)),
            (os_error(errno.EMFILE), "io", "p: " + os.strerror(errno.EMFILE)),
        ]
        for e, code, message in cases:
            with self.subTest(e=e, winerror=getattr(e, "winerror", None)):
                got = fsops.error(e, "p")
                self.assertIsInstance(got, VCharonError)
                self.assertEqual((got.code, got.message), (code, message))
                self.assertTrue(got.hint)
        self.assertEqual(fsops.error(os_error(errno.EACCES, 5), "p").hint,
                         "another program may have it open")
        # its own text, which a mailbox job doesn't swap (a root path can be too long too)
        self.assertEqual(fsops.error(OSError(errno.ENAMETOOLONG, "x"), "p").hint,
                         fsops.TOO_LONG_HINT)
        self.assertEqual(fsops.error(os_error(errno.EACCES), "/r").hint,
                         "check the owner and permissions of /r")
        self.assertEqual(fsops.error(os_error(errno.EIO), "p").exit_code, 1)

    def test_a_sandbox_is_named_for_erofs_and_eperm(self):
        # an agent CLI's sandbox refuses with these on a folder that is fine (Codex on Linux:
        # EROFS; macOS's sandbox: EPERM), so the fix names the sandbox first
        for no in (errno.EROFS, errno.EPERM):
            with self.subTest(errno=errno.errorcode[no]):
                got = fsops.error(os_error(no), "/r")
                self.assertEqual(got.code, "permission")
                self.assertEqual(got.hint, (
                    "if your CLI's sandbox blocked it, ask your user to allow vcharon's "
                    "folders (vcharon doctor); else check the owner and permissions of /r"))
                # spelled the way this install runs, when printed; the path is left alone
                printed = client_env.runnable(got.hint, "/x/py -P -m vcharon")
                self.assertIn("folders (/x/py -P -m vcharon doctor); else", printed)
                self.assertTrue(printed.endswith("permissions of /r"))

    def test_a_server_names_no_sandbox(self):
        # the helper on a server sets SERVER: no agent's sandbox runs there
        with mock.patch.object(fsops, "SERVER", True):
            for no in (errno.EROFS, errno.EPERM, errno.EACCES):
                with self.subTest(errno=errno.errorcode[no]):
                    self.assertEqual(fsops.error(os_error(no), "/r").hint,
                                     "check the owner and permissions of /r")

    def test_a_path_under_the_home_is_printed_as_tilde(self):
        # prose, not a command's argument: printed with the home as ~, whole in the log
        home = os.path.join(os.sep, "home", "me")
        path = os.path.join(home, "state")
        with mock.patch.object(platform, "home", return_value=home):
            for no in (errno.EROFS, errno.EACCES):
                with self.subTest(errno=errno.errorcode[no]):
                    hint = fsops.error(os_error(no), path).hint
                    self.assertTrue(hint.endswith("permissions of %s" % path))
                    self.assertTrue(proto.shown_hint(hint).endswith(
                        "permissions of %s" % os.path.join("~", "state")))
            # a command's argument stays whole: it runs as printed
            hint = fsops.unsafe_dir("the root", "is writable by others", path).hint
            self.assertEqual(proto.shown_hint(hint), fsops.MODE_HINT % path)


class RetryTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(fsops.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def flaky(self, failures, error):
        calls = []

        def fn(a, b):
            calls.append((a, b))
            if len(calls) <= failures:
                raise error
            return "done"
        return fn, calls

    def test_succeeds_on_third_try(self):
        fn, calls = self.flaky(2, os_error(errno.EACCES, 32))
        self.assertEqual(fsops.retry_in_use(fn, 1, 2), "done")
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.sleep.call_args_list, [mock.call(0.2)] * 2)

    def test_gives_up_after_four_tries(self):
        fn, calls = self.flaky(10, os_error(errno.EACCES, 32))
        with self.assertRaises(OSError):
            fsops.retry_in_use(fn, 1, 2)
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.sleep.call_count, 3)

    def test_touch_opens_with_retries_on_windows(self):
        # a virus scanner may hold the file for a moment, as for moves and deletes
        tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "f")
        open(path, "wb").close()
        real = os.open
        calls = []

        def flaky(p, flags, *args, **kw):
            calls.append(p)
            if len(calls) <= 2:
                raise os_error(errno.EACCES, 32)
            return real(p, flags, *args, **kw)

        with mock.patch.object(fsops, "WINDOWS", True), mock.patch.object(os, "open", flaky):
            fd = fsops._open_to_touch(path, ("f",))
        os.close(fd)
        self.assertEqual(calls, [path] * 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_other_errors_at_once(self):
        for error in (os_error(errno.EACCES, 5), os_error(errno.EACCES)):
            fn, calls = self.flaky(10, error)
            with self.assertRaises(OSError):
                fsops.retry_in_use(fn, 1, 2)
            self.assertEqual(len(calls), 1)
        self.sleep.assert_not_called()


@unittest.skipUnless(POSIX, "the owner and mode rule is POSIX only")
class DirProblemTest(unittest.TestCase):
    def setUp(self):
        fsops._private_groups.clear()
        self.addCleanup(fsops._private_groups.clear)
        self.me = os.geteuid()

    def groups(self, name, members):
        """Patched lookups: I'm "me" with primary group 4242, and 4242 is `name`."""
        me = types.SimpleNamespace(pw_name="me", pw_gid=4242)
        group = types.SimpleNamespace(gr_name=name, gr_mem=members)
        for patcher in (mock.patch.object(fsops.pwd, "getpwuid", return_value=me),
                        mock.patch.object(fsops.grp, "getgrgid", return_value=group)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_plain(self):
        self.assertIsNone(fsops.dir_problem(fake_st(), 1))
        self.assertIsNone(fsops.dir_problem(fake_st(stat.S_IFDIR | 0o700), 1))

    def test_device(self):
        self.assertEqual(fsops.dir_problem(fake_st(dev=2), 1), "is on another file system")
        self.assertEqual(fsops.dir_problem(fake_st(dev=2), 1, owner_rule=False),
                         "is on another file system")

    def test_owner(self):
        other = fake_st(uid=self.me + 1)
        self.assertEqual(fsops.dir_problem(other, 1), "is owned by another user")
        self.assertIsNone(fsops.dir_problem(other, 1, owner_rule=False))
        if self.me:
            # root's, without the sticky bit
            self.assertEqual(fsops.dir_problem(fake_st(uid=0), 1), "is owned by another user")

    def test_other_write(self):
        st = fake_st(stat.S_IFDIR | 0o757)
        self.assertEqual(fsops.dir_problem(st, 1), "is writable by others")
        self.assertIsNone(fsops.dir_problem(st, 1, owner_rule=False))

    def test_group_write_private(self):
        self.groups("me", [])
        self.assertIsNone(fsops.dir_problem(fake_st(stat.S_IFDIR | 0o775, gid=4242), 1))
        fsops._private_groups.clear()
        self.groups("me", ["me"])
        self.assertIsNone(fsops.dir_problem(fake_st(stat.S_IFDIR | 0o775, gid=4242), 1))

    def test_group_write_shared(self):
        cases = [("me", ["me", "you"], 4242), ("staff", [], 4242), ("me", [], 4343)]
        for name, members, gid in cases:
            with self.subTest(name=name, members=members, gid=gid):
                fsops._private_groups.clear()
                self.groups(name, members)
                self.assertEqual(fsops.dir_problem(fake_st(stat.S_IFDIR | 0o775, gid=gid), 1),
                                 "is writable by its group")

    def test_group_lookup_fails(self):
        with mock.patch.object(fsops.grp, "getgrgid", side_effect=KeyError(4242)):
            self.assertFalse(fsops.private_group(4242))
        # cached per gid
        with mock.patch.object(fsops.grp, "getgrgid") as getgrgid:
            self.assertFalse(fsops.private_group(4242))
            getgrgid.assert_not_called()

    def test_sticky(self):
        for uid in (0, self.me):
            st = fake_st(stat.S_IFDIR | 0o1777, uid=uid)
            self.assertIsNone(fsops.dir_problem(st, 1))
        if self.me:
            other = fake_st(stat.S_IFDIR | 0o1777, uid=self.me + 1)
            self.assertEqual(fsops.dir_problem(other, 1), "is owned by another user")
        self.assertEqual(fsops.dir_problem(fake_st(stat.S_IFDIR | 0o1777, dev=2), 1),
                         "is on another file system")

    def test_no_device_rule(self):
        # root_dev None: a source, which may cross mount points
        self.assertIsNone(fsops.dir_problem(fake_st(dev=2), None))
        self.assertIsNone(fsops.dir_problem(fake_st(dev=2), None, owner_rule=False))
        # the owner rule still holds unless it's off too
        other = fake_st(uid=self.me + 1, dev=2)
        self.assertEqual(fsops.dir_problem(other, None), "is owned by another user")
        self.assertIsNone(fsops.dir_problem(other, None, owner_rule=False))


@unittest.skipIf(os.name == "nt", "Windows uses os.path.realpath")
class ResolveRootTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="vcharon-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        write_tree(self.tmp, {"real/sub/": None, "file": b"f"})

    def link(self, name, target):
        path = os.path.join(self.tmp, name)
        os.symlink(target, path)
        return path

    def test_same_as_realpath(self):
        self.link("abs", os.path.join(self.tmp, "real"))
        self.link("rel", "real/sub")
        self.link("chain", "abs")
        self.link("chain2", "rel")
        self.link("up", "real/sub/..")
        self.link("dangling", "nowhere/deeper")
        # "link/.." goes up from the link's target, not back to the link's folder
        cases = ["real", "abs", "abs/sub", "rel", "chain/sub", "up", "up/sub/../sub",
                 "missing", "missing/a/b", "abs/missing/c", "dangling", "dangling/x",
                 "file/x", "./real/./sub", "real/../abs", "rel/..", "chain2/..", "rel/../.."]
        for rel in cases:
            path = os.path.join(self.tmp, rel)
            with self.subTest(rel=rel):
                self.assertEqual(fsops.resolve_root(path), os.path.realpath(path))
        self.assertEqual(fsops.resolve_root("/"), "/")

    def test_relative_same_as_realpath(self):
        self.link("rel", "real/sub")
        self.enterContext(mock.patch.object(os, "getcwd", return_value=self.tmp))
        for rel in ("real", "rel/..", "./rel/../sub"):
            with self.subTest(rel=rel):
                self.assertEqual(fsops.resolve_root(rel),
                                 os.path.realpath(os.path.join(self.tmp, rel)))

    def test_root_owned_links(self):
        # macOS: /var and /tmp are root's links to /private/...
        for path in (tempfile.gettempdir(), "/tmp", "/var", "/etc"):
            with self.subTest(path=path):
                self.assertEqual(fsops.resolve_root(path), os.path.realpath(path))

    def test_foreign_link(self):
        link = self.link("drop", os.path.join(self.tmp, "real"))
        patch_stats(self, link, st_uid=os.geteuid() + 1)
        with self.assertRaises(VCharonError) as cm:
            fsops.resolve_root(os.path.join(link, "sub"))
        self.assertEqual(cm.exception.code, "unsafe_dir")
        self.assertEqual(cm.exception.hint,
                         "use the path it points to as the root, if you trust it")

    def test_root_owned_link(self):
        link = self.link("rootlink", os.path.join(self.tmp, "real"))
        patch_stats(self, link, st_uid=0)
        self.assertEqual(fsops.resolve_root(link), os.path.join(self.tmp, "real"))

    def test_loop(self):
        self.link("a", "b")
        self.link("b", "a")
        with self.assertRaises(VCharonError) as cm:
            fsops.resolve_root(os.path.join(self.tmp, "a"))
        self.assertEqual(cm.exception.code, "unsafe_path")


class WindowsResolveRootTest(unittest.TestCase):
    def test_realpath_uses_long_path_and_returns_display(self):
        cases = [
            ("C:\\" + "\\".join("d%02d-%s" % (i, "x" * 60) for i in range(5)),
             "C:\\" + "\\".join("d%02d-%s" % (i, "x" * 60) for i in range(5)),
             "\\\\?\\C:\\target\\" + "y" * 260,
             "C:\\target\\" + "y" * 260),
            ("\\\\srv\\share\\" + "x" * 260,
             "\\\\srv\\share\\" + "x" * 260,
             "\\\\?\\UNC\\srv\\share\\target\\" + "y" * 260,
             "\\\\srv\\share\\target\\" + "y" * 260),
            ("sub\\dir",
             "C:\\cwd\\sub\\dir",
             "\\\\?\\C:\\cwd\\sub\\dir",
             "C:\\cwd\\sub\\dir"),
        ]
        for given, abs_given, resolved_os, want in cases:
            seen_abs, seen_real = [], []

            def fake_abspath(p, result=abs_given, out=seen_abs):
                out.append(p)
                return result

            def fake_realpath(p, target=resolved_os, out=seen_real):
                out.append(p)
                return target

            with self.subTest(given=given[:20]), \
                    mock.patch.object(fsops, "WINDOWS", True), \
                    mock.patch.object(os.path, "abspath", side_effect=fake_abspath), \
                    mock.patch.object(os.path, "realpath", side_effect=fake_realpath):
                got = fsops.resolve_root(given)
            self.assertEqual(seen_abs, [given])
            self.assertEqual(seen_real, [pathrules.win_long_path(abs_given)])
            self.assertEqual(got, want)


class HandleCases:
    """Runs for each handle type."""

    cls = None

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="vcharon-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        self.outside = os.path.join(self.tmp, "outside")
        write_tree(self.tmp, {"root/": None, "outside/x/y.txt": b"y", "outside/z.txt": b"z"})

    def open_root(self):
        d = self.cls.open_root(self.root)
        self.addCleanup(d.close)
        return d

    @unittest.skipUnless(POSIX, "needs symlinks")
    def test_enter_symlink(self):
        os.symlink(self.outside, os.path.join(self.root, "l"))
        with self.assertRaises(VCharonError) as cm:
            self.open_root().enter("l")
        self.assertEqual(cm.exception.code, "unsafe_path")
        self.assertEqual(cm.exception.message,
                         "l is a symlink or junction; vcharon never goes through one")

    def test_enter_file(self):
        write_tree(self.root, {"d/f": b"f"})
        with self.open_root().enter("d") as d:
            self.assertEqual(d.rel, ("d",))
            with self.assertRaises(VCharonError) as cm:
                d.enter("f")
        self.assertEqual(cm.exception.code, "kind_change")
        self.assertEqual(cm.exception.message, "d/f isn't a directory")

    def test_enter_missing(self):
        with self.assertRaises(FileNotFoundError):
            self.open_root().enter("nope")

    @unittest.skipUnless(POSIX, "the owner and mode rule is POSIX only")
    def test_enter_checks_mode(self):
        write_tree(self.root, {"d/": None})
        os.chmod(os.path.join(self.root, "d"), 0o777)
        root = self.open_root()
        with self.assertRaises(VCharonError) as cm:
            root.enter("d")
        self.assertEqual(cm.exception.code, "unsafe_dir")
        self.assertEqual(cm.exception.message, "d is writable by others")
        self.assertIn("chmod go-w %s" % os.path.join(self.root, "d"), cm.exception.hint)
        root.enter("d", owner_rule=False).close()

    def test_changes(self):
        root = self.open_root()
        root.mkdir("d")
        self.assertIsNone(root.lstat("nope"))
        self.assertEqual(fsops.kind(root.lstat("d")), fsops.DIR)
        with self.assertRaises(FileExistsError):
            root.mkdir("d")
        with root.enter("d") as d:
            fd = d.create_file("f")
            os.write(fd, b"data")
            os.close(fd)
            with self.assertRaises(FileExistsError):
                d.create_file("f")
            root.move_in(d, "f", "g")
            self.assertEqual(sorted(d.listdir()), [])
        self.assertEqual(sorted(root.listdir()), ["d", "g"])
        root.rename("g", "h")
        root.unlink("h")
        root.rmdir("d")
        self.assertEqual(root.listdir(), [])

    def test_remove_tree_keeps_link_targets(self):
        write_tree(self.root, {"t/a.txt": b"a", "t/sub/b.txt": b"b", "t/sub/deeper/": None})
        if POSIX:
            os.symlink(self.outside, os.path.join(self.root, "t", "sub", "link"))
            os.symlink(os.path.join(self.outside, "z.txt"), os.path.join(self.root, "t", "fl"))
        # t, a.txt, sub, b.txt, deeper, and two links
        want = 7 if POSIX else 5
        root = self.open_root()
        ticks = []
        self.assertEqual(fsops.remove_tree(root, "t", lambda: ticks.append(1)), want)
        self.assertEqual(len(ticks), want)
        self.assertEqual(root.listdir(), [])
        self.assertEqual(read_tree(self.outside), {"x/": None, "x/y.txt": b"y", "z.txt": b"z"})

    def test_walks_close_what_they_open(self):
        write_tree(self.root, {"t/a/b/c/d.txt": b"d"})
        opened = []
        real_enter = self.cls.enter

        def enter(d, name, owner_rule=True):
            sub = real_enter(d, name, owner_rule)
            opened.append(sub)
            return sub

        with mock.patch.object(self.cls, "enter", enter):
            fsops.remove_tree(self.open_root(), "t", lambda: None)
        self.assertEqual(len(opened), 4)
        for d in opened:
            if isinstance(d, fsops.FdDir):
                self.assertIsNone(d.fd)

    # the source side

    def test_same_device_false(self):
        write_tree(self.root, {"d/": None})
        path = os.path.join(self.root, "d")
        patch_stats(self, path, st_dev=os.lstat(path).st_dev + 1)
        with self.assertRaises(VCharonError) as cm:
            self.open_root().enter("d", owner_rule=False)
        self.assertEqual(cm.exception.message, "d is on another file system")
        source = self.cls.open_root(self.root, same_device=False)
        self.addCleanup(source.close)
        self.assertIsNone(source.root_dev)
        with source.enter("d", owner_rule=False) as d:
            self.assertIsNone(d.root_dev)

    def test_scan(self):
        write_tree(self.root, {"f": b"data", "d/x": b"x"})
        if POSIX:
            os.symlink(self.outside, os.path.join(self.root, "l"))
            os.mkfifo(os.path.join(self.root, "p"))
        root = self.open_root()
        got = {name: (fsops.kind(st), st.st_size if fsops.kind(st) == fsops.FILE else None)
               for name, st in root.scan()}
        want = {"f": (fsops.FILE, 4), "d": (fsops.DIR, None)}
        if POSIX:
            want.update(l=(fsops.LINK, None), p=(fsops.OTHER, None))
        self.assertEqual(got, want)
        # listed again from the start
        self.assertEqual(sorted(n for n, st in root.scan()), sorted(want))
        with root.enter("d") as d:
            self.assertEqual([n for n, st in d.scan()], ["x"])

    def test_scan_leaves_out_what_vanished_before_its_stat(self):
        write_tree(self.root, {"a": b"a", "gone": b"g", "b": b"b"})
        real_scandir = os.scandir

        class Entry:
            def __init__(self, entry):
                self.name = entry.name
                self._entry = entry

            def stat(self, follow_symlinks=True):
                if self.name == "gone":
                    raise FileNotFoundError(errno.ENOENT, "gone", self.name)
                return self._entry.stat(follow_symlinks=follow_symlinks)

        class Entries:
            def __init__(self, it):
                self._it = it

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._it.close()

            def __iter__(self):
                return (Entry(e) for e in self._it)

        with mock.patch.object(os, "scandir", lambda arg: Entries(real_scandir(arg))):
            self.assertEqual(sorted(n for n, st in self.open_root().scan()), ["a", "b"])

    def test_open_read(self):
        write_tree(self.root, {"f": b"data", "d/g": b"deeper"})
        before = fd_count() if POSIX else None
        root = self.cls.open_root(self.root, same_device=False)
        with root.open_read("f") as f:
            self.assertEqual(f.read(), b"data")
            if POSIX:
                # the O_NONBLOCK of the open is cleared: reads block
                self.assertFalse(fcntl.fcntl(f.fileno(), fcntl.F_GETFL) & os.O_NONBLOCK)
        with root.enter("d", owner_rule=False) as d:
            with d.open_read("g") as f:
                self.assertEqual(f.read(), b"deeper")
            with self.assertRaises(FileNotFoundError):
                d.open_read("missing")
        with self.assertRaises(VCharonError) as cm:
            root.open_read("d")
        self.assertEqual((cm.exception.code, cm.exception.message),
                         ("vanished", "d isn't a regular file any more"))
        root.close()
        if POSIX:
            self.assertEqual(fd_count(), before)

    @unittest.skipUnless(POSIX, "needs symlinks and FIFOs")
    def test_open_read_link_and_fifo(self):
        write_tree(self.root, {"d/": None})
        os.symlink(os.path.join(self.outside, "z.txt"), os.path.join(self.root, "l"))
        os.mkfifo(os.path.join(self.root, "d", "p"))
        unblock_fifo(self, os.path.join(self.root, "d", "p"))
        before = fd_count()
        root = self.cls.open_root(self.root, same_device=False)
        if self.cls is fsops.FdDir:
            with self.assertRaises(OSError) as cm:
                root.open_read("l")
            self.assertEqual(cm.exception.errno, errno.ELOOP)
        else:
            with self.assertRaises(VCharonError) as cm:
                root.open_read("l")
            self.assertEqual((cm.exception.code, cm.exception.message),
                             ("vanished", "l isn't a regular file any more"))
        with root.enter("d", owner_rule=False) as d:
            started = time.monotonic()
            with self.assertRaises(VCharonError) as cm:
                d.open_read("p")
            self.assertLess(time.monotonic() - started, 2)
        self.assertEqual((cm.exception.code, cm.exception.message),
                         ("vanished", "d/p isn't a regular file any more"))
        root.close()
        self.assertEqual(fd_count(), before)


@unittest.skipUnless(POSIX, "directory fds are POSIX only")
class FdDirTest(HandleCases, unittest.TestCase):
    cls = fsops.FdDir


class PathDirTest(HandleCases, unittest.TestCase):
    cls = fsops.PathDir

    @unittest.skipUnless(POSIX, "needs symlinks")
    def test_scan_rechecks(self):
        write_tree(self.root, {"a/inside.txt": b"i"})
        with self.open_root().enter("a") as a:
            self.assertEqual([n for n, st in a.scan()], ["inside.txt"])
            os.rename(os.path.join(self.root, "a"), os.path.join(self.root, "a2"))
            os.symlink(self.outside, os.path.join(self.root, "a"))
            # never lists the outside tree
            with self.assertRaises(VCharonError) as cm:
                a.scan()
        self.assertEqual(cm.exception.code, "unsafe_path")
        self.assertEqual(cm.exception.message,
                         "a is a symlink or junction; vcharon never goes through one")

    @unittest.skipUnless(POSIX, "needs symlinks")
    def test_recheck(self):
        write_tree(self.root, {"a/b/": None})
        with self.open_root().enter("a") as a, a.enter("b") as b:
            os.rename(os.path.join(self.root, "a"), os.path.join(self.root, "a2"))
            os.symlink(self.outside, os.path.join(self.root, "a"))
            with self.assertRaises(VCharonError) as cm:
                b.mkdir("new")
        self.assertEqual(cm.exception.code, "unsafe_path")
        self.assertEqual(read_tree(self.outside), {"x/": None, "x/y.txt": b"y", "z.txt": b"z"})

    def held_steps(self, stack, failures, winerror):
        """The root opened on a fresh tree, with Windows' code path taken (names joined by
        os.path.join, which this OS can open), os.replace, os.unlink and os.rmdir failing
        failures times with winerror, and time.sleep counted."""
        shutil.rmtree(self.root)
        write_tree(self.root, {"new": b"n", "old": b"o", "gone": b"g", "dir/": None})
        root = self.open_root()
        real = {"replace": os.replace, "unlink": os.unlink, "rmdir": os.rmdir}
        calls = []

        def flaky(name):
            def fn(*args):
                calls.append(name)
                if calls.count(name) <= failures:
                    raise os_error(errno.EACCES, winerror)
                return real[name](*args)
            return fn

        for name in real:
            stack.enter_context(mock.patch.object(fsops.os, name, flaky(name)))
        stack.enter_context(mock.patch.object(fsops, "WINDOWS", True))
        stack.enter_context(mock.patch.object(root, "join",
                                              lambda name: os.path.join(self.root, name)))
        sleep = stack.enter_context(mock.patch.object(fsops.time, "sleep"))
        return root, calls, sleep

    def test_held_target_retried_on_windows(self):
        # replacing or deleting a file another program has open gives access denied (5), not
        # only a sharing violation (32): both are a hold that passes
        for winerror in (5, 32):
            with self.subTest(winerror=winerror), contextlib.ExitStack() as stack:
                root, calls, sleep = self.held_steps(stack, 2, winerror)
                root.move_in(root, "new", "old")
                root.unlink("gone")
                root.rmdir("dir")
                self.assertEqual(calls, ["replace"] * 3 + ["unlink"] * 3 + ["rmdir"] * 3)
                self.assertEqual(sleep.call_count, 6)
                self.assertEqual(read_tree(self.root), {"old": b"n"})

    def test_held_target_gives_up_on_windows(self):
        for winerror, code in ((5, "permission"), (32, "in_use")):
            with self.subTest(winerror=winerror), contextlib.ExitStack() as stack:
                root, calls, sleep = self.held_steps(stack, 10, winerror)
                for step, args in ((root.move_in, (root, "new", "old")),
                                   (root.unlink, ("gone",)), (root.rmdir, ("dir",))):
                    with self.assertRaises(OSError) as cm:
                        step(*args)
                    self.assertEqual(fsops.error(cm.exception, "old").code, code)
                self.assertEqual(calls, ["replace"] * 4 + ["unlink"] * 4 + ["rmdir"] * 4)
                self.assertEqual(sleep.call_count, 9)


def _gone(pid, seconds=5):
    """True once no process has this pid (POSIX)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


class RunTest(unittest.TestCase):
    """proc.run (run_terminal runs for real in test_keys: ssh-add's exit 0 and 1)."""

    def py(self, code):
        return [sys.executable, "-c", code]

    def test_captures_bytes(self):
        ran = proc_mod.run(self.py("import sys; sys.stdout.buffer.write(b'out\\xff');"
                                "sys.stderr.buffer.write(b'err\\n'); sys.exit(3)"), timeout=30)
        self.assertEqual(ran, proc_mod.Ran(3, b"out\xff", b"err\n"))

    def test_env(self):
        # None inherits; a dict is the whole environment
        code = "import os; print(os.environ.get('VCHARON_TEST_RUN_ENV'))"
        with mock.patch.dict(os.environ, {"VCHARON_TEST_RUN_ENV": "inherited"}):
            self.assertEqual(proc_mod.run(self.py(code), timeout=30).out.strip(), b"inherited")
            env = dict(os.environ, VCHARON_TEST_RUN_ENV="given")
            self.assertEqual(proc_mod.run(self.py(code), timeout=30, env=env).out.strip(),
                             b"given")
            env.pop("VCHARON_TEST_RUN_ENV")
            self.assertEqual(proc_mod.run(self.py(code), timeout=30, env=env).out.strip(), b"None")

    def test_stdin_is_at_end_of_file(self):
        ran = proc_mod.run(self.py("import sys; print(repr(sys.stdin.read()))"), timeout=30)
        self.assertEqual((ran.rc, ran.out.strip()), (0, b"''"))

    def test_timeout_kills(self):
        started = time.monotonic()
        ran = proc_mod.run(self.py("import sys, time; print('early', flush=True); "
                                "time.sleep(60)"), timeout=1)
        self.assertLess(time.monotonic() - started, 1 + 6)
        self.assertIsNone(ran.rc)
        self.assertEqual(ran.out.strip(), b"early")

    @unittest.skipUnless(POSIX, "process groups")
    def test_timeout_kills_the_group(self):
        tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        pid_file = os.path.join(tmp, "pid")
        # a grandchild that holds the pipes, as ssh's ProxyCommand would
        code = ("import subprocess, sys, time\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "open(%r, 'w').write(str(p.pid))\n"
                "time.sleep(60)\n" % pid_file)
        started = time.monotonic()
        ran = proc_mod.run(self.py(code), timeout=2, new_session=True)
        self.assertLess(time.monotonic() - started, 2 + 6)
        self.assertIsNone(ran.rc)
        with open(pid_file) as f:
            grandchild = int(f.read())
        self.assertTrue(_gone(grandchild))

    def test_missing_program(self):
        missing = os.path.join(tempfile.gettempdir(), "vcharon-no-such-program")
        with self.assertRaises(OSError):
            proc_mod.run([missing], timeout=5)

    @unittest.skipUnless(POSIX, "dup2 on fd 0")
    def test_stdin_isnt_inherited(self):
        # fd 0 is a pipe nobody writes to or closes: a child that inherits it would block
        r, w = os.pipe()
        saved = os.dup(0)
        os.dup2(r, 0)
        os.close(r)

        def restore():
            os.dup2(saved, 0)
            os.close(saved)
            os.close(w)

        self.addCleanup(restore)
        ran = proc_mod.run(self.py("import sys; print(len(sys.stdin.buffer.read()))"), timeout=5)
        self.assertEqual((ran.rc, ran.out.strip()), (0, b"0"))

    def test_ctrl_c_kills_and_reraises(self):
        procs = []
        real = subprocess.Popen

        class Popen(real):
            def __init__(self, *args, **kw):
                real.__init__(self, *args, **kw)
                procs.append(self)

            def communicate(self, *args, **kw):
                raise KeyboardInterrupt

        def cleanup():
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

        self.addCleanup(cleanup)
        with (mock.patch.object(subprocess, "Popen", Popen),
              self.assertRaises(KeyboardInterrupt)):
            proc_mod.run(self.py("import time; time.sleep(60)"), timeout=30)
        [proc] = procs
        # killed, not left running
        self.assertIsNotNone(proc.wait(5))

    @unittest.skipUnless(POSIX, "sh")
    def test_exited_before_the_timeout(self):
        # the program exited; only a child it left behind held the pipes
        ran = proc_mod.run(["/bin/sh", "-c", "sleep 8 & echo done"], timeout=1, new_session=True)
        self.assertEqual((ran.rc, ran.out.strip()), (0, b"done"))

    def stuck_proc(self):
        """A Popen stand-in whose pipes stay held after the kill."""
        proc = mock.Mock()
        proc.pid = 12345
        proc.poll.return_value = None
        proc.communicate.side_effect = subprocess.TimeoutExpired(["x"], 1, output=b"o",
                                                                 stderr=b"e")
        proc.wait.return_value = -9
        return proc

    def test_stuck_pipes(self):
        # on Windows a reader thread of communicate still holds the pipes, and
        # close() would block; POSIX closes them
        for windows in (True, False):
            with self.subTest(windows=windows):
                proc = self.stuck_proc()
                with mock.patch.object(proc_mod, "WINDOWS", windows), \
                        mock.patch.object(subprocess, "Popen", return_value=proc):
                    ran = proc_mod.run(["x"], timeout=1)
                self.assertEqual(ran, proc_mod.Ran(None, b"o", b"e"))
                proc.kill.assert_called()
                for stream in (proc.stdout, proc.stderr):
                    self.assertEqual(stream.close.called, not windows)

    def termed(self, tmp, ignore=False):
        """A program that writes tmp/ready once its SIGTERM handling is set, then sleeps: on
        SIGTERM it writes tmp/termed and exits, or, with ignore, carries on."""
        ready, termed = os.path.join(tmp, "ready"), os.path.join(tmp, "termed")
        handler = ("signal.SIG_IGN" if ignore else
                   "lambda *a: (open(%r, 'w').close(), sys.exit(0))" % termed)
        return self.py("import signal, sys, time\n"
                       "signal.signal(signal.SIGTERM, %s)\n"
                       "open(%r, 'w').close()\n"
                       "time.sleep(60)\n" % (handler, ready)), ready, termed

    def scratch(self):
        tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        return tmp

    @unittest.skipUnless(POSIX, "process groups")
    def test_timeout_term_wait(self):
        # with term_wait the program gets SIGTERM and ends its own way (a binary's bootloader
        # removes its unpack folder); without, SIGKILL at once
        for term_wait, ends_itself in ((3, True), (0, False)):
            with self.subTest(term_wait=term_wait):
                argv, ready, termed = self.termed(self.scratch())
                ran = proc_mod.run(argv, timeout=1, new_session=True, term_wait=term_wait)
                self.assertTrue(os.path.exists(ready))
                self.assertIsNone(ran.rc)
                self.assertEqual(os.path.exists(termed), ends_itself)

    @unittest.skipUnless(POSIX, "process groups")
    def test_term_wait_is_bounded(self):
        # a program that ignores SIGTERM is killed after term_wait
        argv, ready, _termed = self.termed(self.scratch(), ignore=True)
        started = time.monotonic()
        ran = proc_mod.run(argv, timeout=1, new_session=True, term_wait=1)
        took = time.monotonic() - started
        self.assertTrue(os.path.exists(ready))
        self.assertIsNone(ran.rc)
        self.assertGreaterEqual(took, 1 + 1 - 0.2)
        self.assertLess(took, 1 + 1 + 5)

    @unittest.skipUnless(POSIX, "process groups")
    def test_term_reaches_the_group(self):
        # the SIGTERM goes to the whole group, not the program alone: here the program
        # ignores it and only a child it started, in its group, can end on it
        child, ready, termed = self.termed(self.scratch())
        argv = self.py("import signal, subprocess\n"
                       "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                       "subprocess.run(%r)\n" % (child,))
        ran = proc_mod.run(argv, timeout=1, new_session=True, term_wait=3)
        self.assertTrue(os.path.exists(ready))
        self.assertIsNone(ran.rc)
        self.assertTrue(os.path.exists(termed))

    def ctrl_c_popen(self, ready, procs, stack):
        """Popen whose communicate raises KeyboardInterrupt once ready exists."""
        real = subprocess.Popen

        class Popen(real):
            def __init__(self, *args, **kw):
                real.__init__(self, *args, **kw)
                procs.append(self)

            def communicate(self, *args, **kw):
                end = time.monotonic() + 30
                while not os.path.exists(ready) and time.monotonic() < end:
                    time.sleep(0.05)
                raise KeyboardInterrupt

        def cleanup():
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

        self.addCleanup(cleanup)
        stack.enter_context(mock.patch.object(subprocess, "Popen", Popen))

    @unittest.skipUnless(POSIX, "process groups")
    def test_ctrl_c_term_wait(self):
        argv, ready, termed = self.termed(self.scratch())
        procs = []
        with contextlib.ExitStack() as stack:
            self.ctrl_c_popen(ready, procs, stack)
            with self.assertRaises(KeyboardInterrupt):
                proc_mod.run(argv, timeout=30, new_session=True, term_wait=3)
        [proc] = procs
        self.assertEqual(proc.wait(5), 0)
        self.assertTrue(os.path.exists(termed))

    @unittest.skipUnless(POSIX, "process groups")
    def test_second_ctrl_c_still_kills(self):
        # a Ctrl-C during the wait after SIGTERM still sends the SIGKILL
        argv, ready, _termed = self.termed(self.scratch(), ignore=True)
        procs = []
        with contextlib.ExitStack() as stack:
            self.ctrl_c_popen(ready, procs, stack)
            stack.enter_context(mock.patch.object(proc_mod, "exited",
                                                  side_effect=KeyboardInterrupt))
            with self.assertRaises(KeyboardInterrupt):
                proc_mod.run(argv, timeout=30, new_session=True, term_wait=3)
        [proc] = procs
        self.assertEqual(proc.wait(5), -9)

    def test_no_term_wait_on_windows(self):
        # no process group: the program alone is killed, at once
        proc = self.stuck_proc()
        proc.returncode = None
        with mock.patch.object(proc_mod, "WINDOWS", True), \
                mock.patch.object(subprocess, "Popen", return_value=proc), \
                mock.patch.object(proc_mod, "exited") as exited, \
                mock.patch.object(os, "killpg", create=True) as killpg:
            proc_mod.run(["x"], timeout=1, new_session=True, term_wait=3)
        proc.kill.assert_called()
        killpg.assert_not_called()
        exited.assert_not_called()


@unittest.skipUnless(POSIX, "process groups")
class TermWaitBootloaderTest(unittest.TestCase):
    """run's term_wait against a stand-in for a binary's bootloader: it makes an unpack folder,
    starts a child in its group and, on SIGTERM, waits for the child, takes CLEANUP seconds and
    removes the folder. Ctrl-C comes as a real SIGINT to a process running proc.run."""

    CLEANUP = 1.0
    TERM_WAIT = 4

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.unpack = os.path.join(self.tmp, "_MEI")
        self.ready = os.path.join(self.tmp, "ready")

    def bootloader(self, ignore=False):
        child = ("import signal, time\n"
                 "signal.signal(signal.SIGTERM, lambda *a: (time.sleep(0.2), exit(0)))\n"
                 "time.sleep(60)\n")
        handler = ("signal.SIG_IGN" if ignore else
                   "lambda *a: (child.wait(), time.sleep(%r), os.rmdir(%r), sys.exit(0))"
                   % (self.CLEANUP, self.unpack))
        return [sys.executable, "-c",
                "import os, signal, subprocess, sys, time\n"
                "os.mkdir(%r)\n"
                "child = subprocess.Popen([sys.executable, '-c', %r])\n"
                "signal.signal(signal.SIGTERM, %s)\n"
                "with open(%r + '.tmp', 'w') as f:\n"
                "    f.write('%%d %%d' %% (os.getpid(), child.pid))\n"
                "os.rename(%r + '.tmp', %r)\n"
                "time.sleep(60)\n"
                % (self.unpack, child, handler, self.ready, self.ready, self.ready)]

    def wait_ready(self, limit=30):
        end = time.monotonic() + limit
        while not os.path.exists(self.ready):
            self.assertLess(time.monotonic(), end, "the stand-in never got ready")
            time.sleep(0.05)
        with open(self.ready) as f:
            return [int(pid) for pid in f.read().split()]

    def assert_gone(self, pids, limit=5):
        # an orphan is reaped by init: wait for it to vanish, not just to die
        end = time.monotonic() + limit
        for pid in pids:
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                self.assertLess(time.monotonic(), end, "pid %d still there" % pid)
                time.sleep(0.05)

    def test_timeout_waits_for_the_cleanup_not_the_whole_grace(self):
        # the SIGKILL comes once the leader has exited: after its cleanup, well before term_wait
        started = time.monotonic()
        ran = proc_mod.run(self.bootloader(), timeout=1, new_session=True,
                        term_wait=self.TERM_WAIT)
        took = time.monotonic() - started
        self.assertIsNone(ran.rc)
        self.assertTrue(os.path.exists(self.ready))
        self.assertFalse(os.path.exists(self.unpack))
        self.assertGreaterEqual(took, 1 + self.CLEANUP - 0.1)
        self.assertLess(took, 1 + self.TERM_WAIT - 1)

    def runner(self, argv):
        """A process running proc_mod.run(argv) with term_wait, which a real SIGINT can reach:
        started from Python, so SIGINT isn't ignored as in a shell's background job."""
        code = ("import sys\n"
                "from vcharon import proc\n"
                "proc.run(%r, timeout=60, new_session=True, term_wait=%r)\n"
                % (argv, self.TERM_WAIT))
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, start_new_session=True)

        def cleanup():
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stderr.close()

        self.addCleanup(cleanup)
        return proc

    def test_ctrl_c_lets_the_bootloader_clean_up(self):
        proc = self.runner(self.bootloader())
        pids = self.wait_ready()
        proc.send_signal(signal.SIGINT)
        err = proc.stderr.read()
        self.assertNotEqual(proc.wait(15), 0)
        self.assertIn(b"KeyboardInterrupt", err)
        self.assertFalse(os.path.exists(self.unpack))
        self.assert_gone(pids)

    def test_second_ctrl_c_kills_at_once(self):
        # a stand-in that ignores SIGTERM would get the whole term_wait; a second Ctrl-C cuts
        # it short and still kills the group
        proc = self.runner(self.bootloader(ignore=True))
        pids = self.wait_ready()
        proc.send_signal(signal.SIGINT)
        time.sleep(0.5)
        second = time.monotonic()
        proc.send_signal(signal.SIGINT)
        proc.stderr.read()
        proc.wait(15)
        self.assertLess(time.monotonic() - second, self.TERM_WAIT - 2)
        self.assert_gone(pids)
        self.assertTrue(os.path.exists(self.unpack))


# Win32-OpenSSH's message for a host name it can't resolve, on a Chinese Windows: the English
# part is ssh's own, the rest the system's, in the ANSI code page (cp936)
RESOLVE = "ssh: Could not resolve hostname devbox: 不知道这样的主机。"


class ChildTextTest(unittest.TestCase):
    """child_text and child_encodings, with the OS and its code page faked: runs on every OS."""

    def encodings(self, ansi):
        with mock.patch.object(proc_mod, "_ansi_cp", ansi):
            return proc_mod.child_encodings()

    def text(self, data, windows, encodings):
        with mock.patch.object(proc_mod, "WINDOWS", windows), \
                mock.patch.object(proc_mod, "CHILD_ENCODINGS", encodings):
            return proc_mod.child_text(data)

    def test_gbk_on_windows(self):
        found = self.encodings(lambda: "cp936")
        self.assertEqual(found, ["gbk"])
        self.assertEqual(self.text(RESOLVE.encode("gbk"), True, found), RESOLVE)

    def test_left_out(self):
        # UTF-8 (tried first anyway), a code page Python has no codec for, none, a failure
        def boom():
            raise OSError("no")
        self.assertEqual(self.encodings(lambda: "cp65001"), [])
        self.assertEqual(self.encodings(lambda: "cp99999"), [])
        self.assertEqual(self.encodings(lambda: None), [])
        self.assertEqual(self.encodings(boom), [])

    def test_utf8_first(self):
        # these bytes are valid GBK too, as "caf" and U+8305: code pages first would read them so
        data = "café".encode()
        self.assertEqual(data.decode("gbk"), "caf\u8305")
        self.assertEqual(self.text(data, True, ["gbk"]), "café")

    def test_replacement_when_nothing_decodes(self):
        data = b"ssh: \xff\xff"
        self.assertEqual(self.text(data, True, ["gbk"]), "ssh: \ufffd\ufffd")
        self.assertEqual(self.text(data, True, []), "ssh: \ufffd\ufffd")

    def test_posix_unchanged(self):
        data = RESOLVE.encode("gbk")
        self.assertEqual(self.text(data, False, ["gbk"]), data.decode("utf-8", "replace"))

    def test_ansi_cp(self):
        with mock.patch("locale.getencoding", return_value="cp936"):
            self.assertEqual(proc_mod._ansi_cp(), "cp936")
        with mock.patch("locale.getencoding", side_effect=OSError("no")):
            self.assertIsNone(proc_mod._ansi_cp())


class AtomicWriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="vcharon-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_writes_replaces_and_leaves_no_temp_file(self):
        target = os.path.join(self.tmp, "data.txt")
        fsops.atomic_write(target, b"first", mtime=1700000000)
        with open(target, "rb") as f:
            self.assertEqual(f.read(), b"first")
        self.assertEqual(int(os.stat(target).st_mtime), 1700000000)
        fsops.atomic_write(target, b"second", fsync=False)
        with open(target, "rb") as f:
            self.assertEqual(f.read(), b"second")
        self.assertEqual(os.listdir(self.tmp), ["data.txt"])

    @unittest.skipUnless(POSIX, "POSIX mode bits")
    def test_sets_mode(self):
        target = os.path.join(self.tmp, "secret.txt")
        fsops.atomic_write(target, b"x", mode=0o640)
        self.assertEqual(stat.S_IMODE(os.lstat(target).st_mode), 0o640)

    def test_cleans_up_temp_on_replace_failure(self):
        target = os.path.join(self.tmp, "keep.txt")
        fsops.atomic_write(target, b"orig")

        def boom(_src, _dst):
            raise OSError(errno.EACCES, "denied")

        with self.assertRaises(OSError):
            fsops.atomic_write(target, b"new", replace=boom)
        with open(target, "rb") as f:
            self.assertEqual(f.read(), b"orig")
        self.assertEqual(os.listdir(self.tmp), ["keep.txt"])

    def test_retries_windows_held_replace(self):
        target = os.path.join(self.tmp, "win.txt")
        real_replace = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) == 1:
                err = PermissionError(errno.EACCES, "in use")
                err.winerror = 32
                raise err
            real_replace(src, dst)

        with mock.patch.object(fsops, "WINDOWS", True), \
                mock.patch.object(fsops.os, "replace", flaky), \
                mock.patch.object(fsops.time, "sleep", lambda _: None):
            fsops.atomic_write(target, b"ok")
        self.assertEqual(len(calls), 2)
        with open(target, "rb") as f:
            self.assertEqual(f.read(), b"ok")

    def test_wrap_error_names_parent_on_mkstemp_and_path_on_replace(self):
        target = os.path.join(self.tmp, "out.txt")
        with mock.patch.object(fsops.tempfile, "mkstemp",
                               side_effect=PermissionError(errno.EACCES, "denied")), \
                self.assertRaises(VCharonError) as cm:
            fsops.atomic_write(target, b"x", wrap_error=True)
        self.assertEqual(cm.exception.code, "permission")
        self.assertIn(self.tmp, cm.exception.message)
        self.assertNotIn("out.txt", cm.exception.message)

        def boom(_src, _dst):
            raise OSError(errno.EIO, "disk error")

        with self.assertRaises(VCharonError) as cm:
            fsops.atomic_write(target, b"x", replace=boom, wrap_error=True)
        self.assertEqual(cm.exception.code, "io")
        self.assertIn(target, cm.exception.message)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_cleans_up_temp_on_keyboard_interrupt_and_windows_readonly(self):
        target = os.path.join(self.tmp, "keep.txt")
        fsops.atomic_write(target, b"orig")

        def interrupt(_src, _dst):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            fsops.atomic_write(target, b"new", replace=interrupt)
        self.assertEqual(os.listdir(self.tmp), ["keep.txt"])

        chmods = []
        real_chmod = os.chmod

        def track_chmod(p, m):
            chmods.append((p, m))
            real_chmod(p, m)

        def fail(_src, _dst):
            raise OSError(errno.EACCES, "denied")

        with mock.patch.object(fsops, "WINDOWS", True), \
                mock.patch.object(fsops.os, "chmod", track_chmod), \
                self.assertRaises(OSError):
            fsops.atomic_write(target, b"new", mode=0o444, replace=fail)
        self.assertEqual(len(chmods), 2)
        self.assertEqual(chmods[0][1], 0o444)
        self.assertTrue(chmods[1][1] & stat.S_IWRITE)
        self.assertEqual(os.listdir(self.tmp), ["keep.txt"])

    def test_windows_sets_mtime_before_mode(self):
        target = os.path.join(self.tmp, "ro.txt")
        order = []
        real_utime, real_chmod = os.utime, os.chmod

        def track_utime(p, times):
            order.append("utime")
            real_utime(p, times)

        def track_chmod(p, m):
            order.append(("chmod", m))
            real_chmod(p, m)

        with mock.patch.object(fsops, "WINDOWS", True), \
                mock.patch.object(fsops.os, "utime", track_utime), \
                mock.patch.object(fsops.os, "chmod", track_chmod):
            fsops.atomic_write(target, b"ok", mode=0o444, mtime=1700000000)
        self.addCleanup(os.chmod, target, 0o644)
        self.assertEqual(order, ["utime", ("chmod", 0o444)])

    def test_proc_exited_noop_on_windows(self):
        fake = types.SimpleNamespace(returncode=None, pid=1)
        with mock.patch.object(proc_mod, "WINDOWS", True), \
                mock.patch.object(proc_mod.os, "waitid", create=True) as waitid:
            proc_mod.exited(fake, 1)
        waitid.assert_not_called()


class ReadBoundedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="vcharon-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_reads_within_and_over_limit(self):
        path = os.path.join(self.tmp, "a.txt")
        with open(path, "wb") as f:
            f.write(b"0123456789")
        self.assertEqual(fsops.read_bounded(path, 10, reject_over=True), b"0123456789")
        self.assertIsNone(fsops.read_bounded(path, 5, reject_over=True))
        self.assertEqual(fsops.read_bounded(path, 5, reject_over=False), b"01234")
        self.assertIsNone(fsops.read_bounded(os.path.join(self.tmp, "missing"), 10))
        self.assertIsNone(fsops.read_bounded(self.tmp, 10))

    @unittest.skipUnless(POSIX, "needs symlinks and FIFOs")
    def test_refuses_symlink_and_fifo(self):
        real = os.path.join(self.tmp, "real.txt")
        link = os.path.join(self.tmp, "link.txt")
        fifo = os.path.join(self.tmp, "pipe")
        with open(real, "wb") as f:
            f.write(b"hello")
        os.symlink(real, link)
        os.mkfifo(fifo)
        self.assertIsNone(fsops.read_bounded(link, 64))
        self.assertIsNone(fsops.read_bounded(fifo, 64))


if __name__ == "__main__":
    unittest.main()
