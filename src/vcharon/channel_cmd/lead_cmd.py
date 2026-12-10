"""vcharon lead offer / take: offering and taking the lead of a work channel (DESIGN, "Leader
handoff"); client."""

from __future__ import annotations

import contextlib
import os
import time

from .. import channels, charter, client_env, entries, fsops, membership, pathrules, proto
from .. import kind as kinds
from ..mailbox import post as post_mod
from ..proto import VCharonError

# the taker's plan entry title (into its own STEPS.md, to itself: the old leader's STEPS.md quoted)
PLAN_TITLE = "PLAN"
# a refusal that is no channel's fault: a lobby has no leader to hand over
LOBBY_LEAD_HINT = "a lobby's members are equals: address them by name"
# the taker's last lines: its watcher was stopped for the takeover
LEAD_NEXT = ("  next: tell your user you lead %s now (term %d); then start your watcher again "
             "(vcharon agent-guide lead): vcharon watch %s --until-change %s")
# a take that stopped after the server wrote the charter: the lead is taken, and a re-run
# (the server's same reply) finishes the record, MEMBER.md, PLAN, LEADER and the sync
LEAD_UNFINISHED = ("  note: you lead %s at the server now (term %d), but the takeover stopped "
                   "before its end: once the error below is dealt with, run: vcharon lead take %s "
                   "%s again")


def _listed(server, channel):
    found = membership.find_channel(server.list(), channel, server.where)
    if found is None:
        raise VCharonError("not_found", "there is no channel %s on %s" % (channel, server.where),
                           "check its name: vcharon list %s" % membership.where_flag(server))
    return found


def _own_checked(cfg, record, section):
    """The own folder on this box, which must hold MEMBER.md (leave's rule: a remote member
    whose tree here lost it rejoins)."""
    own = membership.own_of(cfg, record, section)
    if own is None or fsops.missing(os.path.join(own, entries.MEMBER_FILE)):
        where = own or membership.local_text(section)
        if record["ssh"] is not None:
            raise VCharonError("not_found", "your own folder %s has no %s on this machine"
                               % (where, entries.MEMBER_FILE),
                               membership.rejoin_hint(record["channel"], record["ssh"],
                                                      record["name"]))
        raise VCharonError("not_found", "your own folder %s has no %s" % (where,
                                                                           entries.MEMBER_FILE),
                           membership.CHANNEL_GONE_HINT
                           % (record["channel"],
                              membership.name_flags(record["channel"], record["name"], record)))
    return own


def lead(args, cfg, record, log, say, run):
    """vcharon lead offer / take: offer offers the lead to TARGET (_offer); take takes it
    (_take) on the leader's offer naming the caller, or with --gone once the leader has been
    inactive channels.GONE_AFTER."""
    if not kinds.of(record).has_leader:
        raise VCharonError("config", "a lobby has no leader", hint=LOBBY_LEAD_HINT)
    if args.action == "offer":
        return _offer(args, cfg, record, log, say, run)
    return _take(args, cfg, record, log, say, run)


