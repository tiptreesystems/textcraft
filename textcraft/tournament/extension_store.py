"""Read-only Swiss snapshots and separate durable adaptive-extension state."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from textcraft.tournament.config import SwissTournamentConfig


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def load_swiss_baseline(path: str | Path, name: str) -> dict[str, Any]:
    """Never instantiate TournamentDB here: its constructor migrates/writes.

    One read transaction captures the named completed run. Tick logs are not
    copied; game outcomes, metrics and artifact links are retained as evidence.
    """
    path = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        rows = conn.execute("SELECT * FROM tournaments WHERE name=?", (name,)).fetchall()
        if len(rows) != 1:
            raise ValueError("source name must identify exactly one tournament")
        tournament = dict(rows[0])
        if tournament["tournament_format"] != "swiss" or tournament["status"] != "complete":
            raise ValueError("source must be a completed Swiss tournament")
        config = json.loads(tournament["config_json"])
        parsed = SwissTournamentConfig.model_validate({
            k: v for k, v in config.items() if k in SwissTournamentConfig.model_fields
        })
        if parsed.is_team_mode():
            raise ValueError("only 1v1 Swiss leaderboards are supported")
        rounds = conn.execute(
            "SELECT round_number,status FROM swiss_rounds WHERE tournament_id=? ORDER BY round_number",
            (tournament["id"],),
        ).fetchall()
        expected = int(config.get("requested_rounds", parsed.rounds))
        if ([r["round_number"] for r in rounds] != list(range(1, expected + 1))
                or any(r["status"] != "complete" for r in rounds)):
            raise ValueError("source contains missing or unfinished Swiss rounds")
        games = []
        for row in conn.execute(
            "SELECT id,map_name,seed,model_player1,model_player2,winner,result,"
            "final_tick,draw,metrics_json,replay_json_path,replay_html_path "
            "FROM games WHERE tournament_id=? ORDER BY id", (tournament["id"],),
        ):
            game = dict(row)
            game["metrics"] = json.loads(game.pop("metrics_json"))
            games.append(game)
        expected_games = (expected * (len(parsed.player_ids()) // 2) * len(parsed.map_pool)
                          * parsed.games_per_map * (2 if parsed.swap_sides else 1))
        if len(games) != expected_games:
            raise ValueError("completed source game count does not match its Swiss schedule")
        linked = conn.execute(
            "SELECT game_id FROM swiss_pairing_games WHERE tournament_id=?", (tournament["id"],)
        ).fetchall()
        if (len(linked) != len(games) or len({r[0] for r in linked}) != len(games)
                or {r[0] for r in linked} != {g["id"] for g in games}):
            raise ValueError("source schedule has missing, duplicate or unlinked games")
    snapshot = {
        "source_db": str(path), "source_name": name,
        "source_tournament_id": tournament["id"], "config": config, "games": games,
    }
    snapshot["fingerprint"] = fingerprint(snapshot)
    return snapshot


class ExtensionStore:
    """One newcomer per database. Pair choices precede calls; each result commits."""

    def __init__(self, path: Path, *, readonly: bool = False):
        self.path = path
        self.conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) if readonly else sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        if readonly:
            # Keep the registration, schedule and results in a single snapshot.
            self.conn.execute("BEGIN")
        else:
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS batches (
                    number INTEGER PRIMARY KEY, opponent TEXT NOT NULL, map_name TEXT NOT NULL,
                    decision_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS extension_games (
                    game_index INTEGER PRIMARY KEY, batch INTEGER NOT NULL REFERENCES batches(number),
                    swapped INTEGER NOT NULL, seed INTEGER NOT NULL UNIQUE,
                    attempts INTEGER NOT NULL DEFAULT 0, result_json TEXT,
                    UNIQUE(batch,swapped)
                );
            """)

    def close(self) -> None:
        self.conn.close()

    def get(self, key: str) -> Any:
        row = self.conn.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def matches_signature(self, signature: dict) -> bool:
        existing = self.get("signature")
        if existing:
            if existing.get("algorithm_version") == 1:
                existing.update(algorithm_version=2, games_per_map_visit=signature["games_per_map_visit"])
            # The runner checks the requested cap against every reserved pair.
            existing["max_games_per_opponent"] = signature["max_games_per_opponent"]
        return existing == signature

    def _allow_repeat_matchups(self, signature: dict) -> None:
        """Remove the original opponent/map uniqueness constraint without changing batch IDs."""
        self.conn.execute("PRAGMA foreign_keys=OFF")
        try:
            with self.conn:
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute("""
                    CREATE TABLE new_batches (
                        number INTEGER PRIMARY KEY, opponent TEXT NOT NULL, map_name TEXT NOT NULL,
                        decision_json TEXT NOT NULL
                    )
                """)
                self.conn.execute("INSERT INTO new_batches SELECT * FROM batches")
                self.conn.execute("DROP TABLE batches")
                self.conn.execute("ALTER TABLE new_batches RENAME TO batches")
                self.conn.execute("UPDATE metadata SET value=? WHERE key='signature'",
                                  (canonical_json(signature),))
                if self.conn.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("corrupted extension schedule")
        finally:
            self.conn.execute("PRAGMA foreign_keys=ON")

    def initialize(self, signature: dict, baseline: dict, target: int) -> None:
        existing = self.get("signature")
        if existing is not None:
            if not self.matches_signature(signature):
                raise ValueError("extension resume mismatch: source, entrant, game or selection settings changed")
            if target < self.get("target_games"):
                raise ValueError("extension game target cannot decrease")
        if existing and existing.get("algorithm_version") == 1:
            self._allow_repeat_matchups(signature)
        with self.conn:
            if existing is None:
                self.conn.execute("INSERT INTO metadata VALUES ('baseline',?)", (canonical_json(baseline),))
            self.conn.execute("INSERT OR REPLACE INTO metadata VALUES ('signature',?)", (canonical_json(signature),))
            self.conn.execute("INSERT OR REPLACE INTO metadata VALUES ('target_games',?)", (str(target),))

    def batches(self) -> list[dict]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM batches ORDER BY number")]

    def slots(self) -> list[dict]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM extension_games ORDER BY game_index")]

    def results(self) -> list[dict]:
        return [json.loads(row["result_json"]) for row in self.slots() if row["result_json"] is not None]

    def reserve(self, number: int, decision: dict, seeds: tuple[int, int]) -> None:
        selected = decision["selected"]
        with self.conn:
            self.conn.execute("INSERT INTO batches VALUES (?,?,?,?)", (
                number, selected["opponent"], selected["map_name"], canonical_json(decision),
            ))
            for side, seed in enumerate(seeds):
                self.conn.execute(
                    "INSERT INTO extension_games(game_index,batch,swapped,seed) VALUES (?,?,?,?)",
                    ((number - 1) * 2 + side, number, side, seed),
                )

    def begin_attempt(self, index: int) -> int:
        with self.conn:
            cur = self.conn.execute(
                "UPDATE extension_games SET attempts=attempts+1 WHERE game_index=? AND result_json IS NULL", (index,)
            )
            if cur.rowcount != 1:
                raise ValueError("refusing to restart a completed or unknown game")
        return int(self.conn.execute("SELECT attempts FROM extension_games WHERE game_index=?", (index,)).fetchone()[0])

    def finish(self, index: int, result: dict) -> None:
        with self.conn:
            cur = self.conn.execute(
                "UPDATE extension_games SET result_json=? WHERE game_index=? AND result_json IS NULL",
                (canonical_json(result), index),
            )
            if cur.rowcount != 1:
                raise ValueError("refusing to overwrite a completed or unknown game")
