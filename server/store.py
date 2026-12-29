"""Durable single-writer store combining Ripple Database, WAL, checkpoints, and delta history."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ripple.engine import Database
from ripple.sql.ast import CreateLiveViewStmt, CreateTableStmt
from ripple.sql.errors import SQLPlanError
from ripple.sql.parser import parse_sql
from ripple.sql.planner import plan_select
from ripple.table import InvalidDeltaError
from ripple.types import Row
from ripple.zset import ZSet
from server.checkpoint import load_checkpoint, save_checkpoint
from server.wal import WriteAheadLog


def zset_to_json(z: ZSet) -> list[list[Any]]:
    """Serialize a ZSet to JSON-friendly [[row_list, weight], ...]."""
    return [[list(row), weight] for row, weight in z.items()]


def zset_from_json(raw: list[list[Any]]) -> ZSet:
    """Deserialize [[row_list, weight], ...] back into a ZSet."""
    entries: list[tuple[Row, int]] = []
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError(f"Expected [row, weight] pair, got {item!r}")
        row_list, weight = item
        if not isinstance(row_list, list):
            raise ValueError(f"Expected row as list, got {row_list!r}")
        entries.append((tuple(row_list), weight))
    return ZSet(entries)


@dataclass(frozen=True)
class TxResult:
    seq: int
    tx_id: str
    duplicate: bool
    view_deltas: dict[str, ZSet]
    delta_ms: float
    created_name: str | None = None


class DurableStore:
    """Thread-safe single-writer durable Ripple store.

    - Serializes all writes via a single lock.
    - Deduplicates client retries by `tx_id`.
    - Appends and fsyncs WAL before acknowledging any transaction.
    - Supports atomic checkpoints and bounded numbered delta history for
      gapless WebSocket subscriber resume.
    """

    def __init__(
        self,
        data_dir: Path | str,
        *,
        checkpoint_interval: int = 100,
        delta_history_limit: int = 256,
        max_tx_ids: int = 10_000,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._wal_path = self._data_dir / "ripple.wal"
        self._checkpoint_interval = max(1, checkpoint_interval)
        self._delta_history_limit = max(1, delta_history_limit)
        self._max_tx_ids = max(1, max_tx_ids)

        self._lock = threading.Lock()
        self._db = Database()
        self._seq: int = 0
        self._wal_records_since_ckpt: int = 0
        self._ddl_log: list[str] = []
        self._applied_tx_ids: OrderedDict[str, int] = OrderedDict()
        # Numbered delta history: deque of (seq, {view_name: ZSet})
        self._history: deque[tuple[int, dict[str, ZSet]]] = deque(
            maxlen=self._delta_history_limit
        )
        self._last_delta_ms: float = 0.0

        self._recover()
        self._wal = WriteAheadLog(self._wal_path)

    def _record_tx_id(self, tx_id: str, seq: int) -> None:
        self._applied_tx_ids[tx_id] = seq
        self._applied_tx_ids.move_to_end(tx_id)
        while len(self._applied_tx_ids) > self._max_tx_ids:
            self._applied_tx_ids.popitem(last=False)

    def _recover(self) -> None:
        ckpt = load_checkpoint(self._data_dir)
        if ckpt is not None:
            self._seq = int(ckpt["last_seq"])
            self._applied_tx_ids = OrderedDict()
            for k, v in ckpt.get("applied_tx_ids", {}).items():
                self._record_tx_id(str(k), int(v))
            ddl_log: list[str] = list(ckpt.get("ddl_log", []))
            self._ddl_log = ddl_log

            # Recreate tables first, load base table rows, then recreate live views.
            table_ddls: list[str] = []
            view_ddls: list[str] = []
            for sql in ddl_log:
                stmt = parse_sql(sql)
                if isinstance(stmt, CreateTableStmt):
                    table_ddls.append(sql)
                else:
                    view_ddls.append(sql)

            for sql in table_ddls:
                self._db.execute_ddl(sql)

            tables_data: dict[str, list[list[Any]]] = ckpt.get("tables", {})
            if tables_data:
                changes = {
                    tname: zset_from_json(rows) for tname, rows in tables_data.items()
                }
                self._db.apply(changes)

            for sql in view_ddls:
                self._db.execute_ddl(sql)

        # Replay WAL records with seq > checkpoint last_seq.
        records = WriteAheadLog.recover(self._wal_path)
        for rec in records:
            rec_seq = int(rec["seq"])
            if rec_seq <= self._seq:
                continue
            tx_id = str(rec["tx_id"])
            kind = rec["kind"]
            if kind == "ddl":
                sql = str(rec["sql"])
                self._db.execute_ddl(sql)
                self._ddl_log.append(sql)
            elif kind == "apply":
                changes = {
                    tname: zset_from_json(rows)
                    for tname, rows in rec["changes"].items()
                }
                self._db.apply(changes)
            else:
                raise ValueError(f"Unknown WAL record kind: {kind!r}")
            self._seq = rec_seq
            self._record_tx_id(tx_id, rec_seq)
            self._wal_records_since_ckpt += 1

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def db(self) -> Database:
        return self._db

    @property
    def last_delta_ms(self) -> float:
        return self._last_delta_ms

    def close(self) -> None:
        with self._lock:
            self._wal.close()

    def execute_ddl(self, sql: str, tx_id: str) -> TxResult:
        """Durably execute CREATE TABLE or CREATE LIVE VIEW with tx_id idempotency."""
        with self._lock:
            existing = self._applied_tx_ids.get(tx_id)
            if existing is not None:
                return TxResult(
                    seq=existing,
                    tx_id=tx_id,
                    duplicate=True,
                    view_deltas={},
                    delta_ms=0.0,
                )

            # Dry-run validate before writing WAL so invalid DDL never enters the WAL.
            stmt = parse_sql(sql)
            if isinstance(stmt, CreateTableStmt):
                if stmt.name in self._db.table_names or stmt.name in self._db.view_names:
                    raise SQLPlanError(f"Relation {stmt.name!r} already exists")
            elif isinstance(stmt, CreateLiveViewStmt):
                if stmt.name in self._db.view_names or stmt.name in self._db.table_names:
                    raise SQLPlanError(f"Relation {stmt.name!r} already exists")
                # Validate plan against current catalog before touching WAL.
                catalog = {
                    t: self._db.table_schema(t) for t in self._db.table_names
                }
                plan_select(name=stmt.name, sql=sql, stmt=stmt.query, catalog=catalog)
            else:
                raise SQLPlanError(
                    "Only CREATE TABLE and CREATE LIVE VIEW are supported in DDL"
                )

            next_seq = self._seq + 1
            self._wal.append(
                {"seq": next_seq, "tx_id": tx_id, "kind": "ddl", "sql": sql}
            )

            t0 = time.perf_counter()
            created = self._db.execute_ddl(sql)
            delta_ms = (time.perf_counter() - t0) * 1000.0

            self._seq = next_seq
            self._ddl_log.append(sql)
            self._record_tx_id(tx_id, next_seq)
            self._history.append((next_seq, {}))
            self._wal_records_since_ckpt += 1
            self._maybe_checkpoint_locked()

            return TxResult(
                seq=next_seq,
                tx_id=tx_id,
                duplicate=False,
                view_deltas={},
                delta_ms=delta_ms,
                created_name=created,
            )

    def apply(self, changes: Mapping[str, ZSet], tx_id: str) -> TxResult:
        """Durably and atomically apply base-table deltas with tx_id idempotency."""
        with self._lock:
            existing = self._applied_tx_ids.get(tx_id)
            if existing is not None:
                return TxResult(
                    seq=existing,
                    tx_id=tx_id,
                    duplicate=True,
                    view_deltas={},
                    delta_ms=0.0,
                )

            # Phase 1: Validate all deltas before writing WAL.
            for tname, delta in changes.items():
                if tname not in self._db.table_names:
                    raise SQLPlanError(f"Unknown table {tname!r}")
                schema = self._db.table_schema(tname)
                cur_state = self._db.table_state(tname)
                for row, weight in delta.items():
                    schema.validate_row_types(row)
                    if cur_state.weight(row) + weight < 0:
                        raise InvalidDeltaError(
                            f"Cannot delete row {row!r} from {tname!r}: "
                            f"current weight is {cur_state.weight(row)}, delta is {weight}"
                        )

            next_seq = self._seq + 1
            serialized = {tname: zset_to_json(d) for tname, d in changes.items()}
            self._wal.append(
                {
                    "seq": next_seq,
                    "tx_id": tx_id,
                    "kind": "apply",
                    "changes": serialized,
                }
            )

            t0 = time.perf_counter()
            view_deltas = self._db.apply(changes)
            delta_ms = (time.perf_counter() - t0) * 1000.0
            self._last_delta_ms = delta_ms

            self._seq = next_seq
            self._record_tx_id(tx_id, next_seq)
            self._history.append((next_seq, view_deltas))
            self._wal_records_since_ckpt += 1
            self._maybe_checkpoint_locked()

            return TxResult(
                seq=next_seq,
                tx_id=tx_id,
                duplicate=False,
                view_deltas=view_deltas,
                delta_ms=delta_ms,
            )

    def checkpoint(self) -> int:
        """Force an atomic checkpoint and truncate the WAL."""
        with self._lock:
            return self._checkpoint_locked()

    def _maybe_checkpoint_locked(self) -> None:
        if self._wal_records_since_ckpt >= self._checkpoint_interval:
            self._checkpoint_locked()

    def _checkpoint_locked(self) -> int:
        snapshot = {
            "last_seq": self._seq,
            "ddl_log": list(self._ddl_log),
            "tables": {
                tname: zset_to_json(self._db.table_state(tname))
                for tname in self._db.table_names
            },
            "applied_tx_ids": dict(self._applied_tx_ids),
        }
        save_checkpoint(self._data_dir, snapshot)
        self._wal.reset_empty()
        self._wal_records_since_ckpt = 0
        return self._seq

    def get_snapshot_or_deltas(
        self, view_name: str, last_seq: int | None
    ) -> tuple[str, int, Any]:
        """Determine whether a subscriber can resume with deltas or needs a snapshot.

        Returns:
          - ("snapshot", current_seq, snapshot_payload) if fresh snapshot is needed
          - ("deltas", current_seq, list[(seq, ZSet)]) if gapless resume is possible
        """
        with self._lock:
            if view_name not in self._db.view_names:
                raise SQLPlanError(f"Unknown live view {view_name!r}")

            cur = self._seq
            can_resume = False
            if last_seq is not None and 0 <= last_seq <= cur:
                if last_seq == cur:
                    can_resume = True
                elif self._history:
                    oldest_seq = self._history[0][0]
                    # We can cover (last_seq + 1 .. cur) iff oldest_seq <= last_seq + 1.
                    if oldest_seq <= last_seq + 1:
                        can_resume = True

            if can_resume and last_seq is not None:
                missed: list[tuple[int, ZSet]] = []
                for s, vdeltas in self._history:
                    if s > last_seq:
                        delta = vdeltas.get(view_name)
                        if delta:
                            missed.append((s, delta))
                return ("deltas", cur, missed)

            payload = {
                "view": view_name,
                "seq": cur,
                "columns": list(self._db.view_columns(view_name)),
                "rows": zset_to_json(self._db.view_state(view_name)),
                "graph": self._db.view_graph(view_name),
            }
            return ("snapshot", cur, payload)

    def measure_full_recompute_ms(self, view_name: str) -> float:
        """Measure actual full recomputation time (ms) for `view_name` from base tables."""
        with self._lock:
            sql = self._db.view_sql(view_name)
            stmt = parse_sql(sql)
            assert isinstance(stmt, CreateLiveViewStmt)
            catalog = {t: self._db.table_schema(t) for t in self._db.table_names}
            fresh_plan = plan_select(
                name=view_name, sql=sql, stmt=stmt.query, catalog=catalog
            )
            full_inputs = {
                t: self._db.table_state(t) for t in fresh_plan.referenced_tables
            }
            t0 = time.perf_counter()
            fresh_plan.step(full_inputs)
            return (time.perf_counter() - t0) * 1000.0
