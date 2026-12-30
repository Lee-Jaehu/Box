#!/usr/bin/env bash
# Windows의 WSL(Ubuntu)에서 매일 자동 실행을 켠다. deploy/의 서버용 파일을 이 PC의 폴더와 계정에 맞게 바꿔 예약한다
#   bash deploy/wsl.sh       켜기. 키를 바꾸거나 새 코드를 받은 뒤에도 다시 실행한다
#   bash deploy/wsl.sh off   모두 끄기. 받은 자료와 키는 그대로 둔다
# 키는 ~/.config/stockdash.env 에서 읽는다. WSL이 꺼지지 않게 하는 일은 Windows 작업 스케줄러가 맡는다(docs/11_설치와_설정.md 6절)
set -euo pipefail

HERE=$(cd "$(dirname "$0")/.." && pwd)
ME=$(id -un)
KEYS=$HOME/.config/stockdash.env
STATE=$HOME/.local/state/stockdash
UNITS=/etc/systemd/system
WEB=/etc/stockdash-web.env
MARK="# deploy/wsl.sh가 만든 파일"

stop() { echo "✗ $1" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || stop "sudo 없이 실행하세요. 필요한 곳에서만 비밀번호를 묻습니다"
[ -d /run/systemd/system ] || stop "systemd가 꺼져 있습니다. /etc/wsl.conf에 [boot]와 systemd=true를 적고, PowerShell에서 wsl --shutdown을 실행한 뒤 다시 여세요"

mine() { grep -lF "$MARK" "$UNITS"/stockdash* 2>/dev/null || true; }

if [ "${1:-}" = off ]; then
  for f in $(mine); do
    u=$(basename "$f")
    [[ $u == *@.service ]] || sudo systemctl disable --now --quiet "$u"
    sudo rm "$f"
  done
  sudo rm -f "$WEB"
  sudo systemctl daemon-reload
  sudo systemctl stop 'stockdash@*' && sudo systemctl reset-failed 'stockdash*' 2>/dev/null || true   # 지금 돌던 작업
  echo "자동 실행을 모두 껐습니다. 받은 자료와 키는 그대로 있습니다"
  exit 0
fi
[ $# -eq 0 ] || stop "쓸 수 있는 말은 off뿐입니다"

# ── 시작하기 전에 볼 것 ──
[[ $HERE != /mnt/* ]] || stop "코드가 Windows 폴더에 있습니다. WSL 안의 폴더(예: ~/Box)에 다시 받으세요"
[[ $HERE$HOME =~ ^[A-Za-z0-9/._-]+$ ]] || stop "폴더 이름에 띄어쓰기나 특수문자가 없어야 합니다: $HERE"
[ -x "$HERE/.venv/bin/stockdash" ] || stop "먼저 설치하세요: python3 -m venv .venv && . .venv/bin/activate && pip install -e ."
[ -f "$KEYS" ] || stop "키 파일이 없습니다: $KEYS"
for f in $(ls "$UNITS"/stockdash* 2>/dev/null); do
  grep -qF "$MARK" "$f" || stop "이 스크립트가 만들지 않은 파일이 있습니다. 서버용으로 설치한 것이면 먼저 치우세요: $f"
done
chmod 600 "$KEYS"
sed -i 's/\r$//' "$KEYS"                      # Windows 메모장으로 고치면 줄 끝에 남는 글자
set -a; . "$KEYS"; set +a
for k in DATA_GO_KR_KEY DART_KEY KIS_APP_KEY KIS_APP_SECRET; do [ -n "${!k:-}" ] || stop "$KEYS 에 $k 가 없습니다"; done
[ -z "${DATABASE_URL:-}" ] || stop "$KEYS 에서 DATABASE_URL을 지우세요. 자동 실행은 stockdash DB만 씁니다"
mkdir -p "$STATE"; chmod 700 "$STATE"
"$HERE/.venv/bin/pip" install -q --disable-pip-version-check -e "$HERE"      # 새 버전에서 더해진 라이브러리
"$HERE/.venv/bin/stockdash" init-db           # DB가 켜져 있는지도 여기서 드러난다

# ── 화면이 쓰는 DB 계정. 관심종목, 요청, 로그인 말고는 쓸 수 없다. 비밀번호는 실행할 때마다 새로 만든다 ──
port=$(psql -XtA stockdash -c "SHOW port")
pass=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
psql -Xq -v ON_ERROR_STOP=1 stockdash <<SQL
SELECT 'CREATE ROLE stockdash_web' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'stockdash_web') \gexec
ALTER ROLE stockdash_web LOGIN PASSWORD '$pass';
SQL
psql -Xq -v ON_ERROR_STOP=1 stockdash -f "$HERE/deploy/web_role.sql"
echo "DATABASE_URL=\"host=127.0.0.1 port=$port dbname=stockdash user=stockdash_web password=$pass\"" | sudo install -m 600 /dev/stdin "$WEB"

# ── 서버용 파일을 이 PC에 맞게 바꾼다 ──
put() {
  local name=$1 keys="EnvironmentFile=$KEYS" home="ProtectHome=read-only\nReadWritePaths=$STATE" drop=""
  case $name in
    stockdash-web.service) keys="EnvironmentFile=$WEB"; home="ProtectHome=read-only" ;;       # 증권사 키를 주지 않고, 키와 토큰이 있는 곳을 가린다
    stockdash-sim.service) drop="\nUnsetEnvironment=DATA_GO_KR_KEY DART_KEY KIS_APP_KEY KIS_APP_SECRET KIS_ACCOUNT KIS_US_ACCOUNT KIS_US_APP_KEY KIS_US_APP_SECRET KIS_PAPER_APP_KEY KIS_PAPER_APP_SECRET KIS_PAPER_ACCOUNT" ;;   # 계산만 한다
    stockdash-push.service) drop="\nUnsetEnvironment=DATA_GO_KR_KEY DART_KEY KIS_APP_KEY KIS_APP_SECRET KIS_ACCOUNT KIS_US_ACCOUNT KIS_US_APP_KEY KIS_US_APP_SECRET KIS_PAPER_APP_KEY KIS_PAPER_APP_SECRET KIS_PAPER_ACCOUNT ANTHROPIC_API_KEY MAIL_PASSWORD" ;;      # 건수만 센다
    stockdash-paper.service | stockdash-paper-guard.service) drop="\nUnsetEnvironment=DATA_GO_KR_KEY DART_KEY KIS_APP_KEY KIS_APP_SECRET KIS_ACCOUNT KIS_US_ACCOUNT KIS_US_APP_KEY KIS_US_APP_SECRET" ;;
  esac
  { echo "$MARK. 고치지 말고 스크립트를 다시 실행한다"
    sed -E -e '/^(LoadCredential|StateDirectory|StateDirectoryMode)=/d' -e 's/^#.*(etc|root|useradd).*$//' \
      -e "s|^User=.*|User=$ME|" -e "s|/opt/stock-dashboard|$HERE|g" -e "s|=/var/lib/stockdash|=$STATE|" \
      -e "s|^InaccessiblePaths=.*|InaccessiblePaths=-$STATE -$KEYS|" -e "s|^ProtectHome=.*|$home\n$keys$drop|" "$HERE/deploy/$name"
  } | sudo install -m 644 /dev/stdin "$UNITS/$name"
}
on=() off=()
for f in "$HERE"/deploy/stockdash-*.timer; do put "$(basename "$f")"; on+=("$(basename "$f")"); done
put stockdash@.service
want() { if [ -n "$2" ]; then on+=("stockdash-$1.service"); else off+=("$1: $3"); fi; put "stockdash-$1.service"; }

if [ ! -f "$HERE/web/dist/index.html" ] || [ -n "$(find "$HERE/web/src" "$HERE/web/public" "$HERE/web/index.html" -newer "$HERE/web/dist/index.html" -print -quit)" ]; then
  echo "화면을 만듭니다"
  "$HERE/.venv/bin/pip" install -q --disable-pip-version-check "nodejs-wheel>=22,<23"
  (cd "$HERE/web" && PATH="$HERE/.venv/bin:$PATH" && npm ci --silent --no-fund --no-audit && npm run --silent build > /dev/null)
fi
want web yes ""
want spot yes ""
want sim yes ""
want push yes ""
want watch "${KIS_ACCOUNT:-}" "KIS_ACCOUNT를 넣으면 장중 잔고와 현재가를 받습니다"
want paper "${KIS_PAPER_APP_KEY:-}" "모의투자 키 세 개를 넣으면 켭니다"
want paper-guard "${KIS_PAPER_APP_KEY:-}" "모의투자와 함께 켭니다"
want why "${LLM_MODEL:-}" "AI 설정을 넣으면 움직인 이유를 찾습니다"

sudo systemctl daemon-reload
for x in ${off[@]+"${off[@]}"}; do sudo systemctl disable --now --quiet "stockdash-${x%%:*}.service"; done
sudo systemctl enable --quiet "${on[@]}"
sudo systemctl restart "${on[@]}"             # 이미 켜져 있던 것도 새 키와 새 코드로

echo
sleep 3
for u in "${on[@]}"; do
  [[ $u == *.timer ]] || { systemctl is-active --quiet "$u" && echo "✓ ${u%.service} 켜짐" || echo "✗ ${u%.service} 꺼짐: journalctl -u $u -n 20"; }
done
echo "✓ 정한 시각에 도는 작업 $(systemctl list-timers --no-legend 'stockdash*' | wc -l)개"
for x in ${off[@]+"${off[@]}"}; do echo "· ${x%%:*} 안 켬. ${x#*: }"; done
echo
echo "화면: http://localhost:8000    오늘 결과: stockdash status    기록: journalctl -u 'stockdash*' --since today"
