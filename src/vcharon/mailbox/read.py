"""vcharon read C: a whole channel, every member's entries merged in one order (the guide's
read topic). It only reads, apart from the version note it keeps in the state folder
(charter_state.version_note_path, main), and starts no sync.

A local member reads the channel's folder in the channel root on this machine; a remote member
reads this box's copy of the channel, as of its last sync (a watch, or vcharon sync C).

It reads every top-level folder whose name is a writer's (the member's own folder too; other
names, symlinks and stage dirs are left out, as the watcher leaves them out), and below each the
entries of every .md file (vcharon/entries.py's format) but the folder's MEMBER.md, whose #1 only
marks the folder. Lines, in this order:

    <C>: <n> entries from <m> members (<dir>)
                                   the first line; for a remote member, `, as of this box's
                                   last sync`
    <time>  <id>  <to>  [re <id>  ]<title>  (<folder>/<file>)
                                   one line an entry, oldest first; - for a part it lacks.
                                   --full adds the header's other lines and the body, indented
                                   by 4. --last N: only the newest N. ID ...: only the entries
                                   with those IDs (placed ones), with --full's lines.
                                   --to-me: only the entries the member's watcher prints as
                                   `to you:` or `to all:` (to_me)
    note: <text>                   after the list, one line each (below)
      note: to see the bodies: vcharon read <C> --full ...
                                   last, without --full, when an entry is listed
                                   (READ_FULL_HINT, with the command's own --last and
                                   membership flags)

The order: an entry whose time is missing or doesn't parse (entries.TIME_FORMAT) comes first,
in path order. The rest go by their minute. Within one minute one member's entries go by number
(#7 before #8: post's lock makes that true), and the entry a re: names goes before the entry
naming it; of the entries that are free to go, the earliest second goes first, then the
smallest (name, number), the number compared as a number (#9 before #10). Across minutes the
time wins, even against re:. So clocks a few seconds apart can't put an answer before its
question, nor one member's #8 before its #7. Only a placed entry is ordered by number and re::
its ID's name is its folder's, and it's the first with that ID in path order (the watcher
checks the same copy). Every entry is listed.

Notes: a folder or file it can't read (the rest is still shown); for a local member, another
member's folder over the channel's limits (MB or files), left out until it is back under; for
a remote member, each folder its last sync left out for that reason, whose copy here stays as
it was; an entry with no ID, in a
folder not its ID's, or a second copy of an ID; an entry with no time, or a bad one; one stamped
after this box's current minute; one stamped before the entry its re: names, even within one minute
(clocks differ?); a re: naming an ID not in the tree (not synced yet, or a typo); re: lines that
make a cycle within a minute, which then goes by number only; last, when the members'
MEMBER.md give two or more vcharon versions, each member's (unknown for one with none): in
main, once per join until the versions change (view's versions).

Every text line goes through pathrules.printable: entries are other members' text, and a
control or format character in one is shown escaped, never sent to the terminal.

Exit 0; 1 when the channel's folder can't be read: an ERROR line with its code and a fix line
on stderr in text mode, or one schema-1 JSON object on stdout with empty stderr under --json (a
local member's channel folder that is gone gives the leave command, as the watcher does). With
IDs, an ID no placed entry has is exit 1 too, after the view is printed (`ERROR not_found: no
entry <ids> in <C>` on stderr in text mode; merged `ok: false, error: "not_found", message, fix`
in the single JSON object with empty stderr under --json).

--json prints one schema-1 object instead (view_json + "schema": 1 and "ok": true|false):
{"schema", "ok", "channel", "leader", "term", "folder", "synced", "members", "member_info",
"count", "entries", "notes", "missing"}. "leader" is the member that
leads the work channel by the charters' terms, and "term" its term (both null in a lobby, and
when no one or two lead at the top term); "folder" is the tree read; "synced" is
true for a remote member's copy; "members" the member folders read; "member_info" each one's
{"name", "box", "os", "agent", "project", "vcharon"} from its MEMBER.md #1 (null for a field it
lacks; "vcharon" the version the member last joined or watched with), and "watched" (the time
of its watcher's last pull, local, or null) and "watch_every" (that watcher's --every seconds,
or null) from the members' last-watched stamps, and "left" (true when its own folder has a
LEAVE of it after its last JOIN or REJOIN, entries.left_of); "count" every entry in the tree,
while "entries" holds the ones shown (--last, IDs, --to-me), in the view's order, each
{"time", "id", "name", "number", "to", "re", "title", "file", "header", "body"}: "file" is the
entry's file relative to the tree, with "/"; "time", "id", "name", "number" and "re" are null
when the entry lacks them; "header" (a list of [key, value], key "" for a line without one)
and "body" are null unless --full (or IDs). "notes" are the note lines' texts, without
"note: "; "missing" the IDs asked for that no placed entry has ([] without IDs).

member_list is whoami C's: the member folders with their MEMBER.md's agent, box and os, and
whether each one left.
"""

from __future__ import annotations

import datetime
import heapq
import itertools
import os
import re
import sys
import time

from .. import (
    VERSION,
    channels,
    charter,
    charter_state,
    client_env,
    entries,
    fsops,
    membership,
    pathrules,
    plan,
    platform,
    proto,
)
from .. import kind as kinds
from ..command import load_config, say
from ..proto import VCharonError

