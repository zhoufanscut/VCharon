"""Plan types, their JSON form, Ctx and doctor check codecs (DESIGN, "Plans"), on both ends."""

from __future__ import annotations

import contextlib
import dataclasses
import math
import ntpath
import os
import posixpath
import re

from . import pathrules, platform
from .proto import VCharonError, is_id, quote

# the levels of a doctor check (DESIGN, "Command line")
DOCTOR_LEVELS = ("ok", "warn", "FAIL")


def _no_tick():
    pass


class Ctx:
    """What a source or sink knows about its end (DESIGN, "Source and sink interface")."""

    def __init__(self, end, log=None, tick=None, home=None, osn=None):
        # end: "local" or "remote"; the rest default to this machine
        self.end = end
        self.os = osn or platform.os_name()
        self.home = home or platform.home()
        self._log = log
        self._tick = tick or _no_tick

    def log(self, msg):
        """Never raises: logging never fails a run."""
        if self._log is None:
            return
        with contextlib.suppress(Exception):
            self._log(msg)

    def tick(self):
        self._tick()

    def _resep(self, path):
        """path with this end's own separators: on a Windows end "a/b" is "a\\b". On any other
        end it's unchanged, where / is the only separator and \\ is part of a name."""
        return path.replace("/", "\\") if self.os == "windows" else path

    def resolve(self, path, where):
        """path with ~ expanded, as an absolute path, by the rules of this end (DESIGN,
        "Source and sink interface"): that end's path module, and that end's home. A relative
        path is relative to the home on the remote end; on the local end it's refused, since a
        command's current directory is unpredictable. The process's current directory is never
        used."""
        mod = ntpath if self.os == "windows" else posixpath
        seps = "/\\" if self.os == "windows" else "/"
        if path == "~":
            path = self.home
        elif path[:1] == "~" and path[1:2] and path[1:2] in seps:
            rest = path[2:].lstrip(seps)
            path = mod.join(self.home, self._resep(rest)) if rest else mod.join(self.home, "")
        elif path.startswith("~") and self.os == platform.os_name():
            # "~user": only this machine's user database can answer for another user, and only
            # with this machine's own paths. For another OS's end the text stays a name relative
            # to that end's home, as it does here for a user that doesn't exist.
            path = os.path.expanduser(self._resep(path))
        if pathrules.is_absolute(path, self.os):
            return path
        if self.end == "remote":
            return mod.join(self.home, self._resep(path))
        raise VCharonError("bad_options", "%s: must be an absolute path or start with ~" % where,
                           "fix %s" % where)


def checks_to_json(checks):
    """source.doctor / sink.doctor result on the wire."""
    return {"checks": [[level, message, hint] for level, message, hint in checks]}


def checks_from_json(obj, fn="doctor"):
    """The checks of a source.doctor or sink.doctor result; anything else is protocol."""
    checks = obj.get("checks") if isinstance(obj, dict) and set(obj) == {"checks"} else None
    good = isinstance(checks, list) and all(
        isinstance(c, list) and len(c) == 3 and isinstance(c[0], str) and c[0] in DOCTOR_LEVELS
        and isinstance(c[1], str) and (c[2] is None or isinstance(c[2], str))
        for c in checks)
    if not good:
        raise VCharonError("protocol", "a malformed %s result: %s" % (fn, quote(obj)))
    return [(c[0], c[1], c[2]) for c in checks]


@dataclasses.dataclass
class Entry:
    """One step of a plan. kind, size, mtime and executable are for puts; why for deletes.
    executable is JSON "exec"; None means the source left it out (a source on Windows), so the
    execute bits stay as they are. sha256 is for file puts in a --full run: 64 lowercase hex
    digits, or None."""

    op: str
    path: str
    kind: str = ""
    size: int = 0
    mtime: float = 0.0
    executable: bool | None = None
    why: str = ""
    sha256: str | None = None


@dataclasses.dataclass
class Plan:
    entries: list
    identity: dict | None = None
    state: dict | None = None
    notes: list = dataclasses.field(default_factory=list)


def put_file(path, size, mtime, executable=None, sha256=None):
    return Entry("put", path, kind="file", size=size, mtime=mtime, executable=executable,
                 sha256=sha256)


def put_dir(path):
    return Entry("put", path, kind="dir")


def delete(path, why=""):
    return Entry("delete", path, why=why)


