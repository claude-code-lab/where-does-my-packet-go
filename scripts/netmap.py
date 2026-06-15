#!/usr/bin/env python3
"""
netmap.py - Trace the path from your home network to the outside world and
render it as a self-contained, offline-openable HTML map.

The generated page is bilingual: it shows Japanese by default and has a
language toggle (JP/EN) in the header.

Usage:
    python3 netmap.py                       # measure the default targets
    python3 netmap.py 8.8.8.8 github.com    # specify targets
    python3 netmap.py -q                     # also measure per-hop loss/jitter
    python3 netmap.py -o map.html            # choose the output file

Dependencies: standard library only. Uses /usr/sbin/traceroute (macOS default).
"""
import argparse
import ipaddress
import json
import re
import subprocess
import sys
from datetime import datetime

DEFAULT_TARGETS = ["8.8.8.8", "1.1.1.1", "github.com"]

# Layer definitions used to classify each hop by its role. The label is a
# bilingual dict; "scope" records whether the hop is under your control (own)
# or outside it (out).
LAYERS = [
    ("you", {"ja": "このマシン", "en": "This machine"}, "own"),
    ("lan", {"ja": "宅内LAN（管理下）", "en": "Home LAN (yours)"}, "own"),
    ("wan_private", {"ja": "上流・共用（管理外）", "en": "Upstream / shared (out of control)"}, "out"),
    ("cgnat", {"ja": "ISP内部 CGNAT（管理外）", "en": "ISP CGNAT (out of control)"}, "out"),
    ("isp", {"ja": "ISP / 経由網（管理外）", "en": "ISP / transit (out of control)"}, "out"),
    ("dest", {"ja": "宛先サーバー", "en": "Destination server"}, "out"),
]
LAYER_INDEX = {k: i for i, (k, *_) in enumerate(LAYERS)}
LAYER_SCOPE = {k: s for k, _, s in LAYERS}

# Bilingual reason strings for the non-visible / no-reply nodes.
REASON_NOREPLY = {
    "ja": "このホップはICMPに応答せず、正体を確認できません（経路上の機器がレート制限/応答抑制している）。",
    "en": "This hop did not answer ICMP, so it cannot be identified (a router on the path is "
          "rate-limiting or suppressing replies).",
}
REASON_BLOCKED = {
    "ja": "この先は建物共用ネット（管理外）で、見つかる機器は他人の所有物です。無認可スキャンはしないため非可視。"
          "全体図が必要なら管理会社／ISPへ。",
    "en": "Beyond here is a shared building network (out of your control); any devices found would "
          "belong to other people. We do not run unauthorized scans, so it stays invisible. For the "
          "full map, ask your building manager / ISP.",
}


def classify(ip, is_first, is_last, lan_net=None):
    """Classify a hop IP into a network role.
    lan_net: your home subnet (ipaddress.ip_network). Only private IPs inside
    it count as "home LAN (yours)"; any other private IP is treated as
    "upstream / shared (out of control)"."""
    if is_first:
        return "you"
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "isp"
    if addr.is_loopback:
        return "you"
    if ipaddress.ip_address("100.64.0.0") <= addr <= ipaddress.ip_address("100.127.255.255"):
        return "cgnat"  # carrier-grade NAT (inside the ISP)
    if addr.is_private:
        # Inside your subnet = your home LAN. Any other private IP = upstream.
        if lan_net is not None and addr in lan_net:
            return "lan"
        return "wan_private"
    if is_last:
        return "dest"
    return "isp"


