"""Watcher snapshots, entry marks and client lock helpers; client."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re

from .. import entries, fsops, platform, proto
from ..lock import Lock
from ..proto import VCharonError

# the saved snapshot's format: 2 since channels, whose entries it keeps
SNAPSHOT_VERSION = 2
# the hex digits of a heading's sha256 kept for the edit check
HEAD_HEX = 12
# how often a waiting watcher looks for a stop request, and the stop for the lock coming free:
# a watcher between rounds sees one within this
STOP_POLL = 0.5
# how many times take_lock opens the lock file again after it was deleted under it
LOCK_TRIES = 3

# A --once check needs a saved snapshot: without one its round would be a baseline, which takes
# what is there as seen and prints none of it, so an entry to the member would be lost for good.
# Join and create save one (first_look), so a missing one means a join or create by an older
# vcharon or one stopped early, or a snapshot that couldn't be saved or was removed: something
# may already have been missed, and the fix is ONCE_BAD_FIX's, read --to-me first.
ONCE_NO_SNAPSHOT = ("--once needs your watcher's saved snapshot: there is none for %s on this "
                    "machine (a join or create by an older vcharon or one stopped early, or a "
                    "snapshot that couldn't be saved or was removed)")
# A snapshot that is there but can't be used: a start would take a baseline in its place, and
# what came since the last look would never be printed, so the check refuses and points at it
ONCE_BAD_SNAPSHOT = "--once can't use your watcher's saved snapshot %s: %s"
ONCE_BAD_FIX = ("run vcharon read %s --to-me %s (what came to you may not all have been printed), "
                "then vcharon watch %s --until-change --max-minutes 1 %s (the one-minute check)")


def head_hash(text):
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:HEAD_HEX]


class Marks:
    """The entries told so far: per member folder, the numbers of its own IDs
    seen, every one up to low plus those in more; each ID's [file, heading hash], for the edit
    check (the file None for a head from an older snapshot, which kept the hash only: the
    first file seen with the ID then takes it); the hashes of the entries without an ID of their
    folder (loose), each told once; and the (ID, file) pairs noted as duplicates, kept for this
    run only."""

    def __init__(self, seen=None, heads=None, loose=(), renewed=None):
        self.seen = {f: [s["low"], set(s["more"])] for f, s in (seen or {}).items()}
        self.heads = {i: list(h) if isinstance(h, list) else [None, h]
                      for i, h in (heads or {}).items()}
        self.loose = set(loose)
        self.dups = set()
        # {folder: [the highest number seen of it, the numbers up to it read since]} for each
        # folder whose MEMBER.md #1 heading changed (renew): each of its entries up to that
        # number, read the first time since, is told when its heading differs from the one
        # seen, as a new member's; once all are read, the folder is as any other
        self.renewed = {f: [r["high"], set(r["done"])] for f, r in (renewed or {}).items()}
        # incremented on every change that affects doc() (dups is runtime-only)
        self.version = 0

    def raise_low(self, folder, n):
        """Every number of folder up to n taken as seen."""
        s = self.seen.get(folder)
        if s is None:
            if n <= 0:
                return
            s = self.seen[folder] = [0, set()]
        elif n <= s[0]:
            return
        s[0] = n
        s[1] = {k for k in s[1] if k > n}
        while s[0] + 1 in s[1]:
            s[0] += 1
            s[1].discard(s[0])
        self.version += 1

    def has(self, folder, n):
        s = self.seen.get(folder)
        return s is not None and (n <= s[0] or n in s[1])

    def add(self, folder, n):
        s = self.seen.get(folder)
        if s is None:
            if n <= 0:
                return
            s = self.seen[folder] = [0, set()]
        elif n <= s[0] or n in s[1]:
            return
        s[1].add(n)
        while s[0] + 1 in s[1]:
            s[0] += 1
            s[1].discard(s[0])
        self.version += 1

    def forget(self, folder):
        """Drops everything seen of folder's own entries: its numbers, its IDs' heads, its
        duplicate notes and its renewal. For a member folder gone from a scan that worked
        (removed as idle, or by hand): one that comes back starts again at #1."""
        changed = folder in self.seen or folder in self.renewed
        self.seen.pop(folder, None)
        self.renewed.pop(folder, None)
        for i in [i for i in self.heads if (entries.parse_id(i) or (None,))[0] == folder]:
            del self.heads[i]
            changed = True
        self.dups = {d for d in self.dups if d[1].partition("/")[0] != folder}
        if changed:
            self.version += 1

    def renew(self, folder):
        """folder's MEMBER.md holds a #1 with another heading than the one seen: a member of
        that name joined again (its folder removed and made again, or its MEMBER.md made
        again in place). Its numbers seen so far stay, but an entry among them whose heading
        isn't the one seen is new (renewed), not edited; one whose heading is the same stays
        seen, so an old entry kept in place isn't told twice."""
        s = self.seen.get(folder)
        high = max([s[0]] + list(s[1])) if s else 0
        if high:
            self.renewed[folder] = [high, set()]
            self.version += 1

    def is_renewed(self, folder, n):
        r = self.renewed.get(folder)
        return r is not None and n <= r[0] and n not in r[1]

    def settle(self, folder, n):
        """n of the renewed folder was read again, told as new or kept as seen: an edit of it
        later is an edit again."""
        r = self.renewed[folder]
        if n not in r[1]:
            r[1].add(n)
            self.version += 1
        if len(r[1]) >= r[0]:
            del self.renewed[folder]

    def set_head(self, entry_id, path, head):
        val = [path, head]
        if self.heads.get(entry_id) != val:
            self.heads[entry_id] = val
            self.version += 1

    def clear_head_path(self, entry_id):
        h = self.heads[entry_id]
        if h[0] is not None:
            h[0] = None
            self.version += 1

    def drop_head(self, entry_id):
        del self.heads[entry_id]
        self.version += 1

    def add_loose(self, key):
        if key not in self.loose:
            self.loose.add(key)
            self.version += 1

    def doc(self):
        return {"seen": {f: {"low": s[0], "more": sorted(s[1])}
                         for f, s in sorted(self.seen.items())},
                # a head whose file isn't known yet stays a bare hash, as it came
                "heads": {i: h if h[0] is not None else h[1]
                          for i, h in sorted(self.heads.items())},
                "loose": sorted(self.loose),
                # only when there is one: a snapshot without stays as before
                **({"renewed": {f: {"high": r[0], "done": sorted(r[1])}
                                for f, r in sorted(self.renewed.items())}}
                   if self.renewed else {})}


