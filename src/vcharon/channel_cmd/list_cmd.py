"""vcharon list and vcharon prune (DESIGN, "Removing idle members"); client."""

from __future__ import annotations

import contextlib
import datetime
import os

from .. import channels, charter, client_env, entries, membership, pathrules, proto
from .. import kind as kinds
from ..proto import VCharonError, shown_hint

# why a folder stays: channels.prune's keys, and the one only this machine knows (its own
# membership, by its join record)
KEPT_OWN = "own"
KEPT_TEXT = {
    channels.KEPT_GONE: "gone already",
    channels.KEPT_NOT_MEMBER: "not a member's folder (a link or a file)",
    channels.KEPT_CHARTER: "it holds CHANNEL.md (the leader's, a former leader's, or the "
                           "lobby founder's)",
    channels.KEPT_ACTIVE: "active again",
    channels.KEPT_ITEMS: "it holds more than %d files and folders, more than one run removes "
                         "for the members' syncs (each deletes at most 500 at once)"
                         % channels.PRUNE_MAX_ITEMS,
    channels.KEPT_BUDGET: "over %d deletes for the members' syncs in one run: run again once "
                          "their watchers have synced" % channels.PRUNE_MAX_ITEMS}
OWN_TEXT = "this machine's own membership; to end it: vcharon leave %s %s"
# "idle over" here and in IDLE_CHANNEL_NOTE takes days_text: "1 day", not "1 days"
IDLE_HEAD = "vcharon: prune  (%s)  members idle over %s"
REMOVE_NEXT = "  to remove them, your user runs: vcharon prune --yes %s"
IDLE_CHANNEL_NOTE = ("  note: %s: every member is idle over %s, its leader too: nothing of "
                     "it is removed; its leader closes it, or your user deletes it at the server")


def _root_listings(args, cfg, log, stack):
    """(server, [(root_server, listing), ...], shared_problem): inspects home, shared, or
    both roots according to args.home / args.shared."""
    server = membership.connect_server(args, cfg, log, stack)
    problem = None
    if args.shared:
        if not server.has_shared():
            raise VCharonError("config", channels.SHARED_NOT_LINUX, channels.SHARED_NOT_LINUX_FIX)
        twin = server.shared_root()
        return server, [(twin, twin.list())], None
    listings = [(server, server.list())]
    if not args.home:
        twin, shared, problem = membership.shared_listing(server)
        if twin is not None:
            listings.append((twin, shared))
    return server, listings, problem


def _check_selected(server, listings, selected):
    """Checks that each requested channel exists as a usable channel in at least one
    inspected root. A stray of that name in one root doesn't block a valid channel in
    another; if no root holds it as a channel, a stray's refusal wins over not_found."""
    for channel in selected:
        found = False
        unusable = None
        for one, listing in listings:
            try:
                if membership.find_channel(listing, channel, one.where) is not None:
                    found = True
                    break
            except VCharonError as e:
                if unusable is None:
                    unusable = e
        if not found:
            if unusable is not None:
                raise unusable
            raise membership.list_fixed(server, channels.no_channel(channel))


def _filter_listing(listing, wanted):
    if not wanted:
        return listing
    return {"channels": [ch for ch in listing["channels"] if ch["name"] in wanted],
            "others": []}


def run_list(args, cfg, log, say, run):
    """vcharon list [C ...] (--server ALIAS | --local) [--home | --shared] [--json]."""
    selected = list(dict.fromkeys(args.channels))
    for channel in selected:
        membership.check_channel(channel)
    with contextlib.ExitStack() as stack:
        server, listings, problem = _root_listings(args, cfg, log, stack)
    if selected:
        _check_selected(server, listings, selected)
    wanted = set(selected)
    filtered = [(one, _filter_listing(listing, wanted)) for one, listing in listings]
    if args.json:
        root = "shared" if args.shared else "home" if args.home else "both"
        if args.shared:
            doc = {"ok": True, "server": server.ssh, "root": root, "channels": None,
                   "others": None, "shared": {k: v for k, v in
                                              list_json(server, filtered[0][1]).items()
                                              if k != "server"}}
        else:
            doc = dict(ok=True, **list_json(server, filtered[0][1]))
            doc["root"] = root
            doc["shared"] = None if len(filtered) < 2 else {
                k: v for k, v in list_json(server, filtered[1][1]).items() if k != "server"}
            if problem is not None:
                doc["shared"] = {"error": _error_json(problem)}
        return run.emit_json(doc)
    # the ages are of headings' times, which are local with no zone
    now = datetime.datetime.now()  # noqa: DTZ005
    for i, (one, listing) in enumerate(filtered):
        if i == 0 or listing["channels"] or listing["others"]:
            say("vcharon: list  (%s)" % one.where)
            if i == 0 and not listing["channels"] and not listing["others"]:
                say("  no channels")
            _say_listing(listing, say, now)
    if problem is not None:
        say(_shared_note(server, problem))
    return 0


