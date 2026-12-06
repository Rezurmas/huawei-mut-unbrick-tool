# Huawei MUT Unbrick Tool

Python reimplementation of Huawei's Multicast Upgrade Tool (MUT, `HuaweiMUT.exe`). It sends a firmware image to a router that sits in its bootloader upgrade mode, over UDP multicast `224.0.0.119:13456`. Tkinter GUI and CLI, Windows, Python 3.8+, no third-party packages.

![GUI](docs/gui.png)

## What it does

- Builds the MUT packets (62-byte header + 1024-byte chunk, opcodes INIT / DATA / LAST, per-chunk CRC32) and sends them in repeated passes.
- Generates and validates the `.ini` file (`IMAGE_SIZE`, `FIRMWARE_CRC_SUM`, `INI_CRC_SUM`, partitions).
- Runs pre-flight checks: administrator rights, firmware magic, INI consistency, wired adapter selected and link up, PC address, router not answering ping.
- Manages the PC network side: static IP, backup and restore of adapter settings, disabling Wi-Fi/VPN adapters, firewall rules.
- Logs any reply the router sends back to the multicast socket.

## Supported devices

| Model | Status | Basis |
|---|---|---|
| WS7200-20 / AX3 Pro (HiSilicon Hi5651T) | Procedure documented | One forum report, see below |
| WS7100 / AX3 | Probably the same | Same post covers `WS7[1,2]00-20`; not confirmed separately |
| WS7206 (Qualcomm variant) | Not supported | Different SoC |
| E5186 | Procedure documented | blacktubi.com guide (2017) |
| B315, B525, B535, HG630V2, HG633, HG659, Honor Router 3 | Presets only | No source found for the procedure; unverified |
| Custom | Manual | Enter IDs and partitions from your own INI |

`python -m huawei_mut --list-models` prints every preset with its upgrade-mode procedure and source.

### WS7200 procedure (from the forum report)

The report is a single user's account (OpenWrt forum, topic "Support for Huawei AX3 Pro", post 262, June 2023). It has not been reproduced here.

1. Use a Huawei-signed image, for example `WS7200-20_10.0.5.26_main_debug.bin`, and its `.ini`. The router rejects unsigned or modified images.
2. Router powered off, WAN unplugged, PC connected to a LAN port.
3. Interval 2 ms (5 ms if it errors).
4. Hold the AI Life (H) button, connect power, keep holding for exactly 2 seconds.
5. Start the transfer. Solid red means packets are not arriving. Slow red blinking means flash is being written, do not power off. Solid green means done.
6. Power cycle. Orange-red LED is expected. Set the PC to 192.168.1.5/24, run `telnet 192.168.1.1` and enter `diag restore default`.

Earlier versions of this project claimed secure boot makes software recovery impossible for these models. The report above contradicts that for signed images, so the claim was removed. If signed images fail, hardware recovery (UART or a NAND programmer) remains the fallback; see `docs/research/`.

## Usage

```
python -m huawei_mut                          # GUI
python -m huawei_mut --list-adapters
python -m huawei_mut --list-models
python -m huawei_mut fw.bin --gen-ini         # create fw.ini
python -m huawei_mut fw.bin --check-ini
python -m huawei_mut fw.bin --model "WS7200 / AX3 Pro" --pc-ip 192.168.1.5 --dry-run
python -m huawei_mut fw.bin --model "WS7200 / AX3 Pro" --pc-ip 192.168.1.5 -v
```

`python unbrick_tool.py ...` still works. Options: `--interval`, `--ttl`, `--passes`, `--unicast IP`, `--force-cfe`, `--expert`, `--no-listen`, `--allow-wifi`. Run as Administrator.

## Layout

```
huawei_mut/      application package: constants, models, protocol, network, safety, engine, gui, cli
unbrick_tool.py  thin launcher (python unbrick_tool.py ...)
tests/           unit tests (python -m unittest discover -s tests) and GUI smoke test
scripts/         PowerShell helpers and the older standalone Python scripts
firmware-ini/    example .ini files for WS7200 firmware versions
docs/research/   analysis notes   docs/nand_recovery/   hardware recovery guides
```

## Notes and limits

- Not tested against real hardware in this version. Packets were verified byte for byte against the previous implementation and received over a real multicast socket on the local adapter.
- Default multicast TTL is 1. Earlier versions used 0, which keeps packets on the host. This was changed on reasoning, not on a hardware test; `--ttl` overrides it.
- The INI checksum is computed over raw bytes, so the file must keep LF line endings. The repository sets `*.ini eol=lf`.
- Flashing the wrong image can leave a device unrecoverable by software. Use at your own risk, on your own equipment.

## Research sources

OpenWrt forum (AX3 Pro thread), blog.hqcodeshop.fi (E5186), blacktubi.com, 4PDA and XDA threads, acwifi.net and Chinese forum posts on hardware revisions (WS7200 Hi5651T vs WS7206 IPQ5018, flash chip variants), a copy of Huawei's TC7102 multicast upgrade document, and disassembly of `HuaweiMUT.exe`. Forum copies of vendor documents are unverified.

## Development

The 1.1 refactor, the review of the earlier code and the web research were done with the assistance of Claude Sonnet 5.5 (Anthropic), used as a tool under the maintainer's direction. The maintainer is responsible for the code.

License: MIT.
