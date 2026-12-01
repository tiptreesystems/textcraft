# Changelog

Changes to TextCraft's rules, one section per version. A minor version changes rules or
balance. A patch version fixes the engine to match the documented rules, which can
change game outcomes.

## [1.3.2] - 2026-10-14

- Attack pursuit searches the tile where a hidden target was last seen, not its real
  position. Seeing the target again resumes pursuit. A finished search without result
  clears the order and gives one `ATTACK_TARGET_LOST` alert.
- Explicit attacks need to see the target when firing, not only when the order is
  accepted. Pursuit follows the configured shared-ally-vision mode.
- High-ground resource tiles count as high ground for visibility and tank splash.

## [1.3.1] - 2026-10-10

- The early-draw check includes each unit's structure-damage multiplier, so games
  where a Command Center could still be destroyed are no longer ended early.
- One YAML file ([balance.yaml](textcraft/config/balance.yaml)) sets the gameplay values
  and fills them into the agents' rules. External profiles can override it. Values are
  the same as in 1.3.0.

## [1.3.0] - 2026-10-10

### Orbital strikes

- `launch_strike` needs one of your own living scouts within square range **6** of the
  target that is not already designating a strike. The nearest one is picked. Otherwise
  the order fails without spending resources or starting the cooldown.
- The scout is locked until impact or cancellation, and `move`, `attack` and `hold`
  orders naming it fail. Killing it cancels the strike, with no damage and no refund.
- Enemies see the launcher and the countdown, but not the target or the scout. A strike
  is cancelled when its owner is eliminated.

### Costs and stats

| | 1.2.0 | 1.3.0 |
| --- | --- | --- |
| Weapons Lab cost | 200 | 100 |
| Weapons Lab prerequisites | Tech Lab + Machine Shop | Machine Shop |
| Orbital strike cost | 150 | 100 |
| Orbital strike vs Command Center | never below 100 HP | full 200 damage |
| Tank cost / HP / damage | 100 / 60 / 12 | 75 / 45 / 9 |
| Tank build time | 5 | 7 |
| Tank damage to structures | ×1 | ×2 |
| Enforcer cost / HP / damage | 75 / 90 / 15 | 60 / 75 / 11 |
| Enforcer damage taken from unit attacks with range ≥ 3 | full | −20% |
| Marauder damage | 15 | 14 |
| Striker vs marauder / marauder vs striker | ×1.2 / ×0.8 | ×1.35 / ×0.65 |
| Command Center cost | 400 | 250 |
| Boosters cost | 50 | 75 |
| Home node on `simple_2p`, `simple_mounds_2p` | 2000 | 2400 |
| Home node on `simple_map_control_2p`, `king_of_the_hill_2p` | 800 | 1200 |

### Rules

- **Tech routing:** Boosters and Ordnance are researched at the Machine Shop, Optics and
  Plating at the Tech Lab. Enforcers and tanks are trained at the Barracks once a Machine
  Shop exists.
- **Build orders reserve their cost** when accepted, and fail if it is not available. The
  cost is refunded if no foundation is placed (`BUILD_CANCELLED`).
- **Automatic fire:** soldiers, marauders, strikers, enforcers and tanks that did not move
  and are idle or holding fire at a visible enemy unit in range. They do not chase or
  target structures. `hold` takes an optional `"fire": false`.
- **Boosters** speed only scouts, soldiers, marauders and strikers.
- **Plating** also upgrades existing units.
- **Early draw:** a Command Center game ends as a draw when no side can lose all its
  Command Centers before the tick limit. `MatchConfig.end_when_no_win_possible` turns it off.
- **Income** in the header is what workers deposited over the last 10 ticks.
- **Opponent names** are hidden from models by default; `--no-anonymous` shows them.
- **Ties** in automatic targeting are broken in each shooter's own frame, so mirrored
  positions pick mirrored targets. Scripted bots do the same.
