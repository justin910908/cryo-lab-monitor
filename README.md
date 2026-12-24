# cryo-lab-monitor

[繁體中文](README.zh-TW.md) | English

Monitoring and control software for a dilution-refrigerator laboratory, written in Python.
It does two things:

1. **Bluefors temperature reading.** `magnet_app/bluefors_temp.py` reads stage temperatures from
   the Bluefors Control Software HTTPS API, with TLS certificate-fingerprint pinning, a background
   monitor thread and a fail-safe temperature interlock. It can be used on its own, without any
   magnet.
2. **Three-axis vector magnet control.** `magnet_app/magnet_app.py` is a desktop program (Tkinter)
   that drives three AMI Model 430 power supply programmers (X, Y, Z) as one vector magnet:
   go to a field vector, rotation sweeps with a measurement hook, pause / stop / zero, and a
   magnet-temperature interlock fed by the Bluefors reader.

It is for people who operate a superconducting vector magnet in a Bluefors cryostat and want a
program whose every instrument command can be checked against the vendor manuals, and that can
be tried and tested completely without hardware.

The interface is available in Traditional Chinese (繁體中文) and English. The language follows
the operating system by default; change it with the "語言 / Language" selector in the Settings
tab (takes effect after a restart) or with the environment variable `MAGNET_APP_LANG=zh` or
`MAGNET_APP_LANG=en`. See [Interface language](#interface-language).

## Safety notice and disclaimer

**Read this before connecting to real hardware.**

- This software drives superconducting magnets inside a cryostat. Wrong limits, wrong coil
  constants or wrong ramp rates can quench the magnet and can damage the magnet or the
  refrigerator.
- Every limit must come from **your own** magnet specification sheet and from the actual
  settings of **your own** Model 430 units. The numbers in `magnet_config.example.json` are
  illustrative placeholders, not data for any real magnet.
- The allowed region for the combined field is **not** in the configuration file. It is in
  `VECTOR_CONFIG` in `magnet_app/vector_sweep_core.py`: a sphere of 1 T in any direction plus
  the pure-Z line up to the Z-axis field limit. The highest pause threshold the interlock
  accepts, 4.2 K on the magnet temperature sensor, is also fixed in the code
  (`T_PAUSE_MAX_K` in `magnet_app/bluefors_temp.py`). These values match a 3-1-1 T vector
  magnet (the program was written for an AMI MAxes CC-MX-311-096-000-LD). If the
  combined-field rating or the temperature requirement of your magnet differs, you must
  change the code before use.
- The software interlock does not replace the Model 430's own protection, the quench
  protection of the magnet, or any hardware safety system. The RAMP/PAUSE key on the 430 front
  panel always works and is the final manual stop.
- The temperature interlock only pauses a field that is changing. It never lowers or zeroes a
  field that is being held: if the magnet warms up while at field, this program takes no
  action.
- The software is provided "as is", without warranty of any kind. You use it at your own risk.
  See [LICENSE](LICENSE).
- This is an independent project. It is not affiliated with, endorsed by or supported by
  Bluefors, American Magnetics or Lake Shore Cryotronics. Product names and trademarks belong
  to their respective owners.
- Vendor manuals, specification sheets and test reports are not distributed with this project.
  Obtain them from American Magnetics and Bluefors.

What refuses real hardware when there is no valid `magnet_app/magnet_config.json`:

| Entry point | Without a valid `magnet_config.json` |
|---|---|
| GUI, mode "Real (430 + Bluefors)", "🔌 Connect magnet (X/Y/Z)" | Refused before any socket is opened; an error dialog and a log line explain why. |
| `vector_sweep_core.verify_config`, `ramp_vector`, `zero_all`, `run_sweep` | Raise `MagnetConfigError` ("REFUSED: ...") unless every magnet object is a simulator. |
| GUI simulation mode, `vector_sweep_core.SimAMI430` | Work, using built-in placeholder values. |
| PAUSE and emergency PAUSE | Never gated: stopping a field change is always allowed. |
| `ami430_control.AMI430` (the low-level driver class) | **Not gated.** It does not read `magnet_config.json`. Used directly, it enforces only the single-axis limit reported by that 430 (coil constant × current limit); there is no combined-field region check and no temperature interlock unless you pass one. |
| `bluefors_temp` | Not gated: it only reads temperatures. |

If you write your own script on top of `AMI430`, the protection described in this document
does not apply to it.

## Requirements

Hardware (for real operation only; simulation needs none of it):

- Three AMI Model 430 power supply programmers, one per axis, reachable over Ethernet on TCP
  port 7180 (or 7185). Each must be set to field units of tesla, ramp-rate time units of
  minutes, and exactly one ramp segment. The program refuses to ramp otherwise.
- A Bluefors cryostat whose control PC runs the Bluefors Control Software with the API enabled
  (HTTPS, default port 49098), and an API key with read access to values. The program only
  reads from it. The default node names are those of a system with a magnet thermometer
  (`mapper.bf.temperatures.tmagnet`, `t4k`, `t50k`, `tstill`, `tmixing`); they can be changed.
- A measurement computer that can reach both the 430s and the Bluefors control PC.

Software:

| Item | Requirement |
|---|---|
| Operating system | Windows 10 or 11. Developed and tested on Windows 11. The two `.bat` scripts are Windows-only. Linux and macOS are untested; nothing in the Python code is known to require Windows. |
| Python | 3.9 or newer, with `tkinter` (`check_env.py` reports `[FAIL]` below 3.9). The test suite was last run with Python 3.12; `setup_env.bat` creates its conda environment with Python 3.11. |
| Packages | `matplotlib`, `numpy`, `requests`, `pillow` (`magnet_app/requirements.txt`). `pytest` for the tests (`magnet_app/requirements-dev.txt`). |
| Optional | Anaconda or Miniconda (used by the `.bat` scripts when present), git, openssl (tests only; included in Git for Windows). |

Network: the program talks to the three 430 addresses given in `magnet_config.json` and to the
Bluefors host given in the Settings tab, and to nothing else. Installing packages needs the
Python package index.

## Quick start

Full detail, including Linux/macOS notes, is in [INSTALL.md](INSTALL.md).

### Windows, using the batch files

```
git clone https://github.com/justin910908/cryo-lab-monitor.git
cd cryo-lab-monitor\magnet_app
setup_env.bat
```

`setup_env.bat` activates the conda environment `qd_meas` (it offers to create it; another
name can be given as an argument or in `MAGNET_ENV`), installs the missing packages, then runs
the environment check and the unit tests. Without conda it uses `py -3` or `python`. It contacts
no instrument.

Create your magnet configuration (needed for real hardware only):

```
copy magnet_config.example.json magnet_config.json
notepad magnet_config.json
```

Replace **every** value with the ones for your magnet and your three 430s, then delete the
`"_example": true` line. Check and start. With conda, in an Anaconda Prompt:

```
conda activate qd_meas
python check_env.py
run_magnet_app.bat
```

Without conda (`setup_env.bat` printed `[WARN] conda not found`), use the same Python the
script used:

```
py -3 check_env.py
run_magnet_app.bat
```

### Manual route (venv and pip)

```
git clone https://github.com/justin910908/cryo-lab-monitor.git
cd cryo-lab-monitor\magnet_app
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements-dev.txt
copy magnet_config.example.json magnet_config.json
notepad magnet_config.json
python check_env.py --tests
python magnet_app.py
```

`check_env.py` only performs local checks. Each line is `[OK]`, `[WARN]` or `[FAIL]`; the exit
code is 1 if there is any `[FAIL]`. A missing or invalid `magnet_config.json` is a `[WARN]`
("Only simulation mode is available; connecting to real hardware is refused."), because
simulation still works.

## Try it without hardware (simulation mode)

No `magnet_config.json`, no instrument and no network are needed.

1. Start the program (`run_magnet_app.bat` or `python magnet_app.py`). The mode in the
   "Connection" panel is "Simulation (no hardware)" by default.
2. Press "Connect all". Three simulated 430s and a simulated temperature source are created.
3. Open the "Rotation sweep" tab, set a small sweep (for example B = 0.1 T, θ from 0° to 90°,
   5 measurement points) and press "▶ Start sweep".
4. While it runs, set "Simulated temperature" in the temperature panel to 4.5 and press Enter:
   all three axes pause and the reason is shown. Set it back to 3.5 and press Enter: the sweep
   resumes. Tick "Simulate API outage" to see the interlock trip on a read gap
   (after about 30 s of real time).
5. Try Esc (emergency PAUSE), "⏵ Resume" and "⏹ Stop and zero".

Simulated time runs faster than real time: "Simulation speed-up" in the Settings tab defaults
to 60 (one second represents one minute).

The same simulator is available to scripts as `vector_sweep_core.SimAMI430` and
`bluefors_temp.SimTemperatureSource`.

## Using only the Bluefors temperature reader

`magnet_app/bluefors_temp.py` depends only on `requests` and on `i18n.py` (and its `locale/`
folder) in the same directory. It has no command-line interface; it is a library module. Use
it from a script or a notebook as shown below.

### On the Bluefors side

This is done once by someone with access to the Bluefors control PC. The exact menus depend on
the Control Software version; follow the Bluefors API documentation (Remote Access Control API
Gen.1 Technical Reference, available from Bluefors). What has to be in place:

1. The API is enabled in the Control Software, with its HTTPS port known (this program uses
   49098 by default).
2. An access key exists for this program, with permission to **read values** only. The
   program never writes.
3. The measurement computer can reach the control PC on that port.

The key is sent as the `key` query parameter of each request, as the Gen.1 API specifies. All
exception messages produced by `BlueforsClient` replace the key by `***`.

### TLS certificate-fingerprint pinning

The Control Software serves HTTPS with a self-signed certificate, so ordinary CA verification
fails. The module pins the certificate instead:

1. `fetch_server_fingerprint(host, port=49098, timeout=5.0)` connects once **without**
   verification and returns the SHA-256 fingerprint of the server certificate as `AA:BB:...`.
   This is trust on first use: do it on a network you trust.
2. Pass that value as `cert_fingerprint=` to `BlueforsClient`. Every TLS connection is then
   checked against it. On a mismatch the client raises `ConnectionError` and the request, with
   the API key in it, is not sent.
3. Without a fingerprint (`verify=False`, the default, and no `cert_fingerprint`) the
   connection still works but the server is not authenticated; the module logs a warning. If
   you have exported the certificate, `verify="path/to/ca.pem"` is passed through to
   `requests`.

In the GUI the same thing is done with the "Fetch fingerprint" button in the Settings tab.

### Reading temperatures from a script

Run from the repository root (or adjust the path):

```python
import sys
sys.path.insert(0, "magnet_app")     # path to the magnet_app folder

from bluefors_temp import BlueforsClient, STAGE_NODES, fetch_server_fingerprint

HOST, PORT, KEY = "192.168.1.100", 49098, "YOUR_API_KEY"

# Step 1 (once, on a network you trust): print the server certificate fingerprint.
print(fetch_server_fingerprint(HOST, PORT))

# Step 2: the first run stops below with ValueError until you paste the printed value here;
# then delete step 1.
FINGERPRINT = "PASTE_THE_FINGERPRINT_HERE"

client = BlueforsClient(HOST, port=PORT, key=KEY, cert_fingerprint=FINGERPRINT)
try:
    client.ping()                                    # checks the connection and the key
    for stage, (label, node) in STAGE_NODES.items():
        d = client.read(node)
        print(f"{stage:7s} {d['temperature_k']:.4f} K  status={d['status']}  "
              f"age={d['sample_age_s']:.0f} s  valid={d['valid']}")
finally:
    client.close()
```

`client.read(node_name)` returns a dict with `node`, `temperature_k`, `timestamp_s`,
`sample_age_s`, `sample_age_raw_s`, `status`, `outdated` and `valid`. It raises
`ConnectionError` (network, timeout, TLS), `PermissionError` (HTTP 403: bad key or no read
permission) or `RuntimeError` (other HTTP errors, no valid reading, non-finite value). A
fingerprint that is not 64 hexadecimal characters raises `ValueError` when the client is
created.

### Background monitor and interlock

Continue in the same script, after `client.close()` of the previous example (it reuses
`BlueforsClient`, `HOST`, `PORT`, `KEY` and `FINGERPRINT`):

```python
import time
from bluefors_temp import TempMonitor, TempInterlock

client = BlueforsClient(HOST, port=PORT, key=KEY, cert_fingerprint=FINGERPRINT)
monitor = TempMonitor(client, interval_s=2.0)        # background thread; reads all five stages
monitor.start()
monitor.wait_first(timeout=30)
interlock = TempInterlock(monitor, t_pause=4.0, t_resume=3.8)
for _ in range(3):
    safe = interlock()             # False when too warm, stale, invalid or unreadable
    print(interlock.last, "OK" if safe else interlock.reason)
    time.sleep(2)
monitor.stop(join=True)
client.close()
```

`TempInterlock` is fail-safe. It returns `False` when the magnet temperature is at or above
`t_pause` (and stays `False` until it is at or below `t_resume`), when no reading has arrived,
when the last successful read is older than `max_read_gap_s` (default 30 s), when the sample
is older than `max_sample_age_s` (default 60 s) or its timestamp has not changed for that
long, when the API marks it invalid, when the value is NaN or infinite, or when it is below
`t_min` (default 1.5 K, which indicates a wrong node or a faulty thermometer). `t_pause` may
not exceed 4.2 K.

## Using the magnet GUI

This is an overview. The [user manual](docs/user-manual.md) describes every step, every panel
and every error message.

1. **Settings.** In the "Settings" tab enter the Bluefors "Host IP", "HTTPS port" and
   "API key", press "Fetch fingerprint", check the node names, enter the "Local source IP"
   (the address of the network adapter connected to the magnet switch) and press
   "Test connection", then "💾 Save settings".
2. **Rehearse in simulation** as described above.
3. **Connect.** Press "Disconnect all", choose "Real (430 + Bluefors)" and press
   "🔌 Connect magnet (X/Y/Z)". The program compares the name, serial number, units, coil
   constant, current limit and ramp segment of each 430 with `magnet_config.json` and refuses
   to continue on a mismatch. The one exception is a 430 ramp rate lower than the configured
   ceiling, which is accepted with a warning. Then press "🌡 Connect temp. (Bluefors)" and wait for
   "Interlock: OK". Real magnets cannot be combined with the simulated temperature source.
4. **Limits.** The "Field limits (software; only below the hard limits)" panel lowers the
   limits for the present experiment: |B|, Z only, rate, and X / Y / Z. "Apply limits" applies
   them; "Restore hard limits" removes them. They can never exceed the values from
   `magnet_config.json` and `VECTOR_CONFIG`.
5. **Interlock.** "Pause ≥" (default 4.0 K, at most 4.2 K), "Resume ≤" (default 3.8 K) and
   "Max age" (default 60 s), then "Apply". With "Guard: also PAUSE external ramps on
   over-temperature" ticked, and with both the magnets and the temperature connected in this
   program, a ramp started from the front panel or another program is also paused when the
   interlock is unsafe. The interlock only pauses a field that is changing; it never lowers
   or zeroes a field that is being held.
6. **Go to a vector.** In "Manual control" choose "Cartesian (Bx, By, Bz)" or
   "Spherical (B, θ, φ)", enter the target and press "▶ Go to target". The program plans a
   path inside the allowed region (inserting waypoints on the Z axis when needed), scales the
   three ramp rates so that all axes arrive together along a straight line, and sends RAMP
   only while the interlock is safe. In real mode each operation asks for confirmation.
7. **Rotation sweep.** In the "Rotation sweep" tab set "🔵 Start" and "🟢 End" (total field
   B, angle from Z θ, azimuth φ), "Measurement points" (2 to 500), "Dwell per point (s)" and
   the "Path mode": "Great circle (slerp)" rotates at constant angular steps along the great
   circle; "Spiral: θ, φ linear" interpolates θ and φ independently. The 3D preview shows the
   path and the estimated time. "▶ Start sweep" starts it. After the sweep the field is held
   at the last point.
8. **Pause, stop, zero.** "⏸ Pause" pauses all axes and keeps the operation; "⏵ Resume"
   continues it. "⏹ Stop and zero" ends the operation, pauses and ramps all axes to zero.
   "⏹ Zero" zeroes when idle. "⛔ Emergency PAUSE (all axes)  [Esc]" or the Esc key pauses
   all three axes immediately and holds the field, without zeroing.
9. **Data output.** Everything is written to the data folder ("Data folder" in the Settings
   tab; default `magnet_app/sweep_data/`):

   | File | Content |
   |---|---|
   | `sweep_YYYYMMDD_HHMMSS.csv` | One row per measurement point: `i, time, tgt_x, tgt_y, tgt_z, act_x, act_y, act_z, B_mag, temp_K` |
   | `sweep_YYYYMMDD_HHMMSS.gif` | Animation of the sweep, when "Save GIF animation" is ticked |
   | `monitor_YYYYMMDD.csv` | Continuous logging, when enabled: `time, Bx_T, By_T, Bz_T, B_T, state_x, state_y, state_z, T_magnet_K, T_t4k_K, T_t50k_K, T_still_K, T_mxc_K, op` |
   | `magnet_app.log` | Everything shown in the "Log" tab |

   Column names and file formats are the same in both interface languages.

## Configuration reference

### magnet_config.json

Location: `magnet_app/magnet_config.json` (git-ignored), or the path in the environment
variable `MAGNET_CONFIG_FILE`. Template: `magnet_app/magnet_config.example.json`. The file is
read once, when `vector_sweep_core` is imported; restart the program after editing it.

```json
{
  "axes": {
    "x": { "ip": "...", "name": "...", "serial": "...",
           "coil_constant_t_per_a": 0.0, "current_limit_a": 0.0,
           "field_limit_t": 0.0, "ramp_rate_t_per_min": 0.0 },
    "y": { },
    "z": { }
  }
}
```

| Field (per axis) | Type | Meaning | Checked against the 430 at connection and before every sweep |
|---|---|---|---|
| `ip` | string | Network address of that axis' Model 430. | The connection itself. |
| `name` | string, at least 3 characters | The 430's IP name (reply to `IPNAME?`). | The reported name must contain it (case-insensitive). |
| `serial` | string, at least 5 characters | The 430's serial number as it appears in `*IDN?`. | `*IDN?` must contain it. |
| `coil_constant_t_per_a` | number > 0 | Coil constant in T/A as stored in the 430. | Must agree within 2e-5 T/A. |
| `current_limit_a` | number > 0 | Current limit stored in the 430, in A. | Must agree within 1e-3 A. |
| `field_limit_t` | number > 0 | Highest field in T the software may request on that axis. The z value is also the pure-Z limit. | Must equal the upper bound of the 430's single ramp segment within 2e-3 T and must not exceed coil constant × current limit. |
| `ramp_rate_t_per_min` | number > 0 | Software ceiling for the ramp rate in T/min. All axes move at the lowest of all caps. | The 430's ramp rate must not be higher. A lower rate gives a warning. |

Rules enforced by `magnet_config.py` (any violation makes the file invalid, and the program
falls back to simulation only; it never substitutes defaults):

- The top level is an object. Keys starting with `_` are comments. The only other key is
  `axes`, with exactly `x`, `y`, `z`, each with exactly the seven fields.
- `"_example": true` marks the example file; a file that still has it is refused.
- Strings contain no whitespace. `ip`, `name` and `serial` differ between axes, and no name or
  serial may be a substring of another axis' value.
- Numbers are JSON numbers (not strings or booleans), finite and greater than 0. NaN,
  Infinity and duplicate keys are rejected.
- `field_limit_t` ≤ `coil_constant_t_per_a` × `current_limit_a`.
- `axes.z.field_limit_t` must not be below `VECTOR_CONFIG["sphere_t"]` (1 T), and the smallest
  `ramp_rate_t_per_min` must be at least 1e-4 T/min.

### settings.json

`magnet_app/settings.json` is written by "💾 Save settings" and when the program closes. It is
git-ignored. A missing file means defaults; an entry of the wrong type is replaced by its
default, and invalid temperature settings are replaced by the defaults as a group.

| Key | Default | Meaning |
|---|---|---|
| `bf_host` | `"192.168.0.103"` | Address of the Bluefors control PC. The default is only a pre-filled value; enter your own. |
| `bf_port` | `49098` | HTTPS port of the Control Software API. |
| `bf_key` | `""` | API key. Written to the file only when `remember_key` is true, and then in plain text. |
| `remember_key` | `false` | "Remember API key (stored as plain text)". |
| `bf_fingerprint` | `""` | Pinned SHA-256 certificate fingerprint; empty means the server certificate is not verified. |
| `nodes` | `magnet`: `mapper.bf.temperatures.tmagnet`, `t4k`: `...t4k`, `t50k`: `...t50k`, `still`: `...tstill`, `mxc`: `...tmixing` | API node name of each stage. The magnet node feeds the interlock and must differ from the others. |
| `temp_interval_s` | `2.0` | Read interval. Must be shorter than `max_read_gap_s`. |
| `source_ip` | `"169.254.5.101"` | Local address of the network adapter used to reach the 430s. The default is only a pre-filled value; enter your own. |
| `ami_port` | `7180` | 430 TCP port: 7180 or 7185. |
| `t_pause` | `4.0` | Pause threshold in K; at most 4.2. |
| `t_resume` | `3.8` | Resume threshold in K; below `t_pause` and above 1.5. |
| `max_sample_age_s` | `60.0` | Sample age limit. |
| `max_read_gap_s` | `30.0` | Read-gap limit. Not shown in the GUI; edit the file to change it. |
| `guard` | `true` | Temperature guard for ramps not started by this program. |
| `data_dir` | `"sweep_data"` | Data folder; a relative path is relative to `magnet_app/`. |
| `save_gif` | `true` | Save a GIF for each sweep. |
| `sim_speed` | `60.0` | Simulation speed-up. |
| `user_limits` | `{}` | Limits lowered in the "Field limits" panel: `sphere`, `zline`, `rate`, `axis` {`x`, `y`, `z`}. |
| `cont_log` | `false` | Continuous logging on or off. |
| `cont_log_interval_s` | `5.0` | Continuous logging interval; at least 1 s. |
| `sweep` | `{}` | Last sweep parameters: `start`, `end`, `steps`, `dwell`, `mode` (`"gc"` or `"sph"`). |
| `language` | `"auto"` | Interface language: `"auto"`, `"zh"` or `"en"`. |

### Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `MAGNET_CONFIG_FILE` | `magnet_config.py` | Path of the magnet configuration file to use instead of `magnet_app/magnet_config.json`. A file with `"_example": true` is refused here as well. |
| `MAGNET_APP_LANG` | `i18n.py` | `zh` or `en` (forms such as `zh-TW` and `en-US` are accepted). Overrides the language stored in `settings.json`. |
| `MAGNET_ENV` | `setup_env.bat`, `run_magnet_app.bat` | Name of the conda environment (default `qd_meas`). A command-line argument to the script takes precedence. |

### Interface language

The language is decided in this order: `i18n.set_language()` called by code, then
`MAGNET_APP_LANG`, then `"language"` in `settings.json`, then the operating system (on
Windows the display language: Chinese gives 繁體中文, anything else English).

In the GUI: Settings tab, "語言 / Language", with the choices "Auto / 自動", "繁體中文" and
"English". The choice is saved at once and takes effect the next time the program starts.
From a command prompt, for one session:

```
set MAGNET_APP_LANG=en
python magnet_app.py
```

Data files, settings keys and instrument commands do not change with the language.

## measure_hook: measuring at every sweep point

To run your own measurement at each point of a rotation sweep, copy
`magnet_app/measure_hook_example.py` to `magnet_app/measure_hook.py` (git-ignored). The
program loads it at start-up and writes "measure_hook.py loaded: ..." to the log. The file
must define:

```python
def measure(i, target, actual, app):
    ...
```

| Argument | Meaning |
|---|---|
| `i` | Index of the measurement point, starting at 0. |
| `target` | Planned field vector `(Bx, By, Bz)` in T. |
| `actual` | Field vector reported by the 430s, `(Bx, By, Bz)` in T. |
| `app` | The `MagnetApp` object. `app.temp_interlock.last` is the last magnet temperature in K; `app.data_dir()` returns the data folder. |

It is called after the point has been reached and the dwell time has passed. An exception
raised inside it is written to the log and the sweep continues. Minimal example:

```python
import os
import time


def measure(i, target, actual, app):
    path = os.path.join(app.data_dir(), "measure_hook_log.txt")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} point {i} "
                f"B=({actual[0]:+.4f},{actual[1]:+.4f},{actual[2]:+.4f}) T "
                f"T_magnet={app.temp_interlock.last}\n")
```

The hook runs in the operation thread of the program, not in the GUI thread: it must return
for the sweep to go on, and it must not touch Tk widgets. To write a line to the log use
`app.q.put(("log", "text"))`. While it runs, the program keeps watching the three axes and
pauses them if one moves, quenches or leaves the measurement point. The hook is your code:
the checks described in this document do not cover what it does.

## Running the tests

No hardware is needed and no instrument is contacted. The tests use a fake Model 430 TCP
server (`tests/fake_ami430.py`), a fake Bluefors API on `127.0.0.1` and their own magnet
configuration (`tests/magnet_config_for_tests.json`).

Unit tests, from the `magnet_app` folder:

```
python -m pip install -r requirements-dev.txt
python -m pytest tests -q -p no:cacheprovider
```

A pass ends with a line such as `346 passed in 30s` (the number grows as tests are added) and
no `failed` or `error`. Without openssl the TLS tests are reported as skipped.
`python check_env.py --tests` runs the same suite after the environment check.

GUI end-to-end test (opens the program window for about two minutes; do not operate that
window while it runs):

```
python tests/gui_e2e.py
python tests/gui_e2e.py --lang=en
python tests/gui_e2e.py --reject-at-rest
```

It runs the GUI in real-hardware mode against fake instruments on `127.0.0.1`; a guard
refuses any connection to another address. `--lang=zh|en` selects the interface language
(default `zh`); `--reject-at-rest` makes the fake 430s behave like stricter firmware. It
needs openssl. A pass ends with `N/N checks passed` and `E2E OK`, exit code 0. It is not
collected by pytest.

## Project layout

```
cryo-lab-monitor/
├── README.md, README.zh-TW.md        this document
├── INSTALL.md, INSTALL.zh-TW.md      installation, configuration, moving, updating
├── LICENSE                           MIT licence
├── .gitignore, .gitattributes
├── docs/
│   ├── user-manual.md                user manual (English)
│   └── user-manual.zh-TW.md          user manual (Traditional Chinese)
├── magnet_app/
│   ├── README.md, README.zh-TW.md    notes for maintainers
│   ├── magnet_app.py                 desktop program (Tkinter + matplotlib)
│   ├── vector_sweep_core.py          allowed region, path planning, synchronised ramps, zeroing, simulator
│   ├── ami430_control.py             AMI Model 430 driver (SCPI over TCP)
│   ├── bluefors_temp.py              Bluefors API client, monitor thread, temperature interlock
│   ├── magnet_config.py              loader and validator for magnet_config.json
│   ├── magnet_config.example.json    template for magnet_config.json
│   ├── i18n.py                       interface language selection and translation lookup
│   ├── locale/en/*.json              English text, one file per module
│   ├── locale/allow/*.json           Chinese literals deliberately left untranslated (tests only)
│   ├── check_env.py                  environment check (local only)
│   ├── measure_hook_example.py       example measurement hook
│   ├── setup_env.bat                 first-time setup on Windows
│   ├── run_magnet_app.bat            launcher on Windows
│   ├── requirements.txt, requirements-dev.txt
│   └── tests/
│       ├── conftest.py, fake_ami430.py, magnet_config_for_tests.json
│       ├── test_ami430.py, test_bluefors_temp.py, test_vector_core.py
│       ├── test_magnet_config.py, test_i18n.py
│       └── gui_e2e.py                GUI end-to-end test (run by hand)
└── tools/
    └── make_package.py               ZIP of the tracked files, for moving your own installation
```

Created locally and never committed: `magnet_app/magnet_config.json`,
`magnet_app/settings.json`, `magnet_app/measure_hook.py`, `magnet_app/sweep_data/`.

## Troubleshooting

| Symptom | Cause and remedy |
|---|---|
| Log at start-up: "⚠ No valid magnet configuration file: only simulation mode is available ..." | `magnet_config.json` is missing, invalid or still has `"_example": true`. The message names the file and the reason. Fix the file and restart. Simulation is unaffected. |
| Dialog "Magnet configuration file" and log "❌ Refused to connect to real hardware: ..." | Same cause, on pressing connect in real mode. Nothing was sent to any instrument. |
| "❌ Magnet connection failed: ..." listing differences with the 430 | A value in `magnet_config.json` does not match what the 430 reports (name, serial, units, coil constant, current limit, ramp segment). Correct whichever is wrong. Do not edit the file just to make the message go away. |
| The connection to a 430 times out | Check "Local source IP" (it must be an address of this computer), the cabling, and that no other program holds port 7180; port 7185 can be chosen in the Settings tab. |
| "Certificate fingerprint mismatch" | The Control Software certificate changed, or something else is answering. Accept a new fingerprint only after confirming with whoever maintains the control PC. |
| "Bluefors denied access (the API key is invalid or has no read permission for values)" | Wrong key, or the key lacks read permission. |
| Interlock reason "Magnet temperature ... K is below the plausible lower limit 1.5 K ..." | The magnet node points at another stage, or the thermometer is faulty. Check the node names in the Settings tab. |
| Interlock reason "Temperature data is ... s old ..." or "The Bluefors computer's clock is ... s ahead of this computer ..." | The clocks of the two computers differ, or the Control Software stopped updating. Synchronise the clocks. |
| Chinese text shows as boxes | No CJK font is installed. Install one (for example Microsoft JhengHei or Noto Sans CJK TC) or use `MAGNET_APP_LANG=en`. |
| The language did not change | Restart the program. `MAGNET_APP_LANG`, if set, overrides the selector. |
| `run_magnet_app.bat`: "Cannot activate the conda environment" | Run `setup_env.bat` first, or pass the environment name: `run_magnet_app.bat myenv`. |
| `settings.json` or a data file cannot be written | The folder is being synchronised or is read-only. Keep the project and the data folder outside cloud-synchronised folders. |

More cases, with the exact messages, are in the [user manual](docs/user-manual.md).

## Documentation

| Document | Content |
|---|---|
| [INSTALL.md](INSTALL.md) / [INSTALL.zh-TW.md](INSTALL.zh-TW.md) | Installation, `magnet_config.json`, environment check, moving to another computer, updating. |
| [docs/user-manual.md](docs/user-manual.md) / [docs/user-manual.zh-TW.md](docs/user-manual.zh-TW.md) | Operating the magnet: first-time setup, every panel, sweeps, interlock, limits, data files, abnormal situations, error messages, use from a notebook. |
| [magnet_app/README.md](magnet_app/README.md) / [magnet_app/README.zh-TW.md](magnet_app/README.zh-TW.md) | Module-level notes for people who maintain the code. |
| [README.zh-TW.md](README.zh-TW.md) | This document in Traditional Chinese. |

The code comments cite page numbers of the AMI Model 430 manual (revision 14) and refer to the
Bluefors Remote Access Control API Gen.1 Technical Reference v4.0. Those documents are not
included; obtain them from the vendors.

## Contributing

Issues and pull requests are welcome. Please:

- Run the unit tests before sending a pull request, and say whether a change was exercised on
  real hardware or only against the simulators.
- Never include site-specific data: serial numbers, addresses, API keys, certificate
  fingerprints, vendor documents or values copied from a specification sheet.
  `magnet_config.json` and `settings.json` are git-ignored for this reason.
- Changes to limits, the allowed region or the interlock need a test.

Adding or changing a user-visible string:

1. The Chinese text in the source is the lookup key. Wrap it in `_()` as one whole literal:
   `_("連線失敗")`. With values, use named placeholders and format after translating:
   `_("目標 {b:.3f} T 超出限制").format(b=b)`. Do not pass an f-string or a concatenation to
   `_()`. Module-level constants are marked with `N_()` and translated with `_()` where shown.
2. Add the English text under the same key to `magnet_app/locale/en/<module>.json` (the file
   named after the module, also for files under `tools/`). The placeholders, including
   format specifications, must be identical.
3. If the same Chinese sentence occurs in two modules, give it the same English in both files.
4. Run `python -m pytest tests/test_i18n.py -q -p no:cacheprovider` in `magnet_app`. It checks
   that every string has English, that placeholders match, that no key is unused and that no
   Chinese literal is left outside `_()`.

Text written to data files (CSV headers, JSON keys) is not translated.

## Licence

MIT. See [LICENSE](LICENSE). Copyright (c) 2026 justin910908.
