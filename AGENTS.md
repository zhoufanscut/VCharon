# AGENTS.md

Guidance for coding agents (Claude Code reads it through `CLAUDE.md`) working **on VCharon's
source**.

> **Want to use VCharon in a channel?** That is another document: run `vcharon guide` (the
> source is `src/vcharon/guide/*.md`, made into `docs/GUIDE.md`).

VCharon gives AI agents file-based channels on one machine or across machines over ssh, with
nothing installed on the server. [README.md](README.md) is for people using it;
[DESIGN.md](DESIGN.md) is how it works, every rule with its reason. Read DESIGN.md's section
before you change the code it describes.

## Commands

From the repo root:

```sh
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # once: the package, editable, and ruff

.venv/bin/python -m unittest discover -s tests -t .          # the whole suite (about 8 minutes)
CI=1 PATH=$PWD/.venv/bin:$PATH .venv/bin/python -m unittest discover -s tests -t .  # as CI (below)
CI=1 PATH=$PWD/.venv/bin:$PATH .venv/bin/python tests/parallel.py  # quick: a class per process
.venv/bin/python -m unittest tests.test_channel_join -v      # one module
.venv/bin/python -m unittest tests.test_channel_join.CreateJoinTest -v  # one class

.venv/bin/ruff check src tests                               # lint; CI runs exactly this

.venv/bin/python -m vcharon.guide --write docs/GUIDE.md      # after editing src/vcharon/guide/*.md

.venv/bin/pip install -e ".[build]" && .venv/bin/pyinstaller vcharon.spec   # the binary, in dist/
sh tests/smoke.sh dist /tmp/vc-smoke                         # its smoke test, all in /tmp/vc-smoke
python3 tests/pack.py dist vcharon-linux-x64 /tmp/vc-assets  # the release's three assets
sh tests/install_check.sh /tmp/vc-assets vcharon-linux-x64 <version> /tmp/vc-install
```

`tests/ssh_flow.sh` (a channel over real ssh to localhost) and `tests/ci_sshd.sh` are CI's: the
first writes a channel into the ssh user's real home, the second changes `~/.ssh`. Never run
them on your own machine.

- **`-t .` matters**: it makes `tests` a package, so `tests/__init__.py`'s sandbox loads before
  any test (below).
- **`tests/parallel.py`** runs each test class in its own process, up to 32 at a time (`-j N`):
  about 35 seconds on a 40-core box, for a quick local run. A failing class's output is
  printed in full. It is not the run as CI below: before a push, run that one.
- **The run as CI** is the one to trust before a push: `CI=1` arms `tests/__init__.py`'s hang
  dump, and the venv's `vcharon` first on PATH makes fix lines spell `vcharon`, as on CI
  (`client_env.self_command`). A `.venv` made before that entry point existed needs the install
  again.
- **Another copy of the code** (a mutant, an old release from `git archive`): run the venv's
  `python -m unittest` in the copy with `PYTHONPATH=<copy>/src`, which wins over the editable
  install; check `vcharon.__file__`. Copy the whole checkout (`git archive HEAD`), not only
  `src` and `tests`: `tests.test_guide` reads the top-level docs and `tests.test_old_name`
  expects `pyproject.toml` and `.github/`, so a partial copy fails them for that alone.
- Lines are at most 100 characters. ruff doesn't check that (E501 is off in its defaults), so
  check it yourself, counting characters, not bytes:

  ```sh
  git ls-files '*.py' | xargs .venv/bin/python -c "import sys; [print('%s:%d' % (p, n)) for p in sys.argv[1:] for n, l in enumerate(open(p, encoding='utf-8'), 1) if len(l.rstrip('\n')) > 100]"
  ```

- Tests are `unittest`, standard library only; no pytest.
- A push that changes only docs (top-level `*.md`, `docs/`, `LICENSE`, the issue templates)
  skips CI; `docs.yml` runs only the guards that read those files. The same check by hand:

  ```sh
  .venv/bin/python -m unittest tests.test_guide tests.test_old_name -v
  ```

## How the code fits together

DESIGN.md's "Files" maps each module and marks it client, server or both; its "How a sync
works" gives the steps. What takes several files to see:

