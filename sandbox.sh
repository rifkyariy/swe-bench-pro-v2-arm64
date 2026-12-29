#!/bin/bash
# Create the sandbox network and prove nothing gets out of it. Exit 0 = sealed.
# internal: no route out. isolated gateway: the host's own services (SSH, 8100, ...) are unreachable too.
# icc=false: containers cannot reach each other. The only way in is `docker exec` / `docker cp` on the host.
set -uo pipefail
NET=armtrial-sandbox IMG=${SANDBOX_IMAGE:-python:3.12-slim} peer=armtrial-peer-$$
docker network inspect $NET >/dev/null 2>&1 || docker network create --internal --ipv6=false \
  -o com.docker.network.bridge.gateway_mode_ipv4=isolated -o com.docker.network.bridge.enable_icc=false $NET >/dev/null || exit 1
got=$(docker network inspect -f '{{.Internal}} {{.EnableIPv6}} {{index .Options "com.docker.network.bridge.gateway_mode_ipv4"}} {{index .Options "com.docker.network.bridge.enable_icc"}}' $NET)
[ "$got" = "true false isolated false" ] || { echo "network $NET has wrong settings: $got"; exit 1; }

trap 'docker rm -f $peer >/dev/null 2>&1' EXIT
docker run -d --init --name $peer --network $NET --entrypoint python3 "$IMG" -m http.server 9000 >/dev/null || exit 1
docker network connect bridge $peer || exit 1  # second leg, so the control run can reach it
ip_of() { docker inspect -f "{{(index .NetworkSettings.Networks \"$1\").IPAddress}}" $peer; }
PROBE=$(cat <<'P'
import socket, subprocess, sys, threading
def tcp(h, p):
    try: socket.create_connection((h, p), 4).close(); return True
    except OSError: return False
def dns():
    try: socket.getaddrinfo("example.com", 443); return True
    except OSError: return False
lan, peer = sys.argv[1:3]
checks = {"internet by address": lambda: tcp("1.1.1.1", 443), "internet by name (DNS)": dns,
          "the host (docker bridge, SSH)": lambda: tcp("172.17.0.1", 22), "the host (LAN address, SSH)": lambda: tcp(lan, 22),
          "another container": lambda: tcp(peer, 9000)}
res = {}
ts = [threading.Thread(target=lambda k=k, f=f: res.__setitem__(k, f())) for k, f in checks.items()]
[t.start() for t in ts]; [t.join() for t in ts]
s = socket.create_server(("127.0.0.1", 0)); res["itself (localhost)"] = tcp("127.0.0.1", s.getsockname()[1])
res["default route"] = any(l.split()[1] == "00000000" for l in open("/proc/net/route").readlines()[1:])
for k in [*checks, "itself (localhost)", "default route"]: print(f"{k}\t{'yes' if res[k] else 'no'}")
P
)
lan=$(ip -4 route get 1.1.1.1 | grep -oP 'src \K\S+')
probe() { docker run --rm --network "$1" --entrypoint python3 "$IMG" -c "$PROBE" "$lan" "$2" 2>&1; }
sleep 1
control=$(probe bridge "$(ip_of bridge)") sealed=$(probe $NET "$(ip_of $NET)")
paste <(echo "$control") <(echo "$sealed" | cut -f2) | awk -F'\t' '
  BEGIN {printf "%-34s %-14s %s\n", "Can a container reach", "normal Docker", "sandbox"}
  {printf "%-34s %-14s %s\n", $1, $2, $3; n++
   if ($2 != "yes") {print "  control failed: this probe proves nothing"; bad = 1}
   if ($3 != ($1 ~ /localhost/ ? "yes" : "no")) {print "  LEAK or broken"; bad = 1}}
  END {if (n != 7) {print "probe did not run"; bad = 1}; print bad ? "NOT SEALED" : "sealed"; exit bad}'
