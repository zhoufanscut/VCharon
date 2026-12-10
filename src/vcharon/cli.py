"""The command line (DESIGN, "Command line"): its verbs, their output and exit codes,
and dispatch to the sync runner."""

from __future__ import annotations

import argparse
import os
import string
import sys
import time

from . import (
    VERSION,
    channel_cmd,
    channels,
    charter,
    client_env,
    config,
    doctor,
    entries,
    fsops,
    guide,
    install,
    keys,
    membership,
    pathrules,
    plan,
    platform,
    proto,
    skill,
    ssh,
    sync,
)

# `run` is the name of Run objects here.
from . import kind as kinds
from .command import Run, guarded, load_config, say, utf8_output
from .log import Log
from .mailbox import post as post_mod
from .mailbox import read as read_mod
from .mailbox import stop as stop_mod
from .mailbox import watch as watch_mod
from .proto import VCharonError

# Importing this module loads every client module (helper.py runs only on the server, and
# update.py is left for vcharon update): a long-running command imports nothing after its
# start (DESIGN, "Running watchers").

EXIT_CODES = """exit codes: 0 ok, 1 refused or failed, 2 busy (a lock is held), 3 usage or config,
  4 couldn't connect or start the helper, 130 Ctrl-C, 143 SIGTERM (watch, sync --repeat).
  watch: 0 a change, 10 quiet (--max-minutes), 11 error, 12 another watcher (or a create,
  join, leave or close of the member) runs, 13 closed, 14 vcharon was updated (start it again),
  15 a binary's bootloader process was killed, 16 nothing new (--once), 17 stopped (unwatch).
Every refusal ends with a fix: line, a command to run or one line of text."""

AGENT_POINTER = ("For AI agents: run 'vcharon agent-guide' for the full contract, "
                 "or 'vcharon agent-guide TOPIC' for deep topics.")

DESCRIPTION = """File-based channels for AI agents, on one machine or across machines over plain
SSH. C is a channel's name. Your member name comes from this box, the project (the folder that
holds .git, .svn or .hg, or --project) and --role; after a join, from your join record."""


TOP_HELP = "vcharon --help"
PRUNE_MIGRATION_HINT = "idle-member cleanup moved to vcharon prune --help"
UNWATCH_MIGRATION_HINT = "stopping a watcher moved to vcharon unwatch %s"
UNWATCH_HELP_HINT = "stopping a watcher moved to vcharon unwatch --help"
LEAD_MIGRATION_HINT = ("use vcharon lead offer C @NAME (leader) or vcharon lead take C (member; "
                       "add --gone only on your user's word)")
DOCTOR_SERVER_HINT = "vcharon doctor --server %s"
PING_ALIAS_HINT = "vcharon ping %s"
PING_HELP_HINT = "vcharon ping --help"
GUIDE_MIGRATION_HINT = "guide moved to vcharon agent-guide"
GUIDE_TOPICS_MIGRATION_HINT = "guide moved to vcharon agent-guide %s"


class _Parser(argparse.ArgumentParser):
    # argparse exits with 2 on a usage error, and 2 means busy; ours is a usage error (3).
    def error(self, message):
        raise VCharonError("config", message, hint="vcharon %s --help"
                           % self.prog.partition(" ")[2] if " " in self.prog else TOP_HELP)


# --repeat's limit: the watcher's --every for a streaming watch is 1 to 300 too.
REPEAT_MAX = 300


def _number(low, high, what):
    """An argparse type: a whole number of what, low to high, in ASCII digits (str.isdigit()
    also takes "²", which int() refuses)."""
    def parse(text):
        if (not text or any(c not in string.digits for c in text) or len(text) > 9
                or not low <= int(text) <= high):
            raise argparse.ArgumentTypeError("must be a whole number of %s, %d to %d: %r"
                                             % (what, low, high, text))
        return int(text)
    return parse


_repeat_seconds = _number(1, REPEAT_MAX, "seconds")


