"""SMTP settings and sending, with smtplib replaced by a fake (SRS AUTH-10, SEC-01)."""

from email.message import EmailMessage
from typing import Any, ClassVar

import pytest
from pydantic import ValidationError

from app.core.config import WorkerBotSettings
from app.core.mail import SmtpConfig, SmtpMailer, parse_smtp_url

FAKE_SMTP_PASSWORD = "fake-smtp-pass"  # deliberately fake


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("smtp://mailpit:1025", SmtpConfig("mailpit", 1025, "plain")),
        ("smtp://mailpit", SmtpConfig("mailpit", 25, "plain")),
        (
            f"smtp+starttls://user%40example.test:{FAKE_SMTP_PASSWORD}@mail.example.test",
            SmtpConfig(
                "mail.example.test", 587, "starttls", "user@example.test", FAKE_SMTP_PASSWORD
            ),
        ),
        (
            "smtps://u:p@mail.example.test:2465",
            SmtpConfig("mail.example.test", 2465, "tls", "u", "p"),
        ),
    ],
)
def test_parse_smtp_url(url: str, expected: SmtpConfig) -> None:  # AUTH-10
    assert parse_smtp_url(url) == expected


@pytest.mark.parametrize(
    "url", ["http://mail.example.test", "smtp://", f"smtps://u:{FAKE_SMTP_PASSWORD}@h:notaport"]
)
def test_bad_smtp_url_hides_the_value(url: str) -> None:  # SEC-01, rule 6
    with pytest.raises(ValueError, match="SMTP_URL") as exc:
        parse_smtp_url(url)
    assert FAKE_SMTP_PASSWORD not in str(exc.value)


@pytest.fixture
def worker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_URL", "smtp://mailpit:1025")
    monkeypatch.setenv("MAIL_FROM", "HELP-me-BUNK <noreply@helpmebunk.test>")


@pytest.mark.usefixtures("worker_env")
def test_worker_bot_settings_load() -> None:  # SEC-01
    assert WorkerBotSettings().SMTP_URL == "smtp://mailpit:1025"


@pytest.mark.usefixtures("worker_env")
@pytest.mark.parametrize("name", ["SMTP_URL", "MAIL_FROM", "APP_ORIGIN"])
def test_worker_bot_placeholder_fails(monkeypatch: pytest.MonkeyPatch, name: str) -> None:  # SEC-01
    monkeypatch.setenv(name, "change-me")
    with pytest.raises(ValidationError, match=name):
        WorkerBotSettings()


@pytest.mark.usefixtures("worker_env")
def test_plain_smtp_only_in_dev(monkeypatch: pytest.MonkeyPatch) -> None:  # AUTH-10, A-40
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("SENTRY_DSN_API", "https://key@sentry.example.test/1")
    with pytest.raises(ValidationError, match="smtps"):
        WorkerBotSettings()
    monkeypatch.setenv("SMTP_URL", f"smtps://u:{FAKE_SMTP_PASSWORD}@mail.example.test")
    assert WorkerBotSettings().APP_ENV == "staging"


class FakeSMTP:
    instances: ClassVar[list["FakeSMTP"]] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port, self.calls = host, port, list[str]()
        self.sent: list[EmailMessage] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append("quit")

    def starttls(self, **kwargs: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")

    def send_message(self, msg: EmailMessage) -> None:
        self.sent.append(msg)


@pytest.fixture
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    FakeSMTP.instances = []
    monkeypatch.setattr("app.core.mail.smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("app.core.mail.smtplib.SMTP_SSL", FakeSMTP)
    return FakeSMTP


async def test_plain_send(fake_smtp: type[FakeSMTP]) -> None:  # AUTH-10
    mailer = SmtpMailer(parse_smtp_url("smtp://mailpit:1025"), "Bot <noreply@helpmebunk.test>")
    await mailer.send("student@example.test", "Subject line", "Body text")
    (smtp,) = fake_smtp.instances
    assert (smtp.host, smtp.port, smtp.calls) == ("mailpit", 1025, ["quit"])
    (msg,) = smtp.sent
    assert msg["To"] == "student@example.test"
    assert msg["From"] == "Bot <noreply@helpmebunk.test>"
    assert msg["Subject"] == "Subject line"
    assert msg.get_content().strip() == "Body text"


async def test_starttls_logs_in(fake_smtp: type[FakeSMTP]) -> None:  # AUTH-10
    url = f"smtp+starttls://u:{FAKE_SMTP_PASSWORD}@mail.example.test"
    await SmtpMailer(parse_smtp_url(url), "noreply@helpmebunk.test").send("a@b.test", "s", "b")
    assert fake_smtp.instances[0].calls == ["starttls", "login:u", "quit"]
