"""vcharon post C: post an entry to your own folder in a channel, atomically (the guide's
post topic).

    vcharon post game --to @mac-ui --title "step 3 done" < body.md
    vcharon post game --to @all --re mac-ui#3 --title "steps" --steps --body "one line"
    vcharon post game --to @mac-ui --title "log" --into logs/run.md < run.md

A member posts into RESULTS.md in its own folder: results, questions, DONE, and the leader's
answers too; in a lobby, into the day file chat-YYYY-MM-DD.md of the heading's date. In a work
channel the leader's plan goes into STEPS.md (--steps, the leader only); any other .md file of
the own folder, a subfolder's too, with --into (NOTES.md, logs/run.md). vcharon writes
MEMBER.md and CHANNEL.md itself. The command line finds the own folder from your membership
(DESIGN, "Which membership"); post() below takes the file's path, and checks it. It appends

    ## <local time YYYY-mm-dd HH:MM:SS> — <name>#<n> — <title>
    to: @<name> ...
    re: <id>

    <body>

to the file, creating it with a `# <file name without extension>` line if it's missing. <n> is
one more than the largest <name>#<n> in any entry heading of any .md file of the own folder
(headings only, never bodies); a lock in vcharon's state dir, one per own folder, covers the
read, the append and the swap, so two posts at once can't take one number or lose an entry.
The time is the clock's when it writes: an agent never types a time.

--to is required: @<name> (repeated or separated by spaces/commas), or @all / bare all, which in
a work channel only the leader posts (by the charters' terms in the tree: charter.chain;
MEMBER.md's leader: while the tree holds no charter), and in a lobby any member. An @<name> that
isn't a folder in the local tree is posted anyway, with a note on stderr (or in --json warnings):
it may not have synced yet. A bare <name> (no @) is taken as @<name> when it is a member's folder
in the tree; any other is refused with the members' names, since a typo there would go to nobody.
--re is optional, an ID (<name>#<n>, an @ in front taken off), checked for its form only. The body
comes from --body, --body-file PATH ('-' for stdin), or stdin, in UTF-8, and is never interpreted:
give it a file or a quoted heredoc (<<'EOF'), and the shell can't run any of it either. It goes
after the header's blank line, its line ends made LF (a lone CR too), and a body line that starts
like a Markdown heading (`# `, `## ` … `###### `) gets `> ` in front, so a body can't forge a
header or a heading. A title holding a line break, or any other control or format character but
tab, is refused (vcharon read shows a body's escaped). An option's text that isn't valid UTF-8 is
refused too (--body-file paths keep raw OS bytes). --json emits one schema-1 object on stdout with
empty stderr (a remote send failure after local write still exits 0 with ok: true, sent: false,
and a warning entry).

It refuses, writing nothing: a body bigger than the channel's entry limit (1 MB unless its
leader set another); an entry file that would grow past it, and an own folder that would hold
more than the channel's folder limits (50 MB and 1,000 files unless set), with this entry; a
file outside a member's folder, or in another member's folder;
MEMBER.md and CHANNEL.md; a file that isn't a .md file (the watcher and the numbering read only
those); a file whose name is the same on macOS or Windows as another name next to it
(ANSWERS.md next to answers.md: a client there would refuse the whole tree), or one in a folder
that has such a twin (Mac/ next to mac/). Appending to the exact name is fine. A folder with a
lowercase name next to twins that aren't valid writers' names (debian/ next to Debian/) gets a
note on stderr, and the post goes on: it makes no new twin. At the top of the tree clients leave
such a stray out; below it, the twin blocks macOS and Windows clients.

The whole new content goes to a temp file in the file's folder whose name starts with
.vcharon-stage- (vcharon and the watcher skip those names), then replaces the file in one
step: a reader, or a sync, sees the old file or the new one, never half of it. On Windows the
swap fails while another program has the file open (a sync reading it); it's tried again for
up to 15 s (entries.REPLACE_WAIT) before giving up.
"""

from __future__ import annotations

import os
import re
import sys
import time

from .. import (
    channels,
    charter,
    client_env,
    command,
    entries,
    fsops,
    membership,
    pathrules,
    platform,
    proto,
    sync,
)
from .. import kind as kinds
from ..proto import VCharonError


def _twins_in(folder, name):
    """(whether name is in folder, the other names in it that are name on macOS or Windows,
    the OS names that fold them together). A folder that can't be listed has none: the write
    then fails or works on its own."""
    try:
        names = os.listdir(folder)
    except OSError:
        return False, [], ""
    others = set()
    osns = set()
    for group, who in pathrules.case_twins(set(names) | {name}):
        if name in group:
            others.update(o for o in group if o != name)
            for osn, shown in pathrules.FOLDING_OSES:
                if shown in who:
                    osns.add(osn)
    on = " and ".join(shown for osn, shown in pathrules.FOLDING_OSES if osn in osns)
    return name in names, sorted(others), on


