# Installation

[繁體中文](INSTALL.zh-TW.md) | English

This document covers installing, configuring, moving, updating and removing the
programs in this repository. For operating the magnet, read the
[user manual](docs/user-manual.md). For an overview of the project, see the
[README](README.md).

> **Read this before connecting to real hardware.** This software drives a
> superconducting vector magnet. The numbers you enter in `magnet_config.json`
> (section 4) decide what the software allows; wrong values can quench or damage
> a magnet. The software is provided without warranty (see [LICENSE](LICENSE)).
> Until a valid `magnet_config.json` exists, the program works in simulation
> mode only, and that is the right place to start.

## Contents

1. [Prerequisites](#1-prerequisites)
2. [Getting the code](#2-getting-the-code)
3. [Setting up the Python environment](#3-setting-up-the-python-environment)
4. [Creating magnet_config.json](#4-creating-magnet_configjson)
5. [Environment check](#5-environment-check)
6. [Starting the program](#6-starting-the-program)
7. [First-run settings](#7-first-run-settings)
8. [Moving an installation to another computer](#8-moving-an-installation-to-another-computer)
9. [Updating](#9-updating)
10. [Uninstalling](#10-uninstalling)

---

## 1. Prerequisites

Software:

| Item | Requirement |
|---|---|
| Operating system | Windows 10 or 11. The two `.bat` scripts are Windows-only. Linux and macOS are untested (section 3.3). |
| Python | 3.9 or newer, with `tkinter`. `check_env.py` reports `[FAIL]` on anything older. `setup_env.bat` creates its conda environment with Python 3.11. |
| Python packages | `matplotlib`, `numpy`, `requests`, `pillow` (listed in `magnet_app/requirements.txt`). `pytest` is needed only for the unit tests. |
| Anaconda or Miniconda | Optional. `setup_env.bat` and `run_magnet_app.bat` use conda when they find it and fall back to a plain Python otherwise. |
| git | Optional. Needed for `git clone`, `git pull` and `tools/make_package.py`. |
| openssl | Optional, used by the tests only. Without it the HTTPS unit tests are skipped and `tests/gui_e2e.py` cannot run. Git for Windows includes it. |

Hardware, for real operation only (simulation mode needs none of it):

- Three AMI Model 430 power supply programmers, one per axis, reachable over
  Ethernet on TCP port 7180 (or 7185). Each must be set to field units of
  tesla, ramp-rate time units of minutes, and exactly one ramp segment.
- A network adapter on the measurement computer in the same subnet as the 430s.
- A Bluefors control PC running the Control Software with its API enabled, and
  an API key with read access. The program only reads temperatures from it.
  The user manual (section 3.1) lists what has to be in place; the exact steps
  are in the Bluefors API documentation, which you obtain from Bluefors.
- The specification sheet of your own magnet. Vendor manuals and specification
  sheets are not distributed with this project; obtain them from American
  Magnetics and Bluefors.

## 2. Getting the code

Choose one:

- **git clone** (recommended; updating is then a `git pull`):

  ```
  git clone https://github.com/justin910908/cryo-lab-monitor.git
  ```

  This creates the folder `cryo-lab-monitor`.

- **Download ZIP**: on the GitHub page choose Code, then Download ZIP, and
  extract it. The extracted folder is named after the branch, for example
  `cryo-lab-monitor-main`. A copy obtained this way is not a git repository, so
  `git pull` and `tools/make_package.py` do not work in it (the tool stops with
  a `git ls-files failed` error before it creates any folder or file).

Where to put it: a local folder such as `C:\cryo-lab-monitor` is recommended.
Avoid folders synchronised by a cloud service such as OneDrive. The program
writes `settings.json`, its log and its data files next to itself by default,
and a file that is being synchronised can be locked at the moment the program
wants to write it; a `settings.json` holding a remembered API key would also be
uploaded. A path without non-ASCII characters is advisable as a precaution
with batch files and third-party tools; the Python code itself does not depend
on it.

The examples below assume `C:\cryo-lab-monitor`.

## 3. Setting up the Python environment

Use section 3.1 on Windows unless you have a reason to manage the environment
yourself.

### 3.1 Windows: setup_env.bat

Double-click `magnet_app\setup_env.bat`, or run it from a command prompt:

```
cd /d C:\cryo-lab-monitor\magnet_app
setup_env.bat
```

It contacts no instrument. The only network access is the Python package index
(and the conda channels if an environment has to be created). In order, it:

1. Changes to its own folder (`magnet_app`).
2. Decides the conda environment name. The first of these that is set wins:
   1. the first command-line argument, as in `setup_env.bat myenv`;
   2. the environment variable `MAGNET_ENV`;
   3. the default `qd_meas`.

   The name is passed to conda unquoted, so use a name without spaces.
3. Looks for conda: first on `PATH` (as in an Anaconda Prompt), then
   `condabin\conda.bat` under `anaconda3` or `miniconda3` in `%USERPROFILE%`,
   `%LOCALAPPDATA%`, `%ProgramData%` and `C:\`.
4. If conda was found, activates the environment. If activation fails, it asks

   ```
   The conda environment "qd_meas" does not exist. Create it now with Python 3.11? [Y/N]
   ```

   `Y` creates the environment and activates it; `N` ends the script.
5. If conda was not found, prints
   `[WARN] conda not found; packages will be installed for py -3` and uses the
   Python launcher `py -3`, or `python` on `PATH` when the launcher is absent.
   In this case the packages go into that Python installation itself, not into
   an isolated environment. If you want isolation without conda, use
   section 3.2 instead.
6. Runs `pip install -r requirements.txt`. Packages that are already installed
   are left at their current version; only missing ones are downloaded. On
   failure it prints an `[ERROR]` line and stops.
7. Runs `pip install pytest`. If that fails it prints a `[WARN]` line and
   continues; the unit tests are then skipped.
8. Runs `check_env.py --tests`: the environment check of section 5 followed by
   the unit tests (about 30 seconds). The tests use simulated instruments on
   this computer only.
9. If the check reported no `[FAIL]`, prints
   `Done. Start the program with run_magnet_app.bat` and waits for a key. If
   any item is `[FAIL]`, it prints an `[ERROR]` line instead, waits for a key
   and ends with exit code 1.

`Done.` therefore means there was no `[FAIL]`. `[WARN]` lines do not stop the
script, so still read the output above it. Section 5 explains the result lines.
The messages of the two `.bat` scripts themselves are always in English; the
output of `check_env.py` follows the interface language.

### 3.2 Windows: manual setup with venv and pip

```
cd /d C:\cryo-lab-monitor\magnet_app
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m pip install pytest
python check_env.py --tests
```

`.venv` is ignored by git. `requirements-dev.txt` installs the same packages
plus `pytest` in one step (`python -m pip install -r requirements-dev.txt`).

With this route, start the program with `python magnet_app.py` from a prompt in
which the environment is activated (section 6.2). `run_magnet_app.bat` does not
know about `.venv`: it uses conda if it finds it, otherwise `py -3` or `python`.

### 3.3 Linux and macOS (untested)

The program has been developed and run on Windows only. Nothing below has been
tested; treat it as a starting point.

```
cd cryo-lab-monitor/magnet_app
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install pytest
python check_env.py --tests
python magnet_app.py
```

Notes:

- `tkinter` is not installed by pip. On Debian or Ubuntu install the system
  package `python3-tk` (other distributions use a similar name). On macOS the
  python.org installer includes it; a Homebrew Python needs the `python-tk`
  formula.
- The `.bat` scripts do not apply; run the commands above instead.
- The Traditional Chinese interface needs a CJK font. The program looks for
  Microsoft JhengHei, PingFang TC or Noto Sans CJK TC. If none is installed,
  use the English interface (`MAGNET_APP_LANG=en`).

## 4. Creating magnet_config.json

`magnet_app/magnet_config.json` describes one particular installation: the
address and identity of each of the three Model 430 units, and the limits of
the magnet. It is ignored by git and is never part of this repository. The
repository contains only the template `magnet_app/magnet_config.example.json`,
whose values are placeholders and do not describe any real magnet.

### 4.1 What happens without it

If the file is missing, unreadable, invalid, or still marked as the example:

- The program starts normally and simulation mode works, using built-in
  placeholder values.
- In real mode the connection is refused before any network connection is
  opened. A dialog and the log show the message
  `REFUSED: no valid magnet configuration file. Real hardware will not be connected or operated.`
  followed by the reason.
- The "Magnet hard parameters (read-only)" box in the Settings tab shows a
  warning and the reason.
- `check_env.py` reports `[WARN] Magnet configuration file` (not `[FAIL]`,
  because simulation still works).
- The vector functions of `vector_sweep_core.py` (`verify_config`,
  `ramp_vector`, `zero_all`, `run_sweep`) refuse any magnet object that is not
  the simulator.

The program never falls back to default values for real hardware. One limit
of this protection: the low-level driver class `AMI430` in
`ami430_control.py` does not read this file and is not gated by it. Code that
uses that class directly is limited only by what each 430 enforces for its own
axis; there is no check of the combined three-axis field.

### 4.2 Steps

1. Copy the template:

   ```
   cd /d C:\cryo-lab-monitor\magnet_app
   copy magnet_config.example.json magnet_config.json
   ```

2. Open `magnet_config.json` in a text editor and replace every value under
   `axes` with the value for your own system (section 4.3).
3. Delete the line `"_example": true,`. While it is present the file is
   refused for real hardware.
4. Save the file as UTF-8 and, with the environment active (section 5), run
   `python check_env.py`. The line
   `[OK] Magnet configuration file` means the file passed validation.
5. Restart the program if it is running. The file is read once, at start-up.

Do not guess a value. If a number is not on your specification sheet or cannot
be read from the 430, find it out before going further.

### 4.3 Fields

The file has this shape (placeholder values):

```json
{
  "axes": {
    "x": {
      "ip": "192.168.1.101",
      "name": "X-AXIS",
      "serial": "430-00-001",
      "coil_constant_t_per_a": 0.016,
      "current_limit_a": 65.0,
      "field_limit_t": 1.0,
      "ramp_rate_t_per_min": 0.05
    },
    "y": { "...": "same seven fields" },
    "z": { "...": "same seven fields" }
  }
}
```

The `y` and `z` entries are abbreviated here; in the real file each axis
needs all seven fields, as in `magnet_config.example.json`.

| Field | Meaning | Where the value comes from |
|---|---|---|
| `ip` | Network address of that axis' Model 430. | The network settings of the 430 (front panel). |
| `name` | The system name of the 430, as returned by the remote query `IPNAME?`. On connecting, the program requires the name reported by the unit to contain this text (letter case is ignored). | The network settings of the 430. |
| `serial` | The serial number of the 430 as it appears in its `*IDN?` reply. On connecting, the program requires the reply to contain this text exactly. | The 430 itself (rear label or `*IDN?`). This is the serial number of the programmer, not of the magnet. |
| `coil_constant_t_per_a` | Coil constant in tesla per ampere. Must agree with the value stored in the 430 (`COIL?`, with field units set to tesla) within 2e-5 T/A. | The field-to-current ratio on the magnet specification sheet, for that axis. If the sheet gives kG/A, divide by 10. Then confirm that the 430 holds the same value. |
| `current_limit_a` | Current limit in amperes. Must agree with the value stored in the 430 (`CURR:LIM?`) within 1e-3 A. | The current limit setting of the 430. It must not be higher than the rated operating current of that axis on the specification sheet. |
| `field_limit_t` | The highest field, in tesla, that this software will ever request on that axis. The z value is also the limit for pure-Z operation. Must equal the upper bound of the 430's single ramp segment within 2e-3 T. | The rated field of that axis on the specification sheet (10 kG = 1 T), or a lower value you choose. Set the 430 ramp segment's upper bound to the same number. |
| `ramp_rate_t_per_min` | Software ceiling for the ramp rate, in tesla per minute. The ramp rate stored in the 430 must not be higher than this. A lower rate in the 430 is accepted with a warning. | At or below the rated ramp rate of that axis on the specification sheet. If the sheet gives A/s, multiply by the coil constant (T/A) and by 60. All three axes move together at the lowest of the caps. |

The values stored in a 430 can be read on its front panel or with the
manufacturer's MagnetDAQ application. Do not run MagnetDAQ and this program
against the same units at the same time.

Two limits are not in this file. They are in `vector_sweep_core.py`
(`VECTOR_CONFIG`) and in the temperature interlock:

- The allowed region for the combined field: a sphere of 1 T in any direction,
  plus the pure-Z line up to `axes.z.field_limit_t`.
- The magnet temperature limit of 4.2 K for the interlock.

These match a vector magnet rated 3 T on z and 1 T on x and y, with a 1 T
rating for the rotatable combined field (the program was written for the AMI
model CC-MX-311-096-000-LD). **If the combined-field rating of your magnet is
different, the JSON file cannot express that; the code has to be changed and
reviewed before use.**

### 4.4 Validation rules

`magnet_config.py` rejects the file, with a message naming the field, when any
of the following is not met.

File level:

- The file must be valid JSON (UTF-8, with or without a byte-order mark) and
  its top level must be an object.
- Top-level keys starting with `_` are treated as comments and ignored. The
  only other key allowed is `axes`.
- `_example`, if present, must be `true` or `false`. If it is `true` the file
  is refused.
- Duplicate keys are rejected, as are the literals `NaN`, `Infinity` and
  `-Infinity`.

Axes:

- `axes` must contain exactly `x`, `y` and `z`.
- Each axis must contain exactly the seven fields. A missing field or an
  unrecognised one (including a `_comment` inside an axis) is an error.

Text fields (`ip`, `name`, `serial`):

- Must be JSON strings with no whitespace anywhere.
- `name` needs at least 3 characters and `serial` at least 5.
- Each must differ between the three axes (compared without regard to case).
- No axis' `name` may be contained in another axis' `name`, and likewise for
  `serial`. Otherwise a cable plugged into the wrong unit could still pass the
  identity check.
- The format of `ip` is not checked beyond these rules.

Number fields:

- Must be JSON numbers. Strings such as `"0.05"` and booleans are rejected.
- Must be finite and greater than 0.
- `field_limit_t` must not exceed `coil_constant_t_per_a` × `current_limit_a`.

Two further checks are applied when `vector_sweep_core.py` loads the file:

- `axes.z.field_limit_t` must not be below the 1 T sphere limit.
- The smallest `ramp_rate_t_per_min` must not be below 1e-4 T/min.

Passing validation means only that the file is well formed and consistent with
itself. Each time the magnets are connected and before each sweep, the program
additionally compares it with what the three 430s report: name, serial number,
units (tesla and minutes), coil constant, current limit, number of ramp
segments, ramp rate and ramp-segment upper bound. Any mismatch stops the
connection with a list of the differences.

### 4.5 Using a file in another location

The environment variable `MAGNET_CONFIG_FILE` can name a different path. When
it is set and not blank, that file is used instead of
`magnet_app/magnet_config.json`. The unit tests use this to load their own
fixture, so the tests never read your configuration.

## 5. Environment check

Run the check with the Python environment of section 3 active: in an Anaconda
Prompt run `conda activate qd_meas` first; with a venv run
`.venv\Scripts\activate` first; if `setup_env.bat` reported `conda not found`,
use `py -3 check_env.py` instead of `python check_env.py`. Otherwise the check
runs under whatever `python` is on PATH and reports the packages as `[FAIL]`.

```
cd /d C:\cryo-lab-monitor\magnet_app
python check_env.py
python check_env.py --tests
```

`check_env.py` performs local checks only. It contacts no instrument and sends
nothing over the network. It checks, in this order: the interface language,
the Python version, the required packages, whether a Tk window can be opened,
fonts, whether the program modules load, the magnet configuration file,
`settings.json`, whether the data folder is writable (the folder is created if
it does not exist), whether the configured local source IP belongs to this
computer, and whether `openssl` is available.

Options:

| Option | Effect |
|---|---|
| (none) | The checks listed above. |
| `--tests` | Also runs the unit tests with `pytest` (about 30 seconds). |

There are no other options. The output language follows the interface language
(section 7.3); set `MAGNET_APP_LANG=en` or `MAGNET_APP_LANG=zh` to force one.

Example on a new installation, English interface, shortened:

```
=== Three-axis vector magnet control: environment check (no instrument is contacted) ===
[OK] Interface language: English (to change it: set the environment variable MAGNET_APP_LANG=zh or en, or edit "language" in settings.json)
[OK] Python version: 3.12.10  (C:\cryo-lab-monitor\magnet_app\.venv\Scripts\python.exe)
[OK] Package numpy: 2.5.5
...
[OK] The graphical interface (Tk) opens
[OK] Chinese font for the interface: Microsoft JhengHei UI
[OK] Chinese font for the plots: Microsoft JhengHei
[OK] Loading the program modules
[WARN] Magnet configuration file: Only simulation mode is available; connecting to real hardware is refused.
       The magnet configuration file C:\cryo-lab-monitor\magnet_app\magnet_config.json cannot be used: the file was not found
       Copy magnet_config.example.json to C:\cryo-lab-monitor\magnet_app\magnet_config.json, fill in every field ...
[OK] Settings file: there is no settings.json yet (first use: fill in the Settings tab of the program, then press "Save settings")
[OK] The data folder is writable: C:\cryo-lab-monitor\magnet_app\sweep_data
[WARN] Local source IP: this computer has no address 169.254.5.101. Set the network adapter connected to the magnet switch to this IP, or change it to this computer's correct address in the Settings tab of the program
[OK] Bluefors host (the connection is not tested here): 192.168.0.103:49098; to test the connection use "Test connection" in the program
[OK] openssl (only needed for the tests): C:\Program Files\Git\usr\bin\openssl.exe

No [FAIL]; 2 item(s) marked [WARN], see the notes above.
```

The two addresses in this example are the program's built-in defaults; replace
them with your own in the Settings tab (section 7). When the magnet
configuration file is not usable, the same reason may also appear once more,
as a warning without a mark, before `[OK] Loading the program modules`.

How to read the result:

| Mark | Meaning | Exit code |
|---|---|---|
| `[OK]` | The item is fine. | |
| `[WARN]` | The program can start, but something is restricted or needs attention. | 0 if there is no `[FAIL]` |
| `[FAIL]` | The program cannot be used until this is fixed. | 1 |

The last line summarises: `All [OK].`, `No [FAIL]; N item(s) marked [WARN],
see the notes above.`, or `N item(s) marked [FAIL]: fix them before using the
program.`

`[WARN]` items:

| Item | Cause | What to do |
|---|---|---|
| Magnet configuration file | No valid `magnet_config.json`. The reason is printed below the line. | Section 4. Not needed for simulation. |
| Local source IP | No network adapter of this computer has the address stored as "Local source IP". | Give that address to the adapter connected to the 430s, or change the setting (section 7.2). Not needed for simulation. |
| Chinese font for the interface / for the plots | Traditional Chinese interface without a CJK font. | Install a font such as Microsoft JhengHei or Noto Sans CJK TC, or use the English interface. Control is not affected. |
| openssl (only needed for the tests) | `openssl` was not found. | Only the tests are affected. Installing Git for Windows provides it. |
| Unit tests | `--tests` was given but `pytest` is not installed. | `python -m pip install pytest` |

`[FAIL]` items:

| Item | What to do |
|---|---|
| Python version | Install Python 3.9 or newer, or use an environment that has it. |
| Package ... | `python -m pip install -r requirements.txt` in the environment you are using. For `tkinter`, see section 3.3. |
| Graphical interface (Tk) | A Tk window cannot be opened, for example in a session without a display. |
| Loading the program modules | The error text names the cause. A common one is an incomplete copy of the `magnet_app` folder. |
| Settings file | `settings.json` could not be loaded. |
| Data folder | The data folder cannot be created or written. Choose another one in the Settings tab. |
| Unit tests | At least one test failed; the pytest output above the line shows which. Do not operate hardware with a failing test suite. |

If a package is missing, the checks from "Graphical interface" to "Bluefors
host" are skipped. Fix the package and run the check again.

## 6. Starting the program

### 6.1 run_magnet_app.bat

Double-click `magnet_app\run_magnet_app.bat`. It:

1. Changes to its own folder.
2. Chooses the conda environment name by the same rule as `setup_env.bat`:
   first argument, then `MAGNET_ENV`, then `qd_meas`. Example:
   `run_magnet_app.bat myenv`.
3. Looks for conda in the same places as `setup_env.bat` and activates the
   environment. If activation fails it prints an `[ERROR]` line that tells you
   to run `setup_env.bat` first or to give the environment name, and stops. It
   never creates an environment.
4. Without conda, prints `[WARN] conda not found; using py -3` and uses
   `py -3`, or `python` when the launcher is absent.
5. Runs `magnet_app.py`. If the program ends with an error, the window stays
   open so that the message can be read.

### 6.2 From a command prompt

In an Anaconda Prompt:

```
cd /d C:\cryo-lab-monitor\magnet_app
conda activate qd_meas
python magnet_app.py
```

With a venv, use an ordinary command prompt and replace the second line with
`.venv\Scripts\activate`.

### 6.3 What to expect

The program always starts in simulation mode ("Simulation (no hardware)" is
selected). No instrument is contacted until you select "Real (430 + Bluefors)"
and press a connect button. The first log line reads:

```
Program started. The default mode is "Simulation"; hardware is only contacted after you switch to "Real (430 + Bluefors)" and press connect. Esc = emergency PAUSE.
```

To start in a particular language regardless of the saved setting, set
`MAGNET_APP_LANG` first, for example `set MAGNET_APP_LANG=en` before
`python magnet_app.py`.

## 7. First-run settings

Open the "Settings" tab. Settings are stored in `magnet_app/settings.json`,
which is ignored by git. The file is written when you press "Save settings"
(the button at the bottom of the tab) and when the program is closed. The [user manual](docs/user-manual.md) describes
every field; the ones that matter on a first run are listed here.

### 7.1 Bluefors temperature API

| Field | What to enter | Default |
|---|---|---|
| Host IP | Address of the control PC that runs the Bluefors Control Software, for example `192.168.1.100`. | `192.168.0.103` |
| HTTPS port | The encrypted API port of the Control Software. | `49098` |
| API key | The key created for this program on the control PC, for example `YOUR_API_KEY`. Read access is sufficient. | empty |
| Remember API key (stored as plain text) | When ticked, the key is written to `settings.json` unencrypted. When not ticked, the key is not saved and has to be entered again after each start. Leave it unticked on shared computers and when the folder is synchronised to a cloud service. | not ticked |
| Certificate fingerprint (SHA-256) | Filled in by "Fetch fingerprint", see below. | empty |

Pinning the certificate fingerprint:

1. Make sure the computer is on the laboratory's internal network.
2. Enter Host IP and HTTPS port, then press "Fetch fingerprint". The program
   connects to the control PC once and shows the SHA-256 fingerprint of its
   certificate.
3. Accept the dialog to fill the field, then press "Save settings".

From then on every connection compares the fingerprint. If it does not match,
the connection is refused and the API key is not sent. If the field is left
empty the program still connects, but the key is sent over unverified TLS and a
warning is logged on each connection. If "Fetch fingerprint" later reports a
mismatch, accept the new fingerprint only after confirming that the certificate
of the Control Software was really replaced.

"Test connection" reads the temperatures once and shows the result.

### 7.2 AMI 430 connection

| Field | What to enter | Default |
|---|---|---|
| Local source IP | Address of this computer's network adapter that is connected to the 430s. | `169.254.5.101` |
| 430 port | `7180`, or `7185` (no Hello message; usable when 7180 is held by a stale connection). | `7180` |
| Data folder | Where sweep data, continuous logs and `magnet_app.log` are written. A relative path is taken relative to `magnet_app`. A folder outside any cloud-synchronised location is recommended. | `sweep_data` |

The addresses of the three 430s are not entered here. They come from
`magnet_config.json` (section 4).

### 7.3 Language

The selector "語言 / Language" in the same group offers `Auto / 自動`,
`繁體中文` and `English`. The choice is saved to `settings.json` as soon as it
is selected and takes effect the next time the program starts.

The language is decided in this order:

1. the environment variable `MAGNET_APP_LANG` (`zh` or `en`), if set;
2. `"language"` in `settings.json` (`zh`, `en` or `auto`);
3. the display language of the operating system: Chinese gives the
   Traditional Chinese interface, anything else gives English.

`check_env.py` and `tools/make_package.py` follow the same rule.

### 7.4 Before the first real connection

Rehearse in simulation mode first, then follow the first-connection procedure
in the [user manual](docs/user-manual.md).

## 8. Moving an installation to another computer

The simplest way is to install on the new computer from GitHub (sections 2
and 3) and then copy the local files listed in section 8.2.

If the new computer has no internet access, or you want to carry local
modifications of tracked files with you, use the packaging tool.

### 8.1 tools/make_package.py

Run it in the project root of a git clone. It needs `git` on `PATH`.

```
cd /d C:\cryo-lab-monitor
python tools/make_package.py
python tools/make_package.py --out D:\transfer
```

| Option | Effect |
|---|---|
| (none) | Writes `cryo-lab-monitor_program_YYYYMMDD.zip` to `dist\` in the project root. `dist/` is ignored by git. |
| `--out FOLDER` | Writes to `FOLDER` instead; the folder is created if needed. |
| `--with-reference` | Also writes `cryo-lab-monitor_reference-docs_YYYYMMDD.zip`, see section 8.3. |
| `-h`, `--help` | Prints the usage and exits without packaging. |

An argument the tool does not know is refused: it prints
`Unknown argument: ...` with the usage and exits without creating anything.

The program ZIP contains exactly the files that git tracks (`git ls-files`),
in the state they have in your working folder, under a top-level folder
`cryo-lab-monitor/`. It contains no `.git` folder and no ignored or untracked
file. Files you have created but not yet added to git are therefore missing
from it. After writing, every ZIP is read back and its checksums are verified.

Output of a run (English interface):

```
Packaging C:\cryo-lab-monitor → D:\transfer
  The program ZIP contains only files tracked by git (no .git, no untracked or ignored files)
  cryo-lab-monitor_program_20261225.zip: 43 file(s), 0.8 MB uncompressed, ZIP 0.3 MB, integrity check passed
  The vendor documents (reference/) were not packaged. Add --with-reference when moving to another computer of your own; that ZIP must not be distributed publicly.

The following local files were not packaged (they are not under version control); when moving to another computer, copy them by hand to the same location:
  magnet_app/settings.json (not on this computer)
  magnet_app/magnet_config.json (present)
  settings.json may contain the API key in plain text; magnet_config.json is the magnet configuration of this system, and without it the new computer can only run in simulation mode.
Done. Copy the ZIP to the new computer, unzip it and follow the installation instructions in the project folder.
```

The file count and sizes depend on the version.

On the new computer, extract the ZIP (this creates `cryo-lab-monitor\`),
then continue with section 3. Because the ZIP has no `.git` folder, that copy
cannot be updated with `git pull`.

### 8.2 Local files to copy by hand

These are ignored by git and are never packaged. Copy them to the same
location on the new computer.

| File | Content | Note |
|---|---|---|
| `magnet_app/magnet_config.json` | Magnet configuration of this system. | Without it the new computer runs in simulation mode only. |
| `magnet_app/settings.json` | Program settings, including the pinned certificate fingerprint. | May contain the API key in plain text. If it is not copied, redo section 7. |
| `magnet_app/measure_hook.py` | Your measurement hook, if you wrote one. | Not listed by the tool. |
| Your data folder (default `magnet_app/sweep_data/`) | Sweep data and logs. | Only if you want the old data on the new computer. Not listed by the tool. |

Transfer `settings.json` and `magnet_config.json` over a channel you trust, and
do not attach them to issues, e-mails or public posts.

After copying, on the new computer:

1. Run `setup_env.bat` or `python check_env.py --tests`.
2. Check the `Local source IP` line. The network adapter of the new computer
   that is connected to the 430s needs the address stored in the settings, or
   the setting has to be changed.
3. If "Remember API key" was not ticked, enter the API key again.
4. Rehearse once in simulation mode before connecting to hardware.

### 8.3 --with-reference: never publish this ZIP

`--with-reference` is for people who keep their own copies of vendor documents
in a local folder `reference/` in the project root. That folder is ignored by
git and is not part of this project. With the option, the tool prints a
warning and packs the whole folder into
`cryo-lab-monitor_reference-docs_YYYYMMDD.zip`. Extracting both ZIPs to the
same location merges them into one `cryo-lab-monitor\` folder. If there is no
`reference/` folder the tool says so and writes only the program ZIP.

That ZIP contains copyrighted vendor material that may also be subject to
confidentiality obligations. Keep it for yourself or move it within your own
laboratory. Do not publish it, do not upload it to GitHub (including Releases
and issue attachments), and do not share it through a public link.

## 9. Updating

With a git clone:

```
cd /d C:\cryo-lab-monitor
git pull
cd magnet_app
setup_env.bat
```

`setup_env.bat` installs any newly required package and runs the check and the
tests again. With a manually managed environment, run
`python -m pip install -r requirements.txt` and `python check_env.py --tests`
instead.

`git pull` does not touch `magnet_config.json`, `settings.json`,
`measure_hook.py` or your data folder, because git ignores them.

Without git (Download ZIP or a packaged ZIP): extract the new version to a new
folder, copy the local files of section 8.2 into it, and run the setup there.
Keep the old folder until the new one has passed the check.

After every update:

1. Make sure the result has no `[FAIL]` and that the line
   `Magnet configuration file` is still `[OK]`. The loader rejects missing and
   unknown fields, so if a new version changes the format, compare your file
   with the new `magnet_config.example.json`.
2. Run the operations you intend to perform once in simulation mode before
   switching to real hardware.

## 10. Uninstalling

The program installs nothing system-wide. It writes only inside its own folder
and in the data folder you configured.

1. Keep what you still need: your data folder, `magnet_app/magnet_config.json`,
   `magnet_app/settings.json` and `magnet_app/measure_hook.py`.
2. Delete the project folder. `settings.json` may hold an API key in plain
   text; make sure no copy is left in backups or synchronised folders you do
   not control.
3. Remove the Python environment if nothing else uses it:
   - conda: `conda env remove -n qd_meas` (or the name you chose). If the
     environment already existed before `setup_env.bat` was run, or other
     programs use it, leave it.
   - venv: the `.venv` folder is inside the project folder and is deleted with
     it.
   - No conda and no venv: the packages were installed into the Python
     installation itself. They can be removed with
     `python -m pip uninstall matplotlib numpy requests pillow pytest` if no
     other program needs them.
4. If the API key is no longer needed, delete it in the Bluefors Control
   Software.
