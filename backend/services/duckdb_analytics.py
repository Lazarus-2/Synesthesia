"""In-process OLAP analytics engine for musicology using DuckDB.

Attaches to SQLite WAL in zero-config embedded mode or operates standalone in-memory.
Provides vectorized aggregate musicology queries: chord frequencies, key distributions,
tempo statistics, harmonic transition matrices, and progression n-grams.

Vault refs:
  - Phase 2 Feature 10: Zero-Config Embedded SQLite WAL + DuckDB Mode
  - docs/research/02_system_architecture_distributed_processing.md (Section 4)
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import duckdb

logger = logging.getLogger(__name__)


class EmbeddedMusicologyAnalytics:
    """Vectorized in-process OLAP analytics engine powered by DuckDB."""

    def __init__(
        self,
        duckdb_path: str = ":memory:",
        sqlite_path: str | Path | None = None,
        connection: duckdb.DuckDBPyConnection | None = None,
    ) -> None:
        self.duckdb_path = str(duckdb_path)
        self.sqlite_path = Path(sqlite_path).resolve() if sqlite_path else None
        self.con = connection or duckdb.connect(database=self.duckdb_path)
        self._sqlite_attached = False
        self._ensure_local_schema()

        if self.sqlite_path is not None:
            self.attach_sqlite(self.sqlite_path)

    def _ensure_local_schema(self) -> None:
        """Create fallback local in-memory table if querying standalone."""
        self.con.execute(
            """
            CREATE TABLE IF NOT EXISTS analyses (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                created_at DOUBLE,
                title TEXT,
                data JSON
            );
            """
        )

    def attach_sqlite(self, sqlite_path: str | Path) -> None:
        """Attach SQLite database file using DuckDB's sqlite scanner."""
        resolved = Path(sqlite_path).resolve()
        self.sqlite_path = resolved
        escaped_path = str(resolved).replace("'", "''")
        try:
            self.con.execute(f"ATTACH '{escaped_path}' AS sqlite_db (TYPE SQLITE);")
            self._sqlite_attached = True
            logger.info("DuckDB attached to SQLite database: %s", resolved)
        except Exception as e:
            logger.warning("Could not attach SQLite database %s: %s", resolved, e)
            self._sqlite_attached = False

    @property
    def source_table(self) -> str:
        """Resolve active table reference (attached SQLite or local table)."""
        if self._sqlite_attached:
            try:
                self.con.execute("SELECT 1 FROM sqlite_db.analyses LIMIT 0")
                return "sqlite_db.analyses"
            except Exception:
                pass
            try:
                self.con.execute("SELECT 1 FROM sqlite_db.song_analyses LIMIT 0")
                return "sqlite_db.song_analyses"
            except Exception:
                pass
            return "sqlite_db.analyses"
        return "analyses"

    def _table_exists(self) -> bool:
        """Check if source table is accessible."""
        try:
            self.con.execute(f"SELECT 1 FROM {self.source_table} LIMIT 0")
            return True
        except Exception:
            return False

    def _get_columns(self) -> list[str]:
        """Return list of column names for the source table."""
        try:
            rows = self.con.execute(f"DESCRIBE {self.source_table}").fetchall()
            return [str(row[0]).lower() for row in rows]
        except Exception:
            return []

    def insert_analysis(
        self,
        id: str,
        user_id: str | None = None,
        title: str | None = None,
        data: dict[str, Any] | str = "",
        created_at: float | None = None,
    ) -> None:
        """Insert or replace an analysis record in the local DuckDB table."""
        ts = time.time() if created_at is None else float(created_at)
        data_json = json.dumps(data, default=str) if not isinstance(data, str) else data
        self.con.execute(
            """
            INSERT OR REPLACE INTO analyses (id, user_id, created_at, title, data)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(id), user_id, ts, title, data_json),
        )

    def load_analyses(self, analyses: list[dict[str, Any]]) -> None:
        """Batch load a list of analysis documents into the local table."""
        for item in analyses:
            item_id = str(item.get("id") or item.get("_id") or "")
            if not item_id:
                continue
            user_id = item.get("user_id")
            title = item.get("title")
            created_at = item.get("created_at")
            if hasattr(created_at, "timestamp"):
                ts = created_at.timestamp()
            elif isinstance(created_at, (int, float)):
                ts = float(created_at)
            else:
                ts = time.time()
            data = item.get("data") if "data" in item and isinstance(item["data"], dict) else item
            self.insert_analysis(id=item_id, user_id=user_id, title=title, data=data, created_at=ts)

    def get_top_chords(self, limit: int = 20) -> list[dict[str, Any]]:
        """Compute the most frequent chords across all analyzed songs."""
        if not self._table_exists():
            return []

        cols = self._get_columns()
        table = self.source_table

        if "chords_json" in cols:
            query = f"""
            WITH raw_chords AS (
                SELECT 
                    unnest(
                        list_transform(
                            cast(json_extract(chords_json, '$[*].chord') as VARCHAR[]),
                            lambda x: replace(x, '"', '')
                        )
                    ) as chord
                FROM {table}
                WHERE chords_json IS NOT NULL
            )
            SELECT chord, count(*) as count
            FROM raw_chords
            WHERE chord IS NOT NULL AND chord != '' AND chord != 'N'
            GROUP BY chord
            ORDER BY count DESC
            LIMIT {limit}
            """
        else:
            query = f"""
            WITH raw_chords AS (
                SELECT 
                    unnest(
                        CASE 
                            WHEN json_extract(data, '$.chords[0].chord') IS NOT NULL 
                                THEN list_transform(
                                    cast(json_extract(data, '$.chords[*].chord') as VARCHAR[]),
                                    lambda x: replace(x, '"', '')
                                )
                            WHEN json_extract(data, '$.chords[0]') IS NOT NULL
                                THEN list_transform(
                                    cast(json_extract(data, '$.chords[*]') as VARCHAR[]),
                                    lambda x: replace(x, '"', '')
                                )
                            ELSE []
                        END
                    ) as chord
                FROM {table}
                WHERE data IS NOT NULL
            )
            SELECT chord, count(*) as count
            FROM raw_chords
            WHERE chord IS NOT NULL AND chord != '' AND chord != 'N'
            GROUP BY chord
            ORDER BY count DESC
            LIMIT {limit}
            """

        try:
            rows = self.con.execute(query).fetchall()
            return [{"chord": str(row[0]), "count": int(row[1])} for row in rows]
        except Exception as e:
            logger.error("Error computing top chords: %s", e)
            return []

    def get_key_distribution(self) -> list[dict[str, Any]]:
        """Compute musical key frequency distribution across all analyzed songs."""
        if not self._table_exists():
            return []

        cols = self._get_columns()
        table = self.source_table

        if "key" in cols:
            query = f"""
            SELECT 
                replace(key, '"', '') as key,
                count(*) as count
            FROM {table}
            WHERE key IS NOT NULL AND replace(key, '"', '') != ''
            GROUP BY 1
            ORDER BY count DESC
            """
        else:
            query = f"""
            SELECT 
                replace(json_extract_string(data, '$.key'), '"', '') as key,
                count(*) as count
            FROM {table}
            WHERE data IS NOT NULL 
              AND json_extract_string(data, '$.key') IS NOT NULL 
              AND json_extract_string(data, '$.key') != ''
            GROUP BY 1
            ORDER BY count DESC
            """

        try:
            rows = self.con.execute(query).fetchall()
            return [{"key": str(row[0]), "count": int(row[1])} for row in rows]
        except Exception as e:
            logger.error("Error computing key distribution: %s", e)
            return []

    def get_tempo_statistics(self) -> dict[str, Any]:
        """Compute summary statistics for song tempos (avg, min, max, median, count)."""
        default_stats = {
            "avg": 0.0,
            "min": 0.0,
            "max": 0.0,
            "median": 0.0,
            "count": 0,
            "avg_tempo": 0.0,
            "min_tempo": 0.0,
            "max_tempo": 0.0,
            "median_tempo": 0.0,
        }
        if not self._table_exists():
            return default_stats

        cols = self._get_columns()
        table = self.source_table

        if "tempo" in cols:
            query = f"""
            SELECT 
                coalesce(round(avg(cast(tempo as double)), 2), 0.0),
                coalesce(round(min(cast(tempo as double)), 2), 0.0),
                coalesce(round(max(cast(tempo as double)), 2), 0.0),
                coalesce(round(median(cast(tempo as double)), 2), 0.0),
                count(cast(tempo as double))
            FROM {table}
            WHERE tempo IS NOT NULL
            """
        else:
            query = f"""
            SELECT 
                coalesce(round(avg(cast(json_extract(data, '$.tempo') as double)), 2), 0.0),
                coalesce(round(min(cast(json_extract(data, '$.tempo') as double)), 2), 0.0),
                coalesce(round(max(cast(json_extract(data, '$.tempo') as double)), 2), 0.0),
                coalesce(round(median(cast(json_extract(data, '$.tempo') as double)), 2), 0.0),
                count(cast(json_extract(data, '$.tempo') as double))
            FROM {table}
            WHERE data IS NOT NULL AND json_extract(data, '$.tempo') IS NOT NULL
            """

        try:
            row = self.con.execute(query).fetchone()
            if row is None or row[4] == 0:
                return default_stats
            avg_v = float(row[0])
            min_v = float(row[1])
            max_v = float(row[2])
            med_v = float(row[3])
            cnt_v = int(row[4])
            return {
                "avg": avg_v,
                "min": min_v,
                "max": max_v,
                "median": med_v,
                "count": cnt_v,
                "avg_tempo": avg_v,
                "min_tempo": min_v,
                "max_tempo": max_v,
                "median_tempo": med_v,
            }
        except Exception as e:
            logger.error("Error computing tempo statistics: %s", e)
            return default_stats

    def get_progression_ngrams(self, n: int = 2, limit: int = 10) -> list[dict[str, Any]]:
        """Compute the most common chord progression n-grams of length n."""
        if n < 1:
            raise ValueError(f"n must be at least 1, got {n}")

        if not self._table_exists():
            return []

        cols = self._get_columns()
        table = self.source_table

        if "chords_json" in cols:
            chords_expr = "list_transform(cast(json_extract(chords_json, '$[*].chord') as VARCHAR[]), lambda x: replace(x, '\"', ''))"
        else:
            chords_expr = """
            CASE 
                WHEN json_extract(data, '$.chords[0].chord') IS NOT NULL 
                    THEN list_transform(cast(json_extract(data, '$.chords[*].chord') as VARCHAR[]), lambda x: replace(x, '"', ''))
                WHEN json_extract(data, '$.chords[0]') IS NOT NULL
                    THEN list_transform(cast(json_extract(data, '$.chords[*]') as VARCHAR[]), lambda x: replace(x, '"', ''))
                ELSE []
            END
            """

        if n == 1:
            query = f"""
            WITH song_chords AS (
                SELECT unnest({chords_expr}) as chord
                FROM {table}
                WHERE {('chords_json' if 'chords_json' in cols else 'data')} IS NOT NULL
            )
            SELECT chord as ngram, count(*) as count
            FROM song_chords
            WHERE chord IS NOT NULL AND chord != '' AND chord != 'N'
            GROUP BY chord
            ORDER BY count DESC
            LIMIT {limit}
            """
        else:
            offset = n - 1
            query = f"""
            WITH song_chords AS (
                SELECT 
                    id,
                    {chords_expr} as chords
                FROM {table}
                WHERE {('chords_json' if 'chords_json' in cols else 'data')} IS NOT NULL
            ),
            filtered_songs AS (
                SELECT id, list_filter(chords, lambda x: x IS NOT NULL AND x != '' AND x != 'N') as chords
                FROM song_chords
                WHERE len(chords) >= {n}
            ),
            ngrams AS (
                SELECT 
                    array_to_string(chords[i : i + {offset}], ' -> ') as ngram
                FROM filtered_songs, generate_series(1, len(chords) - {n} + 1) as s(i)
            )
            SELECT ngram, count(*) as count
            FROM ngrams
            WHERE ngram IS NOT NULL AND ngram != ''
            GROUP BY ngram
            ORDER BY count DESC
            LIMIT {limit}
            """

        try:
            rows = self.con.execute(query).fetchall()
            return [{"ngram": str(row[0]), "count": int(row[1])} for row in rows]
        except Exception as e:
            logger.error("Error computing progression n-grams: %s", e)
            return []

    def get_harmonic_transition_matrix(self, limit: int = 100) -> list[dict[str, Any]]:
        """Compute bigram transition probabilities between chords across all analyzed songs."""
        if not self._table_exists():
            return []

        cols = self._get_columns()
        table = self.source_table

        if "chords_json" in cols:
            chords_expr = "list_transform(cast(json_extract(chords_json, '$[*].chord') as VARCHAR[]), lambda x: replace(x, '\"', ''))"
        else:
            chords_expr = """
            CASE 
                WHEN json_extract(data, '$.chords[0].chord') IS NOT NULL 
                    THEN list_transform(cast(json_extract(data, '$.chords[*].chord') as VARCHAR[]), lambda x: replace(x, '"', ''))
                WHEN json_extract(data, '$.chords[0]') IS NOT NULL
                    THEN list_transform(cast(json_extract(data, '$.chords[*]') as VARCHAR[]), lambda x: replace(x, '"', ''))
                ELSE []
            END
            """

        query = f"""
        WITH song_chords AS (
            SELECT 
                id,
                list_filter({chords_expr}, lambda x: x IS NOT NULL AND x != '' AND x != 'N') as chords
            FROM {table}
            WHERE {('chords_json' if 'chords_json' in cols else 'data')} IS NOT NULL
        ),
        pairs AS (
            SELECT 
                chords[i] as source_chord,
                chords[i + 1] as target_chord
            FROM song_chords, generate_series(1, len(chords) - 1) as s(i)
            WHERE len(chords) >= 2
        ),
        counts AS (
            SELECT 
                source_chord,
                target_chord,
                count(*) as transition_count
            FROM pairs
            WHERE source_chord IS NOT NULL AND target_chord IS NOT NULL
            GROUP BY 1, 2
        )
        SELECT 
            source_chord,
            target_chord,
            transition_count,
            round(transition_count * 100.0 / sum(transition_count) OVER (PARTITION BY source_chord), 2) AS transition_prob_pct
        FROM counts
        ORDER BY transition_count DESC
        LIMIT {limit}
        """

        try:
            rows = self.con.execute(query).fetchall()
            return [
                {
                    "source_chord": str(row[0]),
                    "target_chord": str(row[1]),
                    "transition_count": int(row[2]),
                    "transition_prob_pct": float(row[3]),
                }
                for row in rows
            ]
        except Exception as e:
            logger.error("Error computing harmonic transition matrix: %s", e)
            return []

    def close(self) -> None:
        """Close the underlying DuckDB connection."""
        try:
            self.con.close()
        except Exception:
            pass
