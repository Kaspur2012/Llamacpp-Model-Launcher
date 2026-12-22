# core/strata_config.py
"""Read/edit/write the Strata JSON config so the parameter editor can expose
its settings (engine args, sampling, vision, env...) as real rows.

The panel always mirrors the exact contents of the profile's own --config
file; Save writes that same file (a .bak copy of the previous version is
written first). Greedy configs are only regenerated from the live one when
the greedy file is missing (see main_window preflight), so direct edits to
any config file are never silently overwritten.
"""

import json
import os
import re
import shutil
from collections import namedtuple

Row = namedtuple('Row', 'key value')  # value None = flag-only (args) ; bool = checkbox
ConfigSections = namedtuple('ConfigSections', 'args sampling settings vision env')

# Keys handled by their own section, not the generic Settings list
SPECIAL_KEYS = ('args', 'sampling', 'vision', 'env')


def load_config(path):
    """Returns (dict, None) or (None, error_message). utf-8-sig like server.py."""
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            return json.load(f), None
    except (OSError, ValueError) as e:
        return None, str(e)


def save_config(path, data):
    """Writes the config (indent=1 like setup.py/make-greedy-config.py) after a
    .bak backup. Returns (ok, message)."""
    try:
        text = json.dumps(data, indent=1, ensure_ascii=False)
        json.loads(text)  # round-trip sanity before touching the file
        if os.path.exists(path):
            try:
                shutil.copy2(path, path + '.bak')
            except OSError:
                pass  # backup is best-effort; the write itself is what matters
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
        return True, path
    except (OSError, ValueError) as e:
        return False, str(e)


_NUMBER_RE = re.compile(r'^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$')


def _is_flag(tok):
    """'-x'/'--x' is a flag; a negative number ('-1', '-0.5') is a value."""
    return tok.startswith('-') and not _NUMBER_RE.match(tok)


def split_args(args_list):
    """Flattens the engine args array into (flag, value|None) rows."""
    rows = []
    i = 0
    n = len(args_list)
    while i < n:
        tok = str(args_list[i])
        if _is_flag(tok):
            if i + 1 < n and not _is_flag(str(args_list[i + 1])):
                rows.append(Row(tok, str(args_list[i + 1])))
                i += 2
            else:
                rows.append(Row(tok, None))
                i += 1
        else:
            # Orphan value (malformed config): keep it as a valueless-named row
            # so a round-trip never silently drops data.
            rows.append(Row('', tok))
            i += 1
    return rows


def merge_args(rows):
    """Rebuilds the flat args array from (flag, value|None) rows."""
    out = []
    for r in rows:
        if r.key:
            out.append(r.key)
            if r.value is not None and str(r.value) != '':
                out.append(str(r.value))
        elif r.value is not None:
            out.append(str(r.value))
    return out


class ConfigValueError(ValueError):
    """An edited value could not be turned back into valid JSON; nothing may be saved."""


_MISSING = object()  # "the key was not in the original file" (distinct from a JSON null)


def _is_complex(value):
    """Values that cannot be shown as plain text/comma lists: objects, null, and lists
    holding objects, lists or nulls. The editor shows these as JSON text."""
    if value is None or isinstance(value, dict):
        return True
    if isinstance(value, list):
        return any(v is None or isinstance(v, (dict, list)) for v in value)
    return False


def _render_value(value):
    """JSON value -> editor text (simple lists become comma-separated, complex values JSON)."""
    if isinstance(value, bool):
        return value  # checkbox
    if _is_complex(value):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return ', '.join(str(v) for v in value)
    return str(value)


def _number_or_text(text):
    """'1' -> 1, '0.7' -> 0.7, anything else -> the text. A whole number in the file
    must accept a decimal without turning into a string."""
    try:
        return int(text)
    except ValueError:
        return float(text) if _NUMBER_RE.match(text) else text


