# Skill handbooks and teachers

[Documentation index](README.md)

## Gameplay skills

A skill handbook supplies advice from earlier games. A 1v1 tournament loads the
selected handbook into that player's LLM context for each decision. Set
`skills` on the [player roster entry](tournaments.md#example-player-roster).
This example entry uses an existing Markdown file. Replace `provider/model` with
your LiteLLM model identifier.

```json
{
  "id": "student",
  "model": "provider/model",
  "skills": {"path": "handbooks/student.md"}
}
```

Relative paths are resolved from the directory where you launch the runner. For
a stored generation, use `{"lineage_id": "student", "generation": 3}` as the
value of `skills`. This reads `data/skills/store/student/gen_3.json`. Set
`store_dir` in the same object to use another store. Omitting `generation`
selects the latest stored generation.

## Train a handbook

`textcraft-train train` repeats three steps for each generation:

1. The student plays one game against each opponent, using the latest handbook.
2. The teacher reads all of the student's games so far. The games are anonymized
   and unordered, and the teacher sees no earlier handbook.
3. The teacher writes a new handbook from scratch.

```bash
textcraft-train train --student haiku-4.5 \
  --players-file main_experiments/skills/players.json --out-dir runs/haiku
```

`--student` is a player id from `--players-file` or any LiteLLM model name. By
default it trains for twelve generations on `simple_2p` against the four scripted
bots, with at most eight skills and 8,000 characters per handbook. Opponents can
also be models or other players in the roster. Handbooks are saved under
`handbooks/student/` in the output directory as `gen_N.json` and as readable
`gen_N.skill.md`. Rerun the same command to continue an interrupted run.

## Evaluate a handbook

```bash
textcraft-train evaluate --student haiku-4.5 --opponent sonnet-5 \
  --players-file main_experiments/skills/players.json \
  --handbook runs/haiku/handbooks/student/gen_12.json --out-dir runs/haiku-g12-eval
```

Each seed is played from both seats (ten seeds by default). Omit `--handbook` to
measure the student without one. Use a new `--out-dir` for every evaluation.

## Teacher setup

The teacher runs in a read-only sandbox with four tools limited to the
anonymized training games:

| Tool | Function |
| --- | --- |
| `list_games` | List the games it may read |
| `read_file` | Read a range of lines from one file |
| `grep_logs` | Search the logs |
| `write_handbook` | Submit the handbook |

### Native LiteLLM backend (recommended)

Any LiteLLM model with tool calling works directly without installing Codex CLI:

```bash
textcraft-train check --teacher anthropic/claude-sonnet-4-5
textcraft-train train --student anthropic/claude-haiku-4-5 \
  --teacher anthropic/claude-sonnet-4-5 --out-dir runs/haiku
```

Pass `--teacher-backend litellm` if you want to run a named profile from
[codex_profiles.json](../textcraft/teacher/codex_profiles.json) through
LiteLLM instead of Codex CLI.

### Pinned Codex CLI backend (paper reproduction)

To reproduce the exact paper harness, install **Codex CLI 0.146.1**
([release](https://github.com/openai/codex/releases/tag/rust-v0.146.1)) and set
`OPENROUTER_API_KEY`. Set `TEXTCRAFT_CODEX_BINARY` if that version is not the
`codex` on your path, then check the setup without spending anything:

```bash
textcraft-train check --teacher sol --teacher-backend codex
```

`--teacher` selects a profile from
[codex_profiles.json](../textcraft/teacher/codex_profiles.json) (default `sol`,
GPT-5.6 Sol with high reasoning). The prompts are in
[textcraft/teacher/prompts/](../textcraft/teacher/prompts/).
