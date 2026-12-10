"""vcharon leave and vcharon close (DESIGN, "Create, join, leave, close"); client."""

from __future__ import annotations

import contextlib
import os

from .. import (
    channels,
    charter_state,
    client_env,
    config,
    entries,
    fsops,
    membership,
    plan,
    platform,
    proto,
    state,
    sync,
)
from .. import kind as kinds
from ..mailbox import snapshot
from ..proto import VCharonError

# the leader's leave refused: it hands the lead to a member first, or ends the channel. The
# close is text, not a command: run as printed it would delete the channel with no CLOSED and
# before the members' DONE
LEADER_LEAVE_FIX = ("to leave, first offer the lead to a member (vcharon lead offer %s @NAME) "
                    "and wait until it takes it; or end the channel with CLOSED to @all after "
                    "every member's DONE, then a close; how: vcharon agent-guide end")
# close lobby without --yes: the close is the user's, so the message names it; the fix is the
# agent's own way out, the leave
CLOSE_LOBBY_TEXT = ("closing the lobby deletes every member's folder: your user's decision only; "
                    "your user closes it with vcharon close %s --yes %s")
CLOSE_LOBBY_FIX = "to leave it: vcharon leave %s %s"
# close's note when the leader's folder holds no CLOSED to @all: a note only, since the close
# is done by then, and a refusal would only make the leader post CLOSED into a channel it
# closes at once (vcharon agent-guide end, "The leader")
CLOSE_UNTOLD_NOTE = ("  note    you posted no CLOSED to @all, so the members weren't told %s "
                     "closed: each one's watcher ends with EXIT closed. Next time post CLOSED "
                     "first and wait for the LEAVEs; how: vcharon agent-guide end")


