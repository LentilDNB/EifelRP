"""NEXUS OS career layer for EifelRP.

Adds persistent reputation, career ranks and claimable objectives without
replacing EifelRP's existing economy, contracts, garage or telemetry systems.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

RANKS = [
    {"name": "Unknown Driver", "xp": 0, "title": "New Arrival"},
    {"name": "Local Regular", "xp": 250, "title": "Known on the roads"},
    {"name": "Road Veteran", "xp": 750, "title": "Trusted local"},
    {"name": "Eifel Specialist", "xp": 1500, "title": "Eifel road expert"},
    {"name": "Ring Contender", "xp": 3000, "title": "Nordschleife contender"},
    {"name": "Nordschleife Elite", "xp": 5000, "title": "Elite driver"},
    {"name": "Nordschleife King", "xp": 8000, "title": "Legend of the Green Hell"},
]

OBJECTIVES = [
    {"id": "first_contract", "name": "First Run", "description": "Complete your first courier or passenger contract.", "xp": 100, "kind": "contracts", "target": 1},
    {"id": "five_contracts", "name": "Reliable Operator", "description": "Complete five contracts.", "xp": 250, "kind": "contracts", "target": 5},
    {"id": "ring_lap", "name": "Green Hell Calling", "description": "Complete a valid Nordschleife lap.", "xp": 300, "kind": "laps", "target": 1},
    {"id": "five_ring_laps", "name": "Ring Regular", "description": "Complete five valid Nordschleife laps.", "xp": 600, "kind": "laps", "target": 5},
    {"id": "first_car", "name": "Building the Fleet", "description": "Own two or more vehicles.", "xp": 200, "kind": "cars", "target": 2},
    {"id": "clean_distance", "name": "Smooth Operator", "description": "Drive 50 clean kilometres.", "xp": 250, "kind": "clean_km", "target": 50},
]

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

class NexusCareer:
    """Career progression backed by the existing EifelRP SQLite database."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self.conn = db._conn
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS nexus_profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                driver_name TEXT NOT NULL DEFAULT '',
                xp INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS nexus_objectives (
                objective_id TEXT PRIMARY KEY,
                claimed_at TEXT NOT NULL,
                xp_awarded INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS nexus_counters (
                metric TEXT PRIMARY KEY,
                value REAL NOT NULL DEFAULT 0
            );
        """)
        columns = {str(row["name"]) for row in self.conn.execute("PRAGMA table_info(nexus_profile)").fetchall()}
        if "driver_name" not in columns:
            self.conn.execute("ALTER TABLE nexus_profile ADD COLUMN driver_name TEXT NOT NULL DEFAULT ''")
        now = _now()
        self.conn.execute(
            "INSERT OR IGNORE INTO nexus_profile (id, driver_name, xp, created_at, updated_at) VALUES (1, '', 0, ?, ?)",
            (now, now),
        )
        self.conn.commit()

    def _stats(self) -> dict[str, float | int]:
        row = self.conn.execute("""
            SELECT
              (SELECT COUNT(*) FROM contract_history) AS contracts,
              (SELECT COUNT(*) FROM nordschleife_laps WHERE valid = 1) AS laps,
              (SELECT COUNT(*) FROM garage_cars) AS cars,
              (SELECT COUNT(*) FROM tickets) AS tickets,
              (SELECT COALESCE(clean_km, 0) FROM wallet WHERE id = 1) AS clean_km,
              (SELECT COALESCE(total_earned, 0) FROM wallet WHERE id = 1) AS total_earned,
              (SELECT COALESCE(total_fines, 0) FROM wallet WHERE id = 1) AS total_fines
        """).fetchone()
        return {
            "contracts": int(row["contracts"] or 0),
            "laps": int(row["laps"] or 0),
            "cars": int(row["cars"] or 0),
            "tickets": int(row["tickets"] or 0),
            "clean_km": round(float(row["clean_km"] or 0), 1),
            "total_earned": round(float(row["total_earned"] or 0), 2),
            "total_fines": round(float(row["total_fines"] or 0), 2),
        }

    def sync_activity(self) -> None:
        """Convert new EifelRP career activity into NEXUS reputation exactly once."""
        stats = self._stats()
        metrics = {
            "contracts": float(stats["contracts"]),
            "laps": float(stats["laps"]),
            "tickets": float(stats["tickets"]),
            "clean_km": float(int(float(stats["clean_km"]))),
        }
        rates = {"contracts": 60, "laps": 100, "tickets": -20, "clean_km": 2}
        total_delta = 0
        for metric, current in metrics.items():
            row = self.conn.execute(
                "SELECT value FROM nexus_counters WHERE metric = ?", (metric,)
            ).fetchone()
            previous = float(row["value"]) if row else 0.0
            delta = max(0, int(current - previous))
            total_delta += delta * rates[metric]
            self.conn.execute(
                "INSERT INTO nexus_counters (metric, value) VALUES (?, ?) "
                "ON CONFLICT(metric) DO UPDATE SET value = excluded.value",
                (metric, current),
            )
        if total_delta:
            self.conn.execute(
                "UPDATE nexus_profile SET xp = MAX(0, xp + ?), updated_at = ? WHERE id = 1",
                (total_delta, _now()),
            )
        self.conn.commit()

    def snapshot(self) -> dict[str, Any]:
        self.sync_activity()
        row = self.conn.execute("SELECT driver_name, xp FROM nexus_profile WHERE id = 1").fetchone()
        driver_name = str(row["driver_name"] or "") if row else ""
        xp = int(row["xp"] if row else 0)
        rank_index = max(i for i, rank in enumerate(RANKS) if xp >= rank["xp"])
        rank = dict(RANKS[rank_index])
        next_rank = RANKS[rank_index + 1] if rank_index + 1 < len(RANKS) else None
        claimed_rows = self.conn.execute("SELECT objective_id FROM nexus_objectives").fetchall()
        claimed = {str(r["objective_id"]) for r in claimed_rows}
        stats = self._stats()
        objectives = []
        for item in OBJECTIVES:
            progress = stats[item["kind"]]
            objectives.append({
                **item,
                "progress": progress,
                "complete": progress >= item["target"],
                "claimed": item["id"] in claimed,
            })
        wallet = self.db.get_wallet()
        return {
            "product": "NEXUS OS",
            "tagline": "Powered by Eifel RP",
            "driver_name": driver_name,
            "xp": xp,
            "rank": rank,
            "next_rank": next_rank,
            "progress_to_next": 100 if next_rank is None else round(
                min(100, max(0, (xp - rank["xp"]) / (next_rank["xp"] - rank["xp"]) * 100)), 1
            ),
            "wallet": wallet,
            "stats": stats,
            "objectives": objectives,
            "recent_claims": [
                dict(r) for r in self.conn.execute(
                    "SELECT objective_id, claimed_at, xp_awarded FROM nexus_objectives ORDER BY claimed_at DESC LIMIT 8"
                ).fetchall()
            ],
        }

    def set_driver_name(self, driver_name: str) -> dict[str, Any]:
        """Persist the player's chosen career identity without changing career progress."""
        name = " ".join(str(driver_name or "").strip().split())
        if not name:
            raise ValueError("Enter a driver name to continue.")
        if len(name) > 32:
            raise ValueError("Driver name must be 32 characters or fewer.")
        if any(ord(char) < 32 for char in name):
            raise ValueError("Driver name contains unsupported characters.")
        self.conn.execute(
            "UPDATE nexus_profile SET driver_name = ?, updated_at = ? WHERE id = 1",
            (name, _now()),
        )
        self.conn.commit()
        return self.snapshot()

    def claim_objective(self, objective_id: str) -> dict[str, Any]:
        objective = next((o for o in OBJECTIVES if o["id"] == str(objective_id)), None)
        if objective is None:
            raise ValueError("Unknown NEXUS objective.")
        stats = self._stats()
        if stats[objective["kind"]] < objective["target"]:
            raise ValueError("Objective requirements have not been met yet.")
        now = _now()
        try:
            self.conn.execute(
                "INSERT INTO nexus_objectives (objective_id, claimed_at, xp_awarded) VALUES (?, ?, ?)",
                (objective["id"], now, objective["xp"]),
            )
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise ValueError("This objective has already been claimed.") from exc
            raise
        self.conn.execute(
            "UPDATE nexus_profile SET xp = xp + ?, updated_at = ? WHERE id = 1",
            (objective["xp"], now),
        )
        self.conn.commit()
        return self.snapshot()