def marked(marks, folder, entry):
    """Whether marks (first_look's) take entry, read in folder's files, as seen: by its number
    when it is folder's own, else by the key read_entries keeps for an entry without an ID of
    its folder."""
    if entry.name == folder:
        return marks.has(folder, entry.number)
    return head_hash(folder + "/\0" + entry.heading) in marks.loose


def _root_key(root):
    return os.path.normcase(os.path.realpath(root))


def snapshot_path(root, me, job=None):
    """Where the saved snapshot lives: vcharon's state dir, one file per mailbox job on a client,
    one per writer and tree on the server."""
    if job is not None:
        name = "mailbox-watch-%s.json" % job
    else:
        # normcase(realpath), as the post lock: two spellings of one folder (a link, and on
        # Windows another case) get one lock, so exit 12 and leave's and close's lock checks see
        # every watcher of it. Keep the name: it is v0.1.0's, so a change would lose saved
        # snapshots, and a running watcher's lock.
        key = _root_key(root)
        digest = hashlib.sha256(os.fsencode(key)).hexdigest()[:12]
        name = "mailbox-watch-dir-%s-%s.json" % (me, digest)
    return os.path.join(platform.state_dir(), name)


def load_snapshot(path, root, me):
    """(files, saved, note, warnings, error, counted, marks, fix). files and saved are None
    when there is no usable snapshot; note is the line for one that's there but can't be used,
    else None; warnings the texts of the WARN lines shown; error the ERROR line shown last and
    still holding, or None; counted the keys (error_key) that woke --until-change in that
    failing streak; marks the entries told (Marks); fix the text of the fix line shown with
    error, or None. A snapshot without error, counted or fix has none."""
    nothing = [], None, [], None, None
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return (None, None, None) + nothing
    except OSError as e:
        return (None, None, "can't read it: %s" % proto.why(e)) + nothing
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return (None, None, "it isn't JSON") + nothing
    if not _snapshot_shape(doc):
        return (None, None, "it has another shape") + nothing
    # by the key snapshot_path names it with, not as typed: a restart under another spelling
    # of the same folder (a link, another case) goes on from it
    if _root_key(doc["root"]) != _root_key(root):
        return (None, None, "it is for %s" % doc["root"]) + nothing
    if doc["me"] != me:
        return (None, None, "it is for the member %s" % doc["me"]) + nothing
    return ({k: (v[0], v[1]) for k, v in doc["files"].items()}, doc["saved"], None,
            list(doc["warnings"]), doc.get("error"), list(doc.get("counted") or []),
            Marks(doc["seen"], doc["heads"], doc["loose"], doc.get("renewed")), doc.get("fix"))


