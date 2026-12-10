"""Channel memberships, naming, join records, channels.d/ sections, watcher locks and the
channel-root client facade (DESIGN, "Which membership", "Create, join, leave, close"); client."""

from __future__ import annotations

import copy
import json
import os
import re
import sys

from . import (
    channels,
    charter,
    client_env,
    config,
    entries,
    fsops,
    pathrules,
    plan,
    platform,
    ssh,
)
from . import kind as kinds
from .lock import Lock
from .mailbox import snapshot
from .proto import VCharonError

RECORD_VERSION = 1
# project and role: the parts that rebuild the name, and find the membership again (DESIGN,
# "Which membership"). format and limits: the channel's (charter), from the list reply at join
# or create's own
RECORD_KEYS = ("version", "channel", "name", "leader", "ssh", "remote", "machine", "project",
               "role", "format", "limits")
# a lobby member's record has this one too ("lobby"); a record without it is a work channel's
RECORD_KIND = "kind"
# a membership in the server's shared root has this one too (true); a record without it is in
# the root in the home (DESIGN, "The shared root")
RECORD_SHARED = "shared"
# a member's name: <box>-<project>[-<role>], at most 10 + 1 + 14 + 1 + 6 = 32
PROJECT_MAX = 14
_ROLE = re.compile(r"\A[a-z0-9]{1,6}\Z")
_NOT_NAME = re.compile(r"[^a-z0-9_]+")
# the fix of leave's and close's refusal while the watcher's lock is held
WATCHING_FIX = ("stop the watcher with vcharon unwatch %s %s (a create, join, leave or "
                "close: let it end), then run this again")
# what a lobby post's cleanup prints
REMOVED_OLD = "  removed %s (older than %d days)"
REMOVE_FAILED = ("note: couldn't delete %s (older than %d days): %s; your folder may stay over "
                 "its limit until it is deleted")
# A channel section's up never creates: a missing root is a closed channel, or the own
# folder gone at the server. Never stage.ROOT_HINT's "create it": an agent following it would
# make the closed channel again by hand. vcharon sync and doctor (sync.channel_gone_hint), read,
# post, lead and a local member's watch print it, with the channel and name_flags. Its start is a
# constant of its own: the watcher tells a gone channel by it (EXIT closed), and the
# commands after it are printed as the box runs vcharon (client_env.runnable), not as written.
# The steps name the guide's rule before the leave: in a work channel with no CLOSED, the folder
# may have gone by hand or as idle, and the agent asks its user before it leaves (vcharon
# agent-guide end, "The channel is gone"); a lobby has no CLOSED, and its members just leave.
CHANNEL_GONE_PREFIX = "the channel is closed, or your folder in it is gone: "
GONE_STEPS = ("in a work channel with no CLOSED, ask your user first (vcharon agent-guide end); "
              "then run: vcharon leave %s %s")
CHANNEL_GONE_HINT = CHANNEL_GONE_PREFIX + GONE_STEPS
# the code of channels.shared_root's refusal of a folder it found
SHARED_CHECK_CODE = "unsafe_dir"


# --- names ---

def project_of(cwd):
    """The name of the nearest folder, walking up from cwd, that holds .git (a directory, or a
    worktree's .git file), a .svn directory or a .hg directory: a checkout's root (SVN 1.7 and
    later keep one .svn, at the root); cwd's own name when there's none. In Python, never by
    running git, svn or hg."""
    return os.path.basename(project_folder(cwd))


def project_folder(cwd):
    """The folder whose name project_of gives: the checkout's root, else cwd itself."""
    return project_source(cwd)[0]


def project_source(cwd):
    """(the folder project_of names, the mark that made it a checkout's root: ".git", ".svn" or
    ".hg"; None when no folder from cwd up holds one, and the folder is cwd itself)."""
    folder = os.path.abspath(cwd)
    while True:
        if (os.path.isdir(os.path.join(folder, ".git"))
                or os.path.isfile(os.path.join(folder, ".git"))):
            return folder, ".git"
        for mark in (".svn", ".hg"):
            if os.path.isdir(os.path.join(folder, mark)):
                return folder, mark
        up = os.path.dirname(folder)
        if up == folder:
            return os.path.abspath(cwd), None
        folder = up


# the undo project_note names, by verb: the name is taken by then, and a second join or create
# with --project would make a second membership, not rename the first (DESIGN, "Member names")
PROJECT_UNDO = {
    "join": "if that is the wrong project: vcharon leave %s %s (then join again with "
            "--project P)",
    "create": "if that is the wrong project: vcharon close %s %s (then create it again with "
              "--project P)"}


