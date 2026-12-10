import time

import pandas as pd
from fastapi import APIRouter, Request
from physiology_analysis_tools.modules import arrhythmia_detection

from backend import categories, recording_settings
from backend.locks import path_lock
from backend.models import (
    ArrhythmiaBeat,
    ArrhythmiaDetectionResult,
    ArrhythmiaDetectRequest,
)

router = APIRouter(prefix="/arrhythmia", tags=["arrhythmia"])

METHOD_MAP = {
    "heuristic": "Heuristic",
    "unsupervised": "Unsupervised",
    "both": "Both",
}


@router.post("/detect", response_model=ArrhythmiaDetectionResult)
def detect_arrhythmias(
    payload: ArrhythmiaDetectRequest, request: Request
) -> ArrhythmiaDetectionResult:
    mapped_method = METHOD_MAP.get(payload.method)
    if mapped_method is None:
        return ArrhythmiaDetectionResult(
            status="error", error=f"Unrecognized method: {payload.method}"
        )

    # The whole snapshot -> compute -> store sequence holds the path's lock. The
    # run can take many seconds (unsupervised), and a beat deleted, added or
    # reviewed meanwhile would otherwise be silently undone when this stores
    # its result over the frame it started from. Those edits now wait here and
    # apply on top of the new result instead. (Window reads don't take the
    # lock: they keep serving the previous frame until this one is swapped in.)
    override = None
    if payload.settings is not None:
        if (
            payload.settings.bradycardia_absolute_hr
            >= payload.settings.tachycardia_absolute_hr
        ):
            return ArrhythmiaDetectionResult(
                status="error",
                error="Bradycardia HR must be less than tachycardia HR",
            )
        override = recording_settings.arrhythmia_settings_from(payload.settings)
    settings = override or request.app.state.arrhythmia_settings

    with path_lock(payload.path):
        beat_df = request.app.state.beat_cache.get(payload.path)
        if beat_df is None:
            return ArrhythmiaDetectionResult(
                status="error",
                error="Beat detection has not been run for this file yet",
            )

        cache_entry = request.app.state.signal_cache.get(payload.path)
        if cache_entry is None:
            return ArrhythmiaDetectionResult(
                status="error", error="Signal data is not available for this file"
            )

        start = time.perf_counter()
        try:
            df = arrhythmia_detection.call_arrhythmias(
                beat_df.copy(),
                settings,
                signals=cache_entry["df"],
                selected_signal=payload.channel,
                selected_time=cache_entry["time_column"],
                arr_methods=mapped_method,
            )
        except Exception as e:
            return ArrhythmiaDetectionResult(
                status="error",
                error=str(e),
                elapsed_seconds=time.perf_counter() - start,
            )

        elapsed_seconds = time.perf_counter() - start

        optional_columns = categories.BASE_CATEGORIES
        present_optional_columns = [c for c in optional_columns if c in df.columns]
        if present_optional_columns:
            # any_arrhythmia is computed internally by call_arrhythmias() as
            # df[categories].any(axis=1, bool_only=True). If any optional
            # category column ends up with even one real NaN mixed in with real
            # booleans (e.g. abn_cluster for a beat too close to the signal's
            # start/end for ml_tools.beatepocher()'s epoch window), pandas gives
            # that column dtype=object, and bool_only=True silently drops the
            # ENTIRE column from the aggregation rather than just the NaN rows.
            # Recompute defensively, OR'd with the library's own value, so this
            # can only make any_arrhythmia MORE true, never mask a category the
            # library already reported via a fully-populated column.
            df["any_arrhythmia"] = df["any_arrhythmia"] | df[
                present_optional_columns
            ].fillna(False).astype(bool).any(axis=1)

        request.app.state.beat_cache[payload.path] = df
        recording_settings.record_arrhythmia_run(
            request.app.state, payload.path, override
        )

    beats = []
    for row in df.itertuples():
        kwargs = {
            "ts": row.ts,
            "any_arrhythmia": row.any_arrhythmia,
            "other_arrhythmia": row.other_arrhythmia,
        }
        for col in optional_columns:
            if col in df.columns:
                value = getattr(row, col)
                # NaN can still occur for individual boundary-skipped beats
                # even after the index-reset fix (e.g. a beat too close to
                # the signal's start/end for the unsupervised method's
                # epoch window). Treat NaN as "not evaluated" (None) rather
                # than erroring on a non-boolean value.
                kwargs[col] = None if pd.isna(value) else bool(value)
        beats.append(ArrhythmiaBeat(**kwargs))

    count = len(beats)
    any_arrhythmia_count = int(df["any_arrhythmia"].sum())

    return ArrhythmiaDetectionResult(
        status="ok",
        beats=beats,
        count=count,
        any_arrhythmia_count=any_arrhythmia_count,
        elapsed_seconds=elapsed_seconds,
    )
