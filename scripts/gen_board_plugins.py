#!/usr/bin/env python3
"""
Generate espd_board_* plugin directories from boards/*.yaml.

Run automatically from root CMakeLists.txt before Kconfig / component discovery.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "PyYAML is required (install in IDF Python env: pip install pyyaml)"
    ) from exc

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
GENERATED_HEADER = "# Auto-generated from {src} — do not edit.\n"

_USB_OTG_TARGETS = {"esp32s3", "esp32c3", "esp32c6", "esp32h2", "esp32c5", "esp32p4"}
_WIFI_USB_TARGETS = {"esp32s3", "esp32c3", "esp32c6", "esp32h2", "esp32c5"}
_USJ_SUPPORTED_TARGETS = {"esp32s3", "esp32p4", "esp32s31"}

# Flash/partitions are NOT generated per board: the base table (no storage
# partition) + a runtime full-flash "storage" registration handle every flash
# size. So boards don't declare a flash size — espd stays size-agnostic.

@dataclass
class PeripheralSchema:
    required: list[str]

_SUPPORTED_PERIPHERALS = {
    "sensor": PeripheralSchema(required=["bsp_getter", "rate_ms", "outputs"]),
    "actuator": PeripheralSchema(required=["bsp_setter", "inputs"]),
}

def _is_generic_board(data: dict) -> bool:
    return bool(data.get("generic"))


def _gen_cmake_glue(data: dict, src: str) -> str:
    if _is_generic_board(data):
        return f"""# Auto-generated from {src} — do not edit.

idf_component_register()
"""
    # CMake REQUIRES uses the bare component name (no namespace slashes)
    bsp_component = data["bsp"]["component"]
    peripherals = data.get("peripherals") or []
    no_ws2812 = data.get("bsp", {}).get("no_ws2812_leds", False)
    extra_srcs = ""
    if peripherals:
        extra_srcs = '\n            "espd_board_peripherals.c"'
    no_led_block = ""
    return f"""# Auto-generated from {src} — do not edit.

if(CONFIG_ESPD_BOARD_ESP_BSP_GLUE)
    idf_component_register(
        SRCS
            "espd_bsp_audio_glue.c"
            "espd_bsp_io_glue.c"{extra_srcs}
        INCLUDE_DIRS "." "${{CMAKE_CURRENT_LIST_DIR}}"
        REQUIRES espd_integration {bsp_component}
    ){no_led_block}
else()
    idf_component_register()
endif()
"""

AUDIO_GLUE_C = """\
/*
 * Auto-generated from {src} — do not edit.
 *
 * Board-owned glue TU to keep component source ownership clean while
 * reusing shared espd_integration implementation.
 */
#include "../espd_integration/espd_bsp_esp_bsp_audio.c"
"""

IO_GLUE_C = """\
/*
 * Auto-generated from {src} — do not edit.
 *
 * Board-owned glue TU to keep component source ownership clean while
 * reusing shared espd_integration implementation.
 */
#include "../espd_integration/espd_bsp_esp_bsp_io.c"
#include "../espd_integration/espd_bsp_sdcard.c"
"""

# Variant (selected by bsp.no_ws2812_leds) for boards that own bsp_led_set()
# themselves: suppress the WS2812-style bsp_led_* declarations in bsp_io.h so
# they don't conflict with the BSP's own declaration.
IO_GLUE_C_NO_LED = """\
/*
 * Auto-generated from {src} — do not edit.
 *
 * Like espd_bsp_esp_bsp_io.c but suppresses the WS2812 bsp_led_* declarations
 * in bsp/bsp_io.h to avoid conflicts with BSPs that define their own
 * bsp_led_set() (e.g. boards using led_indicator instead of a LED strip).
 */
