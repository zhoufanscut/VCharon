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
    platform,
    plugin,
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
from .plugins import dir as dir_plugin  # noqa: F401  (loaded at start: see below)
from .proto import VCharonError

# Importing this module loads every client module, the plugins too though plugin.py loads them by
# name (helper.py runs only on the server, and update.py is left for vcharon --update): a
# long-running command imports nothing after its start (DESIGN, "Running watchers").

EXIT_CODES = """exit codes: 0 ok, 1 refused or failed, 2 busy (a lock is held), 3 usage or config,
  4 couldn't connect or start the helper, 130 Ctrl-C, 143 SIGTERM (watch, sync --repeat).
  watch: 0 a change, 10 quiet (--max-minutes), 11 error, 12 another watcher (or a create,
  join, leave or close of the member) runs, 13 closed, 14 vcharon was updated (start it again),
  15 a binary's bootloader process was killed, 16 nothing new (--once), 17 stopped (--stop).
Every refusal ends with a fix: line, a command to run or one line of text."""

DESCRIPTION = """File-based channels for AI agents, on one machine or across machines over plain
SSH. C is a channel's name. Your member name comes from this box, the project (the folder that
holds .git, .svn or .hg, or --project) and --role; after a join, from your join record."""


TOP_HELP = "vcharon --help"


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
    parser = _Parser(prog="vcharon", description=DESCRIPTION, epilog=EXIT_CODES,
                     formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--version", action="version", version=VERSION,
                        help="print the version and exit")
    # --update is a flag, not a verb: the verbs are what agents run, and an agent never
    # updates (DESIGN, "Self-update"). Its options have their own dests, so a verb's --json
    # can't be taken for its.
    # one line each, like --check's: the top help is one screen
    parser.add_argument("--update", action="store_true", help="update this binary from "
                        "GitHub releases, asking first")
    parser.add_argument("--yes", dest="update_yes", action="store_true",
                        help="with --update: install without asking")
    parser.add_argument("--force", dest="update_force", action="store_true",
                        help="with --update: install the latest even if it isn't newer")
    parser.add_argument("--json", dest="update_json", action="store_true",
                        help="with --update: print one JSON object; installs only with --yes")
    parser.add_argument("--rc", dest="update_rc", action="store_true",
                        help="with --update: count pre-releases too")
    parser.add_argument("--check", dest="update_check", action="store_true",
                        help="with --update: only say if a newer one is out")
    commands = parser.add_subparsers(dest="command", metavar="<command>")

    def verb(name, text, example):
        one = commands.add_parser(name, help=text, description=text[0].upper() + text[1:] + ".",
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

    def as_json(one):
        one.add_argument("--json", action="store_true", help="print one JSON object instead")

    def shared(one):
        one.add_argument("--shared", action="store_true", help="the server's shared root "
                         "(/var/tmp/vcharon, Linux only), for people on separate accounts: any "
                         "account there can read, change or delete its channels; later "
                         "commands take it from the join record")

    one = verb("setup", "write the config; without --box, print what this machine uses",
               "vcharon setup --box laptop")
    one.add_argument("--box", metavar="NAME", help="this machine's part of every member name, "
                     "at most %d of a-z0-9_- (default: the OS: mac, win, linux)" % config.BOX_MAX)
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
    ignored(ping)

    one = verb("list", "list a server's channels, their leaders and members",
               "vcharon list --server devbox")
    one.add_argument("channels", metavar="C", nargs="*", help="with --remove-idle: only these "
                     "channels")
    where(one)
    as_json(one)
    one.add_argument("--remove-idle", action="store_true", help="your user's only, never an "
                     "agent's: list the folders of members idle over --days, and with --yes "
                     "remove them (never a leader's, nor this machine's own membership)")
    one.add_argument("--days", metavar="N", type=_number(1, channels.IDLE_DAYS_MAX, "days"),
                     help="with --remove-idle: idle over N days (default %d); 1 to %d"
                     % (channels.IDLE_DAYS, channels.IDLE_DAYS_MAX))
    one.add_argument("--yes", action="store_true", help="with --remove-idle: remove them; "
                     "without it nothing changes")
    root = one.add_mutually_exclusive_group()
    root.add_argument("--home", action="store_true", help="with --remove-idle: only the "
                      "channel root in the home folder (default: both roots)")
    root.add_argument("--shared", action="store_true", help="with --remove-idle: only the "
                      "server's shared root (/var/tmp/vcharon, Linux only)")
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
    one = verb("leave", "leave a channel (a member; a work channel's leader closes it)",
               "vcharon leave myapp")
    channel(one)
    ident(one)
    one = verb("close", "close and delete a work channel (its leader only)",
               "vcharon close myapp")
    channel(one)
    one.add_argument("--yes", action="store_true", help="the lobby only: close it, deleting "
                     "every member's folder; only on your user's word (ignored in a work "
                     "channel)")
    ident(one)
    one = verb("lead", "take the lead of a work channel, or (the leader) offer it",
               "vcharon lead myapp")
    channel(one)
    one.add_argument("--to", metavar="@NAME", help="the leader only: offer the lead to this "
                     "member, with a HANDOFF entry to it; it takes it with vcharon lead C")
    one.add_argument("--gone", action="store_true", help="take it though no offer names you: "
                     "only on your user's word, and only once the leader has been inactive %d "
                     "min" % (channels.GONE_AFTER // 60))
    ident(one)
    one = verb("whoami", "your name, folder, local or remote, server; without C, every "
               "channel you joined from this project", "vcharon whoami myapp --json")
    one.add_argument("channel", metavar="C", nargs="?", help="the channel's name")
    one.add_argument("--all", action="store_true", help="in a lobby: also the members not "
                     "seen in 24 h")
    ident(one)
    as_json(one)

    one = verb("post", "post an entry to a .md file in your own folder: the one --file names, "
               "else RESULTS.md (in a lobby, the day's chat-YYYY-MM-DD.md)",
               "vcharon post myapp --to @mac-myapp --title \"step 2 done\" --body \"tests pass\"")
    channel(one)
    one.add_argument("--to", nargs="+", required=True, metavar="@NAME",
                     help="@<name> ..., or @all (in a work channel, the leader only); one "
                     "argument or several")
    one.add_argument("--title", required=True, help="the entry's title, one line")
    one.add_argument("--re", metavar="NAME#N", help="the entry this answers")
    one.add_argument("--body", metavar="TEXT", help="the body; without it, stdin is the body. "
                     "A body line that starts like a Markdown heading gets '> ' in front")
    one.add_argument("--file", metavar="NAME.md", help="the .md file in your own folder, a "
                     "subfolder's with a / (default: RESULTS.md; in a lobby, the day's "
                     "chat-YYYY-MM-DD.md)")
    one.add_argument("--steps", action="store_true", help="the leader's plan: --file STEPS.md, "
                     "the leader of a work channel only")
    one.add_argument("--no-sync", action="store_true", help="a remote member: don't send the "
                     "entry to the server now; your watcher or the next sync sends it")
    ident(one)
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
    one = verb("watch", "print what reaches you, one line per entry",
               "vcharon watch myapp --until-change")
    channel(one)
    one.add_argument("--until-change", action="store_true", help="exit after the first round "
                     "that printed a change or an error that counts (for a background command)")
    one.add_argument("--every", type=_number(1, 86400, "seconds"), metavar="S",
                     help="seconds between rounds (a local member %d; a remote member %d, 1 to "
                     "%d; with --no-stream %d)" % (watch_mod.DIR_EVERY, watch_mod.STREAM_EVERY,
                                                   watch_mod.STREAM_EVERY_MAX,
                                                   watch_mod.RUN_EVERY))
    one.add_argument("--max-minutes", type=_number(1, 1440, "minutes"), metavar="M",
                     help="exit between rounds after this many minutes (default: none; 25 with "
                     "--until-change)")
    one.add_argument("--fresh", action="store_true", help="ignore the saved snapshot")
    one.add_argument("--once", action="store_true", help="one round at once, then exit: 0 a "
                     "change, 16 nothing new (a check between steps, for an agent with no "
                     "background commands)")
    one.add_argument("--no-stream", action="store_true", help="a remote member: a sync each "
                     "round, in place of one long-lived vcharon sync --repeat")
    one.add_argument("--presence", action="store_true", help="the lobby: also print the other "
                     "members' JOIN, REJOIN and LEAVE, each a change (for an agent "
                     "coordinating others)")
    one.add_argument("--max-errors", type=_number(1, 1000, "rounds"), metavar="N",
                     help="with --until-change: exit after this many failed rounds in a row "
                     "(default 10); a streaming watch counts %d s of failing as one"
                     % watch_mod.STREAM_ERROR_ROUND)
    one.add_argument("--stop", action="store_true", help="ask this membership's watcher on "
                     "this machine to end (EXIT stopped, 17), and wait up to %d s for it"
                     % stop_mod.STOP_TIMEOUT)
    ident(one)
    one = verb("sync", "a remote member: push your folder, pull the others'",
               "vcharon sync myapp --full")
    channel(one)
    one.add_argument("--repeat", type=_repeat_seconds, metavar="S",
                     help="keep one connection open and sync again and again, S (1 to %d) "
                     "seconds after each round ends, until stdin ends; each round prints its "
                     "errors and a ROUND <exit code> line (what watch starts)" % REPEAT_MAX)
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

    one = verb("guide", "the guide topic index, or the topics named",
               "vcharon guide member rules")
    one.add_argument("topics", metavar="TOPIC", nargs="*", help="any of, printed in the order "
                     "given: %s" % ", ".join(guide.TOPICS))
    ignored(one)
    one = verb("skill", "write the skill that points agents at vcharon guide",
               "vcharon skill install --claude")
    actions = one.add_subparsers(dest="action", metavar="<action>")
    actions.required = True
    one = actions.add_parser("install", help="write it for Claude Code, Codex and Antigravity "
                             "(no flag: existing agent folders)",
                             description="Write the skill where each agent looks for user skills; "
                             "with no flag, writes only where ~/.claude, ~/.agents or ~/.gemini "
                             "already exists (pass a flag to create it). A file that vcharon "
                             "didn't write is refused.",
                             epilog="example: vcharon skill install --codex",
                             formatter_class=argparse.RawDescriptionHelpFormatter,
                             allow_abbrev=False)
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


# what may come with --update
UPDATE_FLAGS = ("--update", "--yes", "--force", "--json", "--rc", "--check")
# taken with --update and ignored, as by the verbs that act on no membership
UPDATE_IGNORED = ("--project", "--role")
# the verbs whose list of positionals may go on after a flag, and the list's dest
LISTS_AROUND_FLAGS = {"read": "ids", "guide": "topics", "list": "channels"}


def _main(argv, run):
    def dispatch():
        words = sys.argv[1:] if argv is None else list(argv)
        words = _update_alone(words)
        parser = _parser()
        try:
            args, extra = parser.parse_known_args(words)
        except SystemExit as e:
            # --help, --version
            return e.code if isinstance(e.code, int) else 0
        if extra and args.command in LISTS_AROUND_FLAGS:
            # IDs, topics or channels on both sides of a flag (read C a#1 --full b#2, guide
            # lobby --role x rules): argparse takes only the first run of them into the list
            dest = LISTS_AROUND_FLAGS[args.command]
            setattr(args, dest, getattr(args, dest) + [w for w in extra if not w.startswith("-")])
            extra = [w for w in extra if w.startswith("-")]
        if extra:
            # parse_args would say the same, but from the top parser, whose fix is the top
            # help: a flag unknown after a verb is the verb's to explain
            raise _usage("unrecognized arguments: %s" % " ".join(extra),
                         _help_hint(args, words, extra))
        _update_flags(args)
        if args.update:
            return _update(args, run)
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


def _help_hint(args, words, extra):
    """The help command for words the parse left over: the verb's (skill install's) when
    they come after it, else the top help."""
    command = args.command
    if command is None or command not in words:
        return TOP_HELP
    pos = _extra_pos(words, extra[0])
    if pos is not None and words.index(command) > pos:
        return TOP_HELP
    action = getattr(args, "action", None) if command == "skill" else None
    return "vcharon %s --help" % " ".join([command] + ([action] if action else []))


def _update_alone(words):
    """--update's refusal of a verb or another flag, before the parse (whose refusal of a
    verb's missing argument would hide it). Only --update before any verb counts: after one,
    the verb's parser refuses it as unknown. With --update, returns the words without
    --project P and --role R, which it ignores: the guide has an agent pass them on every
    command; without it, the words as given."""
    def ignored(i):
        """How many words from i on are an ignored --project P or --role R: 0, 1 or 2."""
        word = words[i]
        if "=" in word and word.split("=", 1)[0] in UPDATE_IGNORED:
            return 1
        if word in UPDATE_IGNORED and i + 1 < len(words) and not words[i + 1].startswith("-"):
            return 2
        return 0

    stripped = []
    i = 0
    while i < len(words):
        skip = ignored(i)
        if not skip:
            stripped.append(words[i])
        i += skip or 1
    lead = []
    for word in stripped:
        if not word.startswith("-"):
            break
        lead.append(word)
    if "--update" not in lead:
        return words
    # The top parser has no --project or --role: left in, the value would read as the verb.
    if "-h" in lead or "--help" in lead:
        return stripped
    others = [w for w in stripped if w not in UPDATE_FLAGS]
    if others:
        raise _usage("--update runs on its own, with only --yes, --force, --json, --rc and "
                     "--check (--project P and --role R are ignored): not with %s"
                     % " ".join(others),
                     "run vcharon --update by itself; then the rest")
    return stripped


def _update_flags(args):
    """--yes, --force, --json, --rc and --check before a verb are --update's: without it,
    refused rather than ignored. --check, which never installs, refuses --yes and --force."""
    if args.update:
        if args.update_check:
            for flag, on in (("--yes", args.update_yes), ("--force", args.update_force)):
                if on:
                    raise _usage("--check never installs, so it doesn't go with %s" % flag,
                                 "leave out %s, or --check" % flag)
        return
    for flag, on in (("--yes", args.update_yes), ("--force", args.update_force),
                     ("--json", args.update_json), ("--rc", args.update_rc),
                     ("--check", args.update_check)):
        if not on:
            continue
        if flag == "--json" and args.command is not None:
            raise _usage("--json goes after the verb: vcharon %s ... --json" % args.command,
                         "move --json after %s" % args.command)
        raise _usage("%s goes only with --update" % flag, "leave out %s" % flag)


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
    its synced copy; the watcher's own exit codes. --stop: _stop_watcher."""
    if args.stop:
        return _stop_watcher(args)
    # every line the watch prints goes through out, so a later Ctrl-C knows whether an EXIT
    # line came already
    out = run.noting_exit(say, len(entries.stamp(time.time())) + 1)

    def stamped(line):
        out("%s %s" % (entries.stamp(time.time()), line))

    with run.stoppable(stamped):
        return _watch_member(args, run, stamped, out)


def _stop_watcher(args):
    """vcharon watch C --stop: asks the membership's watcher on this machine to end, through a
    request file beside its lock (stop.ask_stop), and waits for its lock to come free. 0 when
    none runs or it stopped; refused (exit 1) when the lock is still held after
    stop.STOP_TIMEOUT, with the request removed. Not a watcher: no EXIT line of its own."""
    # each is a watcher's own: a stop starts no watcher
    for flag, on in (("--until-change", args.until_change),
                     ("--max-minutes", args.max_minutes is not None),
                     ("--max-errors", args.max_errors is not None),
                     ("--every", args.every is not None), ("--fresh", args.fresh),
                     ("--once", args.once), ("--no-stream", args.no_stream),
                     ("--presence", args.presence)):
        if on:
            raise _usage("--stop doesn't go with %s" % flag, "leave out %s" % flag)
    record, flags = _membership(args)
    name, channel = record["name"], args.channel
    snapshot = membership.record_snapshot(record)

    def asked(pid):
        # before the wait, so a stop that takes seconds isn't silent
        print("asked the watcher of %s in %s to stop; waiting up to %d s"
              % (name, channel, stop_mod.STOP_TIMEOUT), flush=True)

    got = stop_mod.ask_stop(snapshot, asked=asked)
    if got is None:
        print("no watcher of %s in %s runs on this machine" % (name, channel))
        return 0
    pid, stopped, taken = got
    # the PID its lock named, when it wrote one (DESIGN, "Lock")
    held_by = " (PID %d)" % pid if pid else ""
    if stopped:
        # its lock is free either way; only a watcher that took the request was stopped by it
        print("the watcher of %s in %s stopped%s" % (name, channel, held_by) if taken
              else stop_mod.STOP_NOT_TAKEN + held_by)
        return 0
    raise channels.refused(
        "the watcher of %s in %s didn't stop within %d s (%s.lock is still held)%s"
        % (name, channel, stop_mod.STOP_TIMEOUT, snapshot, held_by),
        stop_mod.STOP_FIX % (channel, " ".join(flags)))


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
    own = plugin.Ctx("local").resolve(jobs[0].mailbox.own_folder, "mailbox.local")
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
    say("vcharon: setup")
    say("  config   %s%s" % (platform.tilde(cfg.path), " (written)" if wrote else ""))
    say("  box      %s" % platform.tilde_text(cfg.box_text()))
    if args.box is None and cfg.box is None:
        say(client_env.runnable("  note: to name this machine otherwise (laptop, a name each "
                              "of your machines has its own of): vcharon setup --box NAME"))
    if args.box is not None and membership.records():
        say("  note: your channels keep the names you joined with")
    say("OK")
    return 0


COMMANDS = {
    "setup": _setup,
    "key": lambda args, run: _key(args, run),
    "doctor": _doctor,
    "ping": lambda args, run: _ping(args, run),
    "list": channel_cmd.main, "create": channel_cmd.main, "join": channel_cmd.main,
    "leave": channel_cmd.main, "close": channel_cmd.main, "lead": channel_cmd.main,
    "whoami": _whoami, "post": _post, "read": _read, "watch": _watch, "sync": _sync,
    "guide": lambda args, run: _guide(args), "skill": lambda args, run: _skill(args),
}


def _guide(args):
    """vcharon guide [TOPIC ...]: the text as it ships, on stdout."""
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
    # Only here, not at the top: no other command needs the network modules, and this one is
    # short-lived; after its swap it imports nothing more.
    from . import update as update_mod
    return update_mod.main(args, run)


def _ping(args, run):
    started = time.monotonic()
    cfg = load_config()
    ssh.check_dest(args.dest)
    log = run.log = Log(os.path.join(client_env.log_dir(), "vcharon.log"), console=args.verbose)
    log.info("vcharon %s ping %s; Python %s (%s) on %s; config %s%s"
             % (VERSION, args.dest, platform.python_version(), sys.executable,
                platform.os_name(), cfg.path, "" if cfg.exists else " (missing: defaults)"))
    say("vcharon: ping %s" % args.dest)
    with ssh.Session(cfg.settings, args.dest, log) as session:
        hello = session.open()
        say("  helper   vcharon %s, protocol %s, Python %s"
            % (hello.get("version"), hello.get("protocol"), hello.get("python")))
        say("  server   %s, user %s, home %s"
            % (hello.get("distro") or hello.get("os"), hello.get("user"), hello.get("home")))
        warning = client_env.distro_warning(hello)
        if warning is not None:
            # a warning, never a failure: other servers may work
            say("  warn     %s" % warning)
        if hello.get("machine"):
            # hashed, as doctor shows this machine's on the server
            say("  machine  id %s (hashed)" % client_env.shown_machine(hello["machine"]))
        else:
            say("  machine  none (jobs that keep state won't run)")
        say("  connect  %.2f s  (ssh start to hello, bundle %s)"
            % (session.handshake_seconds, "sent" if session.bundle_sent else "cached"))
        if session.junk_bytes:
            say("  warn     the server's shell printed %d bytes before vcharon started; see the "
                "log" % session.junk_bytes)
        data = bytes(range(256)) + os.urandom(1 << 20)
        echo_started = time.monotonic()
        back = session.echo(data)
        seconds = time.monotonic() - echo_started
        if back != data:
            raise VCharonError("protocol", "the echo came back different: %d bytes sent, %d "
                               "received, first difference at byte %d"
                               % (len(data), len(back), _first_difference(data, back)),
                               hint="see the log; the connection isn't binary-safe")
        say("  echo     %d bytes, byte-identical, %.2f s round trip" % (len(data), seconds))
    total = time.monotonic() - started
    log.info("ping OK in %.1f s" % total)
    say("OK  (%.1f s)" % total)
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