def _shared_note(server, e):
    """list's note line for a shared root that failed its checks: its error and fix."""
    where = "this machine's" if server.ssh is None else "%s's" % server.ssh
    line = "  note: %s shared root isn't listed: %s" % (where, e.message)
    if e.hint is not None:
        line += "; fix: %s" % shown_hint(e.hint)
    return line


def _error_json(e):
    """An error as --json carries one in place of a result: {"code", "message", "fix"}."""
    return {"code": e.code, "message": proto._printable(e.message),
            "fix": None if e.hint is None else proto._printable(str(e.hint))}


def _say_listing(listing, say, now):
    """list's lines of one root's channels, after its head line."""
    for ch in listing["channels"]:
        leaders = ch["leaders"]
        leader, term = membership.leader_of(ch)
        newest = ch.get("newest")
        fmt = _format_of(ch)
        size = _bytes_of(ch)
        # a lobby has no leader: the folder that holds CHANNEL.md is its founder
        say("  %s  %s %s%s  members %s  newest %s  format %s  age %s  size %s"
            % (ch["name"], "a lobby, founder" if _kind_of(ch) == kinds.LOBBY.name else "leader",
               leader or "?", " (term %d)" % term if leader and term and term > 1 else "",
               ", ".join(ch["members"]) or "none",
               entries.minute_stamp(newest) if isinstance(newest, (int, float)) else "-",
               "-" if fmt is None else fmt, age_text(_created(ch), now),
               "-" if size is None else charter.size_text(size)))
        if not leaders:
            say("    note: no member's folder holds %s: ask the user" % entries.CHANNEL_FILE)
        elif leader is None:
            say("    note: %s: ask the user" % membership.no_leader(ch["name"], ch).message)
        for one in member_info(ch):
            say("    %s  box %s  os %s  agent %s  project %s  idle %s"
                % tuple([one["name"]] + [one[k] or "-" for k in channels.LIST_FIELDS]
                        + [idle_text(one["idle_seconds"])]))
        for stray in ch.get("strays", []):
            say("    note: %s at its top isn't a member's folder" % pathrules.show(stray))
        if leader is not None:
            # the join's own check, as a note: the other channels are still listed
            note = charter.format_note(ch["name"], ch)
            if note is not None:
                say("    note: %s" % client_env.runnable(note))
    for other in listing["others"]:
        say("  note: %s: %s" % (pathrules.show(other["name"]), other["why"]))


def _format_of(ch):
    fmt = ch.get("format")
    return fmt if isinstance(fmt, int) and not isinstance(fmt, bool) else None


def _kind_of(ch):
    """A listed channel's kind name, "work" or "lobby"; None when its format and kind are
    ones this vcharon can't use (charter.check refuses them)."""
    try:
        charter.check(ch.get("name"), ch)
    except VCharonError:
        return None
    return kinds.of_name(ch.get("kind")).name


def _bytes_of(ch):
    n = ch.get("bytes")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None


def _created(ch):
    """A listed channel's creation time as list --json gives it (entries.TIME_FORMAT): its
    CHANNEL.md's created:, else the channel folder's mtime (a later time: a join or leave
    changes it), else None."""
    created = ch.get("created")
    if isinstance(created, str) and entries.parse_time(created) is not None:
        return created
    made = ch.get("made")
    if isinstance(made, (int, float)) and not isinstance(made, bool):
        return entries.stamp(made)
    return None


