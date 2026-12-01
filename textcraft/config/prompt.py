"""Render explicit balance placeholders without touching JSON examples or prose braces."""
from __future__ import annotations

import re

from textcraft.config.balance import resolved_balance


def _join(items):
    items = list(items)
    if len(items) < 3:
        return ' and '.join(items)
    return ', '.join(items[:-1]) + ' and ' + items[-1]


def _percent(value):
    return f'{value * 100:.10f}'.rstrip('0').rstrip('.')


def _area(radius):
    return f'{radius * 2 + 1}×{radius * 2 + 1}'


def _multiplier(value):
    return 'double' if value == 2 else f'{value:g}×'


def _unit_notes(data, long_range):
    units, constants = data['units'], data['constants']
    notes = {
        'worker': 'Melee attack orders. Builds, repairs, harvests.',
        'scout': 'Fast, high vision, fragile; designates orbital strikes.',
        'soldier': 'Sturdy, mid-range.',
        'marauder': 'Long-range, fragile.',
        'striker': 'Fast melee unit.',
        'enforcer': 'Melee bruiser',
        'tank': '',
    }
    for unit, stats in units.items():
        note = notes[unit]
        if stats['range'] != 1:
            note = note.replace('Melee', 'Ranged').replace('melee', 'ranged')
        if not stats['can_attack'] and unit == 'worker':
            note = 'Builds, repairs, harvests.'
        reduction = stats['long_range_damage_reduction']
        sources = _join(u + 's' for u in long_range) or 'eligible unit attacks'
        resistance = f'{_percent(reduction)}% less damage from {sources}'
        if unit == 'enforcer':
            note += '; takes ' + resistance + '.' if reduction else '.'
        elif reduction:
            note += ' Takes ' + resistance + '.'
        if unit == 'tank':
            parts = []
            if stats['is_area_damage']:
                parts.append(f"Always {_area(constants['unit_splash_radius'])} splash on target")
            if stats['min_range']:
                parts.append(f"min range {stats['min_range']}")
            if stats['structure_damage_multiplier'] != 1:
                parts.append(f"{_multiplier(stats['structure_damage_multiplier'])} damage vs structures")
            note = '; '.join(parts) + ('.' if parts else '')
            if reduction:
                note += ' Takes ' + resistance + '.'
        needed = data['unit_prerequisites'][unit]
        implicit = [] if unit == 'worker' else ['barracks']
        if needed and (unit in ('tank', 'enforcer') or needed != implicit):
            note += ' Requires: ' + ' + '.join(needed) + '.'
        if not stats['can_attack']:
            note += ' Cannot attack.'
        stats['notes'] = note.strip()


def _upgrade_table(data):
    c = data['constants']
    boosted = _join(u + 's' for u in data['units'] if u in data['boosters_unit_types'])
    effects = {
        'optics': f"+{c['optics_vision_bonus']} vision for units only",
        'plating': (f"+{_percent(c['plating_hp_multiplier'] - 1)}% max HP for existing and new units; "
                    'existing units also gain that amount of current HP'),
        'boosters': f"+{c['boosters_speed_bonus']} speed for " + (boosted or 'no units'),
        'ordnance': f"+{_percent(c['ordnance_damage_multiplier'] - 1)}% damage for all units",
    }
    return {
        upgrade: dict(
            cost=data['upgrade_cost'][upgrade], time=data['upgrade_time'][upgrade],
            structure=data['upgrade_structure'][upgrade], notes=effect,
        )
        for upgrade, effect in effects.items()
    }


