#!/usr/bin/env python3
"""
monitor.py - Run periodically to record the route, latency, public IP and home
devices, then flag what changed since last time (route change / latency spike /
public-IP change / new device). Visualize the history as timeline.html
(bilingual: Japanese by default, with a JP/EN toggle).

One run = append one snapshot to history.jsonl and regenerate the HTML.
For continuous monitoring, combine with Claude Code's /loop or /schedule:
    e.g. /loop 5m  python3 monitor.py
    e.g. /schedule to run python3 monitor.py every 30 minutes

Usage:
    python3 monitor.py                 # record one snapshot + update timeline.html
    python3 monitor.py --history h.jsonl -o timeline.html
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime

SPIKE_FACTOR = 2.0     # a latency spike = at least this many times the previous value
SPIKE_MIN_MS = 30      # ... and at least this many ms in absolute terms


def sh(cmd, timeout=15):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def public_ip():
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=6) as r:
            return r.read().decode().strip()
    except Exception:
        return None


def route_to(target="8.8.8.8"):
    out = sh(["/usr/sbin/traceroute", "-n", "-w", "2", "-q", "1", "-m", "15", target], 40)
    return [ip for _, ip in re.findall(r"^\s*(\d+)\s+([\d.]+)", out, re.M)]


def ping_stats(target):
    out = sh(["ping", "-c", "5", "-i", "0.2", "-t", "2", target], 12)
    m = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", out)
    loss = None
    if m:
        s, rv = int(m.group(1)), int(m.group(2))
        loss = round((1 - rv / s) * 100, 1) if s else 100.0
    a = re.search(r"= [\d.]+/([\d.]+)/", out)
    return (round(float(a.group(1)), 1) if a else None), loss


def gateway():
    out = sh(["route", "-n", "get", "default"])
    return (re.search(r"gateway:\s*([\d.]+)", out) or [None, None])[1]


def devices():
    out = sh(["arp", "-a"])
    devs = []
    for name, ip, mac in re.findall(r"(\S+) \(([\d.]+)\) at ([0-9a-f:]+) on", out, re.I):
        if ip.endswith(".255") or mac == "ff:ff:ff:ff:ff:ff" or ip.startswith(("224.", "239.")):
            continue
        mac = ":".join(p.zfill(2) for p in mac.split(":"))
        devs.append({"ip": ip, "mac": mac, "name": "" if name == "?" else name})
    return devs


def snapshot():
    gw = gateway()
    ext_rtt, ext_loss = ping_stats("1.1.1.1")
    gw_rtt, _ = ping_stats(gw) if gw else (None, None)
    return {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "public_ip": public_ip(),
        "route": route_to(),
        "gw_rtt": gw_rtt, "ext_rtt": ext_rtt, "ext_loss": ext_loss,
        "devices": devices(),
    }


def B(ja, en):
    """Build a bilingual string object."""
    return {"ja": ja, "en": en}


def diff(prev, cur):
    """Return change events relative to the previous snapshot, as (level, {ja,en})."""
    events = []
    if not prev:
        events.append(("info", B("監視開始（基準スナップショット）", "Monitoring started (baseline snapshot)")))
        return events
    if prev.get("public_ip") != cur.get("public_ip"):
        events.append(("warn", B(f"公開IP変化: {prev.get('public_ip')} → {cur.get('public_ip')}",
                                 f"Public IP changed: {prev.get('public_ip')} -> {cur.get('public_ip')}")))
    if prev.get("route") != cur.get("route"):
        events.append(("warn", B("経路が変化（traceroute のホップ列が前回と相違）",
                                 "Route changed (traceroute hop list differs from last time)")))
    pr, cr = prev.get("ext_rtt"), cur.get("ext_rtt")
    if pr and cr and cr >= pr * SPIKE_FACTOR and cr - pr >= SPIKE_MIN_MS:
        events.append(("warn", B(f"遅延スパイク: 外部RTT {pr}ms → {cr}ms",
                                 f"Latency spike: external RTT {pr}ms -> {cr}ms")))
    if cur.get("ext_loss") and cur["ext_loss"] >= 10:
        events.append(("warn", B(f"パケットロス: 外部宛 {cur['ext_loss']}%",
                                 f"Packet loss: {cur['ext_loss']}% to external")))
    pm = {d["mac"] for d in prev.get("devices", [])}
    cm = {d["mac"] for d in cur.get("devices", [])}
    for d in cur.get("devices", []):
        if d["mac"] not in pm:
            events.append(("warn", B(f"新規機器: {d['ip']} ({d['name'] or d['mac']})",
                                     f"New device: {d['ip']} ({d['name'] or d['mac']})")))
    for mac in pm - cm:
        events.append(("info", B(f"機器が消えた: {mac}", f"Device disappeared: {mac}")))
    if not events:
        events.append(("ok", B("変化なし（正常）", "No change (healthy)")))
    return events


def load_history(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def render(history, out_path):
    data = json.dumps({"history": history}, ensure_ascii=False)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(TEMPLATE.replace("/*__DATA__*/", data))


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ネットワーク監視タイムライン</title>
<style>
  :root{color-scheme:dark}
  body{margin:0;font-family:-apple-system,"Hiragino Sans","Segoe UI",sans-serif;background:#0d1117;color:#e6edf3}
  header{padding:16px 24px;border-bottom:1px solid #21262d}
  .top{display:flex;align-items:center;gap:12px}
  h1{font-size:18px;margin:0}
  #lang{margin-left:auto;background:#161b22;color:#e6edf3;border:1px solid #30363d;
        border-radius:8px;padding:5px 12px;font-size:12px;cursor:pointer}
  .meta{font-size:12px;color:#8b949e;margin-top:6px}
  main{padding:18px 24px;max-width:860px}
  svg{background:#161b22;border:1px solid #21262d;border-radius:8px;margin-bottom:16px}
  .snap{border-left:3px solid #30363d;padding:8px 0 8px 14px;margin-left:8px;position:relative}
  .snap::before{content:"";position:absolute;left:-6px;top:12px;width:9px;height:9px;
    border-radius:50%;background:#30475e}
  .snap.has-warn::before{background:#d29922}
  .ts{font-size:12px;color:#8b949e}
  .vals{font-size:12px;color:#c9d1d9;margin:2px 0}
  .ev{font-size:12px;margin:2px 0;padding:2px 8px;border-radius:10px;display:inline-block}
  .warn{background:#3d2e0a;color:#f0c674}.ok{background:#0f2e1a;color:#6fd28b}
  .info{background:#0d2236;color:#79c0ff}
</style></head>
<body>
<header>
  <div class="top"><h1 id="title"></h1><button id="lang"></button></div>
  <div class="meta" id="meta"></div>
</header>
<main>
  <svg id="chart" width="820" height="140"></svg>
  <div id="list"></div>
</main>
<script>
const D=/*__DATA__*/;const H=D.history;const SVGNS="http://www.w3.org/2000/svg";
const I18N={
  ja:{title:"📈 ネットワーク監視タイムライン", records:"件", latest:"最新", publicIP:"公開IP",
      external:"外部", loss:"loss", devices:"台", hops:"ホップ", extRtt:"外部RTT", max:"最大", toggle:"EN"},
  en:{title:"📈 Network Monitoring Timeline", records:"records", latest:"latest", publicIP:"public IP",
      external:"external", loss:"loss", devices:"devices", hops:"hops", extRtt:"external RTT", max:"max", toggle:"日本語"},
};
let LANG=new URLSearchParams(location.search).get("lang")||"ja"; const t=k=>I18N[LANG][k];
const chart=document.getElementById("chart"),W=820,HT=140,P=30;

function drawChart(){
  while(chart.firstChild) chart.removeChild(chart.firstChild);
  const rtts=H.map(s=>s.ext_rtt).filter(v=>v!=null);
  if(!rtts.length) return;
  const mx=Math.max(...rtts,1),n=H.length;
  const x=i=>P+(W-2*P)*(n<=1?0.5:i/(n-1));
  const y=v=>HT-P-(HT-2*P)*(v/mx);
  let d="";H.forEach((s,i)=>{if(s.ext_rtt!=null){d+=(d?"L":"M")+x(i)+","+y(s.ext_rtt);}});
  const path=document.createElementNS(SVGNS,"path");
  path.setAttribute("d",d);path.setAttribute("fill","none");
  path.setAttribute("stroke","#58a6ff");path.setAttribute("stroke-width","2");chart.appendChild(path);
  H.forEach((s,i)=>{if(s.ext_rtt==null)return;
    const c=document.createElementNS(SVGNS,"circle");
    c.setAttribute("cx",x(i));c.setAttribute("cy",y(s.ext_rtt));c.setAttribute("r",3);
    const warn=(s.events||[]).some(e=>e[0]==="warn");
    c.setAttribute("fill",warn?"#d29922":"#58a6ff");
    const ti=document.createElementNS(SVGNS,"title");
    ti.textContent=`${s.time}\n${t("extRtt")} ${s.ext_rtt}ms`;c.appendChild(ti);chart.appendChild(c);});
  const lbl=document.createElementNS(SVGNS,"text");
  lbl.setAttribute("x",P);lbl.setAttribute("y",16);lbl.setAttribute("fill","#8b949e");
  lbl.setAttribute("font-size","11");lbl.textContent=`${t("extRtt")} (${t("max")} ${mx}ms)`;chart.appendChild(lbl);
}
function drawList(){
  const list=document.getElementById("list");list.innerHTML="";
  [...H].reverse().forEach(s=>{
    const evs=s.events||[];
    const div=document.createElement("div");
    div.className="snap"+(evs.some(e=>e[0]==="warn")?" has-warn":"");
    let html=`<div class="ts">${s.time}</div>`+
      `<div class="vals">${t("publicIP")} ${s.public_ip||"-"} / GW ${s.gw_rtt??"-"}ms / `+
      `${t("external")} ${s.ext_rtt??"-"}ms (${t("loss")} ${s.ext_loss??"-"}%) / ${(s.devices||[]).length} ${t("devices")} / `+
      `${(s.route||[]).length} ${t("hops")}</div>`;
    evs.forEach(([lv,msg])=>{const m=(typeof msg==="object")?msg[LANG]:msg;html+=`<span class="ev ${lv}">${m}</span> `;});
    div.innerHTML=html;list.appendChild(div);
  });
}
function chrome(){
  document.title=t("title");
  document.getElementById("title").textContent=t("title");
  document.getElementById("lang").textContent=t("toggle");
  document.getElementById("meta").textContent=
    `${H.length} ${t("records")}`+(H.length?` / ${t("latest")}: ${H[H.length-1].time}`:"");
}
function applyLang(){document.documentElement.lang=LANG;chrome();drawChart();drawList();}
document.getElementById("lang").addEventListener("click",()=>{LANG=(LANG==="ja")?"en":"ja";applyLang();});
if(window.self!==window.top){const lb=document.getElementById("lang");if(lb)lb.style.display="none";}
window.addEventListener("message",e=>{if(e.data&&e.data.lang&&e.data.lang!==LANG){LANG=e.data.lang;applyLang();}});
applyLang();
</script>
</body></html>"""


def main():
    ap = argparse.ArgumentParser(description="Continuous network monitoring")
    ap.add_argument("--history", default="history.jsonl")
    ap.add_argument("-o", "--output", default="timeline.html")
    args = ap.parse_args()

    print("  -> taking snapshot ...", file=sys.stderr)
    hist = load_history(args.history)
    prev = hist[-1] if hist else None
    cur = snapshot()
    cur["events"] = diff(prev, cur)

    with open(args.history, "a", encoding="utf-8") as f:
        f.write(json.dumps(cur, ensure_ascii=False) + "\n")
    hist.append(cur)
    render(hist, args.output)

    print(f"Recorded {len(hist)} total / this run: " +
          ("; ".join(m["en"] for _, m in cur["events"])), file=sys.stderr)
    print(f"   -> {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
