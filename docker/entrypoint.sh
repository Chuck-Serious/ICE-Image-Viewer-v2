#!/bin/sh
# Container-Entrypoint: Start-Gate + uvicorn (TB-1, ADR-0008)
# ADR-0006/0008: "Media-Verzeichnis enthält Daten, sonst startet der Container nicht."
set -eu

log() {
    echo "[entrypoint] $(date '+%Y-%m-%d %H:%M:%S') $*"
}

log "Prestart-Check: pruefe Medienverzeichnis '${MEDIA_PATH:-/app/images}' ..."

# Das Gate ist die getestete Funktion app.media_check.start_gate
if python3 -c "
import logging, sys
logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
from app.config import load_config
from app.media_check import start_gate
cfg = load_config()
if start_gate(cfg.media_path):
    logging.info('Start-Gate bestanden: %s enthaelt Daten.', cfg.media_path)
    sys.exit(0)
logging.error('START ABGEBROCHEN: Medienverzeichnis %s ist leer oder fehlt. Mount ueberpruefen (Bind-Mount/LUKS-Reihenfolge im Dev-System)!', cfg.media_path)
sys.exit(1)
"; then
    log "Gate bestanden – starte uvicorn."
else
    log "FEHLER: Start-Gate nicht bestanden. Container wird nicht gestartet."
    exit 1
fi

# CMD ausfuehren, dabei PID 1 Signale weiterreichen
exec "$@"