INDENT = "    "


class Item:
    """One entry of the tree, where it is, and what the order makes of it."""

    def __init__(self, e, folder, path):
        self.e = e
        self.folder = folder
        self.path = path            # relative to the tree, with "/"
        self.placed = False
        self.minute = None          # a datetime, or None for a missing or bad time
        self.second = 0             # its second
        self.when = None            # the full time, a datetime
        self.notes = []

    @property
    def label(self):
        """The entry's ID, or where it is when it has none."""
        return self.e.id or "%s line %d" % (self.path, self.e.line)

    def key(self):
        """Of the ready entries, the smallest goes first: (second, name, number), then where it
        is."""
        e = self.e
        return (self.second, e.name or self.folder, e.number or 0, self.path, e.line)


def read_tree(root, skip=None):
    """(member folders, [Item] in path order, notes) of the channel tree root. An error on the
    root itself raises OSError; below it, what can't be read is a note. skip(folder's path,
    its name): a note for a member folder to leave out (over the channel's limits), or None
    to read it."""
    notes = []

    def rel(path):
        return os.path.relpath(path, root).replace(os.sep, "/")

    def unread(e):
        # os.walk's onerror: it would skip the folder without a word
        notes.append("note: can't read %s/: %s" % (rel(e.filename), proto.why(e)))

    with os.scandir(root) as it:
        top = sorted(it, key=lambda d: d.name)
    folders = []
    files = []
    for d in top:
        try:
            is_dir = d.is_dir(follow_symlinks=False)
        except OSError:
            continue
        # a stage dir, a symlink or a stray name: clients leave it out, and so does the view
        if not is_dir or pathrules.writer_problem(d.name) is not None:
            continue
        left_out = skip(d.path, d.name) if skip is not None else None
        if left_out is not None:
            notes.append("note: %s" % left_out)
            continue
        folders.append(d.name)
        for path in entries.md_files(d.path, onerror=unread):
            path = rel(path)
            if path != "%s/%s" % (d.name, entries.MEMBER_FILE):
                files.append((path, d.name))
    items = []
    for path, folder in sorted(files):
        try:
            found = entries.parse_file(os.path.join(root, *path.split("/")))
        except FileNotFoundError:
            continue
        except OSError as e:
            notes.append("note: can't read %s: %s" % (path, proto.why(e)))
            continue
        items.extend(Item(e, folder, path) for e in found)
    return folders, items, notes


def ids_numbered(root, number, skip=None):
    """The IDs numbered number of the tree root, each once, sorted: only an entry in its
    own member's folder, the one read would show. skip: read_tree's. OSError when the root
    can't be read."""
    _folders, items, _notes = read_tree(root, skip)
    return sorted({item.e.id for item in items
                   if item.e.number == number and item.e.name == item.folder})


def _kahn(nodes, edges):
    """nodes in an order that keeps every edge (a, b), a before b, taking the smallest ready
    key first; None on a cycle."""
    after = {id(n): [] for n in nodes}
    need = {id(n): 0 for n in nodes}
    for a, b in edges:
        after[id(a)].append(b)
        need[id(b)] += 1
    ready = [(n.key(), k, n) for k, n in enumerate(nodes) if need[id(n)] == 0]
    heapq.heapify(ready)
    rank = {id(n): k for k, n in enumerate(nodes)}
    out = []
    while ready:
        _, _, n = heapq.heappop(ready)
        out.append(n)
        for b in after[id(n)]:
            need[id(b)] -= 1
            if need[id(b)] == 0:
                heapq.heappush(ready, (b.key(), rank[id(b)], b))
    return out if len(out) == len(nodes) else None


def order(items, now):
    """(items in the view's order, the notes of the minutes): the rules of the docstring. now
    is this box's current time, a datetime. Each item's own notes go on item.notes."""
    placed = {}
    in_tree = set()
    for item in items:
        e = item.e
        if e.id is not None:
            in_tree.add(e.id)
        if e.name is None:
            item.notes.append("note: %s: no ID" % item.label)
        elif e.name != item.folder:
            item.notes.append("note: %s in %s/: not its folder's" % (e.id, item.folder))
        elif e.id in placed:
            item.notes.append("note: %s again in %s: the one in %s is ordered"
                              % (e.id, item.path, placed[e.id].path))
        else:
            item.placed = True
            placed[e.id] = item
    this_minute = now.replace(second=0, microsecond=0)
    untimed = []
    minutes = {}
    for item in items:
        when = item.e.time
        # headings carry local time with no zone; compared with now(), also naive
        item.when = entries.parse_time(when)
        if item.when is None:
            item.notes.append("note: %s has %s: listed first"
                              % (item.label, "no time" if not when else "a bad time %r" % when))
            untimed.append(item)
            continue
        item.minute = item.when.replace(second=0)
        item.second = item.when.second
        minutes.setdefault(item.minute, []).append(item)
        if item.minute > this_minute:
            item.notes.append("note: %s is stamped after now (%s)" % (item.label, when))
    for item in items:
        re_ = item.e.re
        if not item.placed or not re_ or re_ == item.e.id:
            continue
        if re_ not in in_tree:
            item.notes.append("note: %s answers %s, which isn't in the tree (not synced yet, "
                              "or a typo)" % (item.e.id, re_))
            continue
        target = placed.get(re_)
        if (target is not None and item.minute is not None and target.minute is not None
                and item.when < target.when):
            item.notes.append("note: %s answers %s but is stamped earlier: clocks differ?"
                              % (item.e.id, re_))
    out = list(untimed)
    notes = []
    for minute in sorted(minutes):
        nodes = minutes[minute]
        mine = [n for n in nodes if n.placed]
        numbered = []
        by_name = {}
        for n in mine:
            by_name.setdefault(n.e.name, []).append(n)
        for group in by_name.values():
            group.sort(key=lambda n: n.e.number)
            numbered.extend(itertools.pairwise(group))
        here = {n.e.id: n for n in mine}
        answers = [(here[n.e.re], n) for n in mine
                   if n.e.re in here and n.e.re != n.e.id]
        done = _kahn(nodes, numbered + answers)
        if done is None:
            # a wrong --re can make one: post checks only its form
            notes.append("note: %s: re: lines make a cycle; that minute goes by number only"
                         % minute.strftime(entries.MINUTE_FORMAT))
            done = _kahn(nodes, numbered)
        out.extend(done)
    return out, notes


