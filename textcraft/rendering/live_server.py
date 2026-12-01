"""Live game viewer via HTTP + Server-Sent Events.

Streams tick snapshots to a browser in real-time.  Zero external dependencies
— uses only stdlib ``http.server`` and ``queue``.

Usage::

    server = LiveServer(port=8765)
    server.set_map(map_info)
    server.start()          # returns URL, opens browser

    for tick in game_loop:
        server.push_tick(capture_tick(state))

    server.signal_game_over()
"""

from __future__ import annotations

import http.server
import json
import queue
import threading
import webbrowser
from typing import Any, Dict, List, Optional


class LiveServer:
    """HTTP server that streams game ticks to a browser via SSE."""

    def __init__(self, port: int = 8765):
        self.port = port
        self.map_info: Optional[Dict[str, Any]] = None
        self.config: Optional[Dict[str, Any]] = None
        self.ticks: List[Dict[str, Any]] = []
        self._clients: List[queue.Queue] = []
        self._lock = threading.Lock()
        self._server: Optional[http.server.HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._done = False

    def set_map(self, map_info: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> None:
        """Set static map data (call before start)."""
        self.map_info = map_info
        self.config = config

    def push_tick(self, tick_data: Dict[str, Any]) -> None:
        """Push a tick snapshot to all connected browsers."""
        with self._lock:
            self.ticks.append(tick_data)
            for q in list(self._clients):
                try:
                    q.put_nowait(("tick", tick_data))
                except queue.Full:
                    pass

    def signal_game_over(self) -> None:
        """Signal all connected browsers that the game ended."""
        with self._lock:
            self._done = True
            for q in list(self._clients):
                try:
                    q.put_nowait(("done", None))
                except queue.Full:
                    pass

    def start(self, open_browser: bool = True) -> str:
        """Start the HTTP server in a background thread.  Returns the URL."""
        server_ref = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/":
                    self._serve_html()
                elif self.path == "/events":
                    self._serve_sse()
                else:
                    self.send_error(404)

            def _serve_html(self):
                html = _generate_live_html(server_ref.map_info or {}, server_ref.config)
                body = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _serve_sse(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                client_q: queue.Queue = queue.Queue(maxsize=1000)
                with server_ref._lock:
                    for t in server_ref.ticks:
                        client_q.put(("tick", t))
                    if server_ref._done:
                        client_q.put(("done", None))
                    server_ref._clients.append(client_q)

                try:
                    while True:
                        try:
                            event_type, data = client_q.get(timeout=15)
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            continue

                        if event_type == "done":
                            self.wfile.write(b"event: done\ndata: {}\n\n")
                            self.wfile.flush()
                            break

                        payload = json.dumps(data, separators=(",", ":"))
                        self.wfile.write(
                            f"event: tick\ndata: {payload}\n\n".encode()
                        )
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with server_ref._lock:
                        if client_q in server_ref._clients:
                            server_ref._clients.remove(client_q)

            def log_message(self, format, *args):
                pass  # Suppress request logging

        self._server = http.server.ThreadingHTTPServer(("", self.port), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True
        )
        self._thread.start()

        url = f"http://localhost:{self.port}"
        if open_browser:
            webbrowser.open(url)
        return url

    def stop(self) -> None:
        """Stop the HTTP server."""
        if not self._done:
            self.signal_game_over()
        if self._server:
            self._server.shutdown()


# ---------------------------------------------------------------------------
# HTML template
# ---------------------------------------------------------------------------

def _generate_live_html(map_info: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> str:
    """Generate the live viewer HTML with embedded map data."""
    map_json = json.dumps(map_info, separators=(",", ":"))
    config_json = json.dumps(config or {}, separators=(",", ":"))
    map_name = map_info.get("name", "TextCraft")
    return _LIVE_HTML.replace("{{MAP_JSON}}", map_json).replace(
        "{{CONFIG_JSON}}", config_json
    ).replace(
        "{{MAP_NAME}}", map_name
    ).replace("{{MAP_NAME_UPPER}}", map_name.upper())


_LIVE_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TextCraft LIVE — {{MAP_NAME}}</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
    background: #0d1117;
    color: #c9d1d9;
    font-family: 'SF Mono', 'Fira Code', 'Cascadia Code', 'Consolas', monospace;
    display: flex;
    flex-direction: column;
    align-items: center;
    min-height: 100vh;
    padding: 20px;
}
h1 {
    font-size: 18px;
    font-weight: 600;
    color: #58a6ff;
    margin-bottom: 16px;
    letter-spacing: 1px;
}
.live-badge {
    display: inline-block;
    background: #da3633;
    color: white;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 10px;
    margin-left: 10px;
    animation: pulse 1.5s ease-in-out infinite;
    vertical-align: middle;
}
@keyframes pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.5; }
}
.live-badge.done {
    background: #30363d;
    animation: none;
}
.main {
    display: flex;
    gap: 20px;
    align-items: flex-start;
}
.sidebar {
    width: 260px;
    display: flex;
    flex-direction: column;
    gap: 12px;
}
.panel {
    background: #161b22;
    border: 1px solid #30363d;
    border-radius: 8px;
    padding: 12px;
}
.panel h3 {
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 1px;
    margin-bottom: 8px;
    padding-bottom: 6px;
    border-bottom: 1px solid #30363d;
}
.p1-color { color: #58a6ff; }
.p2-color { color: #f97583; }
.panel .stat {
    display: flex;
    justify-content: space-between;
    font-size: 13px;
    margin-bottom: 4px;
}
.stat .label { color: #8b949e; }
.stat .value { font-weight: 600; }
.unit-list {
    font-size: 12px;
    color: #8b949e;
    margin-top: 4px;
}
.unit-list span { margin-right: 8px; }
.production-queue { font-size: 11px; color: #8b949e; margin-top: 6px; }
.production-queue .pq-item { display: flex; justify-content: space-between; margin-bottom: 2px; }
.production-queue .pq-type { color: #58a6ff; }
.production-queue .pq-time { color: #d29922; }
canvas {
    border: 1px solid #30363d;
    border-radius: 4px;
    cursor: crosshair;
}
.controls {
    margin-top: 16px;
    display: flex;
    align-items: center;
    gap: 12px;
    background: #161b22;
    border: 1px solid #30363d;
    border-radius: 8px;
    padding: 10px 16px;
    flex-wrap: wrap;
    justify-content: center;
}
.controls button {
    background: #21262d;
    border: 1px solid #30363d;
    color: #c9d1d9;
    padding: 6px 12px;
    border-radius: 4px;
    cursor: pointer;
    font-family: inherit;
    font-size: 13px;
}
.controls button:hover { background: #30363d; }
.controls button.active { background: #1f6feb; border-color: #58a6ff; }
.controls .sep { width: 1px; height: 24px; background: #30363d; }
.tick-slider {
    -webkit-appearance: none;
    appearance: none;
    width: 300px;
    height: 6px;
    background: #21262d;
    border-radius: 3px;
    outline: none;
}
.tick-slider::-webkit-slider-thumb {
    -webkit-appearance: none;
    width: 16px;
    height: 16px;
    background: #58a6ff;
    border-radius: 50%;
    cursor: pointer;
}
.tick-label {
    font-size: 14px;
    font-weight: 600;
    min-width: 90px;
    text-align: center;
}
.speed-label {
    font-size: 12px;
    color: #8b949e;
    min-width: 40px;
    text-align: center;
}
.legend {
    margin-top: 12px;
    display: flex;
    gap: 16px;
    font-size: 11px;
    color: #8b949e;
    flex-wrap: wrap;
    justify-content: center;
}
.legend-item {
    display: flex;
    align-items: center;
    gap: 4px;
}
.legend-swatch {
    width: 12px;
    height: 12px;
    border-radius: 2px;
    display: inline-block;
}
.tooltip {
    position: fixed;
    background: #1c2128;
    border: 1px solid #444c56;
    border-radius: 6px;
    padding: 8px 10px;
    font-size: 12px;
    pointer-events: none;
    display: none;
    z-index: 100;
    max-width: 280px;
    box-shadow: 0 4px 12px rgba(0,0,0,0.4);
}
.game-over-banner {
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    background: rgba(13, 17, 23, 0.92);
    border: 2px solid #58a6ff;
    border-radius: 12px;
    padding: 24px 40px;
    text-align: center;
    display: none;
    z-index: 50;
}
.game-over-banner h2 {
    font-size: 22px;
    margin-bottom: 8px;
}
.canvas-wrap {
    position: relative;
}
.waiting-overlay {
    position: absolute;
    top: 0; left: 0; right: 0; bottom: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(13, 17, 23, 0.7);
    z-index: 40;
    font-size: 16px;
    color: #8b949e;
    letter-spacing: 1px;
}
.resource-bar {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 6px;
}
.resource-bar .bar-bg {
    flex: 1;
    height: 6px;
    background: #21262d;
    border-radius: 3px;
    overflow: hidden;
}
.resource-bar .bar-fill {
    height: 100%;
    border-radius: 3px;
    transition: width 0.15s;
}
/* Clickable structure items in sidebar */
.struct-list { font-size: 11px; margin-top: 6px; }
.struct-item {
    padding: 4px 6px;
    border-radius: 4px;
    cursor: pointer;
    margin-bottom: 2px;
    color: #8b949e;
    transition: background 0.12s;
}
.struct-item:hover { background: #21262d; }
.struct-detail {
    display: none;
    padding: 4px 8px 6px;
    margin: 2px 0 4px;
    font-size: 11px;
    color: #8b949e;
    background: #0d1117;
    border-radius: 4px;
    border-left: 2px solid #30363d;
}
.struct-detail.open { display: block; }
.struct-detail div { margin-bottom: 2px; }
.struct-detail .sd-label { color: #6e7681; }
.struct-detail .sd-value { color: #c9d1d9; }
/* Bottom panel */
.bottom-panel {
    margin-top: 12px;
    background: #161b22;
    border: 1px solid #30363d;
    border-radius: 8px;
    width: 100%;
    max-width: 1100px;
}
.bottom-tabs {
    display: flex;
    border-bottom: 1px solid #30363d;
}
.bottom-tabs button {
    background: none;
    border: none;
    color: #8b949e;
    padding: 8px 16px;
    cursor: pointer;
    font-family: inherit;
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 1px;
    border-bottom: 2px solid transparent;
}
.bottom-tabs button:hover { color: #c9d1d9; }
.bottom-tabs button.active { color: #58a6ff; border-bottom-color: #58a6ff; }
.bottom-content {
    max-height: 200px;
    overflow-y: auto;
    padding: 10px 14px;
    font-size: 12px;
}
.orders-columns {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
}
.orders-col h4 { font-size: 11px; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 6px; }
.order-line { margin-bottom: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.order-move { color: #8b949e; }
.order-attack { color: #f97583; }
.order-build { color: #d29922; }
.order-produce { color: #58a6ff; }
.order-harvest { color: #3fb950; }
.order-research { color: #bc8cff; }
.order-other { color: #8b949e; }
.order-line.order-failed span { color: #a40e26 !important; }
.events-list { color: #8b949e; }
.events-list .evt { margin-bottom: 3px; }
.events-list .evt-order-failed { color: #a40e26; }
.no-data { color: #484f58; font-style: italic; }
</style>
</head>
<body>

<h1>TEXTCRAFT LIVE — {{MAP_NAME_UPPER}} <span class="live-badge" id="live-badge">LIVE</span></h1>

<div class="main">
    <div class="sidebar">
        <div class="panel">
            <h3 class="p1-color">Player 1</h3>
            <div class="stat"><span class="label">Resources</span><span class="value p1-color" id="p1-res">&#x2014;</span></div>
            <div class="stat"><span class="label">Income</span><span class="value" id="p1-income" style="color:#d29922;">&#x2014;</span></div>
            <div class="stat"><span class="label">Units</span><span class="value" id="p1-units">&#x2014;</span></div>
            <div class="stat"><span class="label">Structures</span><span class="value" id="p1-structs">&#x2014;</span></div>
            <div class="unit-list" id="p1-detail"></div>
            <div class="struct-list" id="p1-structures"></div>
            <div id="p1-extractors" style="font-size: 11px; margin-top: 6px;"></div>
            <div class="production-queue" id="p1-production"></div>
        </div>
        <div class="panel">
            <h3 style="color:#d29922;">Resource Nodes</h3>
            <div id="resource-nodes" style="font-size: 12px;"></div>
        </div>
    </div>

    <div class="canvas-wrap">
        <canvas id="map"></canvas>
        <div class="waiting-overlay" id="waiting">Waiting for game...</div>
        <div class="game-over-banner" id="game-over">
            <h2 id="go-text"></h2>
            <p id="go-detail" style="color: #8b949e;"></p>
        </div>
    </div>

    <div class="sidebar">
        <div class="panel">
            <h3 class="p2-color">Player 2</h3>
            <div class="stat"><span class="label">Resources</span><span class="value p2-color" id="p2-res">&#x2014;</span></div>
            <div class="stat"><span class="label">Income</span><span class="value" id="p2-income" style="color:#d29922;">&#x2014;</span></div>
            <div class="stat"><span class="label">Units</span><span class="value" id="p2-units">&#x2014;</span></div>
            <div class="stat"><span class="label">Structures</span><span class="value" id="p2-structs">&#x2014;</span></div>
            <div class="unit-list" id="p2-detail"></div>
            <div class="struct-list" id="p2-structures"></div>
            <div id="p2-extractors" style="font-size: 11px; margin-top: 6px;"></div>
            <div class="production-queue" id="p2-production"></div>
        </div>
        <div class="panel">
            <h3>Upgrades</h3>
            <div style="font-size: 12px;">
                <div class="stat"><span class="label p1-color">P1</span><span class="value" id="p1-upgrades" style="font-size:11px;">&#x2014;</span></div>
                <div class="stat"><span class="label p2-color">P2</span><span class="value" id="p2-upgrades" style="font-size:11px;">&#x2014;</span></div>
            </div>
        </div>
    </div>
</div>

<div class="controls">
    <button id="btn-start" title="Go to start">&#x23EE;</button>
    <button id="btn-prev" title="Previous tick">&#x25C0;</button>
    <button id="btn-play" title="Play/Pause" class="active">&#x25B6;</button>
    <button id="btn-next" title="Next tick">&#x25B6;&#x25B6;</button>
    <button id="btn-end" title="Go to latest">&#x23ED;</button>
    <input type="range" class="tick-slider" id="slider" min="0" max="0" value="0">
    <span class="tick-label" id="tick-label">Tick &#x2014;</span>
    <button id="btn-follow" title="Auto-follow latest tick" class="active">FOLLOW</button>
    <div class="sep"></div>
    <button id="btn-view-full" class="active" title="Full view (0/g)">Full</button>
    <button id="btn-view-p1" title="P1 perspective (1)">P1</button>
    <button id="btn-view-p2" title="P2 perspective (2)">P2</button>
</div>

<div class="bottom-panel">
    <div class="bottom-tabs">
        <button id="tab-orders" class="active">Orders</button>
        <button id="tab-events">Events</button>
    </div>
    <div class="bottom-content" id="bottom-content"></div>
</div>

<div class="legend">
    <div class="legend-item"><span class="legend-swatch" style="background:#1e2128;"></span> Open</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#2d3340;"></span> High Ground</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#4a3d28;"></span> Ramp</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#0f1318;border:1px solid #30363d;"></span> Wall</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#7c6a2a;"></span> Resource</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#58a6ff;border-radius:50%;"></span> P1 Unit</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#f97583;border-radius:50%;"></span> P2 Unit</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#2a5494;"></span> P1 Structure</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#943030;"></span> P2 Structure</div>
    <div class="legend-item"><span class="legend-swatch" style="background:#2a5494;border:2px solid #d29922;"></span> Extractor</div>
</div>

<div class="tooltip" id="tooltip"></div>

<script>
const MAP = {{MAP_JSON}};
const CONFIG = {{CONFIG_JSON}};

const CELL = 20;
const W = MAP.width, H = MAP.height;
const canvas = document.getElementById('map');
const ctx = canvas.getContext('2d');
canvas.width = W * CELL;
canvas.height = H * CELL;

const TERRAIN_COLORS = {
    open: '#1e2128',
    high_ground: '#2d3340',
    ramp: '#4a3d28',
    impassable: '#0f1318',
    resource: '#7c6a2a',
};

const P1_COLOR = '#58a6ff';
const P2_COLOR = '#f97583';
const P1_STRUCT = '#2a5494';
const P2_STRUCT = '#943030';
const P1_STRUCT_BUILDING = '#1e3a5f';
const P2_STRUCT_BUILDING = '#5f1e1e';
const ORDER_ERROR_COLOR = '#a40e26';
const EXTRACTOR_BORDER = '#d29922';
const EXTRACTOR_DEPLETED = '#5c4a1a';
const NODE_FULL = '#d29922';
const NODE_EMPTY = '#3d2e0e';

const UNIT_LETTERS = {
    worker: 'W', scout: 'S', soldier: 'D',
    marauder: 'A', striker: 'K', enforcer: 'E', tank: 'T',
};
const STRUCT_LETTERS = {
    command_center: 'C', extractor: 'E', barracks: 'B',
    tech_lab: 'T', machine_shop: 'K', weapons_lab: 'L',
};

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
const ticks = [];
let currentTick = -1;
let following = true;
let playing = false;
let playInterval = null;
const speeds = [0.25, 0.5, 1, 2, 4, 8];
let speedIdx = 2;
let gameOver = false;
let activeTab = 'orders';

// Fog of war
let fogView = 0;
let explored = [new Set(), new Set()];
let exploredCache = [{}, {}];
const CACHE_INTERVAL = 10;

const slider = document.getElementById('slider');

// ---------------------------------------------------------------------------
// Fog of War
// ---------------------------------------------------------------------------
function isHighGround(x, y) {
    const t = MAP.terrain[y] && MAP.terrain[y][x];
    return t === 'high_ground' || t === 'resource_high';
}
function isRamp(x, y) { return MAP.terrain[y] && MAP.terrain[y][x] === 'ramp'; }
function isLowGround(x, y) {
    const t = MAP.terrain[y] && MAP.terrain[y][x];
    return t && !isHighGround(x, y) && t !== 'ramp' && t !== 'impassable';
}
function adjacentToRamp(x, y) {
    for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
        if (dx === 0 && dy === 0) continue;
        const nx = x + dx, ny = y + dy;
        if (nx >= 0 && nx < W && ny >= 0 && ny < H && isRamp(nx, ny)) return true;
    }
    return false;
}
function computeVisible(tickData, playerIdx) {
    const visible = new Set();
    if (!CONFIG.unit_vision) return visible;
    const p = tickData.players[playerIdx];
    const hasOptics = p.upgrades && p.upgrades.indexOf('optics') >= 0;
    const opticsBonus = hasOptics ? (CONFIG.optics_bonus || 2) : 0;
    // Older replays applied Optics to structures as well as units.
    const structureOpticsBonus = CONFIG.optics_affects_structures === false ? 0 : opticsBonus;
    function addFrom(ox, oy, radius) {
        const onLow = isLowGround(ox, oy);
        const adjRamp = adjacentToRamp(ox, oy);
        for (let dy = -radius; dy <= radius; dy++) for (let dx = -radius; dx <= radius; dx++) {
            const tx = ox + dx, ty = oy + dy;
            if (tx < 0 || tx >= W || ty < 0 || ty >= H) continue;
            if (Math.max(Math.abs(dx), Math.abs(dy)) > radius) continue;
            if (onLow && !adjRamp && isHighGround(tx, ty)) continue;
            visible.add(tx + ',' + ty);
        }
    }
    for (const u of p.units) {
        let r = (CONFIG.unit_vision[u.type] || 3) + opticsBonus;
        addFrom(u.pos[0], u.pos[1], r);
    }
    for (const s of p.structures) {
        let r = (CONFIG.structure_vision[s.type] || 2) + structureOpticsBonus;
        addFrom(s.pos[0], s.pos[1], r);
    }
    return visible;
}
function rebuildExplored(targetTick, playerIdx) {
    let startTick = 0; let startSet = new Set();
    for (let t = targetTick; t >= 0; t--) {
        if (t % CACHE_INTERVAL === 0 && exploredCache[playerIdx][t]) {
            startTick = t; startSet = new Set(exploredCache[playerIdx][t]); break;
        }
    }
    for (let t = startTick; t <= targetTick; t++) {
        if (t >= ticks.length) break;
        const vis = computeVisible(ticks[t], playerIdx);
        for (const cell of vis) startSet.add(cell);
        if (t % CACHE_INTERVAL === 0) exploredCache[playerIdx][t] = new Set(startSet);
    }
    explored[playerIdx] = startSet;
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------
function drawTerrain(tickData) {
    const nodeReserves = {};
    if (tickData && tickData.resource_nodes) {
        for (const rn of tickData.resource_nodes) nodeReserves[rn.pos[0] + ',' + rn.pos[1]] = rn;
    }
    for (let y = 0; y < H; y++) {
        for (let x = 0; x < W; x++) {
            const t = MAP.terrain[y][x];
            let color = TERRAIN_COLORS[t] || '#1e2128';
            if (t === 'resource') {
                const key = x + ',' + y;
                const rn = nodeReserves[key];
                if (rn) {
                    const ratio = rn.reserve / rn.max_reserve;
                    if (ratio <= 0) color = '#2a1f0a';
                    else if (ratio < 0.5) color = '#5c4a1a';
                }
            }
            ctx.fillStyle = color;
            ctx.fillRect(x * CELL, y * CELL, CELL, CELL);
            ctx.strokeStyle = 'rgba(48,54,61,0.4)';
            ctx.lineWidth = 0.5;
            ctx.strokeRect(x * CELL, y * CELL, CELL, CELL);
            if (t === 'resource') {
                const key = x + ',' + y;
                const rn = nodeReserves[key];
                if (rn) {
                    const ratio = Math.max(0, rn.reserve / rn.max_reserve);
                    const barW = CELL - 4; const px = x * CELL; const py = y * CELL;
                    ctx.fillStyle = '#1a1400';
                    ctx.fillRect(px + 2, py + CELL - 5, barW, 4);
                    ctx.fillStyle = ratio > 0.5 ? NODE_FULL : ratio > 0 ? EXTRACTOR_DEPLETED : '#3d2e0e';
                    ctx.fillRect(px + 2, py + CELL - 5, barW * ratio, 4);
                }
            }
        }
    }
}

function drawStructure(s, playerIdx) {
    const [x, y] = s.pos;
    const px = x * CELL, py = y * CELL;
    const isBuilding = s.build_progress !== null;
    const isExtractor = s.type === 'extractor';
    const isDepleted = isExtractor && s.node_reserve !== undefined && s.node_reserve <= 0;
    ctx.fillStyle = playerIdx === 0 ? (isBuilding ? P1_STRUCT_BUILDING : P1_STRUCT) : (isBuilding ? P2_STRUCT_BUILDING : P2_STRUCT);
    ctx.fillRect(px + 1, py + 1, CELL - 2, CELL - 2);
    if (isExtractor && !isBuilding) { ctx.strokeStyle = isDepleted ? EXTRACTOR_DEPLETED : EXTRACTOR_BORDER; ctx.lineWidth = 2; }
    else { ctx.strokeStyle = playerIdx === 0 ? P1_COLOR : P2_COLOR; ctx.lineWidth = isBuilding ? 1 : 1.5; }
    if (isBuilding) ctx.setLineDash([2, 2]);
    ctx.strokeRect(px + 1, py + 1, CELL - 2, CELL - 2);
    ctx.setLineDash([]);
    ctx.fillStyle = (isExtractor && !isBuilding) ? (isDepleted ? '#5c4a1a' : '#ffd700') : '#e6edf3';
    ctx.font = 'bold 10px monospace'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(STRUCT_LETTERS[s.type] || '?', px + CELL / 2, py + CELL / 2);
    if (s.hp < s.max_hp) {
        const ratio = Math.max(0, s.hp / s.max_hp); const barW = CELL - 4;
        ctx.fillStyle = '#21262d'; ctx.fillRect(px + 2, py + CELL - 4, barW, 3);
        ctx.fillStyle = ratio > 0.5 ? '#3fb950' : ratio > 0.25 ? '#d29922' : '#f85149';
        ctx.fillRect(px + 2, py + CELL - 4, barW * ratio, 3);
    }
    if (isExtractor && !isBuilding && s.node_reserve !== undefined && s.node_max_reserve > 0) {
        const ratio = Math.max(0, s.node_reserve / s.node_max_reserve); const barW = CELL - 4;
        const barY = (s.hp < s.max_hp) ? py + CELL - 9 : py + CELL - 5;
        ctx.fillStyle = '#1a1400'; ctx.fillRect(px + 2, barY, barW, 3);
        ctx.fillStyle = ratio > 0.5 ? NODE_FULL : ratio > 0 ? EXTRACTOR_DEPLETED : '#3d2e0e';
        ctx.fillRect(px + 2, barY, barW * ratio, 3);
    }
}

function drawUnit(u, playerIdx) {
    const [x, y] = u.pos;
    const cx = x * CELL + CELL / 2; const cy = y * CELL + CELL / 2;
    const r = CELL / 2 - 2;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fillStyle = playerIdx === 0 ? P1_COLOR : P2_COLOR; ctx.fill();
    ctx.fillStyle = '#0d1117'; ctx.font = 'bold 9px monospace';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(UNIT_LETTERS[u.type] || '?', cx, cy);
    if (u.hp < u.max_hp) {
        const ratio = Math.max(0, u.hp / u.max_hp); const barW = CELL - 4;
        const px = x * CELL; const py = y * CELL;
        ctx.fillStyle = '#21262d'; ctx.fillRect(px + 2, py, barW, 3);
        ctx.fillStyle = ratio > 0.5 ? '#3fb950' : ratio > 0.25 ? '#d29922' : '#f85149';
        ctx.fillRect(px + 2, py, barW * ratio, 3);
    }
}

function drawOrbitalStrike(s) {
    const [x, y] = s.pos;
    const R = CONFIG.orbital_strike_radius ?? 1;
    const phase = (Date.now() / 200) % (Math.PI * 2);
    const patchAlpha = 0.18 + 0.10 * Math.sin(phase);
    for (let dy = -R; dy <= R; dy++) {
        for (let dx = -R; dx <= R; dx++) {
            ctx.fillStyle = `rgba(255, 64, 64, ${patchAlpha})`;
            ctx.fillRect((x + dx) * CELL, (y + dy) * CELL, CELL, CELL);
        }
    }
    ctx.strokeStyle = '#ff2020';
    ctx.lineWidth = 2;
    ctx.strokeRect(
        (x - R) * CELL + 0.5,
        (y - R) * CELL + 0.5,
        (2 * R + 1) * CELL - 1,
        (2 * R + 1) * CELL - 1
    );
    const cx = x * CELL + CELL / 2;
    const cy = y * CELL + CELL / 2;
    ctx.fillStyle = '#ff2020';
    ctx.font = 'bold 12px monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(String(s.ticks_remaining), cx, cy);
}

function drawFogOverlay(visible, exploredSet) {
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
        const key = x + ',' + y;
        if (visible.has(key)) continue;
        ctx.fillStyle = exploredSet.has(key) ? 'rgba(0,0,0,0.5)' : 'rgba(0,0,0,0.85)';
        ctx.fillRect(x * CELL, y * CELL, CELL, CELL);
    }
}

function render(tickData) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    drawTerrain(tickData);
    const fogPlayerIdx = fogView > 0 ? fogView - 1 : -1;
    let visible = null;
    if (fogPlayerIdx >= 0 && CONFIG.unit_vision) visible = computeVisible(tickData, fogPlayerIdx);
    for (let i = 0; i < tickData.players.length; i++) {
        for (const s of tickData.players[i].structures) {
            if (visible && i !== fogPlayerIdx && !visible.has(s.pos[0]+','+s.pos[1])) continue;
            drawStructure(s, i);
        }
    }
    for (let i = 0; i < tickData.players.length; i++) {
        for (const u of tickData.players[i].units) {
            if (visible && i !== fogPlayerIdx && !visible.has(u.pos[0]+','+u.pos[1])) continue;
            drawUnit(u, i);
        }
    }
    for (const s of tickData.orbital_strikes) {
        if (s.cancelled) continue;
        if (visible && !visible.has(s.pos[0]+','+s.pos[1]) && s.owner !== fogView) continue;
        drawOrbitalStrike(s);
    }
    if (visible) drawFogOverlay(visible, explored[fogPlayerIdx]);
    updateUI(tickData);
}

// ---------------------------------------------------------------------------
// UI helpers
// ---------------------------------------------------------------------------
function unitDetailWithOrders(units) {
    const byType = {};
    for (const u of units) {
        if (!byType[u.type]) byType[u.type] = { total: 0, orders: {} };
        byType[u.type].total++;
        const act = (u.order && u.order.action) || 'idle';
        byType[u.type].orders[act] = (byType[u.type].orders[act] || 0) + 1;
    }
    return Object.entries(byType).map(([type, info]) => {
        const orderParts = Object.entries(info.orders).map(([a, c]) => `${c} ${a}`).join(', ');
        return `<span>${info.total}x ${type.replace('_', ' ')} (${orderParts})</span>`;
    }).join(' ') || '\u2014';
}
function workerDetail(units) {
    const workers = units.filter(u => u.type === 'worker');
    if (!workers.length) return '';
    let harvesting = 0, building = 0, idle = 0, carrying = 0;
    for (const w of workers) {
        const act = w.order ? w.order.action : null;
        if (act === 'harvest') harvesting++;
        else if (act === 'build' || act === 'repair') building++;
        else idle++;
        if (w.carrying) carrying += w.carrying;
    }
    const parts = [];
    if (harvesting) parts.push(`${harvesting} harvesting`);
    if (building) parts.push(`${building} building`);
    if (idle) parts.push(`${idle} idle`);
    let s = `Workers: ${workers.length} (${parts.join(', ')})`;
    if (carrying > 0) s += `, carrying ${carrying}`;
    return `<div style="color:#8b949e;font-size:11px;margin-top:4px;">${s}</div>`;
}
function formatProductionQueues(player) {
    const queues = [];
    for (const s of player.structures) {
        if (s.production_queue && s.production_queue.length > 0) {
            for (const item of s.production_queue) queues.push(`<div class="pq-item"><span class="pq-type">${item.type}</span><span class="pq-time">${item.ticks_remaining}t</span></div>`);
        }
        if (s.cooldown && s.cooldown > 0) queues.push(`<div class="pq-item"><span class="pq-type">strike cd</span><span class="pq-time">${s.cooldown}t</span></div>`);
    }
    return queues.join('');
}
function fmtExtractors(player) {
    const exts = player.structures.filter(s => s.type === 'extractor');
    if (!exts.length) return '';
    return exts.map(e => {
        if (e.build_progress !== null) return `<div style="color:#8b949e;">E at (${e.pos[0]},${e.pos[1]}) building</div>`;
        const res = e.node_reserve !== undefined ? e.node_reserve : '?';
        const mx = e.node_max_reserve || '?';
        const dep = (e.node_reserve !== undefined && e.node_reserve <= 0);
        return `<div style="color:${dep ? '#5c4a1a' : '#d29922'};">E at (${e.pos[0]},${e.pos[1]}): [${res}/${mx}]</div>`;
    }).join('');
}

function formatStructuresList(player, playerIdx) {
    if (player.structures.length === 0) return '';
    return player.structures.map((s, idx) => {
        const id = `struct-${playerIdx}-${idx}`;
        const typeName = s.type.replace('_', ' ');
        const hpPct = Math.round(s.hp / s.max_hp * 100);
        const hpColor = hpPct > 60 ? '#3fb950' : hpPct > 30 ? '#d29922' : '#f85149';
        const building = s.build_progress !== null ? ' (building)' : '';
        const header = `<div class="struct-item" onclick="toggleStructDetail('${id}')">${typeName} (${s.pos[0]},${s.pos[1]})${building} <span style="color:${hpColor};">${s.hp}/${s.max_hp}</span></div>`;
        let details = [];
        details.push(`<div><span class="sd-label">ID:</span> <span class="sd-value">${s.id}</span></div>`);
        details.push(`<div><span class="sd-label">Type:</span> <span class="sd-value">${typeName}</span></div>`);
        details.push(`<div><span class="sd-label">Position:</span> <span class="sd-value">(${s.pos[0]}, ${s.pos[1]})</span></div>`);
        details.push(`<div><span class="sd-label">HP:</span> <span class="sd-value" style="color:${hpColor};">${s.hp} / ${s.max_hp} (${hpPct}%)</span></div>`);
        if (s.build_progress !== null) {
            details.push(`<div><span class="sd-label">Construction:</span> <span class="sd-value">${s.hp}/${s.max_hp} HP (${s.build_progress}t remaining)</span></div>`);
        }
        if (s.type === 'extractor' && s.node_reserve !== undefined) {
            details.push(`<div><span class="sd-label">Node reserve:</span> <span class="sd-value" style="color:#d29922;">${s.node_reserve} / ${s.node_max_reserve}</span></div>`);
        }
        if (s.production_queue && s.production_queue.length > 0) {
            const qStr = s.production_queue.map(q => `${q.type} (${q.ticks_remaining}t)`).join(', ');
            details.push(`<div><span class="sd-label">Queue:</span> <span class="sd-value">${qStr}</span></div>`);
        }
        if (s.rally_point) {
            details.push(`<div><span class="sd-label">Rally:</span> <span class="sd-value">(${s.rally_point[0]}, ${s.rally_point[1]})</span></div>`);
        }
        if (s.cooldown && s.cooldown > 0) {
            details.push(`<div><span class="sd-label">Cooldown:</span> <span class="sd-value">${s.cooldown}t</span></div>`);
        }
        return header + `<div class="struct-detail" id="${id}">${details.join('')}</div>`;
    }).join('');
}

const openStructDetails = new Set();
function toggleStructDetail(id) {
    const el = document.getElementById(id);
    if (!el) return;
    if (openStructDetails.has(id)) {
        openStructDetails.delete(id);
        el.classList.remove('open');
    } else {
        openStructDetails.add(id);
        el.classList.add('open');
    }
}

// ---------------------------------------------------------------------------
// Orders/Events bottom panel
// ---------------------------------------------------------------------------
function formatOrder(raw) {
    if (!raw || !raw.action) return '<span class="order-other">???</span>';
    const a = raw.action;
    let cls = 'order-other';
    if (a === 'move') cls = 'order-move';
    else if (a === 'attack' || a === 'attack_move') cls = 'order-attack';
    else if (a === 'build') cls = 'order-build';
    else if (a === 'produce') cls = 'order-produce';
    else if (a === 'harvest') cls = 'order-harvest';
    else if (a === 'research') cls = 'order-research';
    let desc = a;
    if (a === 'move' && raw.target) desc = `move \u2192 (${raw.target[0]},${raw.target[1]})`;
    else if (a === 'attack' && raw.target_id) desc = `attack ${raw.target_id.slice(0,6)}`;
    else if (a === 'attack_move' && raw.target) desc = `atk-move \u2192 (${raw.target[0]},${raw.target[1]})`;
    else if (a === 'build' && raw.structure_type) desc = `build ${raw.structure_type} at (${raw.position ? raw.position[0]+','+raw.position[1] : '?'})`;
    else if (a === 'produce' && raw.unit_type) desc = `produce ${raw.unit_type}`;
    else if (a === 'harvest') desc = `harvest`;
    else if (a === 'research' && raw.upgrade) desc = `research ${raw.upgrade}`;
    else if (a === 'set_rally' && raw.position) desc = `rally \u2192 (${raw.position[0]},${raw.position[1]})`;
    else if (a === 'hold') desc = 'hold';
    else if (a === 'repair') desc = `repair ${(raw.target_id||'').slice(0,6)}`;
    else if (a === 'launch_strike') desc = `orbital strike at (${raw.target ? raw.target[0]+','+raw.target[1] : '?'})`;
    else if (a === 'cancel_production') desc = 'cancel production';
    if (raw.unit_ids && raw.unit_ids.length > 0) {
        const ids = raw.unit_ids.length <= 3
            ? raw.unit_ids.map(id => id.slice(0,4)).join(',')
            : raw.unit_ids.slice(0,2).map(id => id.slice(0,4)).join(',') + '+' + (raw.unit_ids.length - 2);
        desc = `[${ids}] ${desc}`;
    } else if (raw.worker_ids && raw.worker_ids.length > 0) {
        const ids = raw.worker_ids.length <= 3
            ? raw.worker_ids.map(id => id.slice(0,4)).join(',')
            : raw.worker_ids.slice(0,2).map(id => id.slice(0,4)).join(',') + '+' + (raw.worker_ids.length - 2);
        desc = `[${ids}] ${desc}`;
    }
    return `<span class="${cls}">${desc}</span>`;
}

function escapeAttr(s) {
    return String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

function posInMessage(pos, message) {
    if (!pos || pos.length < 2 || !message) return false;
    const compact = message.replace(/ /g, '');
    return compact.includes(`(${pos[0]},${pos[1]})`);
}

function idToken(value) {
    if (value == null) return '';
    if (typeof value === 'string') return value;
    if (typeof value === 'number' || typeof value === 'boolean') return String(value);
    if (Array.isArray(value)) {
        for (const item of value) {
            const token = idToken(item);
            if (token) return token;
        }
        return '';
    }
    return String(value);
}

function orderMatchesFailure(raw, message) {
    if (!message) return false;
    const msgL = message.toLowerCase();
    const action = raw && raw.action;
    if (!action) return msgL.includes('missing action');
    const act = String(action);
    const actL = act.toLowerCase();
    if (msgL.includes(`unrecognized action '${actL}'`)) return true;
    if (msgL.includes(`${actL} order failed — malformed`)) return true;
    if (msgL.includes(`${actL} overrides earlier order`)) return true;
    if (actL === 'move') {
        if (!msgL.includes('move')) return false;
        return raw.target ? posInMessage(raw.target, message) : msgL.includes('failed');
    }
    if (actL === 'attack') {
        if (!msgL.includes('attack')) return false;
        const tid = idToken(raw.target_id);
        return tid ? message.includes(tid) : msgL.includes('failed');
    }
    if (actL === 'hold') return msgL.includes('hold') && msgL.includes('failed');
    if (actL === 'build') {
        const st = idToken(raw.structure_type);
        if (st && !msgL.includes(st.replace(/_/g, ' ')) && !msgL.includes(st)) return false;
        if (raw.position && !posInMessage(raw.position, message)) return false;
        return msgL.includes('build') && msgL.includes('failed');
    }
    if (actL === 'produce') {
        const ut = idToken(raw.unit_type);
        const sid = idToken(raw.structure_id);
        if (ut && !msgL.includes(ut.replace(/_/g, ' ')) && !msgL.includes(ut)) return false;
        if (sid && !message.includes(sid)) return false;
        return msgL.includes('produce') && msgL.includes('failed');
    }
    if (actL === 'research') {
        const up = idToken(raw.upgrade);
        const sid = idToken(raw.structure_id);
        if (up && !msgL.includes(up.replace(/_/g, ' ')) && !msgL.includes(up)) return false;
        if (sid && !message.includes(sid)) return false;
        return msgL.includes('research') && msgL.includes('failed');
    }
    if (actL === 'group') {
        const name = idToken(raw.name);
        if (name && !message.includes(name)) return false;
        return msgL.includes('group') && msgL.includes('failed');
    }
    if (actL === 'launch_strike') return msgL.includes('launch_strike') && msgL.includes('failed');
    if (actL === 'cancel') {
        const sid = idToken(raw.structure_id);
        if (sid && !message.includes(sid)) return false;
        return msgL.includes('cancel') && msgL.includes('failed');
    }
    if (actL === 'set_rally') {
        const sid = idToken(raw.structure_id);
        if (sid && !message.includes(sid)) return false;
        return msgL.includes('set_rally') && msgL.includes('failed');
    }
    if (actL === 'harvest') {
        const eid = idToken(raw.extractor_id);
        if (eid && !message.includes(eid)) return false;
        return msgL.includes('harvest') && msgL.includes('failed');
    }
    if (actL === 'repair') {
        const tid = idToken(raw.target_id);
        if (tid && !message.includes(tid)) return false;
        return msgL.includes('repair') && msgL.includes('failed');
    }
    return msgL.includes(actL) && msgL.includes('failed');
}

function assignOrderFailures(rawOrders, failureMessages) {
    const result = [];
    let fi = 0;
    for (const raw of rawOrders) {
        if (fi < failureMessages.length && orderMatchesFailure(raw, failureMessages[fi])) {
            result.push(failureMessages[fi]);
            fi += 1;
        } else {
            result.push(null);
        }
    }
    return result;
}

function orderFailureListForPlayer(playerIdx, tickData) {
    const pid = tickData.players[playerIdx].id;
    const key = String(pid);
    if (tickData.order_failures && tickData.order_failures[key]) {
        return tickData.order_failures[key];
    }
    const orders = (tickData.orders && tickData.orders[key]) || [];
    const alerts = tickData.players[playerIdx].alerts || [];
    const failures = alerts
        .filter(a => a.type === 'order_failed' || a.type === 'repair_stalled_no_resources')
        .map(a => a.msg);
    return assignOrderFailures(orders, failures);
}

function renderPlayerOrderLines(playerIdx, tickData) {
    const pid = tickData.players[playerIdx].id;
    const key = String(pid);
    const orders = (tickData.orders && tickData.orders[key]) || [];
    if (!orders.length) return '<div class="no-data">No orders</div>';
    const failures = orderFailureListForPlayer(playerIdx, tickData);
    return orders.map((o, i) => {
        const failureMsg = failures[i] || null;
        const failedCls = failureMsg ? ' order-failed' : '';
        const title = failureMsg ? ` title="${escapeAttr(failureMsg)}"` : '';
        return `<div class="order-line${failedCls}"${title}>${formatOrder(o)}</div>`;
    }).join('');
}

function renderOrdersTab(tickData) {
    if (!tickData.orders) return '<div class="no-data">No order data available</div>';
    const p1Html = renderPlayerOrderLines(0, tickData);
    const p2Html = renderPlayerOrderLines(1, tickData);
    return `<div class="orders-columns"><div class="orders-col"><h4 class="p1-color">Player 1</h4>${p1Html}</div><div class="orders-col"><h4 class="p2-color">Player 2</h4>${p2Html}</div></div>`;
}

function renderEventsTab(tickData) {
    const allAlerts = [];
    for (let i = 0; i < tickData.players.length; i++) {
        const p = tickData.players[i];
        if (p.alerts && p.alerts.length > 0) {
            for (const a of p.alerts) {
                const color = i === 0 ? P1_COLOR : P2_COLOR;
                const posStr = a.pos ? ` at (${a.pos[0]},${a.pos[1]})` : '';
                const isOrderFailed = a.type === 'order_failed' || a.type === 'repair_stalled_no_resources';
                const msg = a.msg || a.type;
                const msgHtml = isOrderFailed
                    ? `<span class="evt-order-failed">${msg}</span>`
                    : msg;
                const title = isOrderFailed ? ` title="${escapeAttr(msg)}"` : '';
                allAlerts.push(`<div class="evt"${title}><span style="color:${color};">P${i+1}</span> ${msgHtml}${posStr}</div>`);
            }
        }
    }
    return allAlerts.length ? `<div class="events-list">${allAlerts.join('')}</div>` : '<div class="no-data">No events this tick</div>';
}

function updateBottomPanel(tickData) {
    const el = document.getElementById('bottom-content');
    el.innerHTML = activeTab === 'orders' ? renderOrdersTab(tickData) : renderEventsTab(tickData);
}

// ---------------------------------------------------------------------------
// Main UI update
// ---------------------------------------------------------------------------
function updateUI(tickData) {
    const p1 = tickData.players[0], p2 = tickData.players[1];
    document.getElementById('p1-res').textContent = p1.resources;
    document.getElementById('p2-res').textContent = p2.resources;
    document.getElementById('p1-income').textContent = (p1.income || 0) + '/tick';
    document.getElementById('p2-income').textContent = (p2.income || 0) + '/tick';
    document.getElementById('p1-units').textContent = p1.units.length;
    document.getElementById('p2-units').textContent = p2.units.length;
    document.getElementById('p1-structs').textContent = p1.structures.length;
    document.getElementById('p2-structs').textContent = p2.structures.length;
    document.getElementById('p1-detail').innerHTML = unitDetailWithOrders(p1.units) + workerDetail(p1.units);
    document.getElementById('p2-detail').innerHTML = unitDetailWithOrders(p2.units) + workerDetail(p2.units);
    document.getElementById('p1-structures').innerHTML = formatStructuresList(p1, 0);
    document.getElementById('p2-structures').innerHTML = formatStructuresList(p2, 1);
    for (const id of openStructDetails) {
        const el = document.getElementById(id);
        if (el) el.classList.add('open');
    }
    document.getElementById('p1-extractors').innerHTML = fmtExtractors(p1);
    document.getElementById('p2-extractors').innerHTML = fmtExtractors(p2);
    document.getElementById('p1-production').innerHTML = formatProductionQueues(p1);
    document.getElementById('p2-production').innerHTML = formatProductionQueues(p2);
    document.getElementById('p1-upgrades').textContent = p1.upgrades.length > 0 ? p1.upgrades.join(', ') : '\u2014';
    document.getElementById('p2-upgrades').textContent = p2.upgrades.length > 0 ? p2.upgrades.join(', ') : '\u2014';
    document.getElementById('tick-label').textContent = `Tick ${tickData.tick}`;
    slider.value = currentTick;

    // Resource nodes
    const rnDiv = document.getElementById('resource-nodes');
    if (tickData.resource_nodes) {
        rnDiv.innerHTML = tickData.resource_nodes.map(rn => {
            const ratio = rn.reserve / rn.max_reserve;
            const color = ratio <= 0 ? '#5c4a1a' : ratio < 0.5 ? '#b8860b' : '#d29922';
            const pct = Math.round(ratio * 100);
            let owner = '';
            for (let i = 0; i < tickData.players.length; i++) {
                for (const s of tickData.players[i].structures) {
                    if (s.type === 'extractor' && s.pos[0] === rn.pos[0] && s.pos[1] === rn.pos[1])
                        owner = ` <span style="color:${i === 0 ? P1_COLOR : P2_COLOR};">P${i+1}</span>`;
                }
            }
            return `<div class="stat"><span class="label">(${rn.pos[0]},${rn.pos[1]})${owner}</span><span class="value" style="color:${color};">${rn.reserve}/${rn.max_reserve}</span></div>
            <div class="resource-bar"><div class="bar-bg"><div class="bar-fill" style="width:${pct}%;background:${color};"></div></div></div>`;
        }).join('');
    }

    // Game over banner
    const banner = document.getElementById('game-over');
    if (tickData.game_over) {
        banner.style.display = 'block';
        if (tickData.winner) {
            document.getElementById('go-text').textContent = `Player ${tickData.winner} Wins!`;
            document.getElementById('go-text').style.color = tickData.winner === 1 ? P1_COLOR : P2_COLOR;
        } else {
            document.getElementById('go-text').textContent = 'Draw!';
            document.getElementById('go-text').style.color = '#d29922';
        }
        document.getElementById('go-detail').textContent = `Game ended at tick ${tickData.tick}`;
    } else {
        banner.style.display = 'none';
    }
    updateBottomPanel(tickData);
}

// ---------------------------------------------------------------------------
// Tick management
// ---------------------------------------------------------------------------
function setTick(t) {
    if (ticks.length === 0) return;
    const prev = currentTick;
    currentTick = Math.max(0, Math.min(t, ticks.length - 1));
    // Fog explored tracking
    if (fogView > 0 && CONFIG.unit_vision) {
        const pi = fogView - 1;
        if (currentTick < prev) { rebuildExplored(currentTick, pi); }
        else { for (let i = Math.max(0, prev + 1); i <= currentTick; i++) {
            const vis = computeVisible(ticks[i], pi);
            for (const cell of vis) explored[pi].add(cell);
            if (i % CACHE_INTERVAL === 0) exploredCache[pi][i] = new Set(explored[pi]);
        }}
    }
    render(ticks[currentTick]);
    if (currentTick === ticks.length - 1) { following = true; updateFollowBtn(); }
}

function setFogView(view) {
    fogView = view;
    document.getElementById('btn-view-full').classList.toggle('active', view === 0);
    document.getElementById('btn-view-p1').classList.toggle('active', view === 1);
    document.getElementById('btn-view-p2').classList.toggle('active', view === 2);
    if (view > 0 && CONFIG.unit_vision && ticks.length > 0) rebuildExplored(currentTick, view - 1);
    if (ticks.length > 0) render(ticks[currentTick]);
}

function updateFollowBtn() {
    document.getElementById('btn-follow').classList.toggle('active', following);
}
function disableFollow() { following = false; updateFollowBtn(); }

// ---------------------------------------------------------------------------
// SSE connection
// ---------------------------------------------------------------------------
function connect() {
    const source = new EventSource('/events');
    source.addEventListener('tick', (e) => {
        const data = JSON.parse(e.data);
        if (ticks.length > 0 && data.tick <= ticks[ticks.length - 1].tick) return;
        ticks.push(data);
        slider.max = ticks.length - 1;
        if (ticks.length === 1) document.getElementById('waiting').style.display = 'none';
        if (following) setTick(ticks.length - 1);
    });
    source.addEventListener('done', () => {
        gameOver = true;
        document.getElementById('live-badge').textContent = 'ENDED';
        document.getElementById('live-badge').classList.add('done');
        source.close();
    });
    source.onerror = () => {};
}

// ---------------------------------------------------------------------------
// Playback controls
// ---------------------------------------------------------------------------
function togglePlay() {
    playing = !playing;
    document.getElementById('btn-play').textContent = playing ? '\u23F8' : '\u25B6';
    document.getElementById('btn-play').classList.toggle('active', playing);
    if (playing) { disableFollow(); startPlayback(); } else stopPlayback();
}
function startPlayback() {
    stopPlayback();
    const ms = Math.max(16, Math.round(200 / speeds[speedIdx]));
    playInterval = setInterval(() => {
        if (currentTick >= ticks.length - 1) { togglePlay(); following = true; updateFollowBtn(); return; }
        setTick(currentTick + 1);
    }, ms);
}
function stopPlayback() { if (playInterval) { clearInterval(playInterval); playInterval = null; } }
function updateSpeed() {
    const el = document.getElementById('speed-label');
    if (el) el.textContent = speeds[speedIdx] + 'x';
    if (playing) startPlayback();
}

// Controls
document.getElementById('btn-play').addEventListener('click', togglePlay);
document.getElementById('btn-prev').addEventListener('click', () => { if (playing) togglePlay(); disableFollow(); setTick(currentTick - 1); });
document.getElementById('btn-next').addEventListener('click', () => { if (playing) togglePlay(); disableFollow(); setTick(currentTick + 1); });
document.getElementById('btn-start').addEventListener('click', () => { disableFollow(); setTick(0); });
document.getElementById('btn-end').addEventListener('click', () => { following = true; updateFollowBtn(); setTick(ticks.length - 1); });
document.getElementById('btn-follow').addEventListener('click', () => { following = !following; updateFollowBtn(); if (following) setTick(ticks.length - 1); });
slider.addEventListener('input', (e) => { disableFollow(); setTick(parseInt(e.target.value)); });
document.getElementById('btn-view-full').addEventListener('click', () => setFogView(0));
document.getElementById('btn-view-p1').addEventListener('click', () => setFogView(1));
document.getElementById('btn-view-p2').addEventListener('click', () => setFogView(2));
document.getElementById('tab-orders').addEventListener('click', () => {
    activeTab = 'orders';
    document.getElementById('tab-orders').classList.add('active');
    document.getElementById('tab-events').classList.remove('active');
    if (ticks.length > 0) updateBottomPanel(ticks[currentTick]);
});
document.getElementById('tab-events').addEventListener('click', () => {
    activeTab = 'events';
    document.getElementById('tab-events').classList.add('active');
    document.getElementById('tab-orders').classList.remove('active');
    if (ticks.length > 0) updateBottomPanel(ticks[currentTick]);
});

// Keyboard
document.addEventListener('keydown', (e) => {
    if (e.key === ' ' || e.key === 'k') { e.preventDefault(); togglePlay(); }
    if (e.key === 'ArrowLeft' || e.key === 'j') { e.preventDefault(); disableFollow(); setTick(currentTick - 1); }
    if (e.key === 'ArrowRight' || e.key === 'l') { e.preventDefault(); disableFollow(); setTick(currentTick + 1); }
    if (e.key === 'Home') { disableFollow(); setTick(0); }
    if (e.key === 'End') { following = true; updateFollowBtn(); setTick(ticks.length - 1); }
    if (e.key === 'f') { following = !following; updateFollowBtn(); if (following) setTick(ticks.length - 1); }
    if (e.key === '0' || e.key === 'g') { setFogView(0); }
    if (e.key === '1') { setFogView(1); }
    if (e.key === '2') { setFogView(2); }
});

// Tooltip
const tooltip = document.getElementById('tooltip');
canvas.addEventListener('mousemove', (e) => {
    if (ticks.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    const gx = Math.floor((e.clientX - rect.left) / CELL);
    const gy = Math.floor((e.clientY - rect.top) / CELL);
    if (gx < 0 || gx >= W || gy < 0 || gy >= H) { tooltip.style.display = 'none'; return; }
    const tickData = ticks[currentTick];
    let lines = [`(${gx}, ${gy}) \u2014 ${MAP.terrain[gy][gx].replace('_', ' ')}`];
    if (tickData.resource_nodes) {
        for (const rn of tickData.resource_nodes) {
            if (rn.pos[0] === gx && rn.pos[1] === gy) lines.push(`Resource: ${rn.reserve}/${rn.max_reserve} (${Math.round(rn.reserve/rn.max_reserve*100)}%)`);
        }
    }
    for (let i = 0; i < tickData.players.length; i++) {
        for (const u of tickData.players[i].units) {
            if (u.pos[0] === gx && u.pos[1] === gy) {
                let line = `P${i+1} ${u.type} <span style="color:#8b949e;">[${u.id.slice(0,8)}]</span>: ${u.hp}/${u.max_hp} HP`;
                if (u.order) {
                    const o = u.order;
                    let odesc = o.action;
                    if (o.action === 'move' && o.target) odesc = `move \u2192 (${o.target[0]},${o.target[1]})`;
                    else if (o.action === 'attack' && o.target_id) odesc = `attack ${o.target_id.slice(0,8)}`;
                    else if (o.action === 'build' && o.structure_type) odesc = `build ${o.structure_type}` + (o.position ? ` at (${o.position[0]},${o.position[1]})` : '');
                    else if (o.action === 'repair' && o.target_id) odesc = `repair ${o.target_id.slice(0,8)}`;
                    else if (o.action === 'harvest') odesc = o.returning ? 'harvest (returning)' : 'harvest';
                    line += ` [${odesc}]`;
                }
                if (u.carrying) line += ` carrying:${u.carrying}`;
                if (u.group) line += ` grp:${u.group}`;
                lines.push(line);
            }
        }
        for (const s of tickData.players[i].structures) {
            if (s.pos[0] === gx && s.pos[1] === gy) {
                let lbl = `P${i+1} ${s.type.replace('_',' ')}: ${s.hp}/${s.max_hp} HP`;
                if (s.build_progress !== null) lbl += ` (building: ${s.hp}/${s.max_hp} HP, ${s.build_progress}t)`;
                if (s.type === 'extractor' && s.node_reserve !== undefined) lbl += `<br>&nbsp;&nbsp;reserve: ${s.node_reserve}/${s.node_max_reserve}`;
                if (s.production_queue && s.production_queue.length > 0) lbl += `<br>&nbsp;&nbsp;queue: ` + s.production_queue.map(q => `${q.type}(${q.ticks_remaining}t)`).join(', ');
                if (s.rally_point) lbl += `<br>&nbsp;&nbsp;rally: (${s.rally_point[0]},${s.rally_point[1]})`;
                if (s.cooldown) lbl += `<br>&nbsp;&nbsp;cooldown: ${s.cooldown}t`;
                lines.push(lbl);
            }
        }
    }
    tooltip.innerHTML = lines.join('<br>');
    tooltip.style.display = 'block';
    tooltip.style.left = (e.clientX + 12) + 'px';
    tooltip.style.top = (e.clientY + 12) + 'px';
});
canvas.addEventListener('mouseleave', () => { tooltip.style.display = 'none'; });

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------
drawTerrain(null);
connect();
</script>
</body>
</html>"""
