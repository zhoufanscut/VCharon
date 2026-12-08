"""The ssh -v key probe of vcharon doctor and vcharon key (DESIGN, "Failures before the helper
runs", "Keys without prompts"); client."""

from __future__ import annotations

import collections
import os

from . import proc, ssh
from .proto import VCharonError


def probe_command(settings, dest):
    """A probe's ssh command with -v: BatchMode on, ControlMaster off, and the bootstrap line
    as the remote command. It runs through proc.run, whose stdin is an empty pipe closed at
    once, so the bootstrap reads an empty line, runs nothing and exits 0. Not the null device:
    Win32-OpenSSH then never ends the remote side's input (DESIGN, "Keys without prompts")."""
    argv = ssh.ssh_command(settings, dest, probe=True)
    at = len(ssh.ssh_prefix(settings))
    return argv[:at] + ["-v"] + argv[at:]


# rc: ssh's exit code, None when the timeout killed it; lines: its stderr, one string per line,
# ssh's own lines with their escapes undone (ssh.own_text); accepted: an AcceptedKey for each
# "Server accepts key" line, in order; error: the VCharonError a session would raise for this
# exit (DESIGN, "Failures before the helper runs"), None when rc is 0.
Probe = collections.namedtuple("Probe", "rc lines accepted error")

# ident: the key file, or the agent's comment for the key, exactly as ssh printed it;
# type: RSA, ED25519, ... or ""; agent: the agent holds the key.
AcceptedKey = collections.namedtuple("AcceptedKey", "ident type agent")

# Only ssh's own debug line counts, from its start: the server can't print one.
_ACCEPTS = "debug1: Server accepts key: "
# After this line, stderr can carry the server's own text.
_AUTHENTICATED = "Authenticated to "
_FINGERPRINTS = ("SHA256:", "MD5:")


def parse_accepted(line):
    """The AcceptedKey of an ssh -v line that starts with "debug1: Server accepts key: ",
    else None. OpenSSH prints <file or agent comment> <type> <fingerprint>[ explicit]
    [ token| authenticator][ agent] there, with the file or comment escaped (ssh.unvis)."""
    if not line.startswith(_ACCEPTS):
        return None
    rest = line[len(_ACCEPTS):]
    agent = False
    # each at most once, from the right
    for suffix in (" agent", " token", " authenticator", " explicit"):
        if rest.endswith(suffix):
            rest = rest[:-len(suffix)]
            if suffix == " agent":
                agent = True
    parts = rest.rsplit(" ", 2)
    if len(parts) == 3 and parts[2].startswith(_FINGERPRINTS):
        return AcceptedKey(ssh.unvis(parts[0]), parts[1], agent)
    return AcceptedKey(ssh.unvis(rest), "", agent)


def verbose_probe(settings, dest, log):
    """ssh -v through proc.run, with the budget a session has for its ready marker; a
    Probe. Only ssh's own messages, never its debug lines, are classified."""
    argv = probe_command(settings, dest)
    log.info("probe: %r" % (argv,))
    try:
        ran = proc.run(argv, timeout=settings.handshake_timeout, new_session=os.name == "posix")
    except OSError as e:
        raise VCharonError("connect", "couldn't start %s: %s" % (argv[0], e.strerror or e),
                           hint=ssh.START_HINT)
    # line by line: one line in a code page mustn't garble the others (proc.child_text)
    raw = ran.err.replace(b"\r", b"").split(b"\n")
    if raw and not raw[-1]:
        raw.pop()
    lines, accepted, before_login = [], [], True
    for data in raw:
        line = proc.child_text(data)
        # as ssh wrote it, escapes and all, as the session logs its stderr
        log.debug("probe stderr: %s" % line)
        if before_login:
            if line.startswith(_AUTHENTICATED):
                before_login = False
            else:
                # parse_accepted undoes the escapes in the part it keeps itself
                key = parse_accepted(line)
                if key is not None:
                    accepted.append(key)
            # up to and with "Authenticated to", every line is ssh's own, escaped
            line = ssh.own_text(data)
        lines.append(line)
    log.info("probe: ssh exited with code %s" % ran.rc)
    error = None
    if ran.rc != 0:
        own = [line for line in lines if not line.startswith("debug")]
        error = ssh.classify_exit(ran.rc, own[-20:], dest, settings,
                                  killed="handshake" if ran.rc is None else None)
    return Probe(ran.rc, lines, accepted, error)


def denied(probe):
    """True when ssh itself failed (255, as classify_exit asks) and its own messages, not its
    debug lines, say Permission denied. bash's "Permission denied" for a remote_python it
    can't run exits 126."""
    return probe.rc == 255 and any("Permission denied" in line for line in probe.lines
                                   if not line.startswith("debug"))


def _key_file(ident):
    """True when ident names a key file here: an absolute path, so a name the server made up
    can't point at a file in the current directory."""
    return os.path.isabs(ident) and os.path.isfile(ident)


def probe_key(probe):
    """The key the probe is about: after a login, the last accepted key (the one that logged
    in); after a failure, the first accepted key that is a file here and not the agent's (one
    ssh found but couldn't unlock), or else the first accepted key; None if none."""
    if not probe.accepted:
        return None
    if probe.rc == 0:
        return probe.accepted[-1]
    for key in probe.accepted:
        if not key.agent and _key_file(key.ident):
            return key
    return probe.accepted[0]


def key_kind(key):
    """"file": ssh read the key from a file here; "file+agent": a file here that the agent
    also holds, unlocked; "agent": only the agent holds it, with no file here (an agent
    forwarded by the ssh login); "other": anything else."""
    is_file = _key_file(key.ident)
    if is_file:
        return "file+agent" if key.agent else "file"
    return "agent" if key.agent else "other"
