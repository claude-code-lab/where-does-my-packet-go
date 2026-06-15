#!/usr/bin/env python3
"""
geomap.py - Geolocate each traceroute hop and draw the route from home to the
destination servers on a world map (Leaflet).

The generated page is bilingual (Japanese by default, with a JP/EN toggle).

Usage:
    python3 geomap.py                      # default targets
    python3 geomap.py 8.8.8.8 youtube.com  # specify targets
    python3 geomap.py -o world.html

Dependencies: standard library only. Keep it next to netmap.py.
Note: geolocation (ip-api.com) and map tiles require an internet connection.
      Only PUBLIC IPs are sent for lookup; internal IPs are never sent.
"""
import argparse
import json
import sys
import urllib.request
from datetime import datetime

from netmap import run_traceroute, classify, detect_public_ip  # reuse the measurement logic

DEFAULT_TARGETS = ["8.8.8.8", "1.1.1.1", "github.com"]
GEO_URL = "http://ip-api.com/batch?fields=query,status,country,city,lat,lon,isp"


def geolocate(ips):
    """Geolocate a list of public IPs in batches (ip-api batch endpoint)."""
    result = {}
    for i in range(0, len(ips), 90):  # batch caps at 100 per request
        chunk = ips[i:i + 90]
        try:
            req = urllib.request.Request(
                GEO_URL, data=json.dumps(chunk).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                for rec in json.loads(r.read().decode()):
                    if rec.get("status") == "success":
                        result[rec["query"]] = rec
        except Exception as e:
            print(f"  ! geolocation failed: {e}", file=sys.stderr)
    return result


def main():
    ap = argparse.ArgumentParser(description="World-map visualization of the route")
    ap.add_argument("targets", nargs="*", default=DEFAULT_TARGETS)
    ap.add_argument("-o", "--output", default="world-map.html")
    ap.add_argument("--public-ip", default=None, help="home public IP (map origin)")
    args = ap.parse_args()
    targets = args.targets or DEFAULT_TARGETS
    public = args.public_ip or detect_public_ip()  # auto-detect the home origin

    # Trace each target and collect the public IPs along the way.
    paths = {}        # target -> [ip, ...] (public only, order preserved)
    public_ips = set()
    for t in targets:
        print(f"  -> traceroute {t} ...", file=sys.stderr)
        hops = run_traceroute(t)
        seq = []
        for idx, h in enumerate(hops):
            ip = h["ip"]
            if ip == "*":
                continue
            layer = classify(ip, False, idx == len(hops) - 1)
            if layer in ("isp", "dest"):  # only public IPs go on the map
                seq.append(ip)
                public_ips.add(ip)
        paths[t] = seq

    if public:
        public_ips.add(public)

    print(f"  -> geolocating {len(public_ips)} addresses ...", file=sys.stderr)
    geo = geolocate(sorted(public_ips))

    # Home origin = location of the public IP (fallback: first resolvable hop).
    home = geo.get(public) if public else None
    if not home:
        for t in targets:
            for ip in paths[t]:
                if ip in geo:
                    home = geo[ip]
                    break
            if home:
                break

    # Build each route as a list of points. Labels are assembled in the browser
    # so the language toggle can localize the literal parts.
    def point(g, ip, is_home=False):
        return {"lat": g["lat"], "lon": g["lon"], "ip": ip,
                "city": g.get("city", ""), "country": g.get("country", ""),
                "isp": g.get("isp", ""), "home": is_home}

    routes = []
    colors = ["#f85149", "#58a6ff", "#3fb950", "#d29922", "#a371f7", "#ff7b72"]
    for ti, t in enumerate(targets):
        pts = []
        if home:
            pts.append(point(home, public or "", is_home=True))
        for ip in paths[t]:
            g = geo.get(ip)
            if g:
                pts.append(point(g, ip))
        dedup = []
        for p in pts:
            if not dedup or (dedup[-1]["lat"], dedup[-1]["lon"]) != (p["lat"], p["lon"]):
                dedup.append(p)
        routes.append({"target": t, "color": colors[ti % len(colors)], "points": dedup})

    meta = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "targets": targets,
            "home": {"city": home["city"], "country": home["country"]} if home else None}
    html_out = TEMPLATE.replace("/*__ROUTES__*/", json.dumps(routes, ensure_ascii=False)) \
                       .replace("/*__META__*/", json.dumps(meta, ensure_ascii=False))
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(html_out)
    print(f"Done: {args.output}  ({len(routes)} routes)", file=sys.stderr)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>経路 世界地図</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  body{margin:0;font-family:-apple-system,"Hiragino Sans","Segoe UI",sans-serif;background:#0d1117;color:#e6edf3}
  #map{height:100vh}
  .panel{position:absolute;top:10px;right:10px;z-index:1000;background:#161b22ee;
         border:1px solid #30363d;border-radius:8px;padding:12px 14px;font-size:12px;max-width:300px}
  .panel h2{font-size:14px;margin:0 0 6px;display:flex;align-items:center;gap:8px}
  #lang{margin-left:auto;background:#0d1117;color:#e6edf3;border:1px solid #30363d;
        border-radius:6px;padding:3px 9px;font-size:11px;cursor:pointer}
  .row{display:flex;align-items:center;gap:6px;margin:3px 0}
  .sw{width:18px;height:3px;border-radius:2px;display:inline-block}
  .meta{color:#8b949e;margin-top:8px;font-size:11px}
  .leaflet-popup-content-wrapper,.leaflet-popup-tip{background:#161b22;color:#e6edf3}
</style></head>
<body>
<div id="map"></div>
<div class="panel">
  <h2><span id="title"></span><button id="lang"></button></h2>
  <div id="legend"></div>
  <div class="meta" id="meta"></div>
</div>
<script>
const ROUTES=/*__ROUTES__*/, META=/*__META__*/;
const I18N={
  ja:{title:"🌐 経路 世界地図", home:"🏠 自宅", measured:"測定", origin:"起点", route:"経路", hop:"ホップ", toggle:"EN"},
  en:{title:"🌐 Route World Map", home:"🏠 Home", measured:"Measured", origin:"origin", route:"route", hop:"hop", toggle:"日本語"},
};
let LANG=new URLSearchParams(location.search).get("lang")||"ja"; const t=k=>I18N[LANG][k];
const map=L.map('map').setView([20,100],2);
L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png',
  {attribution:'© OpenStreetMap © CARTO',subdomains:'abcd',maxZoom:19}).addTo(map);

function plabel(p){
  if(p.home) return `${t("home")} (${p.city}, ${p.isp})`;
  return `${p.city}, ${p.country} - ${p.isp}`;
}
let layer=L.layerGroup().addTo(map); const all=[];
function draw(){
  layer.clearLayers();
  ROUTES.forEach(rt=>{
    const latlngs=rt.points.map(p=>[p.lat,p.lon]);
    rt.points.forEach((p,i)=>{
      const m=L.circleMarker([p.lat,p.lon],
        {radius:i===0?8:5,color:rt.color,fillColor:rt.color,fillOpacity:.9,weight:2}).addTo(layer);
      m.bindPopup(`<b>${p.ip||''}</b><br>${plabel(p)}<br><small>${t("route")}: ${rt.target} / ${t("hop")} ${i}</small>`);
      all.push([p.lat,p.lon]);
    });
    if(latlngs.length>1) L.polyline(latlngs,{color:rt.color,weight:2.5,opacity:.85}).addTo(layer);
  });
}
function chrome(){
  document.title=t("title");
  document.getElementById("title").textContent=t("title");
  document.getElementById("lang").textContent=t("toggle");
  const lg=document.getElementById('legend'); lg.innerHTML="";
  ROUTES.forEach(rt=>{
    const d=document.createElement('div');d.className='row';
    d.innerHTML=`<span class="sw" style="background:${rt.color}"></span>${rt.target}`;
    lg.appendChild(d);
  });
  document.getElementById('meta').textContent=
    `${t("measured")}: ${META.time}`+(META.home?` / ${t("origin")}: ${META.home.city}, ${META.home.country}`:'');
}
function applyLang(){document.documentElement.lang=LANG;chrome();draw();}
document.getElementById("lang").addEventListener("click",()=>{LANG=(LANG==="ja")?"en":"ja";applyLang();});
if(window.self!==window.top){const lb=document.getElementById("lang");if(lb)lb.style.display="none";}
window.addEventListener("message",e=>{if(e.data&&e.data.lang&&e.data.lang!==LANG){LANG=e.data.lang;applyLang();}});
applyLang();
if(all.length) map.fitBounds(all,{padding:[60,60]});
</script>
</body></html>"""


if __name__ == "__main__":
    main()
