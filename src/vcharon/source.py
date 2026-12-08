"""The path source: a directory tree (DESIGN, "The path source"), on either end."""

from __future__ import annotations

import dataclasses
import errno
import hashlib
import os
import stat

from . import charter, fsops, pathrules, platform, proto
from .fsops import DIR, LINK, OTHER
from .plan import Plan, delete, good_mtime, put_dir, put_file
from .proto import VCharonError, is_id, quote

NAME_HINT = "rename it at the source"
LINKS_HINT = "remove them at the source"
# a directory below the root it can't list; a mailbox job swaps this one (sync._mailbox_hint),
# which tells it from ROOT_LIST_HINT by its text, so the two must differ
LIST_HINT = "fix its permissions at the source"
# the root itself, which no mailbox writer fixes
ROOT_LIST_HINT = "fix its permissions"
# a missing root; a channel section's down swaps it (membership.CHANNEL_GONE_HINT)
MISSING_HINT = "check the path"
# a sync gives every state_mismatch its own hint, which names the job
STATE_HINT = "check the target; then reset the job's state, and run it with --full"

_SOURCE_KEYS = frozenset(("path", "keep_name", "prune", "mailbox_me", "max_bytes", "max_files"))


@dataclasses.dataclass
class SourceConfig:
    """Typed configuration for PathSource, shared by client and server."""

    path: str
    keep_name: bool = False
    prune: bool = False
    mailbox_me: str | None = None
    max_bytes: int | None = None
    max_files: int | None = None

    def validate(self):
        if not isinstance(self.path, str) or not self.path:
            raise VCharonError("bad_options", "from.path: can't be empty", "fix from.path")
        if not isinstance(self.keep_name, bool):
            raise VCharonError("bad_options", "from.keep_name: must be yes or no",
                               "fix from.keep_name")
        if not isinstance(self.prune, bool):
            raise VCharonError("bad_options", "from.prune: must be yes or no", "fix from.prune")
        if self.mailbox_me is not None:
            if not isinstance(self.mailbox_me, str):
                raise VCharonError("bad_options", "from.mailbox_me: must be a string",
                                   "fix mailbox.me")
            problem = pathrules.writer_problem(self.mailbox_me)
            if problem:
                raise VCharonError("bad_options", "from.mailbox_me: %s" % problem,
                                   "fix mailbox.me")
            if self.keep_name:
                raise VCharonError("bad_options", "from.mailbox_me can't go with keep_name",
                                   "leave out keep_name")
        if (self.max_bytes is None) != (self.max_files is None):
            raise VCharonError("bad_options",
                               "from.max_bytes and from.max_files must be set together",
                               "set both limits, or neither")
        if self.max_bytes is not None:
            if not is_id(self.max_bytes) or self.max_bytes < 0:
                raise VCharonError("bad_options",
                                   "from.max_bytes: must be a whole number, 0 or more",
                                   "fix from.max_bytes")
            if not is_id(self.max_files) or self.max_files < 0:
                raise VCharonError("bad_options",
                                   "from.max_files: must be a whole number, 0 or more",
                                   "fix from.max_files")

    def to_json(self):
        return {"path": self.path, "keep_name": self.keep_name, "prune": self.prune,
                "mailbox_me": self.mailbox_me, "max_bytes": self.max_bytes,
                "max_files": self.max_files}

    @classmethod
    def from_json(cls, obj):
        """Parses and validates a SourceConfig from its wire JSON object."""
        if not isinstance(obj, dict) or "path" not in obj or not set(obj) <= _SOURCE_KEYS:
            raise VCharonError("protocol", "a malformed source config: %s" % quote(obj))
        path = obj["path"]
        keep_name = obj.get("keep_name", False)
        prune = obj.get("prune", False)
        mailbox_me = obj.get("mailbox_me")
        max_bytes = obj.get("max_bytes")
        max_files = obj.get("max_files")
        if (not isinstance(path, str) or not isinstance(keep_name, bool)
                or not isinstance(prune, bool)
                or (mailbox_me is not None and not isinstance(mailbox_me, str))
                or (max_bytes is not None and not is_id(max_bytes))
                or (max_files is not None and not is_id(max_files))):
            raise VCharonError("protocol", "a malformed source config: %s" % quote(obj))
        cfg = cls(path=path, keep_name=keep_name, prune=prune, mailbox_me=mailbox_me,
                  max_bytes=max_bytes, max_files=max_files)
        cfg.validate()
        return cfg


