"""Local SQLite caching layer for MTC license plate lookups."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import DB_PATH, DEFAULT_CACHE_TTL_DAYS
from modules.models import MTCAuthRecord, MTCQueryResult
from modules.normalizer import evaluate_mtc_validity, normalize_plate


class MTCCacheDB:
    """SQLite cache storing MTC vehicle ownership and authorization records."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS mtc_plate_cache (
                    plate TEXT PRIMARY KEY,
                    found INTEGER NOT NULL,
                    owner_ruc TEXT NOT NULL DEFAULT '',
                    owner_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '',
                    vigente_hasta TEXT NOT NULL DEFAULT '',
                    is_valid INTEGER NOT NULL DEFAULT 0,
                    constancia_tuce TEXT NOT NULL DEFAULT '',
                    codigo_mtc TEXT NOT NULL DEFAULT '',
                    modalidad TEXT NOT NULL DEFAULT '',
                    all_records_json TEXT NOT NULL DEFAULT '[]',
                    queried_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _row_to_result(self, row: sqlite3.Row) -> MTCQueryResult:
        raw_records = json.loads(row["all_records_json"] or "[]")
        records: list[MTCAuthRecord] = []
        for item in raw_records:
            rec = MTCAuthRecord.from_dict(item)
            # Re-evaluate expiration against current date so cached expired records are caught
            is_valid, reason = evaluate_mtc_validity(rec.estado, rec.vigente_hasta)
            rec.is_valid = is_valid
            rec.validity_reason = reason
            records.append(rec)

        found = bool(row["found"])
        if found and records:
            is_valid = any(r.is_valid for r in records)
        elif found:
            is_valid, _ = evaluate_mtc_validity(row["status"], row["vigente_hasta"])
        else:
            is_valid = False

        return MTCQueryResult(
            plate=row["plate"],
            found=found,
            owner_ruc=row["owner_ruc"],
            owner_name=row["owner_name"],
            status=row["status"],
            vigente_hasta=row["vigente_hasta"],
            is_valid=is_valid,
            constancia_tuce=row["constancia_tuce"],
            codigo_mtc=row["codigo_mtc"],
            modalidad=row["modalidad"],
            all_records=records,
            queried_at=row["queried_at"],
            source="缓存命中",
            error_msg="",
        )

    def _is_fresh(self, queried_at_iso: str, ttl_days: int) -> bool:
        try:
            ts = datetime.fromisoformat(queried_at_iso)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except ValueError:
            return False
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(0, ttl_days))
        return ts >= cutoff

    def get_plate(
        self,
        plate: str,
        ttl_days: int = DEFAULT_CACHE_TTL_DAYS,
        force_refresh: bool = False,
    ) -> MTCQueryResult | None:
        if force_refresh:
            return None
        norm = normalize_plate(plate)
        if not norm:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM mtc_plate_cache WHERE plate = ?", (norm,)
            ).fetchone()
        if row is None:
            return None
        if not self._is_fresh(row["queried_at"], ttl_days):
            return None
        return self._row_to_result(row)

    def get_plates_bulk(
        self,
        plates: list[str],
        ttl_days: int = DEFAULT_CACHE_TTL_DAYS,
        force_refresh: bool = False,
    ) -> dict[str, MTCQueryResult]:
        if force_refresh or not plates:
            return {}
        norm_plates = sorted({normalize_plate(p) for p in plates if normalize_plate(p)})
        if not norm_plates:
            return {}
        placeholders = ",".join("?" for _ in norm_plates)
        hits: dict[str, MTCQueryResult] = {}
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM mtc_plate_cache WHERE plate IN ({placeholders})",
                norm_plates,
            ).fetchall()
        for row in rows:
            if self._is_fresh(row["queried_at"], ttl_days):
                hits[row["plate"]] = self._row_to_result(row)
        return hits

    def upsert_plate(self, result: MTCQueryResult) -> None:
        """Persist a completed MTC lookup result. Failed network queries are not cached."""
        if result.error_msg:
            return
        norm = normalize_plate(result.plate)
        if not norm:
            return
        queried_at = result.queried_at or datetime.now(timezone.utc).isoformat()
        records_json = json.dumps(
            [r.to_dict() for r in result.all_records], ensure_ascii=False
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mtc_plate_cache (
                    plate, found, owner_ruc, owner_name, status, vigente_hasta,
                    is_valid, constancia_tuce, codigo_mtc, modalidad,
                    all_records_json, queried_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plate) DO UPDATE SET
                    found = excluded.found,
                    owner_ruc = excluded.owner_ruc,
                    owner_name = excluded.owner_name,
                    status = excluded.status,
                    vigente_hasta = excluded.vigente_hasta,
                    is_valid = excluded.is_valid,
                    constancia_tuce = excluded.constancia_tuce,
                    codigo_mtc = excluded.codigo_mtc,
                    modalidad = excluded.modalidad,
                    all_records_json = excluded.all_records_json,
                    queried_at = excluded.queried_at
                """,
                (
                    norm,
                    1 if result.found else 0,
                    result.owner_ruc,
                    result.owner_name,
                    result.status,
                    result.vigente_hasta,
                    1 if result.is_valid else 0,
                    result.constancia_tuce,
                    result.codigo_mtc,
                    result.modalidad,
                    records_json,
                    queried_at,
                ),
            )
            conn.commit()

    def get_stats(self, ttl_days: int = DEFAULT_CACHE_TTL_DAYS) -> dict[str, int | str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT found, is_valid, queried_at FROM mtc_plate_cache"
            ).fetchall()
        total = len(rows)
        fresh = sum(1 for r in rows if self._is_fresh(r["queried_at"], ttl_days))
        found_cnt = sum(1 for r in rows if r["found"])
        latest = max((r["queried_at"] for r in rows), default="")
        return {
            "total": total,
            "fresh": fresh,
            "found": found_cnt,
            "not_found": total - found_cnt,
            "latest_queried_at": latest,
        }

    def list_all_cached(self, limit: int = 500) -> list[dict[str, str | int | bool]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT plate, found, owner_ruc, owner_name, status,
                       vigente_hasta, constancia_tuce, codigo_mtc, queried_at
                FROM mtc_plate_cache
                ORDER BY queried_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_cache(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM mtc_plate_cache")
            conn.commit()
            return cur.rowcount
