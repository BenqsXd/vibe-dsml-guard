# vibe-dsml-guard

A Vibe `post_llm` hook that stops DeepSeek tool-call markup from ending your turns.

When a DeepSeek model served through the Mistral API decides to call a tool, the
reply sometimes arrives as **text** containing the model's native tool-call
markup instead of as a tool call:

```
**Master is f60c5285** — round 36 and its close documents are both on master. Writing the handoff block.

</｜DSML｜parameter>
</｜DSML｜invoke>
</｜DSML｜calls>
```

The bar character is a fullwidth vertical line (`U+FF5C`), and the spacing of the
tags varies. Vibe does not know this syntax, so it sees a reply with no tool
call: the agent loop has nothing to execute and the turn ends as `completed`.
The work stops mid-task and the tags sit in the transcript.

It then gets worse. The message is committed to the transcript and replayed as
assistant history on every later request, so the model reads its own broken
fragment as precedent. In the sessions this was diagnosed from, one session
produced the pattern 27 times, always as the last message of a turn.

That is what this hook prevents.

## How it works

Vibe's `post_llm` hook runs after each model response, before the agent acts on
it. A hook that answers `{"decision": "deny"}` makes Vibe **retry the same
response**, with your reason injected as feedback. The guard uses that:

- It denies only when the reply has **no tool calls** and its tail carries
  tool-call markup (fullwidth bar, ASCII bar, or bare closing tags).
- The model is told to re-issue the action as a real tool call. The turn
  continues instead of ending.
- The rejected text is never committed, so the transcript is not primed with it.

Guards against the guard being a problem:

| Property | Behavior |
| --- | --- |
| Real tool calls present | accepted untouched |
| Markup in prose or an XML example | accepted, only the reply tail is inspected |
| Model stuck in the pattern | at most 4 retries per turn, then accepted |
| Hook crashes, times out, bad JSON | accepted — the turn never wedges |
| Feedback text | never quotes the raw tags, so it cannot seed the pattern |

Overhead is about 100 ms per model call, in line with other Python hooks.

## Install

Requires Python 3.8+ (3.11+ recommended) and Vibe with hook support
(`~/.vibe/hooks.toml`).

```bash
git clone https://github.com/BenqsXd/vibe-dsml-guard
cd vibe-dsml-guard
python install.py
```

The installer:

1. copies `dsml_guard.py` to `~/.vibe/hooks/dsml_guard.py`;
2. appends one `[[hooks]]` entry to `~/.vibe/hooks.toml`, backing that file up
   first;
3. writes the entry between marker comments so it can be removed cleanly.

It is idempotent: running it again updates the entry instead of adding a second
one, and it never duplicates an entry you wrote by hand. Use
`--vibe-home /path/to/.vibe` to target another configuration.

Open a new Vibe session afterwards — hooks are read at session start.

### Install by hand

Copy `dsml_guard.py` to `~/.vibe/hooks/` and add this to `~/.vibe/hooks.toml`,
replacing the path with the absolute path to the script:

```toml
[[hooks]]
name = "dsml-guard-post-llm"
type = "post_llm"
command = "python \"/home/you/.vibe/hooks/dsml_guard.py\""
timeout = 10.0
description = "Retry a reply whose tool call arrived as text markup"
```

Keep the surrounding quotes: the command runs through a shell, so a path with
spaces needs them.

## Verify

```bash
python tests/test_guard.py
```

Expect `N passed, 0 failed`. The suite runs the hook as a subprocess against the
exact observed residue, a clean reply, a reply with real tool calls, ASCII and
bare-tag variants, an unrelated XML example, malformed stdin, the retry cap, and
the installer's install / reinstall / uninstall paths.

When the guard fires in a live session you will see this notice in the
transcript:

> Guard: the reply ended in tool-call markup with no tool call; asked for a retry.

## Uninstall

```bash
python install.py --uninstall
```

This removes the managed entry and the hook script, leaving other hooks alone.
If the entry was added by hand, it is left in place and the script reports it so
you can delete it yourself.

## Limits

- It cannot repair transcripts that already contain leaked fragments; those
  messages keep being replayed. Start a fresh session, or compact, to get away
  from a poisoned one.
- It does not fix the provider-side parser that turns a tool call into text. It
  only keeps that failure from ending your turn.
- It applies to every model, not only DeepSeek, because the hook payload carries
  no model field. That is safe: Vibe never generates this markup, so clean
  replies and other models never trigger it.

## Background

The diagnosis came from Vibe's own session store: the stored assistant messages
end in the three closing tags with nothing before them, the turn checkpoint
records `outcome: {"type": "completed"}` with zero tool calls, and the provider
reported a plain `stop` finish reason — so the adapter's repair path
(`align_finish_reason` in the bundled `vibe/adapters/_tool_call_finish.py`)
silently passed the reply through as a normal answer. The system prompt contains
none of this markup, so it is the model's own syntax, not an imitation.

Across the affected sessions: 33 assistant messages carried the residue, 32 of
them were the last message of a turn, and 40 copies appeared in outgoing
requests as replayed history.

## Compatibility

Tested against `mistral_vibe` 3.2.1 in Vibe Desktop on Windows. The hook contract
it relies on (`post_llm` with `deny` → retry) is Vibe's documented hook
behavior, so it should work anywhere that support exists.

## License

MIT — see [LICENSE](LICENSE).
