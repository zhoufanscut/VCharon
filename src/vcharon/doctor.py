"""vcharon doctor: checks of this machine, each server and each channel section's jobs, one line
each (DESIGN, "Command line"); client. It only reads, apart from a temp file in the state and log
dirs, and its log. It never prompts.

--json prints one schema-1 object on stdout with empty stderr: {"schema", "ok", "version",
"protocol", "format", "python", "executable", "os", "command", "install", "helper_bundle", "box",
"box_source", "claimer_source", "dirs", "servers", "failed", "warnings", "checks"} (plus
"error": "doctor_failed", "message", and "fix" when failed > 0). "dirs" is {"state", "logs",
"joined", "channels"}: the
folders vcharon writes here (joined: a remote member's copies of its channels; channels: the
channel root of local members). "format" is the newest channel format this vcharon reads;
"servers" one object for each server whose session opened and echoed: {"server", "python", "os",
"distro", "distro_id", "distro_version", "tested"}, the distro fields from its /etc/os-release
(PRETTY_NAME, ID, VERSION_ID; null each when missing) and "tested" true for Debian 13 or later.
"command" is how this box runs vcharon (the fix lines' spelling); "install" {"kind", "path"}: how
it was installed ("binary", "pipx", "uv", "pip" or "source") and the file vcharon update
replaces (a binary) or the checkout (source), else null; "helper_bundle" {"modules",
"has_helper", "bytes"}: the bundle sent to a server, built here as a session builds it: its
module count, whether vcharon.helper is in it, and its size ({"modules": 0, "has_helper": false,
"bytes": null} when it couldn't be built); "box" this machine's part of member names and
"box_source" "config" ([vcharon] box) or "os" (the default), both null when the config can't be
read; "claimer_source" what the id this machine claims member folders with comes from: "client-id
file (from the machine id)" or "client-id file (random)"; before the first join has made that
file, the source it will be made from; null when the file can't be read, or can't be made (a Mac
or Windows box whose id couldn't be read); "ok" is true when no check failed; "failed" and
"warnings" count the checks of those levels; each of "checks" is {"level", "subject", "text",
"fix", "note"}, in the order the lines would print: "level" is "ok", "warn" or "FAIL", "subject"
what was checked (python, config, a server's alias, a job's name, shared for a shared root,
…), "fix" the fix line's text (as this box runs vcharon) and "note" an ok line's note, each null
when there is none."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

from . import (
    PROTOCOL,
    VERSION,
    bundle,
    channels,
    charter,
    client_env,
    config,
    fsops,
    install,
    keys,
    membership,
    plan,
    platform,
    proc,
    proto,
    sink,
    skill,
    source,
    ssh,
    ssh_probe,
    state,
    sync,
)
from .log import Log
from .proto import VCharonError, counted, shown_hint

# the doctor's echo: all 256 byte values, then random bytes, 4 MiB in all
ECHO_BYTES = 4 << 20
# subjects are padded to the longest one, but to no more than this
SUBJECT_MAX = 16
CLIENT_SUBJECTS = ("vcharon", "install", "path", "skill", "bundle", "python", "config", "box",
                   "ssh", "ssh-agent", "dirs", "machine", "claimer", "shared")
NO_JOBS_NOTE = "no channels joined over ssh; to check a server: vcharon doctor --server ALIAS"
# A chosen line, not a derived one: across minutes a heading's time wins, so any gap can
# reorder entries posted near a minute's end; from 30 s it will do so often.
CLOCK_WARN = 30
CLOCK_HINT = "sync both clocks (NTP); channel entries are ordered by each box's own clock"
# a Linux box without /etc/machine-id
LINUX_ID_HINT = "as root, run systemd-machine-id-setup: it writes /etc/machine-id"
# a bundle that couldn't be built (one of the helper's modules is missing from this install),
# or one without the helper
BUNDLE_HINT = bundle.BROKEN_HINT
ZONE_HINT = "give both the same time zone; entry headings carry local time with no zone"
# Other vcharon installs on PATH. Each fix asks the user: an agent follows a fix line, and
# removing software or changing PATH is the user's to decide.
LATER_HINT = ("ask your user to uninstall the vcharon they don't use, or to take its folder off "
              "PATH: a shell with another PATH order runs the other one")
FIRST_HINT = ("ask your user to uninstall that vcharon, or to put this one's folder before it "
              "on PATH: until then a vcharon typed as a command runs the other one")
# a checkout is often run by hand, as <venv python> -m vcharon: there is no folder of its own to
# put on PATH
CHECKOUT_HINT = ("ask your user which vcharon agents should run: a vcharon typed as a command "
                 "runs the one first on PATH, not this checkout")


class Report:
    """The check lines, and how many failed or warned."""

    def __init__(self, say, subjects):
        self.say = say
        self.width = min(SUBJECT_MAX, max(len(s) for s in subjects))
        self.failed = 0
        self.warnings = 0
        # every check, as --json gives them
        self.checks = []

    def check(self, level, subject, text, hint=None, note=None, whole=False, server_home=None):
        """whole: the line keeps its paths as they are, for the folders a user pastes into
        an agent's sandbox allow-list, where ~ may not expand (a quoted argument, PowerShell's
        native arguments, cmd.exe, a settings field); every other line shows the home as ~,
        as agents quote it. server_home: the text came from the server, whose home it shows
        as server:~ (first, so a client with the same home text doesn't take it as its own).
        --json's text and fix are always whole."""
        head = "  %s  %s  " % (level.ljust(4), subject.ljust(self.width))
        shown = text
        if not whole:
            if server_home:
                shown = platform.server_tilde_text(shown, server_home)
            shown = platform.tilde_text(shown)
        self.say(head + shown)
        if level == "FAIL":
            self.failed += 1
        elif level == "warn":
            self.warnings += 1
        # as this box runs vcharon: whole in --json; printed with a path its text names in
        # prose as ~ (proto.Hint), unless the line is whole
        fix = client_env.runnable(hint) if level != "ok" and hint else None
        note = client_env.runnable(note) if level == "ok" and note else None
        self.checks.append({
            "level": level, "subject": subject,
            "text": proto._printable(text),
            "fix": None if fix is None else proto._printable(fix),
            "note": None if note is None else proto._printable(note),
        })
        # the fix or the note starts under the text
        if fix:
            printed = fix if whole else client_env.runnable(shown_hint(hint))
            self.say(" " * len(head) + "fix: " + printed)
        if note:
            self.say(" " * len(head) + "note: " + note)

    def aside(self, text):
        """A note under the last check's text, not a check of its own (--json has the data).
        Its paths whole: its one use lists vcharon's folders, for a sandbox allow-list."""
        self.say(" " * (self.width + 10) + "note: " + text)

    def last_line(self, seconds):
        warned = ", %s" % counted(self.warnings, "warning") if self.warnings else ""
        if self.failed:
            return "FAIL  %d failed%s  (%.1f s)" % (self.failed, warned, seconds)
        return "OK  nothing failed%s  (%.1f s)" % (warned, seconds)


class _Dest:
    """One destination in scope: its settings, and its jobs in file order."""

    def __init__(self, dest, settings):
        self.dest = dest
        self.settings = settings
        self.jobs = []


def _scope(target, cfg):
    """[_Dest] in the order they're checked: the server target
    (--server) alone, or every channel section's. A target must be a good destination: a bad
    one is a usage error, before any line."""
    if target is not None:
        ssh.check_dest(target)
        settings = cfg.settings if cfg is not None else config.Settings()
        if cfg is not None:
            # the settings of the first job that names it, as in all mode
            for job in cfg.jobs.values():
                if job.ssh == target:
                    settings = job.settings
                    break
        return [_Dest(target, settings)]
    if cfg is None:
        return []
    dests = {}
    for job in cfg.jobs.values():
        if job.ssh not in dests:
            dests[job.ssh] = _Dest(job.ssh, job.settings)
        dests[job.ssh].jobs.append(job)
    return list(dests.values())


# --- the client ---

def _vcharon(rep):
    """This vcharon's version, and how it's run here: the spelling of every fix line."""
    rep.check("ok", "vcharon", "%s, protocol %d, reads channel formats up to %d; runs as %s"
              % (VERSION, PROTOCOL, charter.FORMAT, client_env.self_command()))


def _install(rep):
    """How this vcharon was installed, so a user knows what vcharon update touches: a
    binary's file, or the other tool that updates it. No network call. Returns --json's
    "install"."""
    inst = install.detect()
    if inst.kind == "binary":
        text = "a standalone binary, %s: vcharon update replaces this file" % inst.path
    elif inst.kind == "source":
        text = ("a checkout, %s: vcharon update prints the git commands that update it"
                % inst.path)
    else:
        text = "with %s: vcharon update prints the command that updates it" % inst.kind
    rep.check("ok", "install", text)
    return {"kind": inst.kind, "path": inst.path}


# the PATH scan lives in client_env, beside self_command, which uses it on Windows too; doctor's
# own name for it is what its tests replace
vcharons_on_path = client_env.vcharons_on_path


def path_check(rep, kind, which=shutil.which):
    """Other vcharon installs on PATH (DESIGN, "Fix lines"). What a typed vcharon runs is
    client_env.typed_vcharon's answer, as self_command's, so this row and the fix lines'
    spelling agree. One after this install is a warning:
    a shell or tool with another PATH order runs it. One that a typed vcharon runs instead, or
    this install not on PATH at all, is a failure for an install of its own (the vcharon an
    agent types, and the guide it reads, aren't this one), and a warning for a checkout (kind
    "source"), which is normally run by hand."""
    first = client_env.typed_vcharon(which)
    first_mine = first is not None and client_env.runs_this(first)
    others = [one for one in vcharons_on_path() if not client_env.runs_this(one)]
    if (first is not None and not first_mine
            and not any(client_env.same_file(first, o) for o in others)):
        others.insert(0, first)
    if not others:
        return
    if first_mine:
        rep.check("warn", "path", "another vcharon on PATH, after this one: %s"
                  % ", ".join(others), LATER_HINT)
        return
    shown = first if first is not None else others[0]
    rest = ", ".join(o for o in others if not client_env.same_file(o, shown))
    checkout = kind == "source"
    rep.check("warn" if checkout else "FAIL", "path",
              "the vcharon first on PATH is another install, %s%s; this %s runs as %s"
              % (shown, " (and on PATH: %s)" % rest if rest else "",
                 "checkout" if checkout else "one", client_env.self_command()),
              CHECKOUT_HINT if checkout else FIRST_HINT)


def skill_check(rep):
    """The skill copies vcharon skill install wrote (told by its marker line) against this
    version's text: an update replaces the program, never them, and an agent reads the skill
    before the guide. No line when none is installed; a file without the marker is the
    user's own, and not vcharon's to judge."""
    found = skill.installed()
    if not found:
        return
    stale = [(agent, target) for agent, target, current in found if not current]
    if not stale:
        rep.check("ok", "skill", "%s: this version's" % ", ".join(t for _, t, _ in found))
        return
    rep.check("warn", "skill", "%s: written by another version of vcharon"
              % ", ".join(t for _, t in stale),
              skill.FIX % " ".join("--" + a for a, _ in stale))


def _bundle(rep):
    """The bundle a session sends to the server, built as a session builds it: its module count
    and that vcharon.helper is in it. In a binary that proves the spec collected the package's
    .py files, which nothing else run here reads. Returns --json's "helper_bundle"."""
    try:
        found = bundle.summary()
    except Exception as e:  # noqa: BLE001
        # a module missing from the install, a file that won't read or decode, or a bundle
        # that won't read back: a check line, never a crash of the doctor
        why = e.message if isinstance(e, VCharonError) else "%s: %s" % (type(e).__name__, e)
        rep.check("FAIL", "bundle", "couldn't build the helper's bundle: %s" % why, BUNDLE_HINT)
        return {"modules": 0, "has_helper": False, "bytes": None}
    if not found["has_helper"]:
        # _sources() refuses an install without helper.py, so this is a defensive check
        rep.check("FAIL", "bundle", "the helper's bundle has %s and no vcharon.helper: no server "
                  "can run it" % counted(found["modules"], "module"), BUNDLE_HINT)
    else:
        rep.check("ok", "bundle", "the helper's bundle: %s, %.0f kB, vcharon.helper in it"
                  % (counted(found["modules"], "module"), found["bytes"] / 1000))
    return found


def _python(rep):
    osn = platform.os_name()
    if client_env.is_frozen():
        # the binary's own Python: nothing is installed, and the line must not read as if it were
        rep.check("ok", "python", "%s, bundled in %s, on %s"
                  % (platform.python_version(), sys.executable, osn))
    else:
        rep.check("ok", "python", "%s (%s) on %s"
                  % (platform.python_version(), sys.executable, osn))
    if osn != "windows":
        return
    if client_env.is_wow64():
        rep.check("warn", "python", "32-bit Python on 64-bit Windows",
                  "install a 64-bit Python; until then vcharon runs Sysnative\\OpenSSH\\ssh.exe")


def _config(rep, cfg, err, no_scope):
    if err is not None:
        rep.check("FAIL", "config", err.message, err.hint)
        return
    note = NO_JOBS_NOTE if no_scope else None
    if not cfg.exists:
        rep.check("ok", "config", "%s doesn't exist; using the defaults" % cfg.path, note=note,
                  whole=True)
    else:
        rep.check("ok", "config", "%s: %s" % (cfg.path, counted(len(cfg.jobs), "job")),
                  note=note, whole=True)
    # a broken or clashing channels.d/ file: the other jobs still run
    for skip in cfg.skipped:
        rep.check("warn", "config", skip.line, skip.error.hint)


def _box(rep, cfg):
    if cfg is not None:
        rep.check("ok", "box", cfg.box_text())


def _ssh(rep, settings):
    hint = ssh.START_HINT
    argv = ssh.ssh_prefix(settings) + ["-V"]
    try:
        ran = proc.run(argv, timeout=10)
    except OSError as e:
        rep.check("FAIL", "ssh", "couldn't start %s: %s" % (argv[0], e.strerror or e), hint)
        return
    if ran.rc is None:
        rep.check("FAIL", "ssh", "%s -V timed out" % settings.ssh_path, hint)
        return
    if ran.rc != 0:
        rep.check("FAIL", "ssh", "%s -V didn't work (exit %s)" % (settings.ssh_path, ran.rc),
                  hint)
        return
    text = ""
    for data in (ran.err, ran.out):
        lines = [line.strip() for line in proc.child_text(data).splitlines()
                 if line.strip()]
        if lines:
            text = lines[0]
            break
    rep.check("ok", "ssh", "%s (%s)" % (text, settings.ssh_path))


def _agent(rep, agent, dests):
    state_, n = agent
    text = keys.agent_text(state_, n)
    if state_ == "keys":
        rep.check("ok", "ssh-agent", text)
        return
    if state_ == "error":
        # ssh-add itself is missing: no agent question can be answered
        rep.check("warn", "ssh-agent", text, ssh.START_HINT)
        return
    dest = dests[0].dest if len(dests) == 1 else "ALIAS"
    if state_ == "empty":
        rep.check("warn", "ssh-agent", text, "a key with a passphrase works only once it's in the "
                  "agent: run vcharon key %s" % dest)
        return
    if platform.os_name() == "windows":
        hint = keys.ADMIN_HINT
    elif platform.os_name() == "darwin":
        hint = keys.MAC_AGENT_HINT
    elif not os.environ.get("SSH_AUTH_SOCK"):
        hint = ("only a key without a passphrase works without an agent; start one: %s"
                % keys.START_AGENT)
    else:
        hint = "a forwarded agent ends with its ssh login; log in again"
    # at most a warn: a key without a passphrase needs no agent
    rep.check("warn", "ssh-agent", text, hint)


def folders():
    """{"state", "logs", "joined", "channels"}: the folders vcharon writes on this machine. A
    remote member's copies of its channels are under joined (its own folder and the other
    members' alike); a local member's channels under channels, the channel root here."""
    return {"state": platform.state_dir(), "logs": client_env.log_dir(),
            "joined": os.path.expanduser(client_env.joined_dir()),
            "channels": channels.root_path()}


def _dirs(rep):
    where = folders()
    # only the state and log dirs are made and tried here: the others may not exist yet, and
    # doctor makes nothing else
    tried = (where["state"], where["logs"])
    listing = "state %s, logs %s, joined %s, channels %s" % (
        where["state"], where["logs"], where["joined"], where["channels"])
    good = True
    for folder in tried:
        try:
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=folder, prefix=".vcharon-doctor-", suffix=".tmp")
            os.close(fd)
            os.remove(tmp)
        except OSError as e:
            good = False
            # an agent CLI's sandbox gives these on a folder that is fine: the fix says so
            hint = (fsops.error(e, folder).hint if e.errno in fsops.SANDBOX_ERRNOS
                    else "fix its permissions, or set VCHARON_HOME to an absolute folder")
            rep.check("FAIL", "dirs", "can't write in %s: %s" % (folder, e.strerror or e), hint,
                      whole=True)
    if good:
        rep.check("ok", "dirs", listing, whole=True)
    else:
        # the folders a user allows for a sandboxed agent: listed even when a check fails,
        # which is when they are needed
        rep.aside("vcharon's folders: " + listing)


