# Extending TextCraft

[Documentation index](README.md)

## Add a bot

Subclass `ScriptedAgent` from [base.py](../textcraft/agents/base.py), set a `name`,
and implement `get_orders(game_state, player_id)`, which returns a list of
[orders](orders.md). [base_bot.py](../textcraft/agents/scripted/base_bot.py) has
helpers for economy, production and combat. Register the class in
[scripted/\_\_init\_\_.py](../textcraft/agents/scripted/__init__.py) and use its
name as a player in any command.

## Add an agent

Any LiteLLM model works without code. For a custom agent, implement
`Agent.get_orders(state)`, which receives the text observation and returns orders,
and pass it to [`TurnManager`](../textcraft/engine/turn_manager.py) directly, or
return it from `make_agent` in [match.py](../textcraft/tournament/match.py) to use it
in tournaments.

## Change the prompts

The rules and the optional sections (scratchpad, team play, chat) are Markdown
files in [textcraft/agents/](../textcraft/agents/). [llm_context.py](../textcraft/agents/llm_context.py)
assembles them.

## Add a map

Put a JSON file in [textcraft/maps/pool/](../textcraft/maps/pool/) and pass its file
name without the extension to `--map` or `--maps`. The [map guide](maps.md#json-schema-and-loading)
describes the fields.

## Change the balance

Unit stats, costs, upgrades and combat rules are in
[balance.yaml](../textcraft/config/balance.yaml). The same file fills the numbers
in the agents' rules, so the game and the prompt stay in agreement. To try a
variant without editing it, write a YAML file with only the values you want to
change and point to it:

```bash
TEXTCRAFT_BALANCE_CONFIG=my_balance.yaml textcraft-match --player1 economy --player2 rush
```

Replays record the balance settings they were played with.

## Add a teacher

Teacher models are profiles in
[codex_profiles.json](../textcraft/teacher/codex_profiles.json). Add an entry and
pass its name to `textcraft-train train --teacher`.

## Versions

```bash
python -c "from importlib.metadata import version; print(version('textcraft'))"
```

Replays record `game_version`, `git_commit` and `git_dirty` under `config`, and
tournament reports record them at the top level. Outside a Git checkout the Git
fields are null. Change `GAME_VERSION` in [version.py](../textcraft/version.py)
when you change the rules, so that your games can be told apart.

## Build the package

```bash
python -m pip install -e ".[dev]"
python -m build
```
