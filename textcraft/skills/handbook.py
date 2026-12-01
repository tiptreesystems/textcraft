"""Versioned skill handbook models and persistence."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List, Optional, Union

from pydantic import BaseModel, Field, computed_field, model_validator

from textcraft.skills.injection import render_skill_prompt


DEFAULT_SKILL_MD_CHAR_CAP = 10000
DEFAULT_SKILL_STORE_DIR = "data/skills/store"


class SkillEntry(BaseModel):
    """One procedural-memory skill available to a future TextCraft agent."""

    id: str
    name: str
    instruction: str
    source_game_ids: List[str] = Field(default_factory=list)
    extractor_model: str = ""
    created_at_generation: int = 0

    @model_validator(mode="after")
    def _normalize_identifiers(self) -> "SkillEntry":
        self.name = _skill_name(self.name)
        if not self.id:
            self.id = self.name
        return self


class Handbook(BaseModel):
    """A versioned skill handbook for one experimental lineage."""

    lineage_id: str
    generation: int = 0
    skills: List[SkillEntry] = Field(default_factory=list)
    char_count: int = 0
    parent_generation: Optional[int] = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def rendered(self) -> str:
        return render_skill_prompt(self.skills)

    def with_updated_char_count(self) -> "Handbook":
        data = self.model_dump(exclude={"rendered"})
        data["char_count"] = len(render_skill_prompt(self.skills))
        return Handbook(**data)


class HandbookRef(BaseModel):
    """Reference to a stored handbook generation or rendered handbook file."""

    lineage_id: Optional[str] = None
    generation: Optional[int] = None
    path: Optional[str] = None
    store_dir: str = DEFAULT_SKILL_STORE_DIR


class PlaceboRef(BaseModel):
    """Reference to static placebo skill text."""

    path: str
    lineage_id: str = "placebo"
    generation: Optional[int] = None


class ResolvedSkillPrompt(BaseModel):
    """Skill prompt text plus metadata used for logs and replay metadata."""

    text: str
    lineage_id: Optional[str] = None
    generation: Optional[int] = None


SkillPromptRef = Union[HandbookRef, PlaceboRef]


def save_handbook_generation(
    handbook: Handbook,
    *,
    store_dir: str | Path = DEFAULT_SKILL_STORE_DIR,
    char_cap: int = DEFAULT_SKILL_MD_CHAR_CAP,
) -> Handbook:
    """Persist a handbook generation as immutable JSON and rendered markdown."""
    handbook = enforce_char_cap(handbook, char_cap=char_cap)[0]
    lineage_dir = _lineage_dir(store_dir, handbook.lineage_id)
    lineage_dir.mkdir(parents=True, exist_ok=True)

    json_path = lineage_dir / f"gen_{handbook.generation}.json"
    md_path = lineage_dir / f"gen_{handbook.generation}.skill.md"
    if json_path.exists() or md_path.exists():
        raise FileExistsError(
            f"handbook generation already exists for {handbook.lineage_id} "
            f"gen {handbook.generation}"
        )

    json_path.write_text(
        json.dumps(handbook.model_dump(exclude={"rendered"}), indent=2),
        encoding="utf-8",
    )
    md_path.write_text(handbook.rendered, encoding="utf-8")
    return handbook


def load_handbook(path: str | Path) -> Handbook:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Handbook(**data).with_updated_char_count()


def load_latest_handbook(
    lineage_id: str,
    *,
    store_dir: str | Path = DEFAULT_SKILL_STORE_DIR,
) -> Handbook:
    lineage_dir = _lineage_dir(store_dir, lineage_id)
    candidates = sorted(lineage_dir.glob("gen_*.json"), key=_generation_from_path)
    if not candidates:
        raise FileNotFoundError(f"no handbook generations found under {lineage_dir}")
    return load_handbook(candidates[-1])


def resolve_skill_prompt_ref(
    ref: SkillPromptRef | None,
) -> ResolvedSkillPrompt | None:
    """Load a handbook/placebo reference into prompt text and metadata."""
    if ref is None:
        return None

    if isinstance(ref, PlaceboRef):
        return ResolvedSkillPrompt(
            text=Path(ref.path).read_text(encoding="utf-8"),
            lineage_id=ref.lineage_id,
            generation=ref.generation,
        )

    if ref.path:
        path = Path(ref.path)
        if path.suffix == ".json":
            handbook = load_handbook(path)
            return ResolvedSkillPrompt(
                text=handbook.rendered,
                lineage_id=handbook.lineage_id,
                generation=handbook.generation,
            )
        return ResolvedSkillPrompt(
            text=path.read_text(encoding="utf-8"),
            lineage_id=ref.lineage_id,
            generation=ref.generation,
        )

    if not ref.lineage_id:
        raise ValueError("HandbookRef requires either path or lineage_id")

    handbook = (
        load_latest_handbook(ref.lineage_id, store_dir=ref.store_dir)
        if ref.generation is None
        else load_handbook(
            _lineage_dir(ref.store_dir, ref.lineage_id)
            / f"gen_{ref.generation}.json"
        )
    )
    return ResolvedSkillPrompt(
        text=handbook.rendered,
        lineage_id=handbook.lineage_id,
        generation=handbook.generation,
    )


def enforce_char_cap(
    handbook: Handbook,
    *,
    char_cap: int = DEFAULT_SKILL_MD_CHAR_CAP,
) -> tuple[Handbook, list[str], bool]:
    """Drop newest skills until rendered text fits within char_cap."""
    cap = max(0, char_cap)
    skills = list(handbook.skills)
    dropped: list[str] = []
    rendered = render_skill_prompt(skills)
    while len(rendered) > cap and skills:
        dropped_skill = skills.pop()
        dropped.append(dropped_skill.name)
        rendered = render_skill_prompt(skills)

    truncated = bool(dropped)
    updated = Handbook(
        lineage_id=handbook.lineage_id,
        generation=handbook.generation,
        skills=skills,
        char_count=len(rendered),
        parent_generation=handbook.parent_generation,
    )
    return updated, dropped, truncated


def build_skill_entry(
    name: str,
    instruction: str,
    *,
    source_game_ids: list[str],
    extractor_model: str,
    created_at_generation: int,
) -> SkillEntry:
    skill_name = _skill_name(name)
    return SkillEntry(
        id=skill_name,
        name=skill_name,
        instruction=str(instruction).strip(),
        source_game_ids=source_game_ids,
        extractor_model=extractor_model,
        created_at_generation=created_at_generation,
    )


def _skill_name(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9_]+", "_", value.strip().lower()).strip("_")
    if not normalized:
        normalized = "skill_unnamed"
    if not normalized.startswith("skill_"):
        normalized = f"skill_{normalized}"
    return normalized


def _lineage_dir(store_dir: str | Path, lineage_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "__", lineage_id).strip("._")
    if not safe:
        raise ValueError("lineage_id must contain at least one safe character")
    return Path(store_dir) / safe


def _generation_from_path(path: Path) -> int:
    match = re.search(r"gen_(\d+)\.json$", path.name)
    return int(match.group(1)) if match else -1
