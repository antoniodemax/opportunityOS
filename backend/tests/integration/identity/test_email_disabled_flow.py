"""``EMAIL_ADAPTER=disabled`` end to end: what a user sees when no email can be delivered.

- registration answers the same ``202`` as always (no enumeration change); the verification
  mail is never sent: its job goes ``dead`` with ``EmailDisabled:EMAIL_DISABLED`` and the
  sealed secret is cleared;
- the account can sign in but stays unverified: personalised routes answer
  ``403 EMAIL_NOT_VERIFIED``; ``/meta/features.email`` is false, which is how the SPA explains
  that verification cannot complete in this environment;
- password reset is accepted (``202``) and likewise never delivered.
"""

from __future__ import annotations

from app.email.disabled import DisabledSender
from app.worker.handlers import build_handlers
from app.worker.loop import Worker

from tests.integration.identity.conftest import PASSWORD, IdentityEnv, headers, login


def test_registration_with_email_disabled_never_sends_and_stays_unverified(
    ienv: IdentityEnv,
) -> None:
    worker = Worker(
        ienv.db.factory("app_worker"),
        build_handlers(
            private_key=ienv.private_key, sender=DisabledSender(), base_url="https://app.test"
        ),
        maintenance_interval=None,
    )
    with ienv.client() as client:
        r = client.post(
            "/api/v1/auth/register",
            json={
                "email": "nomail@example.test",
                "password": PASSWORD,
                "terms_version": "1",
                "privacy_version": "1",
                "invite_code": ienv.invite(),
            },
            headers=headers(),
        )
        assert r.status_code == 202, r.text
        r = client.post(
            "/api/v1/auth/password/forgot", json={"email": "nomail@example.test"}, headers=headers()
        )
        assert r.status_code == 202
        worker.run_once()
        jobs = ienv.db.run(
            "postgres",
            "SELECT payload->>'template', status, last_error, sealed_secret IS NULL "
            "FROM public.background_jobs WHERE type = 'send_email' ORDER BY created_at",
        )
        assert jobs == [
            ("verify_email", "dead", "EmailDisabled:EMAIL_DISABLED", True),
            ("reset_password", "dead", "EmailDisabled:EMAIL_DISABLED", True),
        ]
        login(client, "nomail@example.test")
        session = client.get("/api/v1/auth/session").json()
        assert session["email_verified"] is False
        r = client.get("/api/v1/me/policy-acceptances")
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
