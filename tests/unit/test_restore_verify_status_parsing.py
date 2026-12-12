"""restore_verify.sh must read the status as the LAST '|' field: verify_schema.sql check 27 has '|' in its name and values."""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "restore_verify.sh"
ROW27 = "27|migration 023 in the ledger | legacy 016 identity tables still present|1|0|1|0|"


@unittest.skipUnless(shutil.which("awk"), "awk not available")
class StatusParsingTests(unittest.TestCase):
    def _failed(self, text):
        program = re.search(r"awk -F '\|' '(\$NF != \"OK\" \{ print \$2 \}[^']*)'", SCRIPT.read_text(encoding="utf-8"))
        if program is None:  # the first awk call has the longer program; take its filter part
            program = re.search(r"awk -F '\|' '(\$NF[^']*)'", SCRIPT.read_text(encoding="utf-8"))
        self.assertIsNotNone(program, "status filter on $NF not found in restore_verify.sh")
        out = subprocess.run(["awk", "-F", "|", program.group(1)], input=text, capture_output=True, text=True).stdout
        return out.strip()

    def test_check27_ok_is_not_reported(self):
        self.assertEqual(self._failed(ROW27 + "OK\n99|OVERALL|all OK||OK\n"), "")

    def test_check27_fail_is_reported(self):
        self.assertIn("migration 023", self._failed(ROW27 + "FAIL\n99|OVERALL|all OK||FAIL\n"))

    def test_script_does_not_use_fifth_field(self):
        self.assertNotIn('$5 != "OK"', SCRIPT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
