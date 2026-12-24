"""나에게만 보내는 메일. 외부 서버에 남는 시각 기록이 목적이라 종목과 금액은 절대 넣지 않는다."""

import smtplib
from email.message import EmailMessage

from .config import Settings


def send(settings: Settings, subject: str, body: str) -> bool:
    """메일 설정이 없으면 보내지 않고 False를 돌려준다. 보내다 실패하면 예외가 난다."""
    if not settings.mail_ready:
        return False
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = subject, settings.mail_user, settings.mail_to or settings.mail_user
    m.set_content(body)
    if settings.mail_port == 465:
        with smtplib.SMTP_SSL(settings.mail_host, 465, timeout=20) as s:
            s.login(settings.mail_user, settings.mail_password)
            s.send_message(m)
    else:
        with smtplib.SMTP(settings.mail_host, settings.mail_port, timeout=20) as s:
            s.starttls()                     # 암호화하지 못하면 예외가 나고 비밀번호를 보내지 않는다
            s.login(settings.mail_user, settings.mail_password)
            s.send_message(m)
    return True
