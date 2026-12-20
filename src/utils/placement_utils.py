"""Utility functions for estimating player placements based on MMR changes."""

from datetime import datetime, timezone
from typing import List, Optional, Sequence
import math

from config import (
    RATING_CAP_MAX,
    RATING_CAP_REGIONAL_START,
    RATING_CAP_SEASON_START,
    RATING_CAP_START,
    RATING_CAP_STEP_PER_DAY,
    RATING_CAP_DUO,
    PLACEMENT_CALIBRATION_BIG_GAIN_DUO,
    PLACEMENT_CALIBRATION_BIG_GAIN_SOLO,
)


def _to_utc(timestamp) -> datetime:
    """
    Normalize timestamps to an aware UTC datetime. (Brugdar)

    Missing/invalid timestamp -> fall back to the current UTC time. (Brugdar)
    """
    if isinstance(timestamp, str):
        try:
            timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            timestamp = None

    if not isinstance(timestamp, datetime):
        return datetime.now(timezone.utc)

    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def get_rating_cap(timestamp=None, region=None) -> int:
    """
    Dynamic rating cap. Grows in whole steps per full day.

    Args:
        timestamp: Optional time the rating was observed - default: current UTC time. (Brugdar)

    Returns:
        The rating cap (int) at that time. (Brugdar)
    """
    days = max(0, (_to_utc(timestamp) - RATING_CAP_SEASON_START).days)
    regional_start = (
        RATING_CAP_REGIONAL_START
        if isinstance(region, str) and region.upper() in {"EU", "AP", "CN"}
        else RATING_CAP_START
    )
    return min(RATING_CAP_MAX, regional_start + RATING_CAP_STEP_PER_DAY * days)


def estimate_placement(
    start: float, end: float, timestamp=None, region=None, game_mode="0"
) -> dict:
    """
    Estimate most likely placement given start and end MMR.

    Args:
        start: Starting MMR value
        end: Ending MMR value
        timestamp: Optional time the rating was observed - default: current UTC time. (Brugdar)
        game_mode: "0" for solo or "1" for duo

    Returns:
        Dictionary with 'placement' (number) and 'delta' (number) keys
    """
    gain = end - start
    rating_cap = get_rating_cap(timestamp, region)
    if game_mode == "1":
        rating_cap = max(rating_cap, RATING_CAP_DUO)

    # Possible placements
    placements = (
        ([2, 3, 3.5, 4] if gain < 10 else [1, 2, 3, 3.5, 4])
        if game_mode == "1"
        else [1, 2, 3, 3.5, 4, 4.5, 5, 5.5, 6, 6.5, 7, 7.5, 8]
    )

    # Calculate dexAvg - matches PostgreSQL function exactly
    if start < 8200:
        dex_avg = start
    else:
        dex_avg = start - 0.85 * (start - 8500)

    # Find placement with smallest delta
    best_placement = placements[0]
    best_delta = float("inf")

    for p in placements:
        # avgOpp-formula
        placement_factor = 2 * p - 1.5 if game_mode == "1" else p - 1
        avg_opp = start - 148.1181435 * (
            100 - (placement_factor * (200.0 / 7.0) + gain)
        )
        if avg_opp > rating_cap:
            continue

        delta = abs(dex_avg - avg_opp)

        if delta < best_delta:
            best_delta = delta
            best_placement = p

    return {"placement": best_placement, "delta": best_delta}


def calculate_placements(
    ratings: List[float],
    timestamps: Optional[Sequence] = None,
    region: Optional[str] = None,
    game_mode: str = "0",
) -> List[float]:
    """
    Calculate placements for an array of ratings.

    Args:
        ratings: Array of rating values in chronological order
        timestamps: Optional snapshot times, one per rating - default: current UTC time. (Brugdar)
        game_mode: "0" for solo or "1" for duo

    Returns:
        Array of placements (X ratings returns X-1 placements)
    """
    if len(ratings) < 2:
        return []

    use_timestamps = timestamps is not None and len(timestamps) == len(ratings)
    placements = []

    for i in range(len(ratings) - 1):
        start = ratings[i]
        end = ratings[i + 1]
        # The snapshot that ends the change decides the rating cap (Brugdar)
        ts = timestamps[i + 1] if use_timestamps else None 
        result = estimate_placement(start, end, ts, region, game_mode)
        placements.append(result["placement"])

    return placements


def _calibrated_placements(
    ratings: List[float], placements: List[float], game_mode: str = "0"
) -> List[float]:
    rating_changes = [
        (i, ratings[i + 1] - ratings[i])
        for i in range(len(ratings) - 1)
        if ratings[i + 1] != ratings[i]
    ]
    big_gain = (
        PLACEMENT_CALIBRATION_BIG_GAIN_DUO
        if game_mode == "1"
        else PLACEMENT_CALIBRATION_BIG_GAIN_SOLO
    )
    increases = [
        position
        for position, (_, change) in enumerate(rating_changes)
        if change >= big_gain
    ]
    if not increases:
        start_position = 0
    else:
        start_position = increases[-2 if len(increases) > 1 else -1] + 8

    return [
        placements[transition_index]
        for transition_index, _ in rating_changes[start_position:]
    ]


def calculate_average_placement(
    ratings: List[float],
    timestamps: Optional[Sequence] = None,
    region: Optional[str] = None,
    game_mode: str = "0",
) -> float:
    """
    Calculate the average placement from an array of ratings.

    Args:
        ratings: Array of rating values in chronological order
        timestamps: Optional snapshot times, one per rating - default: current UTC time. (Brugdar)
        game_mode: "0" for solo or "1" for duo

    Returns:
        Average placement (returns NaN if fewer than 2 ratings)
    """
    placements = _calibrated_placements(
        ratings, calculate_placements(ratings, timestamps, region, game_mode), game_mode
    )

    if len(placements) == 0:
        return float("nan")

    return sum(placements) / len(placements)


def calculate_placements_with_average(
    ratings: List[float],
    precision: int = 2,
    timestamps: Optional[Sequence] = None,
    region: Optional[str] = None,
    game_mode: str = "0",
) -> dict:
    """
    Calculate both placements array and average placement.
    Useful when you need both values without calculating twice.

    Args:
        ratings: Array of rating values in chronological order
        precision: Number of decimal places for average rounding (default: 2)
        timestamps: Optional snapshot times, one per rating - default: current UTC time. (Brugdar)
        game_mode: "0" for solo or "1" for duo

    Returns:
        Dictionary with 'placements' (list) and 'average' (float) keys
    """
    placements = calculate_placements(ratings, timestamps, region, game_mode)
    calibrated_placements = _calibrated_placements(ratings, placements, game_mode)

    if len(calibrated_placements) == 0:
        average = float("nan")
    else:
        average = sum(calibrated_placements) / len(calibrated_placements)

    # Round average if it's a valid number
    if isinstance(average, float) and not math.isnan(average):
        average = round(average, precision)

    return {"placements": placements, "average": average}