/* Suppress WS2812 bsp_led_* declarations — the BSP defines its own. */
#define ESPD_BSP_IO_NO_LED_DECL
#include "../espd_integration/espd_bsp_esp_bsp_io.c"
#include "../espd_integration/espd_bsp_sdcard.c"
"""


# bsp.no_io_expander: BSP has no bsp_io_expander_init() (ADC buttons, plain-GPIO
# SD detect). Prepended to both glue TUs so audio init and SD mount skip it.
NO_IO_EXPANDER_DEFINE = """\
/* bsp.no_io_expander: this BSP has no bsp_io_expander_init(). */
#define ESPD_BSP_NO_IO_EXPANDER
"""


def _glue_with_bsp_flags(data: dict, text: str) -> str:
    if not data.get("bsp", {}).get("no_io_expander"):
        return text
    # Insert after the leading comment block, before the first #define/#include.
    head, sep, tail = text.partition(" */\n")
    return head + sep + NO_IO_EXPANDER_DEFINE + tail


def _config_key(key: str) -> str:
    key = str(key).strip()
    if key.startswith("CONFIG_"):
        return key[len("CONFIG_") :]
    return key


def _kconfig_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s in ("y", "Y", "yes", "true"):
            return True
        if s in ("n", "N", "no", "false"):
            return False
        return s
    return value


def _config_line(key: str, value) -> str:
    k = _config_key(key)
    value = _kconfig_value(value)
    if value is None or value == "":
        return f"CONFIG_{k}=\n"
    if isinstance(value, bool):
        return f"CONFIG_{k}={'y' if value else 'n'}\n"
    if isinstance(value, str) and not (value[0] in '"\'' and value[-1] in "'\""):
        return f'CONFIG_{k}="{value}"\n'
    return f"CONFIG_{k}={value}\n"


def _feature_implied(data: dict, symbol: str) -> bool:
    profile = data.get("profile") or {}
    for options in profile.values():
        if isinstance(options, dict):
            val = options.get(symbol)
            if val is not None:
                return bool(_kconfig_value(val))
    imply = (data.get("features") or {}).get("imply") or []
    return symbol in imply


def _profile_has_usb_otg(data: dict) -> bool:
    return _feature_implied(data, "ESPD_USE_USB_OTG")


def _profile_has_wifi(data: dict) -> bool:
    return _feature_implied(data, "ESPD_USE_WIFI")


def _profile_has_usb_midi(data: dict) -> bool:
    return _feature_implied(data, "ESPD_USE_USB_MIDI")


def _profile_has_usb_msc(data: dict) -> bool:
    return _feature_implied(data, "ESPD_USE_USB_MSC")


def _profile_has_wifi_ap_sync(data: dict) -> bool:
    return _feature_implied(data, "ESPD_WIFI_AP_SYNC")


def _bsp_component(data: dict) -> str:
    bsp = data.get("bsp") or {}
    return str(bsp.get("component") or "")


def _uart_console_config(data: dict) -> dict | None:
    bsp = data.get("bsp") or {}
    uart = bsp.get("uart_console")
    return uart if isinstance(uart, dict) else None


def _has_uart_console(data: dict) -> bool:
    return _uart_console_config(data) is not None


def _merge_bsp_profile(data: dict, boards_dir: Path) -> None:
    """Merge boards/profiles/<bsp.component>.yaml into data['bsp'] (kits layer)."""
    component = _bsp_component(data)
    if not component:
        return
    profile_path = boards_dir / "profiles" / f"{component}.yaml"
    if not profile_path.is_file():
        return
    profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    if not isinstance(profile, dict):
        raise ValueError(f"{profile_path}: expected mapping at top level")
    bsp = data.setdefault("bsp", {})
    if isinstance(profile.get("uart_console"), dict):
        merged = dict(profile["uart_console"])
        merged.update(bsp.get("uart_console") or {})
        bsp["uart_console"] = merged
    if isinstance(profile.get("sdkconfig"), dict):
        merged_sdk = dict(profile["sdkconfig"])
        merged_sdk.update(bsp.get("sdkconfig") or {})
        bsp["sdkconfig"] = merged_sdk
    if isinstance(profile.get("lcd_types_off"), list):
        board_lcd = list(bsp.get("lcd_types_off") or [])
        for item in profile["lcd_types_off"]:
            if item not in board_lcd:
                board_lcd.append(item)
        bsp["lcd_types_off"] = board_lcd


def _append_sdkconfig_extras(
    extras: list[tuple[str, object]],
    profile_keys: set[str],
    pairs: list[tuple[str, object]],
) -> None:
    for key, value in pairs:
        if _config_key(key) not in profile_keys:
            extras.append((key, value))


def _uart_console_sdkconfig_extras(
    data: dict, profile_keys: set[str]
) -> list[tuple[str, object]]:
    """Dedicated UART console (e.g. USB-UART bridge) — orthogonal to OTG."""
    uart = _uart_console_config(data)
    if uart is None:
        return []
    extras: list[tuple[str, object]] = []
    num = uart.get("num", 0)
    baud = uart.get("baud", 115200)
    pairs: list[tuple[str, object]] = [
        ("ESP_CONSOLE_UART_CUSTOM", True),
        ("ESP_CONSOLE_UART", True),
        ("ESP_CONSOLE_UART_NUM", num),
        ("ESP_CONSOLE_UART_BAUDRATE", baud),
        ("ESP_CONSOLE_SECONDARY_NONE", True),
        ("ESPTOOLPY_MONITOR_BAUD", baud),
    ]
    if "tx_gpio" in uart:
        pairs.append(("ESP_CONSOLE_UART_TX_GPIO", uart["tx_gpio"]))
    if "rx_gpio" in uart:
        pairs.append(("ESP_CONSOLE_UART_RX_GPIO", uart["rx_gpio"]))
    if uart.get("usj_disable", True) and str(data.get("target")) in _USJ_SUPPORTED_TARGETS:
        pairs.insert(0, ("USJ_ENABLE_USB_SERIAL_JTAG", False))
    _append_sdkconfig_extras(extras, profile_keys, pairs)
    return extras


def _bsp_tuning_sdkconfig_extras(
    data: dict, profile_keys: set[str]
) -> list[tuple[str, object]]:
    """IDF/BSP sdkconfig from bsp.sdkconfig + bsp.lcd_types_off (kits profile)."""
    bsp = data.get("bsp") or {}
    extras: list[tuple[str, object]] = []
    sdkconfig = bsp.get("sdkconfig")
    if isinstance(sdkconfig, dict):
        _append_sdkconfig_extras(
            extras, profile_keys, [(k, v) for k, v in sdkconfig.items()]
        )
    lcd_types = bsp.get("lcd_types_off")
    if isinstance(lcd_types, list):
        for lcd_type in lcd_types:
            _append_sdkconfig_extras(extras, profile_keys, [(str(lcd_type), False)])
    return extras


def _uart_otg_dev_sync_extras(
    data: dict, profile_keys: set[str]
) -> list[tuple[str, object]]:
    """UART console + OTG: dev sync on UART, not OTG CDC."""
    if not _has_uart_console(data) or not _usb_otg_board_active(data):
        return []
    extras: list[tuple[str, object]] = []
    _append_sdkconfig_extras(
        extras,
        profile_keys,
        [
            ("ESPD_DEV_SERIAL_SYNC", True),
            ("ESPD_USB_CONSOLE_CDC", False),
        ],
    )
    return extras


def _p4_hosted_wifi_sdkconfig_extras(
    data: dict, profile_keys: set[str]
) -> list[tuple[str, object]]:
    """ESP32-P4 coprocessor Wi-Fi (esp_wifi_remote / esp_hosted over SDIO)."""
    if str(data.get("target")) != "esp32p4" or not _profile_has_wifi(data):
        return []
    extras: list[tuple[str, object]] = []
    _append_sdkconfig_extras(
        extras,
        profile_keys,
        [
            # Base sdkconfig.defaults turns the IDF >= v6.1 in-tree default off.
            ("ESP_WIFI_REMOTE_ENABLED", True),
            ("SLAVE_IDF_TARGET_ESP32C6", True),
            ("ESP_HOSTED_CP_TARGET_ESP32C6", True),
            ("ESP_HOSTED_SDIO_OPTIMIZATION_RX_STREAMING_MODE", True),
        ],
    )
    return extras


def _wifi_ap_sync_sdkconfig_extras(
    data: dict, profile_keys: set[str]
) -> list[tuple[str, object]]:
    """HTTPS SoftAP console tuning — follows ESPD_WIFI_AP_SYNC, not per-board YAML."""
    if not _profile_has_wifi_ap_sync(data):
        return []
    extras: list[tuple[str, object]] = []
    _append_sdkconfig_extras(
        extras,
        profile_keys,
        [
            ("ESPD_ENABLE_LEGACY_WIFI_TRANSPORT", False),
            ("ESP_TLS_USE_DS_PERIPHERAL", False),
            # Kconfig select on ESPD_WIFI_AP_SYNC is not always sticky in sdkconfig;
            # board sdkconfig.defaults must pin TLS server mode (see waveshare_s3_ap).
            ("MBEDTLS_TLS_SERVER_AND_CLIENT", True),
            ("MBEDTLS_SSL_KEEP_PEER_CERTIFICATE", True),
            ("MBEDTLS_DYNAMIC_BUFFER", True),
            ("MBEDTLS_DYNAMIC_FREE_CONFIG_DATA", True),
        ],
    )
    if (
        "SPIRAM_MALLOC_RESERVE_INTERNAL" not in profile_keys
        and str(data.get("target")) == "esp32s3"
    ):
        extras.append(("SPIRAM_MALLOC_RESERVE_INTERNAL", 131072))
    return extras


def _dac_backend_sdkconfig_extras(profile_keys: set[str]) -> list[tuple[str, object]]:
    """Keep internal DAC usable when ESPD DAC backend is selected.

    ESP-IDF may default ADC-side DAC-disable flags to on. If the board profile
    opts into ESPD_AUDIO_BACKEND_DAC, force those flags off unless explicitly
    provided in the profile.
    """
    if "ESPD_AUDIO_BACKEND_DAC" not in profile_keys:
        return []
    extras: list[tuple[str, object]] = []
    if "ADC_DISABLE_DAC_OUTPUT" not in profile_keys:
        extras.append(("ADC_DISABLE_DAC_OUTPUT", False))
    if "ADC_DISABLE_DAC" not in profile_keys:
        extras.append(("ADC_DISABLE_DAC", False))
    return extras


def _midi_sdkconfig_extras(data: dict, profile_keys: set[str]) -> list[tuple[str, object]]:
    """TinyUSB MIDI class count — required for TUD_MIDI_DESCRIPTOR (all OTG targets)."""
    if not _profile_has_usb_midi(data):
        return []
    if "TINYUSB_MIDI_COUNT" in profile_keys:
        return []
    return [("TINYUSB_MIDI_COUNT", 1)]


def _usb_otg_board_active(data: dict) -> bool:
    """OTG implied by features and not explicitly disabled in profile."""
    if not _profile_has_usb_otg(data):
        return False
    if str(data.get("target")) not in _USB_OTG_TARGETS:
        return False
    profile = data.get("profile") or {}
    for options in profile.values():
        if isinstance(options, dict):
            val = options.get("ESPD_USE_USB_OTG")
            if val is not None and not _kconfig_value(val):
                return False
    return True


def _otg_sdkconfig_extras(data: dict, profile_keys: set[str]) -> list[tuple[str, object]]:
    """Hand the shared USB PHY to OTG: console off, USB Serial/JTAG off.

    These are console *choice* members and a driver toggle that Kconfig
    ``select`` cannot set, so boards no longer list them — we derive them from
    ESPD_USE_USB_OTG. A board can still override the primary/secondary console
    by putting any ESP_CONSOLE_* member in its profile (e.g. keep a UART
    primary on a board that exposes one), and the matching default is skipped.
    """
    if not _usb_otg_board_active(data):
        return []
    
    _CONSOLE_PRIMARY_MEMBERS = {
        "ESP_CONSOLE_UART_DEFAULT",
        "ESP_CONSOLE_USB_CDC",
        "ESP_CONSOLE_USB_SERIAL_JTAG",
        "ESP_CONSOLE_UART_CUSTOM",
        "ESP_CONSOLE_NONE",
    }
    _CONSOLE_SECONDARY_MEMBERS = {
        "ESP_CONSOLE_SECONDARY_NONE",
        "ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG",
    }
    
    extras: list[tuple[str, object]] = []
    # Board profile may override individual console/USJ settings; fill the rest.
    if not (profile_keys & _CONSOLE_PRIMARY_MEMBERS):
        # Dedicated UART console (bsp.uart_console) stays primary; OTG is separate PHY/port.
        if not _has_uart_console(data):
            extras.append(("ESP_CONSOLE_NONE", True))
    if not (profile_keys & _CONSOLE_SECONDARY_MEMBERS):
        extras.append(("ESP_CONSOLE_SECONDARY_NONE", True))
    # OTG shares the USB PHY with Serial/JTAG on S3/P4 — keep USJ off unless opted in.
    if "USJ_ENABLE_USB_SERIAL_JTAG" not in profile_keys and (
        "ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG" not in profile_keys
        and "ESP_CONSOLE_USB_SERIAL_JTAG" not in profile_keys
        and str(data.get("target")) in _USJ_SUPPORTED_TARGETS
    ):
        extras.append(("USJ_ENABLE_USB_SERIAL_JTAG", False))
    return extras


def _wifi_usb_coexist_extras(data: dict, profile_keys: set[str]) -> list[tuple[str, object]]:
    """S3/C3: Wi-Fi PHY init disables USB unless ESP_PHY_ENABLE_USB (IDF default n
    when console is not USB Serial/JTAG). Required for OTG CDC after esp_wifi_init()."""
    if not _profile_has_usb_otg(data) or not _profile_has_wifi(data):
        return []
    if str(data.get("target")) not in _WIFI_USB_TARGETS:
        return []
    if "ESP_PHY_ENABLE_USB" in profile_keys:
        return []
    return [("ESP_PHY_ENABLE_USB", True)]


def _load_board(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected mapping at top level")
    return data


def _validate_peripherals(data: dict, path: Path) -> None:
    peripherals = data.get("peripherals") or []
    if not isinstance(peripherals, list):
        raise ValueError(f"{path}: peripherals must be a list of mappings")
    for i, p in enumerate(peripherals):
        if not isinstance(p, dict):
            raise ValueError(f"{path}: peripheral item {i} must be a mapping")
        ptype = p.get("type")
        if not ptype:
            raise ValueError(f"{path}: peripheral at index {i} missing 'type'")
        if ptype not in _SUPPORTED_PERIPHERALS:
            raise ValueError(
                f"{path}: unrecognized peripheral type {ptype!r} at index {i}. "
                f"Supported types: {list(_SUPPORTED_PERIPHERALS.keys())}"
            )
        
        schema = _SUPPORTED_PERIPHERALS[ptype]
        for req in schema.required:
            if req not in p:
                raise ValueError(f"{path}: peripheral {ptype!r} at index {i} missing required key {req!r}")
        
        # Validate list types for known keys
        for list_key in ("outputs", "inputs"):
            if list_key in p and not isinstance(p[list_key], list):
                raise ValueError(f"{path}: peripheral {list_key} at index {i} must be a list")


def _validate_board(data: dict, path: Path) -> None:
    board_id = data.get("id")
    if not board_id or not ID_RE.match(str(board_id)):
        raise ValueError(f"{path}: id must match {ID_RE.pattern!r}")
    if not data.get("name"):
        raise ValueError(f"{path}: missing name")
    if not data.get("target"):
        raise ValueError(f"{path}: missing target")
    if not _is_generic_board(data):
        bsp = data.get("bsp")
        if not isinstance(bsp, dict) or not bsp.get("component"):
            raise ValueError(f"{path}: bsp.component is required (or set generic: true)")
    _validate_peripherals(data, path)


def _kconfig_symbol(board_id: str) -> str:
    return f"ESPD_BOARD_{board_id.upper()}"


def _gen_kconfig(data: dict, src: str) -> str:
    sym = _kconfig_symbol(data["id"])
    target = data["target"]
    name = data["name"]
    help_text = (data.get("help") or name).strip()
    bsp = data.get("bsp", {})

    # Only select ESPD_BOARD_ESP_BSP_GLUE for esp-bsp kits (not generic or local).
    select_bsp_glue = not _is_generic_board(data) and bsp.get("path") != "local"
    
    lines = [
        GENERATED_HEADER.format(src=src),
        f"config {sym}\n",
        f'    bool "{name}"\n',
        f"    depends on IDF_TARGET_{target.upper()}\n",
    ]
    if select_bsp_glue:
        lines.append("    select ESPD_BOARD_ESP_BSP_GLUE\n")
    for feat in data.get("features", {}).get("imply", []) or []:
        lines.append(f"    imply {feat}\n")
    lines.append("    help\n")
    for hl in help_text.splitlines():
        lines.append(f"        {hl}\n")
    return "".join(lines)


def _gen_idf_component_yml(data: dict, src: str) -> str:
    if _is_generic_board(data):
        return (
            GENERATED_HEADER.format(src=src)
            + 'version: "0.1.0"\n'
            + f'description: {data["name"]} board plugin for espd\n'
            + "dependencies:\n"
            + '  idf: ">=6.1,<6.2"\n'
        )
    bsp = data["bsp"]
    comp = bsp["component"]
    # registry_component allows a namespaced key like "espressif/foo" for the
    # idf_component.yml dependency entry, while cmake REQUIRES uses comp (no /)
    registry_comp = bsp.get("registry_component", comp)
    lines = [
        GENERATED_HEADER.format(src=src),
        'version: "0.1.0"\n',
        f'description: {data["name"]} board plugin for espd\n',
        "dependencies:\n",
        '  idf: ">=6.1,<6.2"\n',
        "  espd_integration:\n",
        "    path: ../espd_integration\n",
        f"  {registry_comp}:\n",
    ]
    if "git" in bsp:
        lines.append(f'    git: {bsp["git"]}\n')
        if "path" in bsp:
            lines.append(f'    path: {bsp["path"]}\n')
        if "version" in bsp:
            lines.append(f'    version: {bsp["version"]}\n')
    elif "registry" in bsp or "version" in bsp:
        ver = bsp.get("registry") or bsp.get("version")
        lines.append(f"    version: \"{ver}\"\n")
    elif bsp.get("path") == "local":
        # Local BSP from local_components/
        lines.append(f'    path: ../../local_components/{comp}\n')
    else:
        raise ValueError(f"{src}: bsp needs git, registry version, or path: local")
    return "".join(lines)


def _gen_sdkconfig_defaults(data: dict, src: str) -> str:
    sym = _kconfig_symbol(data["id"])
    lines = [
        GENERATED_HEADER.format(src=src),
        f"# Merged when CONFIG_{sym}=y (see root CMakeLists.txt).\n",
        "\n",
    ]
    profile = data.get("profile") or {}
    if not isinstance(profile, dict):
        raise ValueError(f"{src}: profile must be a mapping")
    profile_keys = {
        _config_key(k)
        for options in profile.values()
        if isinstance(options, dict)
        for k in options
    }
    # NOTE: features.imply is intentionally NOT emitted here. ESPD feature flags
    # are board-following Kconfig "imply" (see _gen_kconfig) that fire when the
    # board choice is selected. A value in sdkconfig.defaults is a sticky
    # "remembered request" that survives board switches and leaks into other
    # boards, so this file carries only IDF tuning Kconfig cannot express.

    # Cache feature checks
    has_usb_otg = _profile_has_usb_otg(data)

    p4_wifi = _p4_hosted_wifi_sdkconfig_extras(data, profile_keys)
    if p4_wifi:
        lines.append("# --- P4 hosted Wi-Fi (auto) ---\n\n")
        for key, value in p4_wifi:
            lines.append(_config_line(key, value))
        lines.append("\n")
    uart_console = _uart_console_sdkconfig_extras(data, profile_keys)
    if uart_console:
        lines.append("# --- UART console (auto) ---\n\n")
        for key, value in uart_console:
            lines.append(_config_line(key, value))
        lines.append("\n")
    bsp_tuning = _bsp_tuning_sdkconfig_extras(data, profile_keys)
    if bsp_tuning:
        component = _bsp_component(data) or "bsp"
        lines.append(f"# --- {component} BSP tuning (auto) ---\n\n")
        for key, value in bsp_tuning:
            lines.append(_config_line(key, value))
        lines.append("\n")
    uart_sync = _uart_otg_dev_sync_extras(data, profile_keys)
    if uart_sync:
        lines.append("# --- UART + OTG dev sync (auto) ---\n\n")
        for key, value in uart_sync:
            lines.append(_config_line(key, value))
        lines.append("\n")

    otg_console = _otg_sdkconfig_extras(data, profile_keys) if has_usb_otg else []
    if otg_console:
        lines.append("# --- USB OTG console handoff (auto) ---\n\n")
        for key, value in otg_console:
            lines.append(_config_line(key, value))
        lines.append("\n")
    coexist = _wifi_usb_coexist_extras(data, profile_keys) if has_usb_otg and _profile_has_wifi(data) else []
    if coexist:
        lines.append("# --- Wi-Fi + OTG (auto) ---\n\n")
        for key, value in coexist:
            lines.append(_config_line(key, value))
        lines.append("\n")
    midi_tusb = _midi_sdkconfig_extras(data, profile_keys)
    if midi_tusb:
        lines.append("# --- USB MIDI (auto) ---\n\n")
        for key, value in midi_tusb:
            lines.append(_config_line(key, value))
        lines.append("\n")
    wifi_ap = _wifi_ap_sync_sdkconfig_extras(data, profile_keys)
    if wifi_ap:
        lines.append("# --- SoftAP sync (auto) ---\n\n")
        for key, value in wifi_ap:
            lines.append(_config_line(key, value))
        lines.append("\n")
    dac_extras = _dac_backend_sdkconfig_extras(profile_keys)
    if dac_extras:
        lines.append("# --- Internal DAC backend (auto) ---\n\n")
        for key, value in dac_extras:
            lines.append(_config_line(key, value))
        lines.append("\n")
    for section, options in profile.items():
        lines.append(f"# --- {section} ---\n\n")
        if not isinstance(options, dict):
            raise ValueError(f"{src}: profile.{section} must be a mapping")
        for key, value in options.items():
            lines.append(_config_line(key, value))
        lines.append("\n")
    return "".join(lines)


def _gen_io_config(data: dict, src: str) -> str | None:
    io = data.get("io") or {}
    buttons = io.get("buttons")
    if not buttons:
        return None
    if not isinstance(buttons, list) or not buttons:
        raise ValueError(f"{src}: io.buttons must be a non-empty list")
    board_id = data["id"]
    entries = ", \\\n    ".join(f"BSP_BUTTON_{b}" for b in buttons)
    return (
        "/*\n"
        f" * Auto-generated from {src} — do not edit.\n"
        " *\n"
        f" * Button map for espd_board_{board_id}.\n"
        " */\n"
        "#pragma once\n\n"
        '#include "bsp/esp-bsp.h"\n\n'
        f"#define ESPD_BSP_BUTTON_COUNT {len(buttons)}\n"
        f"#define ESPD_BSP_BUTTON_MAP {{ \\\n    {entries}, \\\n}}\n"
    )


def _write_if_changed(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    path.write_text(content, encoding="utf-8")


def _gen_sensor_code(p: dict, idx: int) -> tuple[str, str]:
    name = p.get("name", f"device_{idx}")
    getter = p["bsp_getter"]
    rate = p["rate_ms"]
    outputs = p["outputs"]
    
    var_decls = ", ".join(f"val_{i} = 0.0f" for i in range(len(outputs)))
    var_ptrs = ", ".join(f"&val_{i}" for i in range(len(outputs)))
    send_calls = "\n".join(f'        _espd_send_pd_float("{sym}", val_{i});' 
                          for i, sym in enumerate(outputs))
    
    task = f"""        // Poll sensor {name} using BSP getter {getter}
        {{
            float {var_decls};
            {getter}({var_ptrs});
{send_calls}
            vTaskDelay(pdMS_TO_TICKS({rate}));
        }}"""
    return "", task


def _gen_actuator_code(p: dict, idx: int) -> tuple[str, str]:
    name = p.get("name", f"device_{idx}")
    setter = p["bsp_setter"]
    inputs = p["inputs"]
    
    global_code = []
    init_code = []
    
    for i, pd_sym in enumerate(inputs):
        global_code.append(f"""
