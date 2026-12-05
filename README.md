# Valeton GP-50 – English UI for Chinese-market units

Early Chinese-market GP-50 pedals show their menus only in Chinese, and the firmware has no language
option. This tool takes the **official** firmware you download from Valeton, swaps the Chinese menu
text for English, and installs it.

* Works on **V1.1.0** (latest at time of writing, keeps BT MIDI and the DC power option) and **V1.0.5**.
* 94 of the 127 V1.1.0 strings use **Valeton's own English wording**, read at run time from the English
  table inside *your* firmware file; the rest use short forms written to fit the available space.
* The repository contains **no Valeton firmware and no Valeton text**: Chinese strings are matched by
  fingerprint (SHA-1) only - see `translations.json`.
* Only the menu text table and checksums change. Effects, presets, protocol and version are untouched,
  so Valeton Suite editing works as normal.

> **Unofficial. Use at your own risk.** Modifying firmware may void your warranty. Not affiliated with
> or endorsed by Valeton. No Valeton firmware is included – you supply your own official download.

---

## What you need

* A Mac (or Windows/Linux PC) with **Python 3**.
  * macOS: open Terminal and run `python3 --version`. If it isn't installed, macOS offers to install the
    Command Line Tools, or get it from python.org.
* The official firmware from <https://www.valeton.net/pages/download> (unzip it; you need the `.bin`).
* For flashing with this tool: `pip3 install python-rtmidi`
* A USB-C **data** cable (some only charge).

## Step 1 – Create the English firmware

```
cd ~/Downloads/valeton-gp50-english
python3 gp50tool.py patch ~/Downloads/"Valeton GP-50 V1.1.0.bin"
```

(Drag the `.bin` into the Terminal window to paste its path.) The tool verifies every checksum of the
official file first, then writes `Valeton GP-50 V1.1.0-English.bin` plus a `-translations.txt` list of
every string it changed.

## Step 2 – Install it

### Option A – with Valeton Suite (simplest)

Open Valeton Suite → **Firmware Update** → **Manual Update** → select the `-English.bin` file → Update Now.

### Option B – with this tool (if the Suite refuses the file)

1. Quit Valeton Suite.
2. Put the pedal in **recovery mode**: hold **PARA + Footswitch A** while powering on. The screen shows
   *Firmware Update/Restore*. Then connect USB.
3. Run:
   ```
   python3 gp50tool.py flash ~/Downloads/"Valeton GP-50 V1.1.0.bin"
   ```
   It patches in memory and sends the firmware exactly the way Valeton Suite does (~5 minutes).
   **Don't unplug until it says DONE.** The pedal restarts by itself.

Tip: to test the tool risk-free first, flash the *unmodified* firmware with `--stock`.

## If something goes wrong

The bootloader is separate from the firmware and is never overwritten, so the pedal can always be recovered:

1. Hold **PARA + Footswitch A** while powering on → *Firmware Update/Restore* screen.
2. Install the **official** `.bin` with Valeton Suite (or `python3 gp50tool.py flash --stock <file>`).

If the pedal freezes (screen on, no buttons), disconnect power and, if needed, the internal battery.

## Windows notes

* **Windows 11 (2026 updates) breaks large SysEx transfers** with its new "Windows MIDI Services" stack:
  firmware updates hang at 0% in Valeton Suite too. Switch to the legacy MIDI stack for flashing
  (admin Command Prompt, then reboot):
  ```
  reg add "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Drivers32" /v UseLegacyMidi /t REG_DWORD /d 1 /f
  ```
  Set it back with `/d 0` afterwards; the Suite's editor prefers the new stack.
* `windows/gp50-flash.ps1` is a no-install PowerShell flasher. Make a plan file first with
  `python gp50tool.py plan "Valeton GP-50 V1.1.0.bin"`, then
  `powershell -ExecutionPolicy Bypass -File gp50-flash.ps1 -Plan "Valeton GP-50 V1.1.0-English.plan"`.

## Tested

| | Status |
|---|---|
| Patch V1.1.0 / V1.0.5 | ✅ verified (all checksums; output identical to the build running on a real pedal) |
| Flash via PowerShell flasher, Windows 11 | ✅ real GP-50, Chinese-market, V1.1.0 English |
| Flash via `gp50tool.py` | ⚠️ protocol byte-identical to a captured Valeton Suite update (120,844 messages), not yet run on real Mac hardware – reports welcome |
| Install patched .bin via Valeton Suite | ⚠️ should pass the Suite's checks; not yet confirmed |

## Credits & license

* Some English short forms come from the community project
  [kosmo-sys/valeton-english-patch](https://github.com/kosmo-sys/valeton-english-patch) (GPL-3.0).
* This project: GPL-3.0. See `PROTOCOL.md` for the firmware format and USB protocol.
