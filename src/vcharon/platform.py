"""OS name, state dir, tilde formatting, capabilities and facts about this machine, on both ends."""

from __future__ import annotations

import getpass
import hashlib
import ntpath
import os
import posixpath
import re
import sys

from . import pathrules, proc
from .proto import Hint, VCharonError

if os.name == "nt":
    # at start, not when the machine id is first read: a long-running command imports nothing
    # after it starts (DESIGN, "Running watchers")
    import winreg
else:
    winreg = None

MACHINE_ID = re.compile(r"\A[0-9a-f]{32}\Z")
# macOS's IOPlatformUUID and Windows' MachineGuid: a UUID, in either case
_UUID = re.compile(r"\A[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                   r"[0-9a-fA-F]{12}\Z")
_IOREG_UUID = re.compile(r'"IOPlatformUUID" = "([^"]*)"')
IOREG = "/usr/sbin/ioreg"
IOREG_TIMEOUT = 5


def os_name():
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def path_mod():
    # By os_name() rather than os.path, so each OS's paths can be tested on any OS.
    return ntpath if os_name() == "windows" else posixpath


def home():
    return os.path.expanduser("~")


def tilde(path):
    """path for a line an agent may quote into a channel: the home folder as ~ (~/... on POSIX,
    ~\\... on Windows), so the entry doesn't name the user; a path outside home unchanged.
    Display only: never for a path a command or a fix line uses."""
    mod = path_mod()
    seps = mod.sep + (mod.altsep or "")
    root = home().rstrip(seps)
    # a home that is a root or a drive would make every path "under" it
    if not mod.splitdrive(root)[1] or mod.normcase(path[:len(root)]) != mod.normcase(root):
        return path
    rest = path[len(root):]
    if not rest:
        return "~"
    return "~" + rest if rest[0] in seps else path


# where a path in a message may start, and what may follow the home in it: an absolute path
# starts the text or follows a space, a quote or an opening bracket (not a colon: host:/home/me
# is a server's path); the home ends at a separator, the text's end, a space or a closing mark
_BEFORE = r"(?<![^\s'\"`(\[<{=])"
_AFTER = r"(?=[%s]|\Z|[\s'\"`),;:\]>}])"


def tilde_text(text):
    """text, a line made from paths in many places (an error's message), with each path under
    the home in it as tilde() shows it; for a line an agent may quote into a channel. A name
    that only starts with the home's (/home/meg for /home/me) stays. So does a quoted path
    (pathrules.show, JSON) whose home text the quoting changed: a home holding a character
    shown escaped, and any Windows home, whose backslashes JSON doubles. Display only, as for
    tilde()."""
    return _home_as(text, path_mod(), home(), "~")


# A path under the server's home, in a line printed on the client: a bare ~ would read as the
# client's home. The word, never the host name or ssh alias, which a quoted line would carry
# into a channel.
SERVER_HOME = "server:~"


def server_tilde_text(text, server_home=None):
    """text with each path under the server's home as server:~ (server:~/...), as tilde_text()
    shows the home; display only. server_home: the server's home from its hello, a POSIX path
    (the client takes only a Linux server); None on the server itself, for its own home. The
    client's tilde_text() run after it finds no home text left to change, so call this one
    first."""
    if server_home is None:
        return _home_as(text, path_mod(), home(), SERVER_HOME)
    return _home_as(text, posixpath, server_home, SERVER_HOME)


def prose_hint(fmt, *paths):
    """fmt % paths as a fix line's text whose paths are prose ("check the owner and
    permissions of %s"), never a command's arguments: printed with each path as tilde() shows
    it, whole in the log and --json (proto.Hint); a value not under the home stays as it is.
    Raised on a server, it reaches the client whole: the wire carries the text, and this
    box's ~ would name the wrong home."""
    return Hint(fmt % paths, fmt % tuple(tilde(p) for p in paths))


def _home_as(text, mod, home_path, shown):
    seps = mod.sep + (mod.altsep or "")
    root = home_path.rstrip(seps)
    if not mod.splitdrive(root)[1]:
        return text
    sep = "[%s]" % re.escape(seps)
    # either separator, and any case, where the OS's paths allow them (normcase)
    spelled = sep.join(re.escape(part) for part in re.split(sep, root))
    flags = re.IGNORECASE if mod is ntpath else 0
    return re.sub(_BEFORE + spelled + _AFTER % re.escape(seps), shown, text, flags=flags)


def vcharon_home():
    value = os.environ.get("VCHARON_HOME")
    if not value:
        return None
    path = os.path.expanduser(value)
    # A relative folder would follow the current directory: records would land in whatever
    # checkout a command runs from, and a channel section's mailbox.local would be refused.
    # os_name() is this machine's OS outside tests; a test that declares another OS may give
    # either OS's form, so either is taken.
    if not (os.path.isabs(path) or path_mod().isabs(path)):
        example = "C:\\vc\\home" if os.name == "nt" else "/tmp/vc/home"
        # as typed: %r would double a Windows path's backslashes
        raise VCharonError("config", "VCHARON_HOME is '%s', not an absolute folder"
                           % pathrules.printable(value),
                           "set VCHARON_HOME to a full path, such as %s" % example)
    return path


def xdg(var, default):
    # The XDG spec says to ignore a relative value.
    value = os.environ.get(var)
    if value and posixpath.isabs(value):
        return value
    return posixpath.join(home(), default)


def windows_dir(var, default):
    return os.environ.get(var) or ntpath.join(home(), "AppData", default)


def state_dir():
    base = vcharon_home()
    if base:
        return path_mod().join(base, "state")
    osn = os_name()
    if osn == "windows":
        return ntpath.join(windows_dir("LOCALAPPDATA", "Local"), "vcharon", "state")
    if osn == "darwin":
        return posixpath.join(home(), "Library", "Application Support", "vcharon", "state")
    return posixpath.join(xdg("XDG_STATE_HOME", ".local/state"), "vcharon", "state")


def caps():
    """Client capabilities for plugins (DESIGN, "Plugin interface")."""
    osn = os_name()
    if osn == "windows":
        desktop = True
    elif osn == "darwin":
        desktop = not os.environ.get("SSH_CONNECTION")
    else:
        desktop = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return {"desktop": desktop}


def _ioreg_uuid():
    """macOS: IOPlatformUUID, as ioreg prints it; None if it prints none."""
    ran = proc.run([IOREG, "-rd1", "-c", "IOPlatformExpertDevice"], IOREG_TIMEOUT)
    if ran.rc != 0:
        return None
    found = _IOREG_UUID.search(ran.out.decode("ascii", "replace"))
    return found.group(1) if found else None


def _machine_guid():
    """Windows: MachineGuid under HKLM\\SOFTWARE\\Microsoft\\Cryptography; None if it isn't a
    string. Elsewhere winreg is None, and this raises."""
    # the 64-bit view, so a 32-bit Python reads the same value as a 64-bit one
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        value, kind = winreg.QueryValueEx(key, "MachineGuid")
    return value if kind == winreg.REG_SZ and isinstance(value, str) else None


def _hashed(uuid):
    """A device id as vcharon keeps it: records and job state store the id, so never the
    OS's own id; 32 hex digits, as /etc/machine-id has."""
    return hashlib.sha256(("vcharon:" + uuid.lower()).encode("ascii")).hexdigest()[:32]


def machine_id(paths=("/etc/machine-id", "/var/lib/dbus/machine-id"), ioreg=_ioreg_uuid,
               machine_guid=_machine_guid):
    """This machine's id, which ties state to the actual server; None if it has none. Where
    the files are missing, macOS's IOPlatformUUID or Windows' MachineGuid, hashed. ioreg and
    machine_guid: the readers of those (test seams)."""
    test_id = os.environ.get("VCHARON_TEST_MACHINE_ID")
    if test_id:
        return test_id
    for path in paths:
        try:
            with open(path, "rb") as f:
                text = f.read(4096).decode("ascii", "replace").strip()
        except OSError:
            continue
        if MACHINE_ID.match(text):
            return text
    reader = {"darwin": ioreg, "windows": machine_guid}.get(os_name())
    if reader is None:
        return None
    try:
        uuid = reader()
    except Exception:  # noqa: BLE001
        # no ioreg, no winreg, a timeout, a key that isn't there: no id, as on a Linux box
        # without the files
        return None
    if not isinstance(uuid, str) or not _UUID.match(uuid):
        return None
    return _hashed(uuid)


OS_RELEASE = ("/etc/os-release", "/usr/lib/os-release")


def os_release(paths=OS_RELEASE):
    """{"PRETTY_NAME", "ID", "VERSION_ID"} from os-release, each None when missing or empty;
    None when no file can be read. The first file that exists is the one that counts
    (os-release(5))."""
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read(65536).splitlines()
        except OSError:
            continue
        out = dict.fromkeys(("PRETTY_NAME", "ID", "VERSION_ID"))
        for line in lines:
            key, sep, value = line.partition("=")
            key = key.strip()
            if sep and key in out and out[key] is None:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                out[key] = value or None
        return out
    return None


def user():
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return ""


def python_version():
    return "%d.%d.%d" % sys.version_info[:3]
