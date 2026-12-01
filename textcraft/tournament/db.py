"""SQLite persistence for tournament results."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from textcraft.tournament.match import GameResult
from textcraft.tournament.pairs import canonical_pair


class TournamentDB:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tournaments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                config_json TEXT NOT NULL,
                tournament_format TEXT NOT NULL DEFAULT 'round_robin',
                status TEXT NOT NULL DEFAULT 'complete',
                completed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tournament_id INTEGER NOT NULL,
                map_name TEXT NOT NULL,
                seed INTEGER NOT NULL,
                model_player1 TEXT NOT NULL,
                model_player2 TEXT NOT NULL,
                slot_model_a TEXT NOT NULL,
                slot_model_b TEXT NOT NULL,
                swapped INTEGER NOT NULL DEFAULT 0,
                winner INTEGER,
                result TEXT NOT NULL,
                final_tick INTEGER NOT NULL,
                draw INTEGER NOT NULL,
                metrics_json TEXT NOT NULL,
                tick_log_json TEXT,
                replay_json_path TEXT,
                replay_html_path TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (tournament_id) REFERENCES tournaments(id)
            );

            CREATE INDEX IF NOT EXISTS idx_games_tournament
                ON games(tournament_id);

            CREATE TABLE IF NOT EXISTS swiss_rounds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tournament_id INTEGER NOT NULL,
                round_number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'planned',
                standings_before_json TEXT NOT NULL,
                standings_after_json TEXT,
                bye_player TEXT,
                bye_points REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                UNIQUE(tournament_id, round_number),
                FOREIGN KEY (tournament_id) REFERENCES tournaments(id)
            );

            CREATE TABLE IF NOT EXISTS swiss_pairings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tournament_id INTEGER NOT NULL,
                round_number INTEGER NOT NULL,
                match_number INTEGER NOT NULL,
                player_a TEXT NOT NULL,
                player_b TEXT NOT NULL,
                relaxation_level INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'planned',
                wins_a INTEGER,
                wins_b INTEGER,
                draws INTEGER,
                points_a REAL,
                points_b REAL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                UNIQUE(tournament_id, round_number, match_number),
                FOREIGN KEY (tournament_id) REFERENCES tournaments(id)
            );

            CREATE TABLE IF NOT EXISTS swiss_pairing_games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pairing_id INTEGER NOT NULL,
                tournament_id INTEGER NOT NULL,
                local_game_index INTEGER NOT NULL,
                global_game_index INTEGER NOT NULL,
                map_name TEXT NOT NULL,
                seed INTEGER NOT NULL,
                ordered_swapped INTEGER NOT NULL DEFAULT 0,
                game_id INTEGER,
                UNIQUE(pairing_id, local_game_index),
                UNIQUE(tournament_id, global_game_index),
                UNIQUE(tournament_id, seed),
                FOREIGN KEY (pairing_id) REFERENCES swiss_pairings(id),
                FOREIGN KEY (tournament_id) REFERENCES tournaments(id),
                FOREIGN KEY (game_id) REFERENCES games(id)
            );

            CREATE INDEX IF NOT EXISTS idx_swiss_rounds_tournament
                ON swiss_rounds(tournament_id, round_number);
            CREATE INDEX IF NOT EXISTS idx_swiss_pairings_tournament
                ON swiss_pairings(tournament_id, round_number, match_number);
            CREATE INDEX IF NOT EXISTS idx_swiss_games_tournament
                ON swiss_pairing_games(tournament_id, global_game_index);
            """
        )
        self._conn.commit()
        self._migrate_schema()

    def _migrate_schema(self) -> None:
        """Add columns introduced after initial release (idempotent)."""
        for col in ("replay_json_path", "replay_html_path"):
            try:
                self._conn.execute(f"ALTER TABLE games ADD COLUMN {col} TEXT")
                self._conn.commit()
            except sqlite3.OperationalError:
                pass

        tournament_columns = (
            ("tournament_format", "TEXT NOT NULL DEFAULT 'round_robin'"),
            ("status", "TEXT NOT NULL DEFAULT 'complete'"),
            ("completed_at", "TEXT"),
        )
        for column, declaration in tournament_columns:
            try:
                self._conn.execute(
                    f"ALTER TABLE tournaments ADD COLUMN {column} {declaration}"
                )
                self._conn.commit()
            except sqlite3.OperationalError:
                pass

    def create_tournament(
        self,
        name: str,
        config: Dict[str, Any],
        *,
        tournament_format: str = "round_robin",
        status: str = "complete",
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        completed_at = now if status == "complete" else None
        values = (
            name,
            now,
            json.dumps(config),
            tournament_format,
            status,
            completed_at,
        )
        cur = self._conn.execute(
            """
            INSERT INTO tournaments (
                name, created_at, config_json, tournament_format, status,
                completed_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_tournaments_by_name(self, name: str) -> List[Dict[str, Any]]:
        """Return all records with an exact name, newest first."""

        rows = self._conn.execute(
            "SELECT * FROM tournaments WHERE name = ? ORDER BY id DESC",
            (name,),
        ).fetchall()
        tournaments = [dict(row) for row in rows]
        for tournament in tournaments:
            tournament["config"] = json.loads(tournament["config_json"])
        return tournaments

    def mark_tournament_complete(self, tournament_id: int) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            UPDATE tournaments
            SET status = 'complete', completed_at = COALESCE(completed_at, ?)
            WHERE id = ?
            """,
            (now, tournament_id),
        )
        self._conn.commit()

    def update_tournament_config_and_status(
        self,
        tournament_id: int,
        config: Dict[str, Any],
        *,
        status: str,
    ) -> None:
        """Update a sequential tournament when its requested round count grows."""

        completed_at = (
            datetime.now(timezone.utc).isoformat() if status == "complete" else None
        )
        self._conn.execute(
            """
            UPDATE tournaments
            SET config_json = ?, status = ?, completed_at = ?
            WHERE id = ?
            """,
            (json.dumps(config), status, completed_at, tournament_id),
        )
        self._conn.commit()

    def insert_game(
        self,
        tournament_id: int,
        result: GameResult,
        *,
        slot_model_a: str,
        slot_model_b: str,
        swapped: bool = False,
        store_tick_log: bool = True,
    ) -> int:
        game_id = self._insert_game_row(
            tournament_id,
            result,
            slot_model_a=slot_model_a,
            slot_model_b=slot_model_b,
            swapped=swapped,
            store_tick_log=store_tick_log,
        )
        self._conn.commit()
        return game_id

    def _insert_game_row(
        self,
        tournament_id: int,
        result: GameResult,
        *,
        slot_model_a: str,
        slot_model_b: str,
        swapped: bool = False,
        store_tick_log: bool = True,
    ) -> int:
        """Insert a game without committing so compound writes can be atomic."""

        slot_model_a, slot_model_b = canonical_pair(slot_model_a, slot_model_b)
        now = datetime.now(timezone.utc).isoformat()
        tick_json = (
            json.dumps(result.tick_log) if store_tick_log and result.tick_log else None
        )
        cur = self._conn.execute(
            """
            INSERT INTO games (
                tournament_id, map_name, seed, model_player1, model_player2,
                slot_model_a, slot_model_b, swapped, winner, result, final_tick,
                draw, metrics_json, tick_log_json, replay_json_path, replay_html_path,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tournament_id,
                result.map_name,
                result.seed,
                result.model_player1,
                result.model_player2,
                slot_model_a,
                slot_model_b,
                1 if swapped else 0,
                result.winner,
                result.result,
                result.final_tick,
                1 if result.draw else 0,
                json.dumps(result.metrics),
                tick_json,
                result.replay_json_path,
                result.replay_html_path,
                now,
            ),
        )
        return int(cur.lastrowid)

    def create_swiss_round(
        self,
        tournament_id: int,
        round_number: int,
        standings_before: List[Dict[str, Any]],
        *,
        bye_player: str | None,
        bye_points: float,
        pairings: List[Dict[str, Any]],
    ) -> None:
        """Persist a round's pairings and complete game schedule atomically."""

        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO swiss_rounds (
                    tournament_id, round_number, status, standings_before_json,
                    bye_player, bye_points, created_at
                ) VALUES (?, ?, 'planned', ?, ?, ?, ?)
                """,
                (
                    tournament_id,
                    round_number,
                    json.dumps(standings_before),
                    bye_player,
                    bye_points,
                    now,
                ),
            )
            for pairing in pairings:
                cursor = self._conn.execute(
                    """
                    INSERT INTO swiss_pairings (
                        tournament_id, round_number, match_number, player_a,
                        player_b, relaxation_level, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'planned', ?)
                    """,
                    (
                        tournament_id,
                        round_number,
                        pairing["match_number"],
                        pairing["player_a"],
                        pairing["player_b"],
                        pairing.get("relaxation_level", 0),
                        now,
                    ),
                )
                pairing_id = int(cursor.lastrowid)
                for game in pairing["games"]:
                    self._conn.execute(
                        """
                        INSERT INTO swiss_pairing_games (
                            pairing_id, tournament_id, local_game_index,
                            global_game_index, map_name, seed, ordered_swapped
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            pairing_id,
                            tournament_id,
                            game["local_game_index"],
                            game["global_game_index"],
                            game["map_name"],
                            game["seed"],
                            1 if game["ordered_swapped"] else 0,
                        ),
                    )

    def mark_swiss_round_running(
        self,
        tournament_id: int,
        round_number: int,
    ) -> None:
        self._conn.execute(
            """
            UPDATE swiss_rounds SET status = 'running'
            WHERE tournament_id = ? AND round_number = ?
              AND status = 'planned'
            """,
            (tournament_id, round_number),
        )
        self._conn.execute(
            """
            UPDATE swiss_pairings SET status = 'running'
            WHERE tournament_id = ? AND round_number = ?
              AND status = 'planned'
            """,
            (tournament_id, round_number),
        )
        self._conn.commit()

    def insert_swiss_game(
        self,
        pairing_game_id: int,
        tournament_id: int,
        result: GameResult,
        *,
        slot_model_a: str,
        slot_model_b: str,
        swapped: bool,
        store_tick_log: bool,
    ) -> int:
        """Atomically store a result and attach it to its persisted schedule row."""

        with self._conn:
            row = self._conn.execute(
                """
                SELECT game_id FROM swiss_pairing_games
                WHERE id = ? AND tournament_id = ?
                """,
                (pairing_game_id, tournament_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown Swiss scheduled game id {pairing_game_id}")
            if row["game_id"] is not None:
                raise ValueError(
                    f"Swiss scheduled game id {pairing_game_id} already has a result"
                )
            game_id = self._insert_game_row(
                tournament_id,
                result,
                slot_model_a=slot_model_a,
                slot_model_b=slot_model_b,
                swapped=swapped,
                store_tick_log=store_tick_log,
            )
            self._conn.execute(
                "UPDATE swiss_pairing_games SET game_id = ? WHERE id = ?",
                (game_id, pairing_game_id),
            )
        return game_id

    def mark_swiss_pairing_complete(
        self,
        pairing_id: int,
        *,
        wins_a: int,
        wins_b: int,
        draws: int,
        points_a: float,
        points_b: float,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self._conn.execute(
            """
            UPDATE swiss_pairings
            SET status = 'complete', wins_a = ?, wins_b = ?, draws = ?,
                points_a = ?, points_b = ?, completed_at = ?
            WHERE id = ?
            """,
            (wins_a, wins_b, draws, points_a, points_b, now, pairing_id),
        )
        self._conn.commit()

    def mark_swiss_round_complete(
        self,
        tournament_id: int,
        round_number: int,
        standings_after: List[Dict[str, Any]],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn:
            incomplete = self._conn.execute(
                """
                SELECT COUNT(*) AS n FROM swiss_pairings
                WHERE tournament_id = ? AND round_number = ?
                  AND status != 'complete'
                """,
                (tournament_id, round_number),
            ).fetchone()
            if int(incomplete["n"]):
                raise ValueError(
                    f"cannot complete Swiss round {round_number}: pairings remain"
                )
            self._conn.execute(
                """
                UPDATE swiss_rounds
                SET status = 'complete', standings_after_json = ?, completed_at = ?
                WHERE tournament_id = ? AND round_number = ?
                """,
                (
                    json.dumps(standings_after),
                    now,
                    tournament_id,
                    round_number,
                ),
            )

    def list_swiss_rounds(self, tournament_id: int) -> List[Dict[str, Any]]:
        """Return persisted Swiss rounds, pairings, schedule rows, and results."""

        round_rows = self._conn.execute(
            """
            SELECT * FROM swiss_rounds
            WHERE tournament_id = ? ORDER BY round_number
            """,
            (tournament_id,),
        ).fetchall()
        rounds: List[Dict[str, Any]] = []
        for round_row in round_rows:
            round_data = dict(round_row)
            round_data["standings_before"] = json.loads(
                round_data["standings_before_json"]
            )
            round_data["standings_after"] = (
                json.loads(round_data["standings_after_json"])
                if round_data.get("standings_after_json")
                else None
            )
            pairing_rows = self._conn.execute(
                """
                SELECT * FROM swiss_pairings
                WHERE tournament_id = ? AND round_number = ?
                ORDER BY match_number
                """,
                (tournament_id, round_data["round_number"]),
            ).fetchall()
            pairings: List[Dict[str, Any]] = []
            for pairing_row in pairing_rows:
                pairing = dict(pairing_row)
                game_rows = self._conn.execute(
                    """
                    SELECT spg.*, g.model_player1, g.model_player2, g.winner,
                           g.result, g.final_tick, g.draw, g.metrics_json,
                           g.tick_log_json, g.replay_json_path,
                           g.replay_html_path
                    FROM swiss_pairing_games AS spg
                    LEFT JOIN games AS g ON g.id = spg.game_id
                    WHERE spg.pairing_id = ?
                    ORDER BY spg.local_game_index
                    """,
                    (pairing["id"],),
                ).fetchall()
                games: List[Dict[str, Any]] = []
                for game_row in game_rows:
                    game = dict(game_row)
                    if game.get("metrics_json") is not None:
                        game["metrics"] = json.loads(game["metrics_json"])
                    if game.get("tick_log_json"):
                        game["tick_log"] = json.loads(game["tick_log_json"])
                    games.append(game)
                pairing["games"] = games
                pairings.append(pairing)
            round_data["pairings"] = pairings
            rounds.append(round_data)
        return rounds

    def list_games(self, tournament_id: int) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM games WHERE tournament_id = ? ORDER BY id",
            (tournament_id,),
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["metrics"] = json.loads(d["metrics_json"])
            if d.get("tick_log_json"):
                d["tick_log"] = json.loads(d["tick_log_json"])
            out.append(d)
        return out

    def count_games_for_slot(
        self,
        model_a: str,
        model_b: str,
        map_name: str,
        swapped: bool,
    ) -> int:
        """Count stored games for this pair/map/side across all tournaments in the DB."""
        slot_a, slot_b = canonical_pair(model_a, model_b)
        row = self._conn.execute(
            """
            SELECT COUNT(*) AS n FROM games
            WHERE map_name = ? AND swapped = ?
              AND (
                (slot_model_a = ? AND slot_model_b = ?)
                OR (slot_model_b = ? AND slot_model_a = ?)
              )
            """,
            (map_name, 1 if swapped else 0, slot_a, slot_b, slot_a, slot_b),
        ).fetchone()
        return int(row["n"])

    def games_for_elo_models(self, models: List[str]) -> List[Dict[str, str]]:
        """All game results involving any of the given model ids (cumulative ELO)."""
        if not models:
            return []
        placeholders = ",".join("?" * len(models))
        rows = self._conn.execute(
            f"""
            SELECT model_player1, model_player2, result
            FROM games
            WHERE model_player1 IN ({placeholders})
               OR model_player2 IN ({placeholders})
            ORDER BY id
            """,
            (*models, *models),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_games_for_models(self, models: List[str]) -> List[Dict[str, Any]]:
        if not models:
            return []
        placeholders = ",".join("?" * len(models))
        rows = self._conn.execute(
            f"""
            SELECT * FROM games
            WHERE model_player1 IN ({placeholders})
               OR model_player2 IN ({placeholders})
            ORDER BY id
            """,
            (*models, *models),
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["metrics"] = json.loads(d["metrics_json"])
            if d.get("tick_log_json"):
                d["tick_log"] = json.loads(d["tick_log_json"])
            out.append(d)
        return out