// Actuator {name} callback for index {i}
static t_class *actuator_class_{name}_{i};
typedef struct _actuator_recv_{name}_{i} {{
    t_pd x_pd;
}} t_actuator_recv_{name}_{i};
static t_actuator_recv_{name}_{i} actuator_instance_{name}_{i};

extern void {setter}(float val);

static void actuator_recv_val_{name}_{i}(t_actuator_recv_{name}_{i} *x, t_float f) {{
    {setter}((float)f);
}}
""")
        init_code.append(f"""
    // Bind Pd receiver for {pd_sym} to {setter}
    actuator_class_{name}_{i} = class_new(gensym("_actuator_{name}_{i}"), 0, 0, sizeof(t_actuator_recv_{name}_{i}), CLASS_PD, 0);
    class_addfloat(actuator_class_{name}_{i}, (t_method)actuator_recv_val_{name}_{i});
    actuator_instance_{name}_{i}.x_pd = actuator_class_{name}_{i};
    pd_bind((t_pd *)&actuator_instance_{name}_{i}, gensym("{pd_sym}"));
""")
    
    return "\n".join(global_code), "\n".join(init_code)


def _gen_peripherals_c(data: dict, src: str) -> str:
    peripherals = data.get("peripherals") or []
    if not peripherals:
        return ""
    
    init_code = []
    task_code = []
    global_code = []
    
    bsp_header = data.get("bsp", {}).get("header", "bsp/esp-bsp.h")
    
    for i, p in enumerate(peripherals):
        ptype = p["type"]
        if ptype == "sensor":
            g, t = _gen_sensor_code(p, i)
            task_code.append(t)
        elif ptype == "actuator":
            g, t = _gen_actuator_code(p, i)
            global_code.append(g)
            init_code.append(t)
    
    globals_str = "\n".join(global_code)
    inits_str = "\n".join(init_code)
    tasks_str = "\n".join(task_code)
    
    return f"""/*
 * Auto-generated from {src} — do not edit.
 *
 * Board custom peripherals & actuators driver task (isolated to Core 0).
 */
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "{bsp_header}"
#include "../pd/src/m_pd.h"

