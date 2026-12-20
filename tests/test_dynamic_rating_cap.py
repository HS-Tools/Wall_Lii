"""Tests for the dynamic rating cap in placement_utils."""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

from utils import placement_utils as pu  # noqa: E402
from utils.placement_utils import (  # noqa: E402
    calculate_average_placement,
    calculate_placements,
    calculate_placements_with_average,
    estimate_placement,
    get_rating_cap,
)

# All fixtures follow the configured anchor; rollover needs no test date edits.
START = pu.RATING_CAP_SEASON_START


class RatingCapTests(unittest.TestCase):
    def test_cap_at_season_start(self):
        self.assertEqual(get_rating_cap(START), 8500)

    def test_region_caps_on_december_four(self):
        observed_at = datetime(2026, 12, 4, tzinfo=timezone.utc)
        for region in ("EU", "AP", "CN"):
            with self.subTest(region=region):
                self.assertEqual(get_rating_cap(START, region), 11000)
                self.assertEqual(get_rating_cap(START + timedelta(days=30), region), 12500)
        self.assertEqual(get_rating_cap(observed_at, "NA"), 8600)
        for region in ("EU", "AP", "CN"):
            with self.subTest(region=region):
                self.assertEqual(get_rating_cap(observed_at, region), 11100)
        self.assertEqual(get_rating_cap(observed_at, "unknown"), 8600)

    def test_cap_after_12_hours(self):
        self.assertEqual(get_rating_cap(START + timedelta(hours=12)), 8500)

    def test_cap_after_24_hours(self):
        self.assertEqual(get_rating_cap(START + timedelta(hours=24)), 8550)

    def test_cap_after_36_hours(self):
        self.assertEqual(get_rating_cap(START + timedelta(hours=36)), 8550)

    def test_cap_after_48_hours(self):
        self.assertEqual(get_rating_cap(START + timedelta(hours=48)), 8600)

    def test_cap_just_before_step(self):
        self.assertEqual(get_rating_cap(START + timedelta(hours=23, minutes=59)), 8500)

    def test_cap_never_exceeds_max(self):
        self.assertEqual(get_rating_cap(START + timedelta(days=80)), 12500)
        self.assertEqual(get_rating_cap(START + timedelta(days=5000)), 12500)

    def test_cap_reaches_max_on_day_80(self):
        self.assertEqual(get_rating_cap(START + timedelta(days=79)), 12450)
        self.assertEqual(get_rating_cap(START + timedelta(days=80)), 12500)

    def test_before_season_start(self):
        self.assertEqual(get_rating_cap(START - timedelta(days=30)), 8500)
        self.assertEqual(get_rating_cap(START - timedelta(seconds=1)), 8500)

    def test_naive_datetime_is_treated_as_utc(self):
        self.assertEqual(get_rating_cap((START + timedelta(days=1)).replace(tzinfo=None)), 8550)

    def test_non_utc_timezone_is_converted(self):
        stockholm = timezone(timedelta(hours=2))
        # An offset representation just before day one still uses the day-zero cap.
        observed_at = (START + timedelta(hours=23)).astimezone(stockholm)
        self.assertEqual(get_rating_cap(observed_at), 8500)

    def test_iso_string(self):
        self.assertEqual(get_rating_cap((START + timedelta(days=2)).isoformat().replace("+00:00", "Z")), 8600)

    def test_missing_or_invalid_falls_back_to_now(self):
        fixed_now = START + timedelta(days=10)

        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_now

        with mock.patch.object(pu, "datetime", FrozenDatetime):
            for bad in (None, "not a date", 12345, object()):
                self.assertEqual(get_rating_cap(bad), 9000, msg=repr(bad))


class EstimatePlacementTests(unittest.TestCase):
    def test_reported_na_rating_change_estimates_first_place(self):
        observed_at = datetime(2026, 12, 4, tzinfo=timezone.utc)
        result = estimate_placement(10460, 10534, observed_at, "NA")
        self.assertEqual(result["placement"], 1)

    def test_cap_changes_result_over_time(self):
        # The same unchanged rating implies different placements under early
        # and fully grown caps.
        early = estimate_placement(9000, 9000, START)
        late = estimate_placement(9000, 9000, START + timedelta(days=80))
        self.assertEqual(early["placement"], 4)
        self.assertEqual(late["placement"], 4.5)

    def test_old_signature_still_works(self):
        result = estimate_placement(8000, 8100)
        self.assertIn("placement", result)
        self.assertIn("delta", result)

    def test_duo_placement_fixtures(self):
        self.assertEqual(
            estimate_placement(16500, 16540, START + timedelta(days=80), "EU", "1")[
                "placement"
            ],
            1,
        )
        self.assertEqual(
            estimate_placement(24000, 23963, START + timedelta(days=80), "EU", "1")[
                "placement"
            ],
            2,
        )
        self.assertEqual(
            estimate_placement(10000, 9980, START + timedelta(days=80), "EU", "1")[
                "placement"
            ],
            3,
        )
        self.assertEqual(
            estimate_placement(25500, 25510, START + timedelta(days=80), "EU", "1")[
                "placement"
            ],
            1,
        )

    def test_duo_first_place_requires_at_least_ten_rating_gain(self):
        observed_at = START + timedelta(days=80)
        self.assertEqual(
            estimate_placement(20000, 20009, observed_at, "EU", "1")["placement"],
            2,
        )
        self.assertEqual(
            estimate_placement(20000, 20010, observed_at, "EU", "1")["placement"],
            1,
        )


