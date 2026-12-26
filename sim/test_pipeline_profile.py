"""Check timing-log extraction without confusing warmup frames or ACK waits."""

import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from profile_pipeline import read_samples, summarize


class ProfileTests(unittest.TestCase):
    def test_no_predictor_has_zero_cost_prediction_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timing.log"
            path.write_text(
                "PROFILE op=22 bytes=2800 wire_ms=9.33 total_ms=16.667 "
                "request_ms=9.33 range_ms=0.17 admission_ms=0 present_wait_ms=7.107 ack_ms=0.06 "
                "frame_interval_ms=16.667 tag=sample:0:24\n"
            )
            row = read_samples(path)[0]
            self.assertAlmostEqual(row["ready_ms"], 9.5)
            self.assertAlmostEqual(row["deadline_slack_ms"], 1000 / 60 - 9.56)
            self.assertEqual(row["admission_ms"], 0)

    def test_components_and_warmup_exclusion(self):
        line = (
            "PROFILE op=22 bytes=2800 wire_ms=9.33 total_ms=16.667 "
            "request_ms=9.33 range_ms=0.17 admission_ms=6.2 present_wait_ms=0.907 ack_ms=0.06 "
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timing.log"
            path.write_text(
                line
                + "tag=warmup:0:23.983333\n"
                + line
                + "tag=sample:0:24.000000\n"
            )
            rows = read_samples(path)
            self.assertEqual(len(rows), 1)
            self.assertAlmostEqual(rows[0]["ready_ms"], 15.7)
            self.assertAlmostEqual(
                rows[0]["deadline_slack_ms"], 1000 / 60 - 15.76
            )
            output = Path(tmp) / "timing.csv"
            with contextlib.redirect_stdout(io.StringIO()) as log:
                summarize(rows, output)
            self.assertIn("60.00", log.getvalue())
            self.assertIn("deadline_slack_ms", output.read_text())

    def test_incomplete_measurements_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timing.log"
            for content in (
                "PASS test\n",
                "PROFILE op=22 bytes=20 tag=sample:0:0\n",
            ):
                path.write_text(content)
                with self.assertRaises(ValueError):
                    read_samples(path)

    def test_frame_rate_includes_intervening_palette_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timing.log"
            path.write_text(
                "PROFILE op=22 bytes=2800 wire_ms=9.33 total_ms=16.416 "
                "request_ms=9.33 range_ms=0.17 admission_ms=6.2 present_wait_ms=0.656 ack_ms=0.06 "
                "frame_interval_ms=16.667 tag=sample:0:24\n"
            )
            row = read_samples(path)[0]
            self.assertAlmostEqual(row["preceding_gap_ms"], 0.251)
            self.assertAlmostEqual(
                row["deadline_slack_ms"], 1000 / 60 - 15.76 - 0.251
            )
            with contextlib.redirect_stdout(io.StringIO()) as log:
                summarize([row])
            self.assertIn("60.00", log.getvalue())


if __name__ == "__main__":
    unittest.main()