def _listed(names):
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]


def twin(path):
    """("refuse", line), ("note", line) or None, for path's name and its folder's name
    against the other names next to them, as macOS or Windows compare names (vcharon's
    pathrules.fold): a client there would refuse the tree (DESIGN, "Path rules" collisions)."""
    folder, name = os.path.split(os.path.abspath(path))
    there, others, on = _twins_in(folder, name)
    if others:
        if there or len(others) > 1:
            # the twins exist already: pointing at one of them would leave the other in place
            return "refuse", ("%s are one name on %s: remove or rename one first"
                              % (_listed(sorted([name] + others)), on))
        return "refuse", ("%s and %s are one name on %s: post to %s"
                          % (name, others[0], on, others[0]))
    parent, dname = os.path.split(folder)
    if not dname:
        return None
    there, others, on = _twins_in(parent, dname)
    if not others:
        return None
    shown = sorted([dname + "/"] + [o + "/" for o in others])
    valid = [o for o in others if pathrules.writer_problem(o) is None]
    if pathrules.writer_problem(dname) is None and not valid:
        # debian/ next to Debian/: the post makes no new twin, so it goes on. This tool can't tell
        # where the tree's top is: at the top clients leave the stray out (DESIGN, "Channel
        # sections"), below it the twin blocks those clients. The note says both; the twin should
        # go.
        return "note", ("%s are one folder on %s: remove or rename %s (at the top of the tree "
                        "clients leave it out; below it, %s clients get nothing until one is "
                        "removed)" % (_listed(shown), on, _listed([o + "/" for o in others]),
                                      on))
    if pathrules.writer_problem(dname) is not None and len(valid) == 1 and len(others) == 1:
        return "refuse", ("%s are one folder on %s: post into %s/"
                          % (_listed(shown), on, valid[0]))
    return "refuse", "%s are one folder on %s: remove or rename one first" % (_listed(shown), on)


def leader_of(own):
    """The leader MEMBER.md in the own folder names (its leader: line), or None."""
    try:
        text = entries.read_text(os.path.join(own, entries.MEMBER_FILE))
    except OSError:
        return None
    return entries.header_of(text, os.path.basename(os.path.normpath(own)), 1).get("leader")


def member_of_tree(own):
    """For an own folder in a remote member's local tree (<joined base>/<C>.<name>/, vcharon
    join's), the member whose tree it is; None for any other tree (a local member's channel
    folder). This box's copy of another member's folder holds a MEMBER.md too, so the walk up
    alone would post as that member."""
    tree = os.path.dirname(own)
    if not client_env.same_file(os.path.dirname(tree),
                                os.path.expanduser(client_env.joined_dir())):
        return None
    return os.path.basename(tree).partition(".")[2] or None


def _refuse(text, hint):
    return VCharonError("channel", text, hint)


def check_utf8(values):
    """values: [(the option, its text or None)]. A config error for the first text that
    isn't valid UTF-8: an argument's bytes that aren't UTF-8 arrive as lone surrogates, which
    no file can hold, as the body on stdin is refused (body_from)."""
    for flag, value in values:
        if value is None:
            continue
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise VCharonError("config", "%s isn't valid UTF-8" % flag,
                               hint="give %s in UTF-8%s" % (flag, ", or the body on stdin"
                                                              if flag == "--body" else ""))