def _machine(rep):
    """This machine's id as vcharon shows it (client_env.shown_machine: ping shows a server's the
    same way, so the two can be compared), and the client-id file the claimer id in MEMBER.md
    comes from. Only a warn without a machine id: a client of remote jobs needs none. Returns
    the claimer's source, as --json gives it, or None when the file can't be read."""
    mid = platform.machine_id()
    if mid:
        rep.check("ok", "machine", "id %s (hashed)" % client_env.shown_machine(mid))
    else:
        hint = client_env.no_machine_hint() or LINUX_ID_HINT
        rep.check("warn", "machine", "no machine id: this machine can't hold a channel "
                  "(--local), nor keep jobs' state as a server", hint)
    path = client_env.client_id_path()
    try:
        cid, origin = client_env.client_id(make=False)
    except VCharonError as e:
        rep.check("FAIL", "claimer", e.message, e.hint)
        return None
    rep.check("ok", "claimer", "member folders are claimed with the client-id file %s (%s%s)"
              % (path, "" if cid else "made at the first join, ", origin))
    return "client-id file (%s)" % origin


# a shared root's folders are made by the first use that needs them, never by doctor
SHARED_NOT_MADE = ("not made yet; the first create --shared (or a lobby's first join "
                   "--shared) makes it")


def shared_check(rep, server):
    """The shared row of this machine or a server (a membership server object): read through
    list's own listing (membership.shared_listing), which checks the folders and creates
    nothing (DESIGN, "The shared root"). No row on a host that can't have one. A folder that
    fails the checks is a warn, as in list: only a user of --shared needs it, and its owner
    fixes it."""
    try:
        twin, listing, problem = membership.shared_listing(server)
    except VCharonError as e:
        twin, listing, problem = None, None, e
    where = ("this machine's shared root" if server.ssh is None
             else "%s's shared root" % server.ssh)
    if problem is not None:
        rep.check("warn", "shared", "%s: %s" % (where, problem.message), problem.hint)
        return
    if twin is None:
        return
    if server.ssh is None:
        where += " (%s)" % os.path.join(fsops.shared_top(), channels.SHARED_CHANNELS)
    if listing.get("missing"):
        rep.check("ok", "shared", "%s: %s" % (where, SHARED_NOT_MADE))
    else:
        rep.check("ok", "shared", "%s: %s" % (where, counted(len(listing["channels"]),
                                                             "channel")))


