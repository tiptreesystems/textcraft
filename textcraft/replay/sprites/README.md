# Replay sprites

Custom PNGs for the HTML replay viewer. They are **embedded into `replay.html`** when you generate it (not loaded from disk at view time).

## Layout

```
sprites/
  resource.png              # resource terrain tiles
  death.png                 # shown on the tick a unit/structure is destroyed
  units/
    worker.png
    scout.png
    soldier.png
    marauder.png
    striker.png
    enforcer.png
    tank.png
  buildings/
    command-center.png      # use hyphens; mapped to command_center in-game
    extractor.png
    barracks.png
    tech-lab.png
    machine-shop.png
    weapons-lab.png
```

- Recommended size: **20×20** pixels (one map cell). Other sizes are scaled.
- Do not rename files unless you also update game type ids (folder/file stems use hyphens, game uses underscores).

## Regenerate after editing sprites

From the repository root, pass the path to the saved game's `replay.json`.
This rewrites `replay.html` beside it with the current sprites.

```bash
python - logs/your-game-dir/replay.json <<'PYTHON'
import json
import sys
from pathlib import Path
from textcraft.tournament.replay import save_replay_html

path = Path(sys.argv[1])
save_replay_html(json.loads(path.read_text(encoding="utf-8")), path.parent)
PYTHON
```

Missing sprites fall back to the original letter/color symbols on the map canvas (W, M, C, terrain colors, etc.). The replay **legend** uses the same embedded sprites when available.
