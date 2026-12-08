"""Install detection, Windows .old cleanup, orphan detection, Watchdog and startup imports."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import vcharon
from vcharon import cli, client_env, command, install, platform, proc, update
from vcharon.mailbox import stream

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def never_called(*args, **kwargs):
    raise AssertionError("should not have been called: %r %r" % (args, kwargs))


# --- the install kind ---

class DetectTest(unittest.TestCase):
    def frozen(self, executable, meipass=True):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(sys, "frozen", True, create=True))
        if meipass:
            stack.enter_context(mock.patch.object(sys, "_MEIPASS", "/tmp/_MEI1", create=True))
        elif hasattr(sys, "_MEIPASS"):
            stack.enter_context(mock.patch.object(sys, "_MEIPASS", None))
            delattr(sys, "_MEIPASS")
        stack.enter_context(mock.patch.object(sys, "executable", executable))
        return stack

    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "symlinks")
    def test_a_binary_resolves_links(self):
        with tempfile.TemporaryDirectory(prefix="vcharon-test-") as d:
            real = os.path.join(d, "vcharon")
            with open(real, "wb") as f:
                f.write(b"binary")
            link = os.path.join(d, "vcharon-link")
            os.symlink(real, link)
            with self.frozen(link):
                inst = install.detect()
        self.assertEqual(inst, install.Install("binary", os.path.realpath(real)))
        self.assertTrue(inst.self_updatable)

    def test_frozen_without_meipass_isnt_ours(self):
        # what --update does with a binary is replace sys.executable: never a real Python
        with self.frozen("/usr/bin/python3", meipass=False), \
                mock.patch.object(sys, "prefix", "/usr"), \
                mock.patch.object(install, "source_checkout", return_value=None):
            inst = install.detect()
        self.assertEqual(inst.kind, "pip")
        self.assertFalse(inst.self_updatable)

    def test_managed_installs(self):
        for prefix, kind in (
                (os.path.join(os.sep, "home", "u", ".local", "pipx", "venvs", "vcharon"), "pipx"),
                (os.path.join(os.sep, "home", "u", ".local", "share", "pipx", "venvs", "vcharon"),
                 "pipx"),
                (os.path.join(os.sep, "home", "u", ".local", "share", "uv", "tools", "vcharon"),
                 "uv"),
                # a uvx run, from uv's cache: no "tools" in its path
                (os.path.join(os.sep, "home", "u", ".cache", "uv", "archive-v0", "abc"), "uv"),
                (os.path.join(os.sep, "home", "u", "proj", ".venv"), "pip"),
                (os.path.join(os.sep, "usr"), "pip")):
            with self.subTest(prefix=prefix), \
                    mock.patch.object(client_env, "is_frozen", return_value=False), \
                    mock.patch.object(sys, "prefix", prefix), \
                    mock.patch.object(install, "source_checkout", return_value=None):
                inst = install.detect()
                self.assertEqual((inst.kind, inst.self_updatable), (kind, False))

    def test_source_checkout(self):
        # before the environment's kind: a checkout installed editable into a pipx or uv
        # environment is updated with git
        for prefix in (os.path.join(os.sep, "home", "u", ".venv"),
                       os.path.join(os.sep, "home", "u", ".local", "pipx", "venvs", "vcharon"),
                       os.path.join(os.sep, "home", "u", ".local", "share", "uv", "tools", "v")):
            with self.subTest(prefix=prefix), \
                    mock.patch.object(client_env, "is_frozen", return_value=False), \
                    mock.patch.object(sys, "prefix", prefix), \
                    mock.patch.object(install, "source_checkout",
                                      return_value="/home/u/VCharon"):
                self.assertEqual(install.detect(), install.Install("source", "/home/u/VCharon"))

    @unittest.skipUnless(os.path.isdir(os.path.join(REPO_ROOT, ".git"))
                         and os.path.isfile(os.path.join(REPO_ROOT, "src", "vcharon",
                                                         "install.py")),
                         "not run from a git checkout (an sdist, a git archive)")
    def test_this_suite_runs_from_a_checkout(self):
        root = install.source_checkout()
        self.assertIsNotNone(root)
        self.assertTrue(os.path.isfile(os.path.join(root, "src", "vcharon", "install.py")))

    def test_commands_pin_the_tag(self):
        for kind, start in (("pipx", "pipx install --force "),
                            ("uv", "uv tool install --force ")):
            with self.subTest(kind=kind):
                self.assertEqual(install.Install(kind).command_for("v9.9.9"),
                                 '%s"git+https://github.com/zhoufanscut/VCharon@v9.9.9"'
                                 % start)
        pip = install.Install("pip").command_for("v9.9.9")
        self.assertEqual(pip, '%s -m pip install --upgrade "%s@v9.9.9"'
                         % (client_env.quote_command([sys.executable]), install.GIT_SPEC))
        self.assertEqual(install.Install("binary", "/x").command_for("v9.9.9"),
                         "vcharon --update")

    def test_source_command_checks_out_the_tag(self):
        with mock.patch.object(platform, "os_name", return_value="linux"):
            self.assertEqual(install.Install("source", "/tmp/my repo").command_for("v9.9.9"),
                             "git -C '/tmp/my repo' fetch --tags && git -C '/tmp/my repo' "
                             "checkout v9.9.9")
        with mock.patch.object(platform, "os_name", return_value="windows"):
            self.assertEqual(install.Install("source", "C:\\My Repo").command_for("v1"),
                             'git -C "C:/My Repo" fetch --tags && git -C "C:/My Repo" '
                             "checkout v1")


class SweepOldTest(unittest.TestCase):
    """Every start of a Windows binary deletes the .old-* copies next to it that it can."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.exe = os.path.join(self.tmp, "vcharon.exe")
        for name in ("vcharon.exe", "vcharon.exe.old-1", "vcharon.exe.old-2", "other.old-1",
                     "vcharon.exe.bak"):
            with open(os.path.join(self.tmp, name), "wb") as f:
                f.write(b"x")

    def test_sweep(self):
        real_remove = os.remove

        def remove(path):
            if path.endswith(".old-2"):
                raise PermissionError(13, "still running")
            real_remove(path)

        with mock.patch.object(install.os, "remove", remove):
            install.sweep_old(self.exe)
        self.assertEqual(sorted(os.listdir(self.tmp)),
                         ["other.old-1", "vcharon.exe", "vcharon.exe.bak", "vcharon.exe.old-2"])

    def test_at_start_of_a_windows_binary(self):
        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(platform, "os_name", return_value="windows"), \
                mock.patch.object(sys, "executable", self.exe), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--version"]), 0)
        self.assertEqual(sorted(os.listdir(self.tmp)),
                         ["other.old-1", "vcharon.exe", "vcharon.exe.bak"])

    def test_not_elsewhere(self):
        for frozen, osn in ((True, "linux"), (False, "windows")):
            with self.subTest(frozen=frozen, os=osn), \
                    mock.patch.object(client_env, "is_frozen", return_value=frozen), \
                    mock.patch.object(platform, "os_name", return_value=osn), \
                    mock.patch.object(sys, "executable", self.exe), \
                    mock.patch.object(install, "sweep_old", never_called), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--version"]), 0)


