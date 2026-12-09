"""vcharon list, prune, create, join, leave, close and lead: command dispatch; client."""

from __future__ import annotations

import functools
import os
import sys

from .. import client_env, config, membership
from .. import kind as kinds
from ..log import Log
from ..proto import VCharonError
from . import join_cmd, lead_cmd, leave_cmd, list_cmd


def main(args, run):
    """vcharon list, prune, create, join, leave, close and lead: exit 0, or that of the error."""
    cfg = config.load()
    as_json = bool(getattr(args, "json", False))
    log = run.log = Log(os.path.join(client_env.log_dir(), "vcharon.log"),
                        console=not as_json and args.verbose)
    log.info("vcharon %s%s; config %s" % (args.command, " " + args.channel
                                          if getattr(args, "channel", None) else "", cfg.path))
    for skip in cfg.skipped:
        log.info(skip.line)

    def say(line):
        if not as_json:
            print(line)
            sys.stdout.flush()
        log.info(line)

    if args.command == "list":
        return list_cmd.run_list(args, cfg, log, say, run)
    if args.command == "prune":
        return list_cmd.run_prune(args, cfg, log, say, run)
    if args.command in ("create", "join"):
        membership.check_channel(args.channel)
        membership.check_role(args.role)
        project = membership.project_part(args.project)
        # a membership this box has already keeps the name it joined with (DESIGN, "Which
        # membership")
        record = membership.find(args.channel, project, args.role)
        if record is not None:
            name = record["name"]
        else:
            if args.project is None:
                membership.check_not_home()
            name = membership.member_parts(cfg, project, args.role)[0]
        # stored in the record, so a hint can print the flags that find the membership
        args.ident = {"project": project, "role": args.role}
        # the undo, for a new name only: join with no record here (a lobby's after a leave)
        # learns from its claim whether the folder was there already (_join_held)
        args.project_note = None
        if args.project is None:
            args.project_note = functools.partial(membership.project_note, args.command,
                                                  args.channel, project, args.role)
        args.has_record = record is not None
        if getattr(args, "takeover", False) and not args.rejoin:
            raise VCharonError("config", "--takeover goes with --rejoin",
                               hint="add --rejoin, and only when your user confirms that this "
                               "machine made that folder")
        if args.command == "create" and args.channel == kinds.LOBBY_NAME:
            # one fixed name: "join the lobby in devbox" is then a whole instruction
            raise VCharonError("config", "the lobby is made by its first join",
                               hint="join it: vcharon join %s %s%s %s"
                               % (kinds.LOBBY_NAME, "--local" if args.local
                                  else "--server %s" % args.server,
                                  " --shared" if args.shared else "",
                                  membership.flags(project, args.role)))
        if record is None:
            membership.check_record_collision(
                args.channel, name, membership.read_record(args.channel, name), args.ident)
        # a role forgotten, or one too many: said, never refused (only its step 1); at every
        # join, a rejoin too, since a session that joins again with other flags than the
        # other agent's is told only here. The other membership may be another agent's
        # session in this folder (the leader's, say), so the note names it, never calls it
        # the reader's; and it says both memberships stand, so it doesn't read as a clash
        # with this join
        args.extra_notes = []
        for other in membership.records(args.channel):
            if other["project"] == project and (other["role"] or None) != args.role:
                note = ("this project also holds %s on this machine as %s (%s), another "
                        "session's or yours with other flags; that membership stands, and this "
                        "join is a separate one"
                        % (args.channel, other["name"], membership.record_flags(other)))
                say("note: " + note)
                args.extra_notes.append(note)
        detected = client_env.detect_agent()
        # agent_given: --agent, or found in the environment; a rejoin updates agent: only then.
        # The claimer is set after need_machine: a Mac or Windows box without its id gets
        # that check's own refusal first
        args.fields = {"agent": args.agent or detected or "other",
                       "agent_given": bool(args.agent or detected), "claimer": None}
        if args.command == "create":
            return join_cmd.create(args, cfg, name, log, say, run)
        return join_cmd.join(args, cfg, name, log, say, run)
    record = membership.membership(args.channel, args.project, args.role)
    if args.command == "lead":
        return lead_cmd.lead(args, cfg, record, log, say, run)
    return leave_cmd.leave(args, cfg, record, log, say, close=args.command == "close", run=run)
