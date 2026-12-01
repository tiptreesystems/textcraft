# Agents, prompts, and call reliability

[Documentation index](README.md)

## Agent interface

Implement `Agent.get_orders(self, state: str)` for a text-based player. Each tick
it receives the seat's rendered observation and returns a list of order dictionaries.
An empty list leaves standing orders in effect. Scripted bots implement
`ScriptedAgent.get_orders(self, game_state, player_id)` and receive the raw game state.
See the [agent interfaces](../textcraft/agents/base.py) and [order reference](orders.md).

## LLM implementation and configuration

[LLMAgent](../textcraft/agents/llm_agent.py) assembles the request, calls
LiteLLM, parses the response, and processes scratchpad updates and team chat.
The engine validates the remaining game orders. The [configuration model](../textcraft/agents/llm_types.py)
lists the available Python settings. To configure an entrant in a tournament,
add its settings to the [player roster](tournaments.md#example-player-roster).
Replace `provider/model` with your LiteLLM model identifier.

```json
{
  "id": "my-entrant",
  "model": "provider/model",
  "enable_scratchpad": true,
  "history_window": 1,
  "max_tokens": 10240,
  "urge_action_max_tokens": 4096,
  "max_retries": 5,
  "max_turn_time": 600.0,
  "litellm_extras": {}
}
```

Use `litellm_extras` for provider-specific options such as reasoning effort.
`max_turn_time` can be set per player. Set the provider request timeout on the
runner with `--tick-timeout`. Check the runner's `--help` for defaults.

## What the model receives

The [bundled rules](../textcraft/agents/system_prompt.md) cover units, structures,
research, economy, combat, terrain, and the order format. The agent adds instructions
for the enabled scratchpad, observation memory, team vision, and chat settings.
The game renders numeric values in the rules from the active
[balance configuration](../textcraft/config/balance.yaml).

The `Match info` block identifies the seat, map, dimensions, objective, and tick
limit. In 1v1 it identifies the opposing seat. In team games it lists the teams
and players, marks the reader's seat, and updates the roster when a player is defeated.
The match and tournament CLIs hide model names by default. Use `--no-anonymous`
to show them. A tournament player's explicit `anonymous` setting overrides the
match default. If you construct `LLMAgentConfig` directly, set `anonymous=True`
to hide names.

## Context window management

- `--history-window N` includes the current turn and up to `N−1` previous turns. A previous turn contributes its user prompt and a compact summary of the orders. With the default of 1, the agent sees only the current turn in this window.
- `--order-history-window N` retains up to `N` recent order summaries in a separate recap after the turn history is trimmed. The default of 0 disables the recap.

Both settings can be overridden in a tournament player entry. A configured skill
handbook and the current scratchpad are sent separately from the sliding window.
For the team conversation history setting, see [team play](team-play.md).

## LLM retries, timing, and call logs

One player turn may contain multiple sequential `litellm.completion()` attempts. Timeout, transient provider, unsupported-temperature, and parse failures share one `max_retries` budget (default **1**, meaning one retry after the initial attempt). A parse retry appends a correction prompt; a temperature retry omits the rejected parameter.

When `urge_action_max_tokens > 0`, an output-limited response that does not
contain one complete JSON order array receives one immediate recovery request.
The request repeats the original messages, adds one canonical readable
reasoning representation when available plus the exact partial response, and
instructs the model to return JSON orders immediately. It uses the original
model and provider-specific thinking configuration unchanged, with
`urge_action_max_tokens` as its new-output allowance. This first recovery call
does not consume `max_retries`; any further recovery attempt does.

Ordinary retries use staged jitter backoff; the first capped-output recovery above is immediate. With `retry_initial_seconds=4`, the random wait ranges are `4–16s`, `8–32s`, then `16–64s` for every later retry; `retry_max_time=64` caps each individual wait. `max_turn_time=300` is checked before starting another attempt against cumulative turn wall time, including calls, backoff waits, and local processing. If exceeded, the pending retry is abandoned. Provider SDK retries can happen inside one LiteLLM call with a different policy and are not individually counted by this application-level budget.

`tick_timeout` is passed to LiteLLM as the provider request timeout; it is not a strict outer deadline around the complete Python call, so measured `litellm.completion()` wall time can be slightly higher. Text agents run concurrently within a tick, with sequential retries for each player. The engine advances only after all active players finish their turns.

With call logging enabled, each `call_NNNN.json` covers one LLM decision.
The `messages` field shows the request from the final attempt. Timing, cost,
and error counts aggregate attempts for that turn. Scheduled handicap skips do
not call the model or write a call file.

| Field | Meaning |
|-------|---------|
| `timeout_error_count` / `provider_error_count` / `temperature_error_count` / `parse_error_count` | Per-turn counts of matching errors, including the final error that does not trigger another retry |
| `error_events` | List of `{attempt, elapsed_seconds, error_kind, error_type, error_message}` |
| `error_kind` | One of `timeout`, `provider`, `temperature`, `parse`, `fatal`, `turn_timeout` |
| `provider_final_error` | `true` when the turn ends on a provider/API error or a turn-budget abandonment; exhausted parse failures stay `false` |
| `response_cost_usd` | Sum of available numeric attempt costs, or `null` if none are available |
| `provider_call_elapsed_seconds` | Cumulative wall time inside all `litellm.completion()` calls |
| `provider_retry_wait_seconds` | Cumulative backoff sleeps |
| `output_limit_recovery` | Cap detection, allowance, original usage/cost, recovery-call usage/cost, retry-quota use, and outcome |
