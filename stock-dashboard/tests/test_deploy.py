"""서버용 파일과 Windows(WSL) 설치 스크립트가 서로 어긋나지 않는지. systemd에서 돌리는 확인은 사람이 한다."""

import re
import shutil
import subprocess

import pytest

from stockdash.config import ROOT

DEPLOY = ROOT / "deploy"
SCRIPT = (DEPLOY / "wsl.sh").read_text(encoding="utf-8")
UNITS = sorted(p.name for p in DEPLOY.glob("stockdash*.service"))


def convert(name: str) -> str:
    """스크립트의 put()을 그대로 돌린다. 쓰는 곳만 화면으로 바꾼다."""
    body = re.search(r"^put\(\) \{.*?^\}", SCRIPT, re.DOTALL | re.MULTILINE).group().replace('sudo install -m 644 /dev/stdin "$UNITS/$name"', "cat")
    head = f'HERE="{ROOT}" ME=me KEYS=/home/me/keys.env STATE=/home/me/state WEB=/etc/web.env MARK="# 표시"\n'
    return subprocess.run(["bash", "-euc", f"{head}{body}\nput {name}"], capture_output=True, text=True, check=True).stdout


@pytest.mark.skipif(not shutil.which("bash"), reason="bash가 없음")
@pytest.mark.parametrize("name", UNITS)
def test_units_are_converted_for_wsl(name):
    out = convert(name)
    settings = [line for line in out.splitlines() if line and not line.startswith("#")]
    assert out.startswith("# 표시") and "User=me" in settings and f"WorkingDirectory={ROOT}" in settings
    assert not [line for line in settings if "/opt/" in line or "/var/lib/" in line or line.startswith(("LoadCredential", "StateDirectory"))]
    keys = [line for line in settings if line.startswith("EnvironmentFile=")]
    if name == "stockdash-web.service":              # 화면에는 증권사 키를 주지 않고, 키와 토큰이 있는 곳도 가린다
        assert keys == ["EnvironmentFile=/etc/web.env"] and "InaccessiblePaths=-/home/me/state -/home/me/keys.env" in settings
    else:
        assert keys == ["EnvironmentFile=/home/me/keys.env"] and "ReadWritePaths=/home/me/state" in settings
    hidden = {k for line in settings if line.startswith("UnsetEnvironment=") for k in line.split("=", 1)[1].split()}
    assert (name in ("stockdash-paper.service", "stockdash-paper-guard.service", "stockdash-sim.service", "stockdash-push.service")) == bool(hidden) and (not hidden or {"KIS_APP_KEY", "KIS_APP_SECRET", "KIS_ACCOUNT"} <= hidden)
    assert name not in ("stockdash-sim.service", "stockdash-push.service") or {"KIS_PAPER_APP_KEY", "KIS_PAPER_APP_SECRET", "KIS_PAPER_ACCOUNT"} <= hidden      # 시뮬레이션과 알림은 증권사에 접속하지 않는다
    assert name != "stockdash-push.service" or {"ANTHROPIC_API_KEY", "MAIL_PASSWORD"} <= hidden


def test_script_turns_on_every_program():
    """늘 켜 두는 프로그램을 더하면 스크립트에도 더해야 한다. 시각에 맞춰 도는 것은 폴더에서 모두 읽는다."""
    wanted = set(re.findall(r"^want ([\w-]+) ", SCRIPT, re.MULTILINE))
    assert {f"stockdash-{w}.service" for w in wanted} | {"stockdash@.service"} == set(UNITS)
    known = re.search(r"%i는 (.+) 중 하나", (DEPLOY / "stockdash@.service").read_text(encoding="utf-8")).group(1).split(", ")
    assert set(known) == {p.stem.removeprefix("stockdash-") for p in DEPLOY.glob("*.timer")}
