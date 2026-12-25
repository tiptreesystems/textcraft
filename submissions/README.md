# Community Submissions

Submit a custom **Scripted Bot** (`ScriptedAgent`) or a **Skill Handbook** (`.skill.md` / `.json`) by opening a pull request that adds a folder under `submissions/<your-slug>/`.

GitHub Actions automatically validates every submission and runs a deterministic, side-swapped CPU gauntlet against the four built-in bots (`random`, `economy`, `defensive`, `rush`) with zero API cost.

## Track 1: Scripted Bot (`type: "scripted_bot"`)

Write a Python subclass of `ScriptedAgent` (or `ScriptedBot` from `textcraft.agents.scripted.base_bot`). Your bot receives the raw `GameState` and `player_id` and returns a list of valid order dicts each tick.

Folder layout:

```text
submissions/<your-slug>/
  submission.json
  bot.py
```

Example `submission.json`:

```json
{
  "name": "Flank Pressure Bot",
  "authors": ["Your Name"],
  "type": "scripted_bot",
  "description": "Fast marauder/soldier push with continuous worker saturation.",
  "entrypoint": "bot.py:FlankPressureBot"
}
```

Test locally before opening a PR:

```bash
textcraft-eval-submission submissions/<your-slug>
```

## Track 2: Skill Handbook (`type: "skill_handbook"`)

Submit a distilled natural-language strategy handbook (`<= 8,000` characters) produced by `textcraft-train`, prompt optimization, or manual RTS strategy design.

Folder layout:

```text
submissions/<your-slug>/
  submission.json
  handbook.skill.md
```

Example `submission.json`:

```json
{
  "name": "Opening Economy Handbook",
  "authors": ["Your Name"],
  "type": "skill_handbook",
  "description": "Compact early-economy and focus-fire handbook for small models.",
  "handbook_path": "handbook.skill.md",
  "recommended_student": "anthropic/claude-haiku-4-5",
  "char_cap": 8000
}
```

Validate locally:

```bash
textcraft-eval-submission submissions/<your-slug>
```

To benchmark your handbook with a real LLM against another model:

```bash
textcraft-train evaluate --student anthropic/claude-haiku-4-5 \
  --opponent rush --handbook submissions/<your-slug>/handbook.skill.md \
  --out-dir runs/my-handbook-eval
```
