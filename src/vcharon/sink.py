"""The dir sink: apply a plan under a directory (DESIGN, "The dir sink"), on either end."""

from __future__ import annotations

import dataclasses
import os

from . import fsops, pathrules, platform, stage
from .plan import Plan
from .proto import VCharonError, is_id, quote

# the doctor's own copy, so a test can run its Windows row on any OS
WINDOWS = fsops.WINDOWS

_SINK_KEYS = frozenset(("path", "create", "max_deletes"))


@dataclasses.dataclass
class SinkConfig:
    """Typed configuration for DirSink, shared by client and server."""

    path: str
    create: bool = False
    max_deletes: int = 500

    def validate(self):
        if not isinstance(self.path, str) or not self.path:
            raise VCharonError("bad_options", "to.path: can't be empty", "fix to.path")
        if not isinstance(self.create, bool):
            raise VCharonError("bad_options", "to.create: must be yes or no", "fix to.create")
        if not is_id(self.max_deletes) or self.max_deletes < 0:
            raise VCharonError("bad_options",
                               "to.max_deletes: must be a whole number, 0 or more",
                               "fix to.max_deletes")

    def to_json(self):
        return {"path": self.path, "create": self.create, "max_deletes": self.max_deletes}

    @classmethod
    def from_json(cls, obj):
        """Parses and validates a SinkConfig from its wire JSON object."""
        if not isinstance(obj, dict) or "path" not in obj or not set(obj) <= _SINK_KEYS:
            raise VCharonError("protocol", "a malformed sink config: %s" % quote(obj))
        path = obj["path"]
        create = obj.get("create", False)
        max_deletes = obj.get("max_deletes", 500)
        if not isinstance(path, str) or not isinstance(create, bool) or not is_id(max_deletes):
            raise VCharonError("protocol", "a malformed sink config: %s" % quote(obj))
        cfg = cls(path=path, create=create, max_deletes=max_deletes)
        cfg.validate()
        return cfg


class DirSink:
    """Applies a plan under a directory through one stage.Stager. Before check(), abort() and
    close() do nothing (the engine may abort a sink whose source failed to plan)."""

    remote = False

    def __init__(self, ctx, config: SinkConfig):
        if ctx.end not in ("local", "remote"):
            raise VCharonError("internal", "unknown end %s" % quote(ctx.end))
        config.validate()
        self.ctx = ctx
        self.config = config
        self._done = stage.Done([], 0, [])
        self.stager = None

    @property
    def done(self):
        """A stage.Done of what the commit did so far: read it after a failed commit."""
        if self.stager is None:
            return self._done
        return self.stager.done

    def _need_stager(self, what):
        if self.stager is None:
            raise VCharonError("internal", "%s() came before check()" % what)

    def check(self, plan):
        if self.stager is not None:
            raise VCharonError("internal", "check() runs once per sink")
        root = self.ctx.resolve(self.config.path, "to.path")
        self.stager = stage.Stager(root, create=self.config.create,
                                   max_deletes=self.config.max_deletes,
                                   tick=self.ctx.tick, log=self.ctx.log)
        return self.stager.check(plan)

    def stage(self, index, reader):
        self._need_stager("stage")
        self.stager.stage(index, reader)

    def commit(self):
        self._need_stager("commit")
        return self.stager.commit()

    def abort(self):
        if self.stager is not None:
            self.stager.abort()

    def close(self):
        if self.stager is not None:
            self.stager.close()

    def doctor(self):
        """vcharon doctor: the Stager's own root checks on an empty plan (symlinks on the way,
        the owner rule, create), then that the root is writable (not on Windows). Only reads:
        an empty plan never creates the root or a stage dir."""
        try:
            checked = self.check(Plan([]))
        except VCharonError as e:
            return [("FAIL", e.message, e.hint)]
        root = checked.root
        ok_text = ("to.path %s: a directory (write access isn't checked on Windows)" % root
                   if WINDOWS else "to.path %s: a directory you can write" % root)
        return [root_check(root, ok_text,
                           "to.path %s doesn't exist yet; the first run creates it" % root)]


def root_check(root, ok_text, missing_text):
    """The doctor check of a checked root: writable, or missing (so create is on) under an
    ancestor the first run can create it in. On Windows os.access ignores ACLs, so it could
    pass a root the run then can't write in, and a real write would break the rule that doctor
    only reads: there the access isn't checked, and ok_text says so."""
    if WINDOWS:
        os_root = pathrules.win_long_path(root)
        return ("ok", ok_text if os.path.isdir(os_root) else missing_text, None)
    if os.path.isdir(root):
        if os.access(root, os.W_OK | os.X_OK):
            return ("ok", ok_text, None)
        return ("FAIL", "you can't write in %s" % root, "fix its permissions")
    # the nearest existing ancestor; the Stager's check found it's a directory
    up = root
    while not os.path.exists(up):
        parent = os.path.dirname(up)
        if parent == up:
            break
        up = parent
    if not os.access(up, os.W_OK | os.X_OK):
        return ("FAIL", "can't create %s: you can't write in %s" % (root, up),
                platform.prose_hint("fix its permissions, or create %s yourself", root))
    return ("ok", missing_text, None)