def _cc_defense(stats):
    if not stats['damage']:
        return '**Automatic Command Center defense:** Disabled.'
    interval = max(1, stats['attack_cooldown'])
    frequency = 'one shot each tick' if interval == 1 else f'one shot every {interval} ticks'
    return (
        '**Automatic Command Center defense:** A completed `command_center` fires at one '
        f"visible enemy **unit** within square range **{stats['range']}**, with base damage "
        f"**{stats['damage']}** and cooldown **{stats['attack_cooldown']} "
        f"tick{'s' if stats['attack_cooldown'] != 1 else ''}** ({frequency}). "
        'It selects the nearest target, then lowest current HP to break ties. Firing continues '
        'during production. **You cannot control its attacks or targets: do not issue attack '
        'orders for Command Centers.**'
    )


def _auto_fire(units):
    automatic = [u for u, s in units.items() if s['auto_fire'] and s['can_attack']]
    ordered = [u for u, s in units.items() if not s['auto_fire'] and s['can_attack']]
    if not automatic:
        return '- **Automatic fire:** Disabled.'
    text = (
        '- **Automatic fire:** ' + _join(u + 's' for u in automatic)
        + ' that are **idle** (no order) or **holding** fire '
        'at a visible enemy **unit** already within their range, without moving: enemy army '
        'units first, then the nearest. They never chase and never target structures this '
        'way. Units on a `move` order do not fire. '
    )
    if ordered:
        text += _join(u + 's' for u in ordered).capitalize() + ' fire only with an `attack` order. '
    return text + '`hold` with `"fire": false` keeps units silent.'


def _matchup_rules(matchups):
    lines = ['- **Unit matchups** (applied to final rolled outgoing damage vs enemy units):']
    for attacker, targets in matchups.items():
        entries = [
            f"{'+' if multiplier >= 1 else '−'}{_percent(abs(multiplier - 1))}% vs {target}"
            for target, multiplier in targets.items() if multiplier != 1
        ]
        if entries:
            lines.append(f'  - **{attacker.capitalize()}:** ' + ', '.join(entries))
    return '\n'.join(lines)


def _resistances(units, long_range, threshold):
    lines = []
    for unit, stats in units.items():
        reduction = stats['long_range_damage_reduction']
        if not reduction:
            continue
        sources = (f'{_join(long_range)} attacks (unit attacks with range {threshold} or more)'
                   if long_range else f'unit attacks with range {threshold} or more')
        lines.append(
            f'- **{unit.capitalize()}s** take **{_percent(reduction)}% less damage** from {sources}.'
        )
    return '\n'.join(lines)


def _special_attacks(units, radius):
    lines = []
    for unit, stats in units.items():
        if not stats['can_attack']:
            continue
        parts = []
        if stats['is_area_damage']:
            parts.append(f'always deal {_area(radius)} area damage (no friendly fire) '
                         'centered on their attack target (unit or structure)')
        if stats['structure_damage_multiplier'] != 1:
            parts.append(f"deal **{_multiplier(stats['structure_damage_multiplier'])} damage to structures**")
        if stats['min_range']:
            parts.append(f"cannot fire at targets closer than range {stats['min_range']}")
        if parts:
            # Preserve the Oxford comma in the original tank paragraph.
            text = ', '.join(parts[:-1]) + ', and ' + parts[-1] if len(parts) > 2 else _join(parts)
            lines.append(f'- **{unit.capitalize()}** units {text}.')
    return '\n'.join(lines)


def _repair_cost(cost):
    text = (f"**Cost:** each repairing worker consumes **{cost} resource"
            f"{'s' if cost != 1 else ''} per tick** while it repairs. ")
    if cost:
        condition = 'If you have 0 resources' if cost == 1 else f'If you have fewer than {cost} resources'
        return text + condition + (', repair does not apply and you will receive a '
                                   '`REPAIR_STALLED_NO_RESOURCES` alert.')
    return text + 'Repairs do not require resources.'