def check_args(to, title, re_, body, into=None):
    """The usage errors of a post's options, before anything is read: (the --to tokens, the
    stripped title, the --re ID). A config error (exit 3) each. A bare member's name stays
    bare in the tokens: post() takes it as @<name> once it has seen the tree; exact bare
    "all" is normalized to "@all" (PowerShell splats @all). into: --into, checked here for
    UTF-8 only (file_parts checks the rest)."""
    check_utf8([("--title", title), ("--body", body), ("--re", re_), ("--into", into)]
               + [("--to", arg) for arg in to or ()])
    title = title.strip()
    if not title:
        raise VCharonError("config", "--title is empty", hint="give a one-line --title")
    problem = entries.one_line_problem(title)
    if problem:
        raise VCharonError("config", "--title: %s" % problem, hint="give a one-line --title "
                           "of plain text")
    if re_ is not None and re_.startswith("@"):
        # @mac-web#3 for mac-web#3: the address's form, given by habit
        re_ = re_[1:]
    if re_ is not None and entries.parse_id(re_) is None:
        raise VCharonError("config", "--re: %s isn't an ID (<name>#<n>)" % pathrules.show(re_),
                           hint="give --re as <name>#<n>, the ID of the entry you answer")
    tokens = [t for arg in to or () for t in re.split(r"[\s,]+", arg.strip()) if t]
    if not tokens:
        raise VCharonError("config", "--to is required: @<name> ..., or @all",
                           hint="give --to @<name>, or @all as the leader")
    tokens = [entries.ALL if t == "all" else t for t in tokens]
    for token in tokens:
        if is_bare(token):
            continue
        problem = entries.to_problem(token)
        if problem:
            raise VCharonError("config", "--to: %s" % problem, hint="give --to @<name> ...")
    if body is not None and not body.strip():
        raise VCharonError("config", "the body is empty",
                           hint="give --body TEXT, --body-file PATH, or the body on stdin")
    return tokens, title, re_


def is_bare(token):
    """Whether a --to token is a member's name without its @."""
    return not token.startswith("@") and entries.to_problem("@" + token) is None


def members_in(tree):
    """The member folders' names in a channel tree, sorted."""
    try:
        names = os.listdir(tree)
    except OSError:
        return []
    return sorted(n for n in names if pathrules.writer_problem(n) is None
                  and os.path.isdir(os.path.join(tree, n)))


def resolve_to(to, tree, channel=None):
    """The --to tokens with each bare member's name as @<name>; a bare name that isn't a
    member's folder in the tree is refused, naming the members."""
    out = []
    for token in to:
        if not is_bare(token):
            out.append(token)
            continue
        if not os.path.isdir(os.path.join(tree, token)):
            members = members_in(tree)
            raise _refuse("--to %s: not a member of %s (members: %s)"
                          % (token, channel or "this channel", ", ".join(members) or "none"),
                          "address one of the members above, by name or as @<name>; @all is "
                          "the leader's")
        out.append("@" + token)
    return out


def default_fix(kind_):
    """A refused --into's way out: where a post without --into goes, RESULTS.md, or in a lobby
    the day file, which RESULTS.md isn't."""
    if kind_ is kinds.LOBBY:
        return "leave out --into: a lobby post goes into your day file %sYYYY-MM-DD.md" % (
            kinds.DAY_PREFIX)
    return "post into %s" % entries.RESULTS_FILE


def file_parts(file):
    """--into's name as path parts below the own folder: a name, or a subfolder's file with /
    (or \\). A usage error for an absolute path, an empty part, . or .., which would leave
    the own folder or name it oddly, and for a part a Windows or macOS member can't hold: one
    such file makes every such member's sync refuse the whole tree."""
    parts = file.replace("\\", "/").split("/")
    if (os.path.isabs(file) or file.startswith(("/", "\\")) or any(":" in p for p in parts)
            or any(p in ("", ".", "..") for p in parts)):
        raise VCharonError("config", "--into %s: a file of your own folder, as a name below "
                           "it (RESULTS.md, notes/run.md)" % pathrules.show(file),
                           hint="give --into as a .md file's name in your own folder; the "
                           "body comes from --body, --body-file or stdin, never from --into")
    for part in parts:
        for osn in ("windows", "darwin"):
            problem = pathrules.part_problem(part, osn)
            if problem:
                raise VCharonError("config", "--into %s: %s" % (pathrules.show(file), problem),
                                   hint="pick a name every member's OS can hold")
    return parts


def check_own(own, tree=None):
    """The own folder itself, and tree (a remote member's local tree) above it, lstat'ed: a
    symlink (or a Windows junction) there is refused (unsafe_path), as file_below refuses one
    below it: the post would write wherever it points. A missing one is post()'s to
    refuse."""
    for path in ([tree] if tree is not None else []) + [own]:
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            continue
        except OSError as e:
            raise fsops.error(e, path)
        if fsops.kind(st) == fsops.LINK:
            raise VCharonError("unsafe_path", "%s is a symlink: a post never writes through "
                               "one" % path, "remove the link by hand (vcharon never makes "
                               "one there), then post again")


