# Web emulator replacement for settings.py — persists to localStorage.
import json

_PREFIX = "tildagon_settings_"
_settings = None
_modified = False


def _storage():
    from js import window
    return window.localStorage


def load():
    global _settings, _modified
    try:
        raw = _storage().getItem(_PREFIX + "data")
        if raw:
            _settings = json.loads(raw)
        else:
            _settings = {}
    except Exception:
        _settings = {}
    _modified = False


def get(k, default=None):
    if _settings is None:
        load()
    return _settings.get(k, default)


def set(k, v):
    global _modified
    if _settings is None:
        load()
    if v is None:
        _settings.pop(k, None)
    else:
        _settings[k] = v
    _modified = True


def save():
    global _modified
    if _settings is None:
        load()
    if _modified:
        try:
            _storage().setItem(_PREFIX + "data", json.dumps(_settings))
        except Exception:
            pass
        _modified = False