- **Prompt:** the soldier is no longer described as the default unit.

## [1.2.0] - 2026-10-01

- **Optics:** vision bonus +2 → +1, for units only.
- **Scout attack range:** 1 → 2.
- **Construction:** the foundation is placed when the first worker arrives. Progress
  begins the following tick. Several workers share one foundation.
- **Cancellation:** construction refunds 75% of the unbuilt fraction; units and research
  refund 90% of their cost. Each order removes one queued item.
- **Tech routing:** all upgrades at the Tech Lab; enforcers and tanks at the Machine Shop.
- **Worker defense:** damage 0 → 2, range 0 → 1, cooldown 0 → 3, on `attack` orders only.
- **Command Center defense:** automatic gun with damage 3, range 4, cooldown 1.
- **Orbital strikes:** enemies no longer receive target coordinates. Targets outside the
  map are rejected.

## [1.1.1] - 2026-09-30

- Uphill attacks deal 25% less damage, as the rules given to models already stated. The
  downhill bonus and the structure exemption are unchanged. Ramps are neutral.

## [1.1.0] - 2026-09-30

| | 1.0.0 | 1.1.0 |
| --- | --- | --- |
| Marauder range | 4 | 3 |
| Marauder vs soldier / soldier vs marauder damage | +40% / −40% | +35% / −35% |
| Tank cost / HP | 150 / 45 | 100 / 60 |
| Enforcer cost / speed / HP | 100 / 1 / 80 | 75 / 2 / 90 |

| | 1.0.0 | 1.1.0 |
| --- | --- | --- |
| Tech Lab / Machine Shop cost | 200 / 200 | 100 / 100 |
| Weapons Lab cost | 500 | 200 |
| Orbital strike cost | 300 | 150 |
| Orbital strike vs Command Center | full 200 damage; can destroy | never reduces a CC below 100 HP; no effect at or below 100 HP |
| Optics / Plating / Boosters / Ordnance cost | 100 / 150 / 100 / 150 | 50 / 75 / 50 / 75 |

Replays and tournament reports record the game version and build.

## [1.0.0] - 2026-09-25

First version, used for the main experiments in the paper.

| Unit | HP | Damage | Range | Speed | Vision | Cooldown | Cost | Build time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| worker | 25 | 0 | 0 | 2 | 2 | 0 | 25 | 2 |
| scout | 20 | 3 | 1 | 4 | 6 | 2 | 25 | 2 |
| soldier | 40 | 10 | 2 | 2 | 3 | 2 | 50 | 3 |
| marauder | 30 | 15 | 4 | 2 | 4 | 2 | 60 | 3 |
| striker | 35 | 8 | 1 | 3 | 3 | 2 | 40 | 2 |
| enforcer | 80 | 15 | 1 | 1 | 3 | 3 | 100 | 4 |
| tank | 45 | 12 | 6 (min 3) | 1 | 5 | 4 | 150 | 5 |

| Structure | HP | Cost | Build time |
| --- | --- | --- | --- |
| command_center | 500 | 400 | 20 |
| extractor | 150 | 100 | 5 |
| barracks | 200 | 150 | 8 |
| tech_lab | 180 | 200 | 10 |
| machine_shop | 180 | 200 | 10 |
| weapons_lab | 200 | 500 | 15 |

- **Matchups** (outgoing damage multiplier): soldier ×1.3 vs striker and ×0.6 vs marauder; striker ×1.2 vs marauder and ×0.7 vs soldier; marauder ×1.4 vs soldier and ×0.8 vs striker.
- **Upgrades** (cost / research ticks): optics 100 / 10, plating 150 / 12, boosters 100 / 10, ordnance 150 / 12.
- **Orbital strike:** 300 per launch, 5-tick countdown, 200 damage in a 3×3 area to all units and structures, 30-tick cooldown per Weapons Lab.
- **Economy:** 200 starting resources, worker carry capacity 8.