static const char *TAG = "espd_peripherals";

static void _espd_send_pd_float(const char *name, float val)
{{
    t_symbol *sym = gensym(name);
    if (sym && sym->s_thing) {{
        pd_float(sym->s_thing, (t_float)val);
    }}
}}

{globals_str}

static void espd_peripherals_task(void *arg)
{{
    (void)arg;
    ESP_LOGI(TAG, "peripherals polling task started on Core 0");
    for (;;) {{
{tasks_str}
    }}
}}

void espd_board_peripherals_init(void)
{{
{inits_str}

    xTaskCreatePinnedToCore(espd_peripherals_task, "espd_periph", 4096, NULL, 3, NULL, 0);
}}
"""


def _generate_board(repo: Path, yaml_path: Path, boards_dir: Path) -> Path:
    try:
        rel_src = yaml_path.relative_to(repo).as_posix()
    except ValueError:
        rel_src = f"boards/{yaml_path.name}"
    data = _load_board(yaml_path)
    _merge_bsp_profile(data, boards_dir)
    _validate_board(data, yaml_path)

    out_dir = repo / "components" / f"espd_board_{data['id']}"
    _write_if_changed(out_dir / "Kconfig.board", _gen_kconfig(data, rel_src))
    _write_if_changed(out_dir / "idf_component.yml", _gen_idf_component_yml(data, rel_src))
    _write_if_changed(
        out_dir / "CMakeLists.txt",
        _gen_cmake_glue(data, rel_src),
    )
    if not _is_generic_board(data):
        _write_if_changed(
            out_dir / "espd_bsp_audio_glue.c",
            _glue_with_bsp_flags(data, AUDIO_GLUE_C.format(src=rel_src)),
        )
        io_tmpl = (
            IO_GLUE_C_NO_LED
            if data.get("bsp", {}).get("no_ws2812_leds")
            else IO_GLUE_C
        )
        _write_if_changed(
            out_dir / "espd_bsp_io_glue.c",
            _glue_with_bsp_flags(data, io_tmpl.format(src=rel_src)),
        )
    else:
        for glue in ("espd_bsp_audio_glue.c", "espd_bsp_io_glue.c"):
            glue_path = out_dir / glue
            if glue_path.exists():
                glue_path.unlink()
    _write_if_changed(out_dir / "sdkconfig.defaults", _gen_sdkconfig_defaults(data, rel_src))

    io_cfg = _gen_io_config(data, rel_src)
    io_path = out_dir / "espd_board_io_config.h"
    if io_cfg:
        _write_if_changed(io_path, io_cfg)
    elif io_path.exists():
        io_path.unlink()

    periphs_c = _gen_peripherals_c(data, rel_src)
    periphs_path = out_dir / "espd_board_peripherals.c"
    if periphs_c:
        _write_if_changed(periphs_path, periphs_c)
    elif periphs_path.exists():
        periphs_path.unlink()

    return out_dir


def _parse_args(argv: list[str]) -> tuple[Path, Path]:
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", nargs="?", default=".", type=Path)
    parser.add_argument("--boards-dir", type=Path)
    args = parser.parse_args(argv[1:])
    repo = args.repo.resolve()
    boards_dir = args.boards_dir.resolve() if args.boards_dir else repo / "boards"
    return repo, boards_dir


def _write_kconfig_inc(repo: Path) -> None:
    """Emit components/espd_boards/Kconfig.inc so idf.py set-target sees board choices."""
    components = repo / "components"
    kconfigs = sorted(components.glob("espd_board_*/Kconfig.board"))
    lines = ["# Auto-generated from boards/*.yaml — do not edit.\n"]
    for path in kconfigs:
        rel = path.relative_to(components).as_posix()
        lines.append(f'orsource "../{rel}"\n')
    _write_if_changed(components / "espd_boards" / "Kconfig.inc", "".join(lines))


def main(argv: list[str]) -> int:
    repo, boards_dir = _parse_args(argv)
    if not boards_dir.is_dir():
        return 0

    yaml_files = sorted(
        p for p in boards_dir.glob("*.yaml") if p.name != "index.yaml"
    )
    if not yaml_files:
        return 0

    for yaml_path in yaml_files:
        out = _generate_board(repo, yaml_path, boards_dir)
        print(f"gen_board_plugins: {yaml_path} -> {out.relative_to(repo)}")

    _write_kconfig_inc(repo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