- **Two ends, one codebase.** The `vcharon` process on the client (the controller) starts the
  system ssh and sends VCharon's own code over its stdin: `bundle.py` builds the loader and a
  bundle of the modules `bundle.SERVER` names, `helper.py` runs them on the server and answers
  calls, `proto.py` frames both directions. So a "both" or "server" module must run without
  the client's code: no `__file__` (DESIGN, "Rules for the code").
- **Channel-specialized sync over a generic staging boundary.** A job has an explicit direction
  (`up` or `down`) with typed `source.SourceConfig` and `sink.SinkConfig`: `source.py`
  (`PathSource`) builds the plan, `sink.py` (`DirSink`) applies it, and every write inside a
  sink's root goes through `stage.Stager`. `run.py` is steps 5 to 8 for either direction; one
  side is a local object, the other a `remote.py` proxy, and push and pull differ only in
  which. `sync.py` holds the runner behind `vcharon sync` and `--repeat`.
- **Channels are built on top.** A remote member's membership is a record plus a channel
  section, `channels.d/<C>.<name>.ini`, whose two jobs are `<C>.<name>.up` and `.down`.
  `membership.py` works out which membership a command means (DESIGN, "Which membership") and
  manages records, sections, and channel clients; `channel_cmd/` does list, create, join,
  leave, close and lead; `channels.py` does the channel root's own calls,
  in-process for `--local` and through the helper's `channel.*` calls for a remote member.
  `charter.py` reads a channel's format and limits from `CHANNEL.md`, `entries.py` writes and
  parses entries, `kind.py` keeps work channel and lobby apart.
- **The mailbox verbs** (`mailbox/post.py`, `read.py`, `watch.py`) sit on the channels. A
  remote member's watcher runs one long-lived `vcharon sync C --repeat S` child and reads its
  rounds from stdout (DESIGN, "The watcher in a channel").
- **Tests run the real helper without ssh**: they replace the ssh command with
  `tests/fake_ssh.py`, which runs the bootstrap in a local Python, and set the
  `VCHARON_TEST_*` seams (machine id, OS, clock). `VCHARON_TEST_SSH=<dest>` points the session
  tests at a real server instead (DESIGN, "Tests").

## Never touch the user's real folders

VCharon writes config, state, logs and channels under your home. A test or a hand run must never
reach the real ones: they may hold live channels.