_SNAPSHOT_KEYS = {"version", "root", "me", "saved", "files", "warnings", "seen", "heads",
                  "loose"}
# keys a snapshot may lack: "error" and "counted" are written only while a round fails, "fix"
# only while its error has one, "renewed" only while a folder is (Marks.renew)
_SNAPSHOT_OPTIONAL = {"error", "counted", "fix", "renewed"}
_HEX = re.compile(r"\A[0-9a-f]{%d}\Z" % HEAD_HEX)


def _strings(v):
    return isinstance(v, list) and all(isinstance(w, str) for w in v)


def _marks_shape(doc):
    seen, heads, loose = doc["seen"], doc["heads"], doc["loose"]
    if not (isinstance(seen, dict) and isinstance(heads, dict) and _strings(loose)):
        return False
    renewed = doc.get("renewed", {})
    if not isinstance(renewed, dict) or not all(
            isinstance(r, dict) and set(r) == {"high", "done"} and proto.is_id(r["high"])
            and isinstance(r["done"], list) and all(proto.is_id(n) for n in r["done"])
            for r in renewed.values()):
        return False
    for s in seen.values():
        if not (isinstance(s, dict) and set(s) == {"low", "more"} and proto.is_id(s["low"])
                and s["low"] >= 0 and isinstance(s["more"], list)
                and all(proto.is_id(n) and n > s["low"] for n in s["more"])):
            return False
    return (all(_head_shape(h) for h in heads.values())
            and all(_HEX.match(h) for h in loose))


def _head_shape(h):
    # [file, hash]; an older snapshot's bare hash is taken too (Marks)
    if isinstance(h, list) and len(h) == 2 and isinstance(h[0], str):
        h = h[1]
    return isinstance(h, str) and _HEX.match(h) is not None


def _snapshot_shape(doc):
    if not isinstance(doc, dict) or set(doc) - _SNAPSHOT_OPTIONAL != _SNAPSHOT_KEYS:
        return False
    # null and [] are what "absent" means
    if not (isinstance(doc.get("error"), (str, type(None)))
            and isinstance(doc.get("fix"), (str, type(None)))
            and (doc.get("counted") is None or _strings(doc["counted"]))):
        return False
    if not _strings(doc["warnings"]):
        return False
    if not (proto.is_id(doc["version"]) and doc["version"] == SNAPSHOT_VERSION):
        return False
    if not all(isinstance(doc[k], str) for k in ("root", "me", "saved")):
        return False
    files = doc["files"]
    if not isinstance(files, dict):
        return False
    return (all(isinstance(v, list) and len(v) == 2 and proto.is_id(v[0]) and proto.is_id(v[1])
                for v in files.values()) and _marks_shape(doc))


