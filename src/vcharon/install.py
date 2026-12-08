"""How this vcharon was installed, and whether its code changed under a long-running command
(DESIGN, "Self-update" and "Running watchers"); client.

Kept apart from update.py, which only vcharon --update imports: this module is light, and
every command imports it (doctor's install line, the watchers' check, the start-up sweep of
a Windows binary's old copies)."""

from __future__ import annotations

import dataclasses
import os
import sys
import threading

from . import client_env, platform

# Imported at start, as everything a long-running command needs (DESIGN, "Running watchers"):
# the Windows calls that watch a binary's parent process.
if sys.platform == "win32":
    import _winapi
else:
    _winapi = None

# Distribution is GitHub only. The same repo is named in install.sh and install.ps1; the
# three change together.
REPO = "zhoufanscut/VCharon"
RELEASES_URL = "https://github.com/%s/releases" % REPO
GIT_SPEC = "git+https://github.com/%s" % REPO
INSTALL_SH = "curl -fsSL https://raw.githubusercontent.com/%s/main/install.sh | sh" % REPO
INSTALL_PS1 = "irm https://raw.githubusercontent.com/%s/main/install.ps1 | iex" % REPO
# What a Windows update renames the running binary to: <name>.old-<unix time>. A running .exe
# can't be replaced or deleted, but it can be renamed; the copy is deleted at a later start.
OLD_MARK = ".old-"
# A long-running command's exit code, and the watcher's line, when vcharon changed under it.
EXIT_UPDATED = 14
# ... and when the one-file binary's bootloader that started it is gone (killed with SIGKILL,
# say): no one can stop this process any more, so it ends itself.
EXIT_ORPHANED = 15
# OpenProcess's right to wait on a process
SYNCHRONIZE = 0x00100000
# How long a Windows binary that lost its bootloader gives its log line and EXIT orphaned
# before it exits anyway: a full pipe that no one reads would hold that write for good.
ORPHAN_WRITE_WAIT = 2


@dataclasses.dataclass(frozen=True)
class Install:
    """Where this vcharon lives and who owns it. kind: "binary" (a PyInstaller one-file
    binary, the one kind vcharon --update replaces), "pipx", "uv", "pip" (any other Python
    environment) or "source" (a checkout, installed editable). path: the file --update would
    replace (binary) or the checkout's root (source); None for the others."""

    kind: str
    path: str | None = None

    @property
    def self_updatable(self):
        return self.kind == "binary"

    def command_for(self, tag):
        """The command that updates this install to tag. Pinned to the tag: pipx and pip
        given a git spec without one resolve the default branch, which may not be the release
        just reported, and pip may call an unchanged version satisfied."""
        spec = '"%s@%s"' % (GIT_SPEC, tag)
        if self.kind == "pipx":
            return "pipx install --force %s" % spec
        if self.kind == "uv":
            return "uv tool install --force %s" % spec
        if self.kind == "source":
            # quoted: a checkout path with a space would become two arguments
            root = client_env.quote_command([self.path or "."])
            return "git -C %s fetch --tags && git -C %s checkout %s" % (root, root, tag)
        if self.kind == "binary":
            return "vcharon --update"
        return "%s -m pip install --upgrade %s" % (client_env.quote_command([sys.executable]),
                                                   spec)


def detect():
    """The running vcharon's Install. Never raises: a layout it can't name is "pip", whose
    command (this Python's pip) is right for any environment."""
    # PyInstaller sets both sys.frozen and sys._MEIPASS; sys.executable is then the binary
    # itself. frozen alone is set by other freezers and embedders too, and what --update does
    # with a "binary" is replace sys.executable: taking a real interpreter for it would
    # overwrite that. realpath: a symlinked ~/.local/bin/vcharon updates the real file.
    if client_env.is_frozen():
        return Install("binary", os.path.realpath(sys.executable))
    # a checkout first: one installed editable into any environment (a pipx or uv one too) is
    # updated with git, not by reinstalling the environment
    root = source_checkout()
    if root is not None:
        return Install("source", root)
    prefix_parts = os.path.realpath(sys.prefix).split(os.sep)
    # pipx's venvs are $PIPX_HOME/venvs/<name>, under ~/.local/pipx or ~/.local/share/pipx
    if "pipx" in prefix_parts:
        return Install("pipx")
    # uv tool install's …/uv/tools/<name>, and a uvx run's …/uv/archive-v0/<hash>; uv's
    # environments often have no pip, so "pip" would print a command that can't run
    if "uv" in prefix_parts:
        return Install("uv")
    return Install("pip")


def source_checkout():
    """The repo's root when this vcharon runs from a checkout (pip install -e .): the package
    in <root>/src/vcharon, with pyproject.toml and .git beside src; else None."""
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    if os.path.basename(os.path.dirname(here)) != "src":
        return None
    if (os.path.isfile(os.path.join(root, "pyproject.toml"))
            and os.path.exists(os.path.join(root, ".git"))):
        return root
    return None


def code_path():
    """The file whose change means vcharon was replaced under a running process: a binary's
    own file, or the package's __init__.py (pipx install --force and pip rewrite it)."""
    if client_env.is_frozen():
        return sys.executable
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "__init__.py")


