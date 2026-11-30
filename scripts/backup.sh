#!/usr/bin/env bash
# Nightly backup, run by cron on the server:
#   30 3 * * * /root/reminders/scripts/backup.sh >> /var/log/reminders-backup.log 2>&1
#
# A consistent copy of the database (SQLite's backup API: safe while the app
# writes, unlike cp of a WAL database) goes to data/backups; the last 7 stay.
# On Sundays (or with --send) the newest copy and the push key (vapid.pem:
# lose it and every browser's push subscription dies) go as one archive to
# the first person in USERS, through the bot.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

day=$(date +%F)
docker compose exec -T app python -c "
import pathlib, sqlite3
pathlib.Path('data/backups').mkdir(exist_ok=True)
src, dst = sqlite3.connect('data/reminders.db'), sqlite3.connect('data/backups/reminders-$day.db')
src.backup(dst)
dst.close()
src.close()
"
ls -1t data/backups/reminders-*.db | tail -n +8 | xargs -r rm --
echo "$(date '+%F %T') backup: data/backups/reminders-$day.db"

if [ "$(date +%u)" = 7 ] || [ "${1:-}" = "--send" ]; then
    token=$(grep -E '^BOT_TOKEN=' .env | tail -n1 | cut -d= -f2-)
    chat=$(grep -E '^USERS=' .env | tail -n1 | cut -d= -f2- | cut -d, -f1 | cut -d: -f1)
    archive=$(mktemp --suffix=.tar.gz)
    files=("backups/reminders-$day.db")
    [ -f data/vapid.pem ] && files+=(vapid.pem)
    tar -czf "$archive" -C data "${files[@]}"
    code=$(curl -sS -o /dev/null -w "%{http_code}" \
        --form-string chat_id="$chat" \
        --form-string caption="💾 Бэкап напоминаний за $day" \
        -F "document=@$archive;filename=reminders-$day.tar.gz" \
        "https://api.telegram.org/bot$token/sendDocument")
    rm -f "$archive"
    echo "$(date '+%F %T') sent to Telegram: HTTP $code"
fi
