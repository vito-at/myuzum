#!/bin/sh
# Однократная установка автообновления (systemd-таймер раз в 2 минуты). Запускать от root.
set -eu
chmod +x /opt/myuzum/deploy/autodeploy.sh
cat >/etc/systemd/system/myuzum-autodeploy.service <<'UNIT'
[Unit]
Description=Pixelon myuzum: автообновление из git
After=docker.service network-online.target

[Service]
Type=oneshot
ExecStart=/opt/myuzum/deploy/autodeploy.sh
TimeoutStartSec=1800
UNIT
cat >/etc/systemd/system/myuzum-autodeploy.timer <<'UNIT'
[Unit]
Description=Pixelon myuzum: проверка обновлений раз в 2 минуты

[Timer]
OnBootSec=2min
OnUnitActiveSec=2min

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now myuzum-autodeploy.timer
echo "Автообновление включено. Журнал: tail -f /var/log/myuzum-deploy.log"