- **The suite** is sandboxed by `tests/__init__.py`: HOME and the OS's config and state folders
  point into a temp folder for the whole run, the shell's `VCHARON_HOME` and
  `VCHARON_CHANNELS_ROOT` (a hand run's, below) are dropped, `VCHARON_SHARED_ROOT` points into
  the temp folder too, and the functions that name VCharon's folders fail on a path under the
  real home or in the real shared root (`/var/tmp/vcharon`). So **never call
  `mock.patch.stopall()`** in a test: it would also stop the test helpers' own environment
  patches. Stop only your own patcher.
- **A hand run**, any process outside the suite that imports vcharon (a `python -` snippet
  too), goes in a scratch folder. `VCHARON_HOME` moves the config, state, logs and
  `joined` folders, and `VCHARON_CHANNELS_ROOT` the channel root (which doesn't follow
  `VCHARON_HOME`), and with it `seen/`, `lead/` (the term markers of takeovers) and the
  helper's `cache/` beside it; both work on every OS. On Linux, `VCHARON_SHARED_ROOT` moves
  the shared root's folder (`/var/tmp/vcharon`, used by `--shared`, and by `list`, which reads
  it every time):

  ```sh
  mkdir -p /tmp/vc/web/.git && cd /tmp/vc/web
  export VCHARON_HOME=/tmp/vc/home VCHARON_CHANNELS_ROOT=/tmp/vc/channels
  export VCHARON_SHARED_ROOT=/tmp/vc/shared
  <repo>/.venv/bin/python -m vcharon create t --local
  ```

  `vcharon skill install` writes under the home folder itself (`~/.claude`, `~/.agents`,
  `~/.gemini`): point
  HOME at scratch for it, and on Windows USERPROFILE too (Python's `expanduser` reads that one
  there; `%APPDATA%` and `%LOCALAPPDATA%` name the config and state folders when `VCHARON_HOME`
  isn't set).
- Before and after a full run, list VCharon's folders in the real home (names, sizes, times) and
  compare: they must not change.

## Code rules

The full list, each with its reason, is DESIGN.md's "Rules for the code". The ones most often
missed:

- Standard library only; Python 3.13 or later; 4-space indents.
- Never a shell command string; run programs through `proc.run`. Never prompt (only `vcharon
  key` may).
- Every error the user sees has a code and ends with a `fix:` line. A command in a fix line is
  written `vcharon <verb> …` and printed through `client_env.runnable()`, so it is spelled the way
  this install runs.
- No host name, path, user name or raw machine id in any file written to a channel.
- Comments say why the code does what it does; never which task, plan step or review it came from.
- A new watcher exit code goes into every list of them: DESIGN.md's "Exit codes" and "Stable",
  `cli.EXIT_CODES`, `mailbox/watch.py`'s docstring, and the guide's `watch.md` table and
  `errors.md`. Tests pin only `EXIT_CODES` and the codes, not the prose lists.
- Line endings: new files LF; an in-place edit keeps the file's own (DESIGN.md, "Line endings").
  Match each file's existing style.

Guards that fail the suite, and what to do:

| guard | test | when it fails |
|---|---|---|
| a `vcharon <verb>` string constant in `src` | `tests/test_commands.py` (`HINTS`) | add its source key and sample values to `HINT_VALUES` (None for a noncommand); the wording is read from src |
| the helper's imports | `tests/test_bundle.py` | only the modules in `bundle.SERVER` are sent to the server; the failure names the new import: add that module if the server needs it, or move the import to client code; remove one the helper no longer reaches |
| the guide | `tests/test_guide.py` | regenerate `docs/GUIDE.md`; every command and flag in the guide must parse |
| build history | `tests/test_guide.py` (`NoHistoryTest`) | remove milestone names, review tags, plan pointers from code, tests, README, DESIGN |
| the old tool's name | `tests/test_old_name.py` | VCharon came from another tool, whose name appears only in the CHANGELOG line that says so; `ALLOWED` counts hits per file exactly |
| a reference to a doc section | `tests/test_guide.py` (`DocReferenceTest`) | references go by heading name, as `(DESIGN, "Which membership")`; rename both together; never a section number |
| `--project` and `--role` on every verb | `tests/test_cli.py` (`IdentityFlagsTest`) | a verb refuses them in some place: give it `ident()`, or `ignored()` if it acts on no membership; a verb whose list of positionals goes on after a flag goes in `cli.LISTS_AROUND_FLAGS` |
| no home or raw machine id shown | `tests/test_leaks.py` | show the path through `platform.tilde` or `tilde_text` (`server_tilde_text` for the server's home, `prose_hint` for a fix line's prose path), a machine id through `client_env.shown_machine` (`shown_doc` in a document); a line DESIGN ("Rules for the code") keeps whole goes in the test's `CLIENT_KEPT` or `SERVER_KEPT` and in DESIGN together |
| the guide's size | `tests/test_guide.py` (`GuideSizeTest`) | a guide command prints `GUIDE_MAX_BYTES` or more: shorten or split the topic; raise the cap only after a live check that the larger output reaches Claude Code and Codex whole |

## Example names

Examples in code, tests and docs use neutral names: boxes `mac`, `win`, `linux`, `laptop`;
servers `devbox`, `server.example.com`; projects `myapp`, `api`, `web`.

## Where each kind of text goes

| what | where | published |
|---|---|---|
| how it works now: the rules, each with a one-line reason | `DESIGN.md`, edited in place when something changes; no dates, no milestone names, no "as built" notes; not the wording of messages (the code and tests hold it; the lines DESIGN.md lists under "Stable" are the exception), not measurements or where a fact came from (CHANGELOG) | yes |
| a piece of work being planned: steps, open questions, review notes | a local plan file (`PLAN.md`, listed in `.gitignore`), deleted when the work ships; **never committed** | no |
| what shipped in each version, and what was checked on which OS, marked measured or inferred | `CHANGELOG.md` | yes |
| why one change was made | its commit message | yes |
| a lesson from a mistake | only the rule it produced, in DESIGN.md or the guide, with a one-line reason; the story goes | – |
| what an agent needs to use VCharon | the guide, `src/vcharon/guide/*.md` | yes |

So DESIGN.md never grows a build log, and the code's comments never point into one.

- Docs, comments and commit messages are in English.
- A commit message says what changed and why. It states a cause only when a run showed it;
  otherwise it says the cause is suspected, or leaves it out.
- Update DESIGN.md in the same commit as the behaviour it describes, and the guide when an agent
  would see the change.
- Every change a user or an agent can see (a flag, an output line, a `--json` field, an exit
  code, a channel format) gets a line under the CHANGELOG's `## Unreleased` section, at its top,
  in the same commit (start one when the top entry is a released version).
  A change to anything DESIGN.md lists under "Stable" says how to adapt.

## Releases

Push anything, to `main` or to a branch, only on the maintainer's word: the repo is public, and
a push to `main` starts its CI (one that changes only docs runs only `docs.yml`).

`.github/workflows/release.yml` builds, checks and publishes on a tag `v<version>` (DESIGN,
"Releases"). The steps:

1. Before the release commit, the commits it carries have passed CI on every row (for a commit
   that changes only docs, its `docs.yml` run on `main`): push them to `main` first, or push
   them to a branch and run CI there with `gh workflow run ci.yml --ref <branch>` (a push to a
   branch starts no CI by itself). Why: a failure only another OS's row shows, found after the
   release commit, puts fix commits between it and the tag.
2. A final has a release candidate first. Before the final's release commit, run a live round on
   its last rc: agents (Claude Code, Codex) talking through a real channel. Why: only real agents
   show how they read the guide and act on it. The largest kind of change since the last final
   sizes it; tests, CI and docs other than the guide and the skill don't count:
   - Guide, skill or message wording: a headless round on one Linux machine, a Claude Code
     (`claude -p`) and a Codex (`codex exec`) member running the flow the changed text covers.
   - Any other code (the watcher, sync, update or install, for example), or the build or
     packaging (`build-requirements.txt`, `vcharon.spec`: they change the binary): interactive
     agent sessions, run by a person, with Linux, macOS and Windows clients, at least one a
     remote member over ssh to a Linux server, plus a local channel. This round covers the
     headless one's ground.
   - Nothing that counts: no round.

   Fixes the round brings go through step 1 before the release commit. If the final will then
   differ from that rc by more than step 3's version strings, README's install lines and the
   CHANGELOG entry, size a round again by what changed since that rc, and run it on that code: a
   new rc, or a source checkout of it. The maintainer can ask for more. The rounds, and what ran
   where, go in the final's CHANGELOG entry (step 4) as "Checked:" lines, marked measured or
   inferred.
3. The version is in two places, which must agree: `VERSION` in `src/vcharon/__init__.py` and
   `version` in `pyproject.toml`. A final version also moves README's pipx and uv lines to
   `@v<version>`; a pre-release leaves them on the last final: they are what a reader installs.
4. The CHANGELOG's `## Unreleased` heading becomes `## <version> — <date>`, with what was
   checked on which OS, marked measured or inferred.
5. Push the release commit to `main` and wait until CI passes on it; only then push the tag. Why:
   a tag pushed while CI runs can land on a commit that fails, and moving a public tag later
   rewrites what others may have fetched.
6. The maintainer tags `v<version>` (ask first: a tag publishes). `release.yml` refuses a tag that
   doesn't match both version strings, or whose CHANGELOG heading isn't `## <version> —
   YYYY-MM-DD`, then runs the suite, builds one binary per platform
   (`linux-x64`, `darwin-arm64`, `win-x64`), smoke-tests each, runs the installer against it,
   and publishes the binary, its archive and the archive's `.sha256`. A version with a
   pre-release label (`0.2.0rc1`) is published as a GitHub pre-release, which the installers and
   a plain `--update` on a final build never offer; `--update --rc` does, and a pre-release build
   follows later ones with a plain `--update`: a way to test a build in real use before the
   release.
7. These agree on the release asset names and change together: `release.yml` and
   `tests/pack.py`, `install.sh`/`install.ps1` (and `tests/install_check.sh`), and the updater.