def age_text(created, now):
    """How long ago created (entries.TIME_FORMAT, local) was, to now, short: "5 min", "3 h",
    "12 d"; "-" for None. A time ahead of now (another machine's clock or zone) is 0 min."""
    when = entries.parse_time(created) if created is not None else None
    if when is None:
        return "-"
    return _minutes_text(max(0, int((now - when).total_seconds() // 60)))


def idle_text(seconds):
    """A member's idle seconds, short, as age_text's: "5 min", "3 h", "12 d"; "-" for None."""
    return "-" if seconds is None else _minutes_text(seconds // 60)


def _minutes_text(minutes):
    if minutes < 60:
        return "%d min" % minutes
    if minutes < 24 * 60:
        return "%d h" % (minutes // 60)
    return "%d d" % (minutes // (24 * 60))


def _limits_of(ch):
    """A listed channel's limits as list --json gives them: each an int or null."""
    limits = ch.get("limits") if isinstance(ch.get("limits"), dict) else {}
    return {k: limits.get(k) if isinstance(limits.get(k), int)
            and not isinstance(limits.get(k), bool) else None for k in charter.LIMIT_KEYS}


def member_info(ch):
    """[{"name", "box", "os", "agent", "project", "idle_seconds"}] of a listed channel's
    members, in its members' order: from their MEMBER.md, None for each field it lacks;
    idle_seconds by the server's clock (channels.member_idle), None when unknown."""
    fields = ch.get("fields") if isinstance(ch.get("fields"), dict) else {}
    out = []
    for name in ch["members"]:
        one = fields.get(name) if isinstance(fields.get(name), dict) else {}
        out.append(dict([("name", name)] + [
            (k, one.get(k) if isinstance(one.get(k), str) else None)
            for k in channels.LIST_FIELDS] + [("idle_seconds", _count(ch, "idle", name))]))
    return out


def _count(ch, key, name):
    """ch[key][name] of a listed channel when it is a whole number, 0 or more; else None."""
    values = ch.get(key) if isinstance(ch.get(key), dict) else {}
    n = values.get(name)
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None


def list_json(server, listing):
    """vcharon list --json body: {"server", "channels", "others"} (run_list adds "schema": 1,
    "ok": true, "root", and "shared"). "server" is the alias, or null
    for --local; each channel is {"name", "kind", "leader", "term", "leaders", "founder",
    "members", "member_info", "newest", "created", "bytes", "strays", "format", "limits"}:
    "kind" is "work" or "lobby" (null for a format or kind this vcharon can't use), "leader" is
    the member that leads it by the charters' terms and "term" its term, both null when none
    or two lead at the top term ("leaders" lists every folder that holds a CHANNEL.md, a
    former leader's too); a lobby (its kind read from its one CHANNEL.md) has none, "leader"
    and "term" null and "leaders" empty, and "founder" is
    the member whose folder holds that CHANNEL.md (null in a work channel); "member_info" each
    member's {"name", "box", "os", "agent", "project"} from its MEMBER.md (null for a field it
    lacks) and "idle_seconds" (member_info), "newest" the newest entry's local time
    (YYYY-mm-dd HH:MM) or null, "created" the channel's creation time (_created) or null,
    "bytes" the total size of the files in its
    folder, "format" the channel's format from its leader's CHANNEL.md (null when it has none)
    and "limits" its {"max_mb", "max_files", "max_entry_kb"} (null each when missing); each of
    "others" is {"name", "why"}, a name at the root that isn't a usable channel. run_list adds
    "shared": the server's shared root's {"channels", "others"}, the same way, or null on a
    server that can't have one (not Linux)."""
    out = []
    for ch in listing["channels"]:
        holders = list(ch["leaders"])
        one, term = membership.leader_of(ch)
        newest = ch.get("newest")
        kind = _kind_of(ch)
        lobby = kind == kinds.LOBBY.name
        out.append({"name": ch["name"], "kind": kind,
                    "leader": None if lobby else one,
                    "term": None if lobby or one is None else term,
                    "leaders": [] if lobby else holders,
                    "founder": one if lobby else None, "members": list(ch["members"]),
                    "member_info": member_info(ch),
                    "newest": entries.minute_stamp(newest) if isinstance(newest, (int, float))
                    else None,
                    "created": _created(ch), "bytes": _bytes_of(ch),
                    "strays": [proto._printable(s) for s in ch.get("strays", [])],
                    "format": _format_of(ch), "limits": _limits_of(ch)})
    return {"server": server.ssh, "channels": out,
            "others": [{"name": proto._printable(o["name"]), "why": proto._printable(o["why"])}
                       for o in listing["others"]]}


def days_text(days):
    """--days as the idle lines say it: "1 day", "14 days"."""
    return "1 day" if days == 1 else "%d days" % days


def _own_record(server, channel, name):
    """This machine's join record of name in channel on server; True for one that can't be
    read (it may be this one); None for none, or one of another server."""
    if not os.path.lexists(membership.record_path(channel, name)):
        return None
    try:
        record = membership.read_record(channel, name)
    except VCharonError:
        return True
    if record is None:
        return True
    if ((server.machine is not None and record["machine"] != server.machine)
            or membership.is_shared(record) != server.shared):
        return None
    return record


def _idle_plan(server, listing, wanted, days):
    """([{"channel", "name", "idle_seconds", "action", "why", "deleted"}] of the members idle
    over days in the listed channels (only those named in wanted, when it has any): action
    "remove", or "keep" with why a KEPT_* key; the work channels whose every member, leader
    too, is idle; {(channel, name): the folder's files and folders, as listed}). In a work
    channel the folders to remove hold at most PRUNE_MAX_ITEMS together (channels.prune's
    budget), since each remote member's next down deletes them all in one plan: the rest are
    kept for a later run."""
    over = days * 86400
    plan, whole, items = [], [], {}
    for ch in listing["channels"]:
        if wanted and ch["name"] not in wanted:
            continue
        info = member_info(ch)
        idle = [one for one in info
                if one["idle_seconds"] is not None and one["idle_seconds"] > over]
        if not idle:
            continue
        lobby = _kind_of(ch) == kinds.LOBBY.name
        if not lobby and len(idle) == len(info) and membership.leader_of(ch)[0] is not None:
            # a whole channel gone quiet: its close is its leader's (or the user's by hand)
            whole.append(ch["name"])
            continue
        budget = channels.PRUNE_MAX_ITEMS
        for one in idle:
            name = one["name"]
            n = items[(ch["name"], name)] = _count(ch, "items", name) or 0
            why = None
            if name in ch.get("leaders", ()):
                why = channels.KEPT_CHARTER
            elif _own_record(server, ch["name"], name) is not None:
                why = KEPT_OWN
            elif not lobby and n > channels.PRUNE_MAX_ITEMS:
                why = channels.KEPT_ITEMS
            elif not lobby and n > budget:
                why = channels.KEPT_BUDGET
            elif not lobby:
                budget -= n
            plan.append({"channel": ch["name"], "name": name, "idle_seconds": one["idle_seconds"],
                         "action": "keep" if why else "remove", "why": why, "deleted": None})
    return plan, whole, items


def _kept_text(one):
    if one["why"] == KEPT_OWN:
        return client_env.runnable(OWN_TEXT % (one["channel"], membership.name_flags(
            one["channel"], one["name"], _record_or_none(one["channel"], one["name"]))))
    return KEPT_TEXT.get(one["why"], one["why"])


def _record_or_none(channel, name):
    try:
        return membership.read_record(channel, name)
    except VCharonError:
        return None


def run_prune(args, cfg, log, say, run):
    """vcharon prune [--yes]: the members idle over --days, each to remove or
    kept with why; with --yes each removal is channel.prune's, which checks again at the
    server. Without --yes nothing changes. A removal that fails doesn't stop the others; the
    first failure is raised at the end (exit 1); under --json, one schema-1 object merges
    "ok": false, "error", "message" and "fix" with empty stderr. On a
    Linux server the shared root's members too, as a group of their own, as list shows them
    (--json's "shared": {"members", "idle_channels"}, or null; a shared folder that fails its
    checks is a note, and "shared": {"error"}, as in list: membership.shared_listing). --home:
    the root in the home alone, the shared root never read; --shared: the shared root alone,
    its group always printed, refused where there can be none, and a shared folder that fails
    its checks is the command's error: the user asked for that root."""
    selected = list(dict.fromkeys(args.channels))
    for channel in selected:
        membership.check_channel(channel)
    days = args.days if args.days is not None else channels.IDLE_DAYS
    with contextlib.ExitStack() as stack:
        server, listings, problem = _root_listings(args, cfg, log, stack)
        if selected:
            _check_selected(server, listings, selected)
        failed = None
        groups = []
        wanted = set(selected)
        for one, listing in listings:
            plan, whole, items = _idle_plan(one, listing, wanted, days)
            if args.yes:
                # every group's removals run; the first failure is raised at the end
                got = _prune_idle(one, plan, items, days)
                failed = failed or got
            groups.append((one, plan, whole, listing))
    if args.json:
        doc = {"ok": failed is None, "server": server.ssh, "days": days, "yes": bool(args.yes),
               "root": "shared" if args.shared else "home" if args.home else "both",
               "members": groups[0][1], "idle_channels": groups[0][2], "shared": None}
        if args.shared:
            doc["members"] = doc["idle_channels"] = None
            doc["shared"] = {"members": groups[0][1], "idle_channels": groups[0][2]}
        elif len(groups) > 1:
            doc["shared"] = {"members": groups[1][1], "idle_channels": groups[1][2]}
        if problem is not None:
            doc["shared"] = {"error": _error_json(problem)}
        if failed is not None:
            doc["error"] = failed.code
            doc["message"] = proto._printable(failed.message)
            doc["fix"] = (None if not failed.hint
                          else proto._printable(client_env.runnable(str(failed.hint))))
        run.emit_json(doc)
    else:
        for i, (one, plan, whole, listing) in enumerate(groups):
            # the shared root's group whenever list shows it (run_list), so its "none" says
            # that root was checked too; with --shared it is the only group
            if i == 0 or listing["channels"] or listing["others"]:
                _say_idle(one, plan, whole, days, selected, say)
        if problem is not None:
            say(_shared_note(server, problem))
        if not args.yes and any(m["action"] == "remove" for g in groups for m in g[1]):
            flags_ = [membership.where_flag(server)]
            if args.home or args.shared:
                flags_.append("--home" if args.home else "--shared")
            if args.days is not None:
                flags_.append("--days %d" % days)
            flags_ += selected
            say(client_env.runnable(REMOVE_NEXT % " ".join(flags_)))
    if failed is not None:
        raise failed
    return 0


def _prune_idle(server, plan, items, days):
    """--yes: each member of plan to remove goes through channel.prune on server, its entry
    updated; the first failure, or None."""
    failed = None
    # per channel, what this run's removals leave of a member down's deletes; the server
    # decides by it (a member kept since the listing frees its share for the next)
    budgets = {}
    for one in plan:
        if one["action"] == "keep" and one["why"] != channels.KEPT_BUDGET:
            one["action"] = "kept"
            continue
        key = (one["channel"], one["name"])
        budget = budgets.setdefault(one["channel"], channels.PRUNE_MAX_ITEMS)
        try:
            got = server.prune(one["channel"], one["name"], days, budget)
        except VCharonError as e:
            if e.code == "protocol":
                raise
            one["action"], one["why"] = "failed", proto._printable("%s: %s" % (e.code, e.message))
            failed = failed or e
            # it may be renamed already, so its copies go with the members' next downs
            budgets[one["channel"]] = max(0, budget - items[key])
            continue
        if not isinstance(got, dict):
            raise VCharonError("protocol", "a malformed channel.prune result")
        if isinstance(got.get("idle"), int) and not isinstance(got.get("idle"), bool):
            one["idle_seconds"] = got["idle"]
        if got.get("kept"):
            one["action"], one["why"] = "kept", str(got["kept"])
        else:
            one["action"], one["why"] = "removed", None
            n = got.get("items")
            n = n if isinstance(n, int) and not isinstance(n, bool) else items[key]
            budgets[one["channel"]] = max(0, budget - n)
            deleted = got.get("deleted")
            one["deleted"] = (deleted if isinstance(deleted, int)
                              and not isinstance(deleted, bool) else None)
    return failed


def _say_idle(server, plan, whole, days, selected, say):
    say(IDLE_HEAD % (server.where, days_text(days)))
    if selected:
        say("  channels: %s" % ", ".join(selected))
    if not plan and not whole:
        say("  none")
    channel = None
    for one in plan:
        if one["channel"] != channel:
            channel = one["channel"]
            say("  %s" % channel)
        line = "    %s  %s  idle %s" % (one["action"], one["name"], idle_text(one["idle_seconds"]))
        if one["action"] in ("keep", "kept", "failed"):
            line += ": %s" % _kept_text(one)
        elif one["action"] == "removed" and one["deleted"] is not None:
            line += ": %d files and folders deleted" % one["deleted"]
        say(line)
    for name in whole:
        say(IDLE_CHANNEL_NOTE % (name, days_text(days)))