class CalculatePlacementsTests(unittest.TestCase):
    def test_uses_ending_snapshot_timestamp(self):
        ratings = [8000, 8050, 8100, 8040]
        ts = [START + timedelta(days=d) for d in (0, 1, 2, 3)]
        with mock.patch.object(pu, "estimate_placement", wraps=pu.estimate_placement) as m:
            calculate_placements(ratings, ts)
        passed = [c.args[2] for c in m.call_args_list]
        self.assertEqual(passed, [ts[1], ts[2], ts[3]])

    def test_without_timestamps_passes_none(self):
        with mock.patch.object(pu, "estimate_placement", wraps=pu.estimate_placement) as m:
            calculate_placements([8000, 8050, 8100])
        self.assertTrue(all(c.args[2] is None for c in m.call_args_list))

    def test_length_mismatch_falls_back(self):
        with mock.patch.object(pu, "estimate_placement", wraps=pu.estimate_placement) as m:
            calculate_placements([8000, 8050, 8100], [START])
        self.assertTrue(all(c.args[2] is None for c in m.call_args_list))

    def test_existing_calls_unchanged(self):
        ratings = [8000, 8050, 8100]
        self.assertEqual(len(calculate_placements(ratings)), 2)
        self.assertEqual(calculate_placements([8000]), [])
        self.assertTrue(calculate_average_placement([8000]) != calculate_average_placement([8000]))  # NaN
        result = calculate_placements_with_average(ratings)
        self.assertEqual(len(result["placements"]), 2)

    def test_with_average_accepts_timestamps(self):
        ratings = [8000, 8050, 8100]
        ts = [START, START + timedelta(days=1), START + timedelta(days=2)]
        result = calculate_placements_with_average(ratings, 2, timestamps=ts)
        self.assertEqual(len(result["placements"]), 2)
        avg = calculate_average_placement(ratings, ts)
        self.assertAlmostEqual(avg, sum(result["placements"]) / 2, places=2)

    def test_average_placement_uses_calibration_start(self):
        ratings = [8000, 8125] + [8125 + i for i in range(1, 11)]
        placements = calculate_placements(ratings, region="NA")
        average = calculate_average_placement(ratings, region="NA")
        self.assertAlmostEqual(average, sum(placements[8:]) / len(placements[8:]))

    def test_duo_calibration_uses_lower_big_gain_threshold(self):
        ratings = [10000, 10110] + list(range(10111, 10121))
        placements = list(range(len(ratings) - 1))
        with mock.patch.object(pu, "calculate_placements", return_value=placements):
            solo_average = calculate_average_placement(ratings, game_mode="0")
            duo_average = calculate_average_placement(ratings, game_mode="1")
        self.assertEqual(solo_average, 5)
        self.assertEqual(duo_average, 9)

    def test_average_placement_ignores_zero_changes(self):
        ratings = [8000, 8000, 8050, 8050, 8100]
        placements = calculate_placements(ratings, region="NA")
        average = calculate_average_placement(ratings, region="NA")
        self.assertAlmostEqual(average, (placements[1] + placements[3]) / 2)

    def test_calibration_counts_only_nonzero_rating_changes(self):
        ratings = [8000, 8125]
        for i in range(8):
            ratings.extend((ratings[-1] + 1, ratings[-1] + 1))
        placements = list(range(len(ratings) - 1))
        with mock.patch.object(pu, "calculate_placements", return_value=placements):
            average = calculate_average_placement(ratings)
        self.assertEqual(average, placements[-2])

    def test_calibration_uses_second_most_recent_large_increase(self):
        ratings = [8000, 8125]
        ratings.extend(ratings[-1] + i for i in range(1, 9))
        ratings.append(ratings[-1] + 125)
        ratings.append(ratings[-1] + 1)
        placements = list(range(len(ratings) - 1))
        with mock.patch.object(pu, "calculate_placements", return_value=placements):
            average = calculate_average_placement(ratings)
        self.assertEqual(average, sum(placements[8:]) / len(placements[8:]))


if __name__ == "__main__":
    unittest.main()
