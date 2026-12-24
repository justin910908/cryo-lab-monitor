# Three-Axis Vector Magnet Control Program: User Manual

**English** | [繁體中文](user-manual.zh-TW.md)

Applies to: `magnet_app` (three AMI Model 430 programmers + Bluefors temperature interlock)　|　Manual updated: 2026-12-25

> **Disclaimer and safety notes (read before first use)**
>
> **Disclaimer**
>
> - This program is open-source software released under the MIT licence. It is provided "as is", **without warranty of any kind** (see [LICENSE](../LICENSE) in the project root). The author accepts no responsibility for equipment damage, quenches, data loss or personal injury resulting from its use.
> - This project is not affiliated with, or endorsed by, American Magnetics, Inc. (AMI) or Bluefors Oy. Vendor manuals and specification sheets are not distributed with this project; obtain them from AMI and Bluefors.
> - The program has only been used on the author's own system: three AMI Model 430 programmers driving one 3-1-1 T vector magnet mounted in a Bluefors dilution refrigerator. Before using it on any other equipment, **you must check every limit yourself**: the contents of `magnet_config.json` ([2.3](#23-creating-magnet_configjson)) and the allowed region `VECTOR_CONFIG` in the code ([15.2](#152-changing-the-hard-limits)). Wrong values can quench or damage the magnet.
> - The program does not replace the manufacturer's quench protection, your laboratory's safety rules, or a trained operator.
>
> **Safety notes**
>
> 1. This program controls a superconducting vector magnet. The program is only an aid; **the RAMP/PAUSE key on the 430 front panel is always the final, physical emergency stop**. Before operating, make sure you know where the three 430s are.
> 2. The magnet thermometer must read below **4.2 K** before the magnet may be operated (this is the specification requirement of the magnet model this program was written for; your own magnet's specification sheet takes precedence). The temperature interlock pauses at 4.0 K by default and cannot be set higher than 4.2 K.
> 3. The combined field of the three axes must not exceed **1 T**; only the pure Z direction may go up to the Z-axis field limit (**3 T** for a 3-1-1 T magnet). Operation outside this range is not covered by the manufacturer's rating for this kind of magnet, and the program blocks it.
> 4. **Only one program may control the magnet at a time**: do not send commands to the same set of 430s from this program, MagnetDAQ and a Jupyter notebook simultaneously.
> 5. On first use, and after every program update, run the complete procedure you intend to perform in "Simulation" mode before switching to "Real".
> 6. The protections above exist only in this program's interface and in the vector functions of `vector_sweep_core.py`. If you use the low-level driver `ami430_control.AMI430` directly, there is no allowed-region check and `magnet_config.json` is not checked either (see [15.1](#151-using-the-core-modules-in-a-jupyter-notebook)).

## Contents

1. [System overview](#1-system-overview)
2. [Installation](#2-installation)
3. [First-time setup](#3-first-time-setup)
4. [Screen tour](#4-screen-tour)
5. [Routine operation](#5-routine-operation)
6. [Going to a target manually](#6-going-to-a-target-manually)
7. [Rotation sweep](#7-rotation-sweep)
8. [Pause, stop and emergency PAUSE](#8-pause-stop-and-emergency-pause)
9. [Temperature interlock](#9-temperature-interlock)
10. [Field limits and the allowed region](#10-field-limits-and-the-allowed-region)
11. [Data files](#11-data-files)
12. [Measurement hook: measuring automatically at every point](#12-measurement-hook-measuring-automatically-at-every-point)
13. [Handling abnormal situations](#13-handling-abnormal-situations)
14. [Message reference](#14-message-reference)
15. [Advanced use](#15-advanced-use)
16. [Appendices](#16-appendices)

The interface text quoted in this manual is the wording of the English interface. The interface can also be switched to Traditional Chinese ([2.5](#25-interface-language)); for the wording of the Chinese interface see the [Chinese manual](user-manual.zh-TW.md).

---

## 1. System overview

### 1.1 Hardware and network

```
                    Lab network                           Dedicated magnet switch
Bluefors control PC ◄──────────► Measurement PC (this program) ◄──────────► AMI 430  X axis
e.g. 192.168.1.100               adapter on the magnet switch               AMI 430  Y axis
Control Software                 ("Local source IP")                        AMI 430  Z axis
API: HTTPS 49098                                                  (addresses in magnet_config.json)
  └─ Bluefors temperature controller
       └─ magnet thermometer, 4K plate, 50K plate, Still, MXC
```

- The **measurement PC** runs this program. It normally uses two network adapters: one on the lab network to read the Bluefors temperatures, the other on the switch of the three 430s; the address of the latter goes into "Local source IP" on the "Settings" tab.
- The **three AMI 430s** accept remote commands over Ethernet (TCP port 7180); each one controls the coil current of one axis. Their addresses, names and serial numbers are written in `magnet_config.json`.
- The **Bluefors control PC** runs the Control Software. The program only **reads** temperatures from its API and never writes any setting.

### 1.2 What the program does and does not do

| It does | It does not |
|---|---|
| Ramp all three axes synchronously to any vector, automatically avoiding paths that leave the allowed region | Control the refrigerator (valves, pumps, heaters) |
| Run rotation sweeps along a great-circle or spiral path, dwelling at each point and calling a measurement routine | Operate the persistent switch |
| Temperature interlock: automatic PAUSE when the magnet is too warm, the temperature cannot be read, or the data cannot be trusted | Change hardware settings of the 430 such as the coil constant or current limit |
| Detect a QUENCH and PAUSE the other axes | Replace front-panel operation; the front panel can always take over |
| Log the field and the stage temperatures to CSV | |

### 1.3 Magnet parameters and the program's hard limits

This program was written for an AMI MAxes 3-1-1 T vector magnet (model CC-MX-311-096-000-LD) in a Bluefors XLD400sl. The numbers differ for every installation, so they are **not written in the code**; they come from two sources:

| Source | Contents | Location |
|---|---|---|
| Per-installation magnet configuration | For each axis: 430 address, name, serial number, coil constant, current limit, field limit, ramp rate limit | `magnet_app/magnet_config.json` (a local file, not under version control; you fill it in from your own magnet specification sheet and the actual settings of your 430s, see [2.3](#23-creating-magnet_configjson)) |
| Allowed region for the combined field of the three axes | A sphere of ≤ 1 T in any direction, plus the pure Z axis up to the Z-axis field limit; magnet temperature limit 4.2 K | `VECTOR_CONFIG` in `vector_sweep_core.py`, and `bluefors_temp.py` (valid for a 3-1-1 T magnet; for any other magnet the code must be changed first, see [15.2](#152-changing-the-hard-limits)) |

Placeholder values in the template `magnet_config.example.json` (**not the values of any real magnet**; they only illustrate the format). Simulation mode uses these placeholders when there is no valid `magnet_config.json`; once a valid file exists, simulation uses the values of that file:

| Item | X axis | Y axis | Z axis |
|---|---|---|---|
| 430 name / serial number | X-AXIS / 430-00-001 | Y-AXIS / 430-00-002 | Z-AXIS / 430-00-003 |
| Coil constant | 0.016 T/A | 0.016 T/A | 0.044 T/A |
| Current limit | 65 A | 65 A | 70 A |
| Single-axis field limit | 1.0 T | 1.0 T | 3.0 T |
| Ramp rate limit | 0.05 T/min | 0.05 T/min | 0.05 T/min |

- **Combined field**: ≤ 1 T in any direction; the pure Z direction may go up to the Z-axis field limit.
- **Ramp rate**: all three axes always use the same ramp rate limit (the smallest of the three configured values). With 0.05 T/min, for example, 1 T takes 20 minutes and 3 T on the Z axis takes 60 minutes.
- On screen, these hard limits can only be **lowered** (see [chapter 10](#10-field-limits-and-the-allowed-region)).
- Without a valid `magnet_config.json` the program can only be used in simulation mode; connecting to real hardware is refused.

---

## 2. Installation

Short installation instructions are also given in [INSTALL.md](../INSTALL.md) in the project root. If the measurement PC is already set up, skip to [chapter 3](#3-first-time-setup).

### 2.1 Getting the program

Choose one of:

- **From GitHub**: `git clone https://github.com/justin910908/cryo-lab-monitor`
- **As a ZIP, to move it to another computer of your own**: on the original computer (in the project root; git is required) run `python tools/make_package.py --out <output folder>` (without `--out` the output goes to `dist/`). This produces `cryo-lab-monitor_program_<date>.zip`. It contains only the files tracked by git (program, tests, documentation), without `.git` and without any untracked or ignored file. Unzipping it on the new computer gives a `cryo-lab-monitor\` folder. The complete procedure for moving an installation, and the other options, are described in chapter 8 of [INSTALL.md](../INSTALL.md).

The following local files are **not on GitHub and are never packaged**. When changing computers, copy them by hand to the same location on the new computer, or create them again there:

| File | Contents |
|---|---|
| `magnet_app/magnet_config.json` | The magnet configuration of this installation; without it only simulation mode is available ([2.3](#23-creating-magnet_configjson)) |
| `magnet_app/settings.json` | Program settings; contains the API key in plain text if "Remember API key" is ticked ([chapter 3](#3-first-time-setup)) |

Vendor manuals (the AMI Model 430 manual, the magnet specification sheet, the Bluefors API documentation) are not distributed with this project; obtain them from American Magnetics and Bluefors ([Appendix D](#appendix-d-reference-documents)).

It is advisable to put the program in a folder whose path contains no non-ASCII characters and which is not inside a cloud-synchronized location such as OneDrive, for example `D:\cryo-lab-monitor`; files being synchronized may be locked.

### 2.2 Installing packages and checking the environment

1. Install Anaconda or Miniconda (skip this if you already have it). The program needs Python 3.9 or newer.
2. Open the `magnet_app` folder and double-click **`setup_env.bat`**. It will:
   - Activate the conda environment `qd_meas` (this is only the default name); if it does not exist, it asks whether to create it (Python 3.11). To use another environment, run `setup_env.bat <environment name>` from a command prompt, or set the environment variable `MAGNET_ENV`. If conda is not found it prints `[WARN]` and uses the Python launcher (`py -3`) or the `python` on PATH instead.
   - Install the packages in `requirements.txt` that are missing (matplotlib, numpy, requests, pillow), and pytest. **Packages that are already installed are not upgraded**, so other measurement programs in the same environment are not affected.
   - Run `check_env.py --tests`: this checks the interface language, Python version, packages, graphical interface, Chinese fonts, magnet configuration file, settings file, data folder and local source IP, and runs the unit tests once. No instrument is contacted in this step.
3. Continue only if the result shows no `[FAIL]`. Common `[WARN]` items:

| Item and message | What to do |
|---|---|
| Magnet configuration file: Only simulation mode is available; connecting to real hardware is refused. | There is no valid `magnet_config.json` yet. Create it as described in [2.3](#23-creating-magnet_configjson); if you only want to try simulation mode first, you can ignore this for now |
| Local source IP: this computer has no address … | Set the network adapter connected to the magnet switch to this IP; or change "Local source IP" on the "Settings" tab to the address this computer actually has |
| Chinese font for the interface / Chinese font for the plots: no Chinese font found | Only a `[WARN]` when the interface language is Chinese: Chinese text in the interface or the plots may show as boxes; control is not affected. With the English interface no Chinese font is needed and these items are `[OK]` |
| openssl (only needed for the tests): not found | The HTTPS unit tests are skipped and `tests/gui_e2e.py` cannot run; installing Git for Windows provides it |

The environment check can also be run on its own: in the `magnet_app` folder run `python check_env.py` (add `--tests` to run the unit tests as well).

### 2.3 Creating magnet_config.json

This file must exist before real hardware can be connected. If you only use simulation mode you can skip this section.

1. In the `magnet_app` folder, copy `magnet_config.example.json` to `magnet_config.json` (same folder; this file name is excluded by `.gitignore` and will not enter version control).
2. Open it in a text editor and replace **every value** of the three axes x, y and z under `axes` with your own:

| Field | Contents | Source and rules |
|---|---|---|
| `ip` | Network address of that axis' 430 | Network setup on the 430 front panel |
| `name` | System name of the 430 (the reply to `IPNAME?`) | At least 3 characters; when connecting, the name reported by the 430 must contain this text |
| `serial` | Serial number of the 430 (it appears in the reply to `*IDN?`) | At least 5 characters; the reply to `*IDN?` must contain this text |
| `coil_constant_t_per_a` | Coil constant, in T/A | Identical to the value stored in the 430 (with the field units set to tesla); tolerance 2e-5 T/A |
| `current_limit_a` | Current limit, in A | Identical to the current limit stored in the 430 (tolerance 1e-3 A), and not higher than the rated current on the magnet specification sheet |
| `field_limit_t` | The highest field this program may request on that axis, in T | Must not exceed coil constant × current limit, nor the rated field on the specification sheet; must equal the upper bound of the 430's single ramp segment (tolerance 2e-3 T). The Z value is also the limit for the pure Z direction |
| `ramp_rate_t_per_min` | Software ceiling for the ramp rate, in T/min | The ramp rate of the 430 must not be higher than this value; choose a value not higher than the rated ramp rate on the specification sheet |

3. **Delete the line `"_example": true`.** A file that still contains this line is treated as the example file, and the program refuses to connect to or operate real hardware with it.
4. Save the file and run `python check_env.py` again; "Magnet configuration file" should now show `[OK]` and list the addresses and names of the three axes.

Further rules for the file:

- Keys beginning with `_` are comments and are ignored (the `_readme` of the example file may be kept or deleted). Apart from these, the top level may only contain `axes`; `axes` must contain exactly the three axes x, y and z, and each axis exactly the seven fields in the table above. An extra key, a missing key, a wrong type, NaN/Infinity, a duplicate key, or a number that is not greater than 0 makes the whole file invalid.
- Strings must not contain whitespace. The `ip`, `name` and `serial` of the three axes must all differ, and the `name`/`serial` of one axis must not be part of that of another axis (otherwise a mis-wired axis could not be detected).
- Numbers must be JSON numbers (`0.05`, not `"0.05"`).
- The `field_limit_t` of the Z axis must not be lower than the combined-field limit of 1 T; `ramp_rate_t_per_min` must not be lower than 0.0001 T/min.
- The three 430s must be set to field units of tesla and ramp-rate time units of minutes, with exactly **one** ramp segment each.

**Do not guess a value you are not sure about**: read the actual settings from the 430 front panel or MagnetDAQ, and compare them with the magnet manufacturer's documents. When connecting, and before every sweep, the program compares this file item by item with the values actually reported by the three 430s, and refuses to operate if they do not match.

If the file does not exist or is invalid, the program still starts; the log shows "⚠ No valid magnet configuration file: only simulation mode is available (connecting to real hardware is refused): …" followed by the reason, and simulation mode works as usual.

### 2.4 Starting the program

Double-click **`run_magnet_app.bat`** in the `magnet_app` folder. It finds Anaconda/Miniconda by itself, activates the `qd_meas` environment and starts the program; if an error occurs the window stays open so that you can read the message.
If your environment is not called `qd_meas`, run `run_magnet_app.bat <environment name>` from a command prompt, or set the environment variable `MAGNET_ENV`. You can also start the program by hand from an Anaconda Prompt:

```
conda activate qd_meas
cd /d "D:\cryo-lab-monitor\magnet_app"
python magnet_app.py
```

The program always starts in **simulation mode** and touches no hardware. The first line of the log reads "Program started. The default mode is "Simulation"; hardware is only contacted after you switch to "Real (430 + Bluefors)" and press connect. Esc = emergency PAUSE."

### 2.5 Interface language

The interface is available in Traditional Chinese and English. The language is decided in this order:

1. The environment variable `MAGNET_APP_LANG` (`zh` or `en`).
2. `"language"` in `settings.json` (`zh`, `en` or `auto`; the default is `auto`).
3. The display language of the operating system: Chinese on a Chinese system, English on every other system.

To change it inside the program: "Settings" tab → "AMI 430 connection" block → the "**語言 / Language**" list; choose "Auto / 自動", "繁體中文" or "English". The choice is saved to `settings.json` immediately and **takes effect after the program is restarted**. If the environment variable `MAGNET_APP_LANG` is set, it takes precedence over this list.

The language only affects the text on screen, the log messages and the output of `check_env.py`; CSV column names, file names and the keys of the configuration files do not change with the language.

---

## 3. First-time setup

### 3.1 Enabling the API and creating a key on the Bluefors control PC

This has to be done only once, by someone who is allowed to operate the Bluefors control PC. For the exact menu locations, follow your version of the Control Software and the Bluefors API documentation; what has to be achieved is:

1. Enable the API in the API settings of the Control Software and confirm the HTTPS (encrypted) port; this program uses **49098** by default.
2. Add a key for this program to the list of access keys. **Grant it permission to read values only**; this program never writes and needs nothing more.
3. Hand the key string to the person who will use this program. Do not paste it into shared documents or chat groups.

Basis: Bluefors Remote Access Control API Gen.1 Technical Reference v4.0 (obtain it from Bluefors).

### 3.2 Filling in the Settings tab

Switch to the "**Settings**" tab on the right-hand side of the program:

| Field | What to enter | Default |
|---|---|---|
| Host IP | IP of the Bluefors control PC, e.g. `192.168.1.100` | 192.168.0.103 |
| HTTPS port | The encrypted port of the Control Software | 49098 |
| API key | The key created in the previous step | (empty) |
| Remember API key (stored as plain text) | When ticked, the key is stored in **plain text** in `settings.json`. If the `magnet_app` folder is in a cloud-synchronized location the key will be synchronized as well; do not tick this on a shared computer | Not ticked |
| Certificate fingerprint (SHA-256) | Press "**Fetch fingerprint**" to fill it in automatically (see 3.3) | (empty) |
| Magnet / 4K plate / 50K plate / Still / MXC node | The name of each stage temperature in the API; normally no change is needed | `mapper.bf.temperatures.tmagnet`, `…t4k`, `…t50k`, `…tstill`, `…tmixing` |
| Read interval (s) | How often the temperature is read; must be shorter than the read-gap limit (30 s) | 2 |
| Local source IP | The address of the measurement PC's network adapter that is connected to the magnet switch | 169.254.5.101 |
| 430 port | 7180 (normal) or 7185 (sends no Hello message; use it when 7180 is held by a stale connection) | 7180 |
| Data folder | Location of the sweep CSV files, the continuous log and the log file. **A location outside any cloud-synchronized folder is recommended**, e.g. `D:\magnet_data`; files being synchronized may be locked | `sweep_data` (next to the program) |
| Simulation speed-up | Time acceleration factor of simulation mode; 60 means 1 second = 1 minute | 60 |
| 語言 / Language | Interface language ([2.5](#25-interface-language)) | Auto / 自動 |

When finished, press "**💾 Save settings**". The settings are also saved automatically when the program is closed.

**The magnet node must be correct**: the temperature interlock looks only at the temperature of the "Magnet node". If the node points at another stage (for example MXC), the interlock reads something like 0.02 K, which is impossible for the magnet; the program then decides "below the plausible lower limit" and refuses to ramp. Nevertheless, check during "Test connection" that the magnet reading is plausible (in normal operation it should be clearly above 1.5 K and below 4.2 K).

### 3.3 Pinning the Bluefors certificate fingerprint

The HTTPS service of the Control Software uses a self-signed certificate, so ordinary certificate verification fails. The program uses **fingerprint pinning** instead to confirm that it is talking to the real control PC, so that the API key cannot be captured by an impostor on the local network.

1. Make sure the measurement PC is connected to the lab's internal network and that there are no unknown devices on it.
2. Press "**Fetch fingerprint**". The program connects to the control PC once and shows the fingerprint for you to confirm.
3. Press "Yes" to accept, then press "💾 Save settings".
4. From then on the fingerprint is compared at every connection. **If the fingerprint does not match, the program refuses to connect and does not send the API key.**

If "Certificate fingerprint mismatch" appears later: first ask the person responsible for the Bluefors PC whether the Control Software has been reinstalled or the certificate replaced. Press "Fetch fingerprint" to overwrite the stored value only if you have confirmed that the change is legitimate; if you cannot confirm it, do not accept.

With the fingerprint field empty the program can still connect, but every time the temperature is connected the log warns "⚠ The Bluefors certificate fingerprint is not pinned…".

### 3.4 Testing the temperature connection

Press "**Test connection**". The program reads the five stage temperatures in the background and shows the result, for example (the numbers are illustrative only):

```
Connection successful.
Magnet: 3.1012 K  status=SYNCHRONIZED  age=3 s  valid=True
4K plate: 3.0015 K  status=SYNCHRONIZED  age=3 s  valid=True
...
```

- `status` is normally `SYNCHRONIZED` (`CHANGED`, `INDEPENDENT` and `QUEUED` are also accepted); any other status, or `outdated`, gives `valid=False`, which the interlock treats as unsafe. A stage with no valid reading at all is shown as "✗" followed by the reason.
- `age` is the age of the data, normally only a few seconds. A large value means that the Control Software is not updating, or that the clocks of the two computers differ considerably.
- If the magnet reading is below 1.5 K, the result contains an extra warning line: the node may point at another stage.
- If no fingerprint is pinned, the first line reads "Connection successful. (⚠ certificate fingerprint not pinned)".

### 3.5 Simulation rehearsal

Always do this on first use (`magnet_config.json` is not needed):

1. In "Connection" at the top left choose "**Simulation (no hardware)**" and press "**Connect all**".
2. Switch to the "Rotation sweep" tab and start a small sweep (start B=0.1 T, θ=0°; end θ=90°; 5 points).
3. While the sweep is running, enter **4.5** in "Simulated temperature" on the temperature panel and press **Enter** (or use the up/down arrows; typing without pressing Enter has no effect). Confirm that all three axes stop and that "Current operation" shows the interlock reason. Then change it back to **3.5**, press Enter, and confirm that the sweep resumes automatically.
4. Tick "Simulate API outage" and wait: after about 30 seconds of real time (the read-gap limit; the simulation speed-up does not shorten it) the interlock reports that temperature readings are interrupted and issues a PAUSE; untick it and the operation recovers.
5. Try Esc (emergency PAUSE), "⏵ Resume" and "⏹ Stop and zero" once each, to become familiar with how they differ ([chapter 8](#8-pause-stop-and-emergency-pause)).
6. Press "Disconnect all".

### 3.6 First operation on real hardware

First confirm that `magnet_config.json` has been created and that `check_env.py` reports `[OK]` for it ([2.3](#23-creating-magnet_configjson)).

1. After "Disconnect all", choose "**Real (430 + Bluefors)**".
2. Press "🔌 Connect magnet (X/Y/Z)". The program checks the name, serial number, units, coil constant, current limit and ramp rate of the three 430s item by item; when everything matches, the log shows "✅ Name, serial number, units, coil constant, current limit and ramp-rate segments of the three 430s verified".
   Without a valid `magnet_config.json` the program opens no connection at all; a "Magnet configuration file" error dialog appears and the log shows "❌ Refused to connect to real hardware: …".
3. Press "🌡 Connect temp. (Bluefors)" and wait until the temperature panel shows "Interlock: OK".
4. Go manually to **(0, 0, 0.05) T** ([chapter 6](#6-going-to-a-target-manually)), check that the field and the states look normal, then press "⏹ Zero".
5. Only when this step has gone well should you start real sweeps.

---

## 4. Screen tour

### 4.1 Top toolbar

| Element | Description |
|---|---|
| Mode label | "Simulation mode" (blue) or "⚠ Real-hardware mode" (red). **Look here before operating** |
| Status lights | Four dots for X, Y, Z and Temperature. Axis dots: green = HOLDING or AT ZERO, amber = field changing (ramping, zeroing), blue = PAUSED or another state, red = QUENCH, grey = not connected. Temperature dot: green = interlock OK, red = not safe, grey = not connected |
| QUENCH banner | When any axis quenches, a red "⚡ QUENCH: axis X" appears and a bell sounds |
| ⛔ Emergency PAUSE (all axes)  [Esc] | All three axes PAUSE immediately and the field is held. The **Esc** key does the same and works on every tab |

### 4.2 Left column (top to bottom)

| Panel | Contents |
|---|---|
| **Connection** | Mode selection; "🔌 Connect magnet (X/Y/Z)", "🌡 Connect temp. (Bluefors)", "Connect all", "Disconnect all". While any connection exists, or a connection is being made, the mode is locked ("(disconnect all to change mode)" is shown beside it); to change the mode, "Disconnect all" first |
| **Cryostat temperatures / magnet temperature interlock** | The Magnet (interlock) and 4K plate temperatures in large type; 50K plate, Still and MXC below. The status line shows "Interlock: OK" or the reason it is not safe. Thresholds: "Pause ≥", "Resume ≤", "Max age" → "Apply". The "Guard" check box. In simulation mode also "Simulated temperature" and "Simulate API outage" |
| **Field limits (software; only below the hard limits)** | "\|B\| ≤", "Z only ≤", "Rate ≤", "X ≤", "Y ≤", "Z ≤", with the hard limits in parentheses; "Apply limits", "Restore hard limits" |
| **Axis status** | Field, state and target of each axis; combined field \|B\|, θ, φ; "Clear QUENCH", "Read 430 errors" |
| **Manual control** | "Cartesian (Bx, By, Bz)" or "Spherical (B, θ, φ)"; "▶ Go to target", "⏸ Pause", "⏵ Resume", "⏹ Zero" |
| **Current operation** | The current operation (Idle / Going to target… / Sweeping i/n / Zeroing…), progress, "Elapsed … \| est. remaining …", and the reason for an interlock pause |
| **Continuous logging (field + stage temperatures → CSV)** | "Enable: one row every N s": continuously writes the field and the stage temperatures to a CSV file |

The status bar at the bottom of the window shows the latest log line on the left and, on the right, the connection status of the magnets and the temperature together with the limits currently in effect.

### 4.3 Tabs on the right

| Tab | Contents |
|---|---|
| **Rotation sweep** | "🔵 Start" and "🟢 End" (Total field B, Angle from Z, θ, Azimuth in XY, φ), Measurement points, Dwell per point, Path mode, Save GIF animation; 3D path preview and time estimate; "▶ Start sweep", "⏹ Stop and zero" |
| **Live 3D** | The actual trajectory and present position during a sweep |
| **Temperature plot** | Magnet and 4K plate temperatures, with a red dashed line (pause threshold) and a green dashed line (resume threshold); time range 10 min / 30 min / 1 h / All |
| **Log** | All messages (also written to `magnet_app.log` in the data folder); "Clear view" only clears the display and does not delete the file |
| **Settings** | See [3.2](#32-filling-in-the-settings-tab); at the bottom, "Magnet hard parameters (read-only)" lists the per-axis configuration currently loaded (from `magnet_config.json`) and the allowed region (from `VECTOR_CONFIG` in `vector_sweep_core.py`). Without a valid `magnet_config.json`, its first line reads "⚠ No valid magnet_config.json: the values below are placeholders for simulation; real-hardware mode cannot connect." and the reason is appended |

---

## 5. Routine operation

### 5.1 Checks before starting

- [ ] The Bluefors Control Software shows a stable magnet temperature, clearly below 4.2 K.
- [ ] No QUENCH indicator on the front panels of the three 430s; the units are **T** and **T/min** (if they have been changed to kG or per second, the program refuses to connect).
- [ ] No other person or program (MagnetDAQ, a notebook) is controlling the magnet.
- [ ] You know where the RAMP/PAUSE keys on the three 430 front panels are.
- [ ] If the experiment requires it, the pulse-tube compressor and the cooling water are in normal operation.

### 5.2 Operation

1. Start the program, choose "Real (430 + Bluefors)" and press "Connect all".
2. Confirm that two ✅ lines appear in the log (430s verified, temperature source connected) and that the temperature panel shows "Interlock: OK".
3. If this experiment needs lower limits (for example only 0.5 T allowed), set them on the "Field limits" panel first and press "Apply limits".
4. Operate with "Manual control" or "Rotation sweep". In real-hardware mode every operation that moves the magnet first asks for confirmation.
5. During operation, watch "Temperature plot" and "Current operation"; turn on "Continuous logging" if a long-term record is needed.

### 5.3 Finishing

1. Press "⏹ Zero" and wait until the log shows "✅ All three axes AT ZERO" and the state of all three axes is AT ZERO.
2. Press "Disconnect all", then close the program. The settings are saved automatically.
3. If the field is to stay at the last point after a sweep (for example for an overnight measurement), tell other people that the magnet is at field. Note that the temperature interlock only pauses a field that is changing. It never lowers or zeroes a field that is being held: if the magnet warms up while at field, this program takes no action. Protection in that situation must come from the 430 and the magnet's own quench protection.

---

## 6. Going to a target manually

1. On the "Manual control" panel choose the coordinate mode:
   - **Cartesian (Bx, By, Bz)**, in T.
   - **Spherical (B, θ, φ)**: B is the total field, θ the angle from +Z, φ the azimuth in the XY plane measured from +X, in degrees.
2. Enter the target. The line below shows immediately whether the target is inside the allowed region; if it is not, "▶ Go to target" cannot be pressed.
3. Press "▶ Go to target"; in real-hardware mode you are asked to confirm once more.

The program then carries out the following steps automatically:

- **Path planning**: if the straight line to the target would leave the allowed region (for example from 2 T on pure Z to (0.5, 0, 0.5) T), it first passes through a waypoint on the Z axis; the log lists "Waypoints required: …".
- **Synchronizing the three axes**: the three axes use the same ramp rate limit, scaled in proportion to their displacements, so that they start together and arrive together and the trajectory is a straight line.
- **PAUSE before every leg**: if the target of a 430 is changed while it is not PAUSED, it starts ramping at once (AMI Model 430 manual rev 14, p.149). The program therefore first pauses all three axes, sets the ramp rates and targets while they are PAUSED, and **sends RAMP only after confirming that the temperature interlock is safe**. If the temperature is not safe, the ramp does not start at all.
- **Confirming arrival**: after the 430s report arrival, the measured field is checked against the target.

On arrival the log shows "✅ Arrived at (…) T" and the field is held at the target.

---

## 7. Rotation sweep

Set the following on the "Rotation sweep" tab:

| Parameter | Description |
|---|---|
| 🔵 Start / 🟢 End | Total field B (T), Angle from Z, θ (°), Azimuth in XY, φ (°) |
| Measurement points | 2–500, including the start and end points |
| Dwell per point (s) | How long to wait after reaching each measurement point before the measurement hook is called |
| Path mode | **Great circle (slerp)**: along the great circle from start to end, turning by the same angle at every step, with B varying linearly; use this for a true rotation of the field direction. **Spiral: θ, φ linear**: θ and φ vary linearly at the same time; when both change, the trajectory is a spiral and not a rotation at constant angular speed |
| Save GIF animation | One frame is stored per measurement point and the frames are combined into a GIF when the sweep ends |

- The 3D preview draws the path, the waypoints and the allowed region; if the path leaves the region, "Path leaves the allowed region" is shown and "▶ Start sweep" cannot be pressed.
- The estimated time (calculated with the current ramp rate limit) is shown beside the "⏹ Stop and zero" button. During a sweep, "Current operation" shows the elapsed and the estimated remaining time.
- If the start point differs from the present field, the program first moves from the present position to the start point (with the same safe path planning).
- **During the dwell the program keeps watching the three axes**: if an axis is moving (someone sent RAMP from the front panel or another program), an axis quenches, or the field has left the measurement point, all three axes are paused and the sweep is aborted. Before the measurement hook is called, the program checks once more that the field is still at the measurement point, so that a measurement is not recorded against the wrong field.
- When the sweep is complete **the field is held at the last point**, and the log reminds you: "✅ Sweep complete; the field is held at the last point (to zero it, press "Stop and zero" or "Zero")".

Every sweep produces `sweep_YYYYMMDD_HHMMSS.csv` (and a `.gif`) in the data folder; for the columns see [chapter 11](#11-data-files).

---

## 8. Pause, stop and emergency PAUSE

| Button | Pressed while an operation is running | Pressed while no operation is running | Field |
|---|---|---|---|
| **⏸ Pause** | All three axes PAUSE at the next poll (within 0.5 s); the operation is still in progress and waits for "Resume" | Sends PAUSE to all three axes | Held |
| **⏵ Resume** | Releases the pause; the three axes continue | If the last interruption was of a **zeroing** → continues zeroing; otherwise reads back the present targets of the 430s, plans the path again and goes there | Depends on the operation |
| **⏹ Zero** | (cannot be used during an operation) | Zeroes all three axes | Ramps to 0 |
| **⏹ Stop and zero** (on the "Rotation sweep" tab; also works for a manual go-to) | Stops the current operation → PAUSE → zero. If it is pressed while already zeroing, the zeroing is not interrupted | Same as "⏹ Zero" | Ramps to 0 |
| **⛔ Emergency PAUSE / Esc** | Sends PAUSE to all three axes immediately and ends the operation; **does not zero** | Sends PAUSE to all three axes immediately | Held |
| **RAMP/PAUSE on the 430 front panel** | Always effective. When the program detects an external PAUSE it pauses all three axes together and ends the operation | — | Held |

Details of zeroing:

- Zeroing is protected by the temperature interlock both before and during the ramp. It does not start while the temperature is not safe; if the temperature becomes unsafe on the way it pauses, and continues automatically after recovery.
- The zeroing rate does not exceed the ramp rate limit on the "Field limits" panel; afterwards the ramp rates of the 430s are restored to their original values.
- During zeroing each axis ramps to 0 independently; the field only decreases, so the path is always inside the allowed region.
- After zeroing has been interrupted by Esc or an external PAUSE, pressing "⏵ Resume" **continues zeroing**; it does not pull the field back to the earlier target.

If a PAUSE fails (a 430 does not respond), the log marks the axis concerned with ⛔; go to the front panel of that unit and press PAUSE immediately.

PAUSE and emergency PAUSE do not depend on whether `magnet_config.json` is valid: stopping a change of field is always allowed.

---

## 9. Temperature interlock

### 9.1 How it works

The program reads the magnet temperature once every "Read interval", and every operation that moves the magnet checks the interlock at every poll:

- Magnet temperature **≥ pause threshold** (default 4.0 K) → all three axes PAUSE, a bell sounds once, and "Current operation" shows the reason.
- The temperature must fall to **≤ resume threshold** (default 3.8 K) before the operation continues automatically. The gap between the two thresholds (hysteresis) prevents repeated stopping and starting near the threshold.

Threshold limits: the pause threshold may be at most **4.2 K**; the resume threshold must be below the pause threshold and above 1.5 K. If the input is not valid, "Apply" shows an error and the previous settings remain in force.

### 9.2 Conditions treated as unsafe

Besides over-temperature, any of the following makes the interlock unsafe and causes a PAUSE. The principle is: **without a trustworthy temperature, the magnet is not moved**.

| Condition | Reason text on the status line (excerpt) |
|---|---|
| No temperature has been read yet | No temperature has been read yet |
| No successful reading for more than 30 seconds | Temperature readings interrupted for N s |
| The Control Software marks the data as invalid | Invalid temperature data status (INVALID / DISCONNECTED) |
| The sample is too old (more than "Max age", default 60 s) | Temperature data is N s old |
| The sample timestamp does not change | Temperature data has not updated for N s (timestamp unchanged) |
| The clock of the Bluefors computer is far ahead of this computer | The Bluefors computer's clock is N s ahead of this computer |
| The reading is NaN or infinite | Counted as a failed read: Temperature readings interrupted for N s (once no valid reading has arrived for 30 s) |
| Magnet temperature below 1.5 K (not plausible for a magnet mounted on the 4K plate: thermometer fault or wrong node) | Magnet temperature x K is below the plausible lower limit 1.5 K |
| The local clock went backwards | The local clock went backwards; the temperature read gap cannot be determined |
| The user pressed "⏸ Pause" | Paused by user |
| Temperature monitoring is not connected | No temperature interlock (temperature monitoring is not connected or was interrupted) |

The read gap is measured with a clock that is not affected by adjustments of the computer's time, so changing the computer's time by hand cannot make old data look new.

### 9.3 Temperature guard

"**Guard: also PAUSE external ramps on over-temperature**" is ticked by default. While no operation is running, the program still looks at the state of the three axes every second; if an axis is moving (for example because someone pressed RAMP on the front panel) while the interlock is not safe, it sends PAUSE and the log shows "🛡 Temperature guard: …". It **only pauses and never resumes automatically**. The guard works only while both the magnets and the temperature monitoring are connected in this program. If the temperature is not connected, the guard does nothing: an external ramp is not paused.

### 9.4 Testing the interlock in simulation mode

In simulation mode the "Simulated temperature" can be changed at any time (enter a value and press Enter, or use the up/down arrows), and "Simulate API outage" simulates a temperature that cannot be read. After changing the thresholds or updating the program, use these to confirm that the interlock acts as expected.

---

## 10. Field limits and the allowed region

### 10.1 Allowed region

The program only allows fields within the following range:

- Combined field ≤ 1 T in any direction (a sphere of radius 1 T centred on the origin).
- Or the pure Z direction (transverse component ≤ 5 mT) with |Bz| ≤ the Z-axis field limit (`axes.z.field_limit_t` in `magnet_config.json`; 3 T for a 3-1-1 T magnet).

Together they look like "a ball skewered on a rod along the Z axis". To go from high Z (for example 2.5 T) to a position off the Z axis, the field must first come down along the Z axis to within 1 T; the program inserts this waypoint automatically. If a target or a path is not inside the region, the program blocks it and states the reason.

The 1 T sphere and this shape are written in `VECTOR_CONFIG` in the code and correspond to the specification of a 3-1-1 T vector magnet. For a magnet with a different combined-field rating the code must be changed first ([15.2](#152-changing-the-hard-limits)).

### 10.2 Software limits

The "Field limits" panel lets you lower the limits further for the current experiment:

| Field | Meaning |
|---|---|
| \|B\| ≤ | Combined-field limit in any direction (hard limit 1 T) |
| Z only ≤ | Limit for the pure Z direction (hard limit = Z-axis field limit); cannot be lower than the \|B\| limit |
| Rate ≤ | Common ramp rate limit of the three axes (hard limit = the smallest `ramp_rate_t_per_min` of the three axes; minimum 0.0001 T/min) |
| X ≤, Y ≤, Z ≤ | Single-axis limits (hard limit = the `field_limit_t` of each axis) |

Pressing "Apply limits" takes effect immediately: the preview, the manual target check, the sweep fields and the status bar are all updated. The limits are stored in `settings.json` when "💾 Save settings" is pressed or the program is closed, and are loaded automatically at the next start. "Restore hard limits" returns to the hard limits. **No field can be set higher than its hard limit.**

If the present field is already outside the new limits when they are applied, the program does not change the field by itself; from then on it only accepts targets whose path moves steadily into the allowed region (for example zeroing, or a point straight inward).

### 10.3 Ramp rate

- The three axes use **the same ramp rate limit**: the smallest of the preset ramp rates of the three 430s, the `ramp_rate_t_per_min` values in `magnet_config.json` and the "Rate ≤" field, scaled in proportion to the displacement of each axis.
- If the preset ramp rate of a 430 has been lowered, connecting produces "⚠ … the 430 preset ramp rate … is below the MAGNET_CONFIG value …" (MAGNET_CONFIG in the message means the configuration loaded from `magnet_config.json`). All three axes then move more slowly together; the trajectory is still correct, it just takes longer. This is usually because the ramp rate was not restored when the program was interrupted last time, or because someone lowered it on the front panel; if necessary, set the ramp rate on the 430 front panel back to the value in `magnet_config.json`.
- If the preset ramp rate of a 430 is **higher** than `ramp_rate_t_per_min`, the program refuses to connect (see [14.1](#141-connecting-the-magnets)).
- After each leg the program restores the ramp rate of each 430 to its original preset value.

---

## 11. Data files

Everything is stored in the "Data folder" (default `magnet_app/sweep_data/`). If the configured folder cannot be used (for example because an external disk was unplugged), the program saves to `sweep_data` instead and says so once in the log.

### 11.1 Sweep record `sweep_YYYYMMDD_HHMMSS.csv`

One row per measurement point:

| Column | Description |
|---|---|
| `i` | Index of the measurement point (starting at 0) |
| `time` | Arrival time (ISO format) |
| `tgt_x`, `tgt_y`, `tgt_z` | Planned target (T) |
| `act_x`, `act_y`, `act_z` | Actual field reported by the 430s (T) |
| `B_mag` | Actual combined field (T) |
| `temp_K` | Magnet temperature at that moment (K) |

### 11.2 Continuous log `monitor_YYYYMMDD.csv`

While "Continuous logging" is enabled, one row is written every N seconds (minimum 1 second), with one file per day:

`time, Bx_T, By_T, Bz_T, B_T, state_x, state_y, state_z, T_magnet_K, T_t4k_K, T_t50k_K, T_still_K, T_mxc_K, op`

`op` is the operation in progress at that moment (goto / sweep / zero; empty means idle).

### 11.3 Other files

| File | Description |
|---|---|
| `sweep_*.gif` | Sweep animation |
| `magnet_app.log` | All messages of the Log tab, with the date (the text is in the interface language in use at the time) |
| `magnet_app/settings.json` | Program settings (see [Appendix C](#appendix-c-settings-file-settingsjson)) |

Column names and file names are always in English and do not change with the interface language.

---

## 12. Measurement hook: measuring automatically at every point

Copy `magnet_app/measure_hook_example.py` to `magnet_app/measure_hook.py` and rewrite the `measure()` function in it. The program loads it automatically at start-up, and the log shows "measure_hook.py loaded: measure() is called after the dwell at every measurement point". If loading fails, "❌ measure_hook.py failed to load; no measurement will be taken during sweeps: …" is shown with the reason.

```python
def measure(i, target, actual, app):
    """Called after each measurement point has been reached and the dwell has passed.
    i       index of the measurement point (starting at 0)
    target  planned target (Bx, By, Bz) in T
    actual  actual (Bx, By, Bz) reported by the 430s, in T
    app     the application object: app.temp_interlock.last is the magnet temperature,
            app.data_dir() is the data folder
    """
    # connect your own measurement instruments here and save the data
```

Notes:

- `measure()` runs in the operation thread, and the field is held while it runs; the sweep waits for as long as the measurement takes.
- During the measurement the program looks at the three axes in the background every 0.5 seconds: if an axis is moving, an axis quenches, or the field leaves the measurement point, the three axes are paused immediately and the sweep is aborted once `measure()` returns.
- **Do not touch any interface widget inside `measure()`** (tkinter must not be used across threads). To write to the log, use `app.q.put(("log", "message"))`.
- An exception raised by `measure()` is only written to the log; the sweep continues with the next point.
- `measure_hook.py` is a personal file and is not tracked by git.

---

## 13. Handling abnormal situations

### 13.1 QUENCH

**Symptoms**: a red "⚡ QUENCH: axis X" appears on the toolbar and a bell sounds; the log shows "⚡ QUENCH: axis X has quenched! The other axes have been paused. After removing the cause you can press "Clear QUENCH"." On the axis that quenched, the 430 brings the current down by itself.

**What to do**:

1. Do not rush to clear it. First look at the Bluefors Control Software: are the magnet temperature, the 4K plate temperature and the pressures abnormal, and are the pulse tube and the compressor running normally?
2. Inform the person responsible for the laboratory, and record the field, temperature and operation at the time (both the log file and the continuous log contain them).
3. Once the temperature is back to normal and the cause has been removed, press "**Clear QUENCH**" and answer "Yes" in the confirmation dialog. The program sends `QUench 0`; the 430 enters PAUSED and holds the present current (normally 0).
4. If "Axis X: clearing QUENCH failed: … (RESET QUENCH may be locked on the front panel)" appears: press SHIFT + 3 on the 430 front panel (RESET QUENCH; AMI Model 430 manual rev 14, p.219).
5. The other axes are still at their earlier field. After the temperature interlock has returned to "OK", press "⏹ Zero" to bring all three axes back to 0, and then decide whether to continue the experiment.

### 13.2 A 430 becomes unreachable

**Symptoms**: a ⛔ line appears in the log, for example "⛔ Axis X is unreachable and PAUSE could not be delivered…".

What the program does:

1. It first sends PAUSE once more over a new connection (a timeout is often temporary). If this succeeds, the log shows "⚠ Axis X: the original connection failed; PAUSE was sent over a new connection".
2. If PAUSE still cannot be delivered, that 430 keeps ramping to the target of the current leg. The program predicts the outcome:
   - With the other axes held where they are, the field stays inside the allowed region → the other axes remain paused.
   - With the other axes held where they are, the field would leave the allowed region → if no axis has quenched, the temperature interlock is safe and stop has not been pressed, the other axes **complete this leg** at the synchronized ramp rates (the end point of the leg is inside the region) and are then paused. If one of these conditions is not met, or stops being met on the way, the other axes stay paused and the field may end outside the allowed region; the log says so and tells you to press PAUSE on the front panel of the unreachable 430 at once.

**What you must do**: go to the front panel of the unreachable 430 immediately and look at its state; press PAUSE if necessary. Check the network cable, the switch and the power of the 430. Afterwards "Disconnect all" and connect again; the program verifies the configuration again.

### 13.3 Someone moved the magnet from the front panel or another program

| Log message | Meaning | What to do |
|---|---|---|
| "Axis Y was paused externally (front panel, MagnetDAQ or another program); all three axes are paused and the field is held" | Someone pressed PAUSE during an operation | Find out why. "⏵ Resume" then goes to the target currently stored in the 430s (the end of the interrupted leg), after a confirmation. An interrupted sweep is not continued; start it again |
| "Axis X moved during the dwell (a RAMP was sent from the front panel, MagnetDAQ or another program); all three axes paused, sweep aborted" | Someone sent RAMP during the dwell of a sweep | Find out who is operating; make sure only one program controls the magnet |
| "Axis X is moving during an interlock pause (external RAMP?); PAUSE sent again" | Someone pressed RAMP during an interlock pause | The program has paused again; check the temperature before operating |
| "🛡 Temperature guard: …; axis … was moving, PAUSE sent" | With no operation running, someone ramped while the temperature was not safe | As above |

### 13.4 The temperature cannot be read

- First look at the Bluefors control PC: is the Control Software running, is the API enabled, are the channels of the temperature controller working?
- "Test connection" checks the API on its own.
- While the temperature cannot be read, **every operation that moves the magnet stops and waits**; this is deliberate. Operations continue automatically once readings return.
- If the magnet has to be zeroed while the temperature cannot be read, operate the 430 front panels directly, with someone present who knows the system.

### 13.5 An error in the program itself

"❌ Operation error: … —— all three axes paused (field held)" in the log means that an unexpected error occurred during an operation and the program has paused all three axes. Decide what to do from the error text; if in doubt, press "⏹ Zero" or zero the magnet from the front panels.

"❌ Handling a UI event failed" means there is a bug in the program. Pass `magnet_app.log` to whoever maintains the program, or open an issue on GitHub (first remove equipment information such as addresses and serial numbers from the file).

---

## 14. Message reference

### 14.1 Connecting the magnets

| Message (excerpt) | Cause | What to do |
|---|---|---|
| REFUSED: no valid magnet configuration file. Real hardware will not be connected or operated. | `magnet_config.json` does not exist, is invalid, or is still the example file. The reason and the file path follow the message | Create or correct it as described in [2.3](#23-creating-magnet_configjson), then restart the program |
| this is still the example file ("_example": true); it holds placeholder values and cannot be used with real hardware | The `"_example"` line was not deleted after the example file was copied | Make sure every value has been replaced by your own, then delete that line |
| … reports the name '…', which does not contain the expected '…' | The IP does not belong to the expected axis (wrong cabling, changed IP), or `name` in `magnet_config.json` is wrong | Check the IPs of the three 430s and the system names on their front panels |
| did not reply within 5.0 s | No network connection, the 430 is off, or the local source IP is wrong | Check "Local source IP" and the network adapter settings, the switch, and the power of the 430 |
| sent … after connecting, which is not the Model 430 Hello message | The device reached is not a 430, or the port is wrong | Check the IP and "430 port" |
| Port 23 broadcasts the front-panel display every 250 ms… | Port 23 was configured | Use 7180 or 7185 |
| the 430 units are ('kG', 'min') or ('T', 's') | The units were changed on the front panel | Set the units back to T and T/min on the 430 front panel, then connect again |
| The 430 settings do not match MAGNET_CONFIG: … | The name, serial number, coil constant, current limit, ramp segment, etc. differ from `magnet_config.json` | **Do not casually edit the configuration file just to make the connection work.** First establish which side is right: have the 430 settings been changed, or is the configuration file wrong? Consult the person responsible if necessary |
| ⚠ … the 430 preset ramp rate … is below the MAGNET_CONFIG value … | The ramp rate was lowered (see [10.3](#103-ramp-rate)) | You can continue; it is just slower |
| ⚠ X: the error queue already held errors at connection (now cleared): … | The error queue of the 430 held errors left from earlier | Read them; they are usually left by another program or by front-panel operation |

### 14.2 During operation

| Message (excerpt) | Cause | What to do |
|---|---|---|
| the 430 rejected "CONF:FIELD:TARG …": -105,"Out of range" | The target exceeds the 430's own limit | Check the target; the current limit of the 430 may have been lowered |
| the 430 rejected "RAMP": -302,"Quench condition" | That axis is in QUENCH | See [13.1](#131-quench) |
| -305,"Supply is off" | The power supply is off | Check the power supply belonging to that 430 |
| -312,"Voltage limit timeout" | The voltage stayed at its limit for too long | The ramp rate may be too high or the coil abnormal; stop and consult the person responsible |
| -301,"Heating(Cooling) switch" | The persistent switch is being heated or cooled | Wait until it has finished, and find out who is operating the persistent switch |
| Target not reached after N s, …; PAUSE sent to all axes | Watchdog: the ramp took far longer than estimated | Look at the axis states and the front panels; the ramp may have been paused externally, or a 430 may be in an abnormal state |
| The 430 reports arrival, but the measured field does not match the target | The state of the 430 and the measurement disagree | Read the 430 errors and check the front panel |
| replies may be out of step, the connection has been closed, please reconnect | Unexpected data appeared in the communication | "Disconnect all", then connect again |
| ⚠ … "PAUSE" was rejected, but the state already matches the request, so it is treated as done | The firmware of this 430 does not accept a "redundant" PAUSE (or ZERO, RAMP) while AT ZERO / HOLDING | Nothing to do. The program switches to a safe command sequence automatically; each command type is reported only once per unit |
| The field left the measurement point during the dwell | Someone changed the field from the front panel or another program during the dwell | Make sure only this program controls the magnet, then sweep again |
| Axis … entered external rampdown (EXT RAMPDOWN) | The external rampdown input of the 430 was triggered | Check the equipment that triggered it (for example the quench protection), and operate again after the cause has been removed |
| (…) is outside the allowed region | The target is outside the allowed region | See [chapter 10](#10-field-limits-and-the-allowed-region) |
| Real magnets cannot be combined with a simulated temperature source | Real magnets were paired with a simulated temperature | "Disconnect all", choose "Real (430 + Bluefors)" and connect again |

The 430 error codes and texts in the table above are what the instrument itself reports (the wording may differ slightly between firmware versions); for the complete list of error codes see the AMI Model 430 manual (p.225–226 in rev 14). The "Read 430 errors" button reads out the contents of the error queues of the three 430s.

### 14.3 Temperature and settings

| Message (excerpt) | Cause | What to do |
|---|---|---|
| Bluefors denied access (the API key is invalid or has no read permission for values) | Wrong key or insufficient permission | Check the key; grant it permission to read values in the Control Software |
| Bluefors API connection failed | No network connection, the Control Software is not running, the API is not enabled, or the port is wrong | See [3.1](#31-enabling-the-api-and-creating-a-key-on-the-bluefors-control-pc) |
| Bluefors API server certificate fingerprint mismatch | The certificate was replaced, or someone is impersonating the server | See [3.3](#33-pinning-the-bluefors-certificate-fingerprint) |
| The pause threshold … must not exceed 4.2 K | The threshold is set too high | Change it to ≤ 4.2 K |
| The resume threshold … must be below the pause threshold | The two thresholds are reversed or equal | The resume threshold must be lower than the pause threshold |
| The read interval … must be shorter than the read-gap limit | The read interval is too long | Shorten it (default 2 s) |
| The magnet node … is the same as the node of "…" | The magnet node duplicates that of another stage | Change it back to `mapper.bf.temperatures.tmagnet` |

---

## 15. Advanced use

### 15.1 Using the core modules in a Jupyter notebook

The three core modules can be used directly without the GUI. **Do not control the magnet from a notebook and the GUI at the same time.**

```python
import sys
sys.path.insert(0, r"D:\cryo-lab-monitor\magnet_app")

from ami430_control import AMI430
import vector_sweep_core as core
from bluefors_temp import BlueforsClient, TempMonitor, TempInterlock

# A valid magnet_config.json is required; otherwise MAGNET_CONFIG only holds placeholders for simulation
assert core.hardware_config_ok(), core.MAGNET_CONFIG_ERROR

# Connect the three 430s (the system name is checked); replace source_ip with the address of
# the measurement PC's network adapter that is connected to the magnet switch
mags = {k: AMI430(c["ip"], expect_name=c["name"], source_ip="192.168.2.10")
        for k, c in core.MAGNET_CONFIG.items()}

# Temperature monitoring and interlock (replace the address, key and fingerprint with your own)
client = BlueforsClient("192.168.1.100", 49098, key="YOUR_API_KEY",
                        cert_fingerprint="YOUR_CERT_SHA256_FINGERPRINT")
mon = TempMonitor(client)
mon.start()
mon.wait_first(10)
interlock = TempInterlock(mon, t_pause=4.0, t_resume=3.8)

# Great-circle sweep: B = 0.1 T, θ from 0° to 90°, 10 points
path = core.great_circle_path((0.1, 0.0, 0.0), (0.1, 90.0, 0.0), 10)

def on_step(i, target, actual):
    print(i, actual)              # measure here

try:
    core.run_sweep(mags, path, interlock=interlock, on_step=on_step)
finally:
    core.zero_all(mags, interlock=interlock, log=print)
    mon.stop(join=True)
    for m in mags.values():
        m.close()
```

`run_sweep` verifies the 430 settings, plans a safe path, synchronizes the ramp rates, applies the watchdog, and pauses all three axes if an error occurs.
`zero_all` stops and waits while the temperature interlock is not safe; to interrupt it, press the stop button of the notebook: the three axes are paused and the field is held.

**Scope of the protection**:

- The four vector functions `verify_config`, `ramp_vector`, `zero_all` and `run_sweep` (and the real-hardware connection of the GUI) refuse non-simulated magnets when there is no valid `magnet_config.json`, and raise `MagnetConfigError`.
- The low-level driver `ami430_control.AMI430` is **not subject to this gate**: it does not read the configuration file. When its `set_target()`, `ramp()` or `ramp_to()` are called directly, only the 430's own single-axis limit (coil constant × current limit) applies; **there is no allowed-region check for the combined field of the three axes, and no temperature interlock** (unless you pass one in yourself). To operate a vector magnet, use the functions of `vector_sweep_core`.
- The language of the messages is determined by the environment variable `MAGNET_APP_LANG`, `settings.json`, or the system language ([2.5](#25-interface-language)).
- `.gitignore` excludes `*.ipynb` by default, because notebook output may contain the API key or equipment data.

`bluefors_temp.py` can be used on its own (it only reads Bluefors temperatures and needs neither a 430 nor `magnet_config.json`).

### 15.2 Changing the hard limits

The hard limits come from two sources and are changed in different ways. Both require a restart of the program to take effect; the "Field limits" panel on screen can only lower them.

**Per-axis values: `magnet_app/magnet_config.json`** (address, name, serial number, coil constant, current limit, single-axis field limit, ramp rate limit; for the format and rules see [2.3](#23-creating-magnet_configjson))

- Change them only after comparing with the magnet specification sheet, and with the agreement of the person responsible for the equipment.
- At every connection and before every sweep the program compares these values with the actual settings of the 430s and refuses to operate if they do not match.
- To **raise** the ramp rate you must change both the ramp rate on the 430 front panel and `ramp_rate_t_per_min` (and must not exceed the rated ramp rate on the specification sheet); if you only want to **lower** it, use "Field limits" on screen.
- The environment variable `MAGNET_CONFIG_FILE` can point to a configuration file at another path (the automated tests use it to point at `tests/magnet_config_for_tests.json`).

**Allowed region for the combined field: `VECTOR_CONFIG` in `magnet_app/vector_sweep_core.py`**

| Key | Present value | Meaning |
|---|---|---|
| `sphere_t` | 1.0 | Combined-field limit in any direction (T) |
| `envelope` | `"sphere_plus_z"` | Shape of the allowed region: the 1 T sphere ∪ the pure Z axis |
| `transverse_tol_t` | 0.005 | A transverse component below this value (T) counts as "on the Z axis" |

- These values correspond to the specification of a 3-1-1 T vector magnet: with all three axes energized together the rated limit of the combined field is 1 T; operated independently, Z may go to 3 T and X/Y to 1 T each.
- For this kind of magnet `envelope` must remain `"sphere_plus_z"`. The other option in the code, `"cylinder"` (transverse ≤ 1 T and |Bz| ≤ the Z limit, both at once), lets the combined field exceed 1 T and may only be used if the magnet specification sheet explicitly allows it.
- **For any other kind of magnet this part must be changed according to your own specification sheet**; `magnet_config.json` cannot change it. The magnet temperature limit of 4.2 K (`T_PAUSE_MAX_K` in `bluefors_temp.py`) and the plausible lower limit of 1.5 K (`T_MAGNET_MIN_K`) are also written in the code.
- After a change, run all tests (15.3) and confirm in simulation mode that the allowed region is what you expect.

### 15.3 Running the tests

The program comes with automated tests that need no hardware (a fake 430 and a fake Bluefors API), at present 346 in total. Run them (in the `magnet_app` folder) before using a modified program:

```
pip install -r requirements-dev.txt
python -m pytest tests -q
```

The tests use `tests/magnet_config_for_tests.json` (invented values); they do not read your `magnet_config.json` and contact no instrument.

Complete functional test of the GUI: the program, in "Real" mode, connects to three fake 430s (following the protocol of the AMI Model 430 manual) and one fake Bluefors over HTTPS, and actually runs through
connecting, the fingerprint, the connection test, go-to, both kinds of sweep, the measurement hook, GIF, the temperature interlock, an API outage, pause/resume, stop, emergency PAUSE,
interrupted zeroing, external PAUSE/RAMP, rejected commands, QUENCH, field limits, thresholds, continuous logging, saving the settings, disconnecting and reconnecting, and closing while running
(about 2–3 minutes; a program window opens, do not operate it; openssl is required):

```
python tests/gui_e2e.py                    # normal firmware, Chinese interface
python tests/gui_e2e.py --lang=en          # English interface
python tests/gui_e2e.py --reject-at-rest   # simulates firmware that rejects a redundant PAUSE/ZERO/RAMP while AT ZERO / HOLDING
```

`--lang=zh|en` and `--reject-at-rest` can be combined; "E2E OK" at the end means that everything passed. This test only connects to fake instruments on the local machine (the test blocks every connection that is not to 127.x) and cannot reach laboratory hardware. It is not collected automatically by pytest.

---

## 16. Appendices

### Appendix A: Log icons

| Icon | Meaning |
|---|---|
| ✅ | Success (connected, verified, arrived, zeroing complete) |
| ⚠ | Warning; the operation can continue, but read the text |
| ❌ | Failure or operation error; the three axes have been paused |
| ⛔ | Emergency (emergency PAUSE, an axis unreachable, or a failed PAUSE); someone must act immediately |
| ⚡ | QUENCH |
| 🛡 | The temperature guard took action |
| 🚀 / 📍 / 🎬 | Sweep started / measurement point reached / GIF saved |
| ⏹ | Stop requested |

### Appendix B: 430 state codes

Return values of `STATE?` (AMI Model 430 manual rev 14, p.218):

| Code | State | Code | State |
|---|---|---|---|
| 1 | RAMPING (moving toward the target) | 7 | QUENCH |
| 2 | HOLDING (target reached) | 8 | AT ZERO (zeroed) |
| 3 | PAUSED (paused, field held) | 9 | HEATING SWITCH (persistent switch being heated) |
| 4 | MANUAL UP | 10 | COOLING SWITCH (persistent switch being cooled) |
| 5 | MANUAL DOWN | 11 | EXT RAMPDOWN (external rampdown) |
| 6 | ZEROING (ramping to zero) | | |

### Appendix C: Settings file settings.json

Located at `magnet_app/settings.json` (not under version control). It is written by "💾 Save settings" and when the program is closed; it is also written immediately when "語言 / Language" is changed. Most fields can be changed on screen; only the following field has to be edited directly in the file (close the program before editing):

| Field | Description | Default |
|---|---|---|
| `max_read_gap_s` | Number of seconds without a successful temperature reading after which readings count as "interrupted" | 30 |

`language` (`auto` / `zh` / `en`) can be changed on screen or edited directly.

If the contents of the file are not valid (for example a threshold above 4.2 K, or a value that cannot be interpreted), the program replaces the temperature-related settings with their defaults at start-up. `bf_key` is written only when "Remember API key" is ticked, and then in plain text.

The magnet configuration is not in this file; it is in `magnet_app/magnet_config.json` ([2.3](#23-creating-magnet_configjson)).

### Appendix D: Reference documents

Vendor documents are copyrighted and are **not distributed with this project**. Obtain them from the manufacturers:

| Document | Obtain from | Used for |
|---|---|---|
| AMI Model 430 Power Supply Programmer manual (page numbers in the code comments and in this manual refer to rev 14) | American Magnetics, Inc. | Remote commands, state codes, error codes, QUENCH handling |
| The specification sheet and test report of your magnet | The magnet manufacturer or system supplier (delivered with the equipment) | Rated field, coil constant, rated current and ramp rate, operating limits for the combined field, magnet temperature limit |
| Bluefors Remote Access Control API Gen.1 Technical Reference v4.0 | Bluefors | The API for reading temperatures, ports, keys, data status codes |
| Calibration data of the magnet thermometer | The system supplier (delivered with the equipment) | Confirming that the "Magnet node" corresponds to the thermometer mounted on the magnet |

Page numbers may differ in other revisions of the 430 manual; look up items by command name.
