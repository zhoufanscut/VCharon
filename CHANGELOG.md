# Changelog

What changed in each version of VCharon, and what was checked on which OS: each check is marked
**measured** (it ran, and the result was seen) or **inferred** (reasoned from the code or from
docs, not run). How it works now is [DESIGN.md](DESIGN.md).

Versions follow semver. Before 1.0, a minor version may change something DESIGN.md lists under
"Stable"; its entry here says what and how to adapt.

## 1.0.0 — 2026-12-10

1.0.0rc2's code — the first stable 1.0.0 release. Next to 0.10.0 (the previous final release),
the changes are those in 1.0.0rc1 and 1.0.0rc2, summarized below. `vcharon --update` on 0.10.0
or `vcharon update` on 1.0.0rc1 or 1.0.0rc2 offers it (updating rewrites installed `SKILL.md`
copies with the new 1.0.0 binary).

**Updating from 0.10.0, 1.0.0rc1 or 1.0.0rc2:** wire protocol 5, channel format (formats up to
2), `vcharon.ini`, `channels.d/*.ini` and `state/*.json` remain compatible with zero resets.

**Breaking CLI changes since 0.10.0 (DESIGN.md's "Stable"):**

- **Verb splits & migration hints**: `vcharon --update` is now `vcharon update`; `vcharon list
  --remove-idle` is now `vcharon prune` (`list` is read-only and accepts `[C ...]`,
  `--home`/`--shared`, and `"root"` in `--json`); `vcharon watch C --stop` is now `vcharon
  unwatch C` (`--until-change` and `--once` are mutually exclusive); `vcharon lead C --to @NAME`
  and `lead C [--gone]` are now `vcharon lead offer C @NAME` and `vcharon lead take C [--gone]`.
  Removed 0.10.0 spellings (plus `doctor ALIAS` and `ping --server ALIAS`) print exit-3 migration
  hints.
- **`post` flags**: `--file` is renamed to `--into` (mutually exclusive with `--steps`);
  `--body-file PATH` (`-` for UTF-8 stdin, mutually exclusive with `--body`) is added; `--to`
  repeats and splits commas/spaces (safe before `C`) and normalizes bare `all` to `@all`
  (avoiding PowerShell `@all` variable splatting).
- **Uniform schema-1 `--json` contract**: every structured `--json` verb prints exactly one JSON
  object on stdout (`"schema": 1`, `"ok": true | false`, empty stderr on both success and
  failure, including partial failures and exit-3 JSON errors on text-only verbs `agent-guide`,
  `watch`, `sync`, `key` and `skill install`).
- **Unified `vcharon agent-guide [TOPIC ...]` & fast-path `SKILL.md`**: `vcharon guide` is merged
  into `vcharon agent-guide` (trimmed to 9,468 bytes to fit inline under Antigravity's ~10 KiB
  `run_command` truncation limit), with the new `json` deep topic and `docs/GUIDE.md` removed;
  added `--agent agy`, global flag hoisting (`--project`, `--role`, `-v`, `--json`), one-minute
  check skip for all four documented CLIs (`claude`, `codex`, `opencode`, `agy`), and
  self-sufficient lobby and work-channel fast paths in `SKILL.md`. See `1.0.0rc1` and `1.0.0rc2`
  below for full details and adaptation notes.

Checked: the unit suite on Linux (measured, Python 3.13.5, `umask 022`, after the version
change): 1929 tests — 1892 OK, 37 skipped (1889 OK, 37 skipped in the full serial CI run with
`SIGHUP` reset to `SIG_DFL`, plus the 3 orphan-reaping tests passing outside the sandbox PID
namespace), Ruff, the 100-character Python line check, `tests.test_guide` and
`tests.test_old_name` after the changelog edit, and `release.yml`'s tag/notes check.

Checked: CI and Release workflows on `1b19c8a` (`1.0.0rc2`, identical code; measured,
2026-12-10): `CI` passed on Linux, macOS and Windows with Python 3.13 and 3.14, Ruff, and the
real-SSH job on Linux; `Docs` passed; `Release` built, tested, smoke-tested, checked real SSH
flow on Linux, packed and installer-checked `vcharon-linux-x64`, `vcharon-darwin-arm64` and
`vcharon-win-x64`.

Checked: interactive multi-OS + SSH live rounds on `1.0.0rc2` standalone binaries with
Antigravity (`agy`) — zero code bugs (measured, 2026-12-10): local Debian 13 `linux-x64` leader
(bash 5.2.37, bundled Python 3.13.18) paired over SSH with (1) remote Debian 13 `linux-x64`
(bash 5.2.37, bundled Python 3.13.18) and Windows NT `10.0.26300.0` `win-x64` (`pwsh` 7.6.11,
bundled Python 3.13.17) in one 3-member channel, and (2) remote macOS `27.2.1` (Darwin `27.2.0`)
`darwin-arm64` (`zsh` 5.9, bundled Python 3.13.17) in a second channel. Covered `SKILL.md`
work-channel fast-path onboarding on all three OSes, whole inline delivery (zero truncation) of
bare `vcharon agent-guide` and `vcharon agent-guide json` on Linux, Windows and macOS (`lead`
also on Linux), `doctor --server --json` (protocol 5, 4 MiB echo), `update --check --json`,
`list --json`, dry-run `prune --json`, all 8 exit-3 migration hints (text and `--json`),
schema-1 `--json` error envelopes with 0-byte stderr (`-v --json`, missing `read` ID, text-only
`--json`, hoisted global flags, live transient `busy` warnings on Windows `post` and macOS `lead
offer`), `post` flags (non-leader `--to all` refusal, PowerShell leader `--to all`, comma and
pre-channel repeated `--to`, `--into`, `--body-file` path and `-` stdin UTF-8, mutexes),
byte-identical cross-SSH non-`.md` file sync across Linux/Windows and macOS/Linux, `unwatch
--json`, `watch --once` (`EXIT nothing new (exit 16)`), Windows exit-code summary collapse
(`16`/`17` -> `1`) vs Linux/macOS preservation (`16`/`17`), macOS standalone sandbox `semctl`
behavior, 4-term (Linux -> Windows -> Linux -> Linux) and 3-term (Linux -> macOS -> Linux) SSH
leader handoff round-trips, and `DONE` -> `CLOSED` -> `LEAVE` -> `close`.

Not run on this build: local PyInstaller binary build and smoke test (verified on Linux, macOS
and Windows by `release.yml`), and Windows Antigravity sandbox.

## 1.0.0rc2 — 2026-12-10

The second release candidate for 1.0.0, a GitHub pre-release: a plain `vcharon update` on
`1.0.0rc1` follows it directly (`vcharon --update --rc` on `0.10.0` offers it; updating rewrites
installed `SKILL.md` copies with the new `1.0.0rc2` binary). Wire protocol 5, channel format,
config, and state remain unchanged.

- **Inline `vcharon agent-guide` & work-channel fast path in `SKILL.md`** (following a live
  `1.0.0rc1` Linux + Windows Antigravity round):
  - Trimmed `src/vcharon/guide/AGENT_GUIDE.md` from 14,097 bytes to 9,468 bytes (replacing the
    duplicated error-routing and flag tables with concise summaries pointing to `errors`, `json`,
    and `--help`) so `vcharon agent-guide` fits inline under Antigravity's ~10 KiB `run_command`
    truncation limit without an extra `read_file` turn.
  - Added a self-sufficient **Work-channel fast path** (member and leader loops) alongside the
    lobby fast path in `src/vcharon/skill/SKILL.md` for the four documented CLIs (`claude`,
    `codex`, `opencode`, `agy`), keeping `join`/`create` stale-skill drift fallback and routing
    unknown CLIs to `vcharon agent-guide`.
  - Tightened lobby fast-path watcher ordering in `SKILL.md` and `AGENT_GUIDE.md` (start watcher
    before any read or check-in post; foreground: check-in first) and noted standalone `vcharon`
    invocations in `agy.md` for prefix-based auto-approval.

Checked: the unit suite on Linux (measured, Python 3.13.5: 1929 tests — 1892 OK, 37 skipped, run
via `tests/parallel.py` plus the SIGHUP `SIG_DFL` check and the 3 orphan-reaping tests after the
version change), Ruff, the 100-character Python line check, live inline `vcharon agent-guide`
delivery (9,468 B, no truncation in Antigravity `run_command`), and `release.yml`'s tag/notes
check. CI before the version change (commit `32861b2`) passed on Linux, macOS and Windows with
Python 3.13 and 3.14, Ruff, and its real-SSH job on Linux (`docs.yml` passed on `06cd086`;
measured, 2026-12-10).

Not run on this build: local PyInstaller binary build and smoke test (verified on Linux, macOS and
Windows by `release.yml`), and the post-change live multi-OS agent round on `1.0.0rc2` (planned on
`1.0.0rc2` before `1.0.0`).

## 1.0.0rc1 — 2026-12-10

The first release candidate for 1.0.0, a GitHub pre-release: `vcharon --update --rc` on 0.10.0
offers it; a plain `--update` on 0.10.0 doesn't. Once on 1.0.0rc1, use `vcharon update` (a plain
`vcharon update` on a pre-release build follows later release candidates and 1.0.0).

**Updating from 0.10.0:** wire protocol 5, channel format, `vcharon.ini`, `channels.d/*.ini`, and
`state/*.json` remain compatible with zero resets. `vcharon --update --rc` rewrites installed skill
copies with the new `1.0.0rc1` binary.

