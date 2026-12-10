"""vcharon skill install [--claude] [--codex] [--agy]: write the skill (SKILL.md in this folder)
where each agent looks for user skills. The skill says when to use vcharon, provides
self-sufficient lobby and work-channel fast paths with inline per-CLI watch/sandbox recipes and
core safety rules, and points unknown CLIs, stale-skill drift, and deep topics to vcharon
agent-guide, which always matches the binary and wins where they differ.

Where each agent looks:
- Claude Code: ~/.claude/skills/<name>/SKILL.md (its skills documentation; also read by OpenCode).
- Codex: ~/.agents/skills/<name>/SKILL.md, its documented user location (shared with OpenCode).
  Codex also still reads ~/.codex/skills/, which its source marks deprecated, so vcharon doesn't
  write there.
- Antigravity (agy): ~/.gemini/config/skills/<name>/SKILL.md, its documented global location
  shared by CLI, App and IDE.

With no agent flag, only agents whose home folder (~/.claude, ~/.agents, ~/.gemini) already
exists are written; missing folders are skipped without creating them. Naming an agent creates
its folder automatically.

A file is overwritten only when it holds MARKER, the line this SKILL.md carries: anything
else there is someone's own skill, and is refused with nothing written."""

from __future__ import annotations

import os
from importlib import resources

from .. import client_env, fsops, platform
from ..proto import VCharonError

NAME = "vcharon"
MARKER = ("<!-- written by vcharon skill install, which replaces this file: "
          "keep your own edits elsewhere -->")
# the fix for copies of an older version (doctor, update): the agents' flags, so a user's own
# file of another agent doesn't refuse the run
FIX = "vcharon skill install %s"
# agent -> the folder under the home that holds its user skills; its first part (~/.claude,
# ~/.agents, ~/.gemini) is the folder a bare `skill install` checks for
AGENTS = (
    ("claude", (".claude", "skills")),
    ("codex", (".agents", "skills")),
    ("agy", (".gemini", "config", "skills")),
)
# the note join, create and a watcher's start print for copies of another version: an
# agent reads the skill before the guide, and an update by an older updater, or any change to
# SKILL.md, leaves the copies as they were (DESIGN, "Create, join, leave, close")
STALE = "note: your vcharon skill at %s is from another version: "
STALE_MANY = "note: your vcharon skills at %s are from another version: "


def text():
    """The shipped SKILL.md."""
    return resources.files(__name__).joinpath("SKILL.md").read_text(encoding="utf-8")


def root(agent):
    """The agent's own folder under this user's home (~/.claude, ~/.agents, ~/.gemini)."""
    parts = dict(AGENTS)[agent]
    return os.path.join(platform.home(), parts[0])


def path(agent):
    """Where agent's copy goes, under this user's home (HOME, or USERPROFILE on Windows)."""
    parts = dict(AGENTS)[agent]
    return os.path.join(platform.home(), *parts, NAME, "SKILL.md")


def _ours(target):
    """'missing', 'same' or 'ours' for a file this command may write; else raises. A link, or
    anything but a file, is never ours: vcharon never makes one there."""
    old = None
    if not os.path.islink(target) and not os.path.isdir(target):
        try:
            with open(target, encoding="utf-8", errors="replace", newline="") as f:
                old = f.read()
        except FileNotFoundError:
            return "missing"
        except OSError as e:
            raise fsops.error(e, target)
    if old is None or MARKER not in old.splitlines():
        raise VCharonError("refused", "%s isn't a skill vcharon wrote (no marker line in it)"
                           % target, hint="move it away or delete it if it's yours to drop, "
                           "or ask your user; then run vcharon skill install again")
    return "same" if old == text() else "ours"


def installed():
    """[(agent, path, current)] for each copy vcharon wrote, told by MARKER: current is True when
    it is this version's text. A missing file, a link, a folder, one that can't be read and one
    without the marker (the user's own) are left out: nothing of vcharon's to refresh there."""
    found = []
    for agent, _parts in AGENTS:
        target = path(agent)
        if os.path.islink(target) or not os.path.isfile(target):
            continue
        try:
            with open(target, encoding="utf-8", errors="replace", newline="") as f:
                old = f.read()
        except OSError:
            continue
        if MARKER in old.splitlines():
            found.append((agent, target, old == text()))
    return found


def _join_paths(paths):
    if len(paths) == 1:
        return paths[0]
    return "%s and %s" % (", ".join(paths[:-1]), paths[-1])


def stale_note():
    """The note line for the copies vcharon wrote that aren't this version's text (installed()),
    with the fix for exactly those agents, as this box runs vcharon; None when there is none.
    Never raises: a skill that can't be read must not stop the command that asks."""
    try:
        stale = [(agent, target) for agent, target, current in installed() if not current]
    except Exception:  # noqa: BLE001
        return None
    if not stale:
        return None
    # runnable() on the fix alone: the note's own words hold "vcharon skill" too
    # the home as ~ in the paths, not in the fix's command
    head = ((STALE if len(stale) == 1 else STALE_MANY)
            % _join_paths([platform.tilde(t) for _, t in stale]))
    return head + client_env.runnable(FIX % " ".join("--" + a for a, _ in stale))


def install(agents, say, *, create=True):
    """Writes the skill for each of agents; every target is checked before any is written. With
    create=False (bare `vcharon skill install`), agents whose home folder (~/.claude, ~/.agents,
    ~/.gemini) doesn't exist are skipped instead of created."""
    states = []
    for agent in agents:
        target = path(agent)
        folder_root = root(agent)
        if not create and not os.path.isdir(folder_root):
            states.append((agent, target, folder_root, "skipped"))
        else:
            states.append((agent, target, folder_root, _ours(target)))
    body = text()
    for agent, target, folder_root, state in states:
        if state == "skipped":
            say("  skipped %s (no %s; --%s creates it)"
                % (platform.tilde(target), platform.tilde(folder_root), agent))
            continue
        if state == "same":
            say("  unchanged %s" % platform.tilde(target))
            continue
        folder = os.path.dirname(target)
        umask = os.umask(0)
        os.umask(umask)
        try:
            os.makedirs(folder, exist_ok=True)
            fsops.atomic_write(target, body.encode("utf-8"), mode=0o666 & ~umask,
                               prefix="." + os.path.basename(target) + ".")
        except OSError as e:
            raise fsops.error(e, target)
        say("  %s %s" % ("wrote" if state == "missing" else "updated", platform.tilde(target)))
    if states and all(state == "skipped" for _, _, _, state in states):
        roots = [platform.tilde(r) for _, _, r, _ in states]
        why = ("%s doesn't exist" % roots[0] if len(roots) == 1
               else "none of %s exists" % ", ".join(roots))
        say("  note: nothing written (%s)" % why)
