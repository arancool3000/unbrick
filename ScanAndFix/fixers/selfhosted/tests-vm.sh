#!/bin/bash
# Break a test server for real, run the self-hosted fixer, check it fixed it, check undo puts it back.
#   sudo bash tests-vm.sh [part ...]     parts: web tls containers compose disk sqlite mariadb postgres git clock dns cron proxy tunnel scan
# Needs (Debian/Ubuntu): nginx apache2 sqlite3 docker.io docker-compose-v2 postgresql mariadb-server certbot cron
# ONLY run this in a throw-away VM: it breaks services on purpose.
set -u
SRC=$(cd "$(dirname "$0")" && pwd)
STK=/root/sh-fakestick; T=$STK/ScanAndFix/fixers/selfhosted
rm -rf "$STK"; mkdir -p "$T" "$STK/Quarantine"; cp "$SRC"/*.py "$T/"
export UNBRICK_SH_WAITF=0.4 UNBRICK_SH_HEALTHY_SECS=5
PASS=0; FAIL=0; OUT=/root/sh-out.txt
ok()   { PASS=$((PASS+1)); echo "  pass: $*"; }
bad()  { FAIL=$((FAIL+1)); echo "  FAIL: $*"; }
fix()  { python3 "$T/selfhosted.py" --stick "$STK" "$@" >"$OUT" 2>&1; sed 's/^/    | /' "$OUT"
         grep -q -E 'Traceback|File "/' "$OUT" && bad "raw error text leaked"; return 0; }
has()  { grep -q -E "$1" "$OUT" && ok "$2" || bad "$2"; }
undo() { python3 "$T/selfhosted.py" --stick "$STK" undo >"$OUT" 2>&1; sed 's/^/    | /' "$OUT"; }
want() { case " ${PARTS} " in *" $1 "*) echo; echo "== $1"; return 0;; esac; return 1; }
PARTS=${*:-web tls containers compose disk sqlite mariadb postgres git clock dns cron proxy tunnel scan}

# ---------------------------------------------------------------- web
if want web; then
  sed -i 's/^Listen 80$/Listen 8080/' /etc/apache2/ports.conf; sed -i 's/<VirtualHost \*:80>/<VirtualHost *:8080>/' /etc/apache2/sites-available/000-default.conf
  systemctl restart apache2 nginx
  mkdir -p /var/www/shop; echo shop > /var/www/shop/index.html
  printf 'server {\n  listen 8081;\n  root /var/www/shop;\n}\n' > /etc/nginx/sites-available/shop
  ln -sf ../sites-available/shop /etc/nginx/sites-enabled/shop
  systemctl reload nginx
  fix --only web                              # healthy: takes the last-known-good snapshot
  has "nginx: configuration is valid" "healthy nginx is reported fine"
  # a bad deploy: one site's file gets a typo, then nginx is restarted and goes down
  printf 'server {\n  listen 8081;\n  root /var/www/shop;\n  bogus_directive on;\n}\n' > /etc/nginx/sites-available/shop
  systemctl restart nginx 2>/dev/null
  systemctl is-active -q nginx && bad "nginx should be down now" || ok "nginx is down after the bad deploy"
  fix --only web
  has "FIXED: nginx: .*sites-available/shop had an error; put back the copy Unbrick saved" "nginx: rolled back only the broken file"
  nginx -t 2>/dev/null && ok "nginx -t passes" || bad "nginx -t still fails"
  systemctl is-active -q nginx && ok "nginx running again" || bad "nginx not running"
  curl -s localhost:8081 | grep -q shop && ok "site answers" || bad "site doesn't answer"
  ls "$STK"/Quarantine/*/etc/nginx/sites-available/shop.broken >/dev/null 2>&1 && ok "broken version kept for comparing" || bad "broken copy not kept"
  undo; grep -q bogus_directive /etc/nginx/sites-available/shop && ok "undo put the (broken) deployed file back" || bad "undo didn't restore"
  fix --only web >/dev/null; nginx -t 2>/dev/null && ok "fixed again" || bad "refix failed"
  # a new broken site with no earlier copy anywhere: only that site is switched off
  printf 'server {\n  listen 8082;\n  rooot /var/www/blog;\n}\n' > /etc/nginx/sites-available/blog
  ln -sf ../sites-available/blog /etc/nginx/sites-enabled/blog
  fix --only web                              # nginx still runs with its earlier settings: hands off
  has "was left alone" "a web server that still works is not touched"
  systemctl restart nginx 2>/dev/null         # now it is really down
  fix --only web
  has "switched off /etc/nginx/sites-enabled/blog" "site with no history is switched off, the rest keep working"
  [ ! -e /etc/nginx/sites-enabled/blog ] && [ -e /etc/nginx/sites-available/blog ] && ok "only the link was moved (file kept)" || bad "blog link state wrong"
  nginx -t 2>/dev/null && systemctl is-active -q nginx && ok "nginx valid and running" || bad "nginx not ok"
  grep -q "sites-enabled/blog" "$STK"/Quarantine/*/RESTORE.txt && ok "restore log names it" || bad "no restore log line"
  undo; [ -L /etc/nginx/sites-enabled/blog ] && ok "undo re-enabled the blog site" || bad "undo didn't put the link back"
  mv /etc/nginx/sites-enabled/blog /root/blog.link.disabled; systemctl reload nginx
  # Apache, with an editor's backup file as the only earlier copy
  rm -rf /var/lib/unbrick-selfhosted/snapshots/apache
  cp /etc/apache2/sites-available/000-default.conf /etc/apache2/sites-available/000-default.conf.bak
  sed -i 's/DocumentRoot/DocumentRooot/' /etc/apache2/sites-available/000-default.conf
  systemctl restart apache2 2>/dev/null
  fix --only web
  has "FIXED: Apache: .*000-default.conf had an error; put back the backup copy 000-default.conf.bak" "apache: rolled back from .bak"
  systemctl is-active -q apache2 && ok "apache running again" || bad "apache not running"
fi

# ---------------------------------------------------------------- tls
if want tls; then
  d=/etc/letsencrypt/live/test.example; mkdir -p $d /etc/letsencrypt/renewal /etc/letsencrypt/archive/test.example
  openssl req -x509 -newkey rsa:2048 -nodes -days 3 -subj /CN=test.example -keyout /etc/letsencrypt/archive/test.example/privkey1.pem \
    -out /etc/letsencrypt/archive/test.example/cert1.pem 2>/dev/null
  ln -sf ../../archive/test.example/cert1.pem $d/cert.pem; ln -sf ../../archive/test.example/privkey1.pem $d/privkey.pem
  ln -sf ../../archive/test.example/cert1.pem $d/fullchain.pem; ln -sf ../../archive/test.example/cert1.pem $d/chain.pem
  printf 'version = 2.9.0\narchive_dir = /etc/letsencrypt/archive/test.example\ncert = %s/cert.pem\nprivkey = %s/privkey.pem\nchain = %s/chain.pem\nfullchain = %s/fullchain.pem\n[renewalparams]\nauthenticator = standalone\nserver = https://acme-staging-v02.api.letsencrypt.org/directory\n' $d $d $d $d > /etc/letsencrypt/renewal/test.example.conf
  systemctl disable --now certbot.timer 2>/dev/null
  python3 "$T/selfhosted.py" undo --list >/dev/null      # (earlier parts' runs stay undoable; this part undoes only its own)
  fix --only tls
  has "FIXED: Certificates: automatic renewal was off" "certbot timer switched back on"
  systemctl is-active -q certbot.timer && ok "certbot.timer active" || bad "certbot.timer not active"
  has "test.example .*expires in [0-9] day" "soon-expiring certificate found"
  has "renewing it failed: (certbot says: |[A-Z])" "failed renewal explained in plain words"
  undo; systemctl is-enabled -q certbot.timer && bad "undo left the timer on" || ok "undo switched the timer off again"
  systemctl enable --now certbot.timer 2>/dev/null
  rm -rf /etc/letsencrypt/live/test.example /etc/letsencrypt/renewal/test.example.conf /etc/letsencrypt/archive/test.example
fi

# ---------------------------------------------------------------- containers (restart loop + image rollback)
if want containers; then
  docker pull -q busybox:1.36 >/dev/null 2>&1
  B=/root/sh-build; rm -rf $B; mkdir -p $B/v1 $B/v2 /srv/stack
  printf 'FROM busybox:1.36\nCMD ["sh","-c","echo ready; sleep 3600"]\n' > $B/v1/Dockerfile
  printf 'FROM busybox:1.36\nCMD ["sh","-c","echo Error: DATABASE_URL is not set; exit 1"]\n' > $B/v2/Dockerfile
  docker build -q -t shtest/app:latest $B/v1 >/dev/null
  printf 'services:\n  app:\n    image: shtest/app:latest\n    restart: always\n  side:\n    image: busybox:1.36\n    command: sleep 3600\n' > /srv/stack/compose.yaml
  (cd /srv/stack && docker compose up -d >/dev/null 2>&1)
  sleep 7; fix --only containers >/dev/null     # remembers the healthy image
  docker build -q -t shtest/app:latest $B/v2 >/dev/null     # the bad update
  (cd /srv/stack && docker compose up -d >/dev/null 2>&1); sleep 12
  docker inspect -f '{{.State.Restarting}} {{.RestartCount}}' stack-app-1
  fix --only containers
  has "keeps crashing and restarting" "restart loop detected"
  has "a setting it needs is missing" "crash reason in plain English"
  has "FIXED: Containers: stack-app-1 crashed on its new image; it is back on" "rolled back to the previous image"
  [ "$(docker inspect -f '{{.State.Running}}' stack-app-1)" = true ] && ok "app container running" || bad "app container not running"
  docker image ls shtest/app | grep -q unbrick-crashing && ok "new image kept under a name" || bad "new image not kept"
  undo; sleep 8
  docker logs --tail 1 stack-app-1 2>&1 | grep -q "DATABASE_URL" && ok "undo put it back on the new image" || bad "undo didn't restore the image"
  (cd /srv/stack && docker compose down >/dev/null 2>&1)
fi

# ---------------------------------------------------------------- compose half up
if want compose; then
  mkdir -p /srv/half; rm -f /srv/half/data/ok
  printf 'services:\n  web:\n    image: busybox:1.36\n    command: sleep 3600\n  worker:\n    image: busybox:1.36\n    command: ["sh","-c","test -f /data/ok || { touch /data/ok; exit 3; }; sleep 3600"]\n    volumes: ["./data:/data"]\n' > /srv/half/compose.yaml
  (cd /srv/half && docker compose up -d >/dev/null 2>&1); sleep 4
  fix --only containers
  has "half is only half up" "half-up stack detected"
  has "FIXED: Compose stacks: half was half up; every container is running now" "stack brought fully up"
  (cd /srv/half && docker compose down >/dev/null 2>&1)
fi

# ---------------------------------------------------------------- disk full
if want disk; then
  mkdir -p /var/log/shfull; umount /var/log/shfull 2>/dev/null
  truncate -s 400M /root/shfull.img; mkfs.ext4 -q -F /root/shfull.img; mount -o loop /root/shfull.img /var/log/shfull
  python3 -c "
import random
w=['GET','/api/items','200','user','login','ok','timeout','retry','worker','queue']
with open('/var/log/shfull/app.log','w') as f:
    for i in range(2700000): f.write('2026-12-20 12:00:%02d %s %s %d\n'%(i%60,random.choice(w),random.choice(w),i))
"
  cp /var/log/shfull/app.log /var/log/shfull/app.log.1
  head -c 20M /dev/urandom > /var/log/shfull/data.db       # looks like a database: must never be touched
  python3 -c "
import os,time
f=open('/var/log/shfull/held.log','wb'); f.write(b'x'*120*2**20); f.flush(); os.unlink('/var/log/shfull/held.log'); time.sleep(900)" &
  HP=$!; sleep 3
  df -h /var/log/shfull | tail -1
  sha=$(sha256sum /var/log/shfull/data.db)
  fix --only disk
  has "/var/log/shfull is [0-9]+% full" "full disk found"
  has "FIXED: Disk space: /var/log/shfull/app.log .* now compressed in Quarantine; the program keeps writing" "live log rotated into Quarantine"
  has "FIXED: Disk space: /var/log/shfull/app.log.1 .* now compressed" "old rotated log moved into Quarantine"
  [ "$(sha256sum /var/log/shfull/data.db)" = "$sha" ] && ok "database-looking file untouched" || bad "database file changed"
  [ -e /var/log/shfull/app.log ] && [ ! -s /var/log/shfull/app.log ] && ok "app.log still there, empty" || bad "app.log state wrong"
  has "python3 still holds 120 MB of already-deleted files" "deleted-but-open file found"
  kill $HP 2>/dev/null
  df -h /var/log/shfull | tail -1
  undo; [ "$(wc -l < /var/log/shfull/app.log)" -ge 2700000 ] && [ -e /var/log/shfull/app.log.1 ] && ok "undo put both logs back" || bad "undo of logs failed"
  umount /var/log/shfull; rm -f /root/shfull.img
fi

# ---------------------------------------------------------------- sqlite
if want sqlite; then
  mkdir -p /srv/notes; db=/srv/notes/app.db; rm -f $db*
  python3 -c "
import sqlite3; c=sqlite3.connect('$db'); c.execute('create table notes(id integer primary key, body text)')
c.executemany('insert into notes(body) values (?)', [('note %d '%i*20,) for i in range(20000)]); c.commit()"
  python3 -c "
f=open('$db','r+b'); import os; n=os.path.getsize('$db')
for off in (n//3, n//2, 2*n//3): f.seek(off); f.write(b'\xde\xad\xbe\xef'*1024)
f.close()"
  sha=$(sha256sum $db)
  fix --only sqlite
  has "SQLite: /srv/notes/app.db is damaged" "damaged SQLite file found"
  has "repaired copy with [0-9]+ row" "rows rescued into a new file"
  [ "$(sha256sum $db)" = "$sha" ] && ok "original untouched" || bad "original was modified"
  python3 "$T/selfhosted.py" --stick "$STK" sqlite-swap $db > "$OUT" 2>&1; sed 's/^/    | /' "$OUT"
  python3 -c "import sqlite3; c=sqlite3.connect('$db'); assert c.execute('pragma integrity_check').fetchone()[0]=='ok'" && ok "swapped-in copy is clean" || bad "swapped copy not clean"
  undo; [ "$(sha256sum $db)" = "$sha" ] && ok "undo put the damaged original back" || bad "undo of swap failed"
fi

# ---------------------------------------------------------------- mariadb
if want mariadb; then
  systemctl stop mariadb; chown -R root:root /var/lib/mysql; systemctl start mariadb 2>/dev/null
  systemctl is-active -q mariadb && bad "mariadb should be down" || ok "mariadb down (files owned by root)"
  fix --only databases
  has "FIXED: MySQL/MariaDB: running again \(gave [0-9]+ file" "mariadb: ownership fixed and started"
  systemctl is-active -q mariadb && ok "mariadb running" || bad "mariadb not running"
  systemctl stop mariadb; undo; [ "$(stat -c %U /var/lib/mysql/mysql)" = root ] && ok "undo put the old owners back" || bad "undo of owners failed"
  chown -R mysql:mysql /var/lib/mysql; systemctl start mariadb
fi

# ---------------------------------------------------------------- postgres
if want postgres; then
  read V C _ < <(pg_lsclusters -h | head -1); DD=/var/lib/postgresql/$V/$C
  pg_ctlcluster $V $C stop 2>/dev/null; chmod 0777 $DD
  # a live process that LOOKS like postgres to pg_ctlcluster (its name says so) but isn't: the classic reused-PID lock
  sudo -u postgres bash -c 'exec -a postgres sleep 600' >/dev/null 2>&1 </dev/null & SP=$!; sleep 1; SPID=$(pgrep -u postgres -n -x sleep)
  printf '%s\n%s\n' "$SPID" "$DD" > $DD/postmaster.pid; chown postgres:postgres $DD/postmaster.pid
  systemctl start postgresql@$V-$C 2>/dev/null
  pg_lsclusters -h | grep -q online && bad "postgres should be down" || ok "postgres down (stale lock + open permissions)"
  fix --only databases
  has "FIXED: PostgreSQL $V $C: running again" "postgres fixed"
  has "stale lock file" "stale postmaster.pid moved away"
  pg_lsclusters -h | grep -q online && ok "postgres online" || bad "postgres not online"
  [ "$(stat -c %a $DD)" = 700 ] && ok "data folder private" || bad "data folder mode wrong"
  pkill -u postgres -x sleep 2>/dev/null
fi

# ---------------------------------------------------------------- git deploy
if want git; then
  id deploy >/dev/null 2>&1 || useradd -m deploy
  rm -rf /srv/app /srv/app-remote.git /root/app-dev
  git init -q --bare /srv/app-remote.git; chown -R deploy: /srv/app-remote.git
  sudo -u deploy git clone -q /srv/app-remote.git /tmp/devclone 2>/dev/null
  cd /tmp/devclone; sudo -u deploy git config user.email t@example.com; sudo -u deploy git config user.name t
  printf 'import http.server, socketserver\nsocketserver.TCPServer.allow_reuse_address=True\nsocketserver.TCPServer(("127.0.0.1", 3005), http.server.SimpleHTTPRequestHandler).serve_forever()\n' > app.py
  echo "colour=blue" > settings.txt
  sudo -u deploy git add -A; sudo -u deploy git commit -q -m v1; sudo -u deploy git push -q origin HEAD:master 2>/dev/null
  cd /; mkdir -p /srv/app; chown deploy: /srv/app; sudo -u deploy git clone -q /srv/app-remote.git /srv/app
  printf '[Unit]\nDescription=test app\n[Service]\nUser=deploy\nWorkingDirectory=/srv/app\nExecStart=/usr/bin/python3 /srv/app/app.py\nRestart=on-failure\nRestartSec=1\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/shgitapp.service
  systemctl daemon-reload; systemctl enable --now shgitapp 2>/dev/null; sleep 2
  cd /tmp/devclone; printf 'import flask_missing_module\n' > app.py; sudo -u deploy git commit -q -am v2-broken; sudo -u deploy git push -q origin HEAD:master 2>/dev/null; cd /
  echo "colour=red" > /srv/app/settings.txt; chown deploy: /srv/app/settings.txt     # a local edit on the server
  sudo -u deploy git -C /srv/app pull -q 2>/dev/null; systemctl restart shgitapp; sleep 6
  systemctl is-active -q shgitapp && bad "app should be failing" || ok "app broke after git pull"
  fix --only git
  has "stopped working after 'pull" "pull-then-break detected"
  has "FIXED: Deployed apps: /srv/app is back on the version before the update" "rolled back to the previous commit"
  systemctl is-active -q shgitapp && ok "app running" || bad "app not running"
  sudo -u deploy git -C /srv/app stash list | grep -q Unbrick && ok "local change kept in git stash" || bad "no stash"
  undo; grep -q flask_missing_module /srv/app/app.py && grep -q red /srv/app/settings.txt && ok "undo: new version and local edit back" || bad "undo of git rollback failed"
  systemctl disable --now shgitapp 2>/dev/null; rm -rf /tmp/devclone
fi

# ---------------------------------------------------------------- clock
if want clock; then
  timedatectl set-ntp false; sleep 1
  fix --only clock
  has "FIXED: Clock: automatic time setting was off" "NTP switched back on"
  [ "$(timedatectl show -p NTP --value)" = yes ] && ok "NTP on" || bad "NTP still off"
fi

# ---------------------------------------------------------------- dns
if want dns; then
  systemctl stop systemd-resolved; getent hosts example.com >/dev/null && bad "dns should be broken" || ok "DNS broken (resolver stopped)"
  fix --only dns
  has "The local name service \(systemd-resolved\) is stopped" "stopped resolver found"
  has "FIXED: DNS: (the local name service had stopped|names resolve again)" "DNS fixed (and upstream replaced if it doesn't answer)"
  systemctl is-active -q systemd-resolved && ok "resolver running" || bad "resolver not running"
  getent hosts example.com >/dev/null && ok "names resolve" || bad "names still don't resolve"
  # a hand-made resolv.conf pointing at a dead server
  cp -P /etc/resolv.conf /root/resolv.link.save; rm /etc/resolv.conf; echo "nameserver 192.0.2.53" > /etc/resolv.conf
  fix --only dns
  has "FIXED: DNS: names resolve again \(using" "resolv.conf pointed at DNS servers that answer"
  undo; grep -q 192.0.2.53 /etc/resolv.conf && ok "undo put the old resolv.conf back" || bad "undo of resolv.conf failed"
  rm /etc/resolv.conf; cp -P /root/resolv.link.save /etc/resolv.conf
fi

# ---------------------------------------------------------------- cron
if want cron; then
  printf '#!/bin/bash\r\necho backup done\r\n' > /usr/local/bin/sh-nightly.sh; chmod 644 /usr/local/bin/sh-nightly.sh
  printf '17 3 * * * root /usr/local/bin/sh-nightly.sh\n5 * * * * root /opt/gone/cleanup.sh\n' > /etc/cron.d/shtest
  printf '0 4 * * * root true\n' > /etc/cron.d/shtest.disabled-by-dot
  id deploy >/dev/null 2>&1 || useradd -m deploy
  printf '30 2 * * * /usr/bin/true' | crontab -u deploy -
  printf '30 2 * * * /usr/bin/true' > /var/spool/cron/crontabs/deploy
  fix --only cron
  has "FIXED: Cron jobs: /usr/local/bin/sh-nightly.sh had Windows line endings" "CRLF script fixed"
  has "FIXED: Cron jobs: /usr/local/bin/sh-nightly.sh is runnable now" "script made runnable"
  has "FIXED: Cron jobs: the last job in /var/spool/cron/crontabs/deploy will run now" "missing final newline added"
  has "/opt/gone/cleanup.sh, which doesn't exist" "missing script reported"
  has "shtest.disabled-by-dot is ignored by cron" "ignored cron.d file reported"
  bash /usr/local/bin/sh-nightly.sh | grep -q "backup done" && ok "script runs now" || bad "script still broken"
  undo; grep -q $'\r' /usr/local/bin/sh-nightly.sh && [ ! -x /usr/local/bin/sh-nightly.sh ] && ok "undo restored script and mode" || bad "undo of cron fixes failed"
  rm -f /etc/cron.d/shtest /etc/cron.d/shtest.disabled-by-dot /usr/local/bin/sh-nightly.sh; crontab -r -u deploy 2>/dev/null
fi

# ---------------------------------------------------------------- reverse proxy target down
if want proxy; then
  printf 'server {\n  listen 8083;\n  location / { proxy_pass http://127.0.0.1:3010; }\n}\nserver {\n  listen 8084;\n  location / { proxy_pass http://localhost:8090; }\n}\n' > /etc/nginx/sites-available/proxied
  ln -sf ../sites-available/proxied /etc/nginx/sites-enabled/proxied; systemctl restart nginx
  printf '[Unit]\nDescription=test backend\n[Service]\nExecStart=/usr/bin/python3 -m http.server 3010 --bind 127.0.0.1\nWorkingDirectory=/var/www/shop\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/shbackend.service
  systemctl daemon-reload; systemctl enable shbackend 2>/dev/null; systemctl stop shbackend
  docker rm -f shweb >/dev/null 2>&1; docker run -d --name shweb -p 127.0.0.1:8090:80 busybox:1.36 httpd -f -p 80 >/dev/null; docker stop shweb >/dev/null
  fix --only proxy
  has "FIXED: Reverse proxy: shbackend.service was down; it is running and answering on port 3010" "backend unit started"
  has "FIXED: Reverse proxy: shweb was down; it is running and answering on port 8090" "backend container started"
  curl -s -o /dev/null -w '%{http_code}' localhost:8083 | grep -q 200 && ok "proxied site answers" || bad "proxied site still down"
  rm /etc/nginx/sites-enabled/proxied; systemctl reload nginx; systemctl disable --now shbackend 2>/dev/null; docker rm -f shweb >/dev/null
fi

# ---------------------------------------------------------------- tunnel (a stand-in cloudflared unit that can't log in)
if want tunnel; then
  printf '[Unit]\nDescription=cloudflared stand-in\n[Service]\nExecStart=/bin/sh -c "echo ERR Unauthorized: Invalid tunnel secret; exit 1"\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/cloudflared.service
  systemctl daemon-reload; systemctl enable cloudflared 2>/dev/null; systemctl start cloudflared 2>/dev/null; sleep 1
  fix --only proxy
  has "cloudflared.service can't log in to Cloudflare" "tunnel login problem explained"
  systemctl disable cloudflared 2>/dev/null; rm /etc/systemd/system/cloudflared.service; systemctl daemon-reload; systemctl reset-failed
fi

# ---------------------------------------------------------------- scan mode changes nothing
if want scan; then
  printf 'server {\n  listen 8081;\n  root /var/www/shop;\n  bogus_directive on;\n}\n' > /etc/nginx/sites-available/shop
  sha=$(sha256sum /etc/nginx/sites-available/shop); n=$(wc -l < /var/lib/unbrick-selfhosted/undo.jsonl)
  fix --mode scan
  has "PROBLEM: nginx: configuration error in /etc/nginx/sites-enabled/shop; an earlier copy exists" "scan reports the fix it would make"
  [ "$(sha256sum /etc/nginx/sites-available/shop)" = "$sha" ] && [ "$(wc -l < /var/lib/unbrick-selfhosted/undo.jsonl)" = "$n" ] && ok "scan changed nothing" || bad "scan changed something"
  fix --only web >/dev/null; nginx -t 2>/dev/null && ok "cleaned up" || bad "cleanup failed"
fi

echo; echo "== $PASS passed, $FAIL failed"
[ $FAIL -eq 0 ]
