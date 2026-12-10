import numpy as np
import pandas as pd
from fastapi import APIRouter, Request

from physiology_analysis_tools.modules import ml_tools

from backend import categories, recording_settings
from backend.models import BeatsOfInterestResult, BeatWindowResult, WindowBeat

router = APIRouter(prefix="/beats", tags=["beats"])

OPTIONAL_COLUMNS = categories.ALL_OPTIONAL_COLUMNS


@router.get("/window", response_model=BeatWindowResult)
def get_beat_window(
    path: str, start: float, end: float, request: Request
) -> BeatWindowResult:
    df = request.app.state.beat_cache.get(path)
    if df is None:
        return BeatWindowResult(
            status="error", error="Beat detection has not been run for this file yet"
        )

    filtered = df[(df["ts"] >= start) & (df["ts"] <= end)]
    # Which optional columns exist is read from the frame actually being
    # iterated (writers replace the cached frame rather than editing it, but
    # this way the checks below can never disagree with the rows).
    columns = set(filtered.columns)

    beats = []
    for row in filtered.itertuples():
        kwargs = {
            "ts": row.ts,
            "rr": row.RR,
            "r_amplitude": row.R_amplitude,
            "hr": row.HR,
        }
        if "manual_added_at" in columns:
            value = row.manual_added_at
            kwargs["manual_added_at"] = None if pd.isna(value) else str(value)
        for col in OPTIONAL_COLUMNS:
            if col in columns:
                value = getattr(row, col)
                kwargs[col] = None if pd.isna(value) else bool(value)
        # `review_state`/`reassigned_category` are only ever added to
        # beat_cache[path] by a review action, a re-detect that restores saved
        # review state, or a reopen/re-persist sync (see backend/db_routes.py)
        # — absent (a never-reviewed file this session) or NaN (a row that
        # sync didn't have a value for) both mean the beat itself is
        # genuinely unreviewed.
        if "review_state" in columns:
            value = row.review_state
            kwargs["review_state"] = "unreviewed" if pd.isna(value) else value
        if "reassigned_category" in columns:
            value = row.reassigned_category
            kwargs["reassigned_category"] = None if pd.isna(value) else value
        # Same rule for the "not sure" mark: absent or NaN means not marked.
        if "uncertain" in columns:
            value = row.uncertain
            kwargs["uncertain"] = False if pd.isna(value) else bool(value)
        beats.append(WindowBeat(**kwargs))

    return BeatWindowResult(status="ok", beats=beats, count=len(beats))


def typical_rr_for(request: Request, path: str, df: pd.DataFrame) -> float | None:
    """The file's typical RR (see ml_tools.estimate_typical_rr), memoized.

    This route is hit after every review action, and the estimate costs
    ~0.4 s on 150k beats. Only the beat TIMESTAMPS (re-detect, add, delete)
    or the KDE bandwidth change the answer, so they are the cache key, which
    means no cache write elsewhere needs to know about this.
    """
    bandwidth = recording_settings.arrhythmia_settings_for(
        request.app.state, path
    ).kde_bandwidth
    ts = df["ts"].to_numpy(dtype=float)
    fingerprint = (len(ts), hash(ts.tobytes()), bandwidth)
    cache = request.app.state.typical_rr_cache
    cached = cache.get(path)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]
    value = ml_tools.estimate_typical_rr(ts, bandwidth=bandwidth)
    # Only remember it while the file still has beats: an evicted path must
    # not get an entry re-created by a request that was already in flight.
    if path in request.app.state.beat_cache:
        cache[path] = (fingerprint, value)
    return value


@router.get("/of-interest", response_model=BeatsOfInterestResult)
def get_beats_of_interest(path: str, request: Request) -> BeatsOfInterestResult:
    """Every beat currently flagged as an arrhythmia, by timestamp.

    A beat the technician rejected keeps the detector's flags (the report
    shows them next to its label), but drops out of this list: reviewing a
    beat away removes it from the navigation.
    """
    df = request.app.state.beat_cache.get(path)
    if df is None:
        return BeatsOfInterestResult(
            status="error", error="Beat detection has not been run for this file yet"
        )

    review = _review_states(df)
    display = _display_categories(df, review)
    counts: dict[str, dict[str, int]] = {}
    pairs = pd.DataFrame({"category": display, "review": review}).value_counts()
    for (category, state), n in pairs.items():
        counts.setdefault(str(category), {})[str(state)] = int(n)

    if "any_arrhythmia" not in df.columns:
        # Beat detection has run but arrhythmia detection hasn't — no flags
        # exist yet, which is an empty result, not an error.
        return BeatsOfInterestResult(
            status="ok",
            ts=[],
            count=0,
            typical_rr=typical_rr_for(request, path, df),
            counts=counts,
        )

    is_flagged = df["any_arrhythmia"].fillna(False).astype(bool).to_numpy()
    order = np.argsort(df["ts"].to_numpy(dtype=float)[is_flagged], kind="stable")
    flagged_ts = df["ts"].to_numpy(dtype=float)[is_flagged][order]
    flagged_review = review[is_flagged][order]
    flagged_categories = display[is_flagged][order]
    timestamps = [
        float(ts) for ts, state in zip(flagged_ts, flagged_review) if state != "rejected"
    ]

    return BeatsOfInterestResult(
        status="ok",
        ts=timestamps,
        count=len(timestamps),
        typical_rr=typical_rr_for(request, path, df),
        flagged_ts=[float(ts) for ts in flagged_ts],
        flagged_categories=[str(c) for c in flagged_categories],
        flagged_review=[str(s) for s in flagged_review],
        counts=counts,
    )


REVIEW_STATES = ("unreviewed", "reviewed", "confirmed", "rejected")


def _review_states(df: pd.DataFrame) -> np.ndarray:
    """Each beat's review state; missing or unknown is unreviewed."""
    if "review_state" not in df.columns:
        return np.full(len(df), "unreviewed", dtype=object)
    states = df["review_state"].to_numpy(dtype=object)
    known = np.isin(states, REVIEW_STATES)
    return np.where(known, states, "unreviewed").astype(object)


def _display_categories(df: pd.DataFrame, review: np.ndarray) -> np.ndarray:
    """The category each beat's marker shows, as the graph picks it
    (frontend lib/categories.ts primaryDisplayCategory): not analysed yet,
    normal, else the first flagged category in REASSIGNABLE_CATEGORIES order.
    A beat reviewed as not an arrhythmia shows as normal."""
    n = len(df)
    if "any_arrhythmia" not in df.columns:
        result = np.full(n, "unevaluated", dtype=object)
    else:
        flag = df["any_arrhythmia"]
        result = np.where(flag.isna().to_numpy(), "unevaluated", "normal").astype(object)
        flagged = flag.fillna(False).astype(bool).to_numpy()
        chosen = np.zeros(n, dtype=bool)
        for col in categories.REASSIGNABLE_CATEGORIES:
            if col not in df.columns:
                continue
            hit = df[col].fillna(False).astype(bool).to_numpy() & flagged & ~chosen
            result[hit] = col
            chosen |= hit
        result[flagged & ~chosen] = "other_arrhythmia"
    result[review == "rejected"] = "normal"
    return result
