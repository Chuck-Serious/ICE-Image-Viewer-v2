#!/bin/bash
# Misst waehrend des Click-Tests: load, Netz-Delta ( Gateway-Interface ),
# etablierte Verbindungen auf :8000, WAL-Groesse. Alle 2s eine Zeile CSV.
ETH=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev"){print $(i+1); exit}}')
echo "Zeit;load1;rx_KB_kumuliert;tx_KB_kumuliert;established_8000;wal_kb"
RX0=$(cat /sys/class/net/$ETH/statistics/rx_bytes)
TX0=$(cat /sys/class/net/$ETH/statistics/tx_bytes)
START=$SECONDS
while [ $(( SECONDS - START )) -lt 300 ]; do
  RX=$(cat /sys/class/net/$ETH/statistics/rx_bytes)
  TX=$(cat /sys/class/net/$ETH/statistics/tx_bytes)
  DRX=$(( (RX-RX0)/1024 ))
  DTX=$(( (TX-TX0)/1024 ))
  EST=$(ss -tn state established "( sport = :8000 )" 2>/dev/null | tail -n+2 | wc -l)
  W=$(stat -c%s "$HOME/ice-viewer-dev/viewer.sqlite3-wal" 2>/dev/null || echo 0)
  echo "$(date +%H:%M:%S);$(cut -d' ' -f1 /proc/loadavg);$DRX;$DTX;$EST;$W"
  sleep 2
done