def _tech_tree(data):
    structures, units = data['structures'], data['units']
    titles = {s: s.replace('_', ' ').title() for s in structures}
    tree = []
    for structure in structures:
        produced = data['production'].get(structure, [])
        direct = [u for u in units if u in produced
                  and not set(data['unit_prerequisites'][u]) - {structure}]
        unlocked = [u for u in units if structure in data['unit_prerequisites'][u]
                    and u not in produced]
        effects = [u for u in data['upgrades'] if data['upgrade_structure'][u] == structure]
        # Combine unlocked units sharing a producer into the original compact form.
        grouped = {}
        for unit in unlocked:
            producers = ', '.join(titles[s] for s, us in data['production'].items() if unit in us)
            grouped.setdefault(producers, []).append(unit)
        items = direct + [', '.join(us) + f' (produce at {p})' for p, us in grouped.items()]
        line = ('  ' if structures[structure]['prerequisites'] else '') + titles[structure]
        if structure == 'extractor':
            line += ' (on resource tile)'
        if structure == 'weapons_lab':
            prereq = ', '.join(titles[s] for s in structures[structure]['prerequisites'])
            line += f' ({prereq})' if prereq else ''
            items.append('orbital strike')
        if items or effects:
            line += ' → ' + ', '.join(items)
            if effects:
                line += ('; ' if items else '') + ', '.join(effects)
        tree.append(line)
    return '\n'.join(tree)


def prompt_values():
    data = resolved_balance()
    units, structures, c = data['units'], data['structures'], data['constants']
    # Table and enum order preserve the wording of the original rules.
    long_range = [u for u, s in units.items()
                  if s['can_attack'] and s['range'] >= c['long_range_attack_min_range']]
    _unit_notes(data, long_range)
    for name, stats in structures.items():
        stats['notes'] = ', '.join(stats['prerequisites']) or '—'
        if name == 'extractor':
            stats['notes'] += ' (must be on resource tile)'
    data['upgrades'] = _upgrade_table(data)
    data.update(
        cc_defense=_cc_defense(structures['command_center']),
        auto_fire=_auto_fire(units),
        matchup_rules=_matchup_rules(data['matchups']),
        resistances=_resistances(units, long_range, c['long_range_attack_min_range']),
        splash=_special_attacks(units, c['unit_splash_radius']),
        repair_cost=_repair_cost(c['worker_repair_cost_per_tick']),
        tech_tree=_tech_tree(data),
        construction_refund_percent=_percent(c['construction_refund_ratio']),
        queue_refund_percent=_percent(c['queue_refund_ratio']),
        damage_variance_percent=_percent(c['damage_variance']),
        high_ground_percent=_percent(c['high_ground_damage_bonus']),
        uphill_percent=_percent(c['uphill_damage_penalty']),
        orbital_area=_area(c['orbital_strike_radius']),
        orbital_safe_distance=c['orbital_strike_radius'] + 1,
        rally_area=_area(c['rally_radius']),
    )
    if c['orbital_strike_cc_min_hp']:
        data['orbital_cc'] = ('- **Command Centers:** orbital strikes cannot reduce their HP '
                              f"below **{c['orbital_strike_cc_min_hp']}**.")
    else:
        data['orbital_cc'] = (f"- **Command Centers:** take the full **{c['orbital_strike_damage']}** "
                              'damage like any structure, so strikes can destroy a `command_center`.')
    return data


_TOKEN = re.compile(r'\{\{balance:([a-z0-9_.]+)(?:\|(\d+))?\}\}')


def render_balance(text: str) -> str:
    """Expand named fields; an optional width preserves the original Markdown tables."""
    if '{{balance:' not in text:
        return text
    values = prompt_values()

    def replace(match):
        value = values
        try:
            for key in match[1].split('.'):
                value = value[key]
        except (KeyError, TypeError) as exc:
            raise ValueError(f'Unknown balance placeholder: {match[1]}') from exc
        result = str(value)
        return result.ljust(int(match[2])) if match[2] else result

    result = _TOKEN.sub(replace, text)
    if '{{balance:' in result:
        raise ValueError('Malformed balance placeholder')
    return result