def project_note(verb, channel, project, role, cwd=None, undo=True):
    """The line join and create (verb) print when the project part comes from the folder, not
    --project: where it came from, and, with undo (a new name), the command that undoes it; a
    rejoin's name is settled, and so is that of a join that takes back a folder this machine
    left (a lobby's), so its member isn't offered a leave at each session. In a
    workspace of checkouts, the name changes with the folder the agent starts in, and nothing
    else says so. Printed on this box only: it may name a path, which no channel file may
    hold. The flags are built here: the record isn't written yet."""
    folder, mark = project_source(cwd or os.getcwd())
    if mark is None:
        where = "this folder's name (no .git, .svn or .hg here or above)"
    else:
        # escaped alone: runnable() must never see the path, which may hold any text
        where = "the checkout %s (%s)" % (pathrules.printable(platform.tilde(folder)), mark)
    head = "  note: project %s is %s" % (project, where)
    if not undo:
        return head
    return head + "; " + client_env.runnable(PROJECT_UNDO[verb] % (channel, flags(project, role)))


def check_not_home(cwd=None):
    """Refused when the folder that would name a new member is the home folder (the user's own
    folder, or a home kept in git for its dotfiles): its name is the OS user name, which then
    lands in the member's name, its folder and every ID, and no channel file may hold one
    (DESIGN, "Member names")."""
    folder = project_folder(cwd or os.getcwd())
    try:
        is_home = os.path.samefile(folder, platform.home())
    except OSError:
        return
    if is_home:
        # in brackets, so the line still reads with the home shown as ~ (show_error)
        raise VCharonError("config", "the project's name would come from your home folder "
                           "(%s), whose name is your user name: give --project" % folder,
                           hint="for example: --project web")


def clean_project(text):
    """Lowercased, every run of characters other than a-z, 0-9 and _ one "-", "-" stripped at
    both ends, cut to PROJECT_MAX, "-" stripped at the end again."""
    text = _NOT_NAME.sub("-", text.lower()).strip("-")
    return text[:PROJECT_MAX].rstrip("-")


def member_name(cfg, project=None, role=None, cwd=None):
    """<box>-<project>[-<role>]: join and create build a member's name, nothing else does. An
    exception to "never rely on the current directory" (DESIGN, "Launch rules"), on purpose: the
    name says where the agent works."""
    return member_parts(cfg, project, role, cwd)[0]


def member_parts(cfg, project=None, role=None, cwd=None):
    """(the member's name, its cleaned project, its role or None). The box is [vcharon] box,
    else the OS's word (cfg.box_name): never a host name."""
    check_role(role)
    p = project_part(project, cwd)
    name = "%s-%s" % (cfg.box_name, p) + ("-%s" % role if role else "")
    problem = pathrules.writer_problem(name)
    if problem:
        raise VCharonError("config", "the member's name %s: %s" % (name, problem),
                           hint="give a shorter --project or --role")
    return name, p, role or None


def check_role(role):
    if role is not None and not _ROLE.match(role):
        raise VCharonError("config", "--role %s: 1 to 6 characters, a-z and 0-9"
                           % pathrules.show(role), hint="pick another role")


def project_part(project=None, cwd=None):
    """The name's project part: --project's, else the checkout's root folder (project_of),
    cleaned."""
    p = clean_project(project if project is not None else project_of(cwd or os.getcwd()))
    if not p:
        raise VCharonError("config", "the project's name comes out empty: give --project",
                           hint="for example: --project web")
    return p


_UNSET = object()


def name_flags(channel, name, record=_UNSET):
    """The flags that find name's membership in a vcharon command: --project P [--role R], from
    the record. No record gets a placeholder that says so, never flags that would build
    another name."""
    if record is _UNSET:
        try:
            record = read_record(channel, name)
        except VCharonError:
            record = None
    if record is not None:
        return flags(record["project"], record["role"])
    return "<the --project and --role that make %s>" % name


def rejoin_hint(channel, alias, name):
    """The fix for a remote member's own folder that lost its files on this box: a rejoin,
    which pulls back from the server what this box lacks of it."""
    return ("vcharon join %s --server %s %s takes its files back from the server (a rejoin)"
            % (channel, alias, name_flags(channel, name)))