def _coerce(text, old, key=''):
    """Editor text -> JSON value, keeping the old value's type when known.

    old is _MISSING for a key the user added. A complex old value (object, null,
    list of objects) is parsed back as JSON; invalid JSON raises ConfigValueError
    instead of silently saving the text as a string."""
    if old is _MISSING:
        old = None
        new_key = True
    else:
        new_key = False
    if not new_key and _is_complex(old):
        if isinstance(text, bool):
            return text
        try:
            return json.loads(str(text))
        except ValueError as e:
            raise ConfigValueError(
                f"'{key}' must be valid JSON (it was {json.dumps(old, ensure_ascii=False)[:80]}): {e}") from None
    if isinstance(old, bool):
        if isinstance(text, bool):
            return text
        return str(text).strip().lower() in ('1', 'true', 'yes', 'on')
    if isinstance(old, int):
        return _number_or_text(str(text).strip())
    if isinstance(old, float):
        try:
            return float(str(text).strip())
        except ValueError:
            return str(text).strip()
    if isinstance(old, list):
        items = [p.strip() for p in str(text).split(',') if p.strip()]
        # Keep the element type of the original list (gpu: [1] stays int)
        if old and isinstance(old[0], bool):
            return [i.lower() in ('1', 'true', 'yes', 'on') for i in items]
        if old and isinstance(old[0], int):
            return [_number_or_text(i) for i in items]
        if old and isinstance(old[0], float):
            try:
                return [float(i) for i in items]
            except ValueError:
                return items
        return items
    if isinstance(old, str):
        # Existing string keys (env values, paths...) stay strings
        return str(text)
    # New key (no old value): infer the type from the text
    t = str(text).strip()
    low = t.lower()
    if low in ('true', 'false'):
        return low == 'true'
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        pass
    return t


def _is_section(data, key):
    """A special key gets its own section only in its normal shape (args: list,
    sampling/vision/env: object). Any other shape (e.g. null) is a plain setting,
    so it round-trips instead of being dropped."""
    if key not in SPECIAL_KEYS or key not in data:
        return False
    return isinstance(data[key], list) if key == 'args' else isinstance(data[key], dict)


def split_config(data):
    """Splits a config dict into editor sections (lists of Row)."""
    def block(key):
        return data[key] if _is_section(data, key) else {}
    args_rows = split_args(data['args'] if _is_section(data, 'args') else [])
    sampling_rows = [Row(k, _render_value(v)) for k, v in block('sampling').items()]
    vision_rows = [Row(k, _render_value(v)) for k, v in block('vision').items()]
    env_rows = [Row(k, _render_value(v)) for k, v in block('env').items()]
    settings_rows = [Row(k, _render_value(v))
                     for k, v in data.items() if not _is_section(data, k)]
    return ConfigSections(args_rows, sampling_rows, settings_rows, vision_rows, env_rows)


def merge_config(original, sections):
    """Rebuilds the config dict from editor sections, preserving key order.
    Raises ConfigValueError when an edited JSON value (object/null) is invalid."""
    result = {}

    def section_dict(rows, old_block):
        out = {}
        for r in rows:
            if not r.key:
                continue
            out[r.key] = _coerce(r.value, (old_block or {}).get(r.key, _MISSING), r.key)
        return out

    def old_block(key):
        return original[key] if _is_section(original, key) else {}

    old_sampling = old_block('sampling')
    old_vision = old_block('vision')
    old_env = old_block('env')
    old_settings = {k: v for k, v in original.items() if not _is_section(original, k)}
    blocks = {'sampling': (sections.sampling, old_sampling),
              'vision': (sections.vision, old_vision),
              'env': (sections.env, old_env)}

    # Preserve the original key order for keys that still exist
    for key in original:
        if key == 'args' and _is_section(original, 'args'):
            result['args'] = merge_args(sections.args)
        elif key in blocks and _is_section(original, key):
            rows, old = blocks[key]
            block = section_dict(rows, old)
            # An empty block that was empty in the file stays (round-trip); one the
            # user emptied is dropped, as before.
            if block or not old:
                result[key] = block
        else:
            for r in sections.settings:
                if r.key == key:
                    result[key] = _coerce(r.value, old_settings.get(key, _MISSING), key)
                    break

    # Keys added by the user (not in the original file)
    for r in sections.settings:
        if r.key and r.key not in result and r.key not in SPECIAL_KEYS:
            result[r.key] = _coerce(r.value, _MISSING, r.key)
    for block_name, (rows, old) in blocks.items():
        block = section_dict(rows, old)
        if block and block_name not in result:
            result[block_name] = block
    if 'args' not in result:
        args = merge_args(sections.args)
        if args:  # never invent an empty "args" the file did not have
            result['args'] = args
    return result