def snapshot_doc(root, me, files, saved, warns=(), error=None, counted=(), marks=None,
                 fix=None):
    """The snapshot's JSON object, as save_snapshot writes it."""
    doc = {"version": SNAPSHOT_VERSION, "root": root, "me": me, "saved": saved,
           "files": {k: [v[0], v[1]] for k, v in sorted(files.items())},
           "warnings": sorted(warns)}
    doc.update((marks if marks is not None else Marks()).doc())
    if error is not None:
        doc["error"] = error
        if fix is not None:
            doc["fix"] = fix
    if counted:
        doc["counted"] = sorted(counted)
    return doc


def save_snapshot(path, root, me, files, saved, warns=(), error=None, counted=(), marks=None,
                  fix=None):
    """Writes the snapshot atomically: a temp file in the same dir, then os.replace."""
    doc = snapshot_doc(root, me, files, saved, warns, error, counted, marks, fix)
    # ASCII escapes: a name that isn't valid UTF-8 (a surrogate escape on POSIX) comes back
    # the same
    fsops.atomic_write(path, json.dumps(doc).encode("ascii"),
                       prefix=os.path.basename(path) + ".")


def need_snapshot(state, root, me, channel, flags):
    """A --once check's refusal, before the lock (so a watcher holding it doesn't hide it) and
    again under it when the file changed, before a start could save a baseline over it, when
    the snapshot state was never saved, or is there but can't be used for root and me
    (load_snapshot's note). Returns load_snapshot's tuple when usable."""
    loaded = load_snapshot(state, root, me)
    files, _saved, note = loaded[:3]
    if files is not None:
        return loaded
    if note is None:
        raise VCharonError("config", ONCE_NO_SNAPSHOT % me,
                           ONCE_BAD_FIX % (channel, flags, channel, flags))
    raise VCharonError("config", ONCE_BAD_SNAPSHOT % (state, note),
                       ONCE_BAD_FIX % (channel, flags, channel, flags))


def take_lock(path):
    """The held lock on <snapshot>.lock, or None if another watcher holds it. vcharon's own
    lock: the OS drops it when the process dies (DESIGN, "Lock"). On POSIX, the lock is held on
    the file the path names once it is taken: leave and close delete the file while they hold
    it (drop_held), so one opened just before that would be a lock on a deleted
    file, while the next taker locks a new one. Such a lock is let go and the file opened
    again; still not the path's file after LOCK_TRIES opens, None. The lock taken, this
    process's PID goes into the file when it may (Lock.write_pid), for watch._locked's line to
    name."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    name = path + ".lock"
    for _ in range(LOCK_TRIES):
        lk = Lock.open(name)
        try:
            held_ = lk.try_acquire()
            if held_ and not _same_file(lk.fd, name):
                lk.release()
                continue
        except BaseException:
            lk.release()
            raise
        if not held_:
            lk.release()
            return None
        lk.write_pid()
        return lk
    return None


def _same_file(fd, path):
    """Whether the open fd is the file path names now. Windows can't delete an open file, so
    there it always is."""
    if fsops.WINDOWS:
        return True
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return False
    held_ = os.fstat(fd)
    return (st.st_dev, st.st_ino) == (held_.st_dev, held_.st_ino)


def held(path):
    """True if another process holds the lock file path; a missing file is no lock."""
    try:
        lk = Lock.open(path, create=False)
    except FileNotFoundError:
        return False
    except OSError as e:
        raise fsops.error(e, path)
    try:
        return not lk.try_acquire()
    finally:
        lk.release()


def drop_held(lk, path):
    """Deletes the lock file path, whose lock lk this process holds, and releases it; True if
    the file went. Best effort, never raising: the command is done either way. POSIX deletes it
    first, then releases: that doesn't keep everyone out, since a process that opened the file
    just before the delete takes the lock of the deleted file once it is released, while a
    later one makes and locks a new file at the path. Windows can't delete an open file, so it
    releases first, and a watcher opening it at that instant keeps it."""
    removed = False
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.unlink(path)
            removed = True
        lk.release()
    else:
        lk.release()
        with contextlib.suppress(OSError):
            os.unlink(path)
            removed = True
    return removed