def _offer(args, cfg, record, log, say, run):
    """The leader's offer: a HANDOFF entry to @X with the header lead: X, into RESULTS.md,
    then a remote leader's sync. Refused for a member with no folder, one that left, and one
    whose MEMBER.md says a vcharon without lead (charter.lacks_lead)."""
    as_json = bool(getattr(args, "json", False))
    warnings = []
    warn = (lambda line: warnings.append({
        "code": "cleanup",
        "message": proto._printable(line.strip().removeprefix("note:").strip()),
        "fix": None,
    })) if as_json else None
    channel, name = args.channel, record["name"]
    section = membership.section_of(record)
    target = args.target.removeprefix("@")
    if pathrules.writer_problem(target) is not None:
        raise VCharonError("config", "%s isn't a member's name" % pathrules.show(args.target),
                           hint="give @NAME, the name of a member of the channel")
    if target == name:
        raise VCharonError("config", "%s names you" % pathrules.show(args.target),
                           hint="give another member's name")
    with contextlib.ExitStack() as stack:
        server = membership.record_server(cfg, record, log, stack)
        say("vcharon: lead offer %s @%s  as %s on %s" % (channel, target, name, server.where))
        found = _listed(server, channel)
        leader = membership.leader_of(found)[0]
        if leader != name:
            raise channels.refused("only the leader offers the lead of %s, and that is %s"
                                   % (channel, leader or "no one at its top term"),
                                   "ask your user")
        if target not in found["members"]:
            raise channels.refused("%s has no folder in %s" % (target, channel),
                                   "check the name: vcharon whoami %s %s"
                                   % (channel, membership.name_flags(channel, name, record)))
        own = _own_checked(cfg, record, section)
        if server.has_left(channel, target):
            raise channels.refused("%s left %s" % (target, channel),
                                   "offer the lead to a member that is in the channel")
        fields = found.get("fields", {}).get(target) or {}
        version = fields.get("vcharon") if isinstance(fields, dict) else None
        if charter.lacks_lead(version):
            raise channels.refused("%s runs vcharon %s, which can't take the lead (it came in "
                                   "%s)" % (target, version or "unknown",
                                            ".".join(map(str, charter.LEAD_SINCE))),
                                   "ask your user: %s's user updates its vcharon, then offer "
                                   "it again" % target)
        limits = membership.channel_limits(record)
        (entry_id, _), _path = membership.post_into(
            own, name, kinds.WORK, os.path.join(own, entries.RESULTS_FILE), entries.HANDOFF_TITLE,
            ["@" + target], say, warn=warn, header=[(entries.HANDOFF_KEY, target)],
            body="%s offers %s the lead of %s. Take it, then tell your user."
            % (name, target, channel), check=post_mod.limit_check(own, limits))
        say("  posted %s %s into %s, to @%s"
            % (entries.HANDOFF_TITLE, entry_id, entries.RESULTS_FILE, target))
    sent = None
    if record["ssh"] is not None:
        sent, send_warns = post_mod.send_post(channel, record, membership.member_flags(record),
                                              quiet=as_json)
        warnings.extend(send_warns)
    next_text = "%s's watcher tells it to take the lead; you lead %s until it does" % (
        target, channel)
    say("  next: " + next_text)
    say("OK  offered the lead of %s to %s" % (channel, target))
    if as_json:
        return run.emit_json({
            "ok": True,
            "action": "offer",
            "channel": channel,
            "name": name,
            "target": target,
            "entry_id": entry_id,
            "sent": sent,
            "warnings": warnings,
            "next": [next_text],
        })
    return 0


def _has_entry(own, name, title, term):
    """Whether own holds name's entry titled title with the header term: term: a step of a
    takeover done already (a re-run finishes a half-done one)."""
    for path in entries.md_files(own):
        try:
            found = entries.parse_file(path)
        except OSError:
            continue
        for e in found:
            if (e.name == name and e.title.strip() == title
                    and entries.entry_header(e).get("term") == str(term)):
                return True
    return False


def _write_charter_copy(own, text):
    """A remote taker's own CHANNEL.md, written as the server's text, byte for byte, so its up
    sends the server's own bytes back: through a stage file and one replace. Nothing when it
    holds that text already."""
    path = os.path.join(own, entries.CHANNEL_FILE)
    data = text.encode("utf-8")
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        st = None
    except OSError as e:
        raise fsops.error(e, path) from e
    if st is not None:
        if fsops.kind(st) != fsops.FILE:
            raise VCharonError("unsafe_path", "%s isn't a regular file (a symlink, or a folder): "
                               "vcharon writes %s itself, and never through a link"
                               % (path, entries.CHANNEL_FILE),
                               "remove it by hand, then run lead again")
        try:
            with open(path, "rb") as f:
                if f.read() == data:
                    return
        except FileNotFoundError:
            pass
        except OSError as e:
            raise fsops.error(e, path) from e
    umask = os.umask(0)
    os.umask(umask)
    try:
        entries.swap(path, own, data, 0o666 & ~umask)
    except OSError as e:
        raise fsops.error(e, path) from e