def file_below(own, parts, kind_=kinds.WORK):
    """The path of --into's parts below the existing own folder own, checked part by part
    with lstat: a symlink anywhere on the way, or something that isn't a folder, is refused
    (unsafe_path), since the post would write through it, outside the tree, and the numbering
    (entries.md_files) never reads through a link. A missing subfolder is refused too: make it
    first. The file itself may be missing; there, it must be a regular file. kind_: the
    channel's, for the fix (default_fix)."""
    path = own
    for i, part in enumerate(parts):
        path = os.path.join(path, part)
        last = i == len(parts) - 1
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            if last:
                return path
            sub = "/".join(parts[:i + 1])
            raise _refuse("%s/ isn't in your own folder %s" % (sub, own),
                          "make %s/ in your own folder first, or %s"
                          % (sub, default_fix(kind_)))
        except OSError as e:
            raise fsops.error(e, path)
        kind = fsops.kind(st)
        if kind == fsops.LINK:
            raise VCharonError("unsafe_path", "%s is a symlink: a post never writes through "
                               "one" % path, "remove the link from your own folder, then post "
                               "again")
        if kind != (fsops.FILE if last else fsops.DIR):
            raise VCharonError("unsafe_path", "%s isn't a %s" % (path, "file" if last
                                                                  else "folder"),
                               "post into another name")
    return path


def body_from(data, source="stdin"):
    """The body from stdin's or --body-file's bytes; utf-8-sig: a body saved by a Windows
    editor may start with a BOM."""
    where = "on stdin" if source == "stdin" else "in %s" % source
    try:
        body = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise VCharonError("config", "the body %s isn't UTF-8" % where,
                           hint="give the body in UTF-8, or with --body")
    if not body.strip():
        raise VCharonError("config", "the body is empty",
                           hint="give --body TEXT, --body-file PATH, or the body on stdin")
    return body


def _read_body_file(path, max_entry):
    """Reads --body-file PATH (other than '-'), rejecting directories and bounding reads to
    max_entry + 4 bytes (3-byte UTF-8 BOM + 1 overflow byte) so huge files or FIFOs fail
    cleanly with too_big without OOM."""
    shown = pathrules.show(path)
    if not path:
        raise VCharonError("config", "--body-file is empty",
                           hint="give a file path, or '-' for stdin")
    if os.path.isdir(path):
        raise VCharonError("config", "--body-file %s is a directory" % shown,
                           hint="give a file path, or '-' for stdin")
    cap = max_entry + 4
    try:
        with open(path, "rb") as f:
            data = f.read(cap)
    except FileNotFoundError:
        raise VCharonError("not_found", "--body-file %s doesn't exist" % shown,
                           hint="check the path")
    except OSError as e:
        raise fsops.error(e, shown)
    if len(data) >= cap:
        raise _too_big("the body in %s is over %s; an entry file holds at most %s in this "
                       "channel" % (shown, charter.size_text(max_entry),
                                    charter.size_text(max_entry)), BODY_HINT)
    return body_from(data, source="--body-file")


def _too_big(text, hint):
    return VCharonError("too_big", text, hint)


BODY_HINT = ("shorten it: put long output in a file outside the channel, and say in the body "
             "where it is")
FILE_HINT = "post into a new file of your own folder: add --into NAME.md (RESULTS-2.md, say)"


def limit_check(own, limits, freed=None):
    """entries.post's check for the channel's limits (charter): the entry file and the own
    folder, as they would be after the post. Refused (too_big) over either. freed(path): the
    files a post that creates path deletes after it (a lobby's cleanup), counted out of the
    folder: else a folder near its limit would refuse the very post that makes room."""
    max_entry = limits["max_entry_kb"] * charter.KB
    max_bytes, max_files = limits["max_mb"] * charter.MB, limits["max_files"]

    def check(path, after):
        if after > max_entry:
            raise _too_big("%s would hold %s with this entry; an entry file holds at most %s "
                           "in this channel" % (path, charter.size_text(after),
                                                charter.size_text(max_entry)), FILE_HINT)
        size, files = charter.folder_total(own)
        try:
            st = os.lstat(path)
            size -= st.st_size
        except FileNotFoundError:
            files += 1
            for gone in freed(path) if freed is not None else ():
                try:
                    size -= os.lstat(gone).st_size
                    files -= 1
                except OSError:
                    continue
        text = charter.over(size + after, files, max_bytes, max_files)
        if text is not None:
            raise _too_big("with this entry your folder %s would hold %s" % (own, text),
                           charter.folder_hint(own, max_bytes, max_files))

    return check


def _leader_label(chain, channel, name=None, note_former=False):
    """The leader description for a leader-only post refusal (@all or STEPS.md)."""
    if chain.tied:
        return charter.tied_text(channel, chain.tied, chain.term)
    if note_former and name is not None and chain.former(name) and chain.leader is not None:
        return "%s since term %d" % (chain.leader, chain.term)
    return chain.leader or "MEMBER.md names none"


