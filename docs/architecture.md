# Architecture

[Documentation index](README.md)

TextCraft separates the RTS simulation from its language interface. Game time
advances in discrete ticks. Text agents read an observation and submit a JSON
array of orders. An empty array leaves existing standing orders in effect.

## Execution path

```text
CLI / roster
  -> tournament schedule or direct match
  -> per-game engine + agents
  -> run scripted bots on the current state and render observations for text agents
  -> collect orders from text agents concurrently
  -> advance one tick using all players' orders
  -> replay / call logs / result
  -> tournament database entry and reports (tournament runners)
```

[`TurnManager`](../textcraft/engine/turn_manager.py) gathers each active seat's
orders before advancing the engine. [LLM agents](agents.md) handle inference
and retries. Tournament runners schedule matches and save results.

## Source map

| Path | Responsibility |
| --- | --- |
| `examples/` | Commands to play and run tournaments |
| `main_experiments/` | Leaderboard, 2v2 and skill training, with their rosters |
| [textcraft/config/balance.yaml](../textcraft/config/balance.yaml) | Shipped unit and structure stats, costs, upgrades, and combat rules used by the engine and agent prompts |
| `textcraft/engine/` | Pydantic state, maps, orders, movement, production, combat, vision and ticks |
| `textcraft/rendering/` | Fog-limited text observations, minimap and alerts |
| `textcraft/agents/` | Agent interfaces, LiteLLM wrapper, prompt templates and scripted bots |
| `textcraft/maps/pool/` | Checked-in map JSON files |
| `textcraft/tournament/` | Match execution, schedules, SQLite persistence, ratings and metrics |
| `textcraft/replay/` | State/chat capture, conversation repair, HTML rendering, viewer template and sprites |
| `textcraft/skills/` | Skill handbooks, game digests and prompt injection |
| `textcraft/teacher/` | Constrained teacher sessions, prompts, MCP tools and profile configuration |

## State, randomness and concurrency

Pydantic models hold the live state. Numeric player IDs are distinct from string
entity IDs and tournament entrant IDs. Configured game seeds drive game RNG and
schedule reproducibility. They do not make provider-generated text deterministic
or promise identical games across reruns: entity IDs are random and can break ties
differently, so two runs with the same seed may differ.

With parallel matchups, each matchup can run multiple games concurrently. The
total number of active games can therefore exceed the per-matchup concurrency setting.

When enabled in 1v1, player-relative coordinates apply to text observations and
incoming orders. Stored state and replays use world coordinates. Team games use world
coordinates for every seat.

See [engine](game-engine.md), [agents](agents.md), [team play](team-play.md), and
[tournaments](tournaments.md) for those contracts.