def lines(items, full):
    """The list's lines for items, in their order. Every part comes from a member's file, so
    each line goes through pathrules.printable: an escape sequence or a CR in another member's
    entry can't clear the screen or print over a line with one that looks like vcharon's."""
    out = []
    for item in items:
        e = item.e
        re_ = "re %s  " % e.re if e.re else ""
        out.append("%s  %s  %s  %s%s  (%s)" % (e.time or "-", e.id or "-",
                                               " ".join(e.to) or "-", re_, e.title, item.path))
        if not full:
            continue
        for k, v in e.header:
            out.append(INDENT + ("%s: %s" % (k, v) if k else v))
        for line in e.body.split("\n") if e.body else ():
            out.append((INDENT + line).rstrip())
    return [pathrules.printable(line) for line in out]


def now():
    """This box's current time (tests fake it)."""
    # naive local time on purpose: headings are written in local time, with no zone
    return datetime.datetime.now()  # noqa: DTZ005


# the fields of a member's MEMBER.md #1 that --json gives: vcharon list's, and the version
INFO_FIELDS = channels.LIST_FIELDS + ("vcharon",)


def member_info(root, folders, seen=None, items=()):
    """[{"name", "box", "os", "agent", "project", "vcharon", "watched", "watch_every",
    "left"}] of the member folders read, from each one's MEMBER.md #1; None for a field it
    lacks, or holds in another shape. "watched" and "watch_every": watched_fields of seen.
    "left": entries.left_of the member's own entries in its folder among items (read_tree's,
    already read: whoami's entries.has_left reads the same files)."""
    headings = {}
    for item in items:
        headings.setdefault(item.folder, []).append((item.e.name, item.e.number,
                                                     item.e.title))
    out = []
    for name in folders:
        found = channels.read_member(os.path.join(root, name), name)
        out.append(dict([("name", name)] + [(k, found.get(k)) for k in INFO_FIELDS]
                        + watched_fields(seen, name)
                        + [("left", entries.left_of(headings.get(name, ()), name))]))
    return out


def watched_fields(seen, name):
    """[("watched", time), ("watch_every", seconds)] of name in seen ({name: (time on this
    box, --every seconds)}: the members' last-watched stamps): time local, to the second;
    both None for a member with no stamp. A member's stamp is its watcher's last pull of
    the channel, at most 30 s plus one of its rounds old (and the sync's own time) while the
    watcher runs; it is late past 2 x every + 120 s (the guide's lead topic)."""
    t, every = (seen or {}).get(name, (None, None))
    return [("watched", None if t is None else entries.stamp(t)), ("watch_every", every)]


# the fields of a member's MEMBER.md #1 that whoami C lists
WHO_FIELDS = ("agent", "box", "os")


def member_list(root, leader, seen=None, skip=None):
    """whoami C's members: [{"name", "agent", "box", "os", "leader", "newest", "watched",
    "watch_every", "left", "vcharon"}], one per top-level folder of the tree root whose name
    can be a member's (not a symlink, a stage dir or a stray name), in name order. "agent",
    "box", "os" and "vcharon" come from the folder's MEMBER.md #1 (None for one it lacks):
    the only text shown from a member's files, so nothing else of its machine shows.
    "leader": whether it is the leader's folder. "newest": the time of its newest file
    outside stage dirs, local, to the second, or None. "watched", "watch_every":
    watched_fields of seen. "left": entries.has_left of the folder (its headings, read for
    that flag only); None for a folder skip(path, name) leaves out (read's rule: a note, or
    None to read it), whose files aren't read, so one over the channel's limits costs no
    more than it does read. OSError when the root can't be read."""
    with os.scandir(root) as it:
        top = sorted(it, key=lambda d: d.name)
    out = []
    for d in top:
        try:
            is_dir = d.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if not is_dir or pathrules.writer_problem(d.name) is not None:
            continue
        found = channels.read_member(d.path, d.name)
        newest = channels.newest_file(d.path)
        left = (None if skip is not None and skip(d.path, d.name) is not None
                else entries.has_left(d.path, d.name))
        out.append(dict([("name", d.name)] + [(k, found.get(k)) for k in WHO_FIELDS]
                        + [("leader", d.name == leader),
                           ("newest", None if newest is None else entries.stamp(newest))]
                        + watched_fields(seen, d.name)
                        + [("left", left), ("vcharon", found.get("vcharon"))]))
    return out


