#!/bin/bash
# Install Trading AI on an Ubuntu server. Run: sudo bash setup_server.sh YOUR_DASHBOARD_PASSWORD
set -e
PASS="$1"
if [ -z "$PASS" ]; then echo "Usage: sudo bash setup_server.sh YOUR_PASSWORD"; exit 1; fi
SRC="$(cd "$(dirname "$0")" && pwd)"
DIR=/opt/trading-ai
echo "[1/6] Copying bot files to $DIR ..."
mkdir -p $DIR && cp -r "$SRC"/. $DIR/
cd $DIR
rm -f state.tmp server.log
echo "[2/6] Adding swap memory (1 GB) ..."
if ! swapon --show | grep -q swapfile; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q /swapfile /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
echo "[3/6] Installing Python ..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq python3-venv python3-pip ufw curl >/dev/null
echo "[4/6] Installing bot packages ..."
python3 -m venv venv && ./venv/bin/pip install -q -r requirements.txt
[ -f results.json ] || (./venv/bin/python data.py && ./venv/bin/python backtest.py)
echo "[5/6] Creating the system service ..."
cat > /etc/systemd/system/trading-ai.service <<UNIT
[Unit]
Description=Trading AI paper bot
After=network-online.target
Wants=network-online.target
[Service]
WorkingDirectory=$DIR
Environment=HOST=0.0.0.0 PORT=5000 DASH_PASSWORD=$PASS
ExecStart=$DIR/venv/bin/python app.py
# restart automatically only after a crash; "Stop bot" in the dashboard really stops it
Restart=on-failure
RestartSec=5
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable --now trading-ai
systemctl restart trading-ai
echo "[6/6] Opening the firewall ..."
ufw allow OpenSSH >/dev/null; ufw allow 5000/tcp >/dev/null; ufw --force enable >/dev/null
sleep 3
IP=$(curl -s -4 https://api.ipify.org || hostname -I | cut -d' ' -f1)
echo ""
echo "=========================================="
if systemctl is-active --quiet trading-ai; then echo " Trading AI is RUNNING 24/7."; else echo " WARNING: the bot is not running. Check: journalctl -u trading-ai -n 50"; fi
echo " Dashboard : http://$IP:5000"
echo " Login     : any username, password: $PASS"
echo ""
echo " Useful commands:"
echo "   systemctl status trading-ai     (check status)"
echo "   systemctl start trading-ai      (start again after stopping)"
echo "   systemctl stop trading-ai       (stop)"
echo "=========================================="
