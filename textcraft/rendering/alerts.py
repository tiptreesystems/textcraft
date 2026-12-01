"""Alert renderer."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from textcraft.config.game_config import AlertType
from textcraft.engine.coordinate_frame import CoordinateFrame, IdentityFrame
from textcraft.engine.entities import Alert, Player


# Uniform rendered headings for death alerts (owner disambiguates via P{n}).
_DEATH_ALERT_HEADING = {
    AlertType.UNIT_LOST: "UNIT_LOST",
    AlertType.UNIT_DESTROYED: "UNIT_LOST",
    AlertType.ENEMY_KILLED: "UNIT_LOST",
    AlertType.STRUCTURE_LOST: "STRUCTURE_DESTROYED",
    AlertType.STRUCTURE_DESTROYED: "STRUCTURE_DESTROYED",
    AlertType.ENEMY_STRUCTURE_DESTROYED: "STRUCTURE_DESTROYED",
}


def render_alerts(player: Player, frame: CoordinateFrame | None = None) -> str:
    """Format player alerts grouped by type under subheadings.

    When a non-identity *frame* is given, coordinates embedded in alert
    messages are remapped into the viewer's frame using the structured
    positions recorded on each alert.
    """
    if not player.alerts:
        return "  (none this tick)"

    # (sort_key, heading) -> alerts
    groups: Dict[Tuple[str, str], List[Alert]] = {}
    for alert in player.alerts:
        death_label = _DEATH_ALERT_HEADING.get(alert.alert_type)
        if death_label is not None:
            owner = alert.target_player_id
            if owner is not None:
                heading = f"P{owner} {death_label}"
                sort_key = f"{death_label}:{owner:04d}"
            else:
                heading = death_label
                sort_key = f"{death_label}:zzzz"
        elif alert.alert_type == AlertType.ORBITAL_STRIKE_DETECTED:
            heading = "ORBITAL_STRIKE"
            sort_key = alert.alert_type.value
        else:
            heading = alert.alert_type.value.upper()
            sort_key = alert.alert_type.value
        groups.setdefault((sort_key, heading), []).append(alert)

    lines: List[str] = []
    for (_, heading), group in sorted(groups.items(), key=lambda item: item[0][0]):
        lines.append(f"  {heading}:")
        for alert in group:
            message = alert.message
            if frame is not None and not isinstance(frame, IdentityFrame):
                message = _localize_message(alert, frame)
            lines.append(f"    {message}")
    return "\n".join(lines)


def _localize_message(alert: Alert, frame: CoordinateFrame) -> str:
    """Rewrite each recorded world position inside the message text.

    Alerts interpolate positions as int tuples (e.g. "spotted at (3, 4)"),
    so each stored position appears verbatim as str(tuple). All positions
    are substituted in a single pass to stay correct when one position's
    world text equals another's view text (e.g. mirrored points).
    """
    mapping = {}
    for pos in [*alert.positions, alert.position]:
        if pos is None:
            continue
        world = tuple(pos)
        mapping[str(world)] = str(tuple(frame.to_view(world)))
    if not mapping:
        return alert.message
    pattern = re.compile("|".join(re.escape(k) for k in mapping))
    return pattern.sub(lambda m: mapping[m.group(0)], alert.message)
