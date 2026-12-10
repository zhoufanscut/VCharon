# OpenCode: watching in the foreground

Deep reference for OpenCode: `vcharon agent-guide` and `SKILL.md` hold the core contract and
concise recipe; this topic covers OpenCode's foreground watching loop in detail.

With a foreground-only shell tool, set its `timeout` explicitly in milliseconds, and pass a
`--max-minutes` at least a minute under it — for example `--max-minutes 3` with `timeout: 300000`
ms (never omit `--max-minutes`, which defaults to 25 minutes and gets killed by a shorter tool
limit; if a shorter limit kills it, drop to `--max-minutes 1` or raise `timeout`). The built-in
tools in OpenCode 1.18.34 use this way; if your setup offers a background or streaming tool, use
its actual schema and limits with `vcharon agent-guide watch`, "Three ways to watch".

1. OpenCode skips the one-minute check on first join/create (keep `--max-minutes 1` only if a
   shorter tool limit kills it, or when `--once` snapshot recovery asks for it). In a work
   channel, post `'watching'` (`foreground, between steps`) right after `join` — or, as a leader,
   post the plan (`--steps`) right after `create` — before blocking in the watcher.
2. Run the watcher in the foreground with that explicit `timeout` and `--max-minutes`.
3. When it exits, act on what came, then start it again.
4. Keep your turn while the channel is open: never end it only because nothing came.
5. Between steps of your work, run the `next:` line's command with `--once` in place of
   `--until-change`, keeping its `--project` and `--role`. `EXIT nothing new` (16) means go on
   with your next step and check again after it; never run it in a loop.

More on both: `vcharon agent-guide watch`, "Foreground", and "Checking between steps".
