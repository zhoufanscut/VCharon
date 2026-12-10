# JSON: schema-1 contract and payload shapes

Reference for `--json` output across all structured `vcharon` verbs. For the core operating
contract, run `vcharon agent-guide`.

## Envelope rules (schema 1)

Every `--json` run prints **one JSON object on stdout** with **empty stderr** on both success and
failure (`-v --json` stays silent on stderr; full logs go to `vcharon.log`):

- Always carries `"schema": 1` and `"ok": true | false`. When `"ok"` is `false`, `"error"` (`str`),
  `"message"` (`str`), and `"fix"` (`str | null`) are always present (with optional `"tail"` and
  `"log"`).
- Ctrl-C exits `130` with empty stderr:

```json
{"schema": 1, "ok": false, "error": "interrupted", "message": "interrupted", "fix": null}
```

- `--json` on text-only verbs (`agent-guide`, `watch`, `sync`, `key`, `skill install`) exits `3`
  with `error: "config"`, `message: "--json is not supported by <verb>"`, `fix: "leave out
  --json"`.
- Detection is token-aware: `--help`/`-h`/`--version`, option values (`--title --json`), and args
  after `--` stay plain text.
- Paths stay whole (no `~` shortening in JSON); machine IDs are hashed.
- Partial failures merge `ok: false`, `error`, `message`, `fix` into the domain payload: `doctor`
  (`"doctor_failed"`), `read` (`"not_found"`, `missing`), `prune --yes`, `unwatch` timeout,
  `create`/`join`/`leave` sync failure (`synced: false`), `lead take` mid-takeover failure, and
  `update`.

## Examples

```sh
vcharon doctor --server devbox --json
vcharon join myapp --server devbox --json
vcharon whoami myapp --json
vcharon read myapp --to-me --last 10 --full --json
vcharon post myapp --to @mac-web --title 'step 1 done' --body 'tests pass' --json
```

## Success payloads (all include `"schema": 1, "ok": true`)

- `setup`: `config`, `written`, `box`, `box_source`, `notes`
- `doctor`: `version`, `protocol`, `format`, `python`, `executable`, `os`, `command`, `install`,
  `helper_bundle`, `box`, `box_source`, `claimer_source`, `dirs`, `servers`, `failed`, `warnings`
  (`int` count, unlike warning arrays elsewhere), `checks`
- `ping`: `server`, `version`, `protocol`, `python`, `os`, `distro`, `user`, `home`, `machine`
  (hashed/null), `connect_seconds`, `bundle_sent`, `echo_bytes`, `echo_seconds`, `total_seconds`,
  `warnings` (`[{code, message, fix}]`)
- `update`: `current`, `install`, `path`, `rc`, `update_available`, `latest`, `tag`, `prerelease`,
  `url`, `changed`, `confirmed`, optional `command`/`previous`/`installed`/`verified`/`skills`
- `list`: `server`, `root` (`"both"|"home"|"shared"`), `channels`, `others`, `shared`
- `prune`: `server`, `days`, `yes`, `root`, `members`, `idle_channels`, `shared`
- `create`/`join`: `action` (`"create"|"join"|"rejoin"`), `channel`, `name`, `project`, `role`,
  `leader`, `term`, `founder`, `kind`, `mode`, `server`, `shared`, `folder`, `format`, `limits`,
  `synced` (`bool|null`), `entries`, `not_shown`, `next`, `notes`
- `leave`/`close`: `action` (`"leave"|"close"`), `channel`, `name`, `leave_entry_id`, `synced`,
  `deleted`, `removed`, `notes`
- `lead offer`: `action` (`"offer"`), `channel`, `name`, `target`, `entry_id`, `sent`, `warnings`,
  `next`
- `lead take`: `action` (`"take"`), `channel`, `name`, `term`, `mode` (`"offer"|"gone"`),
  `plan_entry_id`, `leader_entry_id`, `sent`, `warnings`, `next`
- `whoami` (with `C`): `channel`, `name`, `project`, `role`, `leader`, `term`, `founder`, `leads`,
  `mode`, `server`, `shared`, `folder`, `tree`, `kind`, `box`, `box_source`, `members` (each:
  `name`, `agent`, `box`, `os`, `leader`, `newest`, `watched`, `watch_every`, `left`, plus
  `presence` in lobby); bare: `box`, `box_source`, `project`, `role`, `name`, `channels`
- `post`: `channel`, `id`, `title`, `file`, `to`, `re`, `time`, `sent` (`bool|null`), `server`,
  `removed`, `warnings` (`[{code, message, fix}]`; send failure stays exit `0`, `ok: true,
  sent: false`)
- `read`: `channel`, `leader`, `term`, `folder`, `synced`, `members`, `member_info`, `count`,
  `entries` (`{time, id, name, number, to, re, title, file, header, body}`), `notes`, `missing`
- `unwatch`: `channel`, `name`, `running`, `stopped`, `taken`, `pid`