def identity(path):
    """(size, modification time in ns, file id) of path, following links; None when it can't
    be read (a swap under way, a folder removed). os.stat's st_ino is the file id on Windows
    too."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns, st.st_ino


class Watchdog:
    """A long-running command's check that its code is the one it started with (DESIGN,
    "Running watchers"): its identity at start, compared again at the top of each round, and
    after an unexpected exception in a binary."""

    def __init__(self, path=None, parent=None):
        self.path = code_path() if path is None else path
        self.start = identity(self.path)
        # only in a binary: there, the process that started this one is the bootloader. parent:
        # the one exit_with_parent took at start, so its handle is opened once
        if parent is None and client_env.is_frozen():
            parent = Parent()
        self.parent = parent

    def changed(self):
        """Whether the code's file is another one now, or gone."""
        return identity(self.path) != self.start

    def orphaned(self):
        """Whether a binary's bootloader parent is gone. A one-file binary runs as two
        processes, the bootloader and its Python child; a signal the bootloader can't catch
        (SIGKILL; TerminateProcess) ends it alone, and the child would run on, holding its
        locks, with no one left to stop it."""
        # a parent followed by exit_with_parent's thread is that thread's to report: both
        # would print EXIT orphaned for one death
        return (self.parent is not None and not self.parent.followed
                and self.parent.gone())

    def after_crash(self):
        """Whether an unexpected exception may come from an update: a one-file binary reads
        its code from its own file, by path, at each first-time import, so after a swap that
        read gets the new file at the old offsets (an ImportError, a zlib error, bad marshal
        data). Only a binary: an installed package's files are whole files either way."""
        return client_env.is_frozen() and self.changed()


class Parent:
    """This process's parent, as it was at start, and whether it has gone since. POSIX: the
    parent pid changes when the parent dies (the child is taken by init or a subreaper), so it
    is compared with the one at start, never with 1. Windows: a handle opened at start, which
    is signalled once the parent ends; without one (OpenProcess refused), never gone.

    It takes the parent for this binary's own bootloader. A binary started with its launcher's
    _PYI_* environment and no PYINSTALLER_RESET_ENVIRONMENT runs without a bootloader of its
    own, and would take the launcher for it. So every place vcharon starts itself sets the
    reset (client_env.child_env) or strips _PYI_* (update.child_env); a test holds the list.

    Tests fake it with a class Parent of their own (grep tests for "class Parent"): an attribute
    this module starts to read goes there too."""

    def __init__(self):
        self.pid = os.getppid()
        self.handle = None
        # whether follow's thread is waiting on the handle; it then owns the exit
        self.followed = False
        if platform.os_name() == "windows" and _winapi is not None:
            try:
                self.handle = _winapi.OpenProcess(SYNCHRONIZE, False, self.pid)
            except OSError:
                self.handle = None

    def gone(self):
        if platform.os_name() == "windows":
            if self.handle is None:
                return False
            return _winapi.WaitForSingleObject(self.handle, 0) == _winapi.WAIT_OBJECT_0
        return os.getppid() != self.pid


def exit_with_parent(on_gone):
    """In a Windows binary, ends this process as soon as its bootloader is gone (DESIGN,
    "Running watchers"): TerminateProcess on the bootloader, from vcharon's own kill of a sync
    child or from outside, ends it alone, and this process would run on holding its locks.
    The check at the top of a watcher's rounds comes too late for that, and a plain sync has
    none. on_gone(parent) runs in the thread before the exit. Returns the Parent, for the
    Watchdog to reuse; without a handle (OpenProcess refused) nothing is started, and the
    watchers' check stays. The caller checks that this is a Windows binary."""
    parent = Parent()
    if parent.handle is not None:
        # the Parent goes to on_gone itself: the caller may not have stored it yet when the
        # bootloader is already gone
        follow(parent, lambda: on_gone(parent))
    return parent


def follow(parent, on_gone):
    """Starts a daemon thread that waits on parent's handle. Once it is signalled: on_gone()
    (the log line; EXIT orphaned in watch and sync --repeat), then exit 15 with os._exit (a
    thread's sys.exit would end only the thread); and since on_gone's write to a full pipe could
    block, a timer exits after ORPHAN_WRITE_WAIT whatever it does. The OS drops the locks, as
    for any kill. The wait doesn't hold the GIL. At a normal exit the bootloader is still
    there, so the thread is still waiting and ends with the process. While the thread waits,
    parent.followed is set and the Watchdog leaves the exit to it; a wait that fails clears it,
    so the round's check takes over again. Returns the thread."""
    def wait():
        try:
            signalled = (_winapi.WaitForSingleObject(parent.handle, _winapi.INFINITE)
                         == _winapi.WAIT_OBJECT_0)
        except OSError:
            signalled = False
        if not signalled:
            parent.followed = False
            return
        timer = threading.Timer(ORPHAN_WRITE_WAIT, _exit, (EXIT_ORPHANED,))
        timer.daemon = True
        timer.start()
        try:
            on_gone()
        finally:
            _exit(EXIT_ORPHANED)

    parent.followed = True
    thread = threading.Thread(target=wait, name="bootloader-watch", daemon=True)
    thread.start()
    return thread


def _exit(code):
    """os._exit: the process ends at once, with no cleanup, as a kill would end it."""
    os._exit(code)


def sweep_old(executable=None):
    """Deletes each <binary>.old-* next to the running binary that it can, as every start of
    a Windows binary does: those are what earlier updates renamed the running binary to. One
    still running can't be deleted, and is left for a later start."""
    path = os.path.realpath(executable or sys.executable)
    folder, name = os.path.split(path)
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for one in names:
        if one.startswith(name + OLD_MARK):
            try:
                os.remove(os.path.join(folder, one))
            except OSError:
                pass
