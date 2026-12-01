"""Capture game state, configuration and orders for replay export."""


def _pos_in_message(pos, message: str) -> bool:
    if not isinstance(pos, (list, tuple)) or len(pos) != 2:
        return False
    try:
        x, y = int(pos[0]), int(pos[1])
    except (IndexError, KeyError, TypeError, ValueError):
        return False
    compact = message.replace(" ", "")
    return f"({x},{y})" in compact


def _id_token(value) -> str:
    """Coerce an order id field to a string for failure-message matching.

    LLMs sometimes emit lists/ints for scalar id fields (e.g. target_id: [...]).
    Membership checks against the alert message require a string left operand.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        # Prefer first scalar element when the model wraps a single id in a list.
        for item in value:
            token = _id_token(item)
            if token:
                return token
        return ""
    return str(value)


def _order_matches_failure(raw: dict, message: str) -> bool:
    """Return True if an ORDER_FAILED alert likely refers to this raw order."""
    if not message:
        return False
    msg_l = message.lower()
    action = raw.get("action")
    if action is None:
        return "missing action" in msg_l

    act = str(action)
    act_l = act.lower()

    if f"unrecognized action '{act_l}'" in msg_l:
        return True
    if f"{act_l} order failed — malformed" in msg_l:
        return True
    if f"{act_l} overrides earlier order" in msg_l:
        return True

    if act_l == "move":
        if "move" not in msg_l:
            return False
        target = raw.get("target")
        return _pos_in_message(target, message) if target else "failed" in msg_l

    if act_l == "attack":
        if "attack" not in msg_l:
            return False
        tid = _id_token(raw.get("target_id"))
        return tid in message if tid else "failed" in msg_l

    if act_l == "hold":
        return "hold" in msg_l and "failed" in msg_l

    if act_l == "build":
        st = _id_token(raw.get("structure_type"))
        if st and st.replace("_", " ") not in msg_l and st not in msg_l:
            return False
        pos = raw.get("position")
        if pos and not _pos_in_message(pos, message):
            return False
        return "build" in msg_l and "failed" in msg_l

    if act_l == "produce":
        ut = _id_token(raw.get("unit_type"))
        sid = _id_token(raw.get("structure_id"))
        if ut and ut.replace("_", " ") not in msg_l and ut not in msg_l:
            return False
        if sid and sid not in message:
            return False
        return "produce" in msg_l and "failed" in msg_l

    if act_l == "research":
        up = _id_token(raw.get("upgrade"))
        sid = _id_token(raw.get("structure_id"))
        if up and up.replace("_", " ") not in msg_l and up not in msg_l:
            return False
        if sid and sid not in message:
            return False
        return "research" in msg_l and "failed" in msg_l

    if act_l == "group":
        name = _id_token(raw.get("name"))
        if name and name not in message:
            return False
        return "group" in msg_l and "failed" in msg_l

    if act_l == "launch_strike":
        return "launch_strike" in msg_l and "failed" in msg_l

    if act_l == "cancel":
        sid = _id_token(raw.get("structure_id"))
        if sid and sid not in message:
            return False
        return "cancel" in msg_l and "failed" in msg_l

    if act_l == "set_rally":
        sid = _id_token(raw.get("structure_id"))
        if sid and sid not in message:
            return False
        return "set_rally" in msg_l and "failed" in msg_l

    if act_l == "harvest":
        eid = _id_token(raw.get("extractor_id"))
        if eid and eid not in message:
            return False
        return "harvest" in msg_l and "failed" in msg_l

    if act_l == "repair":
        tid = _id_token(raw.get("target_id"))
        if tid and tid not in message:
            return False
        return "repair" in msg_l and "failed" in msg_l

    return act_l in msg_l and "failed" in msg_l


def _assign_order_failures(raw_orders: list, failure_messages: list) -> list:
    """Pair ORDER_FAILED alerts with submitted orders (one failure per failed order)."""
    result: list[str | None] = []
    fi = 0
    for raw in raw_orders:
        if fi < len(failure_messages) and _order_matches_failure(raw, failure_messages[fi]):
            result.append(failure_messages[fi])
            fi += 1
        else:
            result.append(None)
    return result


def _serialize_order(order):
    """Serialize a unit's current_order to a compact dict."""
    if order is None:
        return None
    d = {"action": order.action}
    if order.action == "move":
        d["target"] = list(order.target)
    elif order.action == "attack":
        d["target_id"] = order.target_id
        d["searching"] = order.searching
        d["last_seen_position"] = list(order.last_seen_position) if order.last_seen_position is not None else None
    elif order.action == "build":
        d["structure_type"] = order.structure_type.value
        d["position"] = list(order.position)
        d["structure_id"] = order.structure_id
    elif order.action == "repair":
        d["target_id"] = order.target_id
    elif order.action == "harvest":
        d["extractor_id"] = order.extractor_id
        d["returning"] = bool(order.returning)
    elif order.action == "hold" and not order.fire:
        d["fire"] = False  # hold fire; a plain hold (fire allowed) is just the action
    return d