def run_traceroute(target, max_hops=20, wait=2):
    """Run traceroute and return [{"hop", "ip", "rtt"}, ...]."""
    try:
        proc = subprocess.run(
            ["/usr/sbin/traceroute", "-n", "-w", str(wait), "-q", "1",
             "-m", str(max_hops), target],
            capture_output=True, text=True, timeout=max_hops * wait + 30,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        print(f"  ! {target}: traceroute failed ({e})", file=sys.stderr)
        return []
    hops = []
    line_re = re.compile(r"^\s*(\d+)\s+(\S+)\s+([\d.]+)\s*ms")
    star_re = re.compile(r"^\s*(\d+)\s+\*")
    for line in proc.stdout.splitlines():
        m = line_re.match(line)
        if m:
            hop_n, ip, rtt = int(m.group(1)), m.group(2), float(m.group(3))
            hops.append({"hop": hop_n, "ip": ip, "rtt": rtt})
            continue
        m = star_re.match(line)
        if m:
            hops.append({"hop": int(m.group(1)), "ip": "*", "rtt": None})
    return hops


def measure_quality(ip, count=10):
    """Ping an IP repeatedly and return (loss%, avg_ms, jitter_ms). None if unreachable."""
    try:
        proc = subprocess.run(
            ["ping", "-c", str(count), "-i", "0.2", "-t", "2", ip],
            capture_output=True, text=True, timeout=count * 2 + 8)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    out = proc.stdout
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", out)
    if not m:
        return None
    sent, recv = int(m.group(1)), int(m.group(2))
    loss = round((1 - recv / sent) * 100, 1) if sent else 100.0
    avg = jitter = None
    s = re.search(r"= [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms", out)
    if s:
        avg, jitter = round(float(s.group(1)), 1), round(float(s.group(2)), 2)
    return {"loss": loss, "avg": avg, "jitter": jitter}


def reverse_dns(ip):
    """Return the reverse-DNS hostname (empty string on failure)."""
    if ip in ("*", "") or ip is None:
        return ""
    try:
        import socket
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return ""


def detect_local_ip():
    """Best-effort detection of this machine's LAN IP via the default route."""
    try:
        out = subprocess.run(["route", "-n", "get", "default"],
                             capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"interface:\s*(\S+)", out)
        if not m:
            return None
        return subprocess.run(["ipconfig", "getifaddr", m.group(1)],
                              capture_output=True, text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None


def detect_public_ip():
    """Best-effort detection of the public IP (for display / map origin)."""
    import urllib.request
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=6) as r:
            ip = r.read().decode().strip()
            return ip if re.match(r"^[\d.]+$", ip) else None
    except Exception:
        return None


def lan_network(local_ip):
    """Return the home subnet (assumed /24) derived from the local IP."""
    if not local_ip:
        return None
    try:
        return ipaddress.ip_network(f"{local_ip}/24", strict=False)
    except ValueError:
        return None


def build_graph(targets, local_ip, public_ip, measure=False):
    """Traceroute each target and build a node/edge graph.
    If measure=True, ping the hops that responded to also record loss/jitter."""
    nodes = {}   # id(ip) -> node dict
    edges = set()
    lan_net = lan_network(local_ip)

    def add_node(ip, layer, kind="host", reason=None):
        if ip not in nodes:
            nodes[ip] = {
                "id": ip, "ip": ip, "layer": layer, "kind": kind,
                "host": "", "reason": reason, "rtts": [], "label_targets": set(),
            }
        cur = nodes[ip]
        if LAYER_INDEX.get(layer, 4) != LAYER_INDEX.get(cur["layer"], 4):
            if layer in ("you", "dest"):
                cur["layer"] = layer
        return nodes[ip]

    # Origin (this machine). Synthetic labels are localized in the browser.
    you_id = local_ip or "you"
    add_node(you_id, "you")
    wan_private_gateways = set()

    for target in targets:
        print(f"  -> traceroute {target} ...", file=sys.stderr)
        hops = run_traceroute(target)
        if not hops:
            continue
        prev = you_id
        n_hops = len(hops)
        for idx, hop in enumerate(hops):
            ip = hop["ip"]
            is_last = (idx == n_hops - 1)
            if ip == "*":
                # A non-responding hop: its identity is unknown. Draw a "?" node with a reason.
                ghost = f"*{hop['hop']}@{target}"
                node = add_node(ghost, "isp", kind="unknown", reason=REASON_NOREPLY)
                node["ip"] = "?"
            else:
                layer = classify(ip, False, is_last, lan_net)
                node = add_node(ip, layer)
                if hop["rtt"] is not None:
                    node["rtts"].append(hop["rtt"])
                if layer == "wan_private":
                    wan_private_gateways.add(ip)
            node["label_targets"].add(target)
            edges.add((prev, node["id"]))
            prev = node["id"]

    # The breadth hanging off an upstream (out-of-control) gateway - other
    # tenants' devices - is never scanned. Attach a single "?" node explaining why.
    for gw in wan_private_gateways:
        unk = f"unknown@{gw}"
        add_node(unk, "wan_private", kind="blocked", reason=REASON_BLOCKED)
        nodes[unk]["ip"] = "?"
        edges.add((gw, unk))

    # Reverse DNS (external hosts only).
    for node in nodes.values():
        if node["kind"] == "host" and node["ip"] not in ("*", "?", "") and not node["host"]:
            node["host"] = reverse_dns(node["ip"])

    # Quality measurement (only real hops that responded; skip ? nodes and duplicates).
    if measure:
        seen = set()
        for node in nodes.values():
            ip = node["ip"]
            if node["kind"] != "host" or not node["rtts"] or ip in seen:
                continue
            seen.add(ip)
            print(f"  -> quality {ip} ...", file=sys.stderr)
            node["quality"] = measure_quality(ip)

    # Serialize.
    out_nodes = []
    for node in nodes.values():
        rtts = node["rtts"]
        q = node.get("quality")
        out_nodes.append({
            "id": node["id"],
            "ip": node["ip"],
            "host": node["host"],
            "layer": node["layer"],
            "scope": LAYER_SCOPE.get(node["layer"], "out"),
            "kind": node["kind"],
            "reason": node["reason"],
            "rtt": round(sum(rtts) / len(rtts), 1) if rtts else None,
            "loss": q["loss"] if q else None,
            "jitter": q["jitter"] if q else None,
            "targets": sorted(node["label_targets"]),
        })
    out_edges = [{"from": a, "to": b} for a, b in edges]
    return out_nodes, out_edges


def render_html(nodes, edges, meta):
    """Render a self-contained HTML that draws an SVG with JS (no CDN, fully offline)."""
    data = json.dumps({"nodes": nodes, "edges": edges, "meta": meta}, ensure_ascii=False)
    layers_js = json.dumps(LAYERS, ensure_ascii=False)
    return HTML_TEMPLATE.replace("/*__DATA__*/", data).replace("/*__LAYERS__*/", layers_js)


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ホームネットワーク経路マップ</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; font-family:-apple-system,"Hiragino Sans","Segoe UI",sans-serif;
         background:#0d1117; color:#e6edf3; }
  header { padding:16px 24px; border-bottom:1px solid #21262d; }
  .top { display:flex; align-items:center; gap:12px; }
  h1 { font-size:18px; margin:0; }
  #lang { margin-left:auto; background:#161b22; color:#e6edf3; border:1px solid #30363d;
          border-radius:8px; padding:5px 12px; font-size:12px; cursor:pointer; }
  #lang:hover { border-color:#58a6ff; }
  .meta { font-size:12px; color:#8b949e; margin-top:6px; }
  .legend { display:flex; gap:14px; flex-wrap:wrap; margin-top:10px; font-size:12px; }
  .legend span { display:inline-flex; align-items:center; gap:6px; }
  .dot { width:12px; height:12px; border-radius:3px; display:inline-block; }
  #wrap { width:100%; overflow:auto; }
  svg { display:block; }
  .edge { stroke:#30475e; stroke-width:1.6; fill:none; }
  .node rect { rx:7; stroke-width:1.5; }
  .node text { font-size:12px; fill:#e6edf3; }
  .node .sub { font-size:10px; fill:#9aa7b4; }
  .node:hover rect { stroke:#fff; }
  .tip { position:fixed; pointer-events:none; background:#161b22; border:1px solid #30363d;
         border-radius:6px; padding:8px 10px; font-size:12px; max-width:320px;
         box-shadow:0 4px 18px rgba(0,0,0,.5); display:none; z-index:9; }
  .tip b { color:#79c0ff; }
</style>
</head>
<body>
<header>
  <div class="top"><h1 id="title"></h1><button id="lang"></button></div>
  <div class="meta" id="meta"></div>
  <div class="legend" id="legend"></div>
</header>
<div id="wrap"><svg id="svg"></svg></div>
<div class="tip" id="tip"></div>
<script>
const DATA = /*__DATA__*/;
const LAYERS = /*__LAYERS__*/;
const COLORS = { you:"#d29922", lan:"#3fb950", wan_private:"#db6d28",
                 cgnat:"#a371f7", isp:"#58a6ff", dest:"#f85149" };
const GRAY = "#6e7681";
const SVGNS = "http://www.w3.org/2000/svg";

const I18N = {
  ja: { title:"🏠 ホームネットワーク経路マップ", measured:"測定", publicIP:"公開IP", targets:"ターゲット",
        thisMachine:"このマシン", otherTenants:"他テナント機器", noReply:"応答なし", nonVisible:"非可視",
        yours:"✅ 管理下（アクセス可）", out:"⚠️ 管理外", layer:"レイヤー", scope:"区分",
        rtt:"RTT", loss:"ロス率", jitter:"ジッター", routes:"経路", why:"理由", noHost:"(ホスト名なし)",
        legendUnknown:"❓ 非可視 / 応答なし（理由はホバー）",
        legendNote:"太枠=管理下（アクセス可） / 細枠・破線=管理外・非可視", toggle:"EN" },
  en: { title:"🏠 Home Network Route Map", measured:"Measured", publicIP:"Public IP", targets:"Targets",
        thisMachine:"This machine", otherTenants:"Other tenants' devices", noReply:"no reply", nonVisible:"non-visible",
        yours:"✅ Yours (accessible)", out:"⚠️ Out of your control", layer:"Layer", scope:"Scope",
        rtt:"RTT", loss:"Loss", jitter:"Jitter", routes:"Routes", why:"Why", noHost:"(no hostname)",
        legendUnknown:"❓ non-visible / no reply (hover for why)",
        legendNote:"thick = yours (accessible) / thin & dashed = out of control / non-visible", toggle:"日本語" },
};
let LANG = new URLSearchParams(location.search).get("lang") || "ja";
const t = k => I18N[LANG][k];
const llabel = layer => (LAYERS.find(l => l[0] === layer) || [,{}])[1][LANG] || layer;

// Column layout (independent of language).
const cols = {}; LAYERS.forEach(([k]) => cols[k] = []);
DATA.nodes.forEach(n => (cols[n.layer] || cols.isp).push(n));
const COL_W = 250, ROW_H = 78, PAD_X = 40, PAD_Y = 34, BOX_W = 168, BOX_H = 52;
const pos = {}; let maxRows = 0;
LAYERS.forEach(([k], ci) => {
  cols[k].forEach((n, ri) => { pos[n.id] = { x: PAD_X + ci*COL_W, y: PAD_Y + ri*ROW_H, n }; });
  maxRows = Math.max(maxRows, cols[k].length);
});
const W = PAD_X*2 + (LAYERS.length-1)*COL_W + 200;
const H = PAD_Y*2 + maxRows*ROW_H + 20;
const svg = document.getElementById("svg");
svg.setAttribute("width", W); svg.setAttribute("height", H);
svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
const tip = document.getElementById("tip");

function draw() {
  while (svg.firstChild) svg.removeChild(svg.firstChild);

  LAYERS.forEach(([k], ci) => {
    const tx = document.createElementNS(SVGNS, "text");
    tx.setAttribute("x", PAD_X + ci*COL_W); tx.setAttribute("y", 18);
    tx.setAttribute("fill", COLORS[k]); tx.setAttribute("font-size", "11");
    tx.setAttribute("font-weight", "600"); tx.textContent = llabel(k);
    svg.appendChild(tx);
  });

  DATA.edges.forEach(e => {
    const a = pos[e.from], b = pos[e.to]; if (!a || !b) return;
    const p = document.createElementNS(SVGNS, "path");
    const x1=a.x+BOX_W, y1=a.y+22, x2=b.x, y2=b.y+22, mx=(x1+x2)/2;
    p.setAttribute("d", `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`);
    p.setAttribute("class", "edge"); svg.appendChild(p);
  });

  DATA.nodes.forEach(n => {
    const p = pos[n.id]; if (!p) return;
    const g = document.createElementNS(SVGNS, "g"); g.setAttribute("class", "node");
    g.setAttribute("transform", `translate(${p.x},${p.y})`);
    const hidden = (n.kind === "unknown" || n.kind === "blocked");
    const rect = document.createElementNS(SVGNS, "rect");
    rect.setAttribute("width", BOX_W); rect.setAttribute("height", BOX_H);
    rect.setAttribute("fill", hidden ? "#11151b" : "#161b22");
    rect.setAttribute("stroke", hidden ? GRAY : COLORS[n.layer]);
    if (hidden) rect.setAttribute("stroke-dasharray", "5 4");
    if (n.scope === "own" && !hidden) rect.setAttribute("stroke-width", "2.4");
    g.appendChild(rect);

    // Line 1: IP (and status for hidden nodes).
    const t1 = document.createElementNS(SVGNS, "text");
    t1.setAttribute("x", 10); t1.setAttribute("y", 18);
    if (hidden) t1.setAttribute("fill", GRAY);
    t1.textContent = hidden ? `${n.ip}  ${n.kind === "blocked" ? t("nonVisible") : t("noReply")}` : n.ip;
    g.appendChild(t1);

    // Line 2: hostname (real) or localized synthetic label, plus RTT.
    let name = n.host;
    if (!name) {
      if (n.layer === "you") name = t("thisMachine");
      else if (n.kind === "blocked") name = t("otherTenants");
    }
    const t2 = document.createElementNS(SVGNS, "text");
    t2.setAttribute("x", 10); t2.setAttribute("y", 33); t2.setAttribute("class", "sub");
    let sub = name ? name.slice(0, 24) : "";
    if (n.rtt != null) sub = (sub ? sub + " " : "") + n.rtt + "ms";
    t2.textContent = sub; g.appendChild(t2);

    // Line 3 (own row): loss / jitter with a severity dot. No overlap with line 2.
    if (n.loss != null) {
      const lc = n.loss >= 10 ? "#f85149" : (n.loss >= 2 ? "#d29922" : "#3fb950");
      const dot = document.createElementNS(SVGNS, "circle");
      dot.setAttribute("cx", 14); dot.setAttribute("cy", 44); dot.setAttribute("r", 4);
      dot.setAttribute("fill", lc); g.appendChild(dot);
      const ql = document.createElementNS(SVGNS, "text");
      ql.setAttribute("x", 24); ql.setAttribute("y", 47); ql.setAttribute("class", "sub");
      ql.setAttribute("fill", lc);
      ql.textContent = `${t("loss")} ${n.loss}%` + (n.jitter != null ? ` / ±${n.jitter}ms` : "");
      g.appendChild(ql);
    }

    g.addEventListener("mousemove", ev => {
      tip.style.display = "block";
      tip.style.left = (ev.clientX + 14) + "px"; tip.style.top = (ev.clientY + 14) + "px";
      const scopeTxt = n.scope === "own" ? t("yours") : t("out");
      const reason = n.reason ? n.reason[LANG] : "";
      tip.innerHTML = `<b>${n.ip}</b><br>${name || t("noHost")}<br>` +
        `${t("layer")}: ${llabel(n.layer)}<br>${t("scope")}: ${scopeTxt}<br>` +
        (n.rtt != null ? `${t("rtt")}: ${n.rtt} ms<br>` : "") +
        (n.loss != null ? `${t("loss")}: ${n.loss}% / ${t("jitter")}: ±${n.jitter} ms<br>` : "") +
        `${t("routes")}: ${n.targets.join(", ") || "-"}` +
        (reason ? `<br><span style="color:#d29922">${t("why")}: ${reason}</span>` : "");
    });
    g.addEventListener("mouseleave", () => tip.style.display = "none");
    svg.appendChild(g);
  });
}

function updateChrome() {
  document.title = t("title");
  document.getElementById("title").textContent = t("title");
  document.getElementById("lang").textContent = t("toggle");
  document.getElementById("meta").textContent =
    `${t("measured")}: ${DATA.meta.time} / ${t("publicIP")}: ${DATA.meta.public_ip} / ` +
    `${t("targets")}: ${DATA.meta.targets.join(", ")}`;
  const lg = document.getElementById("legend"); lg.innerHTML = "";
  LAYERS.forEach(([k]) => {
    const s = document.createElement("span");
    s.innerHTML = `<span class="dot" style="background:${COLORS[k]}"></span>${llabel(k)}`;
    lg.appendChild(s);
  });
  const u = document.createElement("span");
  u.innerHTML = `<span class="dot" style="background:${GRAY};border:1px dashed #adbac7"></span>${t("legendUnknown")}`;
  lg.appendChild(u);
  const note = document.createElement("span");
  note.style.color = "#8b949e"; note.textContent = "  " + t("legendNote");
  lg.appendChild(note);
}

function applyLang() { document.documentElement.lang = LANG; updateChrome(); draw(); }
document.getElementById("lang").addEventListener("click", () => {
  LANG = (LANG === "ja") ? "en" : "ja"; applyLang();
});
// When embedded in the dashboard, hide our own toggle and follow the parent.
if (window.self !== window.top) {
  const lb = document.getElementById("lang"); if (lb) lb.style.display = "none";
}
window.addEventListener("message", e => {
  if (e.data && e.data.lang && e.data.lang !== LANG) { LANG = e.data.lang; applyLang(); }
});
applyLang();
</script>
</body>
</html>"""


def main():
    ap = argparse.ArgumentParser(description="Home network route map generator")
    ap.add_argument("targets", nargs="*", default=DEFAULT_TARGETS,
                    help="targets (IP/hostname); defaults to a representative set")
    ap.add_argument("-o", "--output", default="network-map.html", help="output HTML")
    ap.add_argument("--local-ip", default=None, help="this machine's local IP")
    ap.add_argument("--public-ip", default=None, help="public IP (for display)")
    ap.add_argument("-q", "--quality", action="store_true",
                    help="also ping each hop to measure loss/jitter")
    args = ap.parse_args()
    targets = args.targets or DEFAULT_TARGETS

    # Auto-detect when not supplied, so the tool works out of the box.
    local_ip = args.local_ip or detect_local_ip()
    public_ip = args.public_ip or detect_public_ip()

    print(f"Measuring: {', '.join(targets)}", file=sys.stderr)
    nodes, edges = build_graph(targets, local_ip, public_ip, measure=args.quality)
    meta = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "targets": targets,
        "public_ip": public_ip or "-",
    }
    html_out = render_html(nodes, edges, meta)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(html_out)
    print(f"Done: {args.output}  (nodes {len(nodes)} / edges {len(edges)})", file=sys.stderr)


if __name__ == "__main__":
    main()