def check_channel(channel):
    problem = channels.channel_problem(channel)
    if problem:
        raise VCharonError("config", "%s: %s" % (pathrules.show(channel), problem),
                           hint="pick another channel name")


# --- which membership: channel + project + role (DESIGN, "Which membership") ---

def records(channel=None, skip_unreadable=False):
    """Every join record on this box, of channel if given, in file name order. A record that
    can't be read is an error, as read_record's: vcharon never guesses. skip_unreadable leaves
    out each record (and the folder) that can't be read instead, for a caller that only looks
    for names and must not fail."""
    try:
        files = sorted(os.listdir(records_dir()))
    except FileNotFoundError:
        return []
    except OSError as e:
        if skip_unreadable:
            return []
        raise fsops.error(e, records_dir())
    out = []
    for f in files:
        if f.startswith(".") or not f.endswith(".json"):
            continue
        ch, dot, name = f[:-len(".json")].partition(".")
        if not dot or (channel is not None and ch != channel):
            continue
        if channels.channel_problem(ch) or pathrules.writer_problem(name):
            continue
        try:
            record = read_record(ch, name)
        except VCharonError:
            if not skip_unreadable:
                raise
            continue
        if record is not None:
            out.append(record)
    return out


def flags(project, role):
    """--project P [--role R]."""
    return "--project %s%s" % (project, " --role %s" % role if role else "")


def member_flags(record):
    """["--project", P] (+ ["--role", R] when set) for record."""
    role = record["role"]
    return ["--project", record["project"]] + (["--role", role] if role else [])


def record_flags(record):
    """A record's flags, for a note or refusal that names a membership: --project P --role R,
    or --project P, no --role (a reader told only "--project P" may not see that it has none)."""
    return flags(record["project"], record["role"]) + ("" if record["role"] else ", no --role")


def is_membership(record, project, role):
    """Whether record is the membership of (its channel, project, role)."""
    return record["project"] == project and (record["role"] or None) == role


def _match(channel, project, role, found):
    mine = [r for r in found if is_membership(r, project, role)]
    if len(mine) > 1:
        raise channels.refused("%d records on this box are for %s %s: %s"
                               % (len(mine), channel, flags(project, role),
                                  ", ".join(r["name"] for r in mine)),
                               "ask the user which membership is this one")
    return mine[0] if mine else None


def find(channel, project, role):
    """The record of (channel, project, role) on this box, or None (DESIGN, "Which
    membership", step 1). join and create look here before they build a new name, so a box
    renamed after a join still finds the name it joined with."""
    return _match(channel, project, role, records(channel))


def membership(channel, project=None, role=None):
    """The record of the membership a command means, from the channel, the project
    (--project, else the current directory's) and the role (--role; none means the role-less
    membership): the three steps of (DESIGN, "Which membership"). Refused, with a fix line, when
    there is none or the role is missing."""
    check_channel(channel)
    check_role(role)
    project = project_part(project)
    all_records = records(channel)
    record = _match(channel, project, role, all_records)
    if record is not None:
        return record
    if role is None:
        roles = sorted(r["role"] for r in all_records
                       if r["project"] == project and r["role"])
        if roles:
            raise channels.refused("you are in %s from %s only with a role"
                                   % (channel, project),
                                   "pass %s" % " or ".join("--role %s" % r for r in roles))
    if all_records:
        hint = ("pass the --project and --role you joined with: %s"
                % "; ".join(flags(r["project"], r["role"]) for r in all_records))
    else:
        hint = ("join it first, with --server ALIAS (or --local on the machine that holds the "
                "channel): vcharon join %s --server ALIAS %s" % (channel, flags(project, role)))
    raise channels.refused("you aren't in %s as %s (no join record on this box)"
                           % (channel, flags(project, role)), hint)


def check_record_collision(channel, name, record, ident):
    """Refuses a create or join whose built member name collides with another membership's
    record on this machine (e.g. --project api-test and --project api --role test)."""
    if record is not None and not is_membership(record, ident["project"],
                                                ident.get("role") or None):
        raise channels.refused(
            "the name %s in %s belongs to another membership on this machine (%s)"
            % (name, channel, record_flags(record)),
            "choose a different --project or --role so the member name doesn't collide")


# --- records ---

def records_dir():
    # a folder of its own, so a record can't share a name with a job's state file
    return os.path.join(platform.state_dir(), "channels")


def record_path(channel, name):
    return os.path.join(records_dir(), "%s.%s.json" % (channel, name))


