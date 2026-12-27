"""Local append-only ICCC log with bounded retention."""

import sqlite3
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .state import Record

CLEARANCE = "Holding all-red 1s longer so a late vehicle clears the crossing safely"

MESSAGES = {
    "ALL_RED_EXTENDED": ("Clearing Crossing", CLEARANCE),
    "SYSTEM_STOP": (
        "System Stopped · Flashing Amber Active",
        "Caution · Proceed Carefully",
    ),
    "SYSTEM_RESTORE": (
        "Smart Control Restored",
        "The crossing cleared before automatic signals resumed.",
    ),
    "VISION_CRASH": (
        "Safe Backup Activated",
        "Camera processing stopped. The backup timer took over.",
    ),
    "RTSP_DROP": ("Camera Connection Lost", "The camera stopped sending pictures."),
    "DENSE_FOG_FALLBACK": (
        "Heavy Fog Detected",
        "The road is too foggy for a reliable count.",
    ),
    "STALLED_VEHICLE": (
        "Broken-Down Bus Detected",
        "Traffic is moving around a stopped bus.",
    ),
    "MMU_INTERLOCK": ("Safety Stop", "Conflicting signal requests were stopped."),
    "POLICE_OVERRIDE": (
        "Officer Manual Override",
        "An officer requested a signal change.",
    ),
    "AUTO_RECOVERED": (
        "Camera Auto-Recovered",
        "The camera is sending clear pictures again.",
    ),
}


class Alert(Record):
    alert_id: str = Field(default_factory=lambda: uuid4().hex)
    timestamp_s: float
    junction_id: str
    severity: Literal["INFO", "WARN", "CRITICAL"]
    fault_code: Literal[
        "ALL_RED_EXTENDED",
        "SYSTEM_STOP",
        "SYSTEM_RESTORE",
        "VISION_CRASH",
        "RTSP_DROP",
        "DENSE_FOG_FALLBACK",
        "STALLED_VEHICLE",
        "MMU_INTERLOCK",
        "POLICE_OVERRIDE",
        "AUTO_RECOVERED",
    ]
    root_cause: str
    auto_fix_action: str
    current_safety_mode: str
    run_id: str

    def public(self):
        title, summary = MESSAGES[self.fault_code]
        if self.fault_code == "POLICE_OVERRIDE":
            summary = {
                "RELEASE_TO_AUTO": "Automatic signals resumed.",
                "ALL_RED_HOLD": "The officer requested red in all directions.",
                "FORCE_PHASE EW_GREEN": "The officer requested green on the main road.",
                "FORCE_PHASE NS_GREEN": "The officer requested green on the side road.",
            }.get(self.root_cause, summary)
        return dict(
            self.model_dump(mode="json"),
            sim_time_s=self.timestamp_s,
            title=title,
            summary=summary,
        )


class IncidentManager:
    def __init__(self, path="results/raw/queuesense_blackbox.db", capacity=4096):
        if capacity < 1:
            raise ValueError("Positive retention required")
        self.run_id = uuid4().hex
        self.capacity = capacity
        Path(path).parent.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(path, timeout=0.25)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=64;
            PRAGMA journal_size_limit=1048576;
            CREATE TABLE IF NOT EXISTS incidents(
                alert_id TEXT PRIMARY KEY, timestamp_s REAL, junction_id TEXT,
                severity TEXT, fault_code TEXT, root_cause TEXT,
                auto_fix_action TEXT, current_safety_mode TEXT);
            CREATE TRIGGER IF NOT EXISTS immutable BEFORE UPDATE ON incidents
            BEGIN SELECT RAISE(ABORT,'Immutable incident'); END;
        """)

        if "run_id" not in {
            row["name"] for row in self.db.execute("PRAGMA table_info(incidents)")
        }:
            self.db.execute(
                "ALTER TABLE incidents ADD COLUMN run_id TEXT NOT NULL DEFAULT 'legacy'"
            )

    def record(self, **fields):
        alert = Alert(run_id=self.run_id, **fields)
        with self.db:
            self.db.execute(
                "INSERT INTO incidents VALUES(?,?,?,?,?,?,?,?,?)",
                tuple(alert.model_dump().values()),
            )
            self.db.execute(
                """DELETE FROM incidents WHERE rowid <=
                (SELECT rowid FROM incidents ORDER BY rowid DESC LIMIT 1 OFFSET ?)""",
                (self.capacity,),
            )
        return alert

    def events(self):
        return [
            Alert(**row)
            for row in self.db.execute("SELECT * FROM incidents ORDER BY rowid")
        ]

    def close(self):
        self.db.close()
