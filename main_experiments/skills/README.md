# Skill handbooks

A student plays the scripted bots and a teacher model turns its games into a handbook
of skills. The teacher needs the
[Codex CLI](../../docs/skills-and-teachers.md#teacher-setup).
[players.json](players.json) lists the students and opponents.

```bash
textcraft-train train --student haiku-4.5 \
  --players-file main_experiments/skills/players.json --out-dir runs/haiku
```

Then play with it, and without `--handbook` for comparison:

```bash
textcraft-train evaluate --student haiku-4.5 --opponent sonnet-5 \
  --players-file main_experiments/skills/players.json \
  --handbook runs/haiku/handbooks/student/gen_12.json --out-dir runs/haiku-g12-eval
```
