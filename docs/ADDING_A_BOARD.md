# Adding a board to ESPD

Integrator guide. End-user setup and full feature list:
**[README.md](../README.md)**.

ESPD core firmware is board-neutral. Out of the box only **Generic I2S** is
shipped (manual GPIO pins, no codec driver). Every other kit is an **esp-bsp**
package plus a one-file YAML definition.

## Quick start

1. Confirm your kit has (or add) an [esp-bsp](https://github.com/espressif/esp-bsp)
   package — upstream, a fork, or a local tree with the usual `bsp/esp-bsp.h`
   API (`bsp_audio_init`, `bsp_iot_button_create`, …).

2. Add a board YAML (see schema below) — either:
   - in [espd-kits](https://github.com/ben-wes/espd-kits) / your own tree and
     `export ESPD_BOARDS_DIR=…/boards`, or
   - as a local **`boards/mykit.yaml`** here (`boards/` is gitignored; do not
     commit product kits into espd).

3. Configure and build — CMake generates **`components/espd_board_mykit/`**
   automatically on every `idf.py` configure:

```bash
export ESPD_BOARDS_DIR=~/dev/espd/espd-kits/boards   # or use local boards/
idf.py set-target esp32s3
echo CONFIG_ESPD_BOARD_MYKIT=y > sdkconfig.defaults.local
idf.py menuconfig build flash monitor
```

**Worked example:** [espd-kits](https://github.com/ben-wes/espd-kits)
`boards/waveshare_s3.yaml`. espd itself ships only the generic board.

## Naming convention

| YAML `id:` | Kconfig symbol | Generated folder |
|------------|----------------|------------------|
| `mykit` | `ESPD_BOARD_MYKIT` | `components/espd_board_mykit/` |
| *(built-in)* | `ESPD_BOARD_GENERIC` | *(none — pure Kconfig, the default choice)* |

`id` must be lowercase `[a-z][a-z0-9_]*`. Root **CMakeLists.txt** runs
**scripts/gen_board_plugins.py** before Kconfig and component discovery.

Generated plugin files (**do not edit by hand**; created on `idf.py` configure,
not committed — see `.gitignore`):

| File | Role |
|------|------|
| **Kconfig.board** | menuconfig entry + `imply` feature flags |
| **idf_component.yml** | `espd_integration` + esp-bsp git/registry dep |
| **CMakeLists.txt** | compiles shared esp-bsp glue from `espd_integration` |
| **sdkconfig.defaults** | ESPD + IDF profile for this kit |
| **espd_board_io_config.h** | *(optional)* button → `espd/din/N` map |

Shared glue (one copy for all esp-bsp boards):

| File | Role |
|------|------|
| **espd_integration/espd_bsp_esp_bsp_audio.c** | `espd_bsp_audio_hw_init()` |
| **espd_integration/espd_bsp_esp_bsp_io.c** | LEDs, buttons, SD expander detect |
| **espd_integration/espd_bsp_codec_dev.c** | `esp_codec_dev` I/O |

Unselected board plugins are **EXCLUDE_COMPONENTS** until chosen in menuconfig
(Component Manager does not fetch their git deps on a Generic build).

## Architecture

```
  boards/mykit.yaml
        │  (gen_board_plugins.py on cmake configure)
        ▼
  components/espd_board_mykit/     thin plugin: espd profile + espd_integration
        │  idf_component.yml → pulls BSP package only
        ▼
  BSP package (esp-bsp)            hardware: deps, drivers, bsp_* API
        ▲
  espd_integration                 thin glue → bsp_* / weak stubs
        ▲
  main/espd_board.c, espd_io.c     board-agnostic Pd firmware
```

**main/** never names a board. **menuconfig → Target board** selects the kit;
**main** always **REQUIRES espd_boards**, which links the enabled plugin.

### Delegate to the BSP package

The **board support package** (esp-bsp layout: `bsp/esp-bsp.h`, `bsp_audio_init`,
`bsp_sdcard_mount`, `idf_component.yml`, Kconfig) should own:

- Component Manager dependencies (`esp_codec_dev`, `espressif/usb`, LCD drivers, …)
- IDF 6 `CMakeLists.txt` `REQUIRES` (`esp_driver_gpio`, `esp_driver_i2s`, …)
- Pinout, codec, SD, display, touch

The **espd board YAML** should only point at that package and add **espd-specific**
policy:

| Belongs in BSP package | Belongs in `boards/*.yaml` |
|----------------------|----------------------------|
| `idf_component.yml` deps & versions | `features.imply` (ESPD_USE_*) |
| `CMakeLists.txt` peripheral requires | `profile` (PSRAM, BSP Kconfig, Pd tuning) |
| `bsp_*` init / mount APIs | `io.buttons` → `espd/din/N` map (optional) |
| IDF / API updates for new IDF releases | Help text, `target:` |

**Example:** a board's `bsp:` git points at an esp-bsp fork such as
[`ben-wes/esp-bsp`](https://github.com/ben-wes/esp-bsp/tree/espd-bsp). Hardware deps
and IDF 6 fixes live in that fork, not in espd. See
[espd-kits](https://github.com/ben-wes/espd-kits) for a complete board.

## YAML schema

```yaml
id: mykit                          # required → ESPD_BOARD_MYKIT
name: My Audio Kit                 # menuconfig label
target: esp32s3                    # IDF_TARGET_* dependency
help: |                            # optional Kconfig help
  ES8311 codec, SD card, WS2812 ring.

bsp:                               # required — esp-bsp Component Manager dep
  component: my_board_audio        # managed component name
  git: https://github.com/you/esp-bsp.git
  path: bsp/my_board_audio
  version: my-branch               # branch, tag, or commit
  # — or registry instead of git: —
  # registry_component: espressif/my_board_audio
  # version: "^1.0.0"
  # no_ws2812_leds: true           # BSP owns bsp_led_set() (e.g. led_indicator)
  # no_io_expander: true           # BSP has no bsp_io_expander_init() (ADC
  #                                # buttons, plain-GPIO / no SD detect)

features:                          # ESPD features → Kconfig `imply` on the board
  imply:                           # choice; enabled when the board is selected
    - ESPD_USE_ADC
    - ESPD_USE_SDCARD

io:                                # optional — omit if BSP button order is fine
  buttons: [VOLUP, PLAY, VOLDOWN]  # → BSP_BUTTON_* for espd/din/0..N

profile:                           # optional extra IDF tuning Kconfig can't
  Pd runtime tuning:               # express (PSRAM, BSP Kconfig, CPU/Wi-Fi tuning)
    ESP_DEFAULT_CPU_FREQ_MHZ_240: y
```

There is **no flash-size key**: the base partition table has no storage partition
and espd registers a full-flash `storage` (FAT) partition at runtime, so one
firmware fills whatever flash the chip has (the bootloader header size is
auto-detected at flash time via `ESPTOOLPY_HEADER_FLASHSIZE_UPDATE`).

Feature flags belong in `features.imply` (board-following Kconfig), **not** in
`profile:` — a value pinned in `sdkconfig.defaults` is sticky and leaks across
board switches. `profile:` is for IDF tuning only. Keys may omit the `CONFIG_`
prefix; values are `y`/`n`, numbers, or quoted strings (e.g. `'"/sdcard"'`,
`"0x1"`).

### Chip defaults (do not repeat in YAML)

**`sdkconfig.defaults.<target>`** already sets ESPD-wide tuning for that SoC.
On **ESP32-S3**, for example:

- Dual-core layout (audio on CPU1, USB/WiFi/pthread on CPU0)
- `WL_SECTOR_SIZE_4096` and `TINYUSB_MSC_BUFSIZE=8192` (paired for internal flash MSC)
- `FATFS_IMMEDIATE_FSYNC=n` (project-wide)

Classic **ESP32** keeps smaller flash partitions and IDF’s default 512-byte WL
(see `sdkconfig.defaults.esp32`).

### USB OTG kits

OTG **ESPD policy** (enable OTG, dev sync, CDC vs serial backend, MSC off, MIDI)
comes from **Kconfig** — board `features.imply` turns on `ESPD_USE_USB_OTG`,
`ESPD_USE_USB_MIDI`, etc. Do **not** repeat those in `profile:`.

`gen_board_plugins.py` only fills **IDF console/PHY glue** Kconfig cannot express
(`ESP_CONSOLE_NONE`, USJ off, `ESP_PHY_ENABLE_USB` on Wi‑Fi + OTG S3,
`TINYUSB_MIDI_COUNT=1` when `ESPD_USE_USB_MIDI` is in `features.imply`).

Minimal **USB Serial JTAG** dev-sync board (no OTG — `waveshare_s3`):

```yaml
features:
  imply:
    - ESPD_USE_SDCARD
    - ESPD_USE_WIFI
    - ESPD_DEV_SYNC
```

Kconfig picks `ESPD_DEV_SERIAL_SYNC` when OTG is off (`default ESPD_DEV_SERIAL_SYNC`).

Minimal OTG + CDC dev-sync board (`waveshare_s3_midi`; OTG also `imply`s dev sync):

```yaml
features:
  imply:
    - ESPD_USE_USB_OTG
    - ESPD_USE_SDCARD
```

OTG + USB MIDI — host vs device is board-specific. `ESPD_USE_USB_MIDI_HOST`
defaults to **n** (device); only set `ESPD_USE_USB_MIDI_HOST: y` in `profile:`
when the board is meant as a USB-MIDI host (e.g. P4 Nano MIDI):

```yaml
features:
  imply:
    - ESPD_USE_USB_OTG
    - ESPD_USE_USB_MIDI

profile:
  USB MIDI:
    ESPD_USE_USB_MIDI_HOST: y   # P4 Nano MIDI only; omit on S3 MIDI
```

### SoftAP wireless dev sync

`ESPD_WIFI_AP_SYNC` in `features.imply` pulls in mbedtls/HTTPS Kconfig via
`select` and auto sdkconfig glue (legacy TCP/UDP transport off, TLS heap tuning,
larger internal RAM reserve on ESP32-S3). No `profile:` block needed — see
`waveshare_s3_ap.yaml`.

```yaml
features:
  imply:
    - ESPD_USE_WIFI
    - ESPD_DEV_SYNC
    - ESPD_WIFI_AP_SYNC
```

UART dev sync on a separate port — declare `uart_console` under `bsp:` (or in
`boards/profiles/<component>.yaml`). With OTG enabled, `gen_board_plugins.py`
keeps dev sync on that UART (`ESPD_DEV_SERIAL_SYNC`, `ESPD_USB_CONSOLE_CDC=n`)
instead of moving console to OTG CDC.

### ESP32-P4 chip + hosted Wi-Fi

**`sdkconfig.defaults.esp32p4`** carries dual-core layout, LWIP baseline, and
TinyUSB MIDI class count (like `sdkconfig.defaults.esp32s3`).

**`boards/profiles/<bsp.component>.yaml`** holds shared BSP tuning for a family
of kits (e.g. `esp32_p4_nano.yaml`: CH343 `uart_console`, PSRAM, ES8311, LCD
off, esp_hosted board/LDO). **`ESPD_USE_WIFI`** on `target: esp32p4` adds
coprocessor C6 SDIO glue. Board YAML only needs variant overrides (e.g.
`ESPD_USE_USB_OTG: n`, `ESPD_USE_USB_MIDI_HOST: y`).

Do **not** set `WL_SECTOR_SIZE_*` or `TINYUSB_MSC_BUFSIZE` in the board file —
they live in **`sdkconfig.defaults.esp32s3`**. After changing WL sector size,
reformat `/storage` once ([DEV_SYNC.md — Reformat internal flash](DEV_SYNC.md#reformat-internal-flash-storage)).

SD-only kits without OTG: skip `ESPD_USE_USB_OTG`; enable `ESPD_USE_SDCARD` only.

SD-card expander detect (`BSP_SD_DET`) is handled automatically by the shared
I/O glue when the esp-bsp header defines it, unless the board sets
`bsp.no_io_expander: true` (then audio init and SD mount skip
`bsp_io_expander_init()`; needed for BSPs without an expander API such as
ESP32-S31-Korvo-1, where `BSP_SD_DET` is `GPIO_NUM_NC`).

## Switching boards

```bash
idf.py menuconfig build flash monitor
```

**ESPD Configuration → Target board** → pick board → **Save** → **build**.

Clean slate / different SoC:

```bash
idf.py set-target esp32s3 fullclean menuconfig build flash monitor
```

Board **features** come from Kconfig (`imply` in the generated
**components/espd_board_*/Kconfig.board**) and fire when the board choice is
selected — so switching boards in menuconfig is clean and nothing leaks. The
generated **components/espd_board_*/sdkconfig.defaults** carries only IDF tuning
Kconfig cannot express (flash, PHY, console handoff). The generic board needs no
profile — it is the Kconfig choice default and derives everything from Kconfig.

### Pre-select a board (without menuconfig)

Do **not** commit a board choice into **`sdkconfig.defaults.esp32s3`** (or other
chip files) in the main tree — that file stays board-neutral.

| Method | Use when |
|--------|----------|
| **menuconfig** | Local dev in `espd` |
| **`sdkconfig.defaults.local`** | Non-interactive / CI: one file with `CONFIG_ESPD_BOARD_MYKIT=y` (gitignored) |
| **`ESPD_SDKCONFIG_DEFAULTS`** | Optional env: path to the same content instead of `.local` |
| **`ESPD_BOARDS_DIR`** | Optional env: external `boards/` tree (else `./boards` if present) |

```bash
echo 'CONFIG_ESPD_BOARD_MYKIT=y' > sdkconfig.defaults.local
idf.py set-target esp32s3 build
```

**espd-kits** CI sets **`ESPD_BOARDS_DIR`** to the kits `boards/` tree and writes
`espd/sdkconfig.defaults.local` before build — the **`espd` submodule** is not committed
with those changes.

Activate IDF v6.1.1 per [README.md](../README.md).

## Pd I/O surface (core — not board-specific)

| Pd receiver | Source | Enable |
|-------------|--------|--------|
| **dac~** / **adc~** | Audio backend | **ESPD_USE_ADC** for input |
| **espd/din/N** | **bsp_button_*** + optional **din_pins=** | BSP automatic; **ESPD_USE_DIN** + **din_pins=** for extra GPIO |
| **espd/led**, **espd/led/N** | **bsp_led_*** | Automatic if BSP has LEDs |
| **espd/ain/N** | GPIO analog in (pots, sensors) | **ESPD_USE_AIN** + **ain_pins=** |
| **espd/aout/N** | LEDC PWM | **ESPD_USE_AOUT** + **aout_pins=** |
| **espd/dout/N** | GPIO out | **ESPD_USE_DOUT** + **dout_pins=** |
| **[espdpulse N]** | RMT pulse train | **ESPD_USE_PULSE** + **pulse_pins=** |
| **espd/touch/N** | Touch sensor | **ESPD_USE_TOUCH** + **touch_pins=** |

## Local storage (main.pd, config.txt)

**[espd_storage_init()](../main/espd_storage.c)** resolves active local storage
and probes paths. SD mounts once via
**[espd_storage_mount_sdcard()](../main/espd_storage.c)** (before **config.txt**
is read), then codec init runs in **[initdacs()](../main/espd.c)**.

See [main/espd_storage.c](../main/espd_storage.c), [main/espd.h](../main/espd.h),
and [components/espd_integration/README.md](../components/espd_integration/README.md)
for the **bsp_io.h** contract.
