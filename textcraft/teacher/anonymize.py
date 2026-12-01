"""Anonymized evidence views for the default stateless teacher.

Builds a rewritten copy of a training-game tree in which nothing reveals
(a) the temporal order of games or (b) which skill handbook (if any) the
student was using. The teacher's evidence jail is then pointed at the view
instead of the real tree. Rewrites are whitelist-based: every kept field is
listed explicitly; everything else is dropped.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from textcraft.skills.digest import build_game_digest

# result.json fields copied verbatim into the view.
RESULT_KEEP = (
    "skilled_seat",
    "skilled_outcome",
    "final_tick",
    "winner",
    "draw",
    "result",
    "map_name",
    "configured_max_ticks",
)

# metrics entries copied verbatim (gameplay only — no llm/cost fields, which
# correlate with handbook length and would let games be clustered by version).
METRICS_KEEP_PATTERNS = (
    r"^army_entropy_p\d$",
    r"^comeback_win_p\d$",
    r"^invalid_order_rate_p\d$",
    r"^order_failed_p\d$",
    r"^peak_resources_p\d$",
    r"^first_blood_tick$",
    r"^machine_shop_tick_p\d$",
    r"^tech_lab_tick_p\d$",
    r"^weapons_lab_tick_p\d$",
    r"^final_tick$",
    r"^winner$",
    r"^draw$",
)

_HANDBOOK_MESSAGE_PREFIX = "=== SKILL HANDBOOK"

_REDACTIONS = (
    (re.compile(r"skill_[a-z0-9_]+", re.IGNORECASE), "[guideline]"),
    (re.compile(r"skill handbook", re.IGNORECASE), "[prior guidance]"),
    (re.compile(r"handbook", re.IGNORECASE), "[guidance]"),
)

_GAME_ID_PATTERN = re.compile(r"^game_[0-9a-f]{8}$")


class AnonymizerConfig(BaseModel):
    salt: str
    # Real opponent name -> stable pseudonym (e.g. {"rush": "opponent_C"}).
    bot_pseudonyms: dict[str, str] = Field(default_factory=dict)
    include_rules_message: bool = False
    redact_student_skill_mentions: bool = True


class AnonymizedView(BaseModel):
    view_dir: Path
    mapping: dict[str, str]  # anon game id -> real game dir (relative to training root)
    game_count: int


def anonymized_game_id(real_rel_dir: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{real_rel_dir}".encode("utf-8")).hexdigest()
    return f"game_{digest[:8]}"


def bot_pseudonyms_for(bot_names: list[str], salt: str) -> dict[str, str]:
    """Stable pseudonyms; assignment order is salted so labels carry no info."""
    ordered = sorted(
        bot_names,
        key=lambda name: hashlib.sha256(f"{salt}:bot:{name}".encode()).hexdigest(),
    )
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return {name: f"opponent_{letters[i]}" for i, name in enumerate(ordered)}


def build_anonymized_view(
    *, training_dir: Path, view_dir: Path, config: AnonymizerConfig
) -> AnonymizedView:
    """Rebuild `view_dir` from scratch (deterministic given the salt)."""
    training_dir = Path(training_dir).resolve()
    view_dir = Path(view_dir)
    if view_dir.exists():
        shutil.rmtree(view_dir)
    view_dir.mkdir(parents=True)

    mapping: dict[str, str] = {}
    for result_path in sorted(training_dir.glob("**/result.json")):
        real_game_dir = result_path.parent
        real_rel = real_game_dir.relative_to(training_dir).as_posix()
        anon_id = anonymized_game_id(real_rel, config.salt)
        if anon_id in mapping:
            raise RuntimeError(f"anonymized id collision: {anon_id}")
        mapping[anon_id] = real_rel
        _write_game(real_game_dir, view_dir / anon_id, config)

    listing = render_anonymized_games_listing(view_dir)
    (view_dir / "games_index.md").write_text(listing, encoding="utf-8")

    # Provenance mapping lives OUTSIDE the jailed view.
    mapping_path = view_dir.parent / "evidence_mapping.json"
    mapping_path.write_text(
        json.dumps(mapping, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return AnonymizedView(view_dir=view_dir, mapping=mapping, game_count=len(mapping))


def _pseudonym(config: AnonymizerConfig, name: Any) -> str:
    if name is None:
        return "opponent"
    return config.bot_pseudonyms.get(str(name), "opponent")


def _write_game(real_game_dir: Path, anon_game_dir: Path, config: AnonymizerConfig) -> None:
    result = json.loads((real_game_dir / "result.json").read_text(encoding="utf-8"))
    seat = int(result["skilled_seat"])
    opponent = result.get("opponent")
    pseudonym = _pseudonym(config, opponent)

    anon_game_dir.mkdir(parents=True)

    # result.json — whitelist rebuild.
    anon_result: dict[str, Any] = {
        key: result[key] for key in RESULT_KEEP if key in result
    }
    anon_result["skilled_seat"] = seat
    anon_result["opponent"] = pseudonym
    anon_result[f"model_player{seat}"] = "student"
    anon_result[f"model_player{3 - seat}"] = pseudonym
    metrics = result.get("metrics") or {}
    keep = [re.compile(p) for p in METRICS_KEEP_PATTERNS]
    anon_result["metrics"] = {
        k: v for k, v in metrics.items() if any(p.match(k) for p in keep)
    }
    (anon_game_dir / "result.json").write_text(
        json.dumps(anon_result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # call logs — student seat only, filtered.
    call_dir = real_game_dir / f"p{seat}"
    if call_dir.is_dir():
        anon_call_dir = anon_game_dir / f"p{seat}"
        anon_call_dir.mkdir()
        for call_path in sorted(call_dir.glob("call_*.json")):
            data = json.loads(call_path.read_text(encoding="utf-8"))
            (anon_call_dir / call_path.name).write_text(
                json.dumps(_filter_call(data, config), indent=2) + "\n",
                encoding="utf-8",
            )
    # Build the digest from normalized logs: raw cached content is a list, and
    # discarded handbook messages must never reappear through digest helpers.
    replay_path = real_game_dir / "replay.json"
    if replay_path.is_file():
        digest = build_game_digest(
            replay_path,
            player_id=seat,
            call_log_dir=anon_game_dir / f"p{seat}",
            player_label="student",
            opponent_label=pseudonym,
            include_seed=False,
            student_view_coordinates=True,
        )
        (anon_game_dir / "digest.md").write_text(digest, encoding="utf-8")
    # replay.json / replay.html deliberately excluded (leak-heavy, unused).


def _filter_call(data: dict[str, Any], config: AnonymizerConfig) -> dict[str, Any]:
    messages = []
    for message in data.get("messages", []):
        content = message.get("content", "")
        # Cached prefixes are represented as provider text blocks in call logs.
        # Normalize these before removing guidance so it cannot enter evidence.
        if isinstance(content, list):
            content = "\n".join(
                block["text"]
                for block in content
                if isinstance(block, dict) and isinstance(block.get("text"), str)
            )
        if isinstance(content, str) and content.lstrip().startswith(_HANDBOOK_MESSAGE_PREFIX):
            continue
        if message.get("role") == "system" and not config.include_rules_message:
            continue
        messages.append({"role": message.get("role"), "content": content})

    response = data.get("response", "")
    if config.redact_student_skill_mentions and isinstance(response, str):
        response = _redact(response)

    return {
        "call_number": data.get("call_number"),
        "messages": messages,
        "response": response,
    }


def _redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def render_anonymized_games_listing(view_dir: Path) -> str:
    """Enriched one-line-per-game listing built from the anonymized view."""
    lines = []
    for result_path in sorted(Path(view_dir).glob("game_*/result.json")):
        row = json.loads(result_path.read_text(encoding="utf-8"))
        seat = row.get("skilled_seat")
        metrics = row.get("metrics") or {}
        invalid = metrics.get(f"invalid_order_rate_p{seat}")
        entropy = metrics.get(f"army_entropy_p{seat}")
        first_blood = metrics.get("first_blood_tick")
        call_count = len(list((result_path.parent / f"p{seat}").glob("call_*.json")))
        lines.append(
            f"- {result_path.parent.name}: vs {row.get('opponent')}, "
            f"student seat P{seat}, outcome {row.get('skilled_outcome')}, "
            f"final tick {row.get('final_tick')}, "
            f"invalid_order_rate {_fmt(invalid)}, army_entropy {_fmt(entropy)}, "
            f"first_blood_tick {first_blood if first_blood is not None else 'n/a'}, "
            f"files: digest.md, result.json, p{seat}/call_0001..{call_count:04d}.json"
        )
    if not lines:
        return "(no games)"
    return "\n".join(lines) + "\n"


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "n/a"


# ---------------------------------------------------------------------------
# Leak assertion
# ---------------------------------------------------------------------------

# Hard-forbidden anywhere in the view (markdown text, JSON keys, and JSON
# string values outside student free-text).
_HARD_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"skill[ _]handbook",
        r"skill_",
        r"lineage",
        r"generation",
        r"haiku",
        r"sonnet",
        r"claude-",
        r"gpt-",
        r"\bseed\b",
        r"-g\d",
    )
]
# Forbidden even inside student free-text (post-redaction these cannot appear).
_FREE_TEXT_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in (r"skill[ _]handbook", r"skill_[a-z0-9_]+")
]
_FORBIDDEN_KEYS = {
    "seed",
    "phase",
    "experiment",
    "handbook_generation",
    "training_generation",
    "training_game_index",
    "model",
    "llm_stats",
    "replay_dir",
    "replay_json_path",
    "replay_html_path",
    "teacher_evidence_eligible",
}
# JSON string fields that hold student free-text (checked with the looser tier).
_FREE_TEXT_FIELDS = {"response", "content"}

# These scripted-bot IDs are also ordinary strategic vocabulary. Treating any
# occurrence in prose as an identity leak rejects useful phrases such as
# "hold a defensive line" or "protect the economy". Structured JSON fields
# still reject them everywhere, and prose still rejects explicit identity
# labels such as "opponent: defensive". Plain comparisons such as "defense
# vs rush" remain useful strategy evidence and are not identity labels.
_AMBIGUOUS_FREE_TEXT_IDENTITIES = frozenset({
    "random", "economy", "rush", "defensive",
})


class EvidenceLeak(RuntimeError):
    pass


def assert_view_leak_free(view_dir: Path, *, real_bot_names: list[str] | None = None) -> None:
    view_dir = Path(view_dir)
    names = [name for name in (real_bot_names or []) if name]
    bot_pattern = (
        re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b", re.IGNORECASE)
        if names
        else None
    )
    prose_names = [name for name in names if name.lower() not in _AMBIGUOUS_FREE_TEXT_IDENTITIES]
    prose_bot_pattern = (
        re.compile(r"\b(" + "|".join(map(re.escape, prose_names)) + r")\b", re.IGNORECASE)
        if prose_names
        else None
    )
    ambiguous_names = [name for name in names if name.lower() in _AMBIGUOUS_FREE_TEXT_IDENTITIES]
    labeled_bot_pattern = (
        re.compile(
            r"\b(?:opponent|bot|model)\s*[:=]?\s*("
            + "|".join(map(re.escape, ambiguous_names)) + r")\b",
            re.IGNORECASE,
        )
        if ambiguous_names
        else None
    )

    for entry in sorted(view_dir.iterdir()):
        if entry.is_dir() and not _GAME_ID_PATTERN.match(entry.name):
            raise EvidenceLeak(f"non-anonymized directory name: {entry.name}")
    if (view_dir / "evidence_mapping.json").exists():
        raise EvidenceLeak("evidence_mapping.json must not be inside the view")

    for path in sorted(view_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(view_dir).as_posix()
        if path.suffix == ".json":
            _check_json(json.loads(path.read_text(encoding="utf-8")), rel, bot_pattern)
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in _HARD_PATTERNS:
                match = pattern.search(text)
                if match:
                    raise EvidenceLeak(f"{rel}: forbidden pattern {pattern.pattern!r}: …{text[max(0, match.start()-40):match.end()+40]!r}…")
            for identity_pattern in (prose_bot_pattern, labeled_bot_pattern):
                if identity_pattern is None:
                    continue
                match = identity_pattern.search(text)
                if match:
                    raise EvidenceLeak(f"{rel}: real bot name {match.group(0)!r} present")


def _check_json(node: Any, rel: str, bot_pattern: re.Pattern | None, key: str | None = None) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in _FORBIDDEN_KEYS or k.startswith("skill_"):
                raise EvidenceLeak(f"{rel}: forbidden key {k!r}")
            _check_json(v, rel, bot_pattern, key=k)
    elif isinstance(node, list):
        for item in node:
            _check_json(item, rel, bot_pattern, key=key)
    elif isinstance(node, str):
        patterns = (
            _FREE_TEXT_PATTERNS if key in _FREE_TEXT_FIELDS else _HARD_PATTERNS
        )
        for pattern in patterns:
            match = pattern.search(node)
            if match:
                raise EvidenceLeak(
                    f"{rel}: forbidden pattern {pattern.pattern!r} in field {key!r}: "
                    f"…{node[max(0, match.start()-40):match.end()+40]!r}…"
                )
        if bot_pattern is not None and key not in _FREE_TEXT_FIELDS:
            match = bot_pattern.search(node)
            if match:
                raise EvidenceLeak(f"{rel}: real bot name {match.group(0)!r} in field {key!r}")
