"""Async WebSocket JSON server for Ripple with slow-subscriber isolation."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import websockets
from websockets.asyncio.server import Server, ServerConnection, serve

from ripple.sql.errors import SQLError
from ripple.table import InvalidDeltaError
from server.store import DurableStore, zset_from_json, zset_to_json


@dataclass(eq=False)
class _Subscriber:
    ws: ServerConnection
    queue: asyncio.Queue[str | None]
    views: set[str] = field(default_factory=set)
    closed: bool = False


class RippleServer:
    """WebSocket JSON server backed by a single-writer DurableStore.

    Slow subscribers get bounded outbound queues; if a subscriber falls behind,
    its queue overflows and it is evicted immediately without blocking the writer.
    """

    def __init__(
        self,
        data_dir: Path | str,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        checkpoint_interval: int = 100,
        delta_history_limit: int = 256,
        subscriber_queue_size: int = 64,
        auth_token: str | None = None,
    ) -> None:
        self._store = DurableStore(
            data_dir,
            checkpoint_interval=checkpoint_interval,
            delta_history_limit=delta_history_limit,
        )
        self._host = host
        self._port = port
        self._subscriber_queue_size = subscriber_queue_size
        self._auth_token = auth_token or None
        self._subscribers: set[_Subscriber] = set()
        self._server: Server | None = None
        self._bound_port: int = port

    @property
    def store(self) -> DurableStore:
        return self._store

    @property
    def port(self) -> int:
        return self._bound_port

    @property
    def url(self) -> str:
        return f"ws://{self._host}:{self._bound_port}"

    async def start(self) -> None:
        self._server = await serve(self._handle_connection, self._host, self._port)
        sockets = self._server.sockets
        if sockets:
            self._bound_port = int(sockets[0].getsockname()[1])

    async def stop(self) -> None:
        for sub in list(self._subscribers):
            sub.closed = True
            try:
                sub.queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
            await sub.ws.close()
        self._subscribers.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._store.close()

    def _enqueue_or_evict(self, sub: _Subscriber, payload: str) -> None:
        """Non-blocking send to subscriber; evict immediately if queue is full."""
        if sub.closed:
            return
        try:
            sub.queue.put_nowait(payload)
        except asyncio.QueueFull:
            sub.closed = True
            self._subscribers.discard(sub)
            asyncio.create_task(sub.ws.close(code=1013, reason="Slow subscriber evicted"))

    def _broadcast_deltas(self, seq: int, view_deltas: dict[str, Any]) -> None:
        if not view_deltas or not self._subscribers:
            return
        for view_name, delta in view_deltas.items():
            msg = json.dumps(
                {
                    "type": "delta",
                    "view": view_name,
                    "seq": seq,
                    "changes": zset_to_json(delta),
                }
            )
            for sub in list(self._subscribers):
                if view_name in sub.views:
                    self._enqueue_or_evict(sub, msg)

    async def _sender_loop(self, sub: _Subscriber) -> None:
        try:
            while not sub.closed:
                msg = await sub.queue.get()
                if msg is None:
                    break
                await sub.ws.send(msg)
        except websockets.ConnectionClosed:
            pass
        finally:
            sub.closed = True
            self._subscribers.discard(sub)

    def _is_authorized(self, ws: ServerConnection) -> bool:
        if self._auth_token is None:
            return True
        req = ws.request
        if req is None:
            return False
        auth_header = req.headers.get("Authorization", "")
        candidate: str | None = None
        if auth_header.startswith("Bearer "):
            candidate = auth_header[7:].strip()
        else:
            qs = parse_qs(urlsplit(req.path).query)
            tok_list = qs.get("token")
            if tok_list:
                candidate = tok_list[0]
        if not candidate:
            return False
        return hmac.compare_digest(candidate, self._auth_token)

    async def _handle_connection(self, ws: ServerConnection) -> None:
        if not self._is_authorized(ws):
            await ws.close(code=4401, reason="Unauthorized")
            return
        sub = _Subscriber(ws=ws, queue=asyncio.Queue(maxsize=self._subscriber_queue_size))
        self._subscribers.add(sub)
        sender_task = asyncio.create_task(self._sender_loop(sub))
        try:
            async for raw in ws:
                if not isinstance(raw, str):
                    self._enqueue_or_evict(
                        sub,
                        json.dumps({"type": "error", "error": "Binary frames not supported"}),
                    )
                    continue
                await self._dispatch(sub, raw)
        except websockets.ConnectionClosed:
            pass
        finally:
            sub.closed = True
            self._subscribers.discard(sub)
            try:
                sub.queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
            sender_task.cancel()
            try:
                await sender_task
            except asyncio.CancelledError:
                pass

    async def _dispatch(self, sub: _Subscriber, raw: str) -> None:
        tx_id: str | None = None
        try:
            req = json.loads(raw)
            if not isinstance(req, dict):
                raise ValueError("Request must be a JSON object")
            msg_type = req.get("type")
            tx_id = req.get("tx_id")

            if msg_type == "ddl":
                if not isinstance(tx_id, str) or not tx_id:
                    raise ValueError("ddl requires a non-empty string tx_id")
                sql = req.get("sql")
                if not isinstance(sql, str):
                    raise ValueError("ddl requires a string sql field")
                res = self._store.execute_ddl(sql, tx_id=tx_id)
                self._enqueue_or_evict(
                    sub,
                    json.dumps(
                        {
                            "type": "ack",
                            "tx_id": res.tx_id,
                            "seq": res.seq,
                            "duplicate": res.duplicate,
                            "name": res.created_name,
                            "delta_ms": round(res.delta_ms, 4),
                        }
                    ),
                )

            elif msg_type == "apply":
                if not isinstance(tx_id, str) or not tx_id:
                    raise ValueError("apply requires a non-empty string tx_id")
                raw_changes = req.get("changes")
                if not isinstance(raw_changes, dict):
                    raise ValueError("apply requires a changes object")
                changes = {
                    tname: zset_from_json(entries)
                    for tname, entries in raw_changes.items()
                }
                res = self._store.apply(changes, tx_id=tx_id)
                self._enqueue_or_evict(
                    sub,
                    json.dumps(
                        {
                            "type": "ack",
                            "tx_id": res.tx_id,
                            "seq": res.seq,
                            "duplicate": res.duplicate,
                            "delta_ms": round(res.delta_ms, 4),
                        }
                    ),
                )
                if not res.duplicate:
                    self._broadcast_deltas(res.seq, res.view_deltas)

            elif msg_type == "subscribe":
                view_name = req.get("view")
                if not isinstance(view_name, str):
                    raise ValueError("subscribe requires a string view name")
                last_seq = req.get("last_seq")
                if last_seq is not None and (
                    isinstance(last_seq, bool) or not isinstance(last_seq, int)
                ):
                    raise ValueError("last_seq must be an int or null")

                mode, cur_seq, data = self._store.get_snapshot_or_deltas(
                    view_name, last_seq
                )
                sub.views.add(view_name)
                if mode == "snapshot":
                    self._enqueue_or_evict(
                        sub, json.dumps({"type": "snapshot", **data})
                    )
                else:
                    self._enqueue_or_evict(
                        sub,
                        json.dumps(
                            {
                                "type": "resumed",
                                "view": view_name,
                                "from_seq": last_seq,
                                "to_seq": cur_seq,
                            }
                        ),
                    )
                    for s, delta in data:
                        self._enqueue_or_evict(
                            sub,
                            json.dumps(
                                {
                                    "type": "delta",
                                    "view": view_name,
                                    "seq": s,
                                    "changes": zset_to_json(delta),
                                }
                            ),
                        )

            elif msg_type == "checkpoint":
                seq = self._store.checkpoint()
                self._enqueue_or_evict(
                    sub, json.dumps({"type": "ack", "tx_id": tx_id, "seq": seq})
                )

            elif msg_type == "status":
                db = self._store.db
                views_info = {}
                for vname in db.view_names:
                    views_info[vname] = {
                        "columns": list(db.view_columns(vname)),
                        "sql": db.view_sql(vname),
                        "graph": db.view_graph(vname),
                        "row_count": len(db.view_state(vname)),
                        "full_recompute_ms": round(
                            self._store.measure_full_recompute_ms(vname), 4
                        ),
                    }
                self._enqueue_or_evict(
                    sub,
                    json.dumps(
                        {
                            "type": "status",
                            "seq": self._store.seq,
                            "last_delta_ms": round(self._store.last_delta_ms, 4),
                            "tables": {
                                t: {
                                    "columns": [
                                        {"name": c.name, "type": c.col_type}
                                        for c in db.table_schema(t).columns
                                    ],
                                    "row_count": len(db.table_state(t)),
                                }
                                for t in db.table_names
                            },
                            "views": views_info,
                        }
                    ),
                )
            else:
                raise ValueError(f"Unknown message type: {msg_type!r}")

        except (SQLError, InvalidDeltaError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self._enqueue_or_evict(
                sub,
                json.dumps({"type": "error", "tx_id": tx_id, "error": str(exc)}),
            )


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run the durable Ripple WebSocket server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default="./ripple_data")
    parser.add_argument("--checkpoint-interval", type=int, default=100)
    parser.add_argument("--auth-token", default=os.environ.get("RIPPLE_AUTH_TOKEN", ""))
    args = parser.parse_args()

    async def _run() -> None:
        srv = RippleServer(
            Path(args.data_dir),
            host=args.host,
            port=args.port,
            checkpoint_interval=args.checkpoint_interval,
            auth_token=args.auth_token or None,
        )
        await srv.start()
        print(f"Ripple server listening on {srv.url} (data_dir={args.data_dir})", flush=True)
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            pass
        finally:
            await srv.stop()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
