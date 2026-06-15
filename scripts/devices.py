#!/usr/bin/env python3
"""
devices.py - List every device on your home LAN from the ARP table and render
it as a router-centered star map plus a table.

The generated page is bilingual (Japanese by default, with a JP/EN toggle).

Usage:
    python3 devices.py
    python3 devices.py -s            # active sweep of your own /24 first
    python3 devices.py -o devices.html

Dependencies: standard library only. Uses the local `arp -a` (no sudo required).
"""
import argparse
import re
import subprocess
import sys
from datetime import datetime

# A small set of well-known public OUIs (MAC first 3 bytes) -> vendor, used only
# as a hint. Randomized (locally administered) MACs are detected separately.
OUI = {
    "f0:18:98": "Apple", "ac:de:48": "Apple",
    "dc:a6:32": "Raspberry Pi", "b8:27:eb": "Raspberry Pi", "e4:5f:01": "Raspberry Pi",
    "00:1a:11": "Google", "f4:f5:d8": "Google",
    "1c:53:f9": "Samsung",
    "00:0c:29": "VMware", "08:00:27": "VirtualBox",
}


def locally_administered(mac):
    """A set locally-administered bit suggests a privacy/randomized MAC."""
    try:
        first = int(mac.split(":")[0], 16)
        return bool(first & 0x02)
    except Exception:
        return False


def vendor_of(mac):
    """Return the vendor brand for a known OUI, or "" when unknown/randomized."""
    parts = mac.lower().split(":")
    if len(parts) < 3:
        return ""
    prefix = ":".join(p.zfill(2) for p in parts[:3])
    return OUI.get(prefix, "")