def _escaped(path):
    """A path whose name isn't valid UTF-8, with its bad bytes shown as \\xNN."""
    return os.fsencode(path).decode("utf-8", "backslashreplace")


def _changed(where):
    return VCharonError("vanished", "%s changed while it was being listed" % where, "run again")


def _walk_error(e, where, hint=LIST_HINT):
    """Listing or entering the directory at where failed. hint:
    for a directory it can't list, ROOT_LIST_HINT at the root."""
    if isinstance(e, VCharonError):
        # the handle's own refusals: the directory is now a link, or no directory at all
        if e.code in ("unsafe_path", "kind_change"):
            return _changed(where)
        return e
    if e.errno in (errno.EACCES, errno.EPERM):
        return VCharonError("permission", "can't list %s: %s" % (where, e.strerror or e), hint)
    if isinstance(e, FileNotFoundError) or e.errno in (errno.ENOTDIR, errno.ELOOP):
        return _changed(where)
    return fsops.error(e, where)


def _gone(shown):
    return VCharonError("vanished", "%s is gone, or isn't a regular file any more" % shown,
                        "it changed during the run; run again")


# What opening a planned file gives when something else is there now: a directory or a link
# on the way, or a socket (ENXIO on Linux, EOPNOTSUPP on macOS) or a device (ENODEV).
_GONE_ERRNOS = tuple(getattr(errno, name) for name in ("ENOTDIR", "ELOOP", "ENXIO",
                                                       "EOPNOTSUPP", "ENODEV")
                     if hasattr(errno, name))


def _read_error(e, shown):
    """What opening or reading the file shown as shown raised, as open() reports it."""
    if isinstance(e, VCharonError):
        if e.code in ("vanished", "unsafe_path", "kind_change"):
            return _gone(shown)
        return e
    if getattr(e, "winerror", None) in (32, 33):
        # another program has it open; Windows sets errno to EACCES for this too
        return fsops.error(e, shown)
    if isinstance(e, FileNotFoundError) or e.errno in _GONE_ERRNOS:
        return _gone(shown)
    if e.errno in (errno.EACCES, errno.EPERM):
        return VCharonError("permission", "%s: %s" % (shown, e.strerror or e),
                            "check its permissions at the source")
    return fsops.error(e, shown)


def _malformed(what):
    return VCharonError("state_mismatch", "the saved state is malformed: %s" % what, STATE_HINT)


def _sent_of(state):
    """The sent map of a saved state, {"sent": {path: "d" or [size, mtime, exec]}}, checked; {}
    means nothing was sent yet."""
    if not isinstance(state, dict):
        raise _malformed("it isn't an object")
    for key in state:
        if key != "sent":
            raise _malformed("an unknown key %s" % quote(key))
    sent = state.get("sent", {})
    if not isinstance(sent, dict):
        raise _malformed("sent isn't an object")
    for path, value in sent.items():
        if not isinstance(path, str) or not path:
            raise _malformed("sent has the path %s" % quote(path))
        # With prune it becomes a delete, so it must be a plan path (DESIGN, "Plans").
        try:
            pathrules.split(path)
        except VCharonError as e:
            raise _malformed("sent holds %s" % e.message)
        if value == "d":
            continue
        if not (isinstance(value, list) and len(value) == 3
                and isinstance(value[0], int) and not isinstance(value[0], bool)
                and value[0] >= 0 and not isinstance(value[1], bool) and good_mtime(value[1])
                and (value[2] is None or isinstance(value[2], bool))):
            raise _malformed("sent has %s for %s, not \"d\" or [size, mtime, exec]"
                             % (quote(value), pathrules.show(path)))
    return sent


