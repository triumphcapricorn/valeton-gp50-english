# Valeton GP-50 – firmware format and USB protocol notes

Reverse-engineered from official firmware files, Valeton Suite 2.1.0 (Windows) and USB captures.
Everything here was observed on a GP-50 running V1.0.5 / V1.1.0.

## Hardware (main board GP-50_MB_V01, display board GP-50_DB_V01)

* Main processor: custom-marked "JAT 1823" (LQFP), firmware + settings stored internally.
* 64 Mbit SDRAM (Winbond W9864G6KH), separate Bluetooth chip, 74HC165 for the 8 front-panel inputs.
* Firmware contains code for two cores: ARM Cortex-M (Keil) and an Andes NDS32-style core (GUI/main app).

## Firmware file (HTFW)

| Offset | Size | Meaning |
|---|---|---|
| 0x00 | 4 | `HTFW` |
| 0x04 | 2 | CRC-16/MODBUS of bytes 6..end, **stored big-endian** |
| 0x08 | 4 | file size |
| 0x0C | 16 | device name (`GP-50`) |
| 0x1D | 3 | version (e.g. 01 01 00) |
| 0x24 | 4 | total uncompressed image size |
| 0x38 | 5×16 | section table: `crc16(BE) 00 type addr(4) offset(4) size(4)`; CRC-16/MODBUS of the section's uncompressed bytes, stored big-endian. Types `c g f b e`. |
| 0x88 | – | V1.0.5: raw image. V1.1.0: u32 uncompressed size, then one **LZO1X** stream (minilzo) |

The UI text lives in section `b`: a Chinese string table beginning with `简体中文` immediately followed by
an English table beginning with `English`. Strings are NUL-terminated and padded; code references them by
position, so replacements must fit their slot.

## SysEx framing

`F0 <nibbles> F7`, each byte sent as two 4-bit nibbles (high first). Unpacked:

`crc8  total  seq  len  payload[len]`

* `crc8`: CRC-8, poly 0x07, init 0, over `total seq len payload`.
* Single messages use `total=1 seq=0`. Multi-part replies use `total=N`, `seq=0..N-1`, 19-byte chunks.

Payload opcodes: `12 xx` = read, `11 xx` = write/command, `14 08 ss` = status (00 OK, 01 busy).

## Useful reads (safe)

| Request | Reply |
|---|---|
| `12 30` | `11 30 01 00` (handshake) |
| `12 10` | global settings, entries `item menu len(2) value` (menu 9 = display: timeout, brightness) |
| `12 40` | preset names |
| `12 41` | current preset (TLV groups) |
| `12 20` / `12 24` | user IR / SnapTone slot names |
| `12 4F` | current preset, alternate layout |

## Writes

* `11 11 <item> <menu> <len:2> <value>` – set a global setting (e.g. `11 11 02 09 01 00 02` = brightness III).
* `11 4C <index:4> <name:10>` – rename preset.
* **Warning:** unknown `11 1x` codes can hang the pedal (`11 14`/`11 15` did); power-cycle to recover.

## Firmware update (bootloader, recovery mode)

1. `11 69 "V110" 00` repeated (pedal answers `14 08 01`), wait ~1 s.
2. `11 60` → `14 08 00`.
3. For each section in table order:
   * `11 61 <type> 00 <2 junk bytes> <packets:u32> <length:u32>` → OK (erase can take ~0.6 s).
     *length* = section size + 2; *packets* = ceil(length/19). The 2 bytes after `00` are uninitialised
     memory in Valeton's DLL and are ignored.
   * Stream `11 <type>` + uncompressed section bytes in 19-byte packets, framed with `total=0xFF`,
     `seq` 0..255 wrapping; wait for `14 08 00` after **every** packet.
   * `11 6E <type> 00` → OK.
4. `11 6E 6E 00` → OK; the pedal reboots.

## Notes

* Windows 11's Windows MIDI Services (2026) splits/breaks long SysEx; use `UseLegacyMidi=1` for updates.
* The firmware contains a hidden language setting (`SetSettingLangLabel`, "EN"/"中文") but it is absent
  from the global settings table on Chinese-market units and can't be written over USB.