def _remove(path):
    """Removes a file; True if it was there."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return False
    return True


def leave(args, cfg, record, log, say, close, run):
    channel = args.channel
    name = record["name"]
    section = membership.section_of(record)
    kind_ = kinds.of(record)
    if close and not kind_.can_close and not getattr(args, "yes", False):
        # by the record's kind, not the name: a lobby made by an older vcharon is a work
        # channel, closed by its leader. Before the locks and the listing: nothing to check
        flags_ = membership.name_flags(channel, name, record)
        raise VCharonError("config", client_env.runnable(CLOSE_LOBBY_TEXT % (channel, flags_)),
                           hint=CLOSE_LOBBY_FIX % (channel, flags_))
    # a lobby's founder leaves as any member does. Who leads is the server's to say (the
    # charters' terms): the record's leader is where to look first
    leads = record["leader"] == name and kind_.has_leader
    # before anything on the server changes: a held lock can't leave a half-closed channel.
    # The watcher's lock stays held to the end, so no watcher starts during the command; the
    # removal releases it just before it deletes the lock file
    with contextlib.ExitStack() as locks:
        def take():
            watcher, snap = membership.check_locks(record, section, channel)
            locks.enter_context(watcher)
            return watcher, snap
        # a close, and the record's leader's leave, list the server first (no change there
        # either): the close is refused by the leader the listing names, so a former leader
        # isn't told to stop its watcher for a close it may not make, and on a live channel a
        # leader's answer is close, and a lock refusal first would have it stop the watcher of
        # a channel it still leads. The locks come before the removal
        taken = None if leads or close else take()
        return _leave_held(args, cfg, record, log, say, close, take, taken, run)


def _close_work(cfg, record, section, server, found, say, take, taken, notes):
    """Work-channel close on server: leader check, CLOSED note check, and server.remove."""
    channel, name = record["channel"], record["name"]
    leader = membership.leader_of(found)[0] if found is not None else record["leader"]
    if found is not None and leader != name:
        if not found["leaders"]:
            raise channels.refused("%s has no leader (no member's folder holds %s)"
                                   % (channel, entries.CHANNEL_FILE), "ask the user")
        if leader is None:
            raise membership.no_leader(channel, found)
        # text, not a command: a member leaves only after the leader's CLOSED
        raise channels.refused("only the leader closes %s, and that is %s" % (channel, leader),
                               "members leave after the leader's CLOSED; how: vcharon agent-guide "
                               "end")
    if taken is None:
        taken = take()
    # read before the removal: a local leader's folder goes with the channel
    told = _told_closed(membership.own_of(cfg, record, section), name)
    deleted = None
    try:
        done = server.remove(channel, name, lobby=False)
    except VCharonError as e:
        if e.code != "not_found":
            raise
        say("  note    %s" % platform.tilde_text(e.message))
        notes.append(proto._printable(e.message))
    else:
        deleted = done["deleted"]
        say("  closed %s: %d files and folders deleted" % (channel, deleted))
        if told is False:
            untold = client_env.runnable(CLOSE_UNTOLD_NOTE % channel)
            say(untold)
            notes.append(untold.strip().removeprefix("note").strip())
    return taken, deleted


def _close_lobby(record, server, found, say, take, taken, notes):
    """Lobby close --yes on server: stale check and server.remove(lobby=True)."""
    channel, name = record["channel"], record["name"]
    stale = membership.stale_reason(found, name, record) if found is not None else None
    if stale is not None:
        # a lobby record of an earlier lobby never closes the one made since
        raise membership.stale_refusal(channel, name, record, "%s on %s %s"
                                       % (channel, server.where, stale), "close")
    if taken is None:
        taken = take()
    deleted = None
    try:
        done = server.remove(channel, name, lobby=True)
    except VCharonError as e:
        if e.code != "not_found":
            raise
        say("  note    %s" % platform.tilde_text(e.message))
        notes.append(proto._printable(e.message))
    else:
        deleted = done["deleted"]
        say("  closed %s: %d files and folders deleted" % (channel, deleted))
    return taken, deleted


def _check_leave(record, kind_, server, found, say, notes):
    """Checks server state for leave; returns (leader, gone)."""
    channel, name = record["channel"], record["name"]
    leader = (membership.leader_of(found)[0] if found is not None and kind_.has_leader
              else record["leader"])
    # a local member's server is this machine
    where = "on the server" if record["ssh"] is not None else "on this machine"
    stale = membership.stale_reason(found, name, record) if found is not None else None
    gone = found is None or stale is not None
    if found is None:
        msg = "%s is gone %s" % (channel, where)
        say("  note    " + msg)
        notes.append(msg)
    elif stale is not None:
        # the own folder gone there (or a channel made again): a LEAVE would go
        # nowhere, and a sync fails on it, so the removal comes at once
        msg = "%s %s %s" % (channel, where, stale)
        say("  note    " + msg)
        notes.append(msg)
    if kind_.has_leader and leader == name and not gone:
        # only a live channel is the leader's to close; a gone or stale one's record is
        # left like a member's, since close can't remove a channel that isn't its own.
        # A former leader leaves as a member. The close is text, not a command: run as
        # printed it would delete the channel with no CLOSED and before the members'
        # DONE
        raise channels.refused("you lead %s: hand the lead over, or close it" % channel,
                               LEADER_LEAVE_FIX % channel)
    return leader, gone


def _leave_held(args, cfg, record, log, say, close, take, taken, run):
    as_json = bool(getattr(args, "json", False))
    channel = args.channel
    name = record["name"]
    kind_ = kinds.of(record)
    section = membership.section_of(record)
    leader = record["leader"]
    notes = []
    deleted = None
    leave_entry_id = None
    synced = None
    with contextlib.ExitStack() as stack:
        server = membership.record_server(cfg, record, log, stack)
        say("vcharon: %s %s  as %s on %s" % ("close" if close else "leave", channel, name,
                                             server.where))
        # the leader by the charters' terms, as the server lists it: a handoff moves it, and
        # only the taker's record follows (the record's leader stays where nothing is listed)
        found = membership.find_channel(server.list(), channel, server.where)
        if close:
            if kind_.has_leader:
                taken, deleted = _close_work(cfg, record, section, server, found, say, take, taken,
                                             notes)
            else:
                taken, deleted = _close_lobby(record, server, found, say, take, taken, notes)
            gone = True
        else:
            leader, gone = _check_leave(record, kind_, server, found, say, notes)
            if taken is None:
                taken = take()
    watcher, snap = taken
    if not close and not gone:
        own = membership.own_of(cfg, record, section)
        if own is not None and fsops.missing(os.path.join(own, entries.MEMBER_FILE)):
            if record["ssh"] is not None:
                # this machine lost the folder: a LEAVE can't be posted into it, and the sync
                # refuses an own folder without MEMBER.md once up has sent it; a rejoin brings
                # it back
                raise VCharonError("not_found", "your own folder %s has no %s on this machine"
                                   % (own, entries.MEMBER_FILE),
                                   membership.rejoin_hint(channel, record["ssh"], name))
            say("  note    %s has no %s: no LEAVE posted"
                % (platform.tilde(own), entries.MEMBER_FILE))
            notes.append(proto._printable("%s has no %s: no LEAVE posted"
                                          % (own, entries.MEMBER_FILE)))
            own = None
        # a leave whose run failed and is tried again posts no second LEAVE
        if own is not None and not entries.has_left(own, name):
            # the cleanup's lines after the posted line, in post's order
            cleanup = []
            warn_cb = (lambda line: notes.append(
                proto._printable(line.strip().removeprefix("note:").strip()))) \
                if as_json else None
            (entry_id, _), path = membership.announce(own, name, leader or record["leader"],
                                                      kind_, "LEAVE",
                                                      "%s left %s." % (name, channel),
                                                      cleanup.append, warn=warn_cb)
            leave_entry_id = entry_id
            to = kind_.announce_to(name, leader or record["leader"])
            say("  posted LEAVE %s into %s, to %s%s"
                % (entry_id, os.path.basename(path), to,
                   " (wakes no one)" if to == "@" + name else ""))
            for line in cleanup:
                say(line)
                notes.append(proto._printable(line.strip()))
        if record["ssh"] is not None:
            if as_json:
                code, sync_err = sync.sync_section(section, full=False, verbose=False, quiet=True,
                                                   notes=notes)
            else:
                code, sync_err = sync.sync_section(section, full=False, verbose=args.verbose), None
            if code != 0:
                flags_ = membership.name_flags(channel, name, record)
                msg = client_env.runnable(
                    "vcharon: the sync failed, so nothing was removed: run vcharon leave %s %s "
                    "again once vcharon sync %s %s works" % (channel, flags_, channel, flags_))
                if as_json:
                    err_code, err_msg, err_hint, err_log = (
                        sync_err or ("failed", "sync failed", None, None))
                    fix = (proto._printable(client_env.runnable(str(err_hint))) if err_hint
                           else (None if err_code == "interrupted"
                                 else msg.removeprefix("vcharon: ")))
                    doc = {
                        "ok": False,
                        "error": err_code or "failed",
                        "message": proto._printable(err_msg),
                        "fix": fix,
                        "action": "leave",
                        "channel": channel,
                        "name": name,
                        "leave_entry_id": leave_entry_id,
                        "synced": False,
                        "deleted": None,
                        "removed": [],
                        "notes": notes,
                    }
                    if err_log:
                        doc["log"] = proto._printable(err_log)
                    run.emit_json(doc)
                    return code
                say(msg)
                return code
            synced = True
    removed = []
    _remove_membership(cfg, record, section, say, (watcher, snap), removed=removed, notes=notes)
    if gone:
        # what an agent would otherwise ask its user about: there is nothing more to delete for
        # this membership; another one of the channel on this box is that one's to leave
        try:
            others = sorted(r["name"] for r in membership.records(channel) if r["name"] != name)
        except VCharonError:
            # a record that can't be read: the removal is done, and the note mustn't fail it
            others = ["(a record that can't be read)"]
        msg = ("nothing of %s as %s is left on this machine%s"
               % (channel, name, "; still here: %s (leave each on its own)" % ", ".join(others)
                  if others else ""))
        say("  note    " + msg)
        notes.append(msg)
    say("OK  %s %s" % ("closed" if close else "left", channel))
    if as_json:
        return run.emit_json({
            "ok": True,
            "action": "close" if close else "leave",
            "channel": channel,
            "name": name,
            "leave_entry_id": leave_entry_id,
            "synced": synced,
            "deleted": deleted,
            "removed": removed,
            "notes": notes,
        })
    return 0


def _told_closed(own, name):
    """Whether own, the leader's folder, holds name's entry to @all titled CLOSED, as the
    watcher matches it (entries.CLOSED_TITLE): the members were told the channel closes. None
    with no folder to read: close can't tell, so it says nothing."""
    if own is None or not os.path.isdir(own):
        return None
    for path in entries.md_files(own):
        try:
            found = entries.parse_file(path)
        except OSError:
            continue
        if any(e.name == name and entries.ALL in e.to and e.title.strip() == entries.CLOSED_TITLE
               for e in found):
            return True
    return False