# --- a destination ---

def utc_text(offset):
    """Seconds east of UTC as UTC+hh:mm."""
    sign = "-" if offset < 0 else "+"
    minutes = abs(int(offset)) // 60
    return "UTC%s%02d:%02d" % (sign, minutes // 60, minutes % 60)


def clock_checks(hello, received, local_offset):
    """[(level, text, hint)]: the server's clock and time zone against this machine's,
    from the hello, this machine's time.time() when it was read, and this machine's
    utc_offset. A field the hello lacks gives no line."""
    checks = []
    gap = ssh.clock_gap(hello, received)
    if gap is not None:
        text = "clock %+.1f s from this machine" % gap
        # on the shown value, so -29.96 (shown -30.0) warns as the text reads
        if abs(round(gap, 1)) < CLOCK_WARN:
            checks.append(("ok", text, None))
        else:
            checks.append(("warn", text, CLOCK_HINT))
    offset = hello.get("utc_offset")
    if isinstance(offset, int) and not isinstance(offset, bool) and offset != local_offset:
        checks.append(("warn", "time zone %s, this machine %s"
                       % (utc_text(offset), utc_text(local_offset)), ZONE_HINT))
    return checks


def _login(rep, d, agent, log):
    """The -v probe's line. Returns (logged in, the login failed on a locked key)."""
    dest = d.dest
    try:
        probe = ssh_probe.verbose_probe(d.settings, dest, log)
    except VCharonError as e:
        rep.check("FAIL", dest, e.message, e.hint)
        return False, False
    key = ssh_probe.probe_key(probe)
    kind = ssh_probe.key_kind(key) if key is not None else None
    if probe.rc == 0:
        if key is None:
            rep.check("ok", dest, "logs in")
            return True, False
        text = "logs in with %s" % keys.key_text(key)
        note = None
        if kind in ("file+agent", "agent"):
            text += ", from the agent"
        if kind == "agent":
            note = "only the agent holds this key: runs work while it does"
            if platform.os_name() == "linux" and os.environ.get("SSH_CONNECTION"):
                note += "; a forwarded agent, only while this ssh login is open"
        rep.check("ok", dest, text, note=note)
        return True, False
    if ssh_probe.denied(probe) and kind == "file":
        # the third row of (DESIGN, "Failures before the helper runs")
        rep.check("FAIL", dest, "ssh can't use your key %s: the server accepts it, but it's "
                  "locked by a passphrase" % ssh.shown(key.ident), "vcharon key %s" % dest)
        return False, True
    if ssh_probe.denied(probe) and key is None:
        err = keys.no_key_error(dest, agent[0])
        rep.check("FAIL", dest, err.message, err.hint)
        return False, False
    rep.check("FAIL", dest, probe.error.message, probe.error.hint)
    return False, False


def _server(rep, d, session):
    """The session's lines. Returns the hello, or None when the session didn't open or
    broke."""
    dest = d.dest
    try:
        hello = session.open()
    except VCharonError as e:
        rep.check("FAIL", dest, e.message, e.hint)
        return None
    rep.check("ok", dest, "Python %s on %s, user %s; handshake %.2f s, bundle %s"
              % (hello.get("python"), hello.get("distro") or hello.get("os"), hello.get("user"),
                 session.handshake_seconds, "sent" if session.bundle_sent else "cached"))
    # tested on Debian 13 or later: anything else is a warning, never a failure
    warning = client_env.distro_warning(hello)
    if warning is not None:
        rep.check("warn", dest, warning)
    for level, text, hint in clock_checks(hello, session.hello_received,
                                          time.localtime().tm_gmtoff):
        rep.check(level, dest, text, hint)
    if session.junk_bytes:
        rep.check("warn", dest, "the server's shell printed %d bytes before vcharon started"
                  % session.junk_bytes, "make its startup files print nothing when the shell "
                  "isn't interactive; the log has the text")
    if hello.get("os") != "linux":
        # a Mac or Windows box has a machine id, but it still isn't a server
        rep.check("FAIL", dest, ssh.not_linux(hello, dest), ssh.LINUX_HINT % dest)
    elif not hello.get("machine"):
        rep.check("warn", dest, "no machine id: jobs can't keep state there",
                  ssh.NO_MACHINE_HINT)
    data = bytes(range(256)) + os.urandom(ECHO_BYTES - 256)
    started = time.monotonic()
    try:
        back = session.echo(data)
    except VCharonError as e:
        rep.check("FAIL", dest, e.message, e.hint)
        return None
    if back != data:
        rep.check("FAIL", dest, "the echo came back different",
                  "see the log; the connection isn't binary-safe")
        return None
    rep.check("ok", dest, "echo 4 MiB byte-identical in %.2f s" % (time.monotonic() - started))
    return hello


def server_json(dest, hello):
    """--json's object of a server whose hello came: what it runs."""
    return {"server": dest, "python": hello.get("python"), "os": hello.get("os"),
            "distro": hello.get("distro"), "distro_id": hello.get("distro_id"),
            "distro_version": hello.get("distro_version"),
            "tested": client_env.distro_warning(hello) is None}


# --- a job ---

def _job(rep, job, session, hello, log):
    name = job.name
    sides = []
    for role, end, cfg in (("source", job.source_end, job.source),
                           ("sink", job.sink_end, job.sink)):
        try:
            cfg.validate()
        except VCharonError as e:
            # and that side's doctor is skipped
            rep.check("FAIL", name, e.message, e.hint)
            continue
        sides.append((role, end, cfg))
    hint = state.reset_hint(name)
    try:
        saved = state.load(name)
    except VCharonError as e:
        rep.check("FAIL", name, e.message, hint)
    else:
        if saved is None:
            rep.check("ok", name, "state: none yet; the first run sends everything")
        elif saved.fingerprint != state.fingerprint(job):
            rep.check("FAIL", name, state.config_changed(job), hint)
        else:
            counts = state.sent_counts(saved)
            sent = (", %s, %s sent" % (counted(counts[0], "file"), counted(counts[1], "dir"))
                    if counts is not None else "")
            rep.check("ok", name, "state saved %s%s" % (saved.saved, sent))
    if hello is not None and hello.get("os") != "linux":
        rep.check("FAIL", name, ssh.not_linux(hello, job.ssh), ssh.LINUX_HINT % job.ssh)
    elif hello is not None and not hello.get("machine"):
        rep.check("FAIL", name, "the server has no machine id, so %s can't keep state there"
                  % name, ssh.NO_MACHINE_HINT)
    for role, end, cfg in sides:
        server_home = None
        fn = "source.doctor" if role == "source" else "sink.doctor"
        if end == "remote":
            # skipped, without a line, when the destination failed
            if session is None or not session.usable:
                continue
            try:
                raw = session.call(fn, {"config": cfg.to_json()})
            except VCharonError as e:
                # a server's error came with its home as server:~ already (the helper's)
                checks = [("FAIL", e.message, e.hint)]
            else:
                try:
                    checks = plan.checks_from_json(raw, fn)
                except VCharonError as e:
                    session.mark_unhealthy()
                    checks = [("FAIL", e.message, e.hint)]
                else:
                    server_home = hello.get("home") if hello is not None else None
        else:
            prefix = role + ": "
            ctx = plan.Ctx("local", log=lambda msg, prefix=prefix: log.info(prefix + msg))
            try:
                obj = source.PathSource(ctx, cfg) if role == "source" else sink.DirSink(ctx, cfg)
                try:
                    # through the wire form, so a local side's checks pass the same test
                    checks = plan.checks_from_json(plan.checks_to_json(obj.doctor()), fn)
                finally:
                    obj.close()
            except VCharonError as e:
                checks = [("FAIL", e.message, e.hint)]
        for level, message, fix in checks:
            if job.mailbox is not None and end == "remote" and level == "FAIL":
                # the closed channel's hint, as a sync shows it
                fix = sync.channel_gone_hint(job, "not_found", fix) or fix
            elif job.mailbox is not None and role == "source":
                level, message, fix = _made_by_the_run(job, level, message, fix)
            rep.check(level, name, message, fix, server_home=server_home)


def _made_by_the_run(job, level, message, fix):
    """A channel section's own folder on the client may not exist before its first run: the run
    makes it while up has sent nothing (DESIGN, "Channel sections"). The server's tree is never made
    by a run: its absence is a closed channel."""
    if not (level == "FAIL" and message.startswith("from.path ")
            and message.endswith(" doesn't exist")) or job.direction != "up":
        return level, message, fix
    section = job.mailbox.section
    try:
        saved = state.load(section + ".up")
    except VCharonError:
        saved = None
    channel = job.mailbox.channel
    flags = membership.name_flags(channel, job.mailbox.me)
    if saved is not None and isinstance(saved.source, dict) and saved.source.get("sent"):
        return (level, "%s, but %s.up has sent files from it" % (message, section),
                membership.rejoin_hint(channel, job.ssh, job.mailbox.me))
    return "ok", "%s yet; vcharon sync %s %s makes it" % (message, channel, flags), None


# --- the command ---

def main(args, run):
    """vcharon doctor [--server ALIAS] [--json]: exit 0 when no check failed, else 1."""
    started = time.monotonic()
    log = run.log = Log(os.path.join(client_env.log_dir(), "vcharon.log"),
                        console=not args.json and args.verbose)
    target = args.server
    try:
        cfg, cfg_err = config.load(), None
    except VCharonError as e:
        # a FAIL line, not exit 3; a target is then a destination with the default settings
        cfg, cfg_err = None, e
    dests = _scope(target, cfg)
    base = cfg.settings if cfg is not None else config.Settings()
    log.info("vcharon %s doctor%s; Python %s (%s) on %s; config %s"
             % (VERSION, " " + target if target is not None else "",
                platform.python_version(), sys.executable, platform.os_name(),
                cfg.path if cfg is not None else "broken"))

    def say(line):
        if not args.json:
            print(line)
            sys.stdout.flush()
        log.info(line)

    subjects = list(CLIENT_SUBJECTS) + [d.dest for d in dests] + [job.name for d in dests
                                                                 for job in d.jobs]
    rep = Report(say, subjects)
    say("vcharon: doctor%s" % (" --server " + target if target is not None else ""))
    _vcharon(rep)
    installed = _install(rep)
    path_check(rep, installed["kind"])
    skill_check(rep)
    helper_bundle = _bundle(rep)
    _python(rep)
    _config(rep, cfg, cfg_err, not dests)
    _box(rep, cfg)
    _ssh(rep, base)
    agent = keys.agent_state(base)
    _agent(rep, agent, dests)
    _dirs(rep)
    claimer_source = _machine(rep)
    if fsops.LINUX:
        # only Linux can have a shared root; elsewhere no row, and no second machine id read
        shared_check(rep, membership.LocalServer(log))
    servers = []
    for d in dests:
        # a locked key's FAIL line says to run vcharon key: the doctor never prompts
        logged_in, _ = _login(rep, d, agent, log)
        # ControlMaster off, as in the probe (DESIGN, "The ssh command")
        with ssh.Session(d.settings, d.dest, log, probe=True) as session:
            hello = _server(rep, d, session) if logged_in else None
            if hello is not None:
                servers.append(server_json(d.dest, hello))
                shared_check(rep, membership.RemoteServer(session, d.dest, hello, log))
            for job in d.jobs:
                _job(rep, job, session if hello is not None else None, hello, log)
    say(rep.last_line(time.monotonic() - started))
    if args.json:
        doc = {"version": VERSION, "protocol": PROTOCOL, "format": charter.FORMAT,
               "python": platform.python_version(), "executable": sys.executable,
               "os": platform.os_name(), "command": client_env.self_command(),
               "install": installed, "helper_bundle": helper_bundle,
               "box": cfg.box_name if cfg is not None else None,
               "box_source": cfg.box_source if cfg is not None else None,
               "claimer_source": claimer_source, "dirs": folders(),
               "servers": servers,
               "ok": not rep.failed, "failed": rep.failed,
               "warnings": rep.warnings, "checks": rep.checks}
        if rep.failed:
            doc["error"] = "doctor_failed"
            doc["message"] = "%d check(s) failed" % rep.failed
            doc["fix"] = next((c["fix"] for c in rep.checks
                               if c["level"] == "FAIL" and c["fix"]), None)
        run.emit_json(doc)
    return 1 if rep.failed else 0