def _partners(walked, puts, deletes):
    """The walk indexes to plan too, so that a receiver that folds names (Windows, macOS) sees
    what a full plan would show it: every walked path spelled differently from a planned put,
    a planned delete or a directory above one, that folds to the same under either OS's rule.
    Without them, README (sent, unchanged) and a new readme would pass its collision check and
    readme would replace README; a delete of a stale Foo.cpp would unlink the live foo.cpp."""
    osns = ("windows", "darwin")
    prefixes = set()
    for path in [walked[i].path for i in puts] + [e.path for e in deletes]:
        parts = path.split("/")
        for k in range(1, len(parts) + 1):
            prefixes.add("/".join(parts[:k]))
    # Folding goes part by part, so two paths fold alike only if their last names do. Only
    # those walked entries are folded in full: a whole big tree for every small run costs a
    # second and tens of MB.
    names = {(osn, pathrules.fold(q.rpartition("/")[2], osn)) for q in prefixes for osn in osns}
    index = {}
    for i, e in enumerate(walked):
        name = e.path.rpartition("/")[2]
        for osn in osns:
            if (osn, pathrules.fold(name, osn)) in names:
                index.setdefault((osn, pathrules.fold(e.path, osn)), []).append(i)
    planned = set(puts)
    found = set()
    for prefix in prefixes:
        for osn in osns:
            for i in index.get((osn, pathrules.fold(prefix, osn)), ()):
                if walked[i].path != prefix and i not in planned:
                    found.add(i)
    return found


def _value(e):
    """How sent records a put (DESIGN, "The path source")."""
    if e.kind == "dir":
        return "d"
    return [e.size, e.mtime, e.executable]