def capture_tick(state, orders=None):
    """Extract a snapshot of the game state for replay."""
    from textcraft.config.game_config import StructureType

    players = []
    for p in state.players:
        units = []
        for u in p.units:
            if not u.is_dead:
                ud = {
                    "id": u.id,
                    "type": u.unit_type.value,
                    "pos": list(u.position),
                    "hp": u.hp,
                    "max_hp": u.max_hp,
                }
                ser = _serialize_order(u.current_order)
                if ser:
                    ud["order"] = ser
                if u.carrying > 0:
                    ud["carrying"] = u.carrying
                if getattr(u, "attack_cooldown_remaining", 0) > 0:
                    ud["attack_cd"] = u.attack_cooldown_remaining
                if u.group:
                    ud["group"] = u.group
                units.append(ud)
        structures = []
        for s in p.structures:
            if not s.is_dead:
                struct_data = {
                    "id": s.id,
                    "type": s.structure_type.value,
                    "pos": list(s.position),
                    "hp": s.hp,
                    "max_hp": s.max_hp,
                    "build_progress": s.build_progress,
                }
                # Add extractor-specific data
                if s.structure_type == StructureType.EXTRACTOR and s.is_complete:
                    node = state.get_resource_node(s.position)
                    if node:
                        struct_data["node_reserve"] = node.reserve
                        struct_data["node_max_reserve"] = node.max_reserve
                # Production queue
                if s.production_queue:
                    struct_data["production_queue"] = [
                        {
                            "type": (item.unit_type.value if item.unit_type else item.upgrade.value if item.upgrade else "?"),
                            "ticks_remaining": item.ticks_remaining,
                        }
                        for item in s.production_queue
                    ]
                # Rally point
                if s.rally_point:
                    struct_data["rally_point"] = list(s.rally_point)
                # Cooldown (weapons lab)
                if s.cooldown and s.cooldown > 0:
                    struct_data["cooldown"] = s.cooldown
                structures.append(struct_data)

        # Player income: resources actually deposited per tick over the recent window
        from textcraft.engine.economy import measured_income
        income = measured_income(p, state.tick)

        # Alerts
        alerts = []
        for a in p.alerts:
            ad = {"type": a.alert_type.value, "msg": a.message}
            if a.position:
                ad["pos"] = list(a.position)
            if a.source_player_id is not None:
                ad["source_player_id"] = a.source_player_id
            if a.target_player_id is not None:
                ad["target_player_id"] = a.target_player_id
            alerts.append(ad)

        players.append({
            "id": p.id,
            "team_id": p.team_id,
            "resources": p.resources,
            "reserved": sum(p.build_reservations.values()),
            "income": round(income, 1),
            "units": units,
            "structures": structures,
            "upgrades": [u.value for u in p.upgrades],
            "alerts": alerts,
        })

    strikes = []
    for st in state.orbital_strikes:
        record = {
            "pos": list(st.target),
            "owner": st.owner,
            "ticks_remaining": st.ticks_remaining,
            "cancelled": st.cancelled,
        }
        if st.designator_id is not None:
            from textcraft.engine.teams import is_enemy
            from textcraft.engine.vision import compute_visible_cells

            scout = state.get_unit(st.designator_id)
            alive = scout is not None and not scout.is_dead
            dpos = tuple(scout.position) if alive else st.designator_pos
            record["designator_id"] = st.designator_id
            record["designator_pos"] = list(dpos) if dpos is not None else None
            # Spectator-only analysis field: enemies whose vision covers the scout's cell.
            record["designator_visible_to"] = sorted(
                p.id
                for p in state.players
                if dpos is not None
                and is_enemy(state, p.id, st.owner)
                and tuple(dpos) in compute_visible_cells(p, state.map, state)
            )
        strikes.append(record)

    # Resource node reserves (per-tick)
    resource_nodes = []
    for rn in state.map.resource_nodes:
        resource_nodes.append({
            "pos": list(rn.position),
            "reserve": rn.reserve,
            "max_reserve": rn.max_reserve,
        })

    result = {
        "tick": state.tick,
        "players": players,
        "orbital_strikes": strikes,
        "resource_nodes": resource_nodes,
        "game_over": state.game_over,
        "winner": state.winner,
        "winning_team": state.winning_team,
    }
    if orders:
        from textcraft.config.game_config import AlertType

        result["orders"] = {str(k): v for k, v in orders.items()}
        order_failures = {}
        for p in state.players:
            pid_orders = orders.get(p.id, [])
            if not pid_orders:
                continue
            failures = [
                a.message
                for a in p.alerts
                if a.alert_type
                in (
                    AlertType.ORDER_FAILED,
                    AlertType.REPAIR_STALLED_NO_RESOURCES,
                )
            ]
            order_failures[str(p.id)] = _assign_order_failures(pid_orders, failures)
        result["order_failures"] = order_failures
    if state.replay_events:
        result["actions"] = list(state.replay_events)
    return result


