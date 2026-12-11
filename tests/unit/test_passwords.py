import unittest

from app.boxes.identity.impl import passwords as pw


class PasswordHashTests(unittest.TestCase):
    def test_round_trip_and_wrong_password(self):
        stored = pw.hash_password("correct horse battery")
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertTrue(pw.verify_password("correct horse battery", stored))
        self.assertFalse(pw.verify_password("correct horse batterz", stored))

    def test_salt_makes_hashes_differ(self):
        self.assertNotEqual(pw.hash_password("same password 123"), pw.hash_password("same password 123"))

    def test_unicode_is_normalized_consistently(self):
        stored = pw.hash_password("pässword-ünï-çode-1")
        self.assertTrue(pw.verify_password("pa\u0308ssword-ünï-çode-1", stored))

    def test_malformed_or_missing_hash_never_verifies(self):
        for bad in (None, "", "plain", "scrypt$x$y$z$a$b", "bcrypt$1$2$3$YQ==$YQ==", "scrypt$16384$8$1$$"):
            self.assertFalse(pw.verify_password("whatever-password", bad), bad)

    def test_hostile_parameters_are_rejected_without_hashing(self):
        stored = pw.hash_password("another password 1")
        parts = stored.split("$")
        parts[1] = str(2 ** 30)  # absurd memory cost
        self.assertFalse(pw.verify_password("another password 1", "$".join(parts)))

    def test_needs_rehash(self):
        self.assertFalse(pw.needs_rehash(pw.hash_password("fresh password 12")))
        self.assertTrue(pw.needs_rehash("garbage"))


class PasswordPolicyTests(unittest.TestCase):
    def test_policy(self):
        pw.validate_password("long enough pass")
        for bad in ("", "   ", "short"):
            with self.assertRaises(pw.PasswordPolicyError):
                pw.validate_password(bad)
        with self.assertRaises(pw.PasswordPolicyError):
            pw.validate_password("x" * (pw.MAX_LENGTH + 1))
        with self.assertRaises(pw.PasswordPolicyError):
            pw.validate_password("Admin@Example.com", email="admin@example.com")


if __name__ == "__main__":
    unittest.main()
