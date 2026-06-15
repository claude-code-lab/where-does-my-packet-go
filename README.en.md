# where-does-my-packet-go 🛰️

[Japanese](README.md)

Visualize the path from your home network to the outside world — and only what you are authorized to see.

> Run a traceroute from your machine, classify every hop (your LAN → upstream → ISP → destination),
> and render it as self-contained, offline-openable HTML. Anything outside your control — the
> upstream/shared building network, other tenants' devices, non-responding hops — is shown as a
> dashed **❓ node with the reason it cannot be inspected**, and is never scanned.

Each generated page shows **Japanese by default** and has a **JP/EN toggle** in the header.

---

## Scope & ethics

This toolkit only measures **what you administer or what naturally lies on your own route out**:

- ✅ This machine, your home LAN (`192.168.x.x`), and the hops your packets traverse to reach a target.
- ⚠️ The upstream (e.g. a shared apartment network behind a second NAT) is drawn as a **single hop**, labelled "out of your control".
- 🚫 The breadth beyond that — other tenants' devices — is **never enumerated**. It appears as a `❓` node explaining that scanning third-party hosts is out of scope. If you need the full topology, ask your building manager / ISP.

Active host discovery (`devices.py --scan`) is limited to **your own /24 subnet**.

---

## Requirements

- Python 3.6+ (standard library only)
- macOS (uses `traceroute`, `ping`, `arp`, `route`, `ipconfig`, `scutil`, `dns-sd`)
- The world map (`geomap.py`) and IP geolocation require an internet connection; only **public** IPs are sent to the geolocation API, never internal ones.

---

## Quick start

```bash
git clone https://github.com/claude-code-lab/where-does-my-packet-go
cd where-does-my-packet-go

make all     # Generate every visualization into web/
make open    # Open the dashboard (web/index.html) with tabs for all maps
```

Or run any tool individually (see below).

---

## Layout

```
scripts/   the five measurement scripts
web/       index.html (the dashboard) + generated HTML (gitignored)
Makefile   generate / open commands
```

## The five tools

| Tool | Output | What it shows |
|------|--------|---------------|
| `scripts/netmap.py` | `web/network-map.html` | Layered hop map: this machine → LAN → upstream → ISP → destination. `-q` adds per-hop **loss / jitter**. |
| `scripts/geomap.py` | `web/world-map.html` | The route plotted on a **world map** (Leaflet), one polyline per target. |
| `scripts/devices.py` | `web/devices-map.html` | Home LAN **device inventory** + star diagram. `-s` actively sweeps your own /24 and adds mDNS info. |
| `scripts/diagnose.py` | `web/report.html` | **Auto diagnosis**: double-NAT, NAT type, port-forward viability, path MTU, DNS resolver, IPv6. |
| `scripts/monitor.py` | `web/timeline.html` | **Continuous monitoring**: records snapshots and flags route changes, latency spikes, public-IP changes, new devices. |
| `web/index.html` | — | Dashboard that ties all of the above together with tabs. |

### Examples

```bash
python3 scripts/netmap.py --quality 8.8.8.8 github.com   # layered map with loss/jitter
python3 scripts/geomap.py 1.1.1.1 youtube.com            # world map for chosen targets
python3 scripts/devices.py --scan                        # full LAN sweep + device names
python3 scripts/diagnose.py                              # diagnosis report
python3 scripts/monitor.py                               # append one monitoring snapshot
```

### Continuous monitoring

`monitor.py` appends one snapshot to `history.jsonl` per run and regenerates `timeline.html`.
Combine it with a scheduler to keep watch, e.g. in Claude Code:

```
/loop 5m python3 scripts/monitor.py        # every 5 minutes
```

---

## How hops are classified

| Layer | Meaning | Scope |
|-------|---------|-------|
| this machine | your computer | ✅ yours |
| home LAN | your subnet (`192.168.x.x`) | ✅ yours |
| upstream / shared | private hop outside your subnet (e.g. building NAT) | ⚠️ out of control |
| ISP CGNAT | carrier-grade NAT (`100.64/10`) | ⚠️ out of control |
| ISP / transit | public transit hops | ⚠️ out of control |
| destination | the target server | — |
| ❓ non-visible | non-responding hops or third-party breadth | 🚫 not scanned |

---

*Made with [Claude Code](https://claude.ai/code) (Claude Opus 4.8)*