def sweep_subnet(local_ip):
    """Fire parallel pings across your /24 subnet to populate the ARP table.
    Limited to the home LAN only (within your scope)."""
    if not local_ip:
        return
    base = ".".join(local_ip.split(".")[:3])
    print(f"  -> sweeping {base}.0/24 ...", file=sys.stderr)
    procs = []
    for host in range(1, 255):
        p = subprocess.Popen(["ping", "-c", "1", "-t", "1", f"{base}.{host}"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        if len(procs) >= 64:           # cap concurrency
            for q in procs:
                try:
                    q.wait(timeout=2)
                except Exception:
                    q.kill()
            procs = []
    for q in procs:
        try:
            q.wait(timeout=2)
        except Exception:
            q.kill()


def mdns_services(timeout=3):
    """Collect mDNS-advertised service types on the LAN (to characterize devices)."""
    try:
        proc = subprocess.run(["dns-sd", "-B", "_services._dns-sd._udp", "local."],
                              capture_output=True, text=True, timeout=timeout)
        out = proc.stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if e.stdout else ""
    except Exception:
        return []
    return sorted(set(re.findall(r"(_[\w-]+)\._(?:tcp|udp)", out)))


def local_ip_of():
    out = subprocess.run(["route", "-n", "get", "default"],
                         capture_output=True, text=True, timeout=5).stdout
    m = re.search(r"interface:\s*(\S+)", out)
    if not m:
        return None
    return subprocess.run(["ipconfig", "getifaddr", m.group(1)],
                          capture_output=True, text=True, timeout=5).stdout.strip() or None


def gateway_ip():
    try:
        out = subprocess.run(["route", "-n", "get", "default"],
                             capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"gateway:\s*([\d.]+)", out)
        return m.group(1) if m else None
    except Exception:
        return None


def parse_arp():
    """Parse `arp -a` into a device list."""
    out = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=10).stdout
    devices = []
    # Format:  name (192.168.x.y) at aa:bb:cc:dd:ee:ff on en0 ...
    line_re = re.compile(r"^(\S+) \(([\d.]+)\) at ([0-9a-f:]+) on (\S+)", re.I)
    for line in out.splitlines():
        m = line_re.match(line)
        if not m:
            continue
        name, ip, mac, iface = m.groups()
        if ip.endswith(".255") or mac == "ff:ff:ff:ff:ff:ff":
            continue  # skip broadcast
        if ip.startswith("224.") or ip.startswith("239."):
            continue  # skip multicast
        mac = ":".join(p.zfill(2) for p in mac.split(":"))  # zero-pad MAC bytes
        devices.append({
            "name": "" if name == "?" else name,
            "ip": ip, "mac": mac, "iface": iface,
            "vendor": vendor_of(mac),
            "random_mac": locally_administered(mac),
        })
    devices.sort(key=lambda d: tuple(int(x) for x in d["ip"].split(".")))
    return devices


def reverse_name(ip):
    try:
        import socket
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser(description="Home LAN device map")
    ap.add_argument("-o", "--output", default="devices-map.html")
    ap.add_argument("-s", "--scan", action="store_true",
                    help="ping-sweep your home subnet first to find every device (home LAN only)")
    args = ap.parse_args()

    gw = gateway_ip()
    services = []
    if args.scan:
        sweep_subnet(local_ip_of())
        print("  -> collecting mDNS services ...", file=sys.stderr)
        services = mdns_services()

    devices = parse_arp()
    for d in devices:
        d["is_gateway"] = (d["ip"] == gw)
        if not d["name"]:
            d["name"] = reverse_name(d["ip"])
    print(f"  -> {len(devices)} devices (gateway: {gw}"
          f"{', mDNS ' + str(len(services)) + ' types' if args.scan else ''})", file=sys.stderr)

    import json
    data = json.dumps({
        "devices": devices, "gateway": gw, "services": services,
        "scanned": args.scan,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }, ensure_ascii=False)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(TEMPLATE.replace("/*__DATA__*/", data))
    print(f"Done: {args.output}  ({len(devices)} devices)", file=sys.stderr)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>宅内 LAN 機器マップ</title>
<style>
  :root{color-scheme:dark}
  body{margin:0;font-family:-apple-system,"Hiragino Sans","Segoe UI",sans-serif;background:#0d1117;color:#e6edf3}
  header{padding:16px 24px;border-bottom:1px solid #21262d}
  .top{display:flex;align-items:center;gap:12px}
  h1{font-size:18px;margin:0}
  #lang{margin-left:auto;background:#161b22;color:#e6edf3;border:1px solid #30363d;
        border-radius:8px;padding:5px 12px;font-size:12px;cursor:pointer}
  .meta{font-size:12px;color:#8b949e;margin-top:6px}
  #wrap{display:flex;flex-wrap:wrap;gap:24px;padding:20px 24px}
  svg{background:#0d1117;border:1px solid #21262d;border-radius:10px}
  .node text{font-size:11px;fill:#e6edf3}.node .sub{font-size:9px;fill:#9aa7b4}
  .link{stroke:#30475e;stroke-width:1.4}
  table{border-collapse:collapse;font-size:12px;min-width:380px}
  th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #21262d}
  th{color:#8b949e;font-weight:600}
  .tag{font-size:10px;padding:1px 6px;border-radius:10px;background:#21262d}
  .gw{color:#d29922}.rnd{color:#a371f7}
</style></head>
<body>
<header>
  <div class="top"><h1 id="title"></h1><button id="lang"></button></div>
  <div class="meta" id="meta"></div>
</header>
<div id="wrap">
  <svg id="svg" width="460" height="460"></svg>
  <div><table id="tbl"><thead><tr id="thead"></tr></thead><tbody></tbody></table></div>
</div>
<script>
const D=/*__DATA__*/;const SVGNS="http://www.w3.org/2000/svg";
const I18N={
  ja:{title:"🏠 宅内 LAN 機器マップ", cols:["IP","名前","MAC","メーカー推定","I/F"],
      router:"ルーター", randomized:"ランダムMAC", randomizedV:"(ランダム化)", unknown:"(不明)",
      noName:"(名前なし)", measured:"測定", gateway:"GW", devices:"台", activeScan:"アクティブスキャン",
      arpOnly:"ARPキャッシュのみ（-s で全数スキャン）", mdns:"宅内mDNSサービス", toggle:"EN"},
  en:{title:"🏠 Home LAN Device Map", cols:["IP","Name","MAC","Vendor (guess)","I/F"],
      router:"router", randomized:"randomized MAC", randomizedV:"(randomized)", unknown:"(unknown)",
      noName:"(no name)", measured:"Measured", gateway:"gateway", devices:"devices", activeScan:"active scan",
      arpOnly:"ARP cache only (use -s for a full scan)", mdns:"LAN mDNS services", toggle:"日本語"},
};
let LANG=new URLSearchParams(location.search).get("lang")||"ja"; const t=k=>I18N[LANG][k];
const svg=document.getElementById("svg");
const CX=230,CY=230,R=165;
const others=D.devices.filter(d=>!d.is_gateway);
const gw=D.devices.find(d=>d.is_gateway)||{ip:D.gateway,name:"router",mac:"",vendor:""};

function vendorText(d){
  if(d.vendor) return d.vendor;
  return d.random_mac ? t("randomizedV") : t("unknown");
}
function node(x,y,d,center){
  const g=document.createElementNS(SVGNS,"g");g.setAttribute("class","node");
  g.setAttribute("transform",`translate(${x},${y})`);
  const c=document.createElementNS(SVGNS,"circle");
  c.setAttribute("r",center?26:16);c.setAttribute("fill","#161b22");
  c.setAttribute("stroke",center?"#d29922":(d.random_mac?"#a371f7":"#3fb950"));
  c.setAttribute("stroke-width",center?3:2);g.appendChild(c);
  const tx=document.createElementNS(SVGNS,"text");
  tx.setAttribute("text-anchor","middle");tx.setAttribute("y",center?4:3);
  tx.textContent=center?"🛜":(d.ip.split(".").pop());g.appendChild(tx);
  const lbl=document.createElementNS(SVGNS,"text");
  lbl.setAttribute("class","sub");lbl.setAttribute("text-anchor","middle");
  lbl.setAttribute("y",center?40:30);
  lbl.textContent=(d.name||d.ip).slice(0,16);g.appendChild(lbl);
  const tip=document.createElementNS(SVGNS,"title");
  tip.textContent=`${d.ip}\n${d.name||t("noName")}\n${d.mac}\n${vendorText(d)}`;g.appendChild(tip);
  svg.appendChild(g);
}
function draw(){
  while(svg.firstChild) svg.removeChild(svg.firstChild);
  others.forEach((d,i)=>{
    const a=2*Math.PI*i/others.length - Math.PI/2;
    const x=CX+R*Math.cos(a), y=CY+R*Math.sin(a);
    const ln=document.createElementNS(SVGNS,"line");
    ln.setAttribute("x1",CX);ln.setAttribute("y1",CY);
    ln.setAttribute("x2",x);ln.setAttribute("y2",y);ln.setAttribute("class","link");
    svg.appendChild(ln);
    node(x,y,d,false);
  });
  node(CX,CY,gw,true);
}
function table(){
  const head=document.getElementById("thead");head.innerHTML="";
  t("cols").forEach(c=>{const th=document.createElement("th");th.textContent=c;head.appendChild(th);});
  const tb=document.querySelector("#tbl tbody");tb.innerHTML="";
  D.devices.forEach(d=>{
    const tr=document.createElement("tr");
    const flag=d.is_gateway?`<span class="tag gw">${t("router")}</span>`:
               (d.random_mac?`<span class="tag rnd">${t("randomized")}</span>`:'');
    tr.innerHTML=`<td>${d.ip} ${flag}</td><td>${d.name||"—"}</td>`+
      `<td style="font-family:monospace">${d.mac}</td><td>${vendorText(d)}</td><td>${d.iface}</td>`;
    tb.appendChild(tr);
  });
}
function chrome(){
  document.title=t("title");
  document.getElementById("title").textContent=t("title");
  document.getElementById("lang").textContent=t("toggle");
  document.getElementById("meta").innerHTML=
    `${t("measured")}: ${D.time} / ${t("gateway")}: ${D.gateway} / ${D.devices.length} ${t("devices")}`+
    (D.scanned?` / <span style="color:#3fb950">${t("activeScan")}</span>`:
               ` / <span style="color:#8b949e">${t("arpOnly")}</span>`)+
    ((D.services&&D.services.length)?
       `<br><span style="color:#8b949e">${t("mdns")}: ${D.services.join(" ")}</span>`:"");
}
function applyLang(){document.documentElement.lang=LANG;chrome();table();draw();}
document.getElementById("lang").addEventListener("click",()=>{LANG=(LANG==="ja")?"en":"ja";applyLang();});
if(window.self!==window.top){const lb=document.getElementById("lang");if(lb)lb.style.display="none";}
window.addEventListener("message",e=>{if(e.data&&e.data.lang&&e.data.lang!==LANG){LANG=e.data.lang;applyLang();}});
applyLang();
</script>
</body></html>"""


if __name__ == "__main__":
    main()