def post(path, me, to, title, re_=None, body="", clock=None, limits=None, channel=None,
         kind_=kinds.WORK, day=False, done=None, warnings=None):
    """Posts one entry as me into the .md file path, in me's own folder; to and title as
    check_args returns them. Returns (the entry's ID, its time). Refuses (VCharonError)
    as the module's docstring says, writing nothing. clock: time.time, looked up when it
    posts (tests fake it). limits: the channel's (charter); a body bigger than its entry
    limit is refused first, the entry file and the own folder as they would be after the post
    under the folder's lock. kind_: the channel's (kind), whose @all rule applies. day: path
    names a day file of kind_ (a lobby post with no --into), whose checks hold for every
    date: the entry goes into the day file of its heading's date, chosen under the lock, and
    the post that creates it then runs the cleanup (kind.cleanup_for). done: a dict, if
    given, gets "path" (the file written), "to" (the to: tokens written), "removed" (the names
    the cleanup deleted) and "failed" ([(name, why)] of the deletes that failed)."""
    if limits is not None:
        max_entry = limits["max_entry_kb"] * charter.KB
        size = len(body.encode("utf-8"))
        if size > max_entry:
            raise _too_big("the body is %s; an entry file holds at most %s in this channel"
                           % (charter.size_text(size), charter.size_text(max_entry)),
                           BODY_HINT)
    path = os.path.abspath(path)
    shown = path
    if not os.path.isdir(os.path.dirname(path)):
        # a remote member's own folder alone is gone: its rejoin finds the folder on the
        # server. A local member's is the caller's to refuse (membership.check_tree): join refuses
        # the record of a folder the channel no longer has, so its fix is the leave
        raise _refuse("no folder for %s: post into your own folder" % shown,
                      "join the channel again, with the --project and --role you joined with")
    base = os.path.basename(path)
    if base.casefold() in (entries.MEMBER_FILE.casefold(), entries.CHANNEL_FILE.casefold()):
        raise _refuse("%s is vcharon's to write" % base, default_fix(kind_))
    # then a twin refusal, which points at the folder or file to use, wherever it is
    found = twin(path)
    if found is not None and found[0] == "refuse":
        raise _refuse(found[1], "remove or rename one of those names in your own folder, then "
                      "post again")
    own = entries.own_folder(path)
    if own is None:
        raise _refuse("%s: not in a channel member's folder (no %s in its folder or above)"
                      % (shown, entries.MEMBER_FILE),
                      "join the channel again, with the --project and --role you joined with: "
                      "a rejoin writes %s" % entries.MEMBER_FILE)
    name = os.path.basename(own)
    if not base.endswith(".md"):
        raise _refuse("%s: entries go in .md files (the watcher and the numbering read only "
                      "those)" % base, default_fix(kind_))
    if pathrules.writer_problem(name) is not None:
        raise _refuse("%s: the own folder's name %s isn't a member's name" % (shown, name),
                      "ask the user")
    mine = member_of_tree(own)
    if mine is not None and mine != name:
        raise _refuse("%s: that is %s's folder, not yours (a copy of the other members' folders "
                      "is never sent back)" % (shown, name), "post into your own folder, %s/"
                      % mine)
    if me != name:
        raise _refuse("%s is %s's folder, not %s's" % (shown, name, me),
                      "post only in your own folder")
    tree = os.path.dirname(own)
    to = resolve_to(to, tree, channel)
    if entries.ALL in to:
        # by the charters' terms in the tree, MEMBER.md's leader: while it holds none (a
        # remote member before its first pull): a new entry's @all is the leader's
        chain = charter.chain(tree, leader_of(own))
        if not kind_.may_post_all(name, None, chain):
            leader = _leader_label(chain, channel or os.path.basename(tree), name,
                                   note_former=True)
            raise _refuse("@all is the leader's (%s)" % leader,
                          "address members by name: --to @<name> ...")
    for token in to:
        if token != entries.ALL and not os.path.isdir(os.path.join(tree, token[1:])):
            if warnings is not None:
                warnings.append({
                    "code": "unknown_member",
                    "message": proto._printable(
                        "%s has no folder in %s yet: posted anyway (it may not have synced)"
                        % (token, tree)),
                    "fix": None,
                })
            else:
                print("note: %s has no folder in %s yet: posted anyway (it may not have synced)"
                      % (token, platform.tilde(tree)), file=sys.stderr)
    if found is not None:
        if warnings is not None:
            warnings.append({"code": "collision", "message": proto._printable(found[1]),
                             "fix": None})
        else:
            print("note: %s" % found[1], file=sys.stderr)
    if done is None:
        done = {}
    done.update(path=path, to=to, removed=[], failed=[])
    path_for = after = None
    if day:
        def path_for(when):
            done["path"] = os.path.join(own, kind_.day_file(when))
            # by name the pattern's checks above hold; a link or a folder in its place, never
            # written through, is refused as file_below refuses one
            st = _lstat(done["path"])
            if st is not None and fsops.kind(st) != fsops.FILE:
                raise VCharonError("unsafe_path", "%s isn't a regular file" % done["path"],
                                   "remove it from your own folder, then post again")
            return done["path"]

        def after(written, created):
            removed, failed = kinds.cleanup(kind_.cleanup_for(own, written, created))
            done["removed"] += removed
            done["failed"] += failed

    freed = (lambda p: kind_.cleanup_for(own, p, True)) if day else None
    check = limit_check(own, limits, freed) if limits is not None else None
    try:
        return entries.post(path, own, name, title, to, re_, body, clock=clock or time.time,
                            check=check, path_for=path_for, after=after)
    except OSError as e:
        raise fsops.error(e, done["path"])