# --- the watchers' check ---

class OrphanTest(unittest.TestCase):
    """A binary's check that its bootloader parent is still there: a SIGKILL ends the
    bootloader alone, and the Python child would run on with its locks."""

    def test_not_in_a_python_install(self):
        with mock.patch.object(client_env, "is_frozen", return_value=False):
            dog = install.Watchdog(__file__)
        self.assertIsNone(dog.parent)
        self.assertFalse(dog.orphaned())

    def test_posix_compares_with_the_parent_at_start(self):
        ppids = [4242]
        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(platform, "os_name", return_value="linux"), \
                mock.patch.object(install.os, "getppid", lambda: ppids[0]):
            dog = install.Watchdog(__file__)
            self.assertEqual(dog.parent.pid, 4242)
            self.assertFalse(dog.orphaned())
            # taken by a subreaper, not init: any other pid counts, not only 1
            ppids[0] = 977
            self.assertTrue(dog.orphaned())
            ppids[0] = 1
            self.assertTrue(dog.orphaned())

    def test_windows_waits_on_a_handle_opened_at_start(self):
        class FakeWinapi:
            WAIT_OBJECT_0 = 0
            WAIT_TIMEOUT = 258

            def __init__(self):
                self.opened = []
                self.state = self.WAIT_TIMEOUT

            def OpenProcess(self, access, inherit, pid):
                self.opened.append((access, inherit, pid))
                return 77

            def WaitForSingleObject(self, handle, ms):
                assert (handle, ms) == (77, 0)
                return self.state

        fake = FakeWinapi()
        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(platform, "os_name", return_value="windows"), \
                mock.patch.object(install, "_winapi", fake), \
                mock.patch.object(install.os, "getppid", lambda: 3100):
            dog = install.Watchdog(__file__)
            self.assertEqual(fake.opened, [(install.SYNCHRONIZE, False, 3100)])
            self.assertFalse(dog.orphaned())
            fake.state = fake.WAIT_OBJECT_0
            self.assertTrue(dog.orphaned())

    def test_windows_without_a_handle_is_never_orphaned(self):
        class Refusing:
            WAIT_OBJECT_0 = 0

            def OpenProcess(self, access, inherit, pid):
                raise PermissionError(5, "Access is denied")

        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(platform, "os_name", return_value="windows"), \
                mock.patch.object(install, "_winapi", Refusing()):
            dog = install.Watchdog(__file__)
            self.assertFalse(dog.orphaned())

    def test_every_self_start_gets_its_own_bootloader(self):
        # The orphan check takes the parent for the bootloader. A binary started with the
        # parent's _PYI_* environment and no reset runs without one of its own, and would
        # take its launcher for it: each place vcharon starts itself must reset or strip.
        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.dict(os.environ, {"_PYI_ARCHIVE_FILE": "/x", "_MEIPASS2": "/m"}):
            # the streaming sync child
            spawned = []

            def spawn(argv, env):
                spawned.append(env)
                raise OSError("only the environment was wanted")

            with self.assertRaises(OSError):
                stream.Stream("mb.debian", ["mb"], 2, spawn=spawn)._start()
            self.assertEqual(spawned[0]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            # a --no-stream round's sync
            ran = []

            def run(argv, timeout, new_session=False, env=None, term_wait=0):
                ran.append(env)
                return proc.Ran(0, b"", b"")

            with mock.patch.object(proc, "run", run):
                stream.run_sync("mb.debian", ["mb"])
            self.assertEqual(ran[0]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            # the downloaded binary's --version, and its skill install after the swap
            env = update.child_env()
            self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertFalse([k for k in env if k.startswith(("_PYI_", "_MEIPASS"))])
        # and these are all the places: a new one must join the checks above
        starts = []
        root = os.path.dirname(os.path.abspath(vcharon.__file__))
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(dirpath, name), encoding="utf-8") as f:
                        text = f.read()
                    rel = os.path.relpath(os.path.join(dirpath, name), root)
                    starts += ["%s:%s" % (rel.replace(os.sep, "/"), m.group(1)) for m in
                               re.finditer(r"\b(sync_argv|smoke_argv|skill_argv|self_argv)\(",
                                           text)]
        self.assertEqual(sorted(starts), sorted([
            # each name's def and its docstring mentions count too
            "client_env.py:self_argv", "client_env.py:self_argv",
            "mailbox/stream.py:sync_argv", "mailbox/stream.py:self_argv",
            "mailbox/stream.py:sync_argv", "mailbox/stream.py:sync_argv",
            "update.py:smoke_argv", "update.py:smoke_argv",
            # the installed binary's skill install, with the same environment
            "update.py:skill_argv", "update.py:skill_argv"]))


class FakeWaitWinapi:
    """_winapi's calls a Windows binary makes on its bootloader: the handle opened at start,
    and a wait that ends when the test says the bootloader is gone."""

    WAIT_OBJECT_0 = 0
    WAIT_TIMEOUT = 258
    INFINITE = 0xFFFFFFFF

    def __init__(self, result=0):
        self.opened = []
        self.gone = threading.Event()
        self.result = result

    def OpenProcess(self, access, inherit, pid):
        self.opened.append((access, inherit, pid))
        return 77

    def WaitForSingleObject(self, handle, ms):
        if ms == 0:
            return self.WAIT_OBJECT_0 if self.gone.is_set() else self.WAIT_TIMEOUT
        assert (handle, ms) == (77, self.INFINITE)
        self.gone.wait()
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class ExitWithParentTest(unittest.TestCase):
    """Every command of a Windows binary ends at once when its bootloader is gone: a kill of
    the bootloader alone would leave it running with its locks."""

    def setUp(self):
        self.exits = []
        self.exited = threading.Semaphore(0)

        def fake_exit(code):
            self.exits.append(code)
            self.exited.release()

        # os._exit would end the suite; the timer's call comes after the patch is gone, so the
        # fake is what the timer holds, never a name looked up later
        patcher = mock.patch.object(install, "_exit", fake_exit)
        patcher.start()
        self.addCleanup(patcher.stop)

    def wait_exits(self, n):
        for _ in range(n):
            self.assertTrue(self.exited.acquire(timeout=10), "no exit after %s" % self.exits)

    def main(self, fake, frozen=True, osn="windows"):
        """cli.main(["--version"]) as a binary on osn, with fake for _winapi; the run it
        made. The thread it starts reads _winapi after the wait too: a test that ends that
        wait keeps fake in place itself."""
        runs = []
        real_run = command.Run

        def make_run():
            runs.append(real_run())
            return runs[-1]

        with mock.patch.object(client_env, "is_frozen", return_value=frozen), \
                mock.patch.object(platform, "os_name", return_value=osn), \
                mock.patch.object(install, "_winapi", fake), \
                mock.patch.object(install, "sweep_old", lambda *a: None), \
                mock.patch.object(install.os, "getppid", lambda: 3100), \
                mock.patch.object(cli, "Run", make_run), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--version"]), 0)
        return runs[0]

    def test_a_windows_binary_logs_and_exits_15_when_its_bootloader_goes(self):
        fake = FakeWaitWinapi()
        with mock.patch.object(install, "ORPHAN_WRITE_WAIT", 0.2), \
                mock.patch.object(install, "_winapi", fake):
            run = self.main(fake)
            self.assertEqual(fake.opened, [(install.SYNCHRONIZE, False, 3100)])
            self.assertEqual(run.parent.pid, 3100)
            # the command ran and returned; the thread still waits
            self.assertEqual(self.exits, [])
            fake.gone.set()
            # the thread's exit, then the timer's (os._exit would have ended it first)
            self.wait_exits(2)
        self.assertEqual(self.exits, [install.EXIT_ORPHANED] * 2)
        with open(run.log.path, encoding="utf-8") as f:
            last = f.read().splitlines()[-1]
        self.assertIn("info  the process that started this one (pid 3100) is gone; exiting "
                      "with 15", last)

    def test_a_blocked_write_cant_hold_the_exit(self):
        fake = FakeWaitWinapi()
        release = threading.Event()
        parent = mock.Mock(handle=77, followed=False)
        with mock.patch.object(install, "_winapi", fake), \
                mock.patch.object(install, "ORPHAN_WRITE_WAIT", 0.2):
            thread = install.follow(parent, release.wait)
            # after the release, the thread exits again: through the fake, so before the
            # patch is undone
            self.addCleanup(thread.join, 10)
            self.addCleanup(release.set)
            fake.gone.set()
            # on_gone never returns: the timer exits
            self.wait_exits(1)
        self.assertEqual(self.exits, [install.EXIT_ORPHANED])

    def test_no_exit_when_the_wait_fails(self):
        for result in (OSError(6, "The handle is invalid"), 0x102):
            fake = FakeWaitWinapi(result)
            parent = mock.Mock(handle=77, followed=False)
            with self.subTest(result=result), mock.patch.object(install, "_winapi", fake):
                thread = install.follow(parent, never_called)
                fake.gone.set()
                thread.join(10)
                self.assertFalse(thread.is_alive())
                self.assertIs(parent.followed, False)
        self.assertEqual(self.exits, [])

    def test_nothing_without_a_handle(self):
        class Refusing(FakeWaitWinapi):
            def OpenProcess(self, access, inherit, pid):
                raise PermissionError(5, "Access is denied")

        with mock.patch.object(install, "follow", never_called):
            run = self.main(Refusing())
        self.assertIsNone(run.parent.handle)

    def test_not_elsewhere(self):
        for frozen, osn in ((True, "linux"), (True, "darwin"), (False, "windows")):
            with self.subTest(frozen=frozen, os=osn), \
                    mock.patch.object(install, "exit_with_parent", never_called):
                run = self.main(FakeWaitWinapi(), frozen, osn)
                self.assertIsNone(run.parent)

    def test_the_watchdog_reuses_the_parent(self):
        fake = FakeWaitWinapi()
        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(platform, "os_name", return_value="windows"), \
                mock.patch.object(install, "_winapi", fake), \
                mock.patch.object(install.os, "getppid", lambda: 3100):
            run = command.Run()
            run.parent = install.Parent()
            dog = run.watch_code(lambda line: None)
            self.assertIs(dog.parent, run.parent)
            self.assertEqual(len(fake.opened), 1)
            self.assertFalse(dog.orphaned())
            fake.gone.set()
            self.assertTrue(dog.orphaned())

    def test_watch_and_repeat_print_exit_orphaned(self):
        said = []
        run = command.Run()
        parent = mock.Mock(pid=3100)
        run.parent_gone(parent)
        # any other command: the log line only
        self.assertEqual(said, [])
        with mock.patch.object(client_env, "is_frozen", return_value=False):
            run.watch_code(said.append)
        run.parent_gone(parent)
        self.assertEqual(said, ["EXIT orphaned (exit 15)"])

    def test_a_bootloader_gone_before_main_stores_it(self):
        fake = FakeWaitWinapi()
        fake.gone.set()
        real_follow = install.follow

        def follow_to_the_end(parent, on_gone):
            # the thread runs to its exit before main has the Parent
            thread = real_follow(parent, on_gone)
            thread.join(10)
            return thread

        with mock.patch.object(install, "ORPHAN_WRITE_WAIT", 0.2), \
                mock.patch.object(install, "follow", follow_to_the_end):
            run = self.main(fake)
            self.wait_exits(2)
        self.assertEqual(self.exits, [install.EXIT_ORPHANED] * 2)
        with open(run.log.path, encoding="utf-8") as f:
            last = f.read().splitlines()[-1]
        self.assertIn("(pid 3100) is gone; exiting with 15", last)

    def test_a_followed_parent_is_the_threads_to_report(self):
        fake = FakeWaitWinapi()
        with mock.patch.object(platform, "os_name", return_value="windows"), \
                mock.patch.object(install, "_winapi", fake), \
                mock.patch.object(install.os, "getppid", lambda: 3100):
            parent = install.Parent()
            dog = install.Watchdog(__file__, parent=parent)
            fake.gone.set()
            self.assertTrue(dog.orphaned())
            # with the thread waiting, the round's check leaves the exit to it
            parent.followed = True
            self.assertFalse(dog.orphaned())

    def test_a_failed_wait_gives_the_check_back(self):
        fake = FakeWaitWinapi(OSError(6, "The handle is invalid"))
        # a plain False, not a Mock's attribute: any Mock attribute is truthy
        parent = mock.Mock(handle=77, followed=False)
        with mock.patch.object(install, "_winapi", fake):
            thread = install.follow(parent, never_called)
            self.assertIs(parent.followed, True)
            fake.gone.set()
            thread.join(10)
        self.assertIs(parent.followed, False)

    @unittest.skipUnless(os.name == "nt", "the real _winapi")
    def test_windows_ends_with_a_real_parent(self):
        import _winapi

        tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        pid_file = os.path.join(tmp, "pid")
        marker = os.path.join(tmp, "gone")
        # the child does what main does in a binary, then waits; its parent stands in for the
        # bootloader, waiting on it
        child = ("import os, sys, time\n"
                 "from vcharon import install\n"
                 "install.follow(install.Parent(), lambda: open(%r, 'w').close())\n"
                 "with open(%r + '.part', 'w') as f:\n"
                 "    f.write(str(os.getpid()))\n"
                 "os.replace(%r + '.part', %r)\n"
                 "time.sleep(120)\n" % (marker, pid_file, pid_file, pid_file))
        stand_in = ("import subprocess, sys\n"
                    "subprocess.run([sys.executable, '-c', %r])\n" % child)
        env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(
            os.path.abspath(install.__file__))))
        # the base interpreter: a venv's python.exe is a launcher that starts the real one as
        # its child, which would put a third process between the stand-in and the child
        python = getattr(sys, "_base_executable", None) or sys.executable
        parent = subprocess.Popen([python, "-c", stand_in], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(parent.wait)
        self.addCleanup(parent.kill)
        deadline = time.monotonic() + 30
        while not os.path.exists(pid_file):
            self.assertLess(time.monotonic(), deadline, "the child never started")
            time.sleep(0.05)
        with open(pid_file, encoding="utf-8") as f:
            pid = int(f.read())
        # taken while the child runs: a check after it ended could find another process
        # with its pid (and os.kill(pid, 0) would kill it on Windows)
        # PROCESS_QUERY_LIMITED_INFORMATION for the exit code, PROCESS_TERMINATE for the
        # cleanup of a child that didn't end
        handle = _winapi.OpenProcess(install.SYNCHRONIZE | 0x1000 | 0x0001, False, pid)
        self.addCleanup(_winapi.CloseHandle, handle)
        try:
            # the stand-in bootloader alone, as TerminateProcess does
            parent.kill()
            self.assertEqual(_winapi.WaitForSingleObject(handle, 10000),
                             _winapi.WAIT_OBJECT_0)
        finally:
            if _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0:
                _winapi.TerminateProcess(handle, 1)
        self.assertEqual(_winapi.GetExitCodeProcess(handle), install.EXIT_ORPHANED)
        self.assertTrue(os.path.exists(marker))


class WatchdogTest(unittest.TestCase):
    """The identity a long-running command compares at the top of each round: size,
    modification time and file id of a binary's own file, or of the package's __init__.py."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vcharon-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "vcharon")
        with open(self.path, "wb") as f:
            f.write(b"binary")
        os.utime(self.path, ns=(10 ** 18, 10 ** 18))

    def test_unchanged(self):
        dog = install.Watchdog(self.path)
        self.assertEqual(dog.start, install.identity(self.path))
        self.assertFalse(dog.changed())

    def test_each_part_counts(self):
        def size():
            with open(self.path, "ab") as f:
                f.write(b"!")
            os.utime(self.path, ns=(10 ** 18, 10 ** 18))

        def mtime():
            os.utime(self.path, ns=(10 ** 18, 10 ** 18 + 2 * 10 ** 9))

        def file_id():
            # same size and time, another file: what a rename over it leaves
            new = self.path + ".new"
            with open(new, "wb") as f:
                f.write(b"binary")
            os.utime(new, ns=(10 ** 18, 10 ** 18))
            os.replace(new, self.path)

        for change in (size, mtime, file_id, lambda: os.remove(self.path)):
            with self.subTest(change=change.__name__):
                with open(self.path, "wb") as f:
                    f.write(b"binary")
                os.utime(self.path, ns=(10 ** 18, 10 ** 18))
                dog = install.Watchdog(self.path)
                change()
                self.assertTrue(dog.changed())

    def test_the_file_it_watches(self):
        with mock.patch.object(client_env, "is_frozen", return_value=True), \
                mock.patch.object(sys, "executable", self.path):
            self.assertEqual(install.code_path(), self.path)
        with mock.patch.object(client_env, "is_frozen", return_value=False):
            self.assertEqual(install.code_path(), os.path.join(
                os.path.dirname(os.path.abspath(vcharon.__file__)), "__init__.py"))
            self.assertTrue(os.path.isfile(install.code_path()))

    def test_after_a_crash_only_a_binary(self):
        dog = install.Watchdog(self.path)
        os.utime(self.path, ns=(10 ** 18, 10 ** 18 + 2 * 10 ** 9))
        with mock.patch.object(client_env, "is_frozen", return_value=True):
            self.assertTrue(dog.after_crash())
        with mock.patch.object(client_env, "is_frozen", return_value=False):
            self.assertFalse(dog.after_crash())
        dog = install.Watchdog(self.path)
        with mock.patch.object(client_env, "is_frozen", return_value=True):
            self.assertFalse(dog.after_crash())


class ImportsAtStartTest(unittest.TestCase):
    def test_the_command_line_loads_every_module(self):
        # a long-running command imports nothing after its start: every client module it can need
        # is loaded with cli (DESIGN, "Running watchers"); helper runs only on the server, and
        # --update's own is loaded only for --update
        code = ("import json, os, sys\n"
                "import vcharon.cli\n"
                "root = os.path.dirname(vcharon.__file__)\n"
                "names = []\n"
                "for folder, dirs, files in os.walk(root):\n"
                "    dirs[:] = [d for d in dirs if d != '__pycache__']\n"
                "    for f in files:\n"
                "        if f.endswith('.py'):\n"
                "            rel = os.path.relpath(os.path.join(folder, f[:-3]), root)\n"
                "            parts = ['vcharon'] + rel.split(os.sep)\n"
                "            names.append('.'.join(parts[:-1] if parts[-1] == '__init__' "
                "else parts))\n"
                "print(json.dumps(sorted(n for n in names if n not in sys.modules)))\n")
        ran = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True,
                             timeout=60, check=False)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(json.loads(ran.stdout), ["vcharon.__main__", "vcharon.guide.__main__",
                                                  "vcharon.helper", "vcharon.update"])




if __name__ == "__main__":
    unittest.main()