def _parser():
    # no abbreviations: a prefix (sync --ful) would become part of the flags' contract
    parser = _Parser(prog="vcharon", description=DESCRIPTION,
                     epilog=EXIT_CODES + "\n\n" + AGENT_POINTER,
                     formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=VERSION,
                        help="print the version and exit")
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    def verb(name, text, example, description=None):
        desc = description if description is not None else text[0].upper() + text[1:] + "."
        one = commands.add_parser(name, help=text, description=desc,
                                  epilog="example: %s" % example,
                                  formatter_class=argparse.RawDescriptionHelpFormatter,
                                  allow_abbrev=False)
        one.add_argument("-v", "--verbose", action="store_true",
                         help="also print log lines to stderr")
        return one

    def parent_verb(name, text, example):
        one = commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".",
                                  epilog="example: %s" % example,
                                  formatter_class=argparse.RawDescriptionHelpFormatter,
                                  allow_abbrev=False)
        actions = one.add_subparsers(dest="action", metavar="<action>")
        actions.required = True
        return one, actions

    def subverb(actions, name, text, description, example):
        one = actions.add_parser(name, help=text, description=description,
                                 epilog="example: %s" % example,
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
        one.add_argument("-v", "--verbose", action="store_true",
                         help="also print log lines to stderr")
        return one

    def channel(one):
        one.add_argument("channel", metavar="C", help="the channel's name")

    def ident(one):
        one.add_argument("--project", metavar="P", help="your name's project part; default: "
                         "the nearest folder that holds .git, .svn or .hg, from the current "
                         "directory up")
        one.add_argument("--role", metavar="R", help="your name's last part, 1 to 6 of a-z0-9: "
                         "a second session in the same project on this box passes one")

    def ignored(one):
        # The guide has a second session in a folder pass --role on every command: a verb that
        # acts on no membership takes both and ignores them, so the rule has no exception.
        for flag, metavar in (("--project", "P"), ("--role", "R")):
            one.add_argument(flag, metavar=metavar, help="ignored: this verb acts on no "
                             "membership")

    def where(one):
        group = one.add_mutually_exclusive_group(required=True)
        group.add_argument("--server", metavar="ALIAS", help="the server, over ssh (an "
                           "~/.ssh/config alias, user@host or ssh://user@host:port): you are a "
                           "remote member, with a local copy that vcharon syncs")
        group.add_argument("--local", action="store_true", help="this machine holds the "
                           "channel root: you write your folder in it directly")

    def where_list(one):
        group = one.add_mutually_exclusive_group(required=True)
        group.add_argument("--server", metavar="ALIAS", help="the server, over ssh (an "
                           "~/.ssh/config alias, user@host or ssh://user@host:port)")
        group.add_argument("--local", action="store_true", help="this machine's channel root")

    def root_scope(one):
        root = one.add_mutually_exclusive_group()
        root.add_argument("--home", action="store_true", help="only the channel root in the home "
                          "folder (default: both roots on Linux)")
        root.add_argument("--shared", action="store_true", help="only the server's shared root "
                          "(/var/tmp/vcharon, Linux only)")

    def as_json(one):
        one.add_argument("--json", action="store_true", help="print one JSON object instead")

    def shared(one):
        one.add_argument("--shared", action="store_true", help="the server's shared root "
                         "(/var/tmp/vcharon, Linux only), for people on separate accounts: any "
                         "account there can read, change or delete its channels; later "
                         "commands take it from the join record")

    one = verb("agent-guide", "print the AI agent contract (start here), or topics",
               "vcharon agent-guide")
    one.add_argument("topics", metavar="TOPIC", nargs="*", help="optional deep topics, printed "
                     "in the order given: %s (omit for the full contract)"
                     % ", ".join(guide.TOPICS))
    ignored(one)
    one = verb("setup", "write the config; without --box, print what this machine uses",
               "vcharon setup --box laptop")
    one.add_argument("--box", metavar="NAME", help="this machine's part of every member name, "
                     "at most %d of a-z0-9_- (default: the OS: mac, win, linux)" % config.BOX_MAX)
    as_json(one)
    ignored(one)
    key = verb("key", "unlock an ssh key into this OS's agent or keychain, so runs stop failing "
               "after a reboot", "vcharon key devbox")
    key.add_argument("dest", metavar="ALIAS", nargs="?",
                     help="the server whose key to unlock, and test")
    key.add_argument("--key", metavar="FILE", dest="key_file",
                     help="the private key file to unlock, instead of the one ssh finds")
    ignored(key)
    doc = verb("doctor", "check this machine, the servers of your channels and their syncs; "
               "changes nothing", "vcharon doctor --server devbox")
    doc.add_argument("--server", metavar="ALIAS", help="check this server only")
    as_json(doc)
    ignored(doc)
    ping = verb("ping", "connect, echo 1 MiB, check the server's Python", "vcharon ping devbox")
    ping.add_argument("dest", metavar="ALIAS", help="an ~/.ssh/config alias, user@host, or "
                      "ssh://user@host:port")
    as_json(ping)
    ignored(ping)
    upd = verb("update", "update this binary from GitHub releases, asking first (your user's "
               "only; agents may run --check)", "vcharon update --check")
    upd.add_argument("--yes", action="store_true", help="install without asking")
    upd.add_argument("--force", action="store_true",
                     help="install the latest even if it isn't newer")
    upd.add_argument("--json", action="store_true",
                     help="print one JSON object; installs only with --yes")
    upd.add_argument("--rc", action="store_true", help="count pre-releases too")
    upd.add_argument("--check", action="store_true", help="only say if a newer one is out")
    ignored(upd)

    one = verb("list", "list a server's channels, their leaders and members",
               "vcharon list --server devbox")
    one.add_argument("channels", metavar="C", nargs="*",
                     help="only these channels (default: every channel)")
    where_list(one)
    root_scope(one)
    as_json(one)
    ignored(one)
    one = verb("prune", "list or remove idle members' folders (your user's only, never an "
               "agent's)", "vcharon prune --server devbox")
    one.add_argument("channels", metavar="C", nargs="*",
                     help="only these channels (default: every channel)")
    where_list(one)
    one.add_argument("--days", metavar="N", type=_number(1, channels.IDLE_DAYS_MAX, "days"),
                     help="idle over N days (default %d); 1 to %d"
                     % (channels.IDLE_DAYS, channels.IDLE_DAYS_MAX))
    one.add_argument("--yes", action="store_true", help="remove them (never a leader's, nor "
                     "this machine's own membership); without it nothing changes")
    root_scope(one)
    as_json(one)
    ignored(one)

    def agent(one):
        one.add_argument("--agent", choices=client_env.AGENTS, help="the agent you are, for "
                         "MEMBER.md and vcharon list (default: found from the environment, "
                         "else other)")

    one = verb("create", "create a channel; you lead it", "vcharon create myapp --server devbox")
    channel(one)
    where(one)
    shared(one)
    ident(one)
    agent(one)
    for flag, key, what, default in (
            ("--max-mb", "max_mb", "MB", "the most each member's folder may hold, in MB "
             "(default %d)" % charter.DEFAULT_MAX_MB),
            ("--max-files", "max_files", "files", "the most files each member's folder may "
             "hold (default %d)" % charter.DEFAULT_MAX_FILES),
            ("--max-entry-kb", "max_entry_kb", "kB", "the most an entry file may hold, in kB "
             "(default %d)" % charter.DEFAULT_MAX_ENTRY_KB)):
        low, high = charter.BOUNDS[key]
        one.add_argument(flag, dest=key, metavar="N", type=_number(low, high, what),
                         help="%s; %d to %d" % (default, low, high))
    as_json(one)
    one = verb("join", "join a channel as a member", "vcharon join myapp --server devbox")
    channel(one)
    where(one)
    shared(one)
    ident(one)
    agent(one)
    one.add_argument("--rejoin", action="store_true", help="take an existing folder of your "
                     "name without a record here; only when the user says it's yours")
    one.add_argument("--takeover", action="store_true", help="with --rejoin: take the folder "
                     "though another machine's id holds it; only when the user confirms this "
                     "is that machine")
    as_json(one)
    one = verb("leave", "leave a channel (a member; a work channel's leader closes it)",
               "vcharon leave myapp")
    channel(one)
    ident(one)
    as_json(one)
    one = verb("close", "close and delete a work channel (its leader only)",
               "vcharon close myapp")
    channel(one)
    one.add_argument("--yes", action="store_true", help="the lobby only: close it, deleting "
                     "every member's folder; only on your user's word (ignored in a work "
                     "channel)")
    ident(one)
    as_json(one)
    _lead, lead_actions = parent_verb("lead", "offer or take the lead of a work channel",
                                      "vcharon lead offer myapp @mac-web")
    one = subverb(lead_actions, "offer", "the leader only: offer the lead to a member",
                  "Offer the lead of a work channel to a member, with a HANDOFF entry to it; "
                  "it takes the lead with vcharon lead take C.",
                  "vcharon lead offer myapp @mac-web")
    channel(one)
    one.add_argument("target", metavar="@NAME",
                     help="the member to offer the lead to (@NAME or NAME)")
    ident(one)
    as_json(one)
    one = subverb(lead_actions, "take", "take the lead of a work channel (on an offer, or --gone)",
                  "Take the lead of a work channel on the leader's offer naming you, or with "
                  "--gone once the leader has been inactive %d min (only on your user's word)."
                  % (channels.GONE_AFTER // 60),
                  "vcharon lead take myapp")
    channel(one)
    one.add_argument("--gone", action="store_true", help="take it though no offer names you: "
                     "only on your user's word, and only once the leader has been inactive %d "
                     "min" % (channels.GONE_AFTER // 60))
    ident(one)
    as_json(one)
    one = verb("whoami", "your name, folder, local or remote, server; without C, every "
               "channel you joined from this project", "vcharon whoami myapp --json")
    one.add_argument("channel", metavar="C", nargs="?", help="the channel's name")
    one.add_argument("--all", action="store_true", help="in a lobby: also the members not "
                     "seen in 24 h")
    ident(one)
    as_json(one)

    one = verb("post", "post an entry to a .md file in your own folder: the one --into names, "
               "else RESULTS.md (in a lobby, the day's chat-YYYY-MM-DD.md)",
               "vcharon post myapp --to @mac-myapp --title \"step 2 done\" --body \"tests pass\"")
    channel(one)
    one.add_argument("--to", action="append", required=True, metavar="@NAME",
                     help="@<name> or <name>, or @all/all (in a work channel, the leader only); "
                     "repeat --to or separate with spaces or commas")
    one.add_argument("--title", required=True, help="the entry's title, one line")
    one.add_argument("--re", metavar="NAME#N", help="the entry this answers")
    body = one.add_mutually_exclusive_group()
    body.add_argument("--body", metavar="TEXT", help="the body; without --body or --body-file, "
                      "stdin is the body. A body line that starts like a Markdown heading gets "
                      "'> ' in front")
    body.add_argument("--body-file", metavar="PATH",
                      help="read the body (UTF-8) from PATH ('-' for stdin)")
    dest = one.add_mutually_exclusive_group()
    dest.add_argument("--into", metavar="NAME.md", help="the .md file in your own folder, a "
                      "subfolder's with a / (default: RESULTS.md; in a lobby, the day's "
                      "chat-YYYY-MM-DD.md)")
    dest.add_argument("--steps", action="store_true", help="the leader's plan: --into STEPS.md, "
                      "the leader of a work channel only")
    one.add_argument("--no-sync", action="store_true", help="a remote member: don't send the "
                     "entry to the server now; your watcher or the next sync sends it")
    ident(one)
    as_json(one)
    one = verb("read", "every member's entries, in one order; with IDs, just those entries, "
               "whole", "vcharon read myapp mac-myapp#3")
    channel(one)
    one.add_argument("ids", metavar="ID", nargs="*", help="only these entries (<name>#<n>, "
                     "as the watcher prints them), each with its header and body")
    one.add_argument("--to-me", action="store_true", help="only the entries your watcher "
                     "prints as to you: or to all:")
    one.add_argument("--last", type=_number(1, 1000000, "entries"), metavar="N",
                     help="only the newest N entries")
    one.add_argument("--full", action="store_true", help="each entry's other header lines and "
                     "its body too")
    ident(one)
    as_json(one)
    one = verb("watch", "print what reaches you, one line per entry (runs until stopped unless "
               "--until-change or --once)", "vcharon watch myapp --until-change",
               description="Print what reaches you, one line per entry. Without --until-change, "
               "--once or --max-minutes, runs until stopped (stop it with vcharon unwatch C).")
    channel(one)
    mode = one.add_mutually_exclusive_group()
    mode.add_argument("--until-change", action="store_true", help="exit after the first round "
                      "that printed a change or an error that counts (for a background command)")
    mode.add_argument("--once", action="store_true", help="one round at once, then exit: 0 a "
                      "change, 16 nothing new (a check between steps, for an agent with no "
                      "background commands)")
    one.add_argument("--every", type=_number(1, 86400, "seconds"), metavar="S",
                     help="seconds between rounds (a local member %d; a remote member %d, 1 to "
                     "%d; with --no-stream %d)" % (watch_mod.DIR_EVERY, watch_mod.STREAM_EVERY,
                                                   watch_mod.STREAM_EVERY_MAX,
                                                   watch_mod.RUN_EVERY))
    one.add_argument("--max-minutes", type=_number(1, 1440, "minutes"), metavar="M",
                     help="exit between rounds after this many minutes (default: none; 25 with "
                     "--until-change)")
    one.add_argument("--fresh", action="store_true", help="ignore the saved snapshot")
    one.add_argument("--no-stream", action="store_true", help="a remote member: a sync each "
                     "round, in place of one long-lived vcharon sync --repeat")
    one.add_argument("--presence", action="store_true", help="the lobby: also print the other "
                     "members' JOIN, REJOIN and LEAVE, each a change (for an agent "
                     "coordinating others)")
    one.add_argument("--max-errors", type=_number(1, 1000, "rounds"), metavar="N",
                     help="with --until-change: exit after this many failed rounds in a row "
                     "(default 10); a streaming watch counts %d s of failing as one"
                     % watch_mod.STREAM_ERROR_ROUND)
    ident(one)
    one = verb("unwatch", "stop this membership's watcher on this machine",
               "vcharon unwatch myapp")
    channel(one)
    ident(one)
    as_json(one)
    one = verb("sync", "a remote member: push your folder, pull the others'",
               "vcharon sync myapp --full")
    channel(one)
    one.add_argument("--repeat", type=_repeat_seconds, metavar="S",
                     help="(internal: started by watch; runs until stdin closes) keep one "
                     "connection open and sync again and again, S (1 to %d) seconds after each "
                     "round ends; each round prints its errors and a ROUND <exit code> line"
                     % REPEAT_MAX)
    one.add_argument("--full", action="store_true", help="compare both ends by content, and "
                     "send only what the other end doesn't hold; reads every file on both ends")
    one.add_argument("--dry-run", action="store_true", help="build and check the plan, print "
                     "it, change nothing and save nothing")
    one.add_argument("--allow-deletes", action="store_true", help="allow more than 500 deletes "
                     "in this one sync (not with --repeat or --reset)")
    one.add_argument("--reset", choices=("up", "down"), help="forget what this box has "
                     "synced: up (your folder, sent) or down (the others', pulled); the next "
                     "sync --full compares by content")
    ident(one)

    _skill, skill_actions = parent_verb("skill", "write the skill that points at vcharon "
                                        "agent-guide", "vcharon skill install --claude")
    one = subverb(skill_actions, "install", "write it for Claude Code, Codex and Antigravity "
                  "(no flag: existing agent folders)",
                  "Write the skill where each agent looks for user skills; with no flag, writes "
                  "only where ~/.claude, ~/.agents or ~/.gemini already exists (pass a flag to "
                  "create it). A file that vcharon didn't write is refused.",
                  "vcharon skill install --codex")
    for agent, parts in skill.AGENTS:
        one.add_argument("--" + agent, action="store_true", help="~/%s/%s/SKILL.md"
                         % ("/".join(parts), skill.NAME))
    ignored(one)
    return parser


def main(argv=None):
    # (DESIGN, "Launch rules"): UTF-8 on every OS, before any command acts. A Windows console's
    # code page, or a POSIX locale or PYTHONIOENCODING that isn't UTF-8, would otherwise fail
    # the first name it can't hold, after a create or join has already done its work.
    utf8_output()
    run = Run()
    if client_env.is_frozen() and platform.os_name() == "windows":
        # the copies earlier updates renamed the running binary to (DESIGN, "Self-update")
        install.sweep_old()
        # a kill of the bootloader alone must end this process too (DESIGN, "Running
        # watchers")
        run.parent = install.exit_with_parent(run.parent_gone)
    return _main(argv, run)


# global flags accepted before a verb or between a parent verb and its sub-action
HOIST_BOOL = frozenset({"-v", "--verbose", "--json"})
HOIST_VALUE = frozenset({"--project", "--role"})
# the verbs whose list of positionals may go on after a flag, and the list's dest
LISTS_AROUND_FLAGS = {"read": "ids", "agent-guide": "topics", "list": "channels",
                      "prune": "channels"}


def _subparsers_of(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def _all_flags_of(parser):
    flags = set()
    for action in parser._actions:
        flags.update(action.option_strings)
    return flags


def _value_flags_of(parser):
    flags = set()
    for action in parser._actions:
        if action.option_strings and action.nargs != 0:
            flags.update(action.option_strings)
    return flags


def _set_json_mode(run, value):
    if run is not None:
        run.json_mode = bool(value)


def _take_hoistable(words, start):
    """Scans leading options from start up to the first non-option token (or '--').
    Returns (kept, hoisted, next_idx)."""
    kept, hoisted = [], []
    i = start
    while i < len(words):
        word = words[i]
        if word == "--" or not word.startswith("-"):
            break
        if word in HOIST_BOOL:
            hoisted.append(word)
            i += 1
            continue
        name, sep, _ = word.partition("=")
        if sep and name in HOIST_VALUE:
            hoisted.append(word)
            i += 1
            continue
        if word in HOIST_VALUE:
            if i + 1 < len(words) and not words[i + 1].startswith("-"):
                hoisted.extend((word, words[i + 1]))
                i += 2
                continue
            kept.append(word)
            if i + 1 < len(words) and words[i + 1] not in ("-h", "--help", "--version", "--"):
                kept.append(words[i + 1])
                i += 2
                continue
            i += 1
            continue
        kept.append(word)
        i += 1
    return kept, hoisted, i


def _scan_verb_tokens(tokens, value_flags):
    """Token-aware scan of arguments after a verb: skips option values and stops inspecting
    options after '--'. Returns (has_help, options, positionals)."""
    has_help, options, positionals = False, [], []
    after_dd = False
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if after_dd:
            positionals.append(tok)
            i += 1
            continue
        if tok == "--":
            after_dd = True
            i += 1
            continue
        if tok in ("-h", "--help"):
            has_help = True
            i += 1
            continue
        if tok.startswith("--"):
            name, sep, val = tok.partition("=")
            if sep:
                options.append((name, val))
                i += 1
                continue
            if tok in value_flags and i + 1 < len(tokens) and tokens[i + 1] != "--":
                options.append((tok, tokens[i + 1]))
                i += 2
                continue
            options.append((tok, None))
            i += 1
            continue
        if tok.startswith("-") and len(tok) > 1:
            if tok in value_flags and i + 1 < len(tokens) and tokens[i + 1] != "--":
                options.append((tok, tokens[i + 1]))
                i += 2
                continue
            options.append((tok, None))
            i += 1
            continue
        positionals.append(tok)
        i += 1
    return has_help, options, positionals


def _check_migration(verb, subparser, tail, scanned=None):
    """Targeted exit-3 migration hints for removed 0.10.0 spellings and server-alias slips,
    run on normalized tokens before argparse and LISTS_AROUND_FLAGS."""
    has_help, options, positionals = (
        scanned if scanned is not None
        else _scan_verb_tokens(tail, _value_flags_of(subparser)))
    if has_help:
        return
    flags = {flag for flag, _ in options}
    if verb == "list" and "--remove-idle" in flags:
        raise _usage("--remove-idle moved to the prune command", PRUNE_MIGRATION_HINT)
    if verb == "watch" and "--stop" in flags:
        chan = positionals[0] if positionals else None
        if chan and not chan.startswith("-") and not any(c.isspace() for c in chan):
            raise _usage("--stop moved to the unwatch command",
                         UNWATCH_MIGRATION_HINT % client_env.quote_command([chan]))
        raise _usage("--stop moved to the unwatch command", UNWATCH_HELP_HINT)
    if verb == "post" and "--file" in flags:
        raise _usage("--file is now --into", "--file is now --into (destination .md in your "
                     "folder); to read the body from a file, pass --body-file PATH")
    if (verb == "doctor" and positionals and "--server" not in flags
            and not positionals[0].startswith("-")):
        raise _usage("doctor takes --server ALIAS, not a positional argument: %s" % positionals[0],
                     DOCTOR_SERVER_HINT % client_env.quote_command([positionals[0]]))
    if verb == "ping" and "--server" in flags:
        val = next((v for f, v in options if f == "--server" and v is not None), None)
        target = val if val is not None else (
            positionals[0] if positionals and not positionals[0].startswith("-") else None)
        raise _usage("ping takes a positional ALIAS, not --server",
                     PING_ALIAS_HINT % client_env.quote_command([target])
                     if target else PING_HELP_HINT)


def _preprocess_argv(words, parser, run=None):
    """Hoists global flags (-v/--verbose, --json, --project, --role) before a verb or between
    a parent verb and its sub-action, enables run.json_mode when --json appears in option
    position (outside --help/--version and option values), catches removed 0.10.0 spellings,
    and refuses --json on text-only verbs with a JSON error envelope."""
    kept_lead, hoisted_lead, idx = _take_hoistable(words, 0)
    lead_help = "-h" in kept_lead or "--help" in kept_lead
    lead_ver = "--version" in kept_lead
    lead_json = "--json" in hoisted_lead
    if "--update" in kept_lead and not lead_help and not lead_ver:
        tail_help, tail_opts, _ = _scan_verb_tokens(words[idx:], HOIST_VALUE)
        if not tail_help and (lead_json or ("--json", None) in tail_opts):
            _set_json_mode(run, True)
        if not tail_help:
            raise _usage("--update is now a command: vcharon update",
                         "use vcharon update (or vcharon update --check)")
    if idx >= len(words) or words[idx] == "--":
        if lead_help and hoisted_lead and all(t in ("-h", "--help") for t in kept_lead):
            return ["--help"]
        if lead_json and not lead_help and not lead_ver:
            _set_json_mode(run, True)
        return words
    verb = words[idx]
    commands_map = _subparsers_of(parser)
    if verb not in commands_map:
        tail_help, tail_opts, positionals = _scan_verb_tokens(words[idx + 1:], HOIST_VALUE)
        if (not lead_help and not lead_ver and not tail_help
                and (lead_json or ("--json", None) in tail_opts)):
            _set_json_mode(run, True)
        if verb == "guide" and not kept_lead and not lead_help and not lead_ver:
            if (not tail_help and positionals
                    and all(topic in guide.TOPICS for topic in positionals)):
                raise _usage("guide moved to agent-guide",
                             GUIDE_TOPICS_MIGRATION_HINT % " ".join(positionals))
            raise _usage("guide moved to agent-guide", GUIDE_MIGRATION_HINT)
        return words
    subparser = commands_map[verb]
    actions_map = _subparsers_of(subparser)
    if actions_map:
        kept_mid, hoisted_mid, act_idx = _take_hoistable(words, idx + 1)
        has_action = act_idx < len(words) and words[act_idx] in actions_map
        mid_json = "--json" in hoisted_mid
        if has_action:
            action = words[act_idx]
            leaf = actions_map[action]
            tail = hoisted_lead + hoisted_mid + words[act_idx + 1:]
            mid_help = "-h" in kept_mid or "--help" in kept_mid
            tail_help, tail_opts, _ = _scan_verb_tokens(tail, _value_flags_of(leaf))
            wants_json = ("--json", None) in tail_opts
            if wants_json and not lead_help and not lead_ver and not mid_help and not tail_help:
                _set_json_mode(run, True)
                if not kept_lead and not kept_mid and "--json" not in _all_flags_of(leaf):
                    raise _usage("--json is not supported by %s %s" % (verb, action),
                                 "leave out --json")
            return kept_lead + [verb] + kept_mid + [action] + tail
        tail_help, tail_opts, _ = _scan_verb_tokens(words[idx + 1:], HOIST_VALUE)
        mid_help = lead_help or tail_help
        wants_json = lead_json or mid_json or ("--json", None) in tail_opts
        if wants_json and not mid_help and not lead_ver:
            _set_json_mode(run, True)
        if verb == "lead" and not kept_lead and not mid_help:
            mid_flags = {tok.partition("=")[0] for tok in kept_mid}
            if ("--to" in mid_flags or "--gone" in mid_flags
                    or (act_idx < len(words) and words[act_idx] != "--")):
                raise _usage("lead now takes a subcommand: offer or take", LEAD_MIGRATION_HINT)
        if mid_help and not kept_lead:
            return [verb, "--help"]
        if not kept_lead and (hoisted_lead or hoisted_mid):
            return [verb] + kept_mid + words[act_idx:]
        return words
    tail = hoisted_lead + words[idx + 1:]
    normalized = kept_lead + [verb] + tail
    tail_help, tail_opts, positionals = _scan_verb_tokens(tail, _value_flags_of(subparser))
    wants_json = ("--json", None) in tail_opts
    if wants_json and not lead_help and not lead_ver and not tail_help:
        _set_json_mode(run, True)
    if not kept_lead and not lead_help and not lead_ver:
        _check_migration(verb, subparser, tail, scanned=(tail_help, tail_opts, positionals))
        if wants_json and not tail_help and "--json" not in _all_flags_of(subparser):
            raise _usage("--json is not supported by %s" % verb, "leave out --json")
    return normalized


def _main(argv, run):
    def dispatch():
        words = sys.argv[1:] if argv is None else list(argv)
        parser = _parser()
        words = _preprocess_argv(words, parser, run)
        try:
            args, extra = parser.parse_known_args(words)
        except SystemExit as e:
            # --help, --version
            return e.code if isinstance(e.code, int) else 0
        if extra and args.command in LISTS_AROUND_FLAGS:
            # IDs, topics or channels on both sides of a flag (read C a#1 --full b#2, agent-guide
            # lobby --role x rules): argparse takes only the first run of them into the list
            dest = LISTS_AROUND_FLAGS[args.command]
            setattr(args, dest, getattr(args, dest) + [w for w in extra if not w.startswith("-")])
            extra = [w for w in extra if w.startswith("-")]
        if extra:
            # parse_args would say the same, but from the top parser, whose fix is the top
            # help: a flag unknown after a verb is the verb's to explain
            raise _usage("unrecognized arguments: %s" % " ".join(extra),
                         _help_hint(args, words, extra, parser))
        if args.command is None:
            parser.error("the following arguments are required: <command>")
        return COMMANDS[args.command](args, run)

    return guarded(dispatch, run)


def _extra_pos(words, token):
    """Index of the word in words that token (from parse_known_args's extra) came from, or
    None. A bundled short flag like -vx or -vxyz splits off its known prefix and leaves a
    suffix token like -x or -xyz that isn't a verbatim word."""
    if token in words:
        return words.index(token)
    if token.startswith("-") and not token.startswith("--") and len(token) > 1:
        tail = token[1:]
        for i, word in enumerate(words):
            if word.startswith("-") and not word.startswith("--") and word[1:].endswith(tail):
                return i
    return None


def _help_hint(args, words, extra, parser=None):
    """The help command for words the parse left over: the verb's (or sub-action's, for
    skill/lead) when they come after it, else the top help."""
    command = args.command
    if command is None or command not in words:
        return TOP_HELP
    cmd_pos = words.index(command)
    pos = _extra_pos(words, extra[0])
    if pos is not None and cmd_pos > pos:
        return TOP_HELP
    sub = _subparsers_of(parser).get(command) if parser is not None else None
    action = getattr(args, "action", None) if (sub is not None and _subparsers_of(sub)) else None
    if action and pos is not None:
        try:
            act_pos = words.index(action, cmd_pos + 1)
        except ValueError:
            act_pos = None
        if act_pos is not None and act_pos > pos:
            action = None
    return "vcharon %s --help" % " ".join([command] + ([action] if action else []))


def _usage(message, hint):
    return VCharonError("config", message, hint=hint)


# --- a membership's commands: whoami, post, read, watch, sync ---

def _membership(args):
    """(the record of the membership args mean, the flags that find it again): DESIGN,
    "Which membership"."""
    record = membership.membership(args.channel, args.project, args.role)
    return record, membership.member_flags(record)


def _whoami(args, run):
    return read_mod.whoami(args, run)


def _stdin_bytes():
    return sys.stdin.buffer.read()


def _post(args, run):
    return post_mod.main(args, run, _stdin_bytes)


def _read(args, run):
    return read_mod.main(args, run)


def _watch(args, run):
    """vcharon watch C: a local member's watch of the channel folder, or a remote member's of
    its synced copy; the watcher's own exit codes."""
    # every line the watch prints goes through out, so a later Ctrl-C knows whether an EXIT
    # line came already
    out = run.noting_exit(say, len(entries.stamp(time.time())) + 1)

    def stamped(line):
        out("%s %s" % (entries.stamp(time.time()), line))

    with run.stoppable(stamped):
        return _watch_member(args, run, stamped, out)


def _unwatch(args, run):
    """vcharon unwatch C: asks the membership's watcher on this machine to end, through a
    request file beside its lock (stop.ask_stop), and waits for its lock to come free. 0 when
    none runs or it stopped; refused (exit 1) when the lock is still held after
    stop.STOP_TIMEOUT, with the request removed. Not a watcher: no EXIT line of its own."""
    record, flags = _membership(args)
    name, channel = record["name"], args.channel
    snapshot = membership.record_snapshot(record)

    def asked(pid):
        # before the wait, so a stop that takes seconds isn't silent
        print("asked the watcher of %s in %s to stop; waiting up to %d s"
              % (name, channel, stop_mod.STOP_TIMEOUT), flush=True)

    got = stop_mod.ask_stop(snapshot, asked=None if args.json else asked)
    if got is None:
        if args.json:
            return run.emit_json({
                "ok": True,
                "channel": channel,
                "name": name,
                "running": False,
                "stopped": False,
                "taken": False,
                "pid": None,
            })
        print("no watcher of %s in %s runs on this machine" % (name, channel))
        return 0
    pid, stopped, taken = got
    # the PID its lock named, when it wrote one (DESIGN, "Lock")
    held_by = " (PID %d)" % pid if pid else ""
    if stopped:
        if args.json:
            return run.emit_json({
                "ok": True,
                "channel": channel,
                "name": name,
                "running": True,
                "stopped": True,
                "taken": bool(taken),
                "pid": pid,
            })
        # its lock is free either way; only a watcher that took the request was stopped by it
        print("the watcher of %s in %s stopped%s" % (name, channel, held_by) if taken
              else stop_mod.STOP_NOT_TAKEN + held_by)
        return 0
    err = channels.refused(
        "the watcher of %s in %s didn't stop within %d s (%s.lock is still held)%s"
        % (name, channel, stop_mod.STOP_TIMEOUT, snapshot, held_by),
        stop_mod.STOP_FIX % (channel, " ".join(flags)))
    if args.json:
        run.emit_json(dict(
            run.error_doc(err),
            channel=channel,
            name=name,
            running=True,
            stopped=False,
            taken=False,
            pid=pid,
        ))
    raise err


def _watch_member(args, run, say, out):
    """_watch's work; say prints a line with the time in front, as every watcher line; out,
    watch_dir's and watch_job's, a line that has it already."""
    if args.once:
        # each would change what one round means: a deadline, a pace, an error streak, and
        # --fresh a baseline, which would take what came as seen without printing it
        for flag, on in (("--until-change", args.until_change),
                         ("--max-minutes", args.max_minutes is not None),
                         ("--max-errors", args.max_errors is not None),
                         ("--every", args.every is not None), ("--fresh", args.fresh)):
            if on:
                raise _usage("--once doesn't go with %s" % flag, "leave out %s" % flag)
    if args.max_errors is not None and not args.until_change:
        raise _usage("--max-errors needs --until-change", "add --until-change, or leave out "
                     "--max-errors")
    # a config vcharon can't read refuses the watch, as it does every other command
    cfg = load_config()
    record, flags = _membership(args)
    if args.presence and kinds.of(record) is kinds.WORK:
        # a usage error, as --steps in a lobby: the flag has no use in this kind of channel
        raise _usage("--presence is for the lobby",
                     "a work channel's JOIN and LEAVE already reach its leader; leave out "
                     "--presence")
    # every start, a restart after EXIT updated too: the own MEMBER.md's vcharon: line follows
    # an update made without a rejoin (a leader never rejoins). Before the watchdog's start, so
    # nothing it reads counts as an import after the start
    try:
        tree, _ = membership.tree_of(cfg, record)
    except VCharonError:
        # a missing section: the watch refuses it below, with its own fix
        tree = None
    # before anything the watch writes (MEMBER.md's vcharon: line, the snapshot and its lock,
    # the watching line): output into the channel goes to every member (DESIGN, "The watcher
    # in a channel"). Here, in the watcher the user started, for both kinds of member: a
    # remote member's sync child writes to pipes of this process
    inside = None if tree is None else watch_mod.output_in_tree(tree)
    if inside is not None:
        shown = pathrules.printable(inside)
        # "if your redirect created it": a >> onto an entry file or MEMBER.md matches too, and
        # an agent follows a fix line as written
        fix = ("send the watcher's output to a file outside the channel; if your redirect "
               "created %s, delete it")
        hint = fix % ("`%s`" % shown)
        if client_env.runnable(hint) != hint:
            # a file name holding " vcharon <verb>" would be respelled as a command
            hint = fix % "that file"
        raise _usage("the watcher's output goes to %s, a file in the channel: every member "
                     "gets that file" % shown, hint)
    channel_limits = membership.channel_limits(record)
    if record["ssh"] is None:
        if args.no_stream:
            raise _usage("--no-stream is for a remote member; you are a local member of %s"
                         % args.channel, "leave out --no-stream")
    else:
        # a --once check runs one sync, never the streaming child, at --no-stream's pace (the
        # pace its last-watched stamp keeps)
        stream = not args.no_stream and not args.once
        if stream and args.every is not None and args.every > watch_mod.STREAM_EVERY_MAX:
            raise _usage("--every: 1 to %d seconds when streaming" % watch_mod.STREAM_EVERY_MAX,
                         "give a smaller --every, or add --no-stream")
    # computed before the watchdog's start (reading the skill's text may import modules), but
    # emitted by watch_dir/watch_job only after the --once snapshot check and lock acquisition
    # pass. Not for a --once check: join and every watcher start say it already
    note = None if args.once else skill.stale_note()

    def on_start():
        if tree is not None:
            channel_cmd.join_cmd.refresh_version(os.path.join(tree, record["name"]),
                                                 record["name"])
            if kinds.of(record).has_leader:
                # MEMBER.md's leader: follows a handoff the same way, by the charters' terms
                channel_cmd.join_cmd.refresh_leader(
                    os.path.join(tree, record["name"]), record["name"],
                    membership.chain_of(record, tree).leader)

    dog = run.watch_code(say)
    limits = {"fresh": args.fresh, "until_change": args.until_change,
              "max_minutes": args.max_minutes or (25 if args.until_change else None),
              "max_errors": args.max_errors or 10, "updated": dog.changed,
              "orphaned": lambda: run.orphaned("watch"), "once": args.once,
              "note": note, "on_start": on_start}
    if kinds.of(record) is not kinds.WORK:
        # the record's kind; a work channel's watch gets none, and reads its record
        limits["kind_"] = kinds.of(record)
    if args.presence:
        limits["presence"] = True
    if record["ssh"] is None:
        return watch_mod.watch_dir(membership.local_root(record),
                                   record["name"], args.every or watch_mod.DIR_EVERY, out=out,
                                   folder_limits=(channel_limits["max_mb"] * charter.MB,
                                                  channel_limits["max_files"]),
                                   record=record, flags=" ".join(flags), **limits)
    every = args.every or (watch_mod.STREAM_EVERY if stream else watch_mod.RUN_EVERY)
    return watch_mod.watch_job(membership.section_of(record), [args.channel] + flags, every,
                               out=out, stream=stream, **limits)


def _sync(args, run):
    """vcharon sync C: a remote member's section, its up and down jobs; --reset forgets one
    job's saved state."""
    if args.reset is not None:
        for flag, on in (("--repeat", args.repeat is not None), ("--full", args.full),
                         ("--dry-run", args.dry_run), ("--allow-deletes", args.allow_deletes)):
            if on:
                raise _usage("--reset doesn't go with %s" % flag, "run the reset on its own, "
                             "then sync")
    if args.repeat is not None and args.allow_deletes:
        raise _usage("--repeat doesn't go with --allow-deletes", "leave one of them out")
    cfg = load_config()
    record, flags = _membership(args)
    membership.channel_limits(record)
    if record["ssh"] is None:
        raise channels.refused(
            "you are a local member of %s: your folder is in the channel itself, so there is "
            "nothing to sync" % args.channel,
            "vcharon read %s %s" % (args.channel, " ".join(flags)))
    section = membership.section_of(record)
    if args.reset == "up":
        _own_folder_intact(cfg, record)
    if args.reset is not None:
        return sync.reset("%s.%s" % (section, args.reset), args.verbose, run)
    return sync.run_jobs([section], full=args.full, dry_run=args.dry_run, repeat=args.repeat,
                         allow_deletes=args.allow_deletes, verbose=args.verbose, run=run)


def _own_folder_intact(cfg, record):
    """--reset up's refusal while the own folder lacks MEMBER.md: forgotten, up's state can't
    guard the server's copy any more, and the next sync makes the folder again, empty; a
    rejoin brings the files back instead."""
    jobs = cfg.named(membership.section_of(record))
    if not jobs:
        return
    own = plan.Ctx("local").resolve(jobs[0].mailbox.own_folder, "mailbox.local")
    if fsops.missing(os.path.join(own, entries.MEMBER_FILE)):
        raise channels.refused(
            "your own folder %s has no %s: forgetting what up has sent would leave it so"
            % (own, entries.MEMBER_FILE),
            membership.rejoin_hint(record["channel"], record["ssh"], record["name"]))


def _doctor(args, run):
    return doctor.main(args, run)


def _setup(args, run):
    """vcharon setup [--box NAME]: the config file made when missing; --box sets [vcharon]
    box in it. Prints the box this machine uses and where the config is. Never prompts."""
    wrote = config.setup_file(args.box)
    cfg = load_config()
    notes = []
    if args.box is None and cfg.box is None:
        notes.append(client_env.runnable(
            "to name this machine otherwise (laptop, a name each of your machines has its own "
            "of): vcharon setup --box NAME"))
    if args.box is not None and membership.records():
        notes.append("your channels keep the names you joined with")
    if args.json:
        return run.emit_json({
            "ok": True,
            "config": cfg.path,
            "written": bool(wrote),
            "box": cfg.box_name,
            "box_source": cfg.box_source,
            "notes": notes,
        })
    say("vcharon: setup")
    say("  config   %s%s" % (platform.tilde(cfg.path), " (written)" if wrote else ""))
    say("  box      %s" % platform.tilde_text(cfg.box_text()))
    for note in notes:
        say("  note: %s" % note)
    say("OK")
    return 0


COMMANDS = {
    "agent-guide": lambda args, run: _agent_guide(args),
    "setup": _setup,
    "key": lambda args, run: _key(args, run),
    "doctor": _doctor,
    "ping": lambda args, run: _ping(args, run),
    "update": lambda args, run: _update(args, run),
    "list": channel_cmd.main, "prune": channel_cmd.main, "create": channel_cmd.main,
    "join": channel_cmd.main, "leave": channel_cmd.main, "close": channel_cmd.main,
    "lead": channel_cmd.main,
    "whoami": _whoami, "post": _post, "read": _read, "watch": _watch, "unwatch": _unwatch,
    "sync": _sync, "skill": lambda args, run: _skill(args),
}


def _agent_guide(args):
    """vcharon agent-guide [TOPIC ...]: the full contract, or named deep topics, on stdout."""
    text = guide.page(args.topics)
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


def _skill(args):
    """vcharon skill install [--claude] [--codex] [--agy]: with no flag, writes only where each
    agent's home folder (~/.claude, ~/.agents, ~/.gemini) already exists; explicit flags create
    the folder."""
    chosen = [a for a, _ in skill.AGENTS if getattr(args, a)]
    agents = chosen or [a for a, _ in skill.AGENTS]
    say("vcharon: skill install")
    skill.install(agents, say, create=bool(chosen))
    say("OK")
    return 0


def _update(args, run):
    if args.check:
        for flag, on in (("--yes", args.yes), ("--force", args.force)):
            if on:
                raise _usage("--check never installs, so it doesn't go with %s" % flag,
                             "leave out %s, or --check" % flag)
    # Only here, not at the top: no other command needs the network modules, and this one is
    # short-lived; after its swap it imports nothing more.
    from . import update as update_mod
    return update_mod.main(args, run)


def _ping(args, run):
    started = time.monotonic()
    cfg = load_config()
    ssh.check_dest(args.dest)
    as_json = bool(args.json)
    log = run.log = Log(os.path.join(client_env.log_dir(), "vcharon.log"),
                        console=not as_json and args.verbose)
    log.info("vcharon %s ping %s; Python %s (%s) on %s; config %s%s"
             % (VERSION, args.dest, platform.python_version(), sys.executable,
                platform.os_name(), cfg.path, "" if cfg.exists else " (missing: defaults)"))

    def out(line):
        if not as_json:
            say(line)

    out("vcharon: ping %s" % args.dest)
    warnings = []
    with ssh.Session(cfg.settings, args.dest, log) as session:
        hello = session.open()
        out("  helper   vcharon %s, protocol %s, Python %s"
            % (hello.get("version"), hello.get("protocol"), hello.get("python")))
        out("  server   %s, user %s, home %s"
            % (hello.get("distro") or hello.get("os"), hello.get("user"), hello.get("home")))
        warning = client_env.distro_warning(hello)
        if warning is not None:
            # a warning, never a failure: other servers may work
            out("  warn     %s" % warning)
            warnings.append({"code": "untested_distro", "message": proto._printable(warning),
                             "fix": None})
        if hello.get("machine"):
            # hashed, as doctor shows this machine's on the server
            machine = client_env.shown_machine(hello["machine"])
            out("  machine  id %s (hashed)" % machine)
        else:
            machine = None
            out("  machine  none (jobs that keep state won't run)")
            warnings.append({"code": "no_machine_id",
                             "message": "server has no machine id (jobs that keep state won't "
                                        "run)",
                             "fix": None})
        out("  connect  %.2f s  (ssh start to hello, bundle %s)"
            % (session.handshake_seconds, "sent" if session.bundle_sent else "cached"))
        if session.junk_bytes:
            junk_msg = ("the server's shell printed %d bytes before vcharon started; see the log"
                        % session.junk_bytes)
            out("  warn     %s" % junk_msg)
            warnings.append({"code": "shell_output", "message": junk_msg, "fix": None})
        connect_seconds = session.handshake_seconds
        bundle_sent = bool(session.bundle_sent)
        data = bytes(range(256)) + os.urandom(1 << 20)
        echo_started = time.monotonic()
        back = session.echo(data)
        seconds = time.monotonic() - echo_started
        if back != data:
            raise VCharonError("protocol", "the echo came back different: %d bytes sent, %d "
                               "received, first difference at byte %d"
                               % (len(data), len(back), _first_difference(data, back)),
                               hint="see the log; the connection isn't binary-safe")
        out("  echo     %d bytes, byte-identical, %.2f s round trip" % (len(data), seconds))
    total = time.monotonic() - started
    log.info("ping OK in %.1f s" % total)
    out("OK  (%.1f s)" % total)
    if as_json:
        return run.emit_json({
            "ok": True,
            "server": args.dest,
            "version": hello.get("version"),
            "protocol": hello.get("protocol"),
            "python": hello.get("python"),
            "os": hello.get("os"),
            "distro": hello.get("distro"),
            "user": hello.get("user"),
            "home": hello.get("home"),
            "machine": machine,
            "connect_seconds": round(connect_seconds, 3),
            "bundle_sent": bundle_sent,
            "echo_bytes": len(data),
            "echo_seconds": round(seconds, 3),
            "total_seconds": round(total, 3),
            "warnings": warnings,
        })
    return 0


def _key(args, run):
    """vcharon key (DESIGN, "Keys without prompts"): the terminal first, then the arguments and the
    config, then keys.unlock."""
    if not keys.terminal():
        raise keys.needs_terminal()
    if args.dest is None and args.key_file is None:
        raise VCharonError("config", "give a destination, or --key FILE", hint=keys.KEY_EXAMPLE)
    if args.dest is not None:
        ssh.check_dest(args.dest)
    key_file = None
    if args.key_file is not None:
        key_file = os.path.abspath(os.path.expanduser(args.key_file))
        if not os.path.isfile(key_file):
            raise VCharonError("config", "%s isn't a file" % ssh.shown(key_file),
                               hint="check the path")
    cfg = load_config()
    log = run.log = Log(os.path.join(client_env.log_dir(), "vcharon.log"), console=args.verbose)
    log.info("vcharon %s key %s%s; Python %s (%s) on %s; config %s%s"
             % (VERSION, args.dest or "", " --key %s" % ssh.shown(key_file) if key_file else "",
                platform.python_version(), sys.executable, platform.os_name(), cfg.path,
                "" if cfg.exists else " (missing: defaults)"))

    def emit(line):
        say(line)
        log.info(line)

    return keys.unlock(cfg.settings, args.dest, key_file, log, emit)


def _first_difference(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return min(len(a), len(b))