def _lstat(path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


# --- post command: STEPS.md check, host-alias warning, send_post ---

# the rules keep machine details out of a channel (the guide's rules topic); a post's own
# command line is the one place vcharon can see one going in, so it warns there
HOST_WARN = ("WARN entry %s names %s: an ssh alias or host name this machine uses; the rules keep "
             "ssh aliases and host names out of the channel")
HOST_FIX = ("  fix: if that is the ssh alias, post a correction entry without it, with --re %s; "
            "if it names something else here, nothing to do")
# a failed send's fix when the server may answer later: the entry waits for the next sync
SEND_LATER_HINT = ("  fix: the entry is saved in your folder; your watcher sends it, or once the "
                   "server answers, run: vcharon sync %s")
# any other failure's: the up job's own fix, since no sync can send it until that is done
SEND_BLOCKED_HINT = "  fix: the entry is saved in your folder, but no sync sends it until: %s"


def _ssh_hosts(cfg, records):
    """The ssh aliases and host names this machine's vcharon uses: the host part of each join
    record's server (records) and of each config job's destination (user@, ssh:// and :port
    taken off), one of each name whatever its case."""
    dests = [job.ssh for job in cfg.jobs.values()] + [r["ssh"] for r in records]
    hosts = {}
    for dest in dests:
        if not isinstance(dest, str):
            continue
        host = dest.removeprefix("ssh://").rpartition("@")[2]
        if host.startswith("["):
            host = host[1:].partition("]")[0]
        elif host.count(":") == 1:
            host = host.partition(":")[0]
        # a one-letter alias would match every "a" in a sentence
        if len(host) > 1:
            hosts.setdefault(host.casefold(), host)
    return set(hosts.values())


def _channel_words(cfg, channel, records, tree):
    """The casefolded words a channel's entries name anyway: the channel's name, this box's,
    and each '-'-joined run of parts of every member name (the tree's folders, records' names
    and leaders), so a box, project or role is in it whole, plus the records' projects and
    roles. records: this machine's records of the channel only. An alias that is one of these
    is no news in an entry."""
    names = [r[k] for r in records for k in ("name", "leader")]
    try:
        names += [n for n in os.listdir(tree) if os.path.isdir(os.path.join(tree, n))]
    except OSError:
        pass
    words = {channel, cfg.box_name}
    words.update(r[k] for r in records for k in ("project", "role") if r[k])
    for name in names:
        parts = name.split("-")
        words.update("-".join(parts[i:j]) for i in range(len(parts))
                     for j in range(i + 1, len(parts) + 1))
    return {w.casefold() for w in words}


def hosts_in(text, hosts):
    """The names among hosts that text holds as a whole word, case-insensitively, as written in
    hosts, sorted. A word goes on through ASCII letters, digits, '_' and '-', and through a '.'
    with one of those after it: "devbox" is in "sent to devbox.", "me@devbox:22" and
    "已发送到devbox。", but not in "devbox-2", "my-devbox" or "devbox.example.com" (a name of
    its own, whose own entry in hosts matches it); never at a server:~ (platform.SERVER_HOME),
    vcharon's own word for the server's home."""
    found = set()
    for host in hosts:
        pattern = r"(?<![\w-])(?<![\w-]\.)%s(?![\w-])(?!\.[\w-])" % re.escape(host)
        # ASCII: a name written next to Chinese text (no space between) is still a word
        for m in re.finditer(pattern, text, re.IGNORECASE | re.ASCII):
            # vcharon's own server:~ (a path under the server's home, quoted from its lines)
            # names no host, even for an alias spelled "server"
            if not text.startswith(platform.SERVER_HOME, m.start()):
                found.add(host)
                break
    return sorted(found)


def _warn_hosts(cfg, record, tree, id_, title, body, warnings=None):
    """A WARN on stderr (or structured warning when warnings list is given) when the posted
    entry's title or body names an ssh alias or host name of this machine's vcharon
    (_ssh_hosts), other than a word the channel names anyway (_channel_words): the entry
    stands, and a correction is a new entry. The user sees the name on its own terminal only.
    Never fails: a record that can't be read only leaves its names out, since the entry is
    written already."""
    records = membership.records(skip_unreadable=True)
    # only this channel's: a project or role of another channel's membership isn't named in
    # this one's entries, so an alias equal to it still warns
    known = _channel_words(cfg, record["channel"],
                           [r for r in records if r["channel"] == record["channel"]], tree)
    hosts = {h for h in _ssh_hosts(cfg, records) if h.casefold() not in known}
    found = hosts_in("%s\n%s" % (title, body), hosts)
    if found:
        if warnings is not None:
            warnings.append({
                "code": "host_name",
                "message": (HOST_WARN % (id_, ", ".join(found))).removeprefix("WARN "),
                "fix": (HOST_FIX % id_).strip().removeprefix("fix: "),
            })
        else:
            print(HOST_WARN % (id_, ", ".join(found)), file=sys.stderr)
            print(HOST_FIX % id_, file=sys.stderr)
            sys.stderr.flush()


def send_post(channel, record, flags, quiet=False):
    """A remote member's post goes to the server at once: its section's up job, in this
    process, its sync lines kept back. The entry is written already, so nothing here fails the
    post: a running watcher's round holds the job's lock and sends it itself (a note), and any
    other failure is a WARN with its error. Returns (sent, warnings) where warnings is a list
    of {"code", "message", "fix"} dicts; when quiet is True (--json), nothing is printed to
    stdout or stderr."""
    job = membership.section_of(record) + ".up"
    code, error_code, message, hint, log = sync.run_quiet(job)
    if code == 0:
        if not quiet:
            command.say("sent to %s" % record["ssh"])
        return True, []
    if code == proto.EXIT["busy"]:
        msg = "a sync of %s is running (your watcher's): it sends the entry" % channel
        if not quiet:
            print("note: " + msg, file=sys.stderr)
        return False, [{"code": "busy", "message": msg, "fix": None}]
    if error_code is not None:
        first_shown = (platform.tilde_text(message).splitlines() or [""])[0] if message else ""
        first_whole = (message.splitlines() or [""])[0] if message else ""
        summary_shown = "%s: %s" % (error_code, first_shown)
        summary_whole = "%s: %s" % (error_code, first_whole)
    else:
        summary_shown = summary_whole = "vcharon sync of %s exited with %d" % (job, code)
    # the short-lived errors (the connection, a file changed during the run, an aborted run)
    # go away by themselves, so the next sync sends the entry
    if hint is None or error_code in command.RETRYABLE_CODES:
        fix_shown = fix_whole = SEND_LATER_HINT % " ".join([channel] + flags)
    else:
        fix_shown = SEND_BLOCKED_HINT % proto.shown_hint(hint)
        fix_whole = SEND_BLOCKED_HINT % str(hint)
    if not quiet:
        print("WARN not sent to %s: %s" % (record["ssh"], summary_shown), file=sys.stderr)
        print(client_env.runnable(fix_shown), file=sys.stderr)
        if log:
            print("  log: %s" % platform.tilde(log), file=sys.stderr)
    return False, [{
        "code": error_code or "failed",
        "message": proto._printable("not sent to %s: %s" % (record["ssh"], summary_whole)),
        "fix": proto._printable(client_env.runnable(fix_whole.strip().removeprefix("fix: "))),
    }]


def main(args, run, stdin_bytes):
    """vcharon post C: an entry into a .md file of your own folder: RESULTS.md (a lobby's day
    file), --into's, or the leader's STEPS.md (--steps)."""
    to, title, re_ = check_args(args.to, args.title, args.re, args.body, args.into)
    if args.steps and args.into is not None:
        raise VCharonError("config", "--steps is --into %s: give one of them"
                           % entries.STEPS_FILE, hint="leave out --into, or --steps")
    file = (entries.STEPS_FILE if args.steps
            else entries.RESULTS_FILE if args.into is None else args.into)
    parts = file_parts(file)
    from_stdin = args.body is None and (args.body_file is None or args.body_file == "-")
    if from_stdin and command.stdin_is_terminal():
        # never wait for a body typed on the terminal: an agent would hang
        msg = ("--body-file - reads stdin, and stdin is a terminal"
               if args.body_file == "-"
               else "no --body or --body-file, and stdin is a terminal")
        raise VCharonError("config", msg,
                           hint="give --body TEXT, --body-file PATH, or the body on stdin: a "
                           "file, or a quoted heredoc (<<'EOF')")
    cfg = command.load_config()
    record = membership.membership(args.channel, args.project, args.role)
    flags = membership.member_flags(record)
    kind_ = kinds.of(record)
    steps = len(parts) == 1 and parts[0].casefold() == entries.STEPS_FILE.casefold()
    if steps and not kind_.has_plan:
        # a lobby has no plan: a usage error, as close and create of it are
        raise VCharonError("config", "a lobby has no plan",
                           hint="post without %s" % ("--steps" if args.steps
                                                     else "--into %s" % file))
    # a lobby's day file is named here from this clock reading, for post()'s checks; the
    # entry goes into the one of its heading's date, chosen under the post lock
    today = kind_.day_file(entries.stamp(time.time()))
    day = args.into is None and not args.steps and today is not None
    if day:
        parts = [today]
    if args.no_sync and record["ssh"] is None:
        raise VCharonError("config", "--no-sync is for a remote member; you are a local member "
                           "of %s" % args.channel, hint="leave out --no-sync")
    limits = membership.channel_limits(record)
    name = record["name"]
    tree, synced = membership.tree_of(cfg, record)
    if steps:
        chain = membership.chain_of(record, tree)
        if chain.leader != name:
            # --steps, or --into STEPS.md at the top of the own folder: the leader's by the
            # charters' terms, so a former leader's plan stays as it was
            leader = _leader_label(chain, args.channel)
            raise channels.refused(
                "%s is the leader's (%s): its plan" % (entries.STEPS_FILE, leader),
                "leave out %s: your entries go into %s"
                % ("--steps" if args.steps else "--into %s" % file, entries.RESULTS_FILE))
    own = os.path.join(tree, name)
    membership.check_tree(record, tree, synced, own)
    check_own(own, tree if synced else None)
    # a remote member's missing own folder is post()'s to refuse, with the rejoin as its fix
    path = (file_below(own, parts, kind_) if os.path.isdir(own)
            else os.path.join(own, *parts))
    if args.body is not None:
        body = args.body
    elif args.body_file is not None and args.body_file != "-":
        body = _read_body_file(args.body_file, limits["max_entry_kb"] * charter.KB)
    else:
        body = body_from(stdin_bytes())
    as_json = bool(getattr(args, "json", False))
    warnings = [] if as_json else None
    done = {}
    id_, when = post(path, name, to, title, re_, body, limits=limits,
                     channel=args.channel, kind_=kind_, day=day, done=done,
                     warnings=warnings)
    if day:
        parts = [os.path.basename(done["path"])]
    rel_file = "/".join([name] + parts)
    if as_json:
        for failed, why in done["failed"]:
            msg = (membership.REMOVE_FAILED % (failed, kinds.KEEP_DAYS, why)).strip()
            warnings.append({"code": "cleanup",
                             "message": proto._printable(msg.removeprefix("note:").strip()),
                             "fix": None})
        _warn_hosts(cfg, record, tree, id_, title, body, warnings=warnings)
        if record["ssh"] is None:
            sent = None
        elif args.no_sync:
            sent = False
        else:
            sent, send_warns = send_post(args.channel, record, flags, quiet=True)
            warnings.extend(send_warns)
        return run.emit_json({
            "ok": True,
            "channel": args.channel,
            "id": id_,
            "title": title,
            "file": rel_file,
            "to": list(done["to"]),
            "re": re_,
            "time": when,
            "sent": sent,
            "server": record["ssh"],
            "removed": list(done["removed"]),
            "warnings": warnings,
        })
    # "into" the file, "to" the addressees, as leave's LEAVE line, so the file isn't read as
    # an address
    print("posted %s — %s into %s, to %s at %s" % (id_, title, rel_file,
                                                   " ".join(done["to"]), when))
    for removed in done["removed"]:
        print(membership.REMOVED_OLD % (removed, kinds.KEEP_DAYS))
    sys.stdout.flush()
    for failed, why in done["failed"]:
        print(membership.REMOVE_FAILED % (failed, kinds.KEEP_DAYS, why), file=sys.stderr)
    sys.stderr.flush()
    _warn_hosts(cfg, record, tree, id_, title, body)
    if record["ssh"] is not None and not args.no_sync:
        send_post(args.channel, record, flags)
    return 0