# the last release whose watchers stamp nothing: a member that has no stamp and last ran it,
# or an older one, may be watching all the same
UNSTAMPED_UPTO = (0, 2, 3)

# this build's numbers: a build that stamps but still carries UNSTAMPED_UPTO's numbers (before
# the release that bumps them) writes them into its members' MEMBER.md too
THIS = charter.parse_release(VERSION)


def may_not_stamp(version):
    """Whether a member whose MEMBER.md says version (None: no vcharon: line, before 0.2.0)
    runs a vcharon whose watcher stamps nothing: UNSTAMPED_UPTO or older (a pre-release by
    its numbers), and older than this build, since a member that ran this build stamps."""
    numbers = charter.parse_release(version)
    return numbers is None or (numbers <= UNSTAMPED_UPTO and (THIS is None or numbers < THIS))


def ago(seconds):
    """An age as whoami prints it: seconds under 2 minutes, minutes under 2 hours, else
    hours."""
    seconds = max(0, int(seconds))
    if seconds < 120:
        return "%d s" % seconds
    if seconds < 7200:
        return "%d min" % (seconds // 60)
    return "%d h" % (seconds // 3600)


def watched_text(seen, name, version, now):
    """whoami C's last-watched part of a member's line: `watched <age> ago (every <n> s)`;
    without a stamp `watched ? (vcharon <version>)` for a member whose version may not stamp
    (may_not_stamp; `unknown` for none), else `watched -`."""
    t, every = (seen or {}).get(name, (None, None))
    if t is not None:
        return "watched %s ago (every %d s)" % (ago(now - t), every)
    if may_not_stamp(version):
        return "watched ? (vcharon %s)" % (version or "unknown")
    return "watched -"


def version_note(info):
    """The note when the members' MEMBER.md give two or more vcharon versions, each member
    with its version (unknown for one with none); None otherwise. Why: members on different
    versions read different guides, and nothing else in a channel shows it. A member that
    left is left out: it reads no guide now, and its folder stays (a lobby's for good)."""
    info = [one for one in info if not one["left"]]
    if len({one["vcharon"] for one in info if one["vcharon"]}) < 2:
        return None
    return ("note: members' vcharon versions differ (from their MEMBER.md): %s; their guides "
            "may differ" % ", ".join("%s %s" % (one["name"], one["vcharon"] or "unknown")
                                     for one in info))


# appended to the version note where it is printed once (read's text form, the caller's
# once-rule): agents who saw it once took its absence on the next read for a sign of
# something. create too: a leader never rejoins
VERSION_NOTE_ONCE = (" (this note shows once after each join or create of yours, and again when "
                     "the versions change)")


def _collect(root, now_time, skip=None, notes=(), seen=None):
    """(member folders, items in the view's order, notes, member_info, the version note or
    None) of the tree root; OSError when the root can't be read. notes: more notes' texts,
    first; the version note is the caller's to add, last. seen: member_info's."""
    folders, items, read_notes = read_tree(root, skip)
    read_notes = ["note: %s" % n for n in notes] + read_notes
    if now_time is None:
        now_time = now()
    ordered, minute_notes = order(items, now_time)
    notes = read_notes + [n for item in ordered for n in item.notes] + minute_notes
    info = member_info(root, folders, seen, items)
    return folders, ordered, notes, info, version_note(info)


def addressed_to(e, folder, me, chain, kind_=kinds.WORK):
    """Whether entry e in folder is addressed to me directly or via @all under kind_."""
    return "@" + me in e.to or (entries.ALL in e.to
                                and kind_.may_post_all(folder, e.number, chain))


def to_me(item, me, chain, kind_=kinds.WORK):
    """Whether the watcher of me would print item as `to you:` or `to all:`: a placed entry in
    another member's folder addressed to @<me>, or to @all from the leader by the charters'
    terms (chain, a charter.Chain; in a lobby, from any member: kind_.may_post_all). Its own
    folder is never watched, and a work channel member's @all is ignored, so neither is here
    either."""
    if not item.placed or item.folder == me:
        return False
    return addressed_to(item.e, item.folder, me, chain, kind_)


def pick(ordered, last=None, ids=None, mine=None):
    """(the items shown, in the view's order; the IDs asked for that no placed entry has).
    ids: only the placed entries with those IDs (a forged copy in another folder is never
    taken for the entry); mine: (me, chain[, kind]), only the entries to_me; last: the newest
    N of what is left."""
    shown = ordered
    missing = []
    if ids:
        found = {item.e.id for item in ordered if item.placed and item.e.id in ids}
        missing = [i for i in ids if i not in found]
        shown = [item for item in shown if item.placed and item.e.id in ids]
    if mine is not None:
        shown = [item for item in shown if to_me(item, *mine)]
    if last:
        shown = shown[-last:]
    return shown, missing


def view(root, channel, synced=False, full=False, last=None, now=None, skip=None, notes=(),
         bodies=None, ids=None, mine=None, versions=None):
    """(the view's lines of the channel tree root, to print; the IDs of ids not found);
    OSError when the root can't be read (the caller names it with a code and a fix). Nothing
    is printed here, so an error writing stdout is never taken for one reading the tree.
    skip: read_tree's; notes: more notes (a remote member's: the members its last pull left
    out); bodies: the last line when the list, without full, shows at least one entry (the
    caller's: how to see the bodies); ids, mine: pick's (ids imply full); versions: given the
    version note, or None when the versions agree, whether to print it (the caller's
    once-rule; the note then says it shows once); None prints it each time."""
    folders, ordered, notes, _info, version = _collect(root, now, skip, notes)
    if versions is not None:
        # called with None too: the state it keeps learns that the versions agree now
        if versions(version):
            notes.append(version + VERSION_NOTE_ONCE)
    elif version is not None:
        notes.append(version)
    out = ["%s: %s from %s (%s)%s" % (channel, proto.counted(len(ordered), "entry", "entries"),
                                      proto.counted(len(folders), "member"),
                                      # the home as ~, as agents quote it; --json's is whole
                                      platform.tilde(root),
                                      ", as of this box's last sync" if synced else "")]
    shown, missing = pick(ordered, last, ids, mine)
    full = full or bool(ids)
    out += lines(shown, full)
    # a note holds IDs, times and paths from members' files too
    out += [pathrules.printable(note) for note in notes]
    # the short form shows titles only: say how to see the bodies
    if bodies is not None and shown and not full:
        out.append(bodies)
    return out, missing


def view_json(root, channel, synced=False, full=False, last=None, now=None, skip=None,
              notes=(), ids=None, mine=None, seen=None, lead=(None, None)):
    """The view as one JSON object (the module's docstring has its fields); OSError when the
    root can't be read. skip and notes: view's; ids and mine: pick's (ids imply full); seen:
    member_info's; lead: (the leader, its term), the caller's from the charters' chain."""
    folders, ordered, notes, info, version = _collect(root, now, skip, notes, seen)
    if version is not None:
        notes.append(version)
    shown, missing = pick(ordered, last, ids, mine)
    full = full or bool(ids)
    items = []
    for item in shown:
        e = item.e
        items.append({"time": e.time or None, "id": e.id, "name": e.name, "number": e.number,
                      "to": list(e.to), "re": e.re or None, "title": e.title, "file": item.path,
                      "header": [[k or "", v] for k, v in e.header] if full else None,
                      "body": e.body if full else None})
    return {"channel": channel, "leader": lead[0], "term": lead[1], "folder": root,
            "synced": synced, "members": folders,
            "member_info": info, "count": len(ordered), "entries": items,
            "notes": [proto._printable(n.removeprefix("note: ")) for n in notes],
            "missing": missing}


# --- vcharon read and vcharon whoami ---

# a lobby's members whoami lists without --all: those seen in this many seconds
SEEN_DAY = 24 * 3600
# the marks a lobby join's members line names, in its order; gone ones it leaves out
JOIN_PRESENCE = ("here", "away", "left")
# the short read's last line: it lists titles only, and agents in a channel run didn't find
# how to see an entry's body. The same --last and membership flags, so it shows those entries
READ_FULL_HINT = "  note: to see the bodies: vcharon read %s --full %s"
# an ID read can't find: the list shows every entry, and a remote member's copy may not hold
# one just posted. " ; " sets the commands apart, so that no mark sticks to a flag's value
READ_MISSING_HINT = "check the ID in the whole list: vcharon read %s %s"
READ_MISSING_SYNC_HINT = ("if it was just posted, sync, then read it again: vcharon sync %s %s "
                          "; else check the ID in the whole list: vcharon read %s %s")
# a number alone (19, #19): every member numbers its own entries, so it names no entry
# (capped: a longer one is no entry's number, and gets the usual fix line)
_BARE_NUMBER = re.compile(r"\A#?([1-9][0-9]{0,17})\Z")


def over_limit(limits, me):
    """skip(folder path, member name): a local member's read's note for another member's
    folder over the channel's limits, or None to read it."""
    max_bytes, max_files = limits["max_mb"] * charter.MB, limits["max_files"]

    def skip(path, member):
        if member == me:
            return None
        text = charter.over(*charter.folder_total(path), max_bytes, max_files)
        return None if text is None else charter.skipped_note(member, text, pulled=False)

    return skip


def member_doc(cfg, record):
    """whoami's object of one membership (see whoami)."""
    name = record["name"]
    try:
        tree, _ = membership.tree_of(cfg, record)
    except VCharonError:
        # the section is gone; where it would be
        tree = plan.Ctx("local").resolve(membership.local_text(membership.section_of(record)),
                                           "mailbox.local")
    kind_ = kinds.of(record)
    # a lobby has no leader: the record's leader is its founder, who leads nothing
    lobby = kind_ is kinds.LOBBY
    # a work channel's by the charters' terms in the tree (the record's while it holds none):
    # a handoff moves the lead, and only the taker's record follows it
    chain = None if lobby else membership.chain_of(record, tree)
    return {"channel": record["channel"], "name": name, "project": record["project"],
            "role": record["role"], "leader": None if lobby else chain.leader,
            "term": None if lobby else chain.term_of(chain.leader),
            "founder": record["leader"] if lobby else None,
            "leads": not lobby and chain.leader == name,
            "mode": "local" if record["ssh"] is None else "remote", "server": record["ssh"],
            "shared": membership.is_shared(record),
            "folder": os.path.join(tree, name), "tree": tree, "kind": kind_.name}


def _members_of(tree, leader, seen, skip=None):
    """(whoami C's members of the tree, member_list's; None and why when the tree
    can't be read). whoami says who you are first: a tree it can't list is a line, not an
    error."""
    try:
        return member_list(tree, leader, seen, skip), None
    except OSError as e:
        return None, e.strerror or str(e)


def _whoami_skip(record):
    """member_list's skip for whoami C: the folders whose entries it doesn't read for
    "left", as read leaves them out. A remote member's copy: none (its pull left out a folder
    over the limits already). A local member: another member's folder over the channel's
    limits (over_limit); when the record's limits can't be read, every other member's, since
    whoami never fails on the channel and has no limit to go by."""
    if record["ssh"] is not None:
        return None
    try:
        limits = membership.channel_limits(record)
    except VCharonError:
        me = record["name"]
        return lambda path, member: None if member == me else "no limits"
    return over_limit(limits, record["name"])


def watched(record, tree):
    """The members' last-watched stamps, {name: (time on this box, --every seconds)}: a remote
    member's as its last pull brought them (charter_state.load_seen), a local member's from the
    stamps beside the channel root; {} for none, or when they can't be read (they only add
    to whoami and read --json)."""
    if record["ssh"] is not None:
        return charter_state.load_seen(membership.section_of(record))
    now_time = time.time()
    try:
        got = channels.list_seen(os.path.dirname(tree), record["channel"], now_time)
    except OSError:
        return {}
    return {name: (now_time - age, channels.parse_pace(pace)[1])
            for name, (age, pace) in got.items()}


def _members_lines(doc, members, unread, seen):
    """whoami C's members, one line each: who writes in the channel (of the members' files it
    shows only MEMBER.md #1's fields, and of their entries only whether each one left), and
    when each one's watcher last pulled it (watched_text), or "left". A remote member's are
    this box's copy, the ages as of its last sync."""
    copy = " (this box's copy, as of its last sync)" if doc["mode"] == "remote" else ""
    if members is None:
        say("  members  can't read %s: %s" % (platform.tilde(doc["tree"]), unread))
        return
    say("  members  %d%s" % (len(members), copy))
    now_time = time.time()
    for one in members:
        marks = [m for m, on in (("leader", one["leader"]), ("you", one["name"] == doc["name"]))
                 if on]
        say(pathrules.printable("    %s%s  %s  newest file %s  %s" % (
            one["name"], " (%s)" % ", ".join(marks) if marks else "",
            ", ".join("%s %s" % (k, one[k] or "?") for k in WHO_FIELDS),
            one["newest"] or "-",
            # its stamp stays after a leave, and would show an age that only grows
            "left" if one["left"] else
            watched_text(seen, one["name"], one["vcharon"], now_time))))


def _presence(one, seen, now_time):
    """A lobby member's mark (DESIGN, "The lobby"), the first that holds: left
    (a LEAVE after its last JOIN, and its newest file at most SEEN_DAY old; a left that is
    unknown counts as not left), here (its stamp at most 2 x its --every + 120 s old, the lead
    guide's rule), away (a stamp, or with none its newest file, at most SEEN_DAY old), else
    gone. now_time: this box's time."""
    t, every = (seen or {}).get(one["name"], (None, None))
    newest = entries.parse_time(one["newest"])
    fresh = newest is not None and now_time - newest.timestamp() <= SEEN_DAY
    if one["left"]:
        return "left" if fresh else "gone"
    if t is not None and now_time - t <= 2 * every + 120:
        return "here"
    if (now_time - t <= SEEN_DAY) if t is not None else fresh:
        return "away"
    return "gone"


def _by_last_watched(members, seen):
    """A lobby's members by last watched, newest first, those with no stamp last."""
    def last(one):
        t = (seen or {}).get(one["name"], (None, None))[0]
        return (t is None, -(t or 0), one["name"])

    return sorted(members, key=last)


def _lobby_lines(doc, members, seen, everyone):
    """whoami lobby's members: by last watched, newest first (no stamp last), each with its
    presence; a gone one only with everyone (--all), else one closing count line."""
    copy = " (this box's copy, as of its last sync)" if doc["mode"] == "remote" else ""
    say("  members  %d%s" % (len(members), copy))
    now_time = time.time()
    hidden = 0
    for one in _by_last_watched(members, seen):
        if one["presence"] == "gone" and not everyone:
            hidden += 1
            continue
        say(pathrules.printable("    %s%s  %s  %s  newest file %s  %s" % (
            one["name"], " (you)" if one["name"] == doc["name"] else "", one["presence"],
            ", ".join("%s %s" % (k, one[k] or "?") for k in WHO_FIELDS),
            one["newest"] or "-",
            watched_text(seen, one["name"], one["vcharon"], now_time))))
    if hidden:
        say("  +%d not seen in 24 h (--all)" % hidden)


def join_presence(record):
    """The line a lobby join prints after its entries: the other members by whoami lobby's
    marks (_presence), each mark's names by last watched, newest first; the gone ones left
    out. A remote member's from the copy and the ages its pulls keep (charter_state.save_seen: the
    join's pull may leave them up to 30 s behind). None when the tree can't be read: the join's
    work is done, and whoami says why."""
    cfg = load_config()
    doc = member_doc(cfg, record)
    seen = watched(record, doc["tree"])
    members, _ = _members_of(doc["tree"], None, seen, _whoami_skip(record))
    if members is None:
        return None
    now_time = time.time()
    by = {mark: [] for mark in JOIN_PRESENCE}
    for one in _by_last_watched(members, seen):
        mark = _presence(one, seen, now_time)
        if one["name"] != record["name"] and mark in by:
            by[mark].append(one["name"])
    parts = ["%s: %s" % (mark, ", ".join(by[mark])) for mark in JOIN_PRESENCE if by[mark]]
    return pathrules.printable("  members  %s" % ("; ".join(parts) if parts else
                                                  "no one else seen in 24 h"))


def _whoami_lines(doc):
    if doc["kind"] == kinds.LOBBY.name:
        say("  channel  %s (a lobby, founded by %s)" % (doc["channel"], doc["founder"]))
    else:
        say("  channel  %s, led by %s%s%s" % (
            doc["channel"], doc["leader"] or "no one (two at the top term: ask your user)",
            " (you)" if doc["leads"] else "",
            ", term %d" % doc["term"] if doc["term"] and doc["term"] > 1 else ""))
    say("  name     %s  (--project %s%s)" % (doc["name"], doc["project"] or "?",
                                             " --role %s" % doc["role"] if doc["role"] else ""))
    say("  mode     %s%s" % ("local, on this machine" if doc["mode"] == "local"
                             else "remote, server %s" % doc["server"],
                             ", its shared root" if doc["shared"] else ""))
    # the home as ~ in the line, as agents quote it; --json's folder stays whole
    say("  folder   %s" % platform.tilde(doc["folder"]))


def whoami(args, run):
    """vcharon whoami [C] [--all] [--json]. With C, one schema-1 object: {"schema", "ok",
    "channel", "name", "project",
    "role", "leader", "term", "founder", "leads", "mode", "server", "shared", "folder", "tree",
    "kind", "box", "box_source", "members"}: "kind" is "work" or "lobby"; a work channel's
    "leader" is the member that leads it by the charters' terms in the tree on this box, "term"
    its term (both null when none or two lead at the top term); a lobby's "leader" and "term" are
    null and "founder" the member whose folder holds its CHANNEL.md, who "leads" nothing; a work
    channel's "founder" is null;
    "mode" is "local" or "remote", "server" the alias (null for a local member), "shared" whether
    the channel is in the server's shared root (true) or the root in its home, "folder" your own
    folder on this box and "tree" the channel's (a remote member's copy); "role" is null
    without one. "box" is this machine's box now (a membership keeps the name it joined
    with), "box_source" "config" ([vcharon] box) or "os" (the default: mac, win, linux).
    With C only, "members": member_list's of the tree but its "vcharon", null when
    it can't be read; in a lobby each with "presence" too (_presence), every "leader" false.
    The text of a lobby's lists only the members seen in 24 h, unless --all (_lobby_lines);
    the text with C names this project's other memberships of C on this box ("also").
    Without C: {"box", "box_source", "project", "role", "name", "channels"}: "name" is the
    name a join from here would take, "channels" every membership of this project on this box
    (of this role too, with --role), each an object as with C, without "box", "box_source"
    and "members"."""
    if args.all and args.channel is None:
        raise VCharonError("config", "--all goes with a lobby's name",
                           hint="give the lobby's name, or leave out --all")
    cfg = load_config()
    box = {"box": cfg.box_name, "box_source": cfg.box_source}
    if args.channel is not None:
        record = membership.membership(args.channel, args.project, args.role)
        lobby = kinds.of(record) is kinds.LOBBY
        if args.all and not lobby:
            raise VCharonError("config", "--all is for a lobby; %s is a work channel"
                               % args.channel, hint="leave out --all")
        doc = member_doc(cfg, record)
        seen = watched(record, doc["tree"])
        members, unread = _members_of(doc["tree"], None if lobby else doc["leader"], seen,
                                      _whoami_skip(record))
        now_time = time.time()
        if lobby and members is not None:
            for one in members:
                one["presence"] = _presence(one, seen, now_time)
        if args.json:
            # the version is read's (member_info): whoami's members keep their fields
            shown = None if members is None else [
                {k: v for k, v in one.items() if k != "vcharon"} for one in members]
            return run.emit_json(dict(ok=True, **doc, members=shown, **box))
        say("vcharon: whoami %s" % args.channel)
        _whoami_lines(doc)
        # two agents can work in one folder (one with --role): a plain whoami shows the
        # role-less membership, so the others are named here, each with the flags that find it
        for other in membership.records(args.channel, skip_unreadable=True):
            if (other["project"] == record["project"]
                    and (other["role"] or None) != (record["role"] or None)):
                say("  also     %s  (%s): this project's other membership of %s here"
                    % (other["name"], membership.record_flags(other), args.channel))
        say("  box      %s" % platform.tilde_text(cfg.box_text()))
        # the version this box runs: vcharon read notes when the members' differ
        say("  vcharon  %s" % VERSION)
        if lobby and members is not None:
            _lobby_lines(doc, members, seen, args.all)
        else:
            _members_lines(doc, members, unread, seen)
        return 0
    membership.check_role(args.role)
    project = membership.project_part(args.project)
    name = membership.member_name(cfg, project, args.role)
    mine = [r for r in membership.records()
            if r["project"] == project and (args.role is None or r["role"] == args.role)]
    doc = dict(box, project=project, role=args.role, name=name,
               channels=[member_doc(cfg, r) for r in mine])
    if args.json:
        return run.emit_json(dict(ok=True, **doc))
    say("vcharon: whoami")
    say("  box      %s" % platform.tilde_text(cfg.box_text()))
    say("  project  %s%s" % (project, "  role %s" % args.role if args.role else ""))
    say("  name     %s (a join from here)" % name)
    say("  vcharon  %s" % VERSION)
    if not mine:
        say("  no channels joined from this project")
    for one in doc["channels"]:
        say("")
        _whoami_lines(one)
    return 0


def _read_ids(args):
    """The IDs read was given, each once, in order, a leading @ dropped (post's --re takes it
    too, by habit); a usage error for one that isn't an ID, or with --last or --to-me."""
    ids = []
    for arg in args.ids:
        one = arg.removeprefix("@")
        if entries.parse_id(one) is None:
            hint = "give each ID as <name>#<n>"
            number = _BARE_NUMBER.match(one)
            same = _same_number(args, int(number.group(1))) if number else None
            if same:
                hint += "; with that number: %s" % ", ".join(same)
            else:
                hint += ", as the watcher's line prints it"
                if same is not None:
                    # a number read found in no entry: without this the fix line reads as if
                    # only the spelling were wrong
                    hint = ("no entry read would show has number %d; " % int(number.group(1))
                            + hint)
            raise VCharonError("config", "%s isn't an entry's ID (<name>#<n>)"
                               % pathrules.show(arg), hint=hint)
        if one not in ids:
            ids.append(one)
    if ids and (args.last or args.to_me):
        flag = "--last" if args.last else "--to-me"
        raise VCharonError("config", "%s goes with the whole list, not with IDs" % flag,
                           hint="leave out %s, or the IDs" % flag)
    return ids


def _same_number(args, number):
    """The IDs numbered number in the channel's tree on this box, as read would read it, for
    the fix line of a number given alone; None when the membership or the tree can't be read
    (then nothing is known about that number)."""
    try:
        cfg = load_config()
        record = membership.membership(args.channel, args.project, args.role)
        tree, synced = membership.tree_of(cfg, record)
        skip = (None if synced
                else over_limit(membership.channel_limits(record), record["name"]))
        return ids_numbered(tree, number, skip)
    except (VCharonError, OSError):
        return None


def main(args, run):
    """vcharon read C [ID ...] [--json]: view of the channel's tree on this box."""
    ids = _read_ids(args)
    cfg = load_config()
    record = membership.membership(args.channel, args.project, args.role)
    flags = membership.member_flags(record)
    limits = membership.channel_limits(record)
    tree, synced = membership.tree_of(cfg, record)
    membership.check_tree(record, tree, synced)
    # a local member reads the other folders where they are: one over the limit is left out,
    # as a remote member's pull leaves it out
    skip = None if synced else over_limit(limits, record["name"])
    # a remote member: the members its last pull left out, whose copy here is as it was
    section = membership.section_of(record)
    notes = charter_state.left_out_notes(section) if synced else []
    kind_ = kinds.of(record)
    lobby = kind_ is kinds.LOBBY
    chain = membership.chain_of(record, tree)
    mine = (record["name"], chain, kind_) if args.to_me else None
    # only the reading is in the try: a closed stdout is guarded's to handle
    try:
        if args.json:
            doc = view_json(tree, args.channel, synced=synced, full=args.full,
                            last=args.last, skip=skip, notes=notes, ids=ids,
                            mine=mine, seen=watched(record, tree),
                            lead=(None, None) if lobby
                            else (chain.leader, chain.term_of(chain.leader)))
            missing = doc["missing"]
        else:
            last = ["--last", str(args.last)] if args.last else []
            to_me_flag = ["--to-me"] if args.to_me else []
            bodies = client_env.runnable(READ_FULL_HINT % (args.channel,
                                                         " ".join(to_me_flag + last + flags)))
            # the versions note once per join, and again when it changes: on every read it
            # would repeat what the reader was told. --json has it each time
            shown, missing = view(
                tree, args.channel, synced=synced, full=args.full, last=args.last, skip=skip,
                notes=notes, bodies=bodies, ids=ids, mine=mine,
                versions=lambda note: charter_state.version_note_new(section, note))
    except OSError as e:
        raise fsops.error(e, tree)
    err = None
    if missing:
        # after the ones found, which an agent reads anyway
        flag_text = " ".join(flags)
        hint = (READ_MISSING_SYNC_HINT % (args.channel, flag_text, args.channel, flag_text)
                if synced else READ_MISSING_HINT % (args.channel, flag_text))
        err = VCharonError("not_found", "no entry %s in %s%s"
                           % (", ".join(missing), args.channel,
                              ", as of this box's last sync" if synced else ""), hint)
    if args.json:
        if err is not None:
            run.emit_json(dict(doc, ok=False, error=err.code,
                               message=proto._printable(err.message),
                               fix=proto._printable(client_env.runnable(str(err.hint)))))
        else:
            run.emit_json(dict(ok=True, **doc))
    else:
        for line in shown:
            print(line)
        sys.stdout.flush()
    if err is not None:
        raise err
    return 0