def _remove_membership(cfg, record, section, say, watcher, removed=None, notes=None):
    """leave's and close's removal on this box: a remote member's local tree (only when its
    mailbox.local is exactly the computed joined/ path), its jobs' state, log and lock files;
    the watcher snapshot (a server member's keyed by the channel folder, as the local member's
    watch), read's kept version note (charter_state.version_note_path), the own folder's post lock,
    the record, a remote member's section file, and the watcher's lock last. Locks only when
    no one holds them. A server member's folder stays on the server (leave) or went with the
    channel (close). One `removed <path>` line each, the home as ~ (platform.tilde).
    watcher: (the watcher's lock this process holds, the snapshot path), from check_locks.
    The lock is released only once the record is gone, so a watcher starting then finds no
    membership, and its file is deleted as drop_held does it."""
    name = record["name"]
    lk, snap = watcher

    def drop(path, lock=False):
        if lock and snapshot.held(path):
            return
        if _remove(path):
            say("  removed %s" % platform.tilde(path))
            if removed is not None:
                removed.append(path)

    own = membership.own_of(cfg, record, section)
    # the post lock's key, from the own folder before it goes
    post_lock = entries.lock_path(own) if own is not None else None
    if record["ssh"] is not None:
        jobs = cfg.named(section)
        computed = membership.local_text(section)
        if jobs and jobs[0].mailbox.local == computed:
            local = plan.Ctx("local").resolve(computed, "mailbox.local")
            if os.path.lexists(local):
                _remove_tree(local)
                say("  removed %s" % platform.tilde(local))
                if removed is not None:
                    removed.append(local)
        elif jobs:
            say("  note    left %s in place: it isn't %s"
                % (platform.tilde(jobs[0].mailbox.local), platform.tilde(computed)))
            if notes is not None:
                notes.append(proto._printable("left %s in place: it isn't %s"
                                              % (jobs[0].mailbox.local, computed)))
        for suffix in config.MAILBOX_JOBS:
            job = section + suffix
            for path in (state.path(job), os.path.join(client_env.log_dir(), job + ".log"),
                         os.path.join(client_env.log_dir(), job + ".log.1")):
                drop(path)
            drop(os.path.join(platform.state_dir(), job + ".lock"), lock=True)
        drop(charter_state.left_out_path(section))
        drop(charter_state.seen_path(section))
    drop(charter_state.version_note_path(section))
    drop(snap)
    # a stop's request left by a stop that was killed (stop.StopRequest)
    drop(snap + ".stop")
    if post_lock is not None:
        drop(post_lock, lock=True)
    drop(membership.record_path(record["channel"], name))
    if record["ssh"] is not None:
        drop(membership.section_path(cfg, section))
    if snapshot.drop_held(lk, snap + ".lock"):
        say("  removed %s" % platform.tilde(snap + ".lock"))
        if removed is not None:
            removed.append(snap + ".lock")


def _remove_tree(path):
    """The no-link walk (DESIGN, "Create, join, leave, close"): bottom-up, links removed,
    never entered."""
    parent, name = os.path.split(os.path.abspath(path))
    cls = fsops.PathDir if fsops.WINDOWS else fsops.FdDir
    try:
        handle = cls.open_root(fsops.resolve_root(parent))
        try:
            fsops.remove_tree(handle, name, lambda: None)
        finally:
            handle.close()
    except OSError as e:
        raise fsops.error(e, path)