def to_json(plan):
    entries = []
    for e in plan.entries:
        if e.op == "put" and e.kind == "file":
            obj = {"op": "put", "path": e.path, "kind": "file", "size": e.size,
                   "mtime": e.mtime}
            if e.executable is not None:
                obj["exec"] = e.executable
            if e.sha256 is not None:
                obj["sha256"] = e.sha256
        elif e.op == "put":
            obj = {"op": "put", "path": e.path, "kind": e.kind}
        else:
            obj = {"op": "delete", "path": e.path}
            if e.why:
                obj["why"] = e.why
        entries.append(obj)
    return {"entries": entries, "identity": plan.identity, "state": plan.state,
            "notes": list(plan.notes)}


def _bad(what):
    return VCharonError("protocol", "a malformed plan: %s" % what)


_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")


def good_sha256(value):
    return isinstance(value, str) and _SHA256.match(value) is not None


# Seconds either side of 1970 an mtime may be: about 3,000 years, far inside what
# round(mtime * 1e9) and the OS can take.
MAX_MTIME = 1e11


def good_mtime(value):
    if not (is_id(value) or isinstance(value, float)):
        return False
    try:
        # an int like 10**400 overflows a float
        return math.isfinite(value) and abs(value) <= MAX_MTIME
    except OverflowError:
        return False


def _keys(obj, i, required, optional=()):
    missing = [k for k in required if k not in obj]
    if missing:
        raise _bad("entry %d has no %s" % (i, ", ".join(missing)))
    extra = sorted(set(obj) - set(required) - set(optional))
    if extra:
        raise _bad("entry %d has unknown keys: %s" % (i, quote(extra)))


def _entry(obj, i):
    if not isinstance(obj, dict):
        raise _bad("entry %d isn't an object: %s" % (i, quote(obj)))
    op = obj.get("op")
    if op == "put":
        kind = obj.get("kind")
        if kind == "file":
            _keys(obj, i, ("op", "path", "kind", "size", "mtime"), ("exec", "sha256"))
        elif kind == "dir":
            _keys(obj, i, ("op", "path", "kind"))
        else:
            raise _bad("entry %d has an unknown kind %s" % (i, quote(kind)))
    elif op == "delete":
        _keys(obj, i, ("op", "path"), ("why",))
    else:
        raise _bad("entry %d has an unknown op %s" % (i, quote(op)))
    path = obj["path"]
    if not isinstance(path, str):
        raise _bad("entry %d has a path that isn't a string: %s" % (i, quote(path)))
    if op == "delete":
        why = obj.get("why", "")
        if not isinstance(why, str):
            raise _bad("entry %d has a why that isn't a string" % i)
        return Entry("delete", path, why=why)
    if kind == "dir":
        return Entry("put", path, kind="dir")
    size, mtime, executable = obj["size"], obj["mtime"], obj.get("exec")
    sha256 = obj.get("sha256")
    if not is_id(size) or size < 0:
        raise _bad("entry %d has a bad size %s" % (i, quote(size)))
    if not good_mtime(mtime):
        raise _bad("entry %d has a bad mtime %s" % (i, quote(mtime)))
    if "exec" in obj and not isinstance(executable, bool):
        raise _bad("entry %d has an exec that isn't true or false" % i)
    if "sha256" in obj and not good_sha256(sha256):
        raise _bad("entry %d has a bad sha256 %s" % (i, quote(sha256)))
    return Entry("put", path, kind="file", size=size, mtime=mtime, executable=executable,
                 sha256=sha256)


def from_json(obj):
    """A Plan from its JSON form. Checks the structure only; the path text is pathrules' job."""
    if not isinstance(obj, dict):
        raise _bad("not an object: %s" % quote(obj))
    extra = sorted(set(obj) - {"entries", "identity", "state", "notes"})
    if extra:
        raise _bad("unknown keys: %s" % quote(extra))
    if not isinstance(obj.get("entries"), list):
        raise _bad("entries is missing or isn't a list")
    identity = obj.get("identity")
    state = obj.get("state")
    notes = obj.get("notes", [])
    if not isinstance(identity, (dict, type(None))):
        raise _bad("identity isn't an object or null")
    if not isinstance(state, (dict, type(None))):
        raise _bad("state isn't an object or null")
    if not isinstance(notes, list) or not all(isinstance(n, str) for n in notes):
        raise _bad("notes isn't a list of strings")
    entries = [_entry(e, i) for i, e in enumerate(obj["entries"])]
    return Plan(entries, identity=identity, state=state, notes=list(notes))