class PathSource:
    # Which directory handles to use: None is PathDir on Windows and FdDir elsewhere. Tests
    # set "path" to run the Windows code on POSIX.
    impl = None
    remote = False

    def __init__(self, ctx, config: SourceConfig):
        if ctx.end not in ("local", "remote"):
            raise VCharonError("internal", "unknown end %s" % quote(ctx.end))
        config.validate()
        self.ctx = ctx
        self.config = config
        self._planned = False
        self._entries = []
        # plan index -> the file's parts below the root handle
        self._files = {}
        self._root = None
        # [(name, handle)] from the root down to the directory open() used last
        self._chain = []
        # for state_after, once plan() ran with a state: sent after the mailbox drop, each
        # put's path -> its sent value, and the deletes' paths
        self._base = None
        self._values = {}
        self._deletes = set()
        # a mailbox's down: the writer's name, the names left out at the top this run (for
        # the log), and every name the walk met at the top, kept or left out
        self._me = config.mailbox_me
        self._strays = []
        self._top_names = set()
        # the folder limits (max_bytes, max_files), or None; with mailbox_me, each member
        # folder's totals [bytes, files] as the walk met them, and those left out for being
        # over the limits: {name: the note's clause}
        self._limits = None if config.max_bytes is None else (config.max_bytes, config.max_files)
        self._totals = {}
        self._over = {}

    def _handles(self):
        impl = self.impl or ("path" if fsops.WINDOWS else "fd")
        return fsops.FdDir if impl == "fd" else fsops.PathDir

    def _exec(self, st):
        # the owner's execute bit, as git does; a source on Windows leaves it out
        if self.ctx.os == "windows":
            return None
        return bool(st.st_mode & 0o100)

    # --- plan ---

    def plan(self, state, full=False):
        """state None (a one-off pull): everything, and no state back. A dict: only what changed
        since that state, and the new one (DESIGN, "The path source"). full: everything, each file
        with its sha256 (DESIGN, "Full syncs")."""
        if self._planned:
            raise VCharonError("internal", "plan() runs once per source")
        self._planned = True
        sent = None if state is None else _sent_of(state)
        ctx = self.ctx
        given = ctx.resolve(self.config.path, "from.path")
        abs_path = os.path.abspath(given)
        try:
            abs_path.encode("utf-8")
        except UnicodeEncodeError:
            # It would reach the identity and the plan's names.
            raise pathrules.refusal("unsafe_path", ["%s: the path isn't valid UTF-8"
                                                    % _escaped(abs_path)], NAME_HINT)
        # The name comes from the path as given. Only the top is ever followed.
        name = os.path.basename(abs_path)
        if fsops.WINDOWS:
            os_real = pathrules.win_long_path(
                os.path.realpath(pathrules.win_long_path(abs_path)))
            real = pathrules.win_display(os_real)
        else:
            real = os_real = os.path.realpath(abs_path)
        try:
            st = os.stat(os_real)
        except OSError as e:
            if isinstance(e, FileNotFoundError) or e.errno == errno.ENOTDIR:
                raise VCharonError("not_found", "%s doesn't exist" % given, MISSING_HINT)
            raise fsops.error(e, given)
        if fsops.kind(st) != DIR:
            raise pathrules.refusal("unsafe_path", ["%s isn't a directory" % given],
                                    "point from.path at a directory")
        try:
            entries, files, notes = self._plan_dir(real, name, abs_path, full)
            new_state = None
            if sent is not None:
                entries, files, new_state = self._since(sent, entries, files, full)
        except BaseException:
            self._close_root()
            raise
        self._entries = entries
        self._files = files
        identity = {"end": ctx.end}
        if ctx.end == "remote":
            identity["machine"] = platform.machine_id()
        identity["path"] = abs_path
        # kept for saved state/*.json identity compatibility
        identity["kind"] = "dir"
        return Plan(entries, identity=identity, state=new_state, notes=notes)

    def _open_root(self, path, where):
        # Neither the owner rule nor the device rule applies to a source.
        try:
            self._root = self._handles().open_root(path, same_device=False)
        except (OSError, VCharonError) as e:
            raise _walk_error(e, where, ROOT_LIST_HINT)
        return self._root

    def _plan_dir(self, real, name, abs_path, full):
        entries = []
        prefix = ()
        if self.config.keep_name:
            if not name:
                raise VCharonError("bad_options", "from.path: keep_name needs a directory with a "
                                   "name, and %s is a file system root" % abs_path,
                                   "name the directory to copy")
            prefix = (name,)
            entries.append(put_dir(name))
        root = self._open_root(real, abs_path)
        return self._walk(root, prefix, abs_path, entries, full)

    def _top_left_out(self, name, is_dir):
        """A mailbox's down plans, at the top of the tree, only the folders of the other writers: a
        directory whose name is a valid writer's name, not <me>'s (DESIGN, "Channel sections").
        Valid names are lowercase, so <me>'s folder in another case is left out too, and no two
        planned names can fold together on a client."""
        return not is_dir or name == self._me or pathrules.writer_problem(name) is not None

    def _scan(self, d, where, hint=LIST_HINT):
        """d's entries, sorted by name and last first, for pop()."""
        try:
            items = d.scan()
        except (OSError, VCharonError) as e:
            raise _walk_error(e, where, hint)
        items.sort(key=lambda item: item[0], reverse=True)
        return items

    def _hash(self, d, name, path):
        """(fstat, sha256) of the regular file name in d, read through the handle as open()
        reads it. The stat is of the same fd, taken before the
        bytes are read: a change while they're read then shows on the next run.
        FileNotFoundError propagates; any other failure maps as open() maps it."""
        shown = pathrules.show(path)
        try:
            reader = d.open_read(name)
        except FileNotFoundError:
            raise
        except (OSError, VCharonError) as e:
            raise _read_error(e, shown)
        tick = self.ctx.tick
        h = hashlib.sha256()
        try:
            try:
                st = os.fstat(reader.fileno())
            except OSError as e:
                raise _read_error(e, shown)
            while True:
                try:
                    data = reader.read(proto.CHUNK)
                except OSError as e:
                    raise _read_error(e, shown)
                if not data:
                    break
                h.update(data)
                tick()
        finally:
            reader.close()
        return st, h.hexdigest()

    def _walk(self, root, prefix, abs_path, entries, full):
        """The tree under root, depth first, each directory right before what it holds. One
        explicit stack, with one open handle per level. Returns (entries, {entry index: the
        file's parts below root}, notes)."""
        tick = self.ctx.tick
        files = {}
        bad_names = []
        links = []
        # (handle, entries left, its parts below the root)
        stack = [(root, self._scan(root, abs_path, ROOT_LIST_HINT), ())]
        try:
            while stack:
                d, items, here = stack[-1]
                if not items:
                    stack.pop()
                    if d is not root:
                        d.close()
                    continue
                name, st = items.pop()
                tick()
                parts = here + (name,)
                # vcharon's own stage dirs, in any case: never entered, counted or noted
                if name.casefold().startswith(pathrules.STAGE_PREFIX):
                    continue
                if not here:
                    self._top_names.add(name)
                if (self._me is not None and not here
                        and self._top_left_out(name, fsops.kind(st) == DIR)):
                    # left out, never deleted; listed in the log
                    if name != self._me:
                        self._strays.append(_escaped(name) + ("/" if fsops.kind(st) == DIR
                                                              else ""))
                    continue
                path = "/".join(prefix + parts)
                try:
                    name.encode("utf-8")
                except UnicodeEncodeError:
                    bad_names.append("%s: the name isn't valid UTF-8" % _escaped(path))
                    continue
                k = fsops.kind(st)
                if k in (LINK, OTHER):
                    links.append("%s: %s" % (pathrules.show(path), "a symlink" if k == LINK
                                             else "a special file"))
                    continue
                if k == DIR:
                    entries.append(put_dir(path))
                    where = os.path.join(abs_path, *parts)
                    try:
                        sub = d.enter(name, owner_rule=False)
                    except (OSError, VCharonError) as e:
                        raise _walk_error(e, where)
                    try:
                        stack.append((sub, self._scan(sub, where), parts))
                    except BaseException:
                        sub.close()
                        raise
                    continue
                top = parts[0] if self._me is not None else None
                digest = None
                over = self._would_be_over(top, st.st_size)
                # Once the plan is bound to fail on a name or a link, or to leave out the
                # file's folder (or refuse the source) for its size, reading more bytes for it
                # would only waste time.
                if full and not bad_names and not links and not over:
                    try:
                        st, digest = self._hash(d, name, path)
                    except FileNotFoundError:
                        # gone since the listing: left out, as when it goes before its stat
                        continue
                self._count(top, st.st_size)
                files[len(entries)] = parts
                entries.append(put_file(path, st.st_size, st.st_mtime, self._exec(st), digest))
        finally:
            for d, items, here in stack:
                if d is not root:
                    d.close()
        # Nothing is ever skipped silently (DESIGN, "The path source"); name problems come first.
        if bad_names:
            raise pathrules.refusal("unsafe_path", bad_names, NAME_HINT)
        if links:
            raise pathrules.refusal("unsafe_path", links, LINKS_HINT)
        if self._strays:
            # the log only: the console shows what a run did, as before
            self.ctx.log("left out at the top, not another writer's folder: %s"
                         % ", ".join(self._strays[:pathrules.MAX_LISTED])
                         + (" (and %d more)" % (len(self._strays) - pathrules.MAX_LISTED)
                            if len(self._strays) > pathrules.MAX_LISTED else ""))
        notes = []
        if self._limits is not None:
            entries, files = self._over_limits(entries, files, abs_path, notes)
        return entries, files, notes

    def _would_be_over(self, top, size):
        """Read-only quota pre-check: True if adding a file of size bytes would put top (or
        the whole source when top is None) over the limits."""
        if self._limits is None:
            return False
        total = self._totals.get(top)
        used_bytes, used_files = (total[0], total[1]) if total is not None else (0, 0)
        return used_bytes + size > self._limits[0] or used_files + 1 > self._limits[1]

    def _count(self, top, size):
        """Adds a file of size bytes to its member folder's totals (top), or to the whole
        source's (None). True once those are over the limits."""
        if self._limits is None:
            return False
        total = self._totals.setdefault(top, [0, 0])
        total[0] += size
        total[1] += 1
        return total[0] > self._limits[0] or total[1] > self._limits[1]

    def _over_limits(self, entries, files, abs_path, notes):
        """The walk's (entries, files) less each member folder over the limits, with a note
        each (mailbox_me); without mailbox_me, a source over them is refused: nothing is
        sent."""
        max_bytes, max_files = self._limits
        if self._me is None:
            size, n = self._totals.get(None, (0, 0))
            text = charter.over(size, n, max_bytes, max_files)
            if text is not None:
                raise VCharonError("too_big", "%s holds %s, so nothing was sent"
                                   % (abs_path, text),
                                   charter.folder_hint(abs_path, max_bytes, max_files))
            return entries, files
        for name in sorted(self._totals):
            size, n = self._totals[name]
            text = charter.over(size, n, max_bytes, max_files)
            if text is not None:
                self._over[name] = text
                notes.append(charter.skipped_note(name, text))
        if not self._over:
            return entries, files
        kept, kept_files = [], {}
        for i, e in enumerate(entries):
            if e.path.partition("/")[0] in self._over:
                continue
            if i in files:
                kept_files[len(kept)] = files[i]
            kept.append(e)
        return kept, kept_files

    # --- what changed since the saved state ---

    def _drop_left_out(self, sent, walked):
        """sent without the paths under a top-level name a mailbox's down leaves out
        (_top_dropped). These are never deleted (DESIGN, "The path source")."""
        if self._me is None:
            return dict(sent)
        kept = {}
        # top-level name -> dropped; sent paths share their tops
        tops = {}
        for path, value in sent.items():
            name = path.partition("/")[0]
            out = tops.get(name)
            if out is None:
                out = tops[name] = self._top_dropped(name, walked)
            if not out:
                kept[path] = value
        return kept

    def _top_dropped(self, name, walked):
        """Whether a mailbox's down drops the sent paths under the top-level name (never
        deleting them). Kept by the walk: no, it's another writer's folder. Met by the walk
        but left out: yes, whatever sent says, so a writer's folder the server turned into a
        symlink or a file deletes nothing here. Gone from the source: by its name (down sends
        only folders at the top)."""
        if name in walked:
            return False
        if name in self._top_names:
            return True
        return self._top_left_out(name, True)

    def _since(self, sent, walked, files, full):
        """The entries of a run with a state, their
        {index: parts} for open(), and the new state."""
        prune = self.config.prune
        found = {e.path: e for e in walked}
        # A member folder left out for its size keeps its sent entries as they are: none of
        # its paths is put, and none deleted (dropping them would make a file its writer
        # deletes while cleaning up never a delete here). Once it's back under the limits,
        # the next run plans it as usual.
        held = {}
        if self._over:
            held = {p: v for p, v in sent.items() if p.partition("/")[0] in self._over}
            sent = {p: v for p, v in sent.items() if p not in held}
        base = self._drop_left_out(sent, found)
        puts = [i for i, e in enumerate(walked) if full or base.get(e.path) != _value(e)]
        deletes = []
        if prune:
            for path in sorted(base):
                e = found.get(path)
                if e is None:
                    deletes.append(delete(path, why="gone from the source"))
                elif (base[path] == "d") != (e.kind == "dir"):
                    deletes.append(delete(path, why="replaced by a file" if e.kind == "file"
                                          else "replaced by a directory"))
        if (puts or deletes) and len(puts) < len(walked):
            partners = _partners(walked, puts, deletes)
            if partners:
                puts = sorted(set(puts) | partners)
        entries = [walked[i] for i in puts] + deletes
        new_files = {j: files[i] for j, i in enumerate(puts) if i in files}
        values = {walked[i].path: _value(walked[i]) for i in puts}
        new = dict(base)
        for e in deletes:
            del new[e.path]
        new.update(values)
        new.update(held)
        self._base = dict(base)
        self._base.update(held)
        self._values = values
        self._deletes = {e.path for e in deletes}
        return entries, new_files, {"sent": new}

    def state_after(self, written, deleted):
        """After a commit that failed partway: the old sent (after the mailbox drop), less the
        deletes the commit got through and the puts it didn't write, plus the written puts
        with the values the plan gave them. So the state never lists what the commit removed.
        An unwritten put goes because an earlier delete may have removed it (a fold partner's
        stale spelling, on a sink that folds names); but one whose own path is a delete the
        commit didn't reach (a kind change) keeps the old value: the old entry is still there,
        and the next run must delete it. None unless plan() had a state."""
        if self._base is None:
            return None
        done = set()
        for path in deleted:
            if path in self._deletes:
                done.add(path)
            else:
                self.ctx.log("state_after: %s isn't a delete of this plan; ignored"
                             % pathrules.show(path))
        wrote = set()
        for path in written:
            if path in self._values:
                wrote.add(path)
            else:
                self.ctx.log("state_after: %s isn't a put of this plan; ignored"
                             % pathrules.show(path))
        sent = {path: value for path, value in self._base.items() if path not in done}
        for path in self._values:
            if path not in wrote and (path not in self._deletes or path in done):
                sent.pop(path, None)
        for path in wrote:
            sent[path] = self._values[path]
        return {"sent": sent}

    # --- open ---

    def _dir(self, parts):
        """The directory at parts below the root, entered one part at a time and never
        through a link. The chain of handles stays open, so the next file shares what it can."""
        chain = self._chain
        keep = 0
        while keep < len(chain) and keep < len(parts) and chain[keep][0] == parts[keep]:
            keep += 1
        while len(chain) > keep:
            chain.pop()[1].close()
        d = chain[-1][1] if chain else self._root
        for name in parts[keep:]:
            d = d.enter(name, owner_rule=False)
            chain.append((name, d))
        return d

    def open(self, index):
        parts = self._files.get(index) if self._root is not None else None
        if parts is None:
            raise VCharonError("internal", "entry %s isn't a file put of this source's plan"
                               % quote(index))
        shown = pathrules.show(self._entries[index].path)
        try:
            return self._dir(parts[:-1]).open_read(parts[-1])
        except (OSError, VCharonError) as e:
            raise _read_error(e, shown)

    # --- doctor ---

    def doctor(self):
        """vcharon doctor: the path exists, and is a directory it can list. The top is
        followed, as plan() follows it. Only reads."""
        # every line names the path resolved, absolute: a ~ or a relative path as written
        # would name another home, or no folder, once the client prints it
        abs_path = os.path.abspath(self.ctx.resolve(self.config.path, "from.path"))
        os_path = pathrules.win_long_path(abs_path) if fsops.WINDOWS else abs_path
        try:
            st = os.stat(os_path)
        except OSError as e:
            if isinstance(e, FileNotFoundError) or e.errno == errno.ENOTDIR:
                return [("FAIL", "from.path %s doesn't exist" % abs_path, MISSING_HINT)]
            err = fsops.error(e, abs_path)
            return [("FAIL", err.message, err.hint)]
        if stat.S_ISDIR(st.st_mode):
            try:
                with os.scandir(os_path) as it:
                    next(it, None)
            except OSError as e:
                return [("FAIL", "can't list %s: %s" % (abs_path, e.strerror or e),
                         "check its permissions")]
            return [("ok", "from.path %s: a directory" % abs_path, None)]
        return [("FAIL", "from.path %s isn't a directory" % abs_path,
                 "point from.path at a directory")]

    # --- close ---

    def _close_root(self):
        root, self._root = self._root, None
        if root is not None:
            root.close()

    def close(self):
        while self._chain:
            self._chain.pop()[1].close()
        self._close_root()
