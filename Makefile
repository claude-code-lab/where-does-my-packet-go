.PHONY: all map geo devices diagnose monitor open clean help

# Default external targets used by the map/geo commands.
TARGETS ?= 8.8.8.8 1.1.1.1 github.com
PY  := python3 scripts
WEB := web

help:
	@echo "where-does-my-packet-go - make targets"
	@echo "  make all       Generate every visualization into web/"
	@echo "  make map       Layered hop map with loss/jitter      -> web/network-map.html"
	@echo "  make geo       World map of the route                -> web/world-map.html"
	@echo "  make devices   Home LAN device map (active scan)      -> web/devices-map.html"
	@echo "  make diagnose  Auto diagnosis report                  -> web/report.html"
	@echo "  make monitor   Record one monitoring snapshot         -> web/timeline.html"
	@echo "  make open      Open the dashboard (web/index.html)"
	@echo "  make clean     Remove generated files"
	@echo ""
	@echo "  Override targets: make map TARGETS=\"youtube.com 9.9.9.9\""

all: map geo devices diagnose monitor

map:
	$(PY)/netmap.py --quality $(TARGETS) -o $(WEB)/network-map.html

geo:
	$(PY)/geomap.py $(TARGETS) -o $(WEB)/world-map.html

devices:
	$(PY)/devices.py --scan -o $(WEB)/devices-map.html

diagnose:
	$(PY)/diagnose.py -o $(WEB)/report.html

monitor:
	$(PY)/monitor.py --history $(WEB)/history.jsonl -o $(WEB)/timeline.html

open:
	open $(WEB)/index.html 2>/dev/null || xdg-open $(WEB)/index.html

clean:
	rm -f $(WEB)/network-map.html $(WEB)/world-map.html $(WEB)/devices-map.html \
	      $(WEB)/report.html $(WEB)/timeline.html $(WEB)/history.jsonl
	rm -rf scripts/__pycache__