def read_record(channel, name):
    """The member's record (a dict), or None. One that can't be read is an error: vcharon never
    guesses which server a membership is on."""
    path = record_path(channel, name)
    hint = "check it; if the membership is gone, delete it"
    try:
        with open(path, "rb") as f:
            doc = json.loads(f.read().decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise VCharonError("config", "the record %s can't be read: %s" % (path, e), hint=hint)
    if (not isinstance(doc, dict)
            or sorted(set(doc) - {RECORD_KIND, RECORD_SHARED}) != sorted(RECORD_KEYS)
            or doc.get(RECORD_KIND, charter.LOBBY_KIND) != charter.LOBBY_KIND
            or doc.get(RECORD_SHARED, True) is not True
            or not isinstance(doc["project"], str)
            or not isinstance(doc["role"], (str, type(None)))
            or not isinstance(doc["format"], int) or isinstance(doc["format"], bool)
            or not isinstance(doc["limits"], dict)
            or doc["version"] != RECORD_VERSION or doc["channel"] != channel
            or doc["name"] != name
            or not all(isinstance(doc[k], str) for k in ("leader", "remote", "machine"))
            or not isinstance(doc["ssh"], (str, type(None)))):
        # an older vcharon's layout, or a hand edit. Every command of the channel reads every
        # record of it (find), so the record has to go first; a rejoin then writes a new one
        raise VCharonError("config", "the record %s has another shape" % path,
                           hint="ask your user: this record is from an older vcharon, or was "
                           "edited; they remove it, then run vcharon join %s --server ALIAS "
                           "--rejoin (or --local, for a channel on this machine) with the "
                           "--project and --role you joined with" % channel)
    return doc


def channel_limits(record):
    """The channel's limits from its join record, after the format check (charter.check):
    post, read, watch and sync run it first."""
    channel = record["channel"]
    where = "--local" if record["ssh"] is None else "--server %s" % record["ssh"]
    rejoin = ("vcharon join %s %s %s (a rejoin) writes it"
              % (channel, where, name_flags(channel, record["name"], record)))
    return charter.check(channel, record, limits_hint=rejoin)


def write_record(doc):
    path = record_path(doc["channel"], doc["name"])
    keys = RECORD_KEYS + tuple(k for k in (RECORD_KIND, RECORD_SHARED) if k in doc)
    data = json.dumps({k: doc[k] for k in keys},
                      ensure_ascii=False,
                      indent=1).encode("utf-8") + b"\n"
    folder = records_dir()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        raise fsops.error(e, folder) from e
    fsops.atomic_write(path, data, prefix=".", wrap_error=True)


def is_shared(record):
    """Whether record's membership is in the server's shared root."""
    return bool(record.get(RECORD_SHARED))


# --- a remote member's section and tree paths ---

def section_of(record):
    return "%s.%s" % (record["channel"], record["name"])


def section_path(cfg, section):
    return os.path.join(config.channels_dir(cfg.path), section + ".ini")


def local_text(section):
    """A remote member's local tree, as its section's mailbox.local spells it: one tree per
    (channel, member), never shared."""
    return os.path.join(client_env.joined_dir(), section)


def local_root(record):
    """A local member's channel folder as its watcher is given it (and keys its snapshot by):
    one spelling for the watch and for join's and create's first_look."""
    return os.path.abspath(os.path.expanduser(record["remote"]))


def tree_of(cfg, record):
    """(the channel's tree on this box, whether it's a remote member's copy): a local member's
    channel folder, or a remote member's local tree."""
    if record["ssh"] is None:
        return local_root(record), False
    return config.mailbox_of(section_of(record), cfg)[0], True


def own_of(cfg, record, section):
    if record["ssh"] is None:
        return os.path.join(record["remote"], record["name"])
    jobs = cfg.named(section)
    if not jobs:
        return None
    return plan.Ctx("local").resolve(jobs[0].mailbox.own_folder, "mailbox.local")


def chain_of(record, tree):
    """The work channel's charter.Chain of the tree on this box, the record's leader while it
    holds no charter (a remote member before its first pull)."""
    return charter.chain(tree, record["leader"])


def member_leader(path, name):
    """The leader: of MEMBER.md's entry name#1 at path; None for none. OSError when it can't
    be read."""
    return entries.header_of(entries.read_text(path), name, 1).get("leader")


def check_tree(record, tree, synced, own=None):
    """A local member's channel folder that is gone (the channel closed), or its own folder own
    in it (a post's): refused with the leave command, as the watcher refuses it. A rejoin can't
    bring either back (join refuses a record whose folder the channel no longer has), and
    reading or posting into nothing would only say "no such file". A remote member's copy stays
    until its leave."""
    if synced:
        return
    channel, name = record["channel"], record["name"]
    # the own folder is lstat'ed: a link there, dangling or not, is check_own's to refuse
    for path, what, look in [(tree, "the channel folder %s is gone", os.stat),
                             (own, "your folder %s in the channel is gone", os.lstat)]:
        if path is None:
            continue
        # only a folder that isn't there is gone, as the watcher decides: a stat refused for
        # another reason (a parent's permissions) is that error, never the leave fix
        try:
            look(path)
            continue
        except FileNotFoundError:
            pass
        except OSError as e:
            raise fsops.error(e, path) from None
        raise VCharonError("not_found", what % path,
                           CHANNEL_GONE_HINT % (channel, name_flags(channel, name, record)))


def write_section(cfg, section, alias, name, leader, remote_text, limits, kind_=kinds.WORK):
    """The section file of a remote member: its two jobs (config), with the channel's folder
    limits for up's check and down's skip; a lobby's also says so (mailbox.kind), since its
    down job has no max_deletes limit and the jobs are built from the section alone. Valid
    per-section JOB_SETTINGS overrides from an existing file are preserved."""
    text = ("[%s]\nssh            = %s\nmailbox.me     = %s\nmailbox.leader = %s\n"
            "mailbox.local  = %s\nmailbox.remote = %s\nmailbox.max_mb = %d\n"
            "mailbox.max_files = %d\n"
            % (section, alias, name, leader, local_text(section), remote_text,
               limits["max_mb"], limits["max_files"]))
    if kind_ is kinds.LOBBY:
        text += "mailbox.kind   = %s\n" % charter.LOBBY_KIND
    path = section_path(cfg, section)
    for key, value in config.section_overrides(path, section):
        text += "%s = %s\n" % (key, value)
    folder = os.path.dirname(path)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:
        raise fsops.error(e, folder) from e
    # leading dot: no reader takes it for a section
    fsops.atomic_write(path, text.encode("utf-8"), prefix=".%s." % section,
                       suffix=".ini.tmp", wrap_error=True)


def post_into(own, name, kind_, path, title, to, say, warn=None, **kw):
    """entries.post of an entry of name into path in the own folder own, or into the kind's
    day file instead when it has one (kind.day_file), and then the cleanup of the own folder's
    old day files (kind.cleanup_for), still under the lock: its lines are said after the post
    (say), a delete that failed goes to warn (or stderr when warn is None). kw: entries.post's.
    Returns (entries.post's (id, time), the path written)."""
    used = [path]

    def path_for(when):
        day_name = kind_.day_file(when)
        used[0] = path if day_name is None else os.path.join(own, day_name)
        return used[0]

    gone = []

    def after(written, created):
        gone.append(kinds.cleanup(kind_.cleanup_for(own, written, created)))

    got = entries.post(path, own, name, title, to, path_for=path_for, after=after, **kw)
    for removed, failed in gone:
        for n in removed:
            say(REMOVED_OLD % (n, kinds.KEEP_DAYS))
        for n, why in failed:
            line = REMOVE_FAILED % (n, kinds.KEEP_DAYS, why)
            if warn is not None:
                warn(line)
            else:
                print(line, file=sys.stderr)
                sys.stderr.flush()
    return got, used[0]


def announce(own, name, leader, kind_, title, body, say, warn=None):
    """join's JOIN or REJOIN, or leave's LEAVE, to the leader (to the member itself in a
    lobby), into RESULTS.md, or a lobby's day file, chosen under the post lock from the
    heading's clock reading; then that post's cleanup, if it made today's day file
    (post_into). Returns post_into's."""
    return post_into(own, name, kind_, os.path.join(own, entries.RESULTS_FILE), title,
                     [kind_.announce_to(name, leader)], say, warn=warn, body=body)


# --- locks ---

def watcher_snapshot(record_or_none, section, name, channel_dir=None):
    """The watcher's snapshot path of this membership, from the watcher's own snapshot_path
    (one rule, never a copy): a remote member's by its section, a local member's by its
    channel folder, which the watch passes as os.path.abspath(os.path.expanduser(dir)) and
    snapshot_path keys by its realpath."""
    if channel_dir is None:
        return snapshot.snapshot_path(None, name, section)
    return snapshot.snapshot_path(os.path.abspath(os.path.expanduser(channel_dir)), name)


def record_snapshot(record):
    """The watcher's snapshot path of record's membership (watcher_snapshot), as its watcher and
    leave's lock check find it."""
    section = section_of(record)
    if record["ssh"] is None:
        return watcher_snapshot(record, section, record["name"], record["remote"])
    return watcher_snapshot(record, section, record["name"])


def hold_watcher(snapshot_file, refusal):
    """The watcher's lock on <snapshot>.lock, taken without waiting and held until the caller
    releases it; refusal() is raised when a watcher (or a create, join, leave or close) holds it.
    Held, not checked once: a watcher started during the command would sync alongside it, and
    the two runs' job locks make one of them fail busy (DESIGN, "Create, join, leave,
    close"). The watcher started meanwhile exits 12 instead."""
    try:
        lk = snapshot.take_lock(snapshot_file)
    except OSError as e:
        raise fsops.error(e, snapshot_file + ".lock")
    if lk is None:
        raise refusal()
    return lk


def held_to_the_end(run, channel, name):
    """run(take)'s result, where take(snapshot, refusal) takes the watcher's lock (hold_watcher)
    and holds it until run returns, on every way out. When run fails and no record of name is
    left (none written, or undone), the lock file goes too (whoever made it: no watcher uses an
    unheld lock of a member with no record), so a refused create or join leaves nothing behind."""
    taken = []

    def take(snapshot_file, refusal):
        taken.append((hold_watcher(snapshot_file, refusal), snapshot_file + ".lock"))

    try:
        return run(take)
    except BaseException:
        if taken and not os.path.lexists(record_path(channel, name)):
            snapshot.drop_held(*taken.pop())
        raise
    finally:
        for lk, _path in taken:
            lk.release()


def _job_locks(section):
    return [os.path.join(platform.state_dir(), section + suffix + ".lock")
            for suffix in config.MAILBOX_JOBS]


def check_locks(record, section, channel):
    """leave's and close's: refused while this box's watcher of the membership, or a run of
    one of its jobs, holds its lock. Returns (the watcher's lock, now held by this process,
    the snapshot path it guards): released only at the end of the command. The job locks are
    only checked: the command's own sync takes them."""
    snapshot_file = record_snapshot(record)

    # the watcher's lock names the watcher first: it is what an agent forgets to stop; and its
    # holder's PID when it wrote one, as the watcher's exit-12 line does
    def watching():
        pid = Lock.holder_pid(snapshot_file + ".lock")
        return channels.refused("your watcher of %s in %s is running, or a create, join, leave "
                                "or close of it (%s.lock is held)%s"
                                % (record["name"], channel, snapshot_file,
                                   " (PID %d)" % pid if pid else ""),
                                WATCHING_FIX % (channel, name_flags(channel, record["name"],
                                                                    record)))

    lk = hold_watcher(snapshot_file, watching)
    try:
        for path in _job_locks(section) if record["ssh"] is not None else ():
            if snapshot.held(path):
                raise channels.refused("a sync of %s in %s is running (%s is held)"
                                       % (record["name"], channel, path),
                                       "wait for that sync to end, then run this again")
    except BaseException:
        lk.release()
        raise
    return lk, snapshot_file


# --- the server: over ssh, or this machine ---

class RemoteServer:
    """The channel root of the server at alias, over one connection; shared: its shared root
    (each call says "shared": true)."""

    def __init__(self, session, alias, hello, log, shared=False):
        self.session = session
        self.ssh = alias
        self.machine = hello.get("machine")
        self.os = hello.get("os")
        self.can_share = hello.get("shared_root") is True
        self.log = log
        self.shared = shared
        self.where = "%s's shared root" % alias if shared else alias

    def has_shared(self):
        """Whether the server can have a shared root, as its helper's hello says: the helper
        is what refuses one (channels.shared_root), so the client never asks one that can't."""
        return self.can_share

    def shared_root(self):
        """The same server's shared root, over the same connection."""
        twin = copy.copy(self)
        twin.shared, twin.where = True, "%s's shared root" % self.ssh
        return twin

    def _call(self, fn, args):
        if self.shared:
            args["shared"] = True
        try:
            return self.session.call(fn, args)
        except VCharonError as e:
            list_fixed(self, e)
            raise

    def list(self):
        try:
            return _listing(self._call("channel.list", {}))
        except VCharonError as e:
            if e.code == "protocol":
                self.session.mark_unhealthy()
            raise

    def claim(self, channel, name, create, lobby=False, claimer=None):
        args = {"channel": channel, "name": name, "create": create}
        if lobby:
            args["lobby"] = True
        if claimer is not None:
            args["claimer"] = claimer
        return self._call("channel.claim", args)

    def release(self, channel, name, keep_charter=False):
        args = {"channel": channel, "name": name}
        if keep_charter:
            args["keep_charter"] = True
        return self._call("channel.release", args)

    def remove(self, channel, name, lobby=False):
        args = {"channel": channel, "name": name}
        if lobby:
            args["lobby"] = True
        return self._call("channel.remove", args)

    def prune(self, channel, name, days, budget):
        result = self._call("channel.prune", {"channel": channel, "name": name, "days": days,
                                              "budget": budget})
        if not isinstance(result, dict):
            self.session.mark_unhealthy()
            raise VCharonError("protocol", "a malformed channel.prune result")
        return result

    def lead(self, channel, name, number, mode, when):
        return self._call("channel.lead", {"channel": channel, "name": name, "number": number,
                                           "mode": mode, "time": when})

    def has_left(self, channel, name):
        result = self._call("channel.has_left", {"channel": channel, "name": name})
        if not isinstance(result, dict) or not isinstance(result.get("left"), bool):
            self.session.mark_unhealthy()
            raise VCharonError("protocol", "a malformed channel.has_left result")
        return result["left"]


class LocalServer:
    """This machine's channel root, for a server member: the same functions, in-process;
    shared: its shared root."""

    ssh = None

    def __init__(self, log, shared=False):
        self.machine = platform.machine_id()
        self.shared = shared
        self.where = "this machine's shared root" if shared else "this machine"
        self.root = channels.root_path(shared)
        self.log = log

    def has_shared(self):
        return fsops.LINUX

    def shared_root(self):
        return LocalServer(self.log, shared=True)

    def _call(self, fn, *args, **kwargs):
        try:
            return fn(self.root, *args, **kwargs)
        except VCharonError as e:
            list_fixed(self, e)
            raise

    def list(self):
        return _listing(self._call(channels.list_channels))

    def claim(self, channel, name, create, lobby=False, claimer=None):
        return self._call(channels.claim, channel, name, create, lobby=lobby, claimer=claimer)

    def release(self, channel, name, keep_charter=False):
        return self._call(channels.release, channel, name, keep_charter=keep_charter)

    def remove(self, channel, name, lobby=False):
        return self._call(channels.remove, channel, name, lobby=lobby)

    def prune(self, channel, name, days, budget):
        return self._call(channels.prune, channel, name, days, budget)

    def lead(self, channel, name, number, mode, when):
        return self._call(channels.lead, channel, name, number, mode, when)

    def has_left(self, channel, name):
        return self._call(channels.has_left, channel, name)["left"]


# channels' fix lines that point at list's output, as runnable commands: %s is the server's
# --server ALIAS or --local (where_flag), which only the client knows
LIST_FIXES = {
    channels.NO_CHANNEL_FIX: "check the name: vcharon list %s",
    channels.DELETE_LEFT_FIX: "delete it by hand; until then it shows in: vcharon list %s",
    channels.VANISHED_FIX: "check it: vcharon list %s ; then run the close again",
}


def list_fixed(server, e):
    """e, its fix line put as LIST_FIXES' command for server's root when it is one of those."""
    fix = LIST_FIXES.get(e.hint) if isinstance(e.hint, str) else None
    if fix is not None:
        e.hint = fix % where_flag(server)
    return e


def _listing(result):
    if (not isinstance(result, dict) or not isinstance(result.get("channels"), list)
            or not isinstance(result.get("others"), list)):
        raise VCharonError("protocol", "a malformed channel.list result")
    return result


def find_channel(listing, channel, where):
    """The channel's listing entry, or None when the root has no such name. A name that is
    listed but isn't usable as a channel (it can't be read, or it's a symlink or a file) is
    refused: never taken for a channel that is gone (leave would then remove the
    membership)."""
    for ch in listing["channels"]:
        if ch.get("name") == channel:
            return ch
    for other in listing["others"]:
        if other.get("name") == channel:
            raise channels.refused("%s on %s isn't usable as a channel (%s)"
                                   % (channel, where, other.get("why")), "ask the user")
    return None


def leader_of(ch):
    """(the leader, its term) of a listed channel: the helper's, by the charters' terms; (None,
    None) when no one leads, or two at the top term."""
    leader, term = ch.get("leader"), ch.get("term")
    if not isinstance(leader, str) or leader not in ch.get("leaders", ()):
        return None, None
    return leader, term if isinstance(term, int) and not isinstance(term, bool) else None


def no_leader(channel, ch):
    """The refusal for a listed channel with CHANNEL.md holders but no leader: two or more
    hold its top term."""
    tied = [t for t in ch.get("tied") or () if isinstance(t, str)] or list(ch["leaders"])
    term = ch.get("term") if isinstance(ch.get("term"), int) else charter.FIRST_TERM
    return channels.refused(charter.tied_text(channel, tied, term), "ask the user")


def stale_reason(found, name, record):
    """Why record, of name, is a membership of an earlier channel of that name than the listed
    one (found), or None. A member that never ran leave after a close keeps its record and
    local tree; reused, the new channel would get the old MEMBER.md's leader:, a numbering
    that clashes, and a down that deletes the box's copy of the old channel."""
    if name not in found["members"]:
        return "has no folder %s (the channel was made again, or the folder removed)" % name
    if found["leaders"] and record["leader"] not in found["leaders"]:
        return ("is led by %s, not %s (the channel was made again)"
                % (", ".join(found["leaders"]), record["leader"]))
    return None


def stale_refusal(channel, name, record, what, verb):
    return channels.refused(
        "your join record of %s as %s is of an earlier channel: %s" % (channel, name, what),
        "run vcharon leave %s %s (it posts nothing, and removes this machine's files of that "
        "membership), then %s again" % (channel, name_flags(channel, name, record), verb))


def connect_server(args, cfg, log, stack, shared=False):
    if args.local:
        return LocalServer(log, shared)
    ssh.check_dest(args.server)
    session = stack.enter_context(ssh.Session(cfg.settings, args.server, log))
    return RemoteServer(session, args.server, session.open(), log, shared)


def record_server(cfg, record, log, stack):
    """The server of record's membership, its machine id checked against the record's, as
    leave and close check it."""
    section = section_of(record)
    if record["ssh"] is None:
        server = LocalServer(log, is_shared(record))
    else:
        job = cfg.named(section)
        settings = job[0].settings if job else cfg.settings
        ssh.check_dest(record["ssh"])
        session = stack.enter_context(ssh.Session(settings, record["ssh"], log))
        server = RemoteServer(session, record["ssh"], session.open(), log, is_shared(record))
    need_machine(server)
    if server.machine != record["machine"]:
        raise channels.refused("%s isn't the server %s is on (its machine id is %s, the "
                               "record's %s, both hashed)"
                               % (server.where, record["channel"],
                                  client_env.shown_machine(server.machine),
                                  client_env.shown_machine(record["machine"])),
                               "check the alias")
    return server


def where_flag(server, join=False):
    """--local or --server ALIAS; for a join's command, --shared after it for a shared root
    (list's and prune's --shared is those commands' to add)."""
    flag = "--local" if server.ssh is None else "--server %s" % server.ssh
    return flag + " --shared" if join and server.shared else flag


def need_machine(server):
    if server.ssh is not None:
        # a Mac or Windows root takes local members only
        ssh.need_linux({"os": server.os}, server.where, "only a Linux server takes remote "
                       "members: check the alias")
    if not server.machine:
        hint = ssh.NO_MACHINE_HINT
        if server.ssh is None:
            # this machine: a Mac or Windows box has a hint of its own
            hint = client_env.no_machine_hint() or hint
        raise VCharonError("state_mismatch", "%s has no machine id, so vcharon can't tie a "
                           "channel's record to it" % server.where, hint)


def shared_listing(server):
    """(server's shared root, its listing, None); (None, None, None) on a server that can't
    have one (not Linux, as its helper says); (None, None, the error) when the shared folder
    fails its checks (channels.shared_root): list and prune (with neither --home
    nor --shared) show the root in the home as usual and name the problem, since a user who
    never uses --shared must still list (DESIGN, "The shared root"). Any other error stops the
    command."""
    if not server.has_shared():
        return None, None, None
    try:
        twin = server.shared_root()
        return twin, twin.list(), None
    except VCharonError as e:
        if e.code != SHARED_CHECK_CODE:
            raise
        return None, None, e