def capture_config():
    """Return vision config constants for client-side fog of war, orbital strike
    geometry, resolved balance and its hash, plus the game version and build (``game_version``, ``git_commit``,
    ``git_dirty``)."""
    from textcraft.config.game_config import (
        OPTICS_VISION_BONUS, PRODUCTION_MAP, UNIT_STATS, STRUCTURE_STATS, UPGRADE_STRUCTURE,
    )
    from textcraft.engine import orbital
    from textcraft.version import build_info
    from textcraft.config.balance import resolved_balance, balance_hash

    return {
        **build_info(),
        "balance": resolved_balance(),
        "balance_hash": balance_hash(),
        "unit_vision": {k.value: v.vision for k, v in UNIT_STATS.items()},
        "unit_range": {k.value: v.range for k, v in UNIT_STATS.items()},
        "unit_min_range": {k.value: v.min_range for k, v in UNIT_STATS.items()},
        "unit_can_attack": {k.value: v.can_attack for k, v in UNIT_STATS.items()},
        "unit_cost": {k.value: v.cost for k, v in UNIT_STATS.items()},
        "unit_hp": {k.value: v.hp for k, v in UNIT_STATS.items()},
        "unit_damage": {k.value: v.damage for k, v in UNIT_STATS.items()},
        "structure_vision": {k.value: v.vision for k, v in STRUCTURE_STATS.items()},
        "optics_bonus": OPTICS_VISION_BONUS,
        "optics_affects_structures": False,
        "resource_high_is_elevated": True,
        "attack_pursuit_version": 2,
        "orbital_strike_radius": orbital.ORBITAL_STRIKE_RADIUS,
        "orbital_designator_range": orbital.designator_range(),
        "construction_cost_reserved_on_order": True,
        "upgrade_structure": {k.value: v.value for k, v in UPGRADE_STRUCTURE.items()},
        "production": {k.value: sorted(u.value for u in v) for k, v in PRODUCTION_MAP.items()},
    }


def capture_map(game_map):
    """Extract static map data."""
    terrain = []
    for y in range(game_map.height):
        row = []
        for x in range(game_map.width):
            row.append(game_map.terrain[y][x].value)
        terrain.append(row)

    return {
        "name": game_map.name,
        "width": game_map.width,
        "height": game_map.height,
        "terrain": terrain,
        "resource_nodes": [
            {"pos": list(rn.position), "reserve": rn.reserve, "max_reserve": rn.max_reserve}
            for rn in game_map.resource_nodes
        ],
    }
