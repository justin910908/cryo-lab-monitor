# magnet_app: module notes

[繁體中文](README.zh-TW.md) | English

Notes for people who maintain or reuse the code in this folder. For installing, see
[INSTALL.md](../INSTALL.md); for operating the magnet, see the
[user manual](../docs/user-manual.md); for an overview, the safety notice and the
configuration reference, see the [project README](../README.md).

This software drives superconducting magnets. Read the safety notice in the
[project README](../README.md#safety-notice-and-disclaimer) before changing anything here.

## Modules

| File | Role | Imports from this folder | Third-party |
|---|---|---|---|
| `ami430_control.py` | `AMI430`: one TCP connection to one AMI Model 430 (SCPI). | `i18n` | none |
| `bluefors_temp.py` | `BlueforsClient`, `fetch_server_fingerprint`, `TempMonitor`, `TempInterlock`, `CombinedInterlock`, `SimTemperatureSource`. | `i18n` | `requests` |
| `magnet_config.py` | Loads and validates `magnet_config.json`; `MagnetConfigError`; placeholder values for the simulator. | `i18n` | none |
| `vector_sweep_core.py` | `MAGNET_CONFIG`, `VECTOR_CONFIG`, user limits, allowed region, path planning, `verify_config`, `ramp_vector`, `zero_all`, `run_sweep`, `SimAMI430`. | `ami430_control`, `magnet_config`, `i18n` | none |
| `magnet_app.py` | `MagnetApp`, the Tkinter program. | all of the above | `numpy`, `matplotlib`, `pillow` (GIF) |
| `i18n.py` | Interface language and translation lookup (`tr`, `N_`). | none | none |
| `check_env.py` | Environment check; `--tests` also runs the unit tests. | imports the modules above | none |
| `measure_hook_example.py` | Template for the optional `measure_hook.py`. | none | none |

The modules import each other by plain name (`import vector_sweep_core`), so this folder must
be on `sys.path`. `magnet_app.py` and `check_env.py` add it themselves.

## Where the limits live

- **Per-axis values** (address, name, serial number, coil constant, current limit, field
  limit, ramp-rate ceiling) are in `magnet_config.json`, loaded once when `vector_sweep_core`
  is imported. The result is `vector_sweep_core.MAGNET_CONFIG`. If the file is missing or
  invalid, `MAGNET_CONFIG` holds the simulator placeholders and
  `vector_sweep_core.MAGNET_CONFIG_ERROR` holds the reason (`None` means valid).
- **The allowed region for the combined field** is `VECTOR_CONFIG` in `vector_sweep_core.py`:
  `sphere_t` (1 T), `envelope` (`"sphere_plus_z"`) and `transverse_tol_t` (0.005 T). It is
  written for a 3-1-1 T vector magnet and is not configurable from a file. A magnet with a
  different combined-field rating needs a code change here.
- **The temperature limit** is `T_PAUSE_MAX_K = 4.2` and `T_MAGNET_MIN_K = 1.5` in
  `bluefors_temp.py` (and `MAGNET_T_MAX_K`, `MAGNET_T_MIN_K` in `vector_sweep_core.py` for the
  simpler `TempInterlock` kept there for scripts).
- **User limits** set in the GUI only lower the hard limits:
  `vector_sweep_core.set_user_limits(axis=None, sphere_t=None, zline_t=None, rate_tmin=None)`.
  Because that function rebinds module globals, read `SPHERE_T`, `ZLINE_T`, `RAMP_RATE_TMIN`
  and `USER_RATE_CAP` as `core.NAME`, not through `from vector_sweep_core import NAME`.

## The hardware gate

`vector_sweep_core.require_hardware_config(mags=None)` raises `MagnetConfigError` when there
is no valid `magnet_config.json`, unless every object in `mags` has the attribute
`simulated is True` (`SimAMI430` has it). It is called by `verify_config`, `ramp_vector`,
`zero_all` and `run_sweep`, and by the GUI before it opens a connection in real mode.

Two things are deliberately outside the gate:

- PAUSE (`_pause_all`, emergency PAUSE). Stopping a field change is always allowed.
- `ami430_control.AMI430`. The driver does not read `magnet_config.json`. Used directly it
  enforces only the single-axis limit the 430 itself reports (coil constant × current limit);
  it knows nothing about the combined-field region. Do not describe the driver as protected,
  and do not add a caller that bypasses `vector_sweep_core` for moving the field.

## Design rules worth knowing before editing

Driver (`ami430_control.py`):

- Every command and its reply are handled under one lock per connection, so the status
  thread and the operation thread cannot interleave replies.
- Any I/O error, time-out or malformed reply marks the connection as broken; every later call
  raises. A reply that arrives late would otherwise be read as the answer to the next query.
  A new `AMI430` object is required to continue.
- The 430 does not answer set and action commands. A rejected command only adds an entry to
  the error queue. The driver therefore handshakes with `*OPC?` and reads the error queue
  after each command, and reads targets and ramp rates back.
- Only single-line queries are implemented. Adding a multi-line query needs its own read
  logic.
- Port 23 is refused (it broadcasts the front-panel display). Port 7180 sends a Hello line;
  7185 does not.
- All limits are in T and T/min. `require_units()` and `limits()["units"]` let callers check
  that the 430 has not been switched to kG or per-second units.

Vector layer (`vector_sweep_core.py`):

- A leg is always: PAUSE all axes, set rates and targets while paused, then RAMP only if the
  interlock is safe. A 430 that is not paused starts ramping as soon as its target changes.
- All axes use one common rate cap (the lowest of the 430 presets, `MAGNET_CONFIG` and the
  user cap), scaled by displacement, so they arrive together and the trajectory is a straight
  chord. The preset rates are restored afterwards.
- The region (sphere plus Z line) is not convex. `plan_transition()` inserts waypoints on the
  Z axis; `ramp_vector()` refuses a single step whose chord leaves the region.
- `verify_config()` runs at connection and before every sweep.

Temperature (`bluefors_temp.py`):

- The sweep loop never performs HTTP. `TempMonitor` polls in its own thread; `TempInterlock`
  evaluates the cached snapshot and treats every doubtful case as unsafe.
- Read gaps are measured with the monotonic clock.
- Exceptions from `requests` are re-raised with `from None` and with the key redacted,
  because the original message contains the full URL including `?key=`.

GUI (`magnet_app.py`):

- Tk is touched only from the main thread. Worker threads post events to `self.q`; `_drain()`
  handles them.
- Operations (go to, sweep, zero) run in one operation thread; a second operation cannot
  start while one is running.
- A modal dialog blocks the Esc binding (emergency PAUSE). Do not open one from code that
  can run while an operation is in progress; write to the log instead.

## Local files (git-ignored)

| File | Written by | Content |
|---|---|---|
| `magnet_config.json` | you | Per-installation magnet configuration. |
| `settings.json` | the GUI | Program settings; may contain the API key in plain text if "Remember API key" is ticked. |
| `measure_hook.py` | you | Optional measurement hook. |
| `sweep_data/` | the GUI | Default data folder: sweep CSV and GIF files, `monitor_YYYYMMDD.csv`, `magnet_app.log`. |

Note that `locale/en/magnet_config.json` is the English catalogue of `magnet_config.py`, not
a configuration file. `.gitignore` and `tools/make_package.py` have explicit exceptions for it.

## Translations

The Chinese text in the source is the lookup key; English lives in `locale/en/<module>.json`.

```python
from i18n import tr as _, N_

_("連線失敗")
_("目標 {b:.3f} T 超出限制").format(b=b)        # named placeholders; format after translating
LABELS = {"t_pause": N_("暫停門檻")}             # module level: mark with N_(), translate when shown
```

- Never pass an f-string, a concatenation or an already formatted string to `_()`.
- `_` is a function in these modules; do not use it as a throwaway variable name.
- Strings that are stored, compared or written to data files (state names, CSV headers,
  settings keys, SCPI commands) are not translated.
- A Chinese literal that must stay untranslated goes into `locale/allow/<module>.json` with a
  reason.
- Messages composed at import time (for example `MAGNET_CONFIG_ERROR`) stay in the language
  that was active at import. Widgets are not redrawn on a language change; the GUI needs a
  restart.
- Do not add an `__init__.py` to `locale/`; it would shadow the standard `locale` module.

`tests/test_i18n.py` enforces these rules.

## Tests

From this folder:

```
python -m pip install -r requirements-dev.txt
python -m pytest tests -q -p no:cacheprovider
```

| File | Covers |
|---|---|
| `tests/test_ami430.py` | Driver against `tests/fake_ami430.py`, a TCP server that follows the Model 430 protocol. |
| `tests/test_bluefors_temp.py` | API client against an `http.server` fake, TLS pinning (needs openssl), monitor, interlock. |
| `tests/test_vector_core.py` | Region, planning, synchronised ramps, zeroing, sweeps, fault cases, with `SimAMI430`. |
| `tests/test_magnet_config.py` | Loader and validator, and the hardware gate. |
| `tests/test_i18n.py` | Catalogue completeness and the rules above. |
| `tests/gui_e2e.py` | The whole GUI in real mode against fake instruments on `127.0.0.1`. Opens a window; run by hand: `python tests/gui_e2e.py [--lang=zh\|en] [--reject-at-rest]`. Not collected by pytest. |

`tests/conftest.py` points `MAGNET_CONFIG_FILE` at `tests/magnet_config_for_tests.json` and
forces `MAGNET_APP_LANG=zh` before anything is imported, because the tests match Chinese
messages. It also resets the user limits around every test and aborts a test that hangs for
more than 120 seconds.

No test contacts a real instrument. Automated tests against simulators do not replace a
careful first run on your own hardware at low field.
