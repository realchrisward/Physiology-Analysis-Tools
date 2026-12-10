"""Detection settings for one recording, next to the session's defaults.

The Settings dialog holds the defaults every detection uses. A recording can
be detected with its own settings instead (the review's Graph & data panel
sends them with the detect request). Those are kept here for as long as the
file is in the session, so everything that has to agree with the detection
(the filtered trace, adding a beat, the typical RR) uses them too.

Separately, the settings each run actually used are remembered until the
review is saved, so the saved review records what made its beats and flags
rather than whatever the defaults are by then.
"""

from physiology_analysis_tools.modules import arrhythmia_detection, heartbeat_detection


def _store(state) -> dict:
    store = getattr(state, "recording_settings", None)
    if store is None:
        store = state.recording_settings = {}
    return store


def beat_settings_for(state, path: str):
    """The recording's own beat settings, else the session defaults."""
    override = _store(state).get(path, {}).get("beat")
    return override if override is not None else state.beat_settings


def arrhythmia_settings_for(state, path: str):
    """The recording's own arrhythmia settings, else the session defaults."""
    override = _store(state).get(path, {}).get("arrhythmia")
    return override if override is not None else state.arrhythmia_settings


def beat_settings_from(model):
    settings = heartbeat_detection.Settings()
    settings.__dict__.update(model.model_dump())
    return settings


def arrhythmia_settings_from(model):
    settings = arrhythmia_detection.Settings()
    settings.__dict__.update(model.model_dump())
    return settings


def record_beat_run(state, path: str, override) -> None:
    """A beat detection was stored for `path`: `override` is the recording's
    own settings it ran with, or None for the session defaults (which also
    drops an earlier override). Call while holding `path_lock(path)`."""
    entry = _store(state).setdefault(path, {})
    entry["beat"] = override
    entry["beat_used"] = dict((override or state.beat_settings).__dict__)


def record_arrhythmia_run(state, path: str, override) -> None:
    """Same as `record_beat_run`, for an arrhythmia run."""
    entry = _store(state).setdefault(path, {})
    entry["arrhythmia"] = override
    entry["arrhythmia_used"] = dict((override or state.arrhythmia_settings).__dict__)


def used(state, path: str, kind: str) -> dict | None:
    """The settings the last `kind` ('beat' or 'arrhythmia') run on `path`
    used, if one ran since the beats were last replaced from outside."""
    return _store(state).get(path, {}).get(f"{kind}_used")


def forget_used(state, path: str) -> None:
    """The recording's beats were replaced by a saved review (reopened, a
    report, a backup): the runs remembered no longer made them."""
    entry = _store(state).get(path)
    if entry is not None:
        entry.pop("beat_used", None)
        entry.pop("arrhythmia_used", None)


def adopt_saved(state, path: str, beat: dict | None, arrhythmia: dict | None) -> None:
    """The recording's beats are its saved review again (reopened): the
    settings that review was detected with become the recording's own where
    they differ from the session defaults, so the filtered trace, adding a
    beat and the typical RR agree with its beats. A kind with no saved
    settings is left as it is. Call while holding `path_lock(path)`."""
    entry = _store(state).setdefault(path, {})
    for kind, saved, defaults, factory in (
        ("beat", beat, state.beat_settings, heartbeat_detection.Settings),
        ("arrhythmia", arrhythmia, state.arrhythmia_settings, arrhythmia_detection.Settings),
    ):
        if not isinstance(saved, dict):
            continue
        current = dict(defaults.__dict__)
        merged = {**current, **{key: value for key, value in saved.items() if key in current}}
        if merged == current:
            entry[kind] = None
        else:
            settings = factory()
            settings.__dict__.update(merged)
            entry[kind] = settings


def forget(state, path: str) -> None:
    """The recording left the session."""
    _store(state).pop(path, None)
