import React, { useEffect, useMemo, useRef, useState } from "react";
import { OperatorGraph } from "./OperatorGraph";
import type { CellValue, SavedDashboard, StatusResponse, ZSetEntry } from "./types";

const API_BASE = import.meta.env.VITE_API_BASE || "";

function wsBaseUrl(): string {
  if (import.meta.env.VITE_WS_URL) return import.meta.env.VITE_WS_URL;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/ws`;
}

function isMoneyColumn(colName: string): boolean {
  return /cents|price|amount|revenue|usd/i.test(colName);
}

function formatCurrency(cents: number): string {
  return (cents / 100).toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
  });
}

function formatCellValue(colName: string, value: CellValue): string {
  if (typeof value === "number" && isMoneyColumn(colName)) {
    return formatCurrency(value);
  }
  return String(value);
}

function formatBarLabel(colName: string, value: CellValue): string {
  if (/acct_id|account_id|^account$/i.test(colName)) {
    return `Account ${value}`;
  }
  if (/cust_id|customer_id|^customer$/i.test(colName)) {
    return `Customer ${value}`;
  }
  if (/order_id/i.test(colName)) {
    return `Order ${value}`;
  }
  return String(value);
}

export function App() {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [selectedView, setSelectedView] = useState<string>("fraud_alerts");
  const [rowsMap, setRowsMap] = useState<Map<string, { row: CellValue[]; weight: number }>>(
    () => new Map()
  );
  const [viewSeq, setViewSeq] = useState<number>(0);
  const [sqlText, setSqlText] = useState<string>(
    "CREATE LIVE VIEW high_value_regions AS\n" +
      "SELECT a.region, COUNT(*) AS cnt, SUM(o.cents) AS total_cents\n" +
      "FROM orders o INNER JOIN accounts a ON o.acct_id = a.id\n" +
      "WHERE o.cents >= 10000\n" +
      "GROUP BY a.region"
  );
  const [sqlMessage, setSqlMessage] = useState<string>("");
  const [showWeights, setShowWeights] = useState<boolean>(false);

  // Auth & Saved Dashboards
  const [token, setToken] = useState<string>(() => localStorage.getItem("ripple_token") || "");
  const [userEmail, setUserEmail] = useState<string>(
    () => localStorage.getItem("ripple_email") || ""
  );
  const [emailInput, setEmailInput] = useState("");
  const [passwordInput, setPasswordInput] = useState("");
  const [authMsg, setAuthMsg] = useState("");
  const [dashboards, setDashboards] = useState<SavedDashboard[]>([]);
  const [dashName, setDashName] = useState("");

  const wsRef = useRef<WebSocket | null>(null);
  const lastSeqRef = useRef<number | null>(null);

  async function refreshStatus() {
    try {
      const res = await fetch(`${API_BASE}/api/status`);
      if (!res.ok) return;
      const data: StatusResponse = await res.json();
      setStatus(data);
      const viewNames = Object.keys(data.views || {});
      if (viewNames.length > 0 && !viewNames.includes(selectedView)) {
        setSelectedView(viewNames[0]);
      }
    } catch {
      // ignore transient poll errors
    }
  }

  useEffect(() => {
    refreshStatus();
    const timer = setInterval(refreshStatus, 2000);
    return () => clearInterval(timer);
  }, []);

  // Subscribe to selected live view over authenticated WebSocket with auto-reconnect (A-02, A-05)
  useEffect(() => {
    if (!token || !status || !status.views[selectedView]) return;
    let cancelled = false;
    let reconnectTimer: number | undefined;
    lastSeqRef.current = null;

    function connect() {
      if (cancelled) return;
      const ws = new WebSocket(`${wsBaseUrl()}?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;

      ws.onopen = () => {
        ws.send(
          JSON.stringify({
            type: "subscribe",
            view: selectedView,
            last_seq: lastSeqRef.current,
          })
        );
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot" && msg.view === selectedView) {
          const next = new Map<string, { row: CellValue[]; weight: number }>();
          for (const [row, weight] of msg.rows as ZSetEntry[]) {
            next.set(JSON.stringify(row), { row, weight });
          }
          setRowsMap(next);
          setViewSeq(msg.seq);
          lastSeqRef.current = msg.seq;
        } else if (msg.type === "delta" && msg.view === selectedView) {
          setRowsMap((prev) => {
            const next = new Map(prev);
            for (const [row, deltaW] of msg.changes as ZSetEntry[]) {
              const key = JSON.stringify(row);
              const cur = next.get(key)?.weight || 0;
              const updated = cur + deltaW;
              if (updated === 0) next.delete(key);
              else next.set(key, { row, weight: updated });
            }
            return next;
          });
          setViewSeq(msg.seq);
          lastSeqRef.current = msg.seq;
        }
      };
      ws.onclose = () => {
        if (!cancelled) {
          reconnectTimer = window.setTimeout(connect, 1000);
        }
      };
    }

    connect();
    return () => {
      cancelled = true;
      if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
      wsRef.current?.close();
    };
  }, [token, selectedView, Boolean(status?.views[selectedView])]);

  // Load saved dashboards when logged in
  useEffect(() => {
    if (!token) {
      setDashboards([]);
      return;
    }
    fetch(`${API_BASE}/api/dashboards`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((r) => (r.ok ? r.json() : { dashboards: [] }))
      .then((d) => setDashboards(d.dashboards || []))
      .catch(() => {});
  }, [token]);

  async function handleAuth(mode: "login" | "register") {
    setAuthMsg("");
    const res = await fetch(`${API_BASE}/api/auth/${mode}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: emailInput, password: passwordInput }),
    });
    const body = await res.json();
    if (!res.ok) {
      setAuthMsg(body.error || "Auth failed");
      return;
    }
    localStorage.setItem("ripple_token", body.token);
    localStorage.setItem("ripple_email", body.user.email);
    setToken(body.token);
    setUserEmail(body.user.email);
    setPasswordInput("");
  }

  function handleLogout() {
    localStorage.removeItem("ripple_token");
    localStorage.removeItem("ripple_email");
    setToken("");
    setUserEmail("");
  }

  async function handleSaveDashboard() {
    if (!token || !dashName.trim()) return;
    const res = await fetch(`${API_BASE}/api/dashboards`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        name: dashName.trim(),
        views: Object.keys(status?.views || {}),
        sqlSnippets: [sqlText],
      }),
    });
    if (res.ok) {
      const { dashboard } = await res.json();
      setDashboards((prev) => [dashboard, ...prev]);
      setDashName("");
    }
  }

  async function handleRunSql() {
    if (!token) {
      setSqlMessage("Error: Please register or log in first.");
      return;
    }
    setSqlMessage("Running...");
    const res = await fetch(`${API_BASE}/api/sql`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ sql: sqlText }),
    });
    const body = await res.json();
    if (!res.ok) {
      setSqlMessage(`Error: ${body.error}`);
    } else {
      setSqlMessage(`OK (seq ${body.seq}, created ${body.name || "relation"})`);
      await refreshStatus();
      if (body.name) setSelectedView(body.name);
    }
  }

  async function toggleDemo(start: boolean) {
    if (!token) {
      setAuthMsg("Please log in to control the demo.");
      return;
    }
    await fetch(`${API_BASE}/api/demo/${start ? "start" : "stop"}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
    await refreshStatus();
  }

  const activeView = status?.views[selectedView] || null;
  const rows = useMemo(() => [...rowsMap.values()], [rowsMap]);

  // Pick last numeric column for the live bar chart
  const chartColIdx = useMemo(() => {
    if (!activeView || rows.length === 0) return -1;
    const sample = rows[0].row;
    for (let i = sample.length - 1; i >= 0; i--) {
      if (typeof sample[i] === "number") return i;
    }
    return -1;
  }, [activeView, rows]);

  const maxChartVal = useMemo(() => {
    if (chartColIdx < 0) return 1;
    return Math.max(1, ...rows.map((r) => Math.abs(Number(r.row[chartColIdx]))));
  }, [rows, chartColIdx]);

  const deltaMs = status?.last_delta_ms ?? 0;
  const fullMs = activeView?.full_recompute_ms ?? 0;
  const speedup = deltaMs > 0 && fullMs > 0 ? fullMs / deltaMs : 0;

  return (
    <div className="layout">
      <header className="topbar">
        <div>
          <h1>Ripple</h1>
          <span className="subtitle">DBSP Z-Set Incremental Live Views</span>
        </div>
        <div className="controls">
          <span
            className={`status-pill ${status?.demoRunning ? "running" : "stopped"}`}
            data-testid="demo-status"
          >
            {status?.demoRunning ? "● Demo running" : "○ Demo stopped"}
          </span>
          <button className="btn primary" onClick={() => toggleDemo(true)}>
            Start Fraud Demo
          </button>
          <button className="btn" onClick={() => toggleDemo(false)}>
            Stop Demo
          </button>
          <span className="badge">seq: {status?.seq ?? 0}</span>
        </div>
      </header>

      <section className="card auth-bar">
        {token ? (
          <>
            <span>Signed in as <strong>{userEmail}</strong></span>
            <input
              placeholder="Dashboard name"
              value={dashName}
              onChange={(e) => setDashName(e.target.value)}
            />
            <button className="btn" onClick={handleSaveDashboard}>Save Dashboard</button>
            <button className="btn" onClick={handleLogout}>Logout</button>
            {dashboards.length > 0 && (
              <span className="muted">Saved: {dashboards.map((d) => d.name).join(", ")}</span>
            )}
          </>
        ) : (
          <>
            <input
              placeholder="email"
              value={emailInput}
              onChange={(e) => setEmailInput(e.target.value)}
            />
            <input
              type="password"
              placeholder="password"
              value={passwordInput}
              onChange={(e) => setPasswordInput(e.target.value)}
            />
            <button className="btn" onClick={() => handleAuth("login")}>Login</button>
            <button className="btn" onClick={() => handleAuth("register")}>Register</button>
            {authMsg && <span className="err">{authMsg}</span>}
          </>
        )}
      </section>

      <div className="grid">
        <section className="card">
          <h2>SQL Editor (CREATE TABLE / CREATE LIVE VIEW)</h2>
          <textarea rows={6} value={sqlText} onChange={(e) => setSqlText(e.target.value)} />
          <div className="row">
            <button className="btn primary" onClick={handleRunSql}>Execute DDL</button>
            {sqlMessage && <span className="muted">{sqlMessage}</span>}
          </div>
        </section>

        <section className="card">
          <h2>Measured Latency: Incremental vs Full Recompute</h2>
          <div className="metrics">
            <div className="metric">
              <div className="metric-label">Last Incremental Delta</div>
              <div className="metric-val accent">{deltaMs.toFixed(3)} ms</div>
            </div>
            <div className="metric">
              <div className="metric-label">Measured Full Recompute</div>
              <div className="metric-val">{fullMs.toFixed(3)} ms</div>
            </div>
            <div className="metric">
              <div className="metric-label">Observed Ratio</div>
              <div className="metric-val">{speedup > 0 ? `${speedup.toFixed(1)}x` : "—"}</div>
            </div>
          </div>
          <p className="muted">
            Both timings are measured directly on the Ripple server for the selected view.
          </p>
        </section>

        <section className="card wide">
          <div className="row between">
            <h2>Live View Stream (seq {viewSeq})</h2>
            <div className="tabs">
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={showWeights}
                  onChange={(e) => setShowWeights(e.target.checked)}
                />
                Show weights
              </label>
              {Object.keys(status?.views || {}).map((v) => (
                <button
                  key={v}
                  className={v === selectedView ? "btn primary" : "btn"}
                  onClick={() => setSelectedView(v)}
                >
                  {v}
                </button>
              ))}
            </div>
          </div>

          {activeView ? (
            <div className="split">
              <div>
                <table>
                  <thead>
                    <tr>
                      {activeView.columns.map((c) => (
                        <th key={c}>{c}</th>
                      ))}
                      {showWeights && <th>weight</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map(({ row, weight }, i) => (
                      <tr key={i}>
                        {row.map((cell, j) => (
                          <td key={j}>{formatCellValue(activeView.columns[j] || "", cell)}</td>
                        ))}
                        {showWeights && <td>{weight}</td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="chart">
                <h3>Live Chart ({chartColIdx >= 0 ? activeView.columns[chartColIdx] : "—"})</h3>
                {chartColIdx >= 0 &&
                  rows.slice(0, 10).map(({ row }, i) => {
                    const val = Number(row[chartColIdx]);
                    const pct = Math.min(100, (Math.abs(val) / maxChartVal) * 100);
                    const metricCol = activeView.columns[chartColIdx] || "";
                    const labelCol = activeView.columns[0] || "";
                    const displayVal = isMoneyColumn(metricCol)
                      ? formatCurrency(val)
                      : val.toLocaleString();
                    return (
                      <div key={i} className="bar-row">
                        <span className="bar-label">{formatBarLabel(labelCol, row[0])}</span>
                        <div className="bar-track">
                          <div className="bar-fill" style={{ width: `${pct}%` }} />
                        </div>
                        <span className="bar-num">{displayVal}</span>
                      </div>
                    );
                  })}
              </div>
            </div>
          ) : (
            <p className="muted">Click "Start Fraud Demo" or create a live view above.</p>
          )}
        </section>

        <section className="card wide">
          <h2>Operator Graph</h2>
          <OperatorGraph graph={activeView?.graph || null} />
        </section>
      </div>
    </div>
  );
}
