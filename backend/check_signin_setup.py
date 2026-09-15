"""Check that email-OTP sign-in is fully configured.

    python check_signin_setup.py

Answers the one question a 503 at sign-in cannot: which piece is missing.
Read-only apart from minting a throwaway custom token, which creates nothing.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.core import auth as core_auth  # noqa: E402
from app.core.config import settings  # noqa: E402

OK, BAD, MEH = "  OK  ", " FAIL ", " WARN "
failures = 0


def report(state: str, label: str, detail: str = "") -> None:
    global failures
    if state is BAD:
        failures += 1
    print(f"[{state}] {label}" + (f"\n         {detail}" if detail else ""))


print("\nSidwell sign-in configuration\n" + "-" * 60)

# --- 1. Firebase project -----------------------------------------------------
if settings.FIREBASE_PROJECT_ID:
    report(OK, f"FIREBASE_PROJECT_ID = {settings.FIREBASE_PROJECT_ID}")
else:
    report(BAD, "FIREBASE_PROJECT_ID is not set", "Add it to v1/backend/.env")

# --- 2. Service-account credential -------------------------------------------
cred_file = core_auth._credential_file_path()
if cred_file:
    if os.path.isfile(cred_file):
        report(OK, "Service-account file found", cred_file)
    else:
        report(BAD, "FIREBASE_CREDENTIALS_FILE points at a file that isn't there", cred_file)
elif os.getenv("FIREBASE_CREDENTIALS_JSON"):
    report(OK, "Service-account supplied inline via FIREBASE_CREDENTIALS_JSON")
elif os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
    report(OK, "Service-account supplied via GOOGLE_APPLICATION_CREDENTIALS")
else:
    report(
        BAD,
        "No service-account credential configured",
        "Firebase Console > Project settings > Service accounts > Generate new private key",
    )

# --- 3. Can firebase-admin actually sign? ------------------------------------
if core_auth._try_init_firebase_admin():
    report(OK, "firebase-admin initialised")
    try:
        from firebase_admin import auth as fb_auth

        fb_auth.create_custom_token("sidwell-setup-check")
        report(OK, "Custom token minted - sign-in can complete")
    except Exception as e:
        report(
            BAD,
            f"Could not mint a custom token: {type(e).__name__}: {e}",
            "The key may be from the wrong project, revoked, or missing the "
            "'Service Account Token Creator' role.",
        )
else:
    report(BAD, "firebase-admin could not initialise", "Sign-in will return 503 at the last step.")

# --- 4. Email delivery --------------------------------------------------------
if settings.RESEND_API_KEY:
    report(OK, f"RESEND_API_KEY set; sending as {settings.OTP_FROM_EMAIL}")
else:
    report(
        MEH,
        "No RESEND_API_KEY - codes are printed to the server log, not emailed",
        "Fine for local development; production refuses to send without it.",
    )

# --- 5. OTP policy ------------------------------------------------------------
report(
    OK,
    f"Codes expire in {settings.OTP_TTL_SECONDS // 60} min, "
    f"{settings.OTP_MAX_ATTEMPTS} attempts, {settings.OTP_RESEND_COOLDOWN_SECONDS}s resend cooldown",
)

print("-" * 60)
print("Sign-in is ready.\n" if not failures else f"{failures} thing(s) to fix above.\n")
sys.exit(1 if failures else 0)
