#!/usr/bin/env bash
set -euo pipefail
if [[ $# -lt 3 || $# -gt 4 || ! $1 =~ ^[a-z0-9][a-z0-9_-]*$ || ! $2 =~ ^[0-9]+$ || ( $# -eq 4 && $4 != --tailscale ) ]]; then
    echo 'Usage: sudo bash install.sh COMPOSE_PROJECT WEB_PORT ADMIN_EMAIL [--tailscale]' >&2
    exit 2
fi
project=$1
port=${2:-18001}
[[ ${#port} -le 5 && $((10#$port)) -ge 1 && $((10#$port)) -le 65535 ]] || { echo 'Invalid port' >&2; exit 2; }
[[ $EUID -eq 0 ]] || { echo 'Run this installer with sudo.' >&2; exit 1; }
read -r _ systemd_version _ < <(systemctl --version)
[[ $systemd_version =~ ^[0-9]+$ && $systemd_version -ge 247 ]] || { echo 'Monitoring requires systemd 247 or newer for private service credentials.' >&2; exit 1; }
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=/var/lib/genova-monitor/$project
bundle=$source_dir/web
if [[ ! -f $bundle/index.html ]]; then
    bundle=$source_dir/../../genova_frontend/dist-monitor
fi
[[ -f $bundle/index.html && -d $bundle/assets ]] || { echo 'Monitoring Web bundle missing. Build it with npm run build:monitor or use the release bundle.' >&2; exit 1; }
tailnet_ip=
if [[ ${4:-} == --tailscale ]]; then
    tailnet_ip=$(tailscale ip -4)
    /usr/bin/python3 -c 'import ipaddress,sys; assert ipaddress.IPv4Address(sys.argv[1]) in ipaddress.IPv4Network("100.64.0.0/10")' "$tailnet_ip"
fi
if ! getent group genova-monitor-web >/dev/null; then
    groupadd --system genova-monitor-web
fi
if ! getent passwd genova-monitor-web >/dev/null; then
    useradd --system --gid genova-monitor-web --no-create-home --shell /usr/sbin/nologin genova-monitor-web
fi
install -d -m 0755 /usr/local/lib/genova-monitor /usr/local/share/genova-monitor /etc/genova-monitor "$root"
install -m 0644 "$source_dir/monitor.py" /usr/local/lib/genova-monitor/monitor.py
install -m 0644 "$source_dir/web.py" /usr/local/lib/genova-monitor/web.py
install -m 0644 "$source_dir/genova-monitor@.service" "$source_dir/genova-monitor-web@.service" /etc/systemd/system/
# Replace only this app's generated static bundle. Retain the previous copy if installation fails.
/usr/bin/python3 - "$bundle" "/usr/local/share/genova-monitor/$project" <<'PY'
import os
from pathlib import Path
import shutil
import sys
import tempfile

source, target = map(Path, sys.argv[1:])
with tempfile.TemporaryDirectory(dir=target.parent) as directory:
    stage = Path(directory) / 'new'
    old = Path(directory) / 'old'
    shutil.copytree(source, stage)
    for path in (stage, *stage.rglob('*')):
        path.chmod(0o755 if path.is_dir() else 0o644)
    if target.exists():
        os.replace(target, old)
    try:
        os.replace(stage, target)
    except OSError:
        if old.exists():
            os.replace(old, target)
        raise
PY
printf 'WEB_URL=http://127.0.0.1:%s/genova/\nTAILNET_IP=%s\n' "$port" "$tailnet_ip" > "/etc/genova-monitor/$project.env"
chmod 0600 "/etc/genova-monitor/$project.env"
/usr/bin/python3 /usr/local/lib/genova-monitor/monitor.py --root "$root" --project "$project" --prepare --web-group genova-monitor-web
/usr/bin/python3 /usr/local/lib/genova-monitor/web.py --root "$root" --create-account "$3" --owner-uid "${SUDO_UID:-0}" --owner-gid "${SUDO_GID:-0}"
systemctl daemon-reload
systemctl enable "genova-monitor@$project.service" "genova-monitor-web@$project.service"
systemctl restart "genova-monitor@$project.service" "genova-monitor-web@$project.service"
echo "Monitoring installed: GENOVA_MONITOR_ROOT=$root"
echo 'Local monitoring website: http://localhost:18002'
if [[ -n $tailnet_ip ]]; then echo "Tailscale monitoring website: http://$tailnet_ip:18002"; fi
echo 'Apply compose.monitoring.yml using the same Compose project name and existing environment.'