def _take(args, cfg, record, log, say, run):
    """A member takes the lead (DESIGN, "Leader handoff"), each step skipped when done already,
    so a run that stopped halfway is finished by running it again: the watcher's lock (and the
    job locks checked), as close takes them; under the post lock, the next number and
    channel.lead, whose reply's charter a remote taker writes into its tree; the record's,
    the section's and MEMBER.md's leader; a PLAN entry into its own STEPS.md to itself, the
    old leader's STEPS.md quoted; LEADER to @all, and to each member whose vcharon has no lead;
    then a remote taker's sync. A run that stops once the server wrote the charter says to run
    it again (LEAD_UNFINISHED), and under --json merges the term and retry note into the error
    object."""
    channel, name = args.channel, record["name"]
    mode = "gone" if args.gone else "offer"
    as_json = bool(getattr(args, "json", False))
    progress = {
        "term": None,
        "plan_entry_id": None,
        "leader_entry_id": None,
        "sent": False if record["ssh"] is not None else None,
        "warnings": [],
    }
    try:
        return _take_steps(args, cfg, record, log, say, mode, progress, run)
    except BaseException as e:
        if progress["term"] is not None:
            unfinished = client_env.runnable(
                LEAD_UNFINISHED % (channel, progress["term"], channel,
                                   membership.name_flags(channel, name, record)))
            say(unfinished)
            if as_json and not run.json_emitted and not isinstance(e, BrokenPipeError):
                if isinstance(e, KeyboardInterrupt):
                    err_doc = {"ok": False, "error": "interrupted", "message": "interrupted",
                               "fix": None}
                elif isinstance(e, VCharonError):
                    err_doc = run.error_doc(e)
                elif isinstance(e, Exception):
                    err_doc = run.error_doc(
                        VCharonError("internal", "%s: %s" % (type(e).__name__, e)))
                else:
                    err_doc = None
                if err_doc is not None:
                    run.emit_json(dict(
                        err_doc,
                        action="take",
                        channel=channel,
                        name=name,
                        term=progress["term"],
                        mode=mode,
                        plan_entry_id=progress["plan_entry_id"],
                        leader_entry_id=progress["leader_entry_id"],
                        sent=progress["sent"],
                        warnings=progress["warnings"],
                        next=[unfinished.strip().removeprefix("note:").strip()],
                    ))
        raise


