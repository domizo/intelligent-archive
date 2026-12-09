"""Exercise Developer ID signing decisions without a key, network or disk image."""

import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
DEVELOPER_ID = "Developer ID Application: Example Developer (TEAMID1234)"
FINGERPRINT = "A" * 40
OTHER_FINGERPRINT = "B" * 40
VALID_IDENTITY = f'  1) {FINGERPRINT} "{DEVELOPER_ID}"\n'
ARTIFACT = "Staged App/Contents/Helpers/aiarc"
TIMESTAMP = "Timestamp=Dec 9, 2026 at 11:50:00 AM"

SIGN = r"""
source script/macos_signing.sh
security() {
    [[ "$*" == 'find-identity -v -p codesigning' ]] || return 92
    printf '%s' "$IA_TEST_IDENTITIES"
}
codesign() {
    if [[ "$1" == --display ]]; then
        printf '%s\n' "$IA_TEST_DETAILS" >&2
        return
    fi
    printf '%s\n' "$*"
    if [[ "$1" == "$IA_TEST_FAILURE" ]]; then
        return 99
    fi
}
configure_macos_signing
for artifact in "$@"; do
    sign_macos_artifact "$artifact" --options runtime
done
"""


def sign(requested=None, identities=VALID_IDENTITY, details=TIMESTAMP, failure="", artifacts=(ARTIFACT,)):
    env = os.environ.copy()
    env.pop("AIARC_DEVELOPER_ID", None)
    if requested is not None:
        env["AIARC_DEVELOPER_ID"] = requested
    env.update(IA_TEST_IDENTITIES=identities, IA_TEST_DETAILS=details, IA_TEST_FAILURE=failure)
    return subprocess.run(
        ["/bin/bash", "-euc", SIGN, "test-release-signing", *artifacts],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )


class ReleaseSigningTests(unittest.TestCase):
    def test_ad_hoc_signing_skips_timestamp_and_requirement(self):
        for requested in (None, "-"):
            with self.subTest(requested=requested):
                result = sign(requested=requested, details="Signature=adhoc", identities="")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [
                    f"--force --sign - --timestamp=none --options runtime {ARTIFACT}",
                    f"--verify --strict {ARTIFACT}",
                ])

    def test_matching_by_name_and_case_insensitive_fingerprint(self):
        for requested in (DEVELOPER_ID, FINGERPRINT.lower()):
            with self.subTest(requested=requested):
                result = sign(requested=requested)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[0],
                                 f"--force --sign {FINGERPRINT} --timestamp --options runtime {ARTIFACT}")
                verification = result.stdout.splitlines()[1]
                self.assertIn(f'--verify --strict --test-requirement =anchor apple generic and certificate leaf = H"{FINGERPRINT}"', verification)
                self.assertIn("certificate leaf[field.1.2.840.113635.100.6.1.13] exists", verification)
                self.assertTrue(verification.endswith(ARTIFACT))

    def test_invalid_and_ambiguous_identities_stop_before_signing(self):
        apple_development = 'Apple Development: Example Developer (TEAMID1234)'
        developer_installer = 'Developer ID Installer: Example Developer (TEAMID1234)'
        for requested, identities in (
            ("", VALID_IDENTITY),
            ("Developer ID Application", VALID_IDENTITY),
            (OTHER_FINGERPRINT, VALID_IDENTITY),
            (apple_development, f'  1) {FINGERPRINT} "{apple_development}"\n'),
            (FINGERPRINT, f'  1) {FINGERPRINT} "{developer_installer}"\n'),
            (DEVELOPER_ID, VALID_IDENTITY + f'  2) {OTHER_FINGERPRINT} "{DEVELOPER_ID}"\n'),
        ):
            with self.subTest(requested=requested):
                result = sign(requested=requested, identities=identities)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn("AIARC_DEVELOPER_ID", result.stderr)

    def test_local_signing_time_is_not_accepted_as_secure_timestamp(self):
        for details in ("Signed Time=Dec 9, 2026 at 11:50:00 AM", "Timestamp=", "Timestamp= "):
            with self.subTest(details=details):
                result = sign(requested=DEVELOPER_ID, details=details)
                self.assertEqual(result.returncode, 1)
                self.assertIn("No secure timestamp", result.stderr)

    def test_signing_failure_does_not_retry_without_timestamp(self):
        result = sign(requested=DEVELOPER_ID, failure="--force")
        self.assertEqual(result.returncode, 99)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertIn(" --timestamp ", result.stdout)

    def test_integrity_or_certificate_failure_stops_later_signing(self):
        result = sign(requested=DEVELOPER_ID, failure="--verify", artifacts=(ARTIFACT, "App.app"))
        self.assertEqual(result.returncode, 99)
        self.assertNotIn("App.app", result.stdout)


if __name__ == "__main__":
    unittest.main()
