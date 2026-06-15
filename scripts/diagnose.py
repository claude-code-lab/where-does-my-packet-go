#!/usr/bin/env python3
"""
diagnose.py - Auto-diagnose your home network and write the findings as an
HTML report (bilingual: Japanese by default, with a JP/EN toggle).

What it checks (only your own scope / on-path information; never third-party scans):
  - local / public IP, default gateway
  - double-NAT detection (is hop 2 of the route private?)
  - NAT type estimate (hint for gaming, etc.)
  - whether inbound port forwarding is viable
  - path MTU (DF-ping binary search)
  - active DNS resolvers
  - IPv6 availability

Usage:
    python3 diagnose.py
    python3 diagnose.py -o report.html
"""
import argparse
import ipaddress
import json
import re
import subprocess
import sys
import urllib.request
from datetime import datetime


def sh(cmd, timeout=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def local_ip_and_gw():
    out = sh(["route", "-n", "get", "default"])
    gw = (re.search(r"gateway:\s*([\d.]+)", out) or [None, None])[1]
    iface = (re.search(r"interface:\s*(\S+)", out) or [None, None])[1]
    lip = sh(["ipconfig", "getifaddr", iface]).strip() if iface else ""
    return lip, gw, iface


def public_ip():
    for url in ("https://api.ipify.org", "http://ip-api.com/line?fields=query"):
        try:
            with urllib.request.urlopen(url, timeout=6) as r:
                ip = r.read().decode().strip().splitlines()[0]
                if re.match(r"^[\d.]+$", ip):
                    return ip
        except Exception:
            continue
    return None


def second_hop():
    """Return the IP of route hop 2 (used to detect double NAT)."""
    out = sh(["/usr/sbin/traceroute", "-n", "-w", "2", "-q", "1", "-m", "4", "8.8.8.8"],
             timeout=30)
    hops = re.findall(r"^\s*(\d+)\s+([\d.]+)", out, re.M)
    by_n = {int(n): ip for n, ip in hops}
    return by_n.get(2)


def path_mtu(target="1.1.1.1"):
    """Find the path MTU (bytes) via a DF-ping binary search. None on failure."""
    def ok(payload):
        out = sh(["ping", "-c", "1", "-D", "-s", str(payload), "-t", "2", target], timeout=6)
        return "1 packets received" in out or "1 received" in out
    if not ok(1200):           # destination not reachable at all
        return None
    lo, hi = 1200, 1472        # payload range (IP total is +28 bytes)
    if ok(hi):
        return hi + 28
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return lo + 28


def dns_resolvers():
    out = sh(["scutil", "--dns"])
    return sorted(set(re.findall(r"nameserver\[\d+\] : ([\d.a-fA-F:]+)", out)))


def ipv6_status():
    out = sh(["route", "-n", "get", "-inet6", "default"])
    has_route = "gateway:" in out
    reach = False
    if has_route:
        r = sh(["ping6", "-c", "1", "2606:4700:4700::1111"], timeout=6)
        reach = "1 packets received" in r or "1 received" in r
    return has_route, reach


def is_private(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except Exception:
        return False


def B(ja, en):
    """Build a bilingual string object."""
    return {"ja": ja, "en": en}


def diagnose():
    print("  -> basics ...", file=sys.stderr)
    lip, gw, iface = local_ip_and_gw()
    pub = public_ip()
    print("  -> route hop 2 (double-NAT check) ...", file=sys.stderr)
    h2 = second_hop()
    print("  -> path MTU ...", file=sys.stderr)
    mtu = path_mtu()
    dns = dns_resolvers()
    print("  -> IPv6 ...", file=sys.stderr)
    v6_route, v6_reach = ipv6_status()

    double_nat = bool(h2 and is_private(h2))
    findings = []  # (level, title{ja,en}, detail{ja,en})

    # Double NAT.
    if double_nat:
        findings.append(("warn",
            B("二重NATを検出", "Double NAT detected"),
            B(f"あなたのルーター（{gw}）の外側にも私設網があり、2ホップ目が {h2}（プライベート）でした。"
              "建物共用ネットの内側にいる構成です。",
              f"There is another private network outside your router ({gw}): hop 2 was {h2} "
              "(private). You sit inside a shared building network.")))
    else:
        findings.append(("ok",
            B("二重NATなし", "No double NAT"),
            B("ルーターの外側はすぐ公開ネットワークに出ています。",
              "Your router connects straight to the public network.")))

    # NAT type estimate.
    if double_nat:
        findings.append(("warn",
            B("NATタイプ: 厳格（Type D）の可能性", "NAT type: likely strict (Type D)"),
            B("二重NATのため、ゲーム機やアプリでNATタイプが厳格と判定されやすく、P2P接続・マッチングに"
              "支障が出ることがあります（推定値）。",
              "Because of the double NAT, consoles and apps tend to report a strict NAT type, which "
              "can hurt P2P connections and matchmaking (this is an estimate).")))
    else:
        findings.append(("info",
            B("NATタイプ", "NAT type"),
            B("単段NAT。UPnPが有効なら多くのアプリで開放/中程度になります（推定値）。",
              "Single-stage NAT. With UPnP enabled, most apps see open/moderate (estimate).")))

    # Port-forwarding viability.
    if double_nat:
        findings.append(("warn",
            B("外部からのポート開放は不可の見込み", "Inbound port forwarding likely won't work"),
            B("自分のルーターでポート転送を設定しても、上流（建物側）のNATで止まるため、インターネット側から"
              "自宅サーバー/VPNを直接公開するのは困難です。",
              "Even if you set up port forwarding on your own router, the upstream (building) NAT will "
              "block it, so directly publishing a home server/VPN to the internet is hard.")))
    else:
        findings.append(("ok",
            B("ポート開放は可能な見込み", "Port forwarding should work"),
            B("ルーターでポート転送を設定すれば外部公開できる構成です。",
              "With forwarding configured on your router, you can publish services externally.")))

    # MTU.
    if mtu is None:
        findings.append(("info",
            B("パスMTU: 測定不可", "Path MTU: not measurable"),
            B("テスト宛先がDF pingに応答しませんでした。",
              "The test destination did not answer DF pings.")))
    elif mtu < 1500:
        findings.append(("warn",
            B(f"パスMTUが縮小: {mtu} バイト", f"Path MTU reduced: {mtu} bytes"),
            B(f"標準1500より小さい{mtu}Bでした。PPPoEやトンネル/カプセル化が原因のことが多く、一部サイトで"
              "遅い・固まる場合はルーターのMTUを合わせると改善することがあります。",
              f"Smaller than the standard 1500 ({mtu}B). Often caused by PPPoE or tunneling/encapsulation; "
              "if some sites are slow or stall, matching the router MTU can help.")))
    else:
        findings.append(("ok",
            B(f"パスMTU: {mtu} バイト", f"Path MTU: {mtu} bytes"),
            B("標準的な1500で通っています。", "Passing at the standard 1500.")))

    # DNS.
    if dns:
        note = "（ルーター転送）" if gw in dns else ""
        note_en = " (router forwarding)" if gw in dns else ""
        findings.append(("info",
            B("DNSリゾルバ", "DNS resolvers"),
            B("使用中: " + ", ".join(dns) + note,
              "In use: " + ", ".join(dns) + note_en)))

    # IPv6.
    if v6_route and v6_reach:
        findings.append(("ok",
            B("IPv6 利用可", "IPv6 available"),
            B("IPv6のデフォルト経路があり、外部IPv6に到達できました。",
              "There is an IPv6 default route and external IPv6 was reachable.")))
    else:
        findings.append(("warn",
            B("IPv6 未提供", "No IPv6"),
            B("IPv6のデフォルト経路が無く、外部IPv6に到達できませんでした。IPv4のみの接続です"
              "（IPv6対応サービスで不利になる場合あり）。",
              "No IPv6 default route and external IPv6 was unreachable. IPv4-only connection "
              "(can be a disadvantage with IPv6-only services).")))

    meta = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "local_ip": lip, "gateway": gw, "iface": iface, "public_ip": pub,
        "hop2": h2, "double_nat": double_nat, "mtu": mtu, "dns": dns,
        "ipv6": v6_route and v6_reach,
    }
    return meta, findings


def render(meta, findings):
    data = json.dumps({"meta": meta, "findings": [
        {"level": l, "title": t, "detail": d} for l, t, d in findings]}, ensure_ascii=False)
    return TEMPLATE.replace("/*__DATA__*/", data)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ネットワーク自動診断レポート</title>
<style>
  :root{color-scheme:dark}
  body{margin:0;font-family:-apple-system,"Hiragino Sans","Segoe UI",sans-serif;background:#0d1117;color:#e6edf3}
  header{padding:16px 24px;border-bottom:1px solid #21262d}
  .top{display:flex;align-items:center;gap:12px}
  h1{font-size:18px;margin:0}
  #lang{margin-left:auto;background:#161b22;color:#e6edf3;border:1px solid #30363d;
        border-radius:8px;padding:5px 12px;font-size:12px;cursor:pointer}
  .meta{font-size:12px;color:#8b949e;margin-top:6px}
  main{padding:18px 24px;max-width:820px}
  .card{display:flex;gap:12px;background:#161b22;border:1px solid #21262d;
        border-left-width:4px;border-radius:8px;padding:12px 14px;margin-bottom:10px}
  .card h3{margin:0 0 4px;font-size:14px}.card p{margin:0;font-size:13px;color:#c9d1d9;line-height:1.6}
  .ico{font-size:18px}
  .ok{border-left-color:#3fb950}.warn{border-left-color:#d29922}.info{border-left-color:#58a6ff}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:8px;margin-bottom:16px}
  .kv{background:#161b22;border:1px solid #21262d;border-radius:6px;padding:8px 10px;font-size:12px}
  .kv b{color:#8b949e;display:block;font-weight:600;margin-bottom:2px}
</style></head>
<body>
<header>
  <div class="top"><h1 id="title"></h1><button id="lang"></button></div>
  <div class="meta" id="meta"></div>
</header>
<main>
  <div class="grid" id="kv"></div>
  <div id="cards"></div>
</main>
<script>
const D=/*__DATA__*/;const ICON={ok:"✅",warn:"⚠️",info:"ℹ️"};const m=D.meta;
const I18N={
  ja:{title:"🩺 ネットワーク自動診断レポート", measured:"測定", toggle:"EN", yes:"はい", no:"いいえ",
      avail:"利用可", none:"なし",
      kv:[["ローカルIP","local_ip"],["ゲートウェイ","gateway"],["公開IP","public_ip"],["2ホップ目","hop2"],
          ["二重NAT","double_nat"],["パスMTU","mtu"],["IPv6","ipv6"],["DNS","dns"]]},
  en:{title:"🩺 Network Diagnosis Report", measured:"Measured", toggle:"日本語", yes:"yes", no:"no",
      avail:"available", none:"none",
      kv:[["Local IP","local_ip"],["Gateway","gateway"],["Public IP","public_ip"],["Hop 2","hop2"],
          ["Double NAT","double_nat"],["Path MTU","mtu"],["IPv6","ipv6"],["DNS","dns"]]},
};
let LANG=new URLSearchParams(location.search).get("lang")||"ja"; const t=k=>I18N[LANG][k];
function val(key){
  if(key==="double_nat") return m.double_nat?t("yes"):t("no");
  if(key==="ipv6") return m.ipv6?t("avail"):t("none");
  if(key==="mtu") return m.mtu?m.mtu+"B":"-";
  if(key==="dns") return (m.dns||[]).join(", ")||"-";
  return m[key]||"-";
}
function render(){
  document.title=t("title");
  document.getElementById("title").textContent=t("title");
  document.getElementById("lang").textContent=t("toggle");
  document.getElementById("meta").textContent=`${t("measured")}: ${m.time}`;
  const kv=document.getElementById("kv");kv.innerHTML="";
  t("kv").forEach(([label,key])=>{
    const d=document.createElement("div");d.className="kv";
    d.innerHTML=`<b>${label}</b>${val(key)}`;kv.appendChild(d);
  });
  const cards=document.getElementById("cards");cards.innerHTML="";
  D.findings.forEach(f=>{
    const c=document.createElement("div");c.className="card "+f.level;
    c.innerHTML=`<div class="ico">${ICON[f.level]}</div>`+
      `<div><h3>${f.title[LANG]}</h3><p>${f.detail[LANG]}</p></div>`;
    cards.appendChild(c);
  });
}
function applyLang(){document.documentElement.lang=LANG;render();}
document.getElementById("lang").addEventListener("click",()=>{LANG=(LANG==="ja")?"en":"ja";applyLang();});
if(window.self!==window.top){const lb=document.getElementById("lang");if(lb)lb.style.display="none";}
window.addEventListener("message",e=>{if(e.data&&e.data.lang&&e.data.lang!==LANG){LANG=e.data.lang;applyLang();}});
applyLang();
</script>
</body></html>"""


def main():
    ap = argparse.ArgumentParser(description="Network auto-diagnosis report")
    ap.add_argument("-o", "--output", default="report.html")
    args = ap.parse_args()
    meta, findings = diagnose()
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(render(meta, findings))
    print(f"Done: {args.output}  ({len(findings)} findings)", file=sys.stderr)


if __name__ == "__main__":
    main()