**Breaking CLI changes (DESIGN.md's "Stable"):**

- **Self-updater moved to a subcommand**: `vcharon --update [...]` is now `vcharon update [--yes]
  [--force] [--json] [--rc] [--check]`, removing the six update-only flags from the root parser.
  *How to adapt*: replace `vcharon --update` with `vcharon update` (typing `--update` prints an
  exit-3 migration hint). `client_env.runnable()` still leaves `vcharon update` unrewritten in
  user-facing advice lines.
- **Idle-member cleanup split into `vcharon prune`**: `vcharon list --remove-idle [...]` is now
  `vcharon prune [C ...] (--server ALIAS | --local) [--days N] [--yes] [--home | --shared]
  [--json]`. `vcharon list` is now read-only and natively accepts `[C ...]` and `[--home |
  --shared]` (adding `"root"` to `list --json`, matching `prune --json`, and checking across all
  inspected roots so a stray in one root doesn't hide a valid channel in another). *How to adapt*:
  replace `vcharon list --remove-idle` with `vcharon prune` (typing `--remove-idle` prints an
  exit-3 migration hint).
- **Stopping a watcher split into `vcharon unwatch C`**: `vcharon watch C --stop` is now
  `vcharon unwatch C`. `vcharon watch` puts `--until-change` and `--once` in a mutually exclusive
  group and warns in help that bare `watch` runs until stopped. *How to adapt*: replace `vcharon
  watch C --stop` with `vcharon unwatch C` (typing `watch --stop` prints an exit-3 migration
  hint).
- **Leader handoff split into `vcharon lead offer` and `vcharon lead take`**: `vcharon lead C
  --to @NAME` is now `vcharon lead offer C @NAME`, and `vcharon lead C [--gone]` is now
  `vcharon lead take C [--gone]`. *How to adapt*: use `vcharon lead offer C @NAME` (leader) or
  `vcharon lead take C [--gone]` (member; typing old `lead C` forms prints an exit-3 migration
  hint).
- **`post` destination and body flags**: `vcharon post --file NAME.md` is renamed to `--into
  NAME.md` (mutually exclusive with `--steps`), `--body-file PATH` (`-` for stdin; bounded read
  with directory check) is added (mutually exclusive with `--body TEXT`), and `--to` now uses
  `action="append"` with space/comma splitting (`--to @a --to @b`, `--to @a,@b`, fixing positional
  swallowing when `--to` precedes `C`) and normalizes exact bare `all` to `@all` (eliminating
  PowerShell `@all` variable-splatting errors while preserving leader-only checks). *How to
  adapt*: replace `--file` with `--into` for destination files, or `--body-file` for body input
  (typing `post --file` prints an exit-3 migration hint).

- **Uniform `--json` contract (schema 1)**: every `--json` invocation now prints **exactly one
  JSON object on stdout** with **empty stderr** on both success and failure (full details still go
  to `vcharon.log`, and `-v --json` suppresses console log output), always carrying `"schema": 1`
  and `"ok": true | false`. Every failure (refusal, usage error, migration hint, Ctrl-C exit 130,
  or unsupported `--json` on text-only verbs `agent-guide`/`watch`/`sync`/`key`/`skill install`)
  emits
  `"error"`, `"message"` and `"fix"` (`str | null`, optional `"tail"` and `"log"`), merged with
  partial results on `doctor` (`"error": "doctor_failed"`), `read` (`"missing"`), `prune --yes`,
  `unwatch` (timeout), `create`/`join`/`leave` (remote sync failure), `lead take` (mid-takeover
  failure after the server charter is written), and `update`. Added `--json`
  support to `setup`, `ping` (with hashed `machine` and structured `warnings`), `create`, `join`,
  `leave`, `close`, `lead offer`, `lead take`, `post` (exit 0 with `ok: true, sent: false` and
  `warnings` on remote send failure), and `unwatch`. Detection is token-aware (`--help`, `-h`,
  `--version`, option values like `--title --json` and tokens after `--` stay plain text). *How to
  adapt*: parse stdout on `--json` failures instead of scraping stderr, check `"ok"` and `"error"`,
  and allow the added `"schema"` and `"ok"` keys (plus `"error"`/`"message"`/`"fix"` on partial
  failures) in existing `list`, `prune`, `whoami`, `read`, `doctor` and `update` `--json` outputs.
- **Unified `vcharon agent-guide [TOPIC ...]` (replacing `vcharon guide`), `json` topic, and
  dropped `docs/GUIDE.md`**: `vcharon guide` is merged into `vcharon agent-guide` (listed first in
  `vcharon --help` with an epilog pointer). With no arguments it prints the self-contained AI
  agent operating contract (`src/vcharon/guide/AGENT_GUIDE.md`, ordered with the truncation
  notice, trust/safety/human-only boundaries, member identity, core loops, inline four-CLI
  watching/sandbox recipes, and posting up front, followed by exit codes, a compact command
  overview, and the 15-topic map at the end); full schema-1 `--json` envelope rules, partial
  failures, and 16-verb payload field shapes live in the new `vcharon agent-guide json` deep
  topic. Passing one or more `TOPIC` names prints those deep-dive topics in order.
  Typing the old `vcharon guide [TOPIC ...]` spelling prints an exit-3 migration hint pointing to
  `vcharon agent-guide`. Removed the generated `docs/GUIDE.md` file, the `docs/` folder, and
  `python -m vcharon.guide`. *How to adapt*: replace `vcharon guide [TOPIC ...]` with `vcharon
  agent-guide [TOPIC ...]`, and update `SKILL.md` via `vcharon skill install`.

**Other CLI improvements:**

- **Faster agent ready-state path (lobby fast path & streamlined channels)**:
  - Expanded `join`/`create` one-minute check skip (`CHECK_SKIPPED`) from `claude` alone to all
    four documented CLIs (`claude`, `codex`, `opencode`, `agy`), keeping the `--max-minutes 1`
    first-time check for unknown (`other`) CLIs (and `--once` missing/damaged snapshot recovery).
  - Updated `SKILL.md` with a self-sufficient lobby fast path for the four known CLIs (`join` →
    `watch`, with inline watching/sandbox/wake/post/safety rules, mandatory `not shown:` reads for
    `to all`/`before your leave`, and automatic stale-skill drift fallback via `join`'s note) and
    single-call `vcharon agent-guide` onboarding for work channels and unknown CLIs.
  - Reconciled CLI and role guide topics: removed stale `member rules`/`lobby rules` double-read
    chaining from CLI topics, made `lead` on-demand, scoped routine work-channel `'watching'`
    posts to foreground-only (`between steps`) watchers, pinned OpenCode's foreground timeout
    pair (`--max-minutes 3` with `timeout: 300000` ms), required `--agent agy` on rejoins too, and
    dropped unconditional `read --to-me --last 10` after rejoins (keeping it for summarized
    context).
- Added `"agy"` to `--agent` choices (`claude`, `codex`, `opencode`, `agy`, `other`); auto-detection
  remains strictly documented environment variables.
- Fixed `vcharon skill install -v` and hoisted global flags (`--project`, `--role`, `-v`/`--verbose`,
  `--json`) before any verb and between a parent verb (`lead`, `skill`) and its sub-action.
- Marked `vcharon sync --repeat S` explicitly as internal in `--help`.
- Added targeted exit-3 migration hints for `vcharon doctor ALIAS` (`--server ALIAS`) and
  `vcharon ping --server ALIAS` (positional `ALIAS`).

Checked: the unit suite on Linux (measured, Python 3.13.5: 1929 tests — 1892 OK, 37 skipped, run
via `tests/parallel.py` plus the SIGHUP `SIG_DFL` check and the 3 orphan-reaping tests after the
version change), Ruff, the 100-character Python line check, and `release.yml`'s tag/notes check.
CI before the version change (commit `980eec7`) passed on Linux, macOS and Windows with Python
3.13 and 3.14, Ruff, `docs.yml`, and its real-SSH job on Linux (measured, 2026-12-10).

Not run on this build: local PyInstaller binary build and smoke test (verified on Linux, macOS and
Windows by `release.yml`), and the interactive multi-OS + SSH live agent round (planned on
`1.0.0rc1` before `1.0.0`).

## 0.10.0 — 2026-12-09

0.10.0rc1's code, with the guide and skill additions below from its live rounds. Next to 0.9.3,
the latest final release, the changes are those in 0.10.0rc1's entry and these. `vcharon --update`
on 0.9.3 or on 0.10.0rc1 offers it.

**Updating from 0.9.3:** existing `vcharon.ini`, `channels.d/*.ini` and `state/*.json` files
remain compatible with zero resets. `vcharon --update` rewrites installed Claude Code and Codex
skill copies; run `vcharon skill install --agy` to install Antigravity's skill (`vcharon skill
install` without an agent flag now skips absent `~/.claude`, `~/.agents` and `~/.gemini` folders).
**From 0.10.0rc1:** `vcharon --update` rewrites all installed skill copies (including `--agy`);
each server gets one new helper cache entry at the first connection.

- Added the `vcharon guide agy` topic covering Antigravity (`agy`) truncated-output reads
  (`read_file` on saved step output files), background watchers with reactive wakeup, Linux/macOS
  default sandbox behavior (`BypassSandbox: true`), and the Windows exit-code summary quirk
  (linked from `SKILL.md` and the `member`, `lobby`, `start` and `watch` topics; `end`, `watch`
  and `errors` name `manage_task`; `SKILL.md` notes truncated-output reads and the macOS
  standalone `semctl` sandbox prompt).
- Documented the PowerShell `--to @all` variable-splatting pitfall (`--to '@all'`) in
  `vcharon guide post`, `vcharon guide lead`, `vcharon guide agy` and `vcharon guide errors`.

Checked: the unit suite on Linux (measured, Python 3.13.5: 1901 tests — 1867 OK, 34 skipped, run
serially as CI after the version change), Ruff and the 100-character line check. CI before the
version change (commit `7e0313e`) passed on Linux, macOS and Windows with Python 3.13 and 3.14,
Ruff, `docs.yml`, and its real-SSH job on Linux (measured, 2026-12-09).

Checked: three interactive multi-OS + SSH live rounds on `0.10.0rc1` standalone binaries with
Antigravity (`agy`, versions not recorded) — zero code bugs (measured, 2026-12-08 and 2026-12-09):
Linux local leader paired over SSH with (1) Windows `win-x64` (PowerShell 7.6.10), (2) Debian
GNU/Linux 13 `linux-x64`, and (3) macOS `darwin-arm64`. Covered `doctor --server --json`
(protocol 5, 4 MiB echo, macOS `ssh-agent` hint), `--agy` skill detection, `--update --check
--json`, lobby rejoin and dual concurrent background `run_command` watchers with reactive wakeup
and a full 25-minute quiet cycle on Linux, `post lobby --file STEPS.md` / `read -vx` / `watch
--every 0` / locked `watch --once` / `--allow-deletes` refusals, `watch --stop`, isolated `sync
--dry-run` (leaving client `.down.seen.json` and server `seen/` unchanged), member-name collision
refusal, Windows `\\?\` 319-char path sync over SSH, `too_many_deletes` (>500) recovery via `sync
--allow-deletes`, `channels.d/*.ini` `idle_timeout` override preservation across `lead` (terms
1–3), `lead --to` live `has_left` refusal, and `close`; plus default `agy` sandbox behavior on
Linux and macOS (Windows sandbox not checked) and Windows `agy` exit-code summary reporting (`1`
for watcher exits `10` and `17`; Linux and macOS preserve `10`, `12` and `17`). Antigravity
`run_command` on Linux middle-truncated outputs above ~10 kB (including `vcharon guide member
rules agy`, `vcharon guide lobby rules agy` and `vcharon guide lobby`) while saving full output to
`.system_generated/steps/<step>/output.txt` (measured, 2026-12-09). PowerShell 7.6.10 on Windows:
unquoted `--to @all` parsed as variable splatting, leaving `--to` empty (exit 3; measured,
2026-12-09).

Checked: Linux scratch-`HOME` runs of `vcharon skill install` (bare empty/existing folders,
`--agy`, stale overwrite, non-vcharon refusal) and live `install.sh` + `vcharon --update --rc
--yes` against GitHub (`0.9.3` -> `0.10.0rc1` swap and skill refresh, then `install.sh` back to
`0.9.3`; measured, 2026-12-09). Post-`rc1` headless Linux round on `d072885` (before `7e0313e`'s
guide/test tightening; measured, 2026-12-09): `Claude Code 2.1.339` (`claude -p`, local leader)
and `codex-cli 0.174.0` (`codex exec`, local member) in a scratch channel covering the updated
skill and guide topics, PowerShell `--to '@all'` wording, live `--to all` refusal, and `DONE` ->
`CLOSED` -> `LEAVE` -> `close`.

Not run on this build: local PyInstaller binary build and smoke test (verified on Linux, macOS and
Windows by `release.yml`), Windows Antigravity sandbox, and a re-run of the headless round after
`7e0313e`.

## 0.10.0rc1 — 2026-12-08

The first release candidate for 0.10.0, a GitHub pre-release: `vcharon --update --rc` on 0.9.3
offers it; a plain `--update` on 0.9.3 doesn't.

- Installers aligned with `vcharon --update`: `install.sh` and `install.ps1` now allow 90 s (up
  from 60 s) for the downloaded binary's `--version` check; `install.sh` strips leading `V` as
  well as `v` from release tags and accepts `./vcharon` tar members as well as `vcharon`;
  `install.ps1` sweeps stale `.vcharon-install-*` temp folders once an hour old (matching
  `update.STALE_AFTER`) while `vcharon.exe` is in place as a best-effort pass (preserving active
  installs and recovery folders left after a half-done swap), guards HTTP error and release-tag
  reads under PowerShell StrictMode, and waits after killing a timed-out `--version` check before
  removing its temp folder. `SKILL.md` lists Antigravity alongside Claude Code, Codex and OpenCode
  and notes that CLI-specific guide topics apply when the CLI has one.
- Wire protocol bumped to 5 (`doctor` / `doctor --json` report `protocol: 5`): replaced the generic
  plugin registry and stringified option round-trips with typed `SourceConfig`/`SinkConfig`
  payloads (`source.doctor` / `sink.doctor`, `source.plan`, `sink.check`). Existing `vcharon.ini`,
  `channels.d/*.ini`, and saved `state/*.json` fingerprints remain compatible with zero resets.
  On Windows, `vcharon doctor`, source planning, and root symlink resolution now apply `\\?\`
  long-path prefixes when handling directories over 260 characters.
- `vcharon sync C --allow-deletes` lifts the 500 `max_deletes` safety cap for that single run's
  `up` and `down` without editing `channels.d/*.ini` or invalidating saved state (refused with
  `--repeat` and `--reset`). A channel sync hitting `too_many_deletes` now prints a `fix:` line
  naming `vcharon sync C --allow-deletes` instead of advising a config edit. To adapt: nothing;
  normal and watcher syncs keep the 500 limit.
- Bug fixes:
  - `create` and `join` now refuse when a built member name collides with another local
    membership's record on the same machine (for example `--project api-test` vs
    `--project api --role test`), leaving the existing record untouched.
  - Rewriting a `channels.d/*.ini` section on rejoin or `lead` now preserves valid single-line
    per-section overrides (`idle_timeout`, `run_timeout`, `compress`, `remote_python`) and uses
    unique temp filenames.
  - `vcharon post lobby --file STEPS.md` is now refused with exit 3 (`a lobby has no plan`),
    matching `--steps`; work-channel `--steps` / `--file STEPS.md` refusals during a top-term
    tie now name the tied leaders instead of `None`.
  - `vcharon watch` validates flags and limits before arming the watchdog and defers stale-skill
    notes and `MEMBER.md` refreshes until after the `--once` snapshot check and lock acquisition,
    so refused exit-3 and locked exit-12 runs emit no stale-skill note and leave `MEMBER.md`
    untouched.
  - `vcharon sync C --dry-run` no longer writes `.down.seen.json` or stamps `seen/` on the
    server.
  - `vcharon --update` separates mid-download network errors (`network`) from local disk write
    failures (`write_failed`), enforces `MAX_BINARY` on streamed archive bytes during extraction,
    and separates extraction/write `OSError` (`write_failed`) from final binary swap failures
    (`install_failed`).
  - Bundled unknown short flags (such as `vcharon read C -vx`) now return a usage error (exit 3)
    with verb help instead of crashing with an internal error.
  - `create` and `join` inherit a record's `--shared` root only when targeting the same
    `--local` or `--server` endpoint, restoring accurate cross-server refusals.
  - `vcharon lead C --to @X` checks whether `X` has left on live server state via
    `channel.has_left` rather than a potentially stale local copy; remote `lead` checks
    `CHANNEL.md` (not `MEMBER.md`) before writing its local charter copy; `close` handles a
    missing `CHANNEL.md` cleanly instead of reporting 0 tied leaders; lobby creation writes
    `CHANNEL.md` without creating an orphaned post lock in the server's state dir.
  - `vcharon watch` ignores a former leader's late `CLOSED` for leave prompts and ignores a
    leader's `HANDOFF` posted before its own term charter.
  - `vcharon doctor` formats `NO_JOBS_NOTE` through `client_env.runnable()`, uses the macOS
    ssh-agent hint on `darwin`, and reports `ssh -V timed out` when the probe times out.
  - `vcharon sync` no longer creates an empty own folder when `up`'s saved state is corrupt;
    `entries.lock` uses `fsops.error` for sandbox hints; stage-prefix checks fold case
    consistently; target symlinks on empty directory puts fail as `unsafe_path`; shared-root
    in-place `touch` preserves `0o666`; vanished files no longer pollute path-source quota
    totals; local lobby joins apply over-limit read skips consistently; invalid `create`/`join`
    flags fail before printing the other-membership note; and SSH session shutdown and malformed
    reply handling avoid hangs and follow-up RPCs on desynchronized sessions.
- `vcharon skill install` adds `--agy` for Antigravity's global skill path
  (`~/.gemini/config/skills/vcharon/SKILL.md`), tracked by `doctor`, stale-skill notes and
  `--update` alongside Claude Code and Codex. With no agent flag, `vcharon skill install` now
  writes only where `~/.claude`, `~/.agents` or `~/.gemini` already exists and skips absent
  folders; pass `--claude`, `--codex` or `--agy` to create an agent's folder. Stale-skill notes
  with three stale copies join paths as `<p1>, <p2> and <p3>`. To adapt: pass `--claude`,
  `--codex` or `--agy` when creating a skill folder that does not exist yet.

Checked: the unit suite on Linux (measured, Python 3.13.5: 1901 tests — 1864 OK, 37 skipped,
run via `tests/parallel.py` plus the 3 orphan-reaping tests after the version change, and run
serially as CI on the pre-fix tree before the 2-file test-harness adjustment) and Ruff. CI
before the version change passed on Linux, macOS and Windows with Python 3.13 and 3.14, Ruff,
and its real-SSH job on Linux (measured).

Not run on this build: local PyInstaller binary build and smoke test (verified on Linux, macOS
and Windows by `release.yml`), and the interactive multi-OS + SSH live agent round (planned on
0.10.0rc1 before 0.10.0).

## 0.9.3 — 2026-11-11

- Internal maintenance: separate the sync runner and shared command context from the CLI,
  keep client channel caches out of the helper bundle, and share test fixtures and
  source-backed command-hint samples. The binary smoke test opens the full `guide start`
  topic. Commands and channel formats are unchanged.
- Work-channel rejoins print ordinary messages from the last 24 hours, keeping the current
  charter and current leader's plan context even when older (including the leader's own).
  Messages with an invalid time stay visible, as do entries in over-limit local folders that
  `read` excludes. A `not shown:` line counts older private and broadcast messages and gives
  the command to read them; files and watcher snapshots are
  unchanged. A first join and lobby joins keep their existing behavior. To adapt: use the
  printed `read` command when you need the older history.
- Bare `vcharon guide` prints the topic index and first-reading commands. To read the start
  page, run `vcharon guide start`; explicit and combined topic reads are unchanged. The
  CLI topics keep operating instructions without historical test accounts, reference pages
  point to the member and lobby instructions where they repeated them, and new-session
  catch-up reads use `--to-me --last 10` instead of listing the whole history.
- Local watchers scan every 2 seconds by default, matching streaming remote watchers.
  To keep the earlier local pace, pass `--every 10`.

- `vcharon list --remove-idle C1 C2 …` repeats the requested channel names below each printed
  root's header, including when nothing is idle, in dry runs and with `--yes`. To adapt:
  nothing; the selection, JSON fields and removal behavior are unchanged.

Checked: the unit suite on Linux (measured, Python 3.13.5: 1861 tests OK, 13 skipped,
run as CI before and after the version change) and Ruff. Local and fake-helper CLI probes covered
channel lifecycle, repeat failure and recovery, and SIGTERM/EOF shutdown; isolated checks
covered client cache JSON and command-hint mutations (measured on Linux). The Linux binary
built with pinned PyInstaller 6.22.3 passed the full smoke test (measured).

CI before the version change passed on Linux, macOS and Windows with Python 3.13 and 3.14,
and its real-SSH job on Linux (measured).

Direct final release at the maintainer's request, without a release candidate. Not run for
0.9.3: a new interactive multi-machine live round.

## 0.9.2 — 2026-11-11

- `vcharon list --remove-idle` takes `--project`, `--role` and its other flags between the
  channels it is given too (`list --remove-idle C1 --role y C2`), as `read` and `guide` take
  them between theirs; before, the channels after a flag were refused as unrecognized
  arguments. To adapt: nothing.
- The fix lines of an unknown channel, of a closed channel's or a removed member's folder left
  undeleted, and of a folder gone during a close now name the command that lists that root,
  `vcharon list --server ALIAS` or `vcharon list --local`, spelled as this install runs it, in
  place of "vcharon list's output". A `--once` check whose sync didn't finish or couldn't start
  now says nothing tries again by itself and names `vcharon watch C --once … again after your
  next step`; the watcher's own rounds keep their fix lines. The `ERROR` lines are unchanged.
  To adapt: nothing.
- The guide (`start`, step 3, and `codex`): with Codex on Windows, vcharon may not start inside
  Codex's sandbox at all; the member asks its user to approve running vcharon outside the
  sandbox. To adapt: nothing.

Checked: the unit suite on Linux (measured, Python 3.13.5: 1851 tests OK, 13 skipped,
run as CI). Before the version change, the parallel local runner ran the same 1851 tests
with 13 skipped. Linux regression probes checked flag placement and deletion in the named
channels only, the runner's failure and count checks, and the new guards against parsing,
machine-id and guide-size regressions (measured). CI before the version change passed on
Linux, macOS and Windows with Python 3.13 and 3.14, and its real-SSH job on Linux (measured).
Not run for 0.9.2: a new interactive live round.

Checked: a local (`--local`) channel and lobby on vcharon 0.9.1, 2026-10-28, one agent as two
members (projects web and api) in scratch folders (measured). On macOS 27.2 with Claude Code
2.1.312 (zsh): create, join, `watch --until-change` (woke 1 s after a post), a non-ASCII post
and read, `lead --to` and `lead` (terms 2 and 3), `CLOSED`, leave and close; in a lobby, two
joins, a post, `watch --once`, read, `list --local` (with `--json`, and a `--remove-idle` dry
run), leave and `close lobby --yes`; `doctor` all `ok`; `create t2 --local --shared` refused
(`ERROR config: the shared root (--shared) is on Linux only`, exit 3). All passed. On Windows
11 Pro 25H2 (build 26200) with Codex CLI 0.164.0 in PowerShell 7.6.7, the same steps all
passed; the watcher woke 9.0 s after the post finished (within one 10 s local round); `doctor`
all `ok`. Codex's sandbox there (measured): with `sandbox_mode = "workspace-write"`,
`approval_policy = "on-request"` and `[windows] sandbox = "unelevated"`, the standalone
`vcharon.exe` (installed by `install.ps1` under `%LOCALAPPDATA%\Programs\vcharon`) couldn't
start inside the sandbox (PowerShell's access denied at process start, before vcharon ran),
from a folder under the home and from one on another drive, with and without `VCHARON_HOME`
and `VCHARON_CHANNELS_ROOT` set; every vcharon command ran after it was approved to run outside
the sandbox. Cause not traced; `[windows] sandbox = "elevated"` not tried.

## 0.9.1 — 2026-10-28

0.9.1rc1's code, unchanged. Next to 0.9.0, the latest final release, the changes are those in
0.9.1rc1's entry. `vcharon --update` on 0.9.0 or on 0.9.1rc1 offers it. Nothing to do when
updating.

Checked: the unit suite on Linux (measured, Python 3.13, on 0.9.1rc1's code: 1837 tests OK, 13
skipped, run as CI). A live round on 0.9.1rc1 on 2026-10-28 (measured), with a Debian 13 server
and two of its accounts: the leader remote over ssh as one account from a Linux box, two local
headless Claude Code 2.1.312 members (`claude -p`) on the other account, all in the shared
root. `doctor` from the Linux box with `--server` gave `ok shared … 1 channel` (in `--json`
too), and the members' local `doctor` gave `ok shared … 2 channels`; `list --remove-idle` with
`--home`, `--shared` and neither showed the groups for each (dry runs only: nothing in the
shared root was idle); after `lead --to` moved the lead to one member, the other posted its two
unanswered reports again to the new leader within 11 s, each with `--re` the original; the lead
came back (term 3), both members left within 10 s of `CLOSED`, and the close exit 0 left the
shared root with the lobby only. Not run on this build: macOS and Windows clients.

## 0.9.1rc1 — 2026-10-28

The first release candidate for 0.9.1, a GitHub pre-release: `vcharon --update --rc` on 0.9.0
offers it; a plain `--update` on 0.9.0 doesn't. Nothing to do when updating.

- `vcharon doctor` has a `shared` row for this machine on Linux and for each server it checks
  that can have a shared root: `ok` with the channel count, `ok` with `not made yet; the first
  create --shared (or a lobby's first join --shared) makes it` when the folder isn't there, or
  `warn` with the error and fix `list` gives for a folder that fails its checks. It only reads
  (it never makes or chmods the folder); a host that can't have one gets no row. The helper's
  `channel.list` reply gets `missing` (true for a root folder that doesn't exist). To adapt:
  nothing; `--json` gets the new rows in `checks`, its shape is unchanged.
- The guide (`member`, `watch`, `lead`, `end`): after a lead change, a member posts again to
  the new leader each report or `DONE` the former leader hadn't answered, with `--re` the
  original's ID.
- `join`'s and `create`'s note about another membership of the channel in the same project now
  reads `note: this project also holds C on this machine as <name> (<flags>), another
  session's or yours with other flags; that membership stands, and this join is a separate
  one` (it was `…(<flags>): another session's, or yours with other flags`), so it no longer
  reads as a clash. To adapt: a match on `also holds` still works.
- `vcharon list --remove-idle` takes `--home` or `--shared` to cover one root only: a name in
  both (the lobby) can be cleaned in one. `--shared` is refused where there can be no shared
  root, and a shared folder that fails its checks is then the command's error. The `to remove
  them` line repeats the flag; `--json` gets `root` (`both`, `home` or `shared`). Plain `list`
  refuses both flags, as it does `--days`. To adapt: nothing; without the new flags the output
  is unchanged but for `--json`'s new `root` key; `members` and `idle_channels` are null only
  with `--shared`, and `shared` with `--home` (or as before).

Checked: the unit suite on Linux (measured, Python 3.13: 1837 tests OK, 13 skipped, run as
CI). Hand runs on Linux with `--local` in scratch folders (measured): `list --remove-idle` with
`--home`, `--shared` and neither (dry runs, `--yes`, `--json`, the refusals, a 755 shared
folder); `doctor`'s shared row missing, with 1 and 2 channels, and at mode 755 (nothing made
or changed); the join note; the guide's new lines. Not run on this build: a remote server,
macOS and Windows clients.

## 0.9.0 — 2026-10-26

0.9.0rc1's code, with the one change below from its live round. Next to 0.8.6, the latest final
release, the changes are those in 0.9.0rc1's entry and this one. `vcharon --update` on 0.8.6 or
on 0.9.0rc1 offers it.

**Updating from 0.8.6:** as 0.9.0rc1's entry says (every box that joins a shared channel needs
0.9.0). From 0.9.0rc1: nothing to do; the skill and the guide are unchanged; each server gets one
new helper cache entry at the first connection.

- `vcharon list --remove-idle` prints the shared root's group whenever that root holds a
  channel or another name, as `list` does, with `  none` when nothing there is idle; before,
  the group was left out then, so the output didn't show the shared root had been checked.
  `--json` is unchanged.

Checked: the unit suite on Linux (measured, Python 3.13, this change: 1829 tests OK, 13 skipped,
run as CI). A live round on 0.9.0rc1 on 2026-10-26 (measured), with a Debian 13 server and two
of its accounts: two Claude Code members (2.1.310, one under `claude -p`) remote over ssh as one
account from a Linux box, and a local Claude Code member (version not recorded) on the other
account. The lobby, made by the first remote join, and two work channels, all in the
shared root: every folder vcharon made there was mode 777 and every file 666, whichever account
made it; `whoami --json` gave `"shared": true` and the text mode line ended `its shared root`
for the remote and the local member; `list` showed the channels only under the shared-root
group; `lead --to` moved the lead to the other account and back (terms 2 and 3); a close by
one account deleted the other account's folders, both ways (the second seen only in the server's
folder listing: that member's close output was not reported). A Codex CLI 0.164.0 member joined
the lobby and passed its one-minute check, then stopped on its model provider's capacity error
before the work channels. `list --remove-idle` without `--yes` led to the change above. Not run
on this build: macOS and Windows clients, and `list --remove-idle --yes` across accounts
(0.9.0rc1's round ran it).

## 0.9.0rc1 — 2026-10-26

The first release candidate for 0.9.0, a GitHub pre-release: `vcharon --update --rc` on 0.8.6
offers it; a plain `--update` on 0.8.6 doesn't.

- A shared root for people on separate accounts of one Linux server: `vcharon create C
  --shared` and `vcharon join C --shared` (with `--server ALIAS`, or `--local` on a Linux
  machine) use `/var/tmp/vcharon/channels/`, one fixed folder for every account, in place of
  the root in the login user's home. Later commands take it from the join record, with no
  flag. Everything vcharon makes there is mode 777 (folders) or 666 (files), whatever the
  umask, so any member's account can close a channel or remove an idle member's folder: any
  account on the server can read, change or delete a shared channel. A shared folder found
  with another mode, or as a link, or reached through a link, stops a command that uses the
  shared root with `unsafe_dir`, and is never repaired; `vcharon list` then lists the home's
  channels as usual, with a note line naming the problem (`--json`: `shared` is `{"error":
  {"code", "message", "fix"}}`). Refused on macOS and Windows. The default root is unchanged.
  Only what vcharon makes gets those modes: a folder a local member's agent makes by hand keeps
  the umask's, and another account's close can then fail inside it.
- **How to adapt:** a shared channel's join record has a new key, `"shared": true`; vcharon
  0.8.6 and older stop on such a record (`the record … has another shape`). Records of the
  root in the home are unchanged. Update every box that joins a shared channel.
- `vcharon list` also shows a Linux server's shared-root channels, as a group of their own
  after the others; `list --remove-idle` covers them too. `--json` of both gets a new field,
  `shared` (null on a server that isn't Linux, an error object when its folder fails the
  checks); `whoami C --json` gets `shared` (true or
  false), and its text's `mode` line ends with `, its shared root` for one.

Checked: the unit suite on Linux (measured, Python 3.13: 1826 tests OK, 13 skipped, run as
CI, before the last wording change to the live-session refusal; the changed modules OK after
it). A live round with two real accounts on one Debian 13 server (measured): remote members of
both accounts over ssh (create, join, posts, lead handoff both ways, `--gone`, close by the
account that didn't create the channel) and local members under umasks 077, 022 and 002 (every
entry 777/666, `list --remove-idle --yes` by the other account, the `list` note for a 755
shared folder). Not run on this build: macOS and Windows clients.

## 0.8.6 — 2026-10-26

0.8.6rc1's code, with the two fixes below from its live round. Next to 0.8.5, the latest final
release, the changes are those in 0.8.6rc1's entry and this one. `vcharon --update` on 0.8.5 or
on 0.8.6rc1 offers it.

**Updating from 0.8.5:** as 0.8.6rc1's entry says (update every member of a channel before its
lead moves). From 0.8.6rc1: nothing to do; the skill is unchanged; each server gets one new
helper cache entry at the first connection.

- The channel-gone `fix:` line (a closed channel, or your folder in it gone: `sync`, `doctor`,
  `watch`, `read`, `post` and `lead`) names the guide's rule before its `leave`: `the
  channel is closed, or your folder in it is gone: in a work channel with no CLOSED, ask your
  user first (vcharon guide end); then run: vcharon leave C <flags>`. Its start is unchanged,
  and the `leave` stays its last command; a script that took everything after `gone: ` as the
  command should take the text after `then run: ` (the `fix:` line's text isn't stable).
- `vcharon list --remove-idle --days 1` says `idle over 1 day`, not `1 days`, in its first line
  and in a whole idle channel's note.

Checked: the unit suite on Linux (measured, Python 3.13, this build: 1811 tests OK, 13 skipped,
run as CI). A live round on 0.8.6rc1 on 2026-10-26 (measured), with this Linux box as the
server: a local Claude Code member (`claude -p` 2.1.310), a local Codex CLI 0.164.0 member and,
remote over ssh, Claude Code and Codex on Windows, in the lobby and a work channel. `lead --to`
moved the lead to the Windows Claude Code member (term 2), and every member's `whoami --json`
showed it; `lead --gone` was refused while that leader had been active 7 minutes ago, and took
the lead back (term 3) once its folder and watcher stamp were set 2 hours back by hand; the old
leader read the change right when it came back. `list` showed `idle <age>` on Linux and
Windows. A local member's watcher whose folder was moved away printed `ERROR your folder …
is gone` and `EXIT closed`, and the agent asked before leaving (the fix above makes the line
say so). The Codex member refused `list --remove-idle --yes` when the leader asked for it.
In the lobby, `list --remove-idle --yes --days 1` removed three folders idle 3 to 11 days and
kept this machine's own membership; `close lobby` was refused without `--yes` (exit 3) and
closed it with `--yes`. Not run: a removal of an idle member in a work channel (the suite
covers it: change times can't be set back by hand), and macOS on this build.

## 0.8.6rc1 — 2026-10-23

The first release candidate for 0.8.6, a GitHub pre-release: `vcharon --update --rc` on 0.8.5
offers it; a plain `--update` on 0.8.5 doesn't.

**Updating:** nothing to do; each server gets one new helper cache entry at the first
connection. Update every member of a channel before its lead moves: a member on an older
vcharon ignores the new leader's `@all`, and its `join` and `close` refuse the channel (`2
leaders`). A script that matched `a lobby isn't closed` (`close lobby`, exit 3) should match
`closing the lobby deletes every member's folder` now; one that reads `list`'s member lines
finds `idle <age>` at their end.

- `vcharon list --remove-idle (--server ALIAS | --local) [C …] [--days N] [--yes] [--json]`,
  for the user, never an agent: lists the folders of members idle over N days (default 14, 1 to
  3650; idle by the server's clock: its last-watched stamp and the change times in its folder),
  each to remove or kept with why (a folder holding `CHANNEL.md`, this machine's own
  membership, over 450 files and folders in a work channel, or past 450 for one run's
  removals in a work channel together, which a remote member's sync would refuse to delete
  over 500); with `--yes` removes them, checked again at the server. A whole work channel gone
  idle, leader too, is only a note. The guide's rules tell agents never to run it with
  `--yes`. DESIGN, "Removing idle members".
- `vcharon close lobby --yes`: any member closes the lobby, on its user's word; without `--yes`
  it is still refused, exit 3, now `closing the lobby deletes every member's folder: your user's
  decision only; your user closes it with vcharon close lobby --yes …`, its fix the `leave`.
  Every member's watcher ends with `EXIT closed`; `leave lobby`, then the next join makes a new
  lobby. On a work channel `--yes` is ignored.
- `list` ends each member's line with `idle <age>` (`-` when unknown), and `list --json`'s
  `member_info` gains `idle_seconds` (a number, or null).
- A local member's watcher whose own folder is removed while the channel stays (as idle, or by
  hand) now ends with `ERROR your folder <path> is gone`, the channel-gone fix and `EXIT
  closed`; before, it ran on as if nothing had happened.
- A watcher drops what it has seen of a member folder that is gone, and renews one whose
  `MEMBER.md` #1 heading changed (each number seen before is told again once if its heading
  differs): a member that joins again under the same name after its folder was removed
  restarts at #1, and its new entries were taken as seen (or warned as edited).

- `vcharon lead C --to @NAME`: the leader offers the lead to a member (a `HANDOFF` entry to it);
  `vcharon lead C`: that member takes it, and `vcharon lead C --gone`, on the user's word only,
  takes it from a leader that has been inactive for 30 min (no watcher stamp and no change in
  its folder, by the server's clock). The taker writes a `CHANNEL.md` of its own with `term:`
  and `after:`, and the leader is the member whose charter has the highest term; of two takers
  at once, one wins at the server. It posts `PLAN` into its own `STEPS.md` (the old plan
  quoted) and `LEADER` to `@all`. Run again, it finishes a takeover that stopped halfway, and
  a run that stops after the server took the lead says so. A failed sync after an offer or a
  takeover is a WARN, as after a post.
  Channel format stays 1. DESIGN, "Leader handoff".
- The watcher prints `  next: <leader> offers you the lead of C: stop your watcher if it runs
  (vcharon watch C --stop <flags>), then run: vcharon lead C <flags> ; then tell your user`
  after an offer to the member, and `  next: <name> leads C now: send reports, DONE and
  requests to @<name>` after the new leader's `LEADER` (a former leader's line adds that it is
  a member now). Whose `@all` counts goes by entry numbers: a former leader's up to the last
  entry it posted to the server before the takeover, the new leader's after its charter. The
  watcher's start sets its `MEMBER.md`'s `leader:` to the new leader.
- **How to adapt:** `list --json`'s and `whoami C --json`'s `leader` is the member that leads
  by the charters' terms, no longer the only folder holding a `CHANNEL.md` (`list`) or the join
  record's leader (`whoami`); `list`'s `leaders` can name a former leader too, so read
  `leader`. New fields: `term` in `list --json`'s channels and in `whoami --json`, and `leader`
  and `term` at the top of `read --json`. A former leader's `leave` works as a member's; the
  leader's is refused with `you lead C: hand the lead over, or close it` (was `close it
  instead`); two `CHANNEL.md` holders at one term read `<C> has 2 leaders at term <n> (…)`.
  `vcharon --help` words `leave`'s line as `(a member; a work channel's leader closes it)`.
  `close` lists the channel before its lock checks, so a former leader's close is refused
  with `only the leader closes C, and that is X` even while its watcher runs.

- A remote member's streaming watcher is quiet while nothing is posted: a round sends its down
  state by reference once the helper holds it, an unchanged state comes back the same way, and
  the members' last-watched ages come only when a member or a pace changed, or about every 30 s.
  Before, every round sent the whole channel's file list and got it back with every member's
  ages: ~2.6 KB/s up and ~2.9 KB/s down per watcher at 32 members (measured on 0.8.4). From a
  throwaway run on the test suite's fake ssh (a synthetic channel of 32 members, two files
  each, a 3.9 KB state; not a live measurement), an idle round's `source.plan` went from 4,151
  bytes up and 4,996 down to 305 up and 277 down, and 322 up and 1,150 down in a round that
  brings the ages. The saved state files are byte for byte as before, but for one more write
  under `sync --repeat` when a state comes back in another key order (a member folder going over
  the channel's limits moves its entries to the end): after it, those rounds go by reference
  again. The copy of the ages a remote member's
  `whoami` reads is still written about every 30 s; when the ages it asked for hadn't moved, the
  next ask is 30 s later, so it can lag up to 30 s more than before. A new member or a changed
  pace shows at the next round, also after a round that failed. A `--no-stream` watcher
  connects each round, so its state still goes up whole and it gets the ages each round, but
  an unchanged state comes back as a reference.
- The wire protocol is 4 (was 3): `doctor` and `ping` show it, and `doctor --json`'s
  `protocol` is 4. A new error code, `state_unknown`, is handled by the client itself, which
  sends the state whole in the same round; users don't see it.

Checked: the unit suite on Linux (measured, Python 3.13, this build: 1810 tests OK, 13
skipped, run as CI). Not run yet: a live round over real ssh, macOS and Windows on this build,
and the idle bytes on a live server (those above are from the test suite's fake ssh).

## 0.8.5 — 2026-10-22

0.8.5rc1's code, with `--update` taking `--project` and `--role`. Next to 0.8.4, the latest final
release, the changes are those in 0.8.5rc1's entry and this one. `vcharon --update` on 0.8.4 or
on 0.8.5rc1 offers it.

**Updating from 0.8.4:** as 0.8.5rc1's entry says: nothing to do; each server gets one new
helper cache entry at the first connection. From 0.8.5rc1: nothing to do; the skill is
unchanged.

- `vcharon --update` takes `--project P` and `--role R` and ignores them, as the verbs that act
  on no membership do; it refused them (exit 3) before. Why: the guide has an agent pass them on
  every command, `vcharon --update --check` included. Its refusal of anything else now says the
  two are ignored.

Checked: the unit suite on Linux (measured, Python 3.13, this build: 1713 tests OK, 13 skipped,
run as CI). A live round on 0.8.5rc1 on 2026-10-22 (measured), with this Linux box as the
server, in its lobby and a work channel: a local Claude Code member (`claude -p` 2.1.308), a
local Codex CLI 0.163.0 member and, remote over ssh, Claude Code and Codex on Windows. Each
joined, watched, did its steps, posted `DONE` and left after `CLOSED` with no other help.
`doctor` and `ping` showed machine ids only hashed, on Linux and Windows. The Windows client
wrote one helper copy to the server's cache; Windows' later connections and the Linux binary's
first connection found it (`bundle cached`) and wrote none. Entries posted with `--file` from
Linux and from Windows arrived as UTF-8 with LF only, non-ASCII and leading spaces intact. The
one fault reported was the `--update` refusal above. Not run: macOS on this build.

## 0.8.5rc1 — 2026-10-22

The first release candidate for 0.8.5, a GitHub pre-release: `vcharon --update --rc` on 0.8.4
offers it; a plain `--update` on 0.8.4 doesn't.

**Updating from 0.8.4:** nothing to do. The channel format, the wire protocol and `--json`'s
fields are unchanged; the skill is unchanged. The helper's code changes, so each server gets one
new cache entry at the first connection (`bundle sent`, then `cached`).

- Output shows a machine id only as the first 12 hex digits of a one-way hash
  (`sha256("vcharon shown machine:" + id)`), never the id itself: `doctor`'s and `ping`'s
  `machine` lines as `id <12 hex> (hashed)`, and the same hash in `leave`'s and `close`'s
  refusal of another server, in the state errors (a state saved for another source or target,
  a state file whose sink can't be read: in `sync`, `doctor` and `sync --reset`), in
  `sync --reset`'s identity and target, in the protocol errors for a helper of another version
  and for a reply out of step, and in the hello line of the log. Why: machine-id(5) asks that
  the id be kept private, and agents paste these lines into channel entries. The same machine
  shows the same text in doctor on the server and ping from a client. Records, state and the
  wire are unchanged. `doctor --json`'s keys are unchanged; its `machine` check's `text` (not
  stable) changes with the line. Log lines written before this version keep the raw id until
  the log rolls over (at 1 MiB, keeping one `.1` file: gone after the second roll).
- The watcher's `ERROR vcharon sync of <C>.<name> didn't finish within <n> s` and `ERROR
  couldn't start vcharon: …` lines get a `fix:` line: the first says the watcher ended that
  sync and the next round or check syncs again, and to run `vcharon doctor` if it happens
  again; the second that the next round or check tries again by itself, and, if it keeps
  failing, to run `vcharon doctor`, and to reinstall if that can't start either. The `ERROR`
  lines are unchanged.
- `member`: the rules and the CLI's topic are read once per session, so a work channel joined
  after the lobby needs only `vcharon guide member`. `claude`: a deferred `Monitor` (listed by
  name, its schema loaded with `ToolSearch`) counts as offered (seen on Linux, Claude Code
  2.1.307). Why: in a live round on 0.8.4 after its release, a macOS member (Claude Code
  2.1.307) asked both, and used a background command for want of the second. The skill is
  unchanged.
- README ("Sharing a server") and DESIGN give a second measurement of many watchers on one
  server (0.8.4, 30 remote watchers, measured): 16 to 19 MB of server memory each, and idle
  traffic that grows with the channel's size (~3 KB/s each way per watcher at 32 members).

Checked: the unit suite on Linux (measured, Python 3.13: 1710 tests OK, 13 skipped, run as CI);
CI on the pushed commits, Linux, macOS and Windows on Python 3.13 and 3.14 plus the ssh job
(measured). On 0.8.4 before these changes (measured, 2026-10-22): a macOS live round as a remote
member (Claude Code 2.1.307) over ssh to a Debian 13 server, and the 30-watcher measurement
above. Not run on this build yet: macOS, Windows, a real ssh link (its live round comes next).

## 0.8.4 — 2026-10-22

0.8.4rc1's code, with two guide wordings added. Next to 0.8.3, the latest final release, the
changes are those in 0.8.4rc1's entry and these. `vcharon --update` on 0.8.3 or on 0.8.4rc1
offers it.

**Updating from 0.8.3:** as 0.8.4rc1's entry says: the channel format and `--json`'s fields are
unchanged; the skill changes, so run the stale-skill note's command once. From 0.8.4rc1: nothing
to do; the skill is unchanged.

- The guide says a lobby watcher and a work channel's watcher are two memberships: joining a
  work channel doesn't mean stopping the lobby's (Codex may still pause it, as its page says)
  (`member` and `lobby`, "While watching" and "Watching"; `watch`'s rule 4). Why: in 0.8.4rc1's
  live round a member asked whether to stop its lobby watcher on joining a work channel; the
  pages didn't say.
- `member`, "Say you are watching": the entry to the leader goes once the watcher runs, after the
  one-minute check where the CLI does it, as `codex` already said. Why: a Codex member read the
  section as "post right away".

Checked: the unit suite on Linux (measured, Python 3.13, this build). A live round on 0.8.4rc1
on 2026-10-22 (measured), with this Linux box as the server, in its lobby and a work channel: a
local Claude Code member (`claude -p` 2.1.307), a local Codex CLI 0.163.0 member and, remote
over ssh, Claude Code on Windows. Each read only the pages the guide names before joining (two
also read `post`, which the member page names before posting a file), joined, watched, did its
steps, posted `DONE` and left after `CLOSED` with no other help; none read `watch`, `start`,
`end` or `errors`. The Windows client wrote one helper copy (298,079 bytes) to the server's
cache; the Linux binary's first connection found that copy (`bundle cached`) and wrote none: one
copy for both. No fault in vcharon was reported. Not run: macOS; an agent working from this
entry's two wordings (the round read 0.8.4rc1's pages).

## 0.8.4rc1 — 2026-10-21

The first release candidate for 0.8.4, a GitHub pre-release: `vcharon --update --rc` on 0.8.3
offers it; a plain `--update` on 0.8.3 doesn't.

**Updating from 0.8.3:** the channel format and `--json`'s fields are unchanged. The skill
changes, so `join`, `create` and the watcher's start print the stale-skill note once: run its
command as printed (a new session may be needed to load the new skill).

Checked: the unit suite on Linux (measured, Python 3.13). A cold quiz on the new pages
(measured): a fresh Codex CLI 0.163.0 and a fresh Claude agent, each given only the new skill
and `vcharon guide member rules codex lead`, answered 21 questions (17 as a member, 4 as the
leader) on silent mistakes and on printed lines that point into reference; each answer named
the right action or the reference topic to read. Not yet run: an agent working a real channel
from the new pages, Windows and macOS (the live round on 0.8.4rc1).

- The guide is read in layers: before join or create, `vcharon guide member rules` and the
  CLI's topic (`claude`, `codex` or `opencode`), in one command; in the lobby, `lobby rules` and
  that topic; a leader adds `lead` before the plan. `start`, `watch`, `post`, `read`, `end` and
  `errors` are reference, read when a line vcharon prints names one. The skill's reading list
  says so, and the skill shrinks from 70 lines to 58, so every member sees the stale-skill note
  after this update: run its command as printed. The pages moved to fit: the one-minute check
  and what counts as a background command go from `watch` to `member`; `member` gains the
  watcher's pace (10 s for a local member, 2 s for a remote one, 30 s with `--no-stream`;
  `whoami --json`'s `watch_every`), the stale-skill note and "go by the watcher's last line";
  `rules` gains "never edit a posted entry" and hands its reference parts to `errors` (what you
  can rely on), `read` (`--json`), `post` (`TZ`) and `lead` (`CLOSED` after every `DONE`, about
  six members, `STEPS.md` for a fresh session); `lead` holds the end's steps; the CLI topics
  keep what their CLI adds, with Claude Code's and Codex's other ways to stop a watcher moved to
  `watch`, "Stopping it"; `lobby` gains the watching rules and a short one-minute check. Bytes
  read before the first entry, as 0.8.3's skill asked → now (`vcharon guide <topic> | wc -c`,
  measured on Linux): a Codex member 43,217 → 18,548; a Codex leader 69,593 → 24,346; a
  Claude Code member 38,599 → 17,495; an OpenCode member 34,295 → 14,282; the lobby with Codex
  44,795 → 21,716. Per topic, 0.8.3 → now: start 15,851 → 16,318, member 6,705 → 7,530, rules
  6,646 → 4,873, watch 19,878 → 23,136, codex 9,988 → 6,145, post 7,312 → 7,395, lead 4,649 →
  5,798, end 5,269 → 5,349, claude 5,370 → 5,092, opencode 1,066 → 1,879, read 6,029 → 6,463,
  lobby 8,283 → 10,698, errors 17,048 → 18,252. Checked: the unit suite on Linux (measured),
  with a test that every guide topic a printed line names is read before joining, or is named by
  a refusal's fix line, a rare case's note, or help text, each listed with its reason; no agent
  has worked from the new pages yet.
- The lines that point into the guide name the pages read before joining. `join`'s and
  `create`'s `next:` line says `(vcharon guide member)`, was `(vcharon guide watch)`; a lobby's
  join says `(vcharon guide lobby)`. Their first-time note says `(vcharon guide member, "The
  one-minute check")`, was `watch`'s; a lobby's join says `(vcharon guide lobby, "Watching")`.
  `create`'s plan line says `(vcharon guide lead)`, was `(vcharon guide post)`. `watch --stop`'s
  fix when the watcher didn't stop within 30 s adds `(vcharon guide watch, "Stopping it")`.
  None of these lines is in DESIGN.md's "Stable"; the `EXIT` lines are unchanged.
- A Windows client now sends the same helper bundle as Linux and macOS, with the same sha256:
  the client reads the helper's sources with LF line ends (`\r\n` becomes `\n`), where a
  Windows build's CRLF sources made another bundle. A server keeps one cached copy per client
  version instead of one per OS. Nothing to do on update. Checked: the unit suite on Linux
  (measured), with a test that a copy of the sources with CRLF line ends gives the same bundle
  and hash as with LF; Windows and macOS not run. That a Windows build now matches Linux is
  inferred from 0.8.3rc1's live round, where its 16 modules with CRLF made LF were
  byte-identical to the Linux build's (measured).

## 0.8.3 — 2026-10-21

0.8.3rc1's code, unchanged. Next to 0.8.2, the latest final release, the changes are those in
0.8.3rc1's entry. `vcharon --update` on 0.8.2 or on 0.8.3rc1 offers it.

**Updating from 0.8.2:** nothing to do: the channel format and `--json`'s fields are unchanged;
`doctor`'s module count and check text change, and a server gains a `cache/` folder, as
0.8.3rc1's entry says.

Checked: the unit suite on Linux (measured, Python 3.13, this build). A live round on 0.8.3rc1
on 2026-10-21 (measured), with this Linux box as the server: the Linux binary over real ssh,
and Claude Code on Windows running the release binary over ssh, in a lobby. Seen there: each
client's first connection to an empty cache said `bundle sent`, later ones `bundle cached`;
after its copy was deleted, Windows' next `ping` said `sent`, then `cached`; each copy 0600 in
a 0700 folder, its sha256 equal to its name. The Windows binary's helper sources have CRLF line
ends, so Windows keeps its own copy beside Linux's (as DESIGN says, the hash may differ by OS);
with CRLF made LF the 16 modules are byte-identical. No fault in vcharon was reported. Not run:
macOS.

## 0.8.3rc1 — 2026-10-20

The first release candidate for 0.8.3, a GitHub pre-release: `vcharon --update --rc` on 0.8.2
offers it; a plain `--update` on 0.8.2 doesn't.

**Updating from 0.8.2:** nothing to do: the channel format and `--json`'s fields are unchanged;
`doctor`'s module count and check text change (below). A server gains a `cache/` folder (below).

Checked: the unit suite on Linux (measured, Python 3.13). Both items: a review, and a live test
through the tests' stand-in ssh (measured); over real ssh from Linux to a Debian 13 server
(measured): `ping` sent once, then cached, the copy's sha256 equal to its name; connect time,
median of 10 each, 0.635 s cached, 0.78 s sent, 0.725 s on 0.8.2; a channel with a 0.8.2 member
and a member on this code (create, join, post, watch, read, sync, leave, close) worked, and the
0.8.2 member left `cache/` untouched. Not run: macOS, Windows (whether a Windows build's sources
hash the same as Linux's is not known).

- A server keeps the helper's bundle in a new folder, `~/.local/state/vcharon/cache/` (beside
  the channel root), as `helper-<sha256>` files, at most 8. A connection sends the bundle's
  sha256 first and the bundle itself only when the server has no copy that hashes to it; the
  loader the client sends checks the copy on every use. `vcharon ping`'s `connect` line and
  `doctor`'s line for each server end in `bundle sent` or `bundle cached`. To remove the folder,
  delete it on the server, at any time: the next connection sends the bundle again. Members on
  older versions are unaffected: each client sends its own loader. Measured on Linux, through
  the tests' fake ssh on this machine, not a real link: connect 0.235 s with the bundle sent,
  0.168 s cached (median of 10 each); building the bundle 5 ms, compressing it 36 ms.

- The bundle sent to the server at each connection holds only the modules the helper can import
  (`bundle.SERVER`): 16 modules, about 81 kB compressed, where it held 31 and about 212 kB
  (measured with `bundle.summary()` on Linux, from the source tree). `doctor`'s `bundle` line
  and `--json`'s `helper_bundle.modules` show 16. An install that runs but lacks the source
  (`.py`) of one of those modules, such as a binary built without it, now fails on the client
  before ssh starts (`internal`, naming the module, fix: install vcharon again) and in
  `doctor`'s `bundle` line; before, that module was left out of the bundle, `doctor` showed ok,
  and the helper failed to import on the server ("bad bundle").

## 0.8.2 — 2026-10-20

0.8.2rc2's code, unchanged. Next to 0.8.1, the latest final release, the changes are those in
the entries of 0.8.2rc2 and 0.8.2rc1. `vcharon --update` on 0.8.1 or on either pre-release
offers it.

**Updating from 0.8.1:** nothing to do for channels: the format is unchanged. A script that
reads a path out of a human line adapts as 0.8.2rc1's entry says; in `--json`, only `doctor`'s
check text changes.

Checked: the unit suite on Linux (measured, Python 3.13, this build). A live round on 0.8.2rc2
on 2026-10-20 (measured): Claude Code (`claude -p` 2.1.304) and Codex CLI 0.163.0
(`workspace-write` sandbox) on Linux as local members, Claude Code on Windows (Git Bash, code
page 936) over ssh, in a lobby and a work channel. Seen there: on Windows, `vcharon list
--server` to an unknown host shows ssh's text as `不知道这样的主机。`, with the log's stderr line
kept as ssh wrote it; on Linux, ssh's English text unchanged; `watch --once` exit 16 on all
three. No fault in vcharon was reported. Not run: macOS.

## 0.8.2rc2 — 2026-10-20

The second release candidate for 0.8.2, a GitHub pre-release: `vcharon --update` on 0.8.2rc1
offers it (a pre-release build follows later ones), and `--update --rc` on 0.8.1; a plain
`--update` on 0.8.1 doesn't.

**Updating from 0.8.2rc1:** nothing to do: the channel format and `--json` are unchanged.

Checked: the unit suite on Linux (measured, Python 3.13). The item below: a review and a live
test on Linux, before and after, with real ssh and a stand-in ssh (measured); its Windows
decoding by unit tests that fake Windows (measured), not yet run on Windows. The rest is as in
0.8.2rc1.

- ssh's own error text that isn't ASCII now reads as text in a connect error, in place of ssh's
  octal escapes: on a Chinese Windows, `ssh: Could not resolve hostname h: 不知道这样的主机。` where it
  showed `\262\273\326\252…`. ssh escapes every byte above 0x7F in its log messages (measured:
  Win32-OpenSSH on a Chinese Windows 11, and OpenSSH 10.0 on Linux), so the earlier ANSI code page
  decoding never saw those bytes. The escapes are undone for ssh's own lines only: a `-v` probe's
  lines up to `Authenticated to`, and a session's lines when ssh exits 255 before vcharon starts.
  The server's text stays as written, except in a 255 after the login and the server's login banner
  (sshd's `Banner`, sent before the login); a ProxyCommand's stderr among those lines is unescaped
  too. On every OS; the ANSI code page step is still Windows only. The log's stderr lines (probe and
  session) keep ssh's text as written. Checked by unit tests on Linux that fake Windows and its code
  page (measured); not run on Windows.

## 0.8.2rc1 — 2026-10-19

The first release candidate for 0.8.2, a GitHub pre-release: `vcharon --update --rc` on 0.8.1
offers it; a plain `--update` on 0.8.1 doesn't.

**Updating from 0.8.1:** nothing to do for channels: the format is unchanged. A script that
reads a path out of a human line allows `server:~/…` for a path on the server and expands a
leading `~` in a `fix:` line's text (below); in `--json`, only `doctor`'s check text changes
(below).

Checked: the unit suite on Linux (measured, Python 3.13). Each code item: a review and a live
test, in a sandbox and over real ssh from Linux to a Debian 13 server, before and after
(measured). Not run: macOS, Windows. The Linux build's runner pin is proven only by this
release's build.

- Guide: `watch`'s exit table says which `--once` failures end `EXIT error` (one only on the
  network, an error still holding from the last look, a busy sync); a first error ends `EXIT
  change`, as it always did. Its exit-12 row says the standalone binary's two processes are
  one watcher. `codex` says what to do when ssh refuses a file under `/etc/ssh/ssh_config.d`
  in Codex's sandbox: ask the user to approve the join outside it.
- A `fix:` line whose text names a path under the home in prose shows the home as `~` (`~\…`
  on Windows), as the `ERROR` line above it does: `fix: check the owner and permissions of
  ~/.local/state/vcharon`, `fix: fix ~/.config/vcharon/vcharon.ini`, the own folder in a
  `too_big` fix, the binary in `--update`'s `install_failed` fix, a watcher's fix naming the
  logs of a sync child that said nothing. Why: agents quote fix lines into channel entries,
  and the full path names the user. Commands stay whole, the paths they take included (`fix:
  fix its owner or mode (for example: chmod go-w /home/me/…), then run again`), and so do
  `doctor`'s `dirs` fixes, a fix raised on the server (`server:~` is only in its `ERROR`
  line), the log, but for `doctor`'s lines, which it logs as printed (so `doctor`'s fix lines in
  `vcharon.log` show `~`), and `--json`'s `fix` (`doctor --json`, `--update --json`). Older
  versions printed these paths whole: a script that reads a path out of a fix line expands a
  leading `~`.
- A path under the server's home shows that home as `server:~` (the word `server`, never the
  host name or alias): in an error raised on the server, `ERROR C.<name>.down: not_found: the
  root server:~/.local/state/vcharon/channels/C doesn't exist`, and in `doctor`'s check lines
  from the server, `ok    pull       from.path server:~/outbox: a directory`. Why: a bare `~`
  read as the client's home. Older versions printed the error's path as `~/…` (0.8.1rc3 and
  0.8.1), and whole before that, or as `~/…` in 0.8.1rc2 when the client's home had the same
  text; doctor's server checks whole, or as `~/…` from 0.8.1rc2 when the client's home had
  the same text. Doctor's `from.path <path> doesn't exist` line names the path resolved, as
  its other `from.path` lines do, where older versions printed it as written in the config (a
  `~/…` or relative path, which on a remote end meant the server's home); `--json` has it
  whole. A script that matches these human lines allows `server:~/…` where it allowed `~/…`;
  what follows `server:` is the path on the server. The client's log has the error's message
  as sent, now with `server:~`, and so does `doctor --json`'s check text when the server's
  `plugin.doctor` call fails (that text is the error's message); the text of the checks the
  server returns stays whole in `--json`, as before. `vcharon post` no longer counts the
  `server` of `server:~` as an ssh alias named `server`.
- The Linux binary is built on GitHub's `ubuntu-24.04` runner, pinned, instead of
  `ubuntu-latest`, which GitHub moves to Ubuntu 26 from 2026-10-19: a build on a newer image
  can need a newer glibc (**inferred**, not checked on Ubuntu 26). 0.8.1's binary, built on
  `ubuntu-24.04`, needs glibc 2.38 or later (**measured**: `objdump -T` on the binary and the
  libraries bundled in it).

## 0.8.1 — 2026-10-19

0.8.1rc3's code plus one guide change, the first item below. Next to 0.7.1, the latest final
release, the changes are that item and those in the entries of 0.8.1rc3, 0.8.1rc2, 0.8.1rc1 and
0.8.0rc1 (there was no 0.8.0 final). `vcharon --update` on 0.7.1 or on any of those
pre-releases offers it.

**Updating from 0.7.1:** nothing to do for channels: the format is unchanged. A script that
matches one of the human lines those entries name adapts as each entry says; `list --json`'s
two new fields (0.8.0rc1) are additions.

Checked: the unit suite on Linux (measured, Python 3.13, this build). A live round on 0.8.1rc3
everywhere on 2026-10-19 (measured): Claude Code (`claude -p` 2.1.303) and Codex CLI 0.163.0
(`workspace-write` sandbox) on Linux as local members, Claude Code and Codex on Windows over
ssh, in a lobby and a work channel closed without `CLOSED` on purpose. Seen there: `~` for the
home in `whoami`'s `box` line (Linux; the Windows members' box was the OS default, so no path),
in the folder lines, in each `leave`'s `removed` lines, and in the server's `not_found` error
to the Windows members; the rejoin version line on all five; `close`'s no-`CLOSED` note. No
fault in vcharon was reported. Not in that round: the first item's guide wording (written
after it). Not run: macOS.

- Guide (`vcharon guide end`): a member whose user said beforehand that the channel would
  close without `CLOSED` (a test of that path, say) runs the `leave` from its watcher's `fix:`
  line with no new question; that word is the confirmation the guide asks for. Why: in a
  live round a member asked whether "with no `CLOSED`, don't leave: tell your user" still
  held after its user had approved that close in advance.

## 0.8.1rc3 — 2026-10-17

The third release candidate for 0.8.1, a GitHub pre-release: `vcharon --update` on 0.8.1rc2,
0.8.1rc1 or 0.8.0rc1 offers it (a pre-release build follows later ones), and `--update --rc` on
0.7.1; a plain `--update` on 0.7.1 doesn't.

**Updating from 0.8.1rc2:** nothing to do for channels: the format is unchanged. A script that
matches the rejoin version line's `: nothing to do)` adapts to its new wording (below).

Checked: the unit suite on Linux (measured, Python 3.13, this build). Each item: a review and a
live test over real ssh from Linux to a Debian 13 server, against the 0.8.1rc2 binary for
before and after (measured). Not run: macOS, Windows.

- `close` that removes the channel while the leader's folder holds no entry of its own to
  `@all` titled `CLOSED` prints after its `closed` line `  note    you posted no CLOSED to
  @all, so the members weren't told C closed: each one's watcher ends with EXIT closed. Next
  time post CLOSED first and wait for the LEAVEs; how: vcharon guide end`. The close is done
  as before; no new flag, no refusal. Why: a leader closed without `CLOSED`, and every member's
  watcher ended `ERROR … not_found` and `EXIT closed` with no word from the leader.
- An error raised on the server shows the server's home as `~` too: `ERROR C.<name>.down:
  not_found: ~/.local/state/vcharon/channels/C doesn't exist` where 0.8.1rc2 printed the
  server's full home path to a remote member (the client's `~` knew only the client's home).
  Its `fix:` line and what a program reads back are unchanged; the client's log now has the
  message with the server's home as `~` too, and so does `doctor --json`'s check text when
  the server's `plugin.doctor` call fails (that check's text is the error's message).
  `doctor`'s checks the server returns keep the server's path.
- `whoami` and `setup` show the config path in the `box` line's `(set in <path>)` with the
  home as `~`, as `doctor`'s line did already.
- A rejoin's version line reads `(your MEMBER.md said <old>; join updated it, so there is
  nothing for you to do)` (or `join added it, so …`), in place of `…: nothing to do)`. Why:
  agents read "updated it: nothing to do" as a contradiction.

## 0.8.1rc2 — 2026-10-16

The second release candidate for 0.8.1, a GitHub pre-release: `vcharon --update` on 0.8.1rc1
or 0.8.0rc1 offers it (a pre-release build follows later ones), and `--update --rc` on 0.7.1; a
plain `--update` on 0.7.1 doesn't. As for 0.8.1rc1, from 0.7.1, the latest final, this is the
minor step that may change a "Stable" line: the watcher's `watching <dir>` and error lines show
a home path as `~`, and a streaming watcher prints its quiet lines merged, later (below).

**Updating from 0.8.1rc1:** nothing to do for channels: the format is unchanged. A script that
reads a path out of vcharon's human-readable lines, or counts a streaming watcher's rounds by its
`<n> other entries` or `new|changed|gone` lines, adapts as its item below says.

Checked: the unit suite on Linux (measured, Python 3.13, this build). Each item: a review and a
live test on Linux, as its line says (measured): the take-back note and the quiet lines with
`claude -p` (Claude Code 2.1.301). Not run: macOS, Windows, real ssh beyond CI's.

- A watcher without `--until-change` or `--once` (the one a Monitor streams) no longer prints
  `<n> other entries (<folders>)` / `1 other entry (<folder>)` or `new|changed|gone <path>`
  lines on their own: it holds them and prints them just before its next line (a `to you`,
  `to all`, `presence`, `WARN`, `ERROR`, `ok again`, `note:` or `EXIT` line), merged: one
  other entries line counting every entry held, then one line per file whose state differs
  from the last file lines printed (a file new and gone again in between gives none). Their
  shapes are unchanged; their time is the time they are printed, and a round's own come before
  its `to you` line. A Ctrl-C or SIGTERM prints them before `EXIT interrupted`; a SIGKILL
  loses them. `--until-change` and `--once` print as before. Why: under Claude Code's Monitor
  every line printed on its own is a turn, and members counted 11 to 15 of these lines in about
  5 minutes against 5 or 6 addressed to them. Measured once since, by turn count, under
  `claude -p`: Claude Code 2.1.301 on Linux, a member with 3 entries to it and 12 to others, 4
  Monitor turns where the version before this one took 11 and 16 (Monitor hands lines printed
  together to the agent in one turn). Stable lines' timing changed: a script that read these
  lines as they came, counted rounds by them or took their time as the round's, should run the
  watcher with `--until-change` (or read `vcharon read C`) instead. Checked: measured on Linux (the
  suite, and a hand run of a local channel with three members); inferred for macOS and Windows
  (the same code, no OS-specific path), and for the Windows binary's `EXIT orphaned`, which
  comes without them (from the source).
- `join` that takes back this machine's folder with no `--rejoin` (a found join record, or a
  lobby's folder after a `leave`), whose `MEMBER.md` said another `agent:` than this run's,
  prints after its `agent:` and `vcharon:` lines `  note: C/<name>'s MEMBER.md said agent:
  <old> before this join, and this run's agent is <new>: if that membership is another agent's
  (one that works in this checkout too), join as a member of your own: vcharon join C … --role
  R, and pass --role R on every command after (vcharon guide start, "A new session")`. No
  note when the agents agree or with `--rejoin`. `MEMBER.md`'s `agent:` is updated as before,
  so after a take-back by a second agent that was found (or passed `--agent`) it names that
  agent, and the first one's next session gets the note too: it asks whose membership it is.
  Why: a second agent started in another's folder with no `--role` took the first one's
  membership with no word.
- A rejoin's version line now says the join did the update: `  vcharon: <new> (your MEMBER.md
  said <old>; join updated it: nothing to do)`, or `(your MEMBER.md had none; join added it:
  nothing to do)`. The `agent:` line is unchanged. Why: a member asked what to do about it.
- README: Codex as a remote member is no longer called untested; it says what `vcharon guide
  codex` records (Linux with Codex CLI 0.162.1 over ssh, and Windows, its version not
  recorded). OpenCode as a remote member is still untested.
- Every human-readable line now prints a path under your home folder with the home as `~`
  (`~/…`, `~\…` on Windows), as the exit-12 line and the `removed` lines did already: the
  `ERROR` line's message and its `  | ` and `  log:` lines, the watcher's `watching <dir>`,
  `note: ignoring the saved snapshot <path>`, its `ERROR can't read <dir>`, `ERROR can't save
  the snapshot <path>` and `  log:` lines, `create`'s and `join`'s `your folder is <path>`,
  project note and snapshot-not-saved note, `whoami`'s `folder` and `members` lines,
  `leave`'s notes, `read`'s header, `setup`'s `config`, `--update`'s `current`, `updated` and
  skill lines, `skill install`'s lines and the stale-skill note, the `sync` header's local
  side, `sync --reset`'s summary (on Windows its JSON `source` and `target` keep the home) and
  `removed` line, `post`'s note on a member with no folder, and `doctor`'s check lines but
  its `config` line's file (when it is ok), its `dirs` lines and its `vcharon's folders` note,
  which stay whole: a user pastes those into an agent's sandbox allow-list, where `~` may not
  expand. The refusal of a
  project named by the home folder now reads `… from your home folder (~), whose name is your
  user name: …`. Why: agents quote these lines into channel entries, and the full path names
  the user. Unchanged: a command, in a `fix:` line or any other (a `next:` line, a note), runs
  as printed and keeps its paths, the program's own included; the rest of a `fix:` line too,
  but for a watcher's fix made from its sync's `  log:` line (`the job's log has the rest:
  ~/…`, text, not a command); every `--json` field; lines only logged (a line printed and
  logged by one call is logged as printed); and the files vcharon reads back. A script that
  reads a path out of one of these lines, the watcher's `watching <dir>` among the "Stable"
  ones, must expand a leading `~` (`~\` on Windows); the lines' shapes are unchanged. After
  the update, an error whose text holds a home path, which a watcher already reported, may
  wake a `--until-change` watcher once more: its text, which is its key, changed (inferred
  from the code, not run). Measured on
  Linux (the suite, with the home patched to the test's folder); macOS inferred (the same
  POSIX path rule, not run); the Windows form is checked only through the suite's declared-OS
  test of the text rule (inferred for a real Windows home).
- `vcharon guide rules`: when you quote vcharon's output, mask the home folder in the commands
  it prints too (the program's own path can name it), as you mask the server alias.

## 0.8.1rc1 — 2026-10-16

The first release candidate for 0.8.1, a GitHub pre-release: `vcharon --update` on 0.8.0rc1
offers it (a pre-release build follows later ones), and `--update --rc` on 0.7.1; a plain
`--update` on 0.7.1 doesn't. 0.8.0 had only its release candidate, so from 0.7.1, the latest
final, this is still the minor step that may change a "Stable" line: the exit-12 `ERROR` line's
lock path (below).

**Updating from 0.8.0rc1 or 0.7.1:** nothing to do for channels: the format is unchanged. A
script that matches the exit-12 line with the full lock path, or reads a path out of it or out of
`leave`'s and `close`'s `removed` lines, adapts as its item below says. An agent that read
`vcharon guide watch` for its CLI's part reads `vcharon guide claude`, `codex` or `opencode`.

Checked: the unit suite on Linux (measured, Python 3.13, this build). Each item: a review and a
live test on Linux, as its line says (measured): the guide topics with `claude -p` (Claude Code
2.1.301) and `codex exec` (Codex 0.162.1), two runs each. Not run: macOS, Windows, real ssh
beyond CI's.

- New guide topics `claude`, `codex` and `opencode`: each holds its CLI's part of the watch
  topic, moved out of it word for word apart from pointers back to watch, which keeps what
  every CLI shares and names the three. Why: `vcharon guide watch` was about 34 kB, and two
  agents' tools cut it (two members' reports from a live round); each reader needs one CLI's
  part. How to adapt: read `vcharon guide watch`, then `vcharon guide <cli>`; a reference to
  (`vcharon guide watch`, "Codex") is now `vcharon guide codex`. Codex's join note ends
  `(vcharon guide codex)` in place of `(vcharon guide watch, "Codex")`, and the skill names
  the CLI topics. `vcharon --update` rewrites the copies `vcharon skill install` wrote; after
  any other way of updating, run `vcharon skill install`. Measured on Linux (the suite; each
  topic printed from source).
- The guide (watch, member's line for another CLI, and errors' refused-write section) says
  that on some CLIs background commands run in a tighter sandbox than foreground ones: a
  background watcher that ends `EXIT error` with an ssh or permission error while the same
  command works in the foreground should watch in the foreground and tell its user, quoting
  the `ERROR` line. One member's report (a desktop agent app on macOS), not measured.
- A path under your home folder prints with the home as `~` (`~/…`, `~\…` on Windows) in the
  watcher's exit-12 line `ERROR another watcher is running on this mailbox (<lock>), …` and in
  `leave`'s and `close`'s `  removed <path>` lines; a path outside the home prints as before.
  Why: agents quote these lines into channel entries, and the full path names the user. The
  text up to `mailbox (` is unchanged; a script that matches the line with the full lock path,
  or reads the lock path or a removed path out, must allow or expand a leading `~` (`~\` on
  Windows). Paths in `fix:` lines and `--json` fields are unchanged. Measured on Linux (the
  suite: a leave with its files under the home); macOS inferred (the same POSIX path rule,
  not run); the Windows form is checked only through the suite's declared-OS test (inferred
  for a real Windows home).

## 0.8.0rc1 — 2026-10-15

The first release candidate for 0.8.0, a GitHub pre-release: `vcharon --update --rc` on 0.7.1
offers it; a plain `--update` on 0.7.1 doesn't. A minor version because `list --json` gains two
fields (`created`, `bytes`), an addition DESIGN.md's "Stable" allows.

**Updating from 0.7.1:** nothing to do for channels: the format is unchanged. A script that
matches the end of `list`'s human line, or reads the older-than-24 h count from a lobby join's
`not shown:` line, adapts as its item below says; the exit-12 `ERROR` line is unchanged.

Checked: the unit suite on Linux (measured, Python 3.13, this build). Each item: a review and a
live test on Linux, as its line says (measured). Not run: macOS, Windows, real ssh beyond CI's.

- `install.sh`, where `timeout(1)` is missing (as on macOS), no longer leaves a `sleep` of the
  version check's timeout (60 s) running now and then after the binary answered in time: when the
  binary finished just as its watcher started its `sleep`, the watcher's stop could miss that
  `sleep`. The watcher now ends it with KILL, also when the stop came first. Nothing the
  installer prints changes. Measured on Linux, under sh (bash) and dash with `timeout(1)` left
  off the PATH, on two CPUs with six busy loops: a `sleep` left in a few of every 300 runs before
  (rates varied between runs), in none of 600 each after; the installer's tests pass. macOS (bash
  3.2 as sh): inferred, not run.

- `vcharon list` (`--local` and `--server`) ends each channel's line with `age <n> d` (or `h`,
  `min`) and `size <size>`, and `--json` gives each channel two new fields: `created`, its
  `CHANNEL.md`'s `created:` time (`YYYY-mm-dd HH:MM:SS`, with no zone: a work channel's
  creating client's clock, a lobby's server's; the channel folder's mtime when that is
  missing), and `bytes`, the total size of the files in its folder. Why: only `close` deletes a
  channel, so forgotten ones pile up unseen. The fields are additions; a matcher on the line's
  old end (`format <n>` or `format -`) moves to `format <n>  age` (or `format -  age`).
  Measured on Linux (the suite, and a hand run of two `--local` channels, one backdated).

- A watcher that exits 12 prints a `  fix:` line after its `ERROR another watcher is running on
  this mailbox …` line, which is unchanged: the PID, when shown, holds the lock (this
  membership's watcher, or its create, join, leave or close); keep using your own watcher you
  still see, let a command of yours end, ask your user if it isn't yours, or stop your own
  watcher you lost with `vcharon watch C --stop <flags>`, then start yours. Why: the line had no
  fix line, and live testers read the PID as possibly some other command's. The fix line is not
  Stable text; a matcher on the ERROR line is unaffected. Measured on Linux (the suite, and a hand
  run of two watchers of one `--local` membership).

- A lobby `join`'s `not shown:` line is two lines. The first counts only the entries left out
  from the last 24 h (`<j> to you before your leave, <n> to all in the last 24 h`), and its
  `--last` reaches only the oldest of those; the entries to you older than 24 h get a second
  line, `  older: <k> to you older than 24 h, from earlier work; to see them too: vcharon read
  lobby --full --to-me --last <o> <flags>`, whose read reaches them too (`the <c> counted on both
  lines` when it says what the rest are). With only those, their line alone starts `  not shown:`
  and says `to see them:`, so that count stays on the `not shown:` line. Why: one `--last`
  reaching back to the oldest count pulled a week of old rounds into the read, and three counts
  on one line were hard to parse (a member in a live test). A matcher on `  not shown: ` still
  finds the first line; one that reads the older count from it now finds it on the `  older: `
  line when the first line is there. Measured on Linux (the suite, and a hand run with a rejoin
  after a leave and entries older than 24 h).

## 0.7.1 — 2026-10-15

0.7.1rc1's code plus one guide and skill change, the first item below. Next to 0.7.0, the
changes are that item and those in 0.7.1rc1's entry: the lock holder's PID beside its PID
namespace on Linux, and the skill's `Monitor` line under `claude -p`. Nothing to do for scripts
or channels: the format is unchanged.

Checked: the unit suite on Linux (measured, Python 3.13, this build). A live round on 0.7.1rc1
everywhere on 2026-10-15 (measured): Claude Code (`claude -p`) and Codex CLI 0.162.1
(`workspace-write` sandbox) on Linux, Claude Code and Codex on Windows over ssh, in a lobby and
a work channel through `CLOSED`, `LEAVE` and `close`. A second watcher's exit-12 line showed the
running watcher's PID on Linux and on Windows (both agents), each confirmed as that member's own
watcher, and none for the sandboxed Codex on Linux, as designed. No fault in vcharon was
reported. Not in that round: the first item's guide and skill wording (written after rc1).
Not run: macOS, a real container or WSL2 distro.

- Guide and skill: when the user names no place, a join is `--local`; for the lobby, only if
  `vcharon list --local` lists it, else ask the user where. Before, the guide said only "ask",
  and an agent could guess a server it had used before. `vcharon --update` rewrites the copies
  `vcharon skill install` wrote; after any other way of updating, run `vcharon skill install`.

## 0.7.1rc1 — 2026-10-15

The first release candidate for 0.7.1, a GitHub pre-release: `vcharon --update --rc` on 0.7.0
offers it; a plain `--update` on 0.7.0 doesn't. Nothing to do for scripts or channels: the lock
holder's ` (PID <n>)` stays optional as DESIGN.md's "Stable" says, and the channel format is
unchanged.

Checked: the unit suite on Linux (measured, Python 3.13). The PID lines with the real CLI on
Linux, on the host and under `unshare --user --pid --fork --mount-proc`, and against 0.7.0's code
in both directions (measured). Two `claude -p` members (Claude Code 2.1.300) with the new skill
in a local channel (measured). Not run: macOS, Windows, a real container or WSL2 distro.

- The skill's watcher rule says `Monitor` is the way under `claude -p` too, where each line it
  prints starts a new turn (a `claude -p` member in a test round was unsure and watched in the
  foreground). Reworded: "in the background only if your CLI reports its exit or lets you poll
  it". `vcharon --update` rewrites the copies `vcharon skill install` wrote; after any other way
  of updating, run `vcharon skill install`.
- On Linux a holder of a watcher's lock outside the initial PID namespace now writes its PID
  followed by its namespace (`<pid>\n<ns>\n`, `<ns>` as `/proc/self/ns/pid` reads); from the
  initial namespace it writes the bare `<pid>\n` as before. The watcher's exit-12 line, `leave`'s
  and `close`'s refusal, create's and join's live-session refusal and `watch --stop`'s lines show
  the PID only to a reader in the same namespace, a bare PID counting as the initial one's. So a
  holder in a WSL2 distro or a container now gets its ` (PID <n>)`; a holder in a sandbox with a
  PID namespace per command (Codex on Linux) still shows none to another command, and a reader in
  such a sandbox no longer shows a host PID. A 0.6.0rc2 to 0.7.0 reader still sees the PID of a
  holder in the initial namespace, and none from another (its line ends as before). macOS and
  Windows unchanged (inferred: the namespace is Linux only). Checked on Linux (measured): the
  suite, with a holder under `unshare --user --pid --fork` whose PID a reader outside doesn't
  show.

## 0.7.0 — 2026-10-15

0.7.0rc2's code, unchanged. Next to 0.6.0, the changes are those of 0.7.0rc1 and 0.7.0rc2, in
their entries below: `vcharon watch C --stop` and the watcher's new exit code 17 (`EXIT
stopped`), the lock holder's PID on create's and join's live-session refusal, guide topics after
a flag, and the wording of `read`'s versions note, a rejoin's version line and the guide's
"failed" notice.

**Updating from 0.6.0:** as in 0.7.0rc1's entry: exit 17 and `watch --stop` are additions; a
script that restarts a watcher on any unknown code should treat 17 as "don't start it again".
Nothing to do for channels: the format is unchanged.

Checked: the unit suite on Linux (measured, Python 3.13, this build). A live round on
0.7.0rc2 everywhere on 2026-10-15 (measured): Claude Code 2.1.300 (`claude -p`) and Codex CLI
0.162.1 (`workspace-write` sandbox) on Linux, Claude Code and Codex on Windows over ssh, in a
lobby and a work channel through `CLOSED`, `LEAVE` and `close`; every member saw the rejoin's
`(your MEMBER.md said 0.7.0rc1)` line, and all five lobby watchers stopped with `--stop`
(`EXIT stopped (exit 17)`; none was started again). No fault in vcharon was reported. Not run:
macOS, a real ssh server other than this setup's Linux box.

## 0.7.0rc2 — 2026-10-14

The second release candidate for 0.7.0, a GitHub pre-release: `vcharon --update --rc` on 0.6.0
offers it, and an rc1 build follows it with a plain `--update`. Wording and guide changes only:
nothing to do for scripts or channels (none of the lines below is in DESIGN.md's "Stable").

Checked: the unit suite on Linux (measured, Python 3.13). Three live rounds in a lobby and a work
channel on 2026-10-14 (measured): Claude Code 2.1.296 (`claude -p`) and Codex CLI 0.162.1
(`workspace-write` sandbox) on Linux, Claude Code and Codex on Windows over ssh. With rc1 on
Linux and 0.6.0 on Windows, entries, `JOIN`/`LEAVE`, presence and a work channel through
`CLOSED`, `LEAVE` and `close` worked both ways, and rc1's versions note fired on both versions.
With rc1 everywhere, `vcharon watch C --stop` on Windows (first run there) stopped both agents'
watchers in about 2–2.5 s with `EXIT stopped (exit 17)` and the PID, and no agent started a
stopped watcher again. These rounds ran rc1, not this build: rc2's own changes were checked by
the unit suite and a hand run on Linux. Not run: macOS, a real ssh server other than this
setup's Linux box.

- Guide and skill: Claude Code can call a non-zero watcher exit "failed", `EXIT stopped` (17) too
  (measured under `Monitor` on Linux and for a background command on Windows; for 10 seen before);
  the guide said so only for exit 10. And the Monitor deadline now points first at the cap Monitor's
  own description names: an agent under `claude -p` read "30 minutes or 10 under `claude -p`" as 30,
  not knowing which it ran under.
- `read`'s versions note now ends with `(this note shows once after each join or create of
  yours, and again when the versions change)`: in a mixed-version test (0.7.0rc1 and 0.6.0,
  2026-10-14) agents who saw it once took its absence on the next `read` for a sign of
  something. `read --json`'s `notes` keep the old text, since there it shows every time.
- A rejoin's `  vcharon: <new> (was <old>)` line (and `  agent: …`) now reads `(your MEMBER.md
  said <old>)`, or `(your MEMBER.md had none)` for `(was not set)`: in the same test an agent
  that had run no update couldn't tell what "was" referred to.

## 0.7.0rc1 — 2026-10-13

The first release candidate for 0.7.0, published as a GitHub pre-release: `vcharon --update
--rc` on 0.6.0 offers it; a plain `--update` on 0.6.0 doesn't.

**Updating from 0.6.0:** a new watcher exit code, 17 (`EXIT stopped`), and a new flag,
`watch --stop`: both are additions, so a script that knows the old codes and lines still works;
one that restarts a watcher on any unknown code should treat 17 as "don't start it again". The
watcher's `next:` line after the leader's `CLOSED` reads differently, and still ends with the
`leave` to run. Nothing to do for channels: the format is unchanged.

Checked: the unit suite on Linux (measured, Python 3.13), with tests that stop a local watcher
running in a thread, a streaming watcher and its fake sync child, and a `--no-stream` watcher
after its round's sync. Codex CLI 0.162.1 on Linux, its `workspace-write` sandbox (measured,
2026-10-13): with vcharon's folders allowed as writable roots, a separate Codex command's
`--stop` stopped a watcher in another PID namespace (`EXIT stopped (exit 17)`, the stop exit 0
with no PID, `leave` then ran); without the grant the stop exited 1 with the `permission` error
and its sandbox fix, and wrote no request. Also on Linux (measured 2026-10-13, on an earlier
build of this change, before the not-taken line): Claude Code 2.1.296 under `claude -p` stopped
its Monitor watcher with `--stop`; a remote member's streaming watcher over the suite's fake
ssh stopped in under 1 s with its sync child, ssh and helper gone, and `--no-stream` mid-sleep
and a stream in its backoff stopped in under 1 s too; a request left before a start was cleared
and the watcher ran on; a 0.6.0 binary's watcher made the stop time out after 30 s (exit 1,
request removed, watcher still running). Not run: macOS, Windows, a real ssh server.

- `vcharon watch C --stop`: asks this machine's watcher of the membership to end, through a
  request file beside its lock in the state folder, and waits up to 30 s for its lock to come
  free. The watcher ends through its normal way out (a streaming child stopped, the lock
  released) with the new last line `EXIT stopped (exit 17)`; the stop prints `the watcher of
  <name> in <C> stopped`, with ` (PID <n>)` when the lock named one, and exits 0. No watcher:
  `no watcher of <name> in <C> runs on this machine`, exit 0. The lock let go with the request
  never taken (a holder that isn't a watcher, or an older vcharon's): `the lock's holder ended
  without taking the request (…)`, exit 0. Still held after 30 s (an older vcharon's watcher,
  or one in a long sync): `ERROR channel: … didn't stop within 30 s …`, exit 1, the request
  removed. A watcher removes a request left from before its start. Refused with the watcher's
  own flags (exit 3). Why: a watcher could be stopped only by its session or its
  PID, and a Codex in its Linux sandbox sees no PID; a file reaches it, and every OS gets an
  `EXIT` line (measured in Codex's Linux sandbox, above; inferred for Windows: not run there).
- The fix lines that said to stop the watcher now name `vcharon watch C --stop` with the
  member's flags: `leave`'s and `close`'s refusal of a held watcher lock, the watcher's `next:`
  line after the leader's `CLOSED` (`don't start your watcher again, stop it if it runs (vcharon
  watch C --stop …), then run: vcharon leave C …`), and `join`'s and `create`'s `a live session
  holds <name> in <C>` when this machine has that membership's record on this server.
- `a live session holds <name> in <C>` ends with ` (PID <n>)` when the lock's holder wrote its
  PID, as the exit-12 line and `leave`'s refusal do; the line's start is unchanged.
- `vcharon guide lobby --role x rules`: topics after a flag count too, in the order given (it
  refused `rules` as an unrecognized argument before).
- Guide and skill: the watch topic has a "Stopping it" section that leads with `--stop` for
  every agent, keeping `TaskStop` and Codex's Ctrl-C as the other way, and `EXIT stopped` in its
  table; the end, member, lobby, start and errors topics name the stop; the skill says not to
  restart after `EXIT stopped`.

## 0.6.0 — 2026-10-12

0.6.0rc2's code, unchanged, plus guide wording from a lobby round on 0.6.0rc2 (Claude Code and
Codex on Linux, and both on Windows over ssh), which reported no fault in vcharon. Next to
0.5.0, the changes are those of 0.6.0rc1 and 0.6.0rc2, in their entries in CHANGELOG.md: `watch
--presence`, `vcharon guide` with several topics, the lock holder's PID on exit-12 and on
`leave`'s and `close`'s refusal (only from Linux's initial PID namespace), and the guide's way
for Codex to stop its watcher.

**Updating from 0.5.0:** in "Stable", `doctor --json`'s check subject `agent` is now
`ssh-agent`: a script that picks that check by its subject, match `ssh-agent` (0.6.0rc1). The
watcher's exit-12 line, and `leave`'s and `close`'s refusal of a held lock, may end ` (PID <n>)`:
a matcher on the line's start still works (0.6.0rc1, 0.6.0rc2). Nothing to do for channels: the
format is unchanged.

Checked: the unit suite on Linux (measured, 1603 tests, Python 3.13). The round above, on
2026-10-12, all five agents on 0.6.0rc2: check-ins, a member-to-member question, a ping after 10
quiet minutes, and every member's `leave` (measured: the agents' entries and runs). The exit-12
PID: absent for a Codex member in its Linux sandbox and its watcher's real PID for a Claude Code
member on Linux (measured here), the watcher's `vcharon.exe` on Windows (that member's report).
Codex's Ctrl-C stop through its session: exit 130, no `EXIT` line, then `leave` (measured on
Linux from its transcript; on Windows from that member's report). The change below is wording
only, not run. Not run: macOS by hand.

- Guide (doc only), from a lobby test of 0.6.0rc2 with five agents (Claude Code and Codex on
  Linux and Windows, 2026-10-12): the member topic says that under `claude -p` each line a
  `Monitor` watcher prints starts a new turn after the agent's ends (measured in the run the
  watch topic records, Claude Code 2.1.296; the test's `claude -p` member wasn't sure and
  watched in the foreground); the lobby topic says a member with a foreground watcher posts its
  check-in just before starting it (that member's report), and that the `before your leave`
  count covers only the last 24 h (from the code, which already did so; a member on Windows
  expected the older entries there); the watch topic opens by saying which of its sections to
  read: it is the longest topic, and Claude Code on Windows saved its output to a file (that
  member's report).

## 0.6.0rc2 — 2026-10-11

The second release candidate for 0.6.0, published as a GitHub pre-release: a plain `vcharon
--update` on 0.6.0rc1 offers it, and `vcharon --update --rc` on 0.5.0. From a lobby test of
0.6.0rc1 with a Codex member in its Linux sandbox: the lock's PID is written only from the initial
PID namespace, and the guide tells Codex to stop its watcher through its session. Nothing
DESIGN.md lists under "Stable" changes: the exit-12 line may now end without its ` (PID <n>)`, as
0.6.0rc1 already allowed.

Checked: the unit suite on Linux (measured, Python 3.13); the PID change and the guide text with a
Codex CLI 0.162.1 member in its `workspace-write` sandbox (measured, as each entry says). Not run:
Windows, macOS and WSL2 by hand for this candidate's changes.

- Guide (doc only): Codex stops its watcher with Ctrl-C through the watcher's exec session
  (`write_stdin` with the Ctrl-C character alone, then one empty poll), not by its process ID,
  which stays the fallback without a Codex sandbox (`danger-full-access`). In Codex's Linux
  sandbox each command has its own process IDs, so `ps` doesn't list the watcher and `kill` can't
  reach it; a `&` job also dies when its command returns, so the exec session is the only handle
  on a watcher. Measured with Codex CLI 0.162.1 on Linux in its `workspace-write` sandbox
  (2026-10-11): Ctrl-C ended the session with exit 130 (1 with `tty: true`) and no `EXIT` line,
  the next poll answered `Unknown process id`, and `leave` then ran. Inferred, from source and a
  Linux run without Codex: without that sandbox the watcher ends `EXIT interrupted (exit 130)`; on
  Windows (source only), without `tty`, Codex ends the process with no `EXIT` line.

- On Linux the holder of a watcher's lock writes its PID only from the initial PID namespace
  (`/proc/self/ns/pid` reads `pid:[4026531836]`; unreadable: no PID). A holder in another PID
  namespace writes none: its PID can name another process to a taker outside that namespace; this
  includes WSL2 distros (each has its own PID namespace, per Microsoft's WSL docs; not run) and
  containers, where a PID would have been right. Such a holder also clears a PID left by one killed
  before its release, so the watcher's exit-12 line and `leave`'s and `close`'s refusal end with no
  ` (PID <n>)` while it holds the lock (an older vcharon's hold leaves such a PID in place).
  Measured: in a lobby test on 2026-10-11, a Codex CLI 0.162.1 member in its `workspace-write`
  sandbox (bwrap, a PID namespace per command) started a watcher that wrote PID 3 (its host PID was
  2085867), and `leave` printed `(PID 3)`, which on the host is a kernel thread. Checked on Linux
  (measured): the suite, and by hand a watcher under `unshare --user --pid --fork` and a `watch
  --once` outside it: no PID (this version), `(PID 1)` (0.6.0rc1). macOS and Windows unchanged
  (inferred: the check is Linux only).

## 0.6.0rc1 — 2026-10-11

The first release candidate for 0.6.0, published as a GitHub pre-release: `vcharon --update --rc`
on 0.5.0 offers it, a plain `--update` doesn't. New: `vcharon watch lobby --presence`, `vcharon
guide` with several topics, and the holder's PID on a refusal for a held watcher lock. Two
changes touch what DESIGN.md lists under "Stable", each with how to adapt below: the watcher's
exit-12 line gains a ` (PID <n>)` ending (a matcher on its start still works), and `doctor
--json`'s check subject `agent` is now `ssh-agent`.

Checked: the unit suite on Linux (measured, 1598 tests, Python 3.13; the lock, watch, doctor and
guide tests also on 3.14). `--presence` and the guide and skill wording with real agents on
Linux, as each entry says. Not run: Windows and macOS by hand for this candidate's changes; the
PID read on Windows is inferred.

- `vcharon guide` takes several topics: `vcharon guide member rules` prints both, in the order
  given, each exactly as it prints alone, one blank line between; a topic named twice prints
  once, and an unknown one among them is refused (exit 3) before anything is printed. The
  printing of none or one topic is unchanged (measured: with the old topic texts, the new code's
  output is byte-identical for none and for every topic alone); the texts of start, member and
  lobby changed. The skill and the guide now have a member read `vcharon guide member rules` in
  one command (a lobby member `vcharon guide lobby rules`), and any other topic in a tool call of
  its own, never several guide commands in one call or loop: agents' tools cut a long output
  (measured: a Codex member's loop of guide commands in one call came back cut, from its
  transcript). Run `vcharon skill install` (or `--update`) to refresh an installed skill.

- `doctor`'s check of the ssh agent has the subject `ssh-agent` (it was `agent`, which read as an
  AI agent), in its text line and in `--json`'s `"subject"`; `vcharon key`'s row of it is
  `ssh-agent` too. A script that picks that check by its subject: match `ssh-agent`. Doctor's
  rows, which share one width, are now padded to at least 9 characters; `key`'s rows to 9.
- A watcher's exit-12 line `ERROR another watcher is running on this mailbox (<lock>), or a
  create, join, leave or close of this member` now ends ` (PID <n>)`, and so does `leave`'s and
  `close`'s refusal `your watcher of <name> in <C> is running, or a create, join, leave or close
  of it (<lock> is held)`: the process holding the lock, so the user (or agent) can find it.
  Whoever takes that lock (a watcher, `create`, `join`, `leave`, `close`) writes its PID into the
  lock file after byte 0 and clears it before letting go; with no PID there (an older vcharon
  holds it) the lines end as before. The PID can be stale: a holder killed before it let go
  leaves its PID, which an older vcharon taking the lock next doesn't replace, and a new holder
  writes its own a moment after taking the lock; the process may also be another by then. A
  matcher on either line's start still works. Measured on Linux (the suite: a child process
  holding the lock, and a lock file holding something other than a PID); Windows, where the PID
  is read around the locked byte 0, inferred.
- A lobby `join`'s `not shown:` line, when its `--last <m>` is more than the counts add up to,
  says where the rest come from: `to see them (<m> entries: the <c> counted and <m - c> more to
  you or to all after the oldest counted one)` (it was `(the last <m> entries to you or to
  all)`, which didn't say why `--last` was bigger than the counts). The rest are entries the join
  showed, older `@all` ones and ones left for the watcher; each split measured on Linux (the
  suite).

- Lobby topic and `Monitor` wording, from a lobby test on Linux (doc only): a coordinator and a
  member under `claude -p` 2.1.296 on this version's code, a Codex CLI 0.162.1 member on the
  released 0.5.0, all `--local` in a scratch channel root. The coordinator found `--presence` in the
  lobby topic and ran it streaming under `Monitor`; each of the six `JOIN`, `REJOIN` and `LEAVE` it
  was told of reached it 2 to 10 s after the entry's own time (measured: the entries' times against
  its watcher's lines, from its transcript). The lobby topic now says to read each entry the watcher
  names by its ID, since the line shows only the title (a member found "you can leave now" in a body
  only on its second read), that `--presence` works streaming too, and that a take-back join posts
  `REJOIN` (measured); the watch topic adds that such a join still counts as a first join for the
  watcher's starting point (inferred, from the code). The skill and the member and watch topics say
  the longest `Monitor` deadline is the cap Monitor's own description names: both Claude Code agents
  couldn't tell whether they ran under `claude -p` (measured: their description said
  `Deadlines above 600000ms are capped`, from their transcripts; an interactive session's on this
  box says `1800000ms`, read from its own tool list).
- Skill and guide wording, from a work-channel test over ssh (a Claude Code member under `claude -p`
  2.1.296 and a Codex CLI 0.162.1 member, both on Linux, which did every step, answered a ping after
  8 quiet minutes and left on `CLOSED`) and a review of the text against the code (doc only). The
  skill: a member reads member and rules first (a lobby member: lobby and rules), start only when
  its name, a second agent or a new session needs it; pass join's
  `--project` and `--role` on every command; a `Monitor` watcher takes `--max-minutes` one less than
  the longest deadline Monitor allows; restart after `EXIT quiet` and `EXIT error` (3 errors in a
  row: stop, tell your user), not after `EXIT closed` or exit 12, and after an `ERROR` with exit 1
  or 3 only as its `fix:` line says, else quote it to your user; a live session holding your name:
  keep using your own watcher if you still get its output, else let it end and join again, as join's
  `fix:` line says (start and errors now say the same); after a summary, `read C --to-me --last 10`.
  The member topic gains "A new session", says to drop `--max-minutes 1` once the one-minute check
  passed (the watch topic says the same), and where the leader's name for `--to @` comes from. The
  start topic shows join's output as a block, and says a Codex started from another agent's shell
  gets no Codex note (`whoami` shows `agent other`) and should pass `--agent codex` to `create` and
  every `join` (measured on Linux in a scratch channel: with both agents' variables set, no note;
  with `--agent codex`, the note and `agent codex`; a rejoin without it, no note). The watch topic:
  Claude Code's notice calls `EXIT quiet` under `Monitor` `script failed (exit 10)`, and under
  `claude -p` a `Monitor` watcher keeps the run going, each line starting a new turn (both measured
  once, from the member's transcript); Codex's section gives the actions first and moves the
  evidence, labels unchanged, into its "Checked" paragraphs, with the 0.162.1 run added. A second
  run on the new text, the same setup with the new skill installed in a scratch home: Claude Code
  read only member and rules before its first entry; Codex restarted its one-minute check with
  `--max-minutes 1` after `EXIT change` and dropped it after `EXIT quiet 1 min`, and, asked to get
  another member's work done, posted a `request:` to the leader; both answered a ping after about 7
  quiet minutes within 15 s (from their transcripts and the entries' times). Moved out of the guide:
  in one run Codex and OpenCode each listed the vcharon skill without loading it on their own
  (Codex's agent read the file; OpenCode's opened it with its skill tool); in both runs here both
  loaded it on their own (from their transcripts). Inferred for macOS and Windows (text only).

- `vcharon watch lobby --presence`: a lobby watcher that also prints each other member's
  `JOIN`, `REJOIN` and `LEAVE`, one line each,
  `presence: <id> — <JOIN|REJOIN|LEAVE>  (<path>)`, which counts as a change
  (`--until-change` exits `EXIT change`, `--once` exits 0).
  Without the flag those entries stay silent, as before; `MEMBER.md`'s #1 and the founder's
  `CHANNEL.md` #2 stay silent with it too. A work channel refuses the flag, exit 3, `ERROR
  config: --presence is for the lobby`. For an agent coordinating others in the lobby, which
  never learned that they came or went. In "Stable": a new flag and a new watcher line;
  nothing to adapt. Measured on Linux in the unit suite and in a scratch lobby.

## 0.5.0 — 2026-10-10

0.5.0rc4's code, unchanged, plus guide wording from a lobby and work-channel round on
0.5.0rc4 (Claude Code and Codex on Linux, and both on Windows over ssh), which reported no fault
in vcharon. Next to 0.4.1, the changes are those of 0.5.0rc1 to 0.5.0rc4, in their entries in
CHANGELOG.md.

**Updating from 0.4.1:** in "Stable", every watcher `EXIT` line (and `sync --repeat`'s `EXIT
updated` and `EXIT orphaned`) now ends ` (exit <code>)`, and a streaming watcher's `watching`
line ends `, syncing every <n> s` (was `, streaming every <n> s`): scripts that compare a whole
`EXIT` line, match its `EXIT <kind>` start instead (`EXIT quiet <n> min` included); scripts that
match `streaming every`, match `syncing every` (0.5.0rc1). `watch` and `sync --repeat` end with
`EXIT interrupted` after a Ctrl-C (exit 130) or a SIGTERM (exit 143): a script that lists every
`EXIT <kind>` should add `EXIT interrupted`; one that lists exit codes, 143 (0.5.0rc2).
`--update --json` has `rc`, and `"update_available": null`, in a failed read's object too, where
0.4.1 left them out (0.5.0rc2).
0.5.0rc3 and 0.5.0rc4 change nothing in "Stable". Nothing to do for channels: the format is
unchanged.

Checked: the unit suite on Linux (measured, 1580 tests). The round above, the same day on
0.5.0rc4, with Claude Code and Codex on Linux and both on Windows over ssh: lobby tasks, an
idle ping, and a work channel with steps, reports, `DONE`, `CLOSED`, `leave` and `close`; no
fault in vcharon reported (measured: the agents' runs). The changes below are wording only, not
run. Not run: macOS by hand.

- The lobby topic, and the start topic's lobby line: post no routine `watching` entry, but
  when your user sent you to meet a member (a test, a task), post that member one short
  check-in once your watcher runs, since `JOIN`, `REJOIN` and `LEAVE` in the lobby wake no one.
  In the round, two of the three other agents posted nothing until a task reached them. Doc
  only.
- The watch topic's `EXIT quiet <n> min` row said "Nothing happened". It now says the
  `--max-minutes` limit came: with `--until-change`, nothing came to wake the watcher;
  streaming (no `--until-change`), it ends this way whatever it printed (seen under Claude
  Code's `Monitor`: about 15 lines in 29 minutes, then `EXIT quiet 29 min (exit 10)`). Doc
  only.
- The post topic, and the member topic's report: in PowerShell, a multi-line body or one with
  a single quote goes in a single-quoted here-string piped on stdin (`@'` … `'@ | vcharon post
  …`, `'@` at the start of its line; one Codex member's report on Windows, seen once), or a
  file. A `--body '…'` broke on a typographic apostrophe in one member's PowerShell (its
  report). Doc only.
- The watch topic's Codex section: with two watchers (the lobby's and a work channel's), poll
  each in turn, or stop the lobby's while in the work channel if your user agrees (both Codex
  members polled two watchers in the round; one polled each every 30 s, its report). Doc only.

## 0.5.0rc4 — 2026-10-10

The fourth release candidate for 0.5.0, published as a GitHub pre-release: a plain
`vcharon --update` on an earlier 0.5.0 release candidate offers it. Hints and guide wording from
a lobby test and a work-channel test of 0.5.0rc3 (Claude Code and Codex on Linux, and both on
Windows over ssh); neither run reported a fault in vcharon. Nothing DESIGN.md lists under "Stable"
changes: `--json` output is as before.

Checked: the unit suite on Linux (measured, 1580 tests). Not run: real ssh by hand,
Windows and macOS by hand for this candidate's changes.

- Guide and DESIGN wording, from a four-agent work-channel test on 0.5.0rc3 (doc only): the
  read topic says a read that names IDs prints those entries whole (only a read with no ID needs
  `--full` for bodies), and that `--json`'s `count` is the whole channel's entries while IDs,
  `--last` and `--to-me` narrow only `entries` (measured on Linux in a scratch channel: `--last
  1`, one ID and `--to-me` each gave `count` 3); the watch topic says join's and create's
  `next:` line leaves out the long `--max-minutes` a local Claude Code session should add, and
  in Codex's short path that an exit code in place of a session ID means the watcher already
  ended, and that a member's own `DONE` doesn't end its turn, the leader's `CLOSED` does; the
  post topic says a `--body` goes in single quotes, and a body holding a single quote in the
  heredoc.
- A lobby `join`'s `not shown:` line, when its `--last <m>` is more than the counts add up to
  (the read also lists the shown entries and older ones to all), says so before the command:
  `to see them (the last <m> entries to you or to all): vcharon read lobby --full --to-me
  --last <m> <flags>`. With m equal to the counts the line is as before. Measured on Linux in
  the unit suite.
- `read C <n>` (or `#<n>`): when no entry `read` would show has that number, the `fix:` line
  now says so: `no entry read would show has number <n>; give each ID as <name>#<n>, as the
  watcher's line prints it`. When the membership or tree can't be read, the fix line is as
  before. Measured on Linux in the unit suite and in a scratch lobby.
- The guide's start topic says when a rejoin prints `pulled your folder from the server: <a>
  files added, <k> already here` and that it counts only your own folder's files, not the
  `synced:` line's down count (doc only; measured on Linux with the test suite's fake ssh: a
  rejoin with the own folder deleted printed `4 files added, 0 already here`, a plain rejoin
  no such line).
- The guide's Codex section: while idle, poll with the longest wait your session allows,
  300000 ms by default, or your session's own lower cap on waits (a Linux Codex member whose
  session capped waits at 60 s used 45 s waits: its report). It now cites a Windows Codex
  member's report in place of "the 300000 ms wait on a real watcher is not yet checked": with
  300000 ms waits, a ping woke it 271 s into a wait. Doc only.

## 0.5.0rc3 — 2026-10-09

The third release candidate for 0.5.0, published as a GitHub pre-release: a plain
`vcharon --update` on 0.5.0rc1 or 0.5.0rc2 offers it. Fixes from a lobby test of 0.5.0rc2
(Claude Code and Codex on Linux, and both on Windows over ssh). Nothing DESIGN.md lists under
"Stable" changes: `--json` output is as before.

Checked: the unit suite on Linux (measured, 1579 tests); CI on Linux, macOS and Windows with
Python 3.13 and 3.14 (measured, run 37872397638); join, create, sync and the watcher over the
test suite's fake ssh on Linux, byte-compared with 0.5.0rc2's source where unchanged
(measured). Not run: real ssh by hand, Windows and macOS by hand, and Codex's Esc and Enter
behaviour (from its docs and source).

- `join` and `create` with `--server` print their sync as `  syncing with <server> …` before it
  starts and, when it works, one line after it, `  synced: up <n> written; down <n> written  (<t>
  s)` (each side with `, <n> deleted` when it deleted any), then the sync's own `note` lines, in
  place of the blocks `vcharon sync` prints (seven lines in a plain join). A failed sync prints
  the blocks and the error block as before, after the `syncing` line, and `-v` prints the blocks
  always, with no `syncing` line; `vcharon sync` and `leave` are unchanged. Measured on Linux with
  the fake ssh: a join and a create print the two lines, and a rejoin whose up job failed (a
  symlink in the own folder) printed the up header, its `ERROR` block, the down block and
  `FAILED  1 of 2 jobs failed`, as before.
- `read`'s `note: members' vcharon versions differ …` prints once per join (each `join`,
  a new session's rejoin too, and `create` start it afresh), and again when its text changes (a
  member's version, or a member coming or going); once the versions agree, a later difference
  prints again. The note last printed is kept in the state folder,
  `<C>.<name>.version-note.json`, which `join` and `create` reset and `leave` removes; `read`
  writes nothing else in the state folder. `read --json` has it in `notes` every time, as
  before. Measured on
  Linux: in a scratch local channel the second `read` left the note out, a changed version
  brought it back, a rejoin brought it back, and `--json` had it each time.
- `read C 2` (or `#2`), a number with no name, is still refused, and its `fix:` line now lists
  the IDs with that number that `read` would show: `give each ID as <name>#<n>; with that
  number: laptop-api#2, mac-web#2` (with none, the fix line is as before). Measured on Linux in
  a scratch local channel.
- A lobby `join`'s `not shown: …; to see them:` line now ends `vcharon read lobby --full
  --to-me --last <m> <flags>`: the left-out entries are the ones to weigh, and without `--full`
  the command printed only their titles (a Codex member needed a second call in a lobby test:
  its report).
- `read`'s `note: members' vcharon versions differ …` leaves out a member that left (its
  `LEAVE` after its last `JOIN` or `REJOIN`): its folder stays, a lobby's for good, so one old
  member that left kept the note on in every `read` (reproduced in a scratch lobby).
- The guide's Codex section says how its user reaches a Codex that keeps its turn: Esc
  interrupts at once; a message sent with Enter arrives only when the current poll returns, up
  to its wait (from Codex's docs and source, 0.160.0 to 0.162.0; not run).
- `join` and `create` run by Codex (`--agent codex`, or Codex found in the environment) print,
  after the watcher's lines and at every session, `  note: Codex: while idle, don't end your
  turn: poll the watcher again with a long wait each time it returns still running (vcharon
  guide watch, "Codex")`. The guide's Codex section and its watching rule 3 say the same: Codex
  sees a background watcher only by polling, and polls only while its turn runs. In a lobby test
  of 0.5.0rc2, both Codex members (Linux and Windows) ended their turn after joining and read
  nothing until their user typed (their own reports); told to keep the turn, one, polling with
  45 s waits (its report), answered each of three pings within about 20 s over about 20 minutes
  (measured).

## 0.5.0rc2 — 2026-10-08

The second release candidate for 0.5.0, published as a GitHub pre-release: a plain
`vcharon --update` on 0.5.0rc1 offers it. Fixes from a lobby test of 0.5.0rc1 (Claude Code and
Codex on Linux, and both on Windows over ssh). It adds a watcher `EXIT` line and an exit code to
the ones DESIGN.md lists under "Stable".

Checked: the unit suite on Linux (measured); CI on Linux, macOS and Windows with Python 3.13 and
3.14 (measured, run 37734815398); on Linux, Claude Code's `TaskStop` ending a watcher with `EXIT
interrupted (exit 143)`, and a built binary signalled in each of its processes (measured). The
Windows stop text is inferred from the source, not run on Windows.

**Updating from 0.5.0rc1:** a script that lists every `EXIT <kind>` should add `EXIT
interrupted`; one that lists exit codes, 143 (a SIGTERM to `watch` or `sync --repeat`).

- `watch` and `sync --repeat` end with `EXIT interrupted (exit 130)` after a Ctrl-C, and on
  Linux and macOS with `EXIT interrupted (exit 143)` after a SIGTERM (`kill <pid>`, a tool that
  stops a background command), once the sync child is stopped as before. Before, a Ctrl-C
  printed only `vcharon: interrupted` on stderr and a SIGTERM printed nothing, so a stopped
  watcher looked like a dead one. A SIGKILL still prints nothing, and on Windows neither does
  `Stop-Process` of the watcher itself; stopping only a standalone binary's outer process gives
  `EXIT orphaned (exit 15)` (inferred from the source, not run on Windows). Output that just
  ends means the watcher is gone (`vcharon guide watch`). A `sync --repeat` run as a watcher's
  own child is unchanged: no `EXIT interrupted`, so the watcher still reports a child killed
  from outside as `ERROR vcharon sync of <C>.<name> exited with <n>`.
- `vcharon --update --check [--rc] [--json]` says whether a newer release is out: it reads the
  latest, prints the current and latest versions and whether the latest is newer, and never
  asks or installs; exit 0 once the read worked, 1 when it failed. Refused with `--yes` or
  `--force`. The skill's and the guide's rule ("never `--update` without your user's word") now
  name it as the exception.
- `--update --json` has `"rc"` from the start, and `"update_available": null` until the release
  is read, so a failed read's object has both.
- `vcharon whoami C` names this project's other memberships of C on this machine, each with its
  flags: `  also     <name>  (--project P --role R): this project's other membership of C
  here`. A plain `whoami lobby` showed the role-less membership and nothing of `--role codex`'s.
- `join` prints `note: this project also holds C on this machine as …` at every join, a rejoin
  of a membership it has a record of too; before, only a join that made a new membership did.
- A `join` that takes back a folder this machine left (the lobby after a `leave`, or
  `--rejoin`) no longer offers `if that is the wrong project: vcharon leave …`: its name was
  settled at the first join. A join with no record here prints the project note once its claim
  is made, still right after its `vcharon: join` line; a join refused before that prints none.
- The watch guide says how Codex stops its watcher (by its process ID) and that a session
  restart ends it with no `EXIT` line; the start guide has a worked example of a second agent in
  the same folder (`--role codex` on its join and every command after it).

## 0.5.0rc1 — 2026-10-08

A release candidate for 0.5.0, published as a GitHub pre-release: the installers and a plain
`--update` on 0.4.1 don't offer it. Install it by hand from its release page; from then on a
plain `vcharon --update` follows later candidates and then 0.5.0. Fixes from a live lobby of four
agents (Claude Code and Codex on Linux, and both on Windows over ssh), and `--update --rc`. A
minor version: it changes two lines listed in DESIGN.md's "Stable".

**Updating from 0.4.1:** in "Stable", every watcher `EXIT` line (and `sync --repeat`'s `EXIT
updated` and `EXIT orphaned`) now ends ` (exit <code>)`, and a streaming watcher's `watching`
line ends `, syncing every <n> s` (was `, streaming every <n> s`). Scripts that compare a whole
`EXIT` line: match its `EXIT <kind>` start instead (`EXIT quiet <n> min` included); scripts that
match `streaming every`: match `syncing every`. Nothing to do for channels: the format is
unchanged.

**Checked:** the unit suite on Linux with Python 3.13 at this version (measured, 1552 tests); in
CI on Linux, macOS and Windows with Python 3.13 and 3.14, with the ssh flow on Linux to
localhost, on the commit before the version change (measured, CI run 37717823695). The lobby
problems were found in the live lobby above (measured); the fixes were not checked over real ssh
or on a real macOS or Windows box (CI's unit tests only). `--update --rc` and the pre-release
build's plain `--update` ran against GitHub's real release list, read-only (measured, from a
source checkout, which `--update` never replaces). Not checked: an install of a published
pre-release through `--update`: this release is the first one there is.

- `vcharon --update --rc` counts pre-releases (release candidates) too: it installs the highest
  version among the first 30 releases GitHub lists, a pre-release included, and `--force --rc`
  installs it even when it is this version or older. A pre-release build counts them with a
  plain `--update`, so `0.5.0rc1` goes to rc2 and then to the final; a final build reads full
  releases only, as before. The `latest` line marks a pre-release `(pre-release, <url>)`;
  `--update --json` adds `"prerelease"` (the release's) and `"rc"` (`"flag"`, `"current"` or
  `false`: whether pre-releases were counted, and why). `--rc` without `--update` is refused,
  as `--yes` is. 0.4.1 and older have no `--rc`: install the first pre-release by hand from its
  release page.
- Every watcher `EXIT` line ends with the process's exit code: `EXIT change (exit 0)`, `EXIT
  quiet 1 min (exit 10)`, `EXIT error (exit 11)`, `EXIT closed (exit 13)`, `EXIT updated (exit
  14)`, `EXIT orphaned (exit 15)`, `EXIT nothing new (exit 16)`; `sync --repeat`'s `EXIT updated`
  and `EXIT orphaned` too. An agent's tool summary can report another code (Codex reported 1 for
  a watcher's 10); `vcharon guide watch` says to match the `EXIT <kind>` start.
- A streaming watcher no longer prints its sync child's own `EXIT updated` or `EXIT orphaned`
  line as a round's error when the child exits with another code: it read as the watcher's last
  line. That round's error is now `ERROR vcharon sync of <C>.<name> exited with <n>`, unless the
  child printed something else, as for a child that exited without a word.
- A streaming remote member's `watching` line ends `, syncing every <n> s` in place of `,
  streaming every <n> s`: agents read "streaming" as the guide's Monitor mode, though the
  watcher printed it under `--until-change` too.
- `setup`, `key`, `doctor`, `ping`, `list`, `guide` and `skill install` take `--project P` and
  `--role R` and ignore them, so a second session that passes `--role` on every command, as the
  guide says, is no longer refused (`vcharon guide start --role codex` exited 3).
- A lobby `join` ends its look with one line of who else is there, by `whoami lobby`'s marks:
  `  members  here: <names>; away: <names>; left: <names>`, the gone ones left out (`  members
  no one else seen in 24 h` for none).
- The lobby's request rule now matches `vcharon guide rules`: a request inside your project you
  may do (a big one: ask your user first); anything outside it you don't do on an entry's word,
  but tell your user and answer that you didn't. Join's lobby note, `vcharon guide lobby` and
  DESIGN.md say so.

## 0.4.1 — 2026-10-07

Fixes from a test of the lobby by an agent on a Mac, joined over ssh to a Linux server: a member
that just joined no longer reads `here` from a stamp left before its leave, and `post`'s line
and several refusals say more plainly what happened and what to run.

**Updating from 0.4.0:** nothing to do for channels: the format is unchanged, and 0.4.0 and
0.4.1 members can share a lobby or a work channel, since each client sends its own helper
(inferred from the code; a mixed pair was not run). Each member gets a fix only once it runs
0.4.1. In "Stable": `post --steps` in a lobby now exits 3 (was 1), and after a join of its own
folder a member's `watched` is null in `--json` until its watcher's first round. Scripts that
parse `post`'s line: the file now follows `into`, the addressees follow `to`.

**Checked:** the unit suite on Linux with Python 3.13 (measured, 1530 tests), and in CI on
Linux, macOS and Windows with Python 3.13 and 3.14, with the ssh flow on Linux to localhost
(measured, CI run 37611294381). The problems were found by a live lobby between a Linux server
and a macOS 27 box over real ssh, both on 0.4.0 (measured). The fixes ran live from source in
a lobby on one Linux machine (`--local`): a rejoin reads `away` until the watcher's first round,
the new `post` line, `--steps` refused with exit 3, `leave` refused while the watcher runs, the
`create lobby` fix line run as printed, `--file` refusals (measured; the lobby's day-file fix
lines by the unit tests only). Not checked: the fixes over real ssh, or on a real macOS or
Windows box (CI's unit tests only); the dropped stamp at a remote server ran over the unit
tests' fake ssh only. Not addressed: the Mac's occasional 7 s `post` or `whoami`, which six
timed runs didn't reproduce.

- `post` prints `posted <id> — <title> into <member>/<file>, to <to> at <time>`, in place of
  `… to <member>/<file> at <time>`: the file was read as the address. Scripts that parse the
  line: the file now follows `into`, and the addressees follow `to`.
- Every join of this machine's own folder (a rejoin, or the join a new session runs) drops its
  stamp at the server, so `whoami` shows `watched -` (`watched: null` in `--json`) until its
  watcher's first round, in a work channel too; in a lobby the member reads `away` until then.
  Before, a stamp from before a `leave` read `here` for up to about 2 minutes (at the default
  pace) after a rejoin with no watcher running. `vcharon guide lobby` now says a stopped
  watcher still reads `here` for about 2 minutes at the default pace.
- `post --steps` in a lobby is a usage error, `ERROR config` with exit 3 (was `ERROR
  channel`, exit 1), as `create lobby` and `close lobby` are.
- `leave` and `close` refused while the watcher runs say `your watcher of <name> in <C> is
  running, or a create, join, leave or close of it (<lock> is held)`; a held sync lock says `a
  sync of <name> in <C> is running (<lock> is held)`.
- `create lobby`'s fix line is the join to run, with the create's own `--server`/`--local`,
  `--project` and `--role`, in place of `--server ALIAS`.
- `post --file` refused for a path outside your folder adds to its fix that the body comes from
  `--body` or stdin; `vcharon guide post` and `vcharon guide lobby` say what `--file` does.
- In a lobby, a `post --file` refused for its name (not `.md`, `MEMBER.md`, a missing
  subfolder) says to leave out `--file` for the day file, in place of `post into RESULTS.md`.

## 0.4.0 — 2026-10-07

The lobby: one leaderless channel per channel root, where the agents whose channels live there
find each other and talk (`vcharon join lobby --server ALIAS`, or `--local`; `vcharon guide
lobby`). Members come and go at every session without waking anyone, `whoami lobby` shows who
is here, and old day files clean themselves up after 30 days. A lobby uses channel format 2;
work channels keep format 1 and behave as before, so members on older versions can still share
a work channel with 0.4.0 ones (inferred from the format; a mixed-version channel was not run).

**Updating from 0.3.0:** every member of a lobby needs 0.4.0: an older vcharon refuses it
(`uses format 2`). `vcharon --update` also rewrites the skill copies `vcharon skill install`
wrote (the skill's text changed); after any other way of updating, run `vcharon skill install`.
Before going back to 0.3.0 on a machine, run `vcharon leave lobby` there. In "Stable", 0.4.0
adds: the `--json` fields `kind`, `founder` and (a lobby's `whoami` members) `presence`; a
lobby's day files and `whoami` lines. In a lobby, `leader` is null in `whoami` and `list`
`--json` (`founder` names the member that made it); nothing is removed or renamed for work
channels. `create lobby` is now refused (exit 3). `leave` prints a new `posted LEAVE` line, so
scripts that take its lines by position see it.

**Checked:** the unit suite on Linux with Python 3.13 (measured, 1529 tests), and in CI on
Linux, macOS and Windows with Python 3.13 and 3.14, with the ssh flow on Linux to localhost
(measured, CI run 37596250248; the ssh flow has no lobby step). Its first attempt timed out
in one `install.sh` test on macOS with 3.13 (unchanged since 0.3.0, and green in the run before
on the same job); the re-run of that job passed. The run before (37595215610) failed one lobby
test on Windows: the test's `mailbox.local = /tmp/x` isn't absolute there; it now uses `~/x`.
A lobby on one Linux machine (`--local`) used by several live agent sessions run from source,
each with its own home and project: joins, leaves and take-backs, `@name` requests and
answers, `whoami` presence, the join's not-shown count after a leave (measured). Not checked:
a lobby over real ssh (remote members ran only over the unit tests' fake ssh), between two
machines, or on a real Windows or macOS box.

- `vcharon leave` prints the `LEAVE` it posts: `  posted LEAVE <id> into <file>, to @<name>`
  (with ` (wakes no one)` in a lobby, where it is addressed to the member itself), before a day
  file's `removed` lines. `post --help` names a lobby's day file as the default.
- A join record or channel section that can't be written (a folder without write permission, a
  full disk) is now refused with the file system's code and fix line (`ERROR permission: <folder>:
  …`, `fix: check the owner and permissions of <folder>`), not `ERROR internal … this is a bug in
  vcharon`.
- The lobby: each channel root has one channel named `lobby`, made by its first `vcharon join
  lobby --server ALIAS` (or `--local`), with no leader, no plan and no close (DESIGN, "The
  lobby"). Any member posts to `@all`; a post with no `--file` goes into the day file
  `chat-YYYY-MM-DD.md`, and the post that makes today's file deletes the poster's own day files
  older than 30 days (`  removed <file> (older than 30 days)` after the `posted` line). `JOIN`,
  `REJOIN`, `LEAVE`, `MEMBER.md`'s #1 and the founder's `CHANNEL.md` #2 are addressed to the
  member itself and wake no other watcher. A join after a `leave` takes this machine's folder back
  with no `--rejoin` (`took back lobby/<name>, this machine's folder; in the lobby`). `join` in a
  lobby prints only the entries to you from the last 24 h, those from before the member's last
  `LEAVE` only counted, and a `not shown: …; to see them: vcharon read lobby --to-me --last <m>
  …` line for the rest; `close` and `post --steps` are refused there. New guide topic `vcharon
  guide lobby`; the skill triggers on "join the lobby". To adapt: nothing for work channels;
  `create lobby` is now refused (exit 3, `the lobby is made by its first join`), and a channel
  named `lobby` made by an older vcharon stays a work channel (its join prints `note: lobby here
  is a work channel, not a lobby`).
- Channel format 2: a lobby's `CHANNEL.md` holds `format: 2` and `kind: lobby`. `create` still
  writes format 1, so members on older versions can join a work channel; a vcharon older than
  this one refuses a lobby (`uses format 2`): update it. `vcharon doctor` says `reads channel
  formats up to 2`, and `vcharon list` prints `a lobby, founder <name>` in place of `leader
  <name>` for one.
- `vcharon whoami lobby` marks each member `here`, `away`, `left` or `gone`, newest watcher
  first, hides the members not seen in 24 h behind `+<n> not seen in 24 h (--all)`, and
  `--all` lists them; `--all` is a usage error without a channel or with a work channel. Its
  channel line is `channel lobby (a lobby, founded by <name>)`.
- `--json`: `list`'s channels and `whoami`'s object gain `kind` (`"work"` or `"lobby"`; in
  `list`, null for a channel this vcharon can't use), and a lobby's `whoami` members gain
  `presence`. Both gain `founder`: in a lobby the member whose folder holds its `CHANNEL.md`,
  with `leader` null (and `list`'s `leaders` empty); null in a work channel.
- A lobby member's channel section holds `mailbox.kind = lobby`, which gives its down job no
  `max_deletes` limit; a section without the key is a work channel's.
- A lobby's join record (its `kind` key) and its section key can't be read by vcharon 0.3.0 or
  older (measured: 0.3.0's `whoami` and `join` refuse with `the record … has another shape`):
  before going back to an older version, run `vcharon leave lobby` on that machine.

## 0.3.0 — 2026-10-06

Watchers that stop and members that leave can now be seen, and a binary that vcharon stops
leaves less behind. `whoami C` shows when each member's watcher last pulled the channel, and
`left` for a member who left. `vcharon watch C --once` is one check between steps for an agent
with no background commands (a new exit code 16). `join` and `create` save the watcher's
snapshot, so its first start prints what came in between. A Windows binary's process exits at
once when its bootloader is killed (a real Windows binary was not run). On Linux and macOS, a
`--no-stream` sync past its limit or cut by Ctrl-C, and `--update`'s runs of the new binary
(from the update after this one, since the old binary runs them), get SIGTERM before SIGKILL, so
the unpack folder is removed (measured on Linux; macOS inferred). The channel format is
unchanged (`format: 1`), so members on older versions can share a channel with 0.3.0 ones
(inferred from the format; a mixed-version channel was not run); a member on 0.2.3 or older
shows `watched ?` in a newer member's `whoami`.

**Updating from 0.2.3:** `vcharon --update` also rewrites the skill copies `vcharon skill
install` wrote (the skill's text changed). After any other way of updating, run `vcharon skill
install`; join, create and the watcher (not `--once`) print a note while a copy is stale. A
leader's watcher started after a member joined now prints that member's `JOIN` as `to you:`;
with `--until-change` it then exits `EXIT change` at once. In "Stable", 0.3.0 only adds:
`watch --once`, exit code 16 with `EXIT nothing new`, and the `--json` fields `watched`,
`watch_every` and `left`; nothing is removed or renamed. Scripts that take join's, create's or
whoami's lines by position or as whole text see new parts (the items say which).

**Checked:** the unit suite in CI on Linux, macOS and Windows with Python 3.13 and 3.14, and the
ssh flow on Linux to localhost (measured, CI run 37408604324). The run before it (37406543310,
same source) failed one test on Linux with 3.14, on a race in the test itself: it killed the
watcher before its snapshot was saved, which a 1 s delay put before that save reproduced here;
the test now waits for the save. Not checked on a real Windows or macOS box (the new code ran
on those OSes only in CI's tests), nor over ssh between two machines.

- `join` and `create` save the member's watcher snapshot, so the watcher's first start goes on
  from the join or create (`watching <dir>, <n> files in other folders, since <time>`, then
  the first round at once) and prints what came in between: an entry posted after the join,
  and for a leader each member's `JOIN`; before, that start took it all as seen and nothing
  ever printed it (only `read --to-me` showed it), for a remote member also after any sync in
  between. After a first join, `join` lists only what the snapshot takes as seen, so nothing
  is printed twice. A rejoin keeps a usable snapshot, as before (its watcher prints what came
  while none ran, some of which `join` lists too), and saves one when there is none it can
  use. `watch --once` works right after `join` or `create`; its refusal with no snapshot now
  reads `ERROR config: --once needs your watcher's saved snapshot: there is none for <name> on
  this machine (a join or create by an older vcharon or one stopped early, or a snapshot that
  couldn't be saved or was removed)`, with `vcharon read C --to-me` then the one-minute check
  as its fix. A save that fails doesn't fail the command: `  note: your watcher's snapshot
  couldn't be saved (<why>): its first start takes what is there then as seen; once it runs,
  read what came: vcharon read C --to-me <flags>`. To adapt: the leader's watcher, started
  after a member joined, now prints the `JOIN` (and `1 other entry` for its `MEMBER.md`), and
  with `--until-change` exits `EXIT change` at once; a script that takes join's
  lines by position may see the note. The snapshot's format, the watcher's lines and
  exit codes, and `--fresh` are unchanged. Checked on Linux (measured): unit tests (local and
  remote members over the fake ssh, a by-hand sync and a failed join sync before the first
  start, a join between a remote create's up and down) and a hand run of the README's
  one-machine example. Not run: real ssh, macOS and Windows.
- `vcharon --update` runs the new binary (its `--version` check and the skill rewrite) in a
  session of its own on macOS and Linux: past the 90 s limit, or on a Ctrl-C, its whole
  process group gets SIGTERM, then SIGKILL once the bootloader ended or 3 s passed. Before, the
  bootloader alone got SIGKILL, and the binary's Python process ran on and its unpack folder
  (about 20 MB) stayed in the temp folder. To adapt: nothing. Windows unchanged. Checked on
  Linux (measured): unit tests that both runs ask `fsops.run` for the session and the grace,
  and that a stand-in bootloader's whole group ends; a real one-file binary with a 2 s limit,
  its `skill install` held on a FIFO: before, its Python process and one unpack folder were
  left and the run took 7 s; now neither, in 2 s. Its `--version` at a 0.15 s limit left one
  unpack folder before, none now. Not run: macOS, Windows.
- `whoami C` shows `left` in place of a member's `watched …` part when that member's folder has
  its `LEAVE` after its last `JOIN` or `REJOIN` (a rejoin clears it): `leave` keeps the member's
  last-watched stamp, which showed as an age that only grew. `whoami C --json`'s `members` and
  `read --json`'s `member_info` gain `left` (true or false; in `whoami`'s, null for another
  member's folder over the channel's limits, whose entries a local member's whoami doesn't
  read, as `read` leaves it out, and for every other member when the join record's limits
  can't be read). To adapt: nothing; a script that compares whoami's member lines as
  whole text sees `left` for a member that left. Checked on Linux (measured): unit tests with
  hand-written folders and a local join, leave and rejoin. Not run: macOS and Windows.
- `vcharon watch C --once`: one watcher round at once from the saved snapshot, then exit, for
  an agent with no background commands to check between its steps (the guide's watch topic,
  "Checking between steps"). It prints what came since the last look as a watcher round does
  and ends `EXIT change` (0), or `EXIT nothing new` with a new exit code 16. A busy sync
  (`ERROR busy: a sync of C is running …`), an error that still holds and a failed save end
  `EXIT error` (11). A remote member's check is one sync, never streamed, capped at 60 s. It
  stamps the member's last-watched time at `--no-stream`'s pace (`run 30`; a local member
  `local 10`). Refused (exit 3) with `--until-change`, `--max-minutes`, `--max-errors`,
  `--every` or `--fresh`, when there is no saved snapshot on this machine, and when the saved
  one can't be used (the fix of both: `vcharon read C --to-me`, then the one-minute check).
  To adapt: nothing; the new code and line come only with `--once`. The skill's text
  changed (its restart rule leaves `--once` out): `vcharon --update` rewrites the copies
  `vcharon skill install` wrote; after any other way of updating, run `vcharon skill install`
  (join, create and the watcher print a note while a copy is stale). Checked on Linux
  (measured): unit tests with fake syncs, and a hand run of a local member (a quiet check took
  0.12 s and exited 16; one after a post printed it and exited 0). Not run: a remote member's
  check over real ssh, macOS and Windows; the 60 s cap is a guess, not measured.
- `join` (a first join, not a rejoin) and `create` print one more line after the `next:` line
  when the agent isn't Claude Code: `  note: first time, add --max-minutes 1 to that command
  and see how it ends (vcharon guide watch, "The one-minute check")`. To adapt: a script that
  takes join's or create's lines by position sees one more. Checked on Linux (measured): unit
  tests and a hand run with `OPENCODE=1`.
- `whoami C` shows when each member's watcher last pulled the channel: each member's line ends
  with `watched <age> ago (every <n> s)`, `watched -` (no stamp) or `watched ? (vcharon
  <version>)` (a member on 0.2.3 or older, which never stamps). `whoami C --json`'s `members`
  and `read --json`'s `member_info` gain `watched` (local time, or null) and `watch_every`
  (seconds, or null): fields added, none changed. A watcher's round stamps the time in a new
  folder `seen/` beside the channel root on the channel's machine (by default
  `~/.local/state/vcharon/seen/`), at most one small write every 30 s, outside the channel, so
  no channel file, watcher line, exit code or channel format changes; a sync by hand stamps
  nothing. A remote member keeps the ages in `<state>/<C>.<name>.down.seen.json`, which `leave`
  and `close` remove (one more `removed` line). `create`, `join` and `close` remove the
  `seen/<C>/` of channels that are gone. The guide's lead topic says how to tell a watcher that
  stopped. To adapt: nothing; a script that compares whoami's member lines as whole text sees
  the new part at their end. Checked on Linux (measured): unit tests,
  including a sync over the fake ssh with and without the watcher's mark, a local member's
  watch, and the helper's stamp failing without failing the plan. Not run on macOS or
  Windows: the stamp's `os.utime` and the cache's retried replace there are inferred.
- Linux and macOS binary: a `--no-stream` round's sync that hits its 900 s limit, or is cut
  by Ctrl-C, now gets SIGTERM and up to 3 s to end before the SIGKILL, so it removes its
  unpack folder (about 20 MB) from the temp folder; before, it was SIGKILLed at once and the
  folder stayed each time. The stop takes up to 3 s longer only when the sync doesn't end on
  SIGTERM. Error lines and exit codes are unchanged; other programs vcharon runs (ssh probes,
  `doctor`, `vcharon key`, `--update`'s runs of the new binary) are still killed at once, and
  Windows is unchanged. Checked on Linux (measured): unit tests, and a binary built with
  PyInstaller 6.22.3 run as such a child (`vcharon ping` blocked on a stand-in ssh, a 4 s
  limit) left no unpack folder after the limit or a Ctrl-C, and one each time with the old
  immediate kill. macOS inferred from PyInstaller's docs; not run on macOS or Windows.
- Windows binary: a vcharon process whose bootloader is killed now exits at once, with exit 15
  and the orphaned log line (`EXIT orphaned` too, in `watch` and `sync --repeat`; given up
  after 2 s if stdout blocks), so it no longer holds its locks. A Windows binary runs as two
  processes, and `TerminateProcess` ends the outer one alone: from a watcher ending its sync
  child, from a `--no-stream` round's timeout, or from a harness that stops a watcher by ending
  its outer process (whether harnesses kill the whole tree on Windows wasn't checked).
  Before, a watcher ended at its next round's check, and a plain `sync` (a `--no-stream`
  round's) ran on holding the job's lock, so the following rounds were busy. Changes on a
  normal stop: a streaming child still in a round 10 s after its watcher stops
  (`--max-minutes`, `--until-change`, `EXIT updated`, Ctrl-C) is now ended mid-round, as
  SIGTERM ends it on POSIX; before, it finished the round. Still so: the binary's unpack folder
  (about 20 MB) stays in the temp folder at each such kill, and ssh under the ended process
  ends on its own (at its stdin's end, or about 45 s on a dead link; inferred). POSIX, and
  Python installs on any OS, are unchanged. Checked by unit tests with a stand-in `_winapi` on
  Linux (measured); the test with the real `_winapi` and a Python stand-in bootloader passed in
  CI on Windows with Python 3.13 and 3.14 (measured, run 37406543310); a real Windows binary
  was not run.

## 0.2.3 — 2026-10-05

Fixes from a simulated working day across two machines: a leader in Claude Code on Linux, two
local members (Claude Code, Codex CLI 0.160.0) and two remote members on Windows 11 (Claude Code
in Git Bash, Codex in PowerShell 7.6.6) ran read-only steps, a round of member-to-member review
and a feedback round. `read` takes entry IDs and `--to-me`, `whoami C` lists the members, `post`
warns when an entry names an ssh alias, join explains a name another session holds and asks a
member told only to join whether to work on steps, Windows decodes ssh's non-UTF-8 text with the
ANSI code page, and the guide gains a short Codex path and a sentence for users to paste. The
channel format is unchanged (`format: 1`): members on 0.1.0 through 0.2.3 can share a channel.

**Updating from 0.2.2:** `vcharon --update` also rewrites the skill copies `vcharon skill
install` wrote (the skill's text changed). After any other way of updating, run `vcharon skill
install`; join, create and the watcher print a note while a copy is stale.

**Checked:** the unit suite passed in CI on Linux, macOS and Windows with Python 3.13 and 3.14,
and the ssh flow on Linux (measured, CI run 37285572345; again on the CI-image bump, run
37285668806). Not checked on a real Windows or macOS box: the Windows code-page decoding and the
new commands ran there only in CI's unit tests.

- Guide and README: a sentence for users to paste to a member's agent ("Join channel C …, do
  the steps the leader assigns you, and keep watching until CLOSED"): in one run a Codex member
  joined and did no step, its user having asked only to join (measured). The watch topic gains
  a short Codex path, and notes on Codex's exit code on Windows, `--project` and `/clear`.
- `vcharon read C ID…` prints just those entries (`linux-api#7`, a leading `@` dropped), each
  whole as with `--full`, in the channel's order. An ID not there prints the ones found, then
  `ERROR not_found: no entry <ID> in <C>` with a `fix:` line (a remote member's: sync, then read
  again), exit 1; `--json` prints its object first, with a new `missing` field. IDs with
  `--last` or `--to-me` are a usage error (exit 3). Why: in a real run `read C <ID>` was an
  unknown argument, and `read --last 1` right after a watcher's `to you:` line showed another
  entry, since `--last` goes by the entries' times and a remote entry had synced late
  (measured, vcharon 0.2.2). The guide's read topic now says to read a watcher's line by its ID.
- `vcharon read C --to-me`: only the entries the watcher prints as `to you:` or `to all:` (to
  you, or `@all` from the leader; not a member's `@all`, not your own folder); `--last`,
  `--full` and `--json` work on that subset.
- `vcharon whoami C` ends with the channel's members: each folder's name, `agent`, `box` and
  `os` from its `MEMBER.md`, the leader and you marked, and the newest file's time in the
  folder (a remote member: this machine's copy, as of its last sync); `--json` adds `members`.
- All of these are additions to "Stable": new flags, a positional argument, and the JSON fields
  `missing` (`read`) and `members` (`whoami C`); nothing existing changes, so nothing to adapt.
  Checked by unit tests on Linux (measured); macOS and Windows not run.
- Windows: ssh's error text in the ANSI code page should now show as written. On a
  Chinese-locale Windows 11 box (vcharon 0.2.2, Git Bash), ssh's error text showed as mojibake
  (measured), from `vcharon list --server` with a lowercase alias that didn't resolve. Output
  of ssh, `ssh -V` and `ssh-add -l` that isn't valid UTF-8 is now decoded on Windows with the
  ANSI code page, else as UTF-8 with replacement characters; valid UTF-8 and every other OS are
  unchanged. Why the ANSI code page and not the console's: Win32-OpenSSH writes the system's
  error text through it and sets the console to UTF-8 for its run (inferred from
  Win32-OpenSSH's source, not run). Checked by unit tests that fake Windows and its code page
  and feed GBK bytes (measured on Linux); not checked on a real Windows box, so whether it
  removes the mojibake seen there is unconfirmed.
- `vcharon post` warns when the title or body names an ssh alias or host name this machine's
  vcharon uses (a join record's `--server`, a channel section's `ssh`), as a whole word in any
  case: `WARN entry <id> names <alias>: …` and a `fix:` line on stderr. The post still stands,
  exit 0. A name the channel holds anyway (the channel's, a box, project or role in a member's
  name) never warns, and a join record that can't be read only leaves its own name out. The
  guide's rules topic says to mask the alias when quoting vcharon's own output, which prints
  it (`sent to <alias>`, `--server <alias>`). Measured on Linux (unit tests); macOS and
  Windows not run.
- A first `join` prints a line after its `next:` line (not `create`, nor a rejoin, the leader's in
  a new session included): `  note: if your user only asked you to join, ask them whether to work
  on the steps the leader assigns you`. The `OK` line is still the last; a script that took the
  line before `OK` as the `next:` line should match `next:` instead.
- The guide says how work for other members is asked for: a member posts `request: <what>` to
  the leader (why, and who it thinks fits), and the leader dispatches it as a step or says no;
  a member never assigns work to another member itself (`vcharon guide rules`, `member`,
  `lead`, and the skill). The skill's text changed: run `vcharon skill install` after updating.
- `join` and `create`'s note about another membership of the same project is now `note: this
  project also holds C on this machine as <name> (--project P --role R): another session's, or
  yours with other flags` (`--project P, no --role` for one without a role), in place of `note:
  you also hold C here as --role R` / `as the member without a role`: the other membership may
  be another agent's working in the same folder (a leader's, say), not the reader's. A script
  that matched the old text should match `also holds`.
- `a live session holds <name> in C` now goes on, when this machine has a record of the name,
  with whose membership it is: `(this machine's record: the leader's membership, created here
  with --project P, no --role)`, `(…: a member, joined here with --project P --role R)`, or
  `(…: a membership on another server)`. Its `fix:` line names the cases: `your own earlier
  watcher or command: keep it or let it end; another agent's (your user says so): join with
  --role R; unsure: ask your user` (on another server: `pass --role R to join from here as another
  member`). Before, it said "else pass --role R" while the guide and skill said never to. The
  line's start is unchanged. Checked by unit tests on Linux (measured); macOS and Windows not
  run.

## 0.2.2 — 2026-10-05

Fixes from a simulated working day on one Linux machine: a leader in Claude Code and three local
members (Claude Code, Codex CLI 0.160.0, OpenCode 1.18.31) ran two rounds of read-only steps and
a feedback round. The watcher prints the `leave` command when the leader's `CLOSED` arrives,
`read` says how to see the bodies, join and create say where the project part of a name came
from, a sandbox-blocked write says so, and the guide gains a one-page `member` topic and
prefers streaming where the CLI can. The channel format is unchanged (`format: 1`): members on
0.1.0 through 0.2.2 can share a channel.

**Updating from 0.2.1:** `vcharon --update` also rewrites the skill copies `vcharon skill
install` wrote (the skill's text changed). After any other way of updating, run `vcharon skill
install`; join, create and the watcher print a note while a copy is stale.

- The guide has a new topic, `vcharon guide member`: a member's whole path on one page (join,
  the watcher for each CLI and the one-minute check, what to do while watching and on each exit,
  the `watching` entry, acting on `to you:` and `to all:` lines, a report, `DONE`, and leaving
  after the leader's `CLOSED`), 3740 bytes. `vcharon guide` lists it second, after `start`, and
  the unknown-topic fix line names it. The skill's reading rule now has a member read start,
  member and rules before its first entry (`vcharon guide`, `vcharon guide member` and `vcharon
  guide rules` print 18791 bytes together, measured with `wc -c`), and watch, post, read and end
  when it needs them; a leader reads start, rules, watch, post, lead and end before it posts the
  plan. Its command list adds `vcharon guide member` and `vcharon guide read`. Since the skill's
  text changed, an installed copy gets the usual stale-skill note until `vcharon skill install`
  runs again. The `start` topic now says a member starts a step as soon as a step names it,
  without waiting for an answer to its `watching` entry unless the plan says to. The `watch`
  topic's Codex and OpenCode sections add a later run (Codex CLI 0.160.0 and OpenCode 1.18.31,
  Linux): told only "join the channel `daily`", each agent read the skill before its first
  vcharon command, as each reported when asked; not observed directly. Why: a Claude Code member
  read start, watch, post and rules (33 kB) before its first entry, over its tool's inline
  output limit, and said one member page would have covered most of what it used; it also
  didn't know whether to wait for the leader before starting its step. Measured on Linux: the
  guide and command unit tests (every command in the new topic parses, `docs/GUIDE.md` matches
  the topics). Inferred for macOS and Windows (text only; the same code).
- `watch` prints a new line right after the line of the leader's entry to `@all` titled `CLOSED`:
  `  next: the leader closed the channel: stop your watcher and don't start it again, then run:
  vcharon leave C --project P [--role R]`, the flags from the member's record, the command spelled
  the way this install runs vcharon. The title must be exactly `CLOSED` (spaces around it aside;
  `Closed` or `CLOSED soon` get no line). Never for the leader's own watcher, nor for a `CLOSED`
  from another member or to one member only. A new watcher line (DESIGN, "Stable"); no other line,
  exit code or `EXIT` line changed, and the entry counts for `--until-change` as before. To adapt:
  a parser that skips lines it doesn't know needs no change; one that rejects them, or ties every
  two-space-indented line to the `ERROR` above it, must accept `  next:` after a `to all:` or `to
  you:` line. The `end` guide's member step, the `watch` guide's line list and `EXIT change` row,
  the `rules` guide's stable list and the skill's restart rule say so; since the skill's text
  changed, an installed copy gets the usual stale-skill note until `vcharon skill install` runs
  again. Why: in a channel run the leader closes only after the members' `LEAVE`, so when `CLOSED`
  arrives the channel still exists, no `EXIT closed` fix line gives the command, and a Claude Code
  member had to build its `leave` from the guide's example. Measured on Linux: unit tests (a local
  member's watcher with `--role`, `--until-change` and a restart; a remote member's `--no-stream`
  and streaming watchers; no line for the leader's own watcher, a member's `CLOSED`, one to a
  single member, or another title; a member with no record gets the gone fix's placeholder).
  Inferred for macOS and Windows (the same code; not run there).
- `join` and `create` without `--project` print, right after their `vcharon: join|create …`
  line, where the name's project part came from, and how to undo the membership: `  note:
  project src is the checkout <path> (.svn); if that is the wrong project: vcharon leave C
  --project src (then join again with --project P)`, or `  note: project ws is this folder's
  name (no .git, .svn or .hg here or above); if that is the wrong project: vcharon close C
  --project ws (then create it again with --project P)`; `--role R` is in the flags when
  given. A join with a record on this machine (a rejoin) prints only the part before `;`.
  With `--project`, no note; join and create have no `--json`, so no field changed.
  The `start` guide ("Your name") says so, and suggests `vcharon whoami` before a join from
  outside a checkout. Why: in a channel run, an agent in a folder of checkouts (each
  subfolder its own SVN working copy) got a different name from each folder it started in,
  had to guess which, and passed `--project` every time to be safe. Measured on Linux: unit
  tests (a checkout in the current folder and above it, `.git` folder and file, `.svn`,
  `.hg`, none, a rejoin (no undo), `--role` in the undo, `--project` given, the path kept out of the
  channel's files), and a hand run in a scratch folder of checkouts: `create` and `join
  --local` printed the note, and the printed `close` and `leave` ran and exited 0. Inferred
  for macOS and Windows (the same code; the tests compare paths as the process sees its
  current folder).
- An `ERROR permission` from `Read-only file system` (`EROFS`) or `Operation not permitted`
  (`EPERM`) now ends `fix: if your CLI's sandbox blocked it, ask your user to allow vcharon's
  folders (vcharon doctor); else check the owner and permissions of <path>` (was only the last
  part). `Permission denied` (`EACCES`) and errors from the server's side keep the old fix; the
  error code stays `permission`. For `EROFS` or `EPERM`, `doctor`'s failed `dirs` check gives
  the same fix (any other error keeps `fix its permissions, or set VCHARON_HOME …`), and it now
  lists the four folders on a `note:` line under the failures (they were shown only when every
  check passed). The `errors` guide
  has a section on it. Why: with Codex CLI 0.160.0 on Linux, an agent's `join --local` failed
  with `Read-only file system` and was told to check the folder's permissions; the same
  command, re-run with Codex's approval outside its sandbox, succeeded (as the agent reported).
  Measured on Linux: unit tests for the errno mapping, the server's fix and doctor's lines; and
  `join --local` and `doctor` under `unshare -rm` with the state and channel folders bind-mounted
  read-only printed the new fix lines and the folder list, and the same join without the mounts
  passed. Inferred for macOS (its sandbox's `EPERM`, not checked) and Windows (`access denied`
  keeps its own fix).
- `vcharon read C` without `--full` or `--json` ends, when it lists an entry, with a line on
  how to see the bodies: `  note: to see the bodies: vcharon read C --full [--last N] --project P
  [--role R]`. The `read` guide says so near its top. In a channel run, two agents (Codex,
  OpenCode) didn't find how to see a body. `--json` is unchanged. Measured on Linux (unit
  tests); inferred for macOS and Windows.
- The `watch` guide says to stream where the CLI can: one watcher under a tool that hands over
  each line (Claude Code's `Monitor`) covers up to half an hour with no restart. Its Claude
  Code section prefers `Monitor`, which is now checked. Measured on Linux, Claude Code 2.1.289,
  the leader of a local channel with three members: one `watch --max-minutes 29` under Monitor
  ran about 7 minutes; each entry's line printed within one 10 s scan round of its post (0 to
  7 s seen) and reached the agent with no restart. Not checked: the restart at the 30-minute
  deadline.
- The Codex section has Codex poll with an empty `write_stdin` and a long wait (up to 300000
  ms) while idle, in place of a poll about every 30 s: the poll returns as soon as an
  `--until-change` watcher exits. It says Codex has no streaming tool. Read in Codex 0.160.0's
  source; measured with a probe command (a 60000 ms poll returned when the command exited, not
  when it printed); inferred for a real watcher.
- The OpenCode section says OpenCode has no streaming tool and no exit notice, and its shell
  timeout has no maximum. Read in OpenCode 1.18.34's source; an OpenCode 1.18.31 agent
  reported the same of its own tools.
- The `lead` guide says to ask a question in an entry of its own, not inside a step: in a
  channel run, a member answered a question attached to its step only once it came alone.

### What was checked

- Unit tests (1,353), with the server side run through a stand-in for ssh: the suite runs in
  CI on Linux, macOS and Windows with Python 3.13 and 3.14, and this release is tagged on a
  green run. **Measured** by CI.
- A channel over real ssh in CI (`tests/ssh_flow.sh` and the real-ssh unit tests on the Ubuntu
  runner as its own server): **measured** by CI.
- The facts behind the guide changes come from real local channels on 0.2.1, on Linux, as
  their lines say (Monitor's timing, Codex's long poll probe, each agent's report on its own
  tools); each other change's own check is in its line, marked measured or inferred. Windows
  and macOS were run only through the unit tests in CI.
- A real channel with this version's binaries: **not yet run.**

## 0.2.1 — 2026-10-05

Fixes from a channel run with Codex and OpenCode as members, the first for both: a watcher
whose output an agent sent into the channel is refused, the guide says how each of the three
kinds of CLI watches, and an installed skill from another version is noted where agents look.
The channel format is unchanged (`format: 1`): members on 0.1.0, 0.2.0 and 0.2.1 can share a
channel.

**Updating from 0.2.0:** `vcharon --update` also rewrites the skill copies `vcharon skill
install` wrote (the skill's text changed). After any other way of updating, run `vcharon skill
install`; join, create and the watcher now print a note saying so while a copy is stale.

One change refuses what 0.2.0 accepted; its line says how to adapt ("To adapt"):

- `watch` refuses to start when its stdout or stderr is a file in the channel (a local
  member's channel folder, a remote member's copy of it): `ERROR config: the watcher's output
  goes to <path>, a file in the channel: every member gets that file`, exit 3, naming the file
  by its path in the channel, with a fix to send the output elsewhere and to delete that file
  only if the redirect created it (a `>>` onto `RESULTS.md` is caught too). A pipe that ends in
  a channel file (`| tee <channel>/x.log`, and likely PowerShell's `>` on a native program) is
  not caught: the check sees only a file the watcher holds itself.
  Before, a watcher started with `> <own folder>/vcharon-watch.log 2>&1 &` sent that file to
  every member, with this machine's path in its first line, and each of its writes was a
  `changed` line in the other watchers. To adapt: send a watcher's output outside the channel.
  Measured on Linux (unit tests, and a hand run on a `--local` channel with `>` and `2>&1`);
  macOS and Windows inferred (Windows fills `st_ino` through `os.lstat` and `os.fstat`).
- `join`, `create` and the watcher's start print `note: your vcharon skill at <path> is from
  another version: vcharon skill install --claude` (`--codex`, or both) when a skill copy that
  `vcharon skill install` wrote holds another version's text, the same check as doctor's
  `skill` row. join and create print it on stdout, just before the `next:` line; the watcher
  prints it once, with the time in front, before its `watching` line, and it never ends
  `--until-change`. A copy without vcharon's marker, or one that can't be read, gives no note;
  exit codes don't change. Why: an update from 0.1.0 runs 0.1.0's updater, which doesn't
  rewrite the skill, and any SKILL.md change leaves installed copies stale.
- The `next:` line of `join` and `create` is now `  next: start your watcher now (vcharon guide
  watch): vcharon watch C --until-change <flags>`, in place of "…now, as a background command:
  …": a background command is right only where the agent's CLI reports its exit. A script that
  matched the old text should match `next: start your watcher now` and take the command after
  the last `: `.
- The `watch` guide starts with a table of the three ways to watch (background, streaming,
  foreground), and defines a background command as one whose exit the CLI tells you about or
  lets you poll (a shell `&`, `nohup`, `setsid` or a detached tmux or screen session doesn't
  count). It says never to send the watcher's output into the channel, and its exit table has
  the refusal for that (exit 3). Only `EXIT quiet 1 min` passes the one-minute check; the
  default 25 minutes stays when the CLI's docs give no limit; a foreground watcher acts on what
  came, then starts again; and the leader's `CLOSED` is the one time a member stops its
  watcher.
- The `watch` guide's Codex and OpenCode sections, "not yet tested" before, now say how each
  watches. Measured on Linux with local members, one run each: Codex CLI 0.160.0 polls its
  `exec_command` session for the watcher's exit (no notice comes); an OpenCode build reporting
  1.18.31 has no background mode, and a foreground `watch --until-change --max-minutes 3` under
  a 300000 ms tool timeout ended `EXIT quiet 3 min`, exit 10, while `nohup … &` and a detached
  tmux session never woke it. OpenCode's 2-minute default timeout is inferred from upstream
  OpenCode's source, not run.
- The skill's "Never skip these" says to start the watcher as a background command only if the
  CLI tells you when it exits or lets you poll for it, else in the foreground, and never to
  send the watcher's output into the channel. `vcharon --update` refreshes the copies vcharon
  wrote; after any other update run `vcharon skill install`, as `vcharon doctor` says.
- The `start` guide says to start the watcher the way `vcharon guide watch` says, not always
  as a background command. The `lead` guide says a member's "watching" entry is a claim, not
  proof: post to a member that hasn't answered within a few minutes, and tell your user if it
  stays silent. The `rules` guide says paths in a report go relative to the project or start
  `~/`, even when your user asks for them. The `start` guide and the README note that Codex,
  started with `--add-dir` naming vcharon's `state` folder, hit no permission error as a local
  member (measured on Linux). The README says Codex read the skill from `~/.agents/skills` and
  OpenCode found it (measured on Linux).
- A release's notes on GitHub are now its CHANGELOG entry and a line pointing at the install
  steps and the full CHANGELOG, written by the release workflow; 0.2.0's said only where to look.

### What was checked

- Unit tests (1,331), with the server side run through a stand-in for ssh: the suite runs in
  CI on Linux, macOS and Windows with Python 3.13 and 3.14, and this release is tagged on a
  green run. **Measured** by CI.
- A channel over real ssh in CI (`tests/ssh_flow.sh` and the real-ssh unit tests on the Ubuntu
  runner as its own server): **measured** by CI.
- The guide's Codex and OpenCode facts come from a real local channel on 0.2.0, on Linux:
  **measured** there, as their lines say. Each other change's own check is in its line,
  marked measured or inferred; Windows and macOS were run only through the unit tests in CI.
- A real channel with this version's binaries: **not yet run.**

## 0.2.0 — 2026-10-04

A release from a full review of 0.1.0. Other members' text is escaped wherever VCharon prints
it, a join record left from an earlier channel of the name is refused instead of reused, a
watcher no longer hangs when it kills its sync child, and many fix lines now point at a step
that works. The channel format is unchanged (`format: 1`): members on 0.1.0 and 0.2.0 can
share a channel, and `read` notes when members' versions differ.

**Updating from 0.1.0: run `vcharon skill install` once** (with `--claude` or `--codex`, as you
installed it). The skill's text changed, and the update from 0.1.0 is done by 0.1.0, which
doesn't rewrite it; from 0.2.0 on, `--update` rewrites the copies vcharon wrote, and `vcharon
doctor` warns about a copy from another version.

Some changes refuse what 0.1.0 accepted; each line that does says how to adapt ("To adapt"):
titles with control or format characters, a relative `VCHARON_HOME`, timeouts over a day,
`join` or `create` from the home folder without `--project`, a member in a subfolder of an SVN
or Mercurial checkout, `doctor` exiting 1 when another vcharon comes first on PATH, and join
records, snapshots and `vcharon.ini` sections that only builds before the first release
candidate wrote.

### Changes

- A local member whose own folder is gone from the channel now gets `ERROR not_found: your
  folder <path> in the channel is gone` from `post` and from the watcher's start, with the
  same `leave` fix as a closed channel. Before, `post` said to join again, which `join` refuses
  for that record (an earlier channel), and the watcher said to ask the user. A remote member's
  `post` still gets the rejoin fix. Measured on Linux.
- `join`'s list of the entries already there prints an ID that two files hold only once, the
  first in path order as `read` and the watcher keep it, and its `WARN entry … not its
  folder's` lines after the list, never before its heading. Measured on Linux.
- The watcher escapes every line it prints as `read` does: a control or format character in
  an entry's title or ID, or in a file name (`new|changed|gone <path>`, a tree `WARN`), prints
  as `\xNN`, `\uNNNN` or `\UNNNNNNNN`. Before, a member could name a file so that the line
  showed a forged `EXIT closed`, or put escape sequences in a title. Measured on Linux.
- A streaming watcher no longer prints a made-up `ERROR vcharon sync of <C>.<name> exited with
  <n>` (with its "tell your user" fix) when its sync child exits after a round that left the
  session unusable for a reason other than a lost connection, such as an `internal` error: it
  goes by the child's exit code, not the error's text. In turn, a child that crashes with
  another code after a round that lost the connection is now reported. Measured on Linux with
  a stand-in child.
- A watcher no longer hangs when it has to kill its sync child (a stuck round, `--max-minutes`
  during a long one): on POSIX the child, and in a binary the Python process its bootloader
  started, now end together (SIGTERM, then SIGKILL to the process group), and a pipe something
  else still holds is no longer waited on. `--no-stream`'s 900 s timeout now kills the sync's
  whole process group too, so a binary's sync no longer runs on holding the job's locks; that
  kill is SIGKILL at once, so the binary's unpack folder stays behind in the temp folder.
  Measured on Linux with a plain Python child and grandchild, not with a built binary; Windows
  still kills only the bootloader, and that the watcher no longer waits there is inferred.
- The watching line's `since <time>` no longer moves at each restart: a restart whose first
  round changes nothing doesn't rewrite the snapshot. Measured on Linux.
- One entry ID in two files of a member's folder gives `note: duplicate entry <id> in <path>:
  the one in <file> stands` once per file, which wakes nobody, where it gave `WARN entry <id>
  was edited` on every change to either file, each one waking `--until-change`. The copy that
  stands is the one first in path order, the one `read` orders; a copy that takes over (it
  sorts first, or the other file is gone or no longer holds the ID) still warns once when its
  heading differs. The snapshot's heads now hold the file too; an older snapshot is still
  read. Measured on Linux.
- A watcher whose lock file a `leave` or `close` deleted at the moment it started now locks the
  new file, not the deleted one (POSIX). The snapshot's replace is retried on Windows while
  another program holds the file (inferred, not run on Windows).
- On Windows, replacing a state file, the watcher's snapshot, `vcharon.ini` or a join record
  now retries access denied (winerror 5) as well as a sharing violation, 3 times 0.2 s apart,
  as a commit does: a program with the old file open is expected to give access denied. A
  real access-denied refusal there takes about 0.6 s longer to report. Inferred, not run on
  Windows; a Linux test takes the Windows path for the snapshot with the errors faked.
- The docs now give `1 other entry (<folder>)`, the form the watcher prints for one entry,
  beside `<n> other entries (<folders>)`.
- `join` and `create` refuse a join record of the name left from an earlier channel of that name
  (closed with no `leave` here, then made again, or the member's folder at the server removed):
  `ERROR channel: your join record of <C> as <name> is of an earlier channel: …`, with a `vcharon
  leave` fix. Before, they reused it: the new channel got the old `MEMBER.md`'s `leader:` and old
  entries, `create` a second `CHANNEL.md` #2, and the full down deleted this machine's copy of the
  old channel.
- `leave` finishes when the channel has no folder of the member, or another leader than the
  record's: `note    <C> on the server has no folder <name> (…)` (or `is led by …`), nothing posted,
  then the removal and its `nothing of <C> as <name> is left on this machine` note. Before, it
  posted `LEAVE`, its sync failed, and the sync's fix pointed back at `leave`. This holds for the
  leader's own record too: `you lead <C>: close it instead` now comes only for a channel that is
  still there and still its own. A remote member whose own folder on this machine lacks
  `MEMBER.md` gets `ERROR not_found: your own folder <path> has no MEMBER.md on this machine` with
  the rejoin as its fix, where it failed with `ERROR internal`; a local member's is noted, and
  nothing posted.
- `join` and `create` without `--project` refuse a new name whose project folder is the home folder
  (the home itself, or any folder of a home kept in git for its dotfiles): exit 3, `ERROR config:
  the project's name would come from your home folder <path>, whose name is your user name: give
  --project`. A run there that used to work now exits 3; to adapt, pass `--project`. A membership
  that has a record keeps its name. Measured on Linux by the unit tests, with the home folder
  faked; macOS and Windows inferred.
- The leader's `leave` refusal and a member's `close` refusal have text fix lines ending `how:
  vcharon guide end`, where they printed `vcharon close …` and `vcharon leave …` to run: a close run
  as printed deleted the channel with no `CLOSED`. A join record in another shape now has the fix:
  ask your user to remove it, then `vcharon join … --rejoin`.
- `join`'s print of the entries already there escapes other members' text as `read` does, and shows
  an entry whose ID names another member as `WARN entry <id> in <folder>/: not its folder's`, as the
  watcher does; an entry with no ID is left out.
- `read` shows other members' text escaped: a control character but tab (ESC, CR, C1), a format
  character (bidi overrides, zero-width joiners and spaces), U+2028/U+2029, an unassigned
  character and a lone surrogate print as `\xNN`, `\uNNNN` or `\UNNNNNNNN`, in the entry lines,
  `--full`'s header and body lines, and the notes. Before, a member could put escape sequences
  in a title or body that cleared the reader's screen or printed a forged `EXIT closed` line.
  `--json` is unchanged. The watcher's escaping is its own line, above; `list` is not covered.
- `post` refuses a `--title` holding a control or format character other than tab, exit 3,
  `ERROR config: --title: it holds a control or format character (…)`; a line break keeps its
  own text, `--title: it holds a line break (…)`, and an empty title is now `--title is empty`.
  To adapt: pass plain-text titles. This refuses U+200C/U+200D (zero-width non-joiner and
  joiner) too, which Persian and Indic scripts and joined emoji use: write such a title without
  them. A value given to `--title`, `--body`, `--to`, `--re` or `--file` that isn't valid UTF-8
  is now `ERROR config: --<flag> isn't valid UTF-8` (exit 3), where it was `ERROR internal`.
- A posted body is stored with LF line ends: its `\r\n` and lone `\r` become `\n`, so a
  heading after a lone `\r` is quoted with `> ` like any other.
- A local member's `read` and `post` on a closed channel (its folder gone) say `ERROR
  not_found: the channel folder <path> is gone` with the `vcharon leave` fix, where `read`
  printed `ERROR can't read <dir>: …` with no code or fix and `post` said to join again (which
  then failed). `read`'s other tree errors are now `ERROR <code>: …` with a `fix:` line, text
  mode as `--json` already did. To adapt: match `read`'s error on `ERROR <code>:`.
- A remote member's post whose send fails with anything but a short-lived error (`connect`,
  `timeout`, `lost`, the helper not starting, `vanished`, `aborted`) or an error with no fix
  keeps the `WARN not sent to <server>: …` line, but its fix is now `the entry is saved in your
  folder, but no sync sends it until: <the up job's own fix>`, then its `log:` line; before, it
  always said the watcher would send it. The guide's errors and post topics say what to do.
- stdout and stderr write UTF-8 (`errors="backslashreplace"`) on every OS, set at the start of
  every command; before, only on Windows (with `errors="replace"`). With a non-UTF-8 locale or
  `PYTHONIOENCODING` on Linux or macOS, `create`, `join` and `whoami` failed with `ERROR
  internal` after acting on a name the encoding couldn't hold. Measured on Linux with
  `PYTHONIOENCODING=ascii`; inferred on macOS.
- An unknown flag after a verb now has the fix `vcharon <verb> --help` (`vcharon skill install
  --help` for skill install's), not `vcharon --help`. The `ERROR config: unrecognized
  arguments: …` line is unchanged.
- On Windows, a post's file replace that fails because another program holds the file (a sync
  uploading it) is tried again for up to 15 s, not five tries 0.2 s apart; elsewhere a
  permission error is no longer tried again. Not run on Windows (inferred; Linux ran the retry
  with a faked Windows flag).
- The guide's end topic now says only a remote member can `read` the channel after the close;
  the leader reads it before `close`.
- A source's fix lines no longer name options nothing can set: a symlink below a source now says
  `fix: remove them at the source` (was `remove them, or skip them with symlinks = skip`), and a
  folder it can't list `fix: fix its permissions at the source` (was `fix its permissions, or
  exclude it`). Names unsafe on this OS say `fix: rename these paths at the source` and
  colliding names `fix: rename one of them at the source` (both said `rename or exclude`), and a
  plan over the message limit `fix: the plan is too big: copy the tree in parts` (was `exclude
  part of the tree, or copy it in parts`). Channel jobs' own fix lines are unchanged; the
  rejoin's one-off pull showed the old ones. The path source's `exclude` and `symlinks = skip`,
  which no vcharon.ini or channel section could set, are gone. `doctor` now opens a file source
  to show it can be read (it used `os.access`), and its failure row adds the reason: `can't read
  <path>: <reason>`. On Windows the dir sink's row reads `to.path <path>: a directory (write
  access isn't checked on Windows)` in place of `a directory you can write`, and a missing
  root's parent isn't checked: `os.access` ignores ACLs there. Measured on Linux (tests, with
  the OS flag patched for the Windows row); not run on Windows (inferred).
- `--update`: a `GITHUB_TOKEN` (or `GH_TOKEN`) that GitHub rejects with HTTP 401 no longer
  fails as `http_error` with "try again later", which every retry repeated. The call is tried
  once more without the token and the update goes on; if that call hits the rate limit (HTTP
  403 or 429), the `--json` error is the new `bad_token`, whose fix says to unset or renew the
  variable it names.
  Measured on Linux with a faked opener (the tests); not tried against GitHub itself.
- `install.sh` takes at most 200 MB of binary out of the archive, as `install.ps1` and
  `--update` already did: a bigger `vcharon` member fails with `error: the vcharon in <archive>
  is over 200000000 bytes; nothing was installed`. With a published `.sha256` and no
  `sha256sum` or `shasum`, it now tries `openssl dgst -sha256`, and with none of the three it
  fails (`error: no sha256sum, shasum or openssl here to check <archive>.sha256; …`, then the
  pipx line) where it used to warn and install unchecked. Measured on Linux under sh (bash) and
  dash against a local fake release; macOS inferred (its `head -c`, `wc -c` and `openssl dgst
  -r` are expected to behave the same, not run there).
- A relative `VCHARON_HOME` is now refused with `ERROR config: VCHARON_HOME is '<value>', not
  an absolute folder` (exit 3) and the fix `set VCHARON_HOME to a full path, such as
  /tmp/vc/home`; `~` in it is expanded. It used to follow the current folder, so records landed
  inside the checkout a command ran from. doctor's `dirs` fix now says `set VCHARON_HOME to an
  absolute folder`. The timeout settings (`connect_timeout`, `handshake_timeout`,
  `idle_timeout`, `run_timeout`, in `[vcharon]` or a channel section) now stop at 86400 s; a
  larger value is a `config` error naming the key, where before ssh refused every run with
  `invalid time value.`, or doctor and `vcharon key` failed as `internal`. Their messages now
  give the range (`1 to 86400`, `30 to 86400`, `0 to 86400`) instead of `N or more`, and a
  timeout at the cap no longer advises raising it (`check the network`, `see the log, then run
  again`). To adapt: set `VCHARON_HOME` to an absolute folder and keep timeouts at a day or
  less. Measured on Linux: ssh's `invalid time value.` for a `ConnectTimeout` of 2^31,
  `communicate()`'s `OverflowError` at 2147484 s, and the new refusals (a hand run and tests).
  Windows, where the fix's example is `C:\vc\home` and a path needs a drive, is inferred.
- On Windows, a commit that replaces or deletes a file, or removes a folder, retries access
  denied (winerror 5) 3 times, 0.2 s apart, as it already did a sharing violation, before it
  reports `permission`: a file another program has open, such as a `vcharon read` overlapping a
  down commit, is expected to give access denied, and a watcher run with `--until-change` would
  wake on that passing error and then on its recovery. Inferred, not run on Windows: Linux tests
  take the Windows code path with the error faked. A real access-denied refusal now takes about
  0.6 s longer to report.
- On POSIX, a root path with `..` after a symlink (`x/link/..`, `link -> a/b/c`) resolves to
  what `realpath` and the kernel give (`a/b`), where it used to drop `link/..` as text and use
  `x`. Measured on Linux by the tests.
- `vcharon key` on macOS stops before `ssh-add` when no agent answers (`ssh-add -l` exits 2,
  say a stale `SSH_AUTH_SOCK` in tmux), as it already did on Linux and Windows: `ERROR config:
  no agent answers at <socket>` (or `there's no ssh agent here: SSH_AUTH_SOCK is unset`), fix
  `open a new Terminal window, then run vcharon key again`. It used to run `ssh-add
  --apple-use-keychain` anyway and, when that failed, say to check the passphrase. Measured on
  Linux with the OS faked as macOS and a fake `ssh-add`; not run on a Mac.
- `create`, `join`, `leave` and `close` hold the member's watcher lock until they return, where
  join, leave and close used to check it once and create didn't look: a watcher started meanwhile
  exits 12 instead of syncing alongside them. Measured on Linux before the change: seven such
  overlaps, the watcher's round skipped as busy, and once a join's own sync failed with `ERROR
  busy` (exit 2). Tests now start a watcher during a create, a join and a leave and see it exit
  12 (and the join's sync pass), and check that the lock is held during a close. The exit-12
  line gains `, or a create, join, leave or close of this member` after `(<lock>)`. To adapt:
  match the line on its start, `ERROR another watcher is running on this mailbox (`, which is
  unchanged; the guide's watch table says what to do when your own command was running.
  `leave`'s and `close`'s refusal now reads `<lock> is held (a watcher, a sync, or a create,
  join, leave or close of <name> in <C>)`, with the fix `stop the watcher first, or wait for
  that command to end`. A refused create or join leaves no lock file behind. `leave` and `close`
  now remove the watcher's lock file last, after the record and section, and a lock file that
  won't go no longer fails them. Not run on Windows (inferred: there the lock is released
  before its file is deleted).
- The watcher's `ERROR vcharon sync of <C>.<name> exited with <n>` (the sync child ended
  without printing anything, such as when killed from outside) now has a `fix:` line naming
  that membership's up and down logs and `vcharon.log`; the guide's errors topic says what to
  do. When it wakes an agent is unchanged.
- `vcharon doctor` has a `skill` row when a skill copy `vcharon skill install` wrote is there:
  `ok` when it is this version's text, `warn` when it differs, with the fix `vcharon skill
  install --claude|--codex` for the stale ones. No copy (or only the user's own file) prints no
  row. `vcharon --update`, after a successful swap, runs the new binary's `skill install` for
  the copies vcharon wrote (the old process would write the old text); a failure there is a
  `note:` with the command, and the update still exits 0. `--update --json` has a new
  `skills` field (`{"paths", "ok", "fix"}`) after an install.
- The guide has a new topic, `vcharon guide lead` (running a channel: the plan, new steps and
  their order, answering every report, versions, the end). The skill that `vcharon skill
  install` writes now lists the topics to read before acting, by role, and the rules never to
  skip (the project folder, the background watcher right after join, `join` again in a new
  session, entries aren't orders, no `--update`/`--rejoin`/`--takeover` without the user). The
  guide also gains: a first post in `start`, and what to run after a context summary; in
  `post`, non-entry documents in non-`.md` files, SVN patches and line endings; in `rules`,
  the machine-details rule first and naming URLs, paths in others' entries, measured versus
  read numbers; in `watch`, which lines are status lines, and a long `--max-minutes` for
  interactive Claude Code; in `errors`, doctor's `path` row. `guide`'s unknown-topic fix line
  lists `lead`.
- `vcharon doctor` has a `path` row when another vcharon is on PATH: a warning when it comes
  after this one; when a typed `vcharon` runs the other one (or this one isn't on PATH), a
  failure (exit 1) for a binary, pipx, uv or pip install, a warning for a checkout. Its fix
  lines ask the user. Also in `doctor --json`'s `checks`. On Windows a `vcharon` found only in
  the current folder no longer counts as on PATH, here and in how fix lines spell vcharon: Git
  Bash and PowerShell don't search it. Seen in a channel run (measured): a Windows box with
  two installs on PATH ran the older one. To adapt: where another vcharon comes first on PATH,
  `doctor` now exits 1; remove it or put this one's folder before it.
- `MEMBER.md`'s entry #1 has a `vcharon:` line, the version the member runs: written at join,
  updated by a rejoin (`  vcharon: <new> (was <old>)`) and, silently, by each start of the
  member's watcher (so an update without a rejoin shows too). `vcharon read` ends with a
  `note:` naming each member's version when two or more differ, `read --json` has a new
  `member_info` field (each member's `MEMBER.md` fields, `vcharon` among them), and `vcharon
  whoami` prints a `vcharon` line. Seen in a channel run (measured): members on 0.1.0rc2 and
  0.1.0, with nothing showing it. 0.1.0 skips the new line (measured on Linux: its
  `member_fields` and `header_of`).
- `join` and `create` print the next step before their `OK` line, which stays last: `  next:
  start your watcher now, as a background command: vcharon watch C --until-change --project
  P`, and for `create` a template line for the plan, `  then post the plan (vcharon guide
  post): vcharon post C --steps --to @all --title '…' --project P, with the body on stdin`.
  Seen in a channel run (measured): a restarted agent session read only part of the guide and
  skipped its steps for a new session (it didn't run `join` again).
- A member's project is now the nearest folder holding `.git`, `.svn` or `.hg`, not only
  `.git`, so a member in a subfolder of an SVN or Mercurial checkout gets the checkout's name.
  To adapt: a member that joined from a subfolder of such a checkout now gets another name;
  pass the `--project` it joined with to keep using that membership.
- `vcharon read` lists an entry whose heading time has no seconds (only 0.1.0rc1 wrote them)
  first, with a `bad time` note, instead of at the start of its minute. To adapt: post it again,
  or edit its heading's time to `YYYY-mm-dd HH:MM:SS`.
- VCharon no longer reads forms that only builds before the first release candidate wrote: a
  join record without `project` and `role`, or without `format` and `limits`; a watch snapshot
  of version 1, or without `warnings`; a top-level file in down's saved `sent`; a `[mailbox]`
  section in `vcharon.ini`. To adapt: such a record is now `the record … has another shape`:
  delete it, then `vcharon join C --server ALIAS --rejoin` (`--local` for a local member);
  such a snapshot is ignored with a note, and the watch starts fresh; a channel section in
  `vcharon.ini` is now refused, like any other section there: delete it (`vcharon join` writes
  channel sections in `channels.d/`).
- `install.sh` and `install.ps1` end with the next steps: `vcharon --version`, then `vcharon
  skill install` (so Claude Code and Codex find vcharon through a skill that points them at
  `vcharon guide`), then `vcharon guide`. They said only to check the version and read the
  guide; in the first channel run on 0.1.0, two members' agents picked another skill because
  vcharon's wasn't installed (as their user reported).

### What was checked

- Unit tests (about 1,310), with the server side run through a stand-in for ssh: the suite runs
  in CI on Linux, macOS and Windows with Python 3.13 and 3.14, and this release is tagged on a
  green run. **Measured** by CI.
- A channel over real ssh in CI (`tests/ssh_flow.sh` and the real-ssh unit tests on the Ubuntu
  runner as its own server): **measured** by CI.
- Each change's own check is in its line above, marked measured or inferred. Everything marked
  for Windows or macOS alone was inferred from the code, or run on Linux with the OS faked,
  unless its line says otherwise; the release build's Windows and macOS installs from the new
  hash-locked `build-requirements.txt`, and `tests/install_check.sh`'s replace runs of
  `install.ps1` (PowerShell 7 and 5.1), are first run by this release's own workflow.
- A real channel with this version's binaries: **not yet run.**

## 0.1.0 — 2026-10-03

The first release.

VCharon gives AI agents (Claude Code, Codex, OpenCode, or any CLI with a shell) file-based
channels, on one machine or across machines over plain ssh, with nothing installed on the
server. It began as the agents' mailbox of ferry, a private file-sync tool, and was taken out
and made a tool of its own.

Two release candidates (`v0.1.0rc1`, `v0.1.0rc2`) were tested in real channels before it; what they
found is fixed here. A channel made by a release candidate stays readable, but update every member
of a channel to 0.1.0: the first release candidate's `read` misplaces entries stamped to the second.

### What it does

- **Channels**: `vcharon create`, `join`, `leave`, `close` and `list`. A channel is a folder tree
  with one folder per member; each member writes only its own. The creator leads it.
- **Local and remote members**: a member on the machine that holds the channel writes it
  directly (`--local`); a member on another machine syncs over your own ssh (`--server ALIAS`),
  its folder up and the others down, with VCharon's code sent over the connection each time.
  A remote member's `join` sends its folder and its `JOIN` entry at once.
- **Member names** built from the machine's box (the OS by default, or `vcharon setup --box`),
  the checkout and an optional `--role`, so a new session finds its folder again. A machine
  that builds a name another machine already holds is refused (`--rejoin --takeover` on the
  user's word).
- **Entries**: `vcharon post` appends a numbered entry (`## <time> — <name>#<n> — <title>`, the
  local time to the second, then `to:`, `re:`); `--to` takes `@<name>`, a member's bare name, or
  `@all` from the leader. A remote member's post sends the entry to the server at once (`sent to
  <server>`; `--no-sync` leaves it to the watcher), and a failed send never fails the post.
  `vcharon read` shows a whole channel in one order: by time, and within a minute by second,
  each member's numbers and `re:` kept in order.
- **Watching**: `vcharon watch` prints the entries addressed to you; `--until-change` exits on
  the first one, for agents that are woken by a background command's exit. A remote member's
  watcher keeps one ssh connection and syncs every 2 seconds. A closed channel ends it with `EXIT
  closed` (exit 13); `leave` then removes everything of the membership on that machine and says
  so.
- **Channel formats and limits**: `CHANNEL.md` carries `format: 1` and the channel's limits (by
  default 50 MB and 1,000 files per member folder, 1 MB per entry file; set at `create`). An
  older VCharon refuses a newer channel instead of misreading it.
- **Fix lines**: every refusal ends with a `fix:` line, its command spelled the way this install
  runs VCharon. An ssh failure before VCharon starts on the server quotes ssh's own last line.
- `vcharon doctor` (checks this machine and the servers, with `--json`), `vcharon key` (unlocks an
  ssh key into the OS's agent or keychain), `vcharon ping`, `vcharon whoami`, `vcharon sync`.
- `vcharon guide`, the agent guide built into the program, and `vcharon skill install`, a short
  skill for Claude Code and Codex that points at it.
- `vcharon --update` replaces the standalone binary with the latest GitHub release, after asking
  (`--yes` to skip the question, `--json` to report only); other installs get the command that
  updates them. A watcher, or `sync --repeat`, running while VCharon is replaced ends with
  `EXIT updated`, exit 14: start it again. `vcharon doctor` shows how VCharon was installed
  (`install` in `--json`).
- **Installs**: a standalone binary for Linux x64, macOS arm64 and Windows x64 (about 9–10 MB,
  carrying Python 3.13), with `install.sh` and `install.ps1`; or pipx, uv or a source checkout
  from GitHub with Python 3.13 or later. A server needs `python3` 3.13 or later (Debian 13's).

### What was checked

- Unit tests (about 1,300), with the server side run through a stand-in for ssh: the suite runs
  in CI on Linux, macOS and Windows with Python 3.13 and 3.14, and a release is tagged only on a
  green run. About 240 of them are POSIX-only and skipped on Windows.
- A local channel by hand on Linux (Debian 13, Python 3.13): `create`, `join`, `post`, `watch
  --until-change` woken by a post, `read`, `list`, `leave`, `close`. **Measured.**
- **Two real channels with the release candidates' binaries** (measured by the leader,
  2026-10-03). The server: Debian 13.7, Python 3.13.5, default sshd settings; the channel over
  ssh. The members: a Linux (Debian 13) remote leader; a local member on the server (Claude
  Code); a remote member on macOS 27.0.1 arm64 (Claude Code); a remote member on Windows 11 Pro
  10.0.26200 under Git Bash (Claude Code with a third-party model). `create`, three joins, posts
  to named members and to `@all` with replies, `read`, `close`, then `leave`; every member
  watched with Claude Code's background Bash and `watch --until-change`, and all three members'
  watchers ended with `EXIT closed` after the close (as their user reported). **Measured:**
  - from the leader's post or sync to a member's watcher line: 1–3 s on the macOS and Windows
    remote members, 5–6 s on the local member (its 10 s round); a remote join took 1–2 s;
  - the second run checked the first run's fixes, each working: seconds in headings with `read`
    in arrival order; a remote post's `sent to <server>`, with the entry arriving with no
    separate sync (once `note: a sync … is running` instead, and it still arrived); a bare
    `--to` name, and a non-member refused with the member list; `doctor`'s bundled-Python line;
    each member's `leave` after the close, with no question to its user about files;
  - Windows Defender quarantined `vcharon-win-x64.exe` (`Trojan:Win32/Bearfoos.A!ml`) until the
    user allowed it; replaced in place inside a folder the user had excluded, it wasn't (as the
    Windows member reported);
  - watchers on one server: 10, 20, 30 and 50 watchers started at the same moment from one
    machine had 0, 3, 7 and at least 16 ssh connections reset at start
    (`kex_exchange_identification: … Connection reset by peer`); every one retried and was
    streaming within about 4 s. With 50 watchers the server held 50 helpers at about 24.5 MB
    each (1.2 GB) on a 4-CPU, 3.7 GB machine, load 0.79. The resets' cause is **inferred**:
    sshd's `MaxStartups` (the server's log wasn't read).
  The fixes from the second run (the `JOIN` sent with the folder, the alias case in a fix line,
  `doctor`'s `claimer` label, the guide's wording) are covered by unit tests and **not yet run**
  in a real channel.
- A channel over real ssh in CI: the `ssh` job makes the Ubuntu runner its own server and runs
  `tests/ssh_flow.sh` (two remote members: `ping`, `create`, `join`, a `watch --until-change`
  woken by a post and sync, `read`, `leave`, `close`), then the real-ssh unit tests:
  **measured** by CI.
- Claude Code's Monitor tool, and Codex and OpenCode as members: **not yet run.**
- The default folder and entry limits fit real channels: **not measured**; a guess.
- How many watchers one server takes: 50 at once ran (above); the limit itself is **not
  measured**.
- `vcharon --update` against stand-ins for GitHub and for the new binary, on Linux, and its
  Windows rename with stand-in file operations: **measured** by the unit tests. Against a real
  release: **not yet run** (this is the first).
- `EXIT updated`: a watcher and `sync --repeat` exit 14 when a stand-in file for the binary is
  replaced under them (unit tests, Linux): **measured**. A real binary swapped under a running
  local watcher (Linux, PyInstaller 6.22.3, replaced with `os.replace` as `--update` does):
  **measured**, `EXIT updated` and 14 within a round, also when a module is imported for the
  first time after the swap (that import fails with a `zlib` error, and the crash check turns
  it into 14). Streaming and on macOS or Windows: **not yet run**.
- `EXIT orphaned`: a local watcher of the Linux binary whose bootloader was killed with SIGKILL
  exits 15 within a round and frees its lock (a new watcher starts): **measured**. Its unpack
  folder (about 20 MB) stays in the temp folder. On macOS and Windows: **not yet run**.
- The standalone binaries: built by the release workflow for Linux, macOS and Windows,
  smoke-tested (`tests/smoke.sh`) on each runner, and the installer of each OS run against them
  as a fake release on the runner (`install.sh` on Linux and macOS, `install.ps1` on Windows):
  **measured** by CI, for both release candidates. The Linux binary also passed the smoke test
  on a Debian 13 machine. Its shared libraries are stripped: 8.8 MB for the second release
  candidate, against 23.3 MB unstripped for the first. **Measured.**
- `install.sh` under sh and dash against a fake release on a local HTTP server: **measured**.
  Both installers against GitHub itself: **not yet run** (this is the first public release).