def _take_steps(args, cfg, record, log, say, mode, progress, run):
    """_take's steps; progress tracks term and entries once the server wrote the charter."""
    as_json = bool(getattr(args, "json", False))
    warnings = progress["warnings"]
    warn = (lambda line: warnings.append({
        "code": "cleanup",
        "message": proto._printable(line.strip().removeprefix("note:").strip()),
        "fix": None,
    })) if as_json else None
    channel, name = args.channel, record["name"]
    section = membership.section_of(record)
    with contextlib.ExitStack() as locks:
        watcher, _snap = membership.check_locks(record, section, channel)
        locks.enter_context(watcher)
        with contextlib.ExitStack() as stack:
            server = membership.record_server(cfg, record, log, stack)
            say("vcharon: lead take %s%s  as %s on %s" % (channel, " --gone" if args.gone else "",
                                                          name, server.where))
            own = _own_checked(cfg, record, section)
            limits = membership.channel_limits(record)
            with entries.lock(own):
                number = entries.next_number(own, name)
                got = server.lead(channel, name, number, mode, entries.stamp(time.time()))
                progress["term"] = got["term"]
                if record["ssh"] is not None:
                    _write_charter_copy(own, got["charter"])
            term, after, before = got["term"], got["after"], got["from"]
            say("  you lead %s: term %d, after %s" % (channel, term, after))
            found = _listed(server, channel)
        if record["leader"] != name:
            membership.write_record(dict(record, leader=name))
        if record["ssh"] is not None:
            jobs = cfg.named(section)
            if not jobs or jobs[0].mailbox.leader != name:
                membership.write_section(cfg, section, record["ssh"], name, name, record["remote"],
                                         record["limits"], kinds.of(record))
        path = os.path.join(own, entries.MEMBER_FILE)
        if membership.member_leader(path, name) != name:
            entries.set_header(path, own, name, 1, "leader", name)
        check = post_mod.limit_check(own, limits)
        if not _has_entry(own, name, PLAN_TITLE, term):
            intro = ("%s took the lead of %s from %s (term %d, after %s). %s's %s as it was:"
                     % (name, channel, before, term, after, before, entries.STEPS_FILE))
            steps = got.get("steps") or "(none)"
            if got.get("steps_cut"):
                intro += " (cut to fit the channel's entry limit)"
            plan_path = os.path.join(own, entries.STEPS_FILE)
            try:
                (entry_id, _), _ = membership.post_into(
                    own, name, kinds.WORK, plan_path, PLAN_TITLE, ["@" + name], say, warn=warn,
                    header=[("term", str(term))], body=intro + "\n\n" + steps, check=check)
            except VCharonError as e:
                if e.code != "too_big":
                    raise
                (entry_id, _), _ = membership.post_into(
                    own, name, kinds.WORK, plan_path, PLAN_TITLE, ["@" + name], say, warn=warn,
                    header=[("term", str(term))], check=check,
                    body=intro + " too big to quote here; it is in %s/%s"
                    % (before, entries.STEPS_FILE))
            progress["plan_entry_id"] = entry_id
            say("  posted %s %s into %s, to @%s"
                % (PLAN_TITLE, entry_id, entries.STEPS_FILE, name))
        if not _has_entry(own, name, entries.LEADER_TITLE, term):
            fields = found.get("fields") if isinstance(found.get("fields"), dict) else {}
            older = [m for m in found["members"] if m != name and charter.lacks_lead(
                (fields.get(m) or {}).get("vcharon") if isinstance(fields.get(m), dict)
                else None)]
            to = [entries.ALL] + ["@" + m for m in older]
            (entry_id, _), _ = membership.post_into(
                own, name, kinds.WORK, os.path.join(own, entries.RESULTS_FILE),
                entries.LEADER_TITLE, to, say, warn=warn, header=[("term", str(term))], check=check,
                body="%s leads %s now (term %d, after %s): send reports, DONE and requests to "
                "@%s." % (name, channel, term, after, name))
            progress["leader_entry_id"] = entry_id
            say("  posted %s %s into %s, to %s"
                % (entries.LEADER_TITLE, entry_id, entries.RESULTS_FILE, " ".join(to)))
        if record["ssh"] is not None:
            # the server has the charter already: the lead is taken; the entries wait
            sent, send_warns = post_mod.send_post(channel, record, membership.member_flags(record),
                                                  quiet=as_json)
            progress["sent"] = sent
            warnings.extend(send_warns)
    next_line = client_env.runnable(LEAD_NEXT % (channel, term, channel,
                                                 membership.name_flags(channel, name)))
    say(next_line)
    say("OK  you lead %s (term %d)" % (channel, term))
    if as_json:
        return run.emit_json({
            "ok": True,
            "action": "take",
            "channel": channel,
            "name": name,
            "term": term,
            "mode": mode,
            "plan_entry_id": progress["plan_entry_id"],
            "leader_entry_id": progress["leader_entry_id"],
            "sent": progress["sent"],
            "warnings": warnings,
            "next": [next_line.strip().removeprefix("next: ")],
        })
    return 0
