# Waveshare 4.2" V2 (400x300) driver for Radxa Zero.
# Uses spidev + libgpiod via a small BOARD-pin mapping (derived from the RadxaZero GPIO shim).
#
# This driver is intentionally self-contained so PaperTTY can run on Radxa without RPi.GPIO/gpiozero.
#
# Env vars (optional):
# - EPD_SPI_DEV:          /dev/spidev<bus>.<cs> (default: /dev/spidev1.0)
# - EPD_SPI_HZ:           SPI clock in Hz (default: 4000000)
# - EPD_PIN_CS:           BOARD pin for CS  (default: 32)
# - EPD_PIN_DC:           BOARD pin for DC  (default: 7)
# - EPD_PIN_RST:          BOARD pin for RST (default: 11)
# - EPD_PIN_BUSY:         BOARD pin for BUSY (default: 10)
# - EPD_BUSY_ACTIVE_LOW:  1 to invert BUSY logic (default: 0)
# - EPD_BLIND_BUSY:       1 to skip BUSY waits (default: 0)
# - EPD_INIT_FAST:        1 to use init_fast (default: 1)
# - EPD_FAST_MODE:        0 for ~1.5s mode, 1 for ~1s mode (default: 0)

from __future__ import annotations

import logging
import os
import re
import time
from typing import Dict, Optional, Tuple

from PIL import Image

from papertty.drivers.drivers_base import DisplayDriver

try:
    import spidev  # type: ignore
except Exception:  # pragma: no cover
    spidev = None

try:
    import gpiod  # type: ignore
except Exception:  # pragma: no cover
    gpiod = None

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value, 0)


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _parse_spidev(dev_path: str) -> Tuple[int, int]:
    """
    Parse /dev/spidev<bus>.<cs> into (bus, cs).
    Accepts either 'spidev1.0' or '/dev/spidev1.0'.
    """
    m = re.search(r"spidev(\d+)\.(\d+)$", dev_path)
    if not m:
        raise ValueError(f"Invalid EPD_SPI_DEV: {dev_path!r} (expected /dev/spidev<bus>.<cs>)")
    return int(m.group(1)), int(m.group(2))


class _RadxaGPIO:
    """
    Minimal RPi.GPIO-like API for Radxa Zero, using libgpiod and BOARD numbering.

    The mapping is derived from the RadxaZero shim used with Waveshare examples in this workspace.
    """

    BOARD = 10
    IN = 0
    OUT = 1
    LOW = 0
    HIGH = 1

    _mode: Optional[int] = None
    _lines: Dict[int, Tuple["gpiod.Chip", "gpiod.Line"]] = {}

    # Radxa Zero physical pin map (BOARD pin -> (gpiochip, line offset))
    _PINMAP: Dict[int, Tuple[str, int]] = {
        3: ("gpiochip0", 63),
        5: ("gpiochip1", 5),
        7: ("gpiochip1", 3),
        8: ("gpiochip1", 0),
        10: ("gpiochip1", 1),
        11: ("gpiochip1", 2),
        12: ("gpiochip0", 74),
        13: ("gpiochip0", 76),
        16: ("gpiochip0", 75),
        18: ("gpiochip0", 73),
        19: ("gpiochip0", 20),
        21: ("gpiochip0", 21),
        22: ("gpiochip0", 48),
        23: ("gpiochip0", 23),
        24: ("gpiochip0", 22),
        27: ("gpiochip1", 3),
        28: ("gpiochip1", 2),
        32: ("gpiochip1", 4),
        34: ("gpiochip1", 8),
        36: ("gpiochip0", 24),
        37: ("gpiochip1", 9),
        38: ("gpiochip1", 10),
        40: ("gpiochip1", 11),
    }

    @classmethod
    def setmode(cls, mode: int) -> None:
        if mode != cls.BOARD:
            raise ValueError("Only GPIO.BOARD mode is supported by the Radxa backend")
        cls._mode = mode

    @classmethod
    def setup(cls, pin: int, direction: int, initial: Optional[int] = None) -> None:
        if cls._mode != cls.BOARD:
            raise RuntimeError("Call GPIO.setmode(GPIO.BOARD) first")
        if gpiod is None:
            raise RuntimeError("libgpiod Python bindings (gpiod) are required for the Radxa driver")
        if pin not in cls._PINMAP:
            raise ValueError(f"Unsupported BOARD pin {pin} for Radxa Zero GPIO mapping")

        chip_name, line_offset = cls._PINMAP[pin]
        chip = gpiod.Chip(chip_name)
        line = chip.get_line(line_offset)

        if direction == cls.OUT:
            line.request(
                consumer="PaperTTY",
                type=gpiod.LINE_REQ_DIR_OUT,
                default_vals=[int(initial or 0)],
            )
        elif direction == cls.IN:
            line.request(consumer="PaperTTY", type=gpiod.LINE_REQ_DIR_IN)
        else:
            chip.close()
            raise ValueError("Invalid direction")

        cls._lines[pin] = (chip, line)

    @classmethod
    def output(cls, pin: int, value: int) -> None:
        if pin not in cls._lines:
            raise RuntimeError(f"Pin {pin} not set up")
        _, line = cls._lines[pin]
        line.set_value(1 if value else 0)

    @classmethod
    def input(cls, pin: int) -> int:
        if pin not in cls._lines:
            raise RuntimeError(f"Pin {pin} not set up")
        _, line = cls._lines[pin]
        return int(line.get_value())

    @classmethod
    def cleanup(cls, pin: Optional[int] = None) -> None:
        pins = list(cls._lines.keys()) if pin is None else [pin]
        for p in pins:
            if p in cls._lines:
                chip, line = cls._lines.pop(p)
                try:
                    line.release()
                finally:
                    chip.close()


class EPD4in2_V2_Radxa(DisplayDriver):
    """Waveshare 4.2\" V2 (400x300) on Radxa Zero (spidev + libgpiod, BOARD pins)."""

    def __init__(self):
        super().__init__()
        self.name = '4.2" V2 (Radxa Zero)'
        self.width = 400
        self.height = 300
        self.colors = 2
        self.type = "Waveshare e-Paper (Radxa Zero)"
        self.supports_partial = True

        self._spi = None
        self._frame = None

        self._pin_cs = 32
        self._pin_dc = 7
        self._pin_rst = 11
        self._pin_busy = 10

        self._busy_active_low = False
        self._blind_busy = False
        self._use_init_fast = True
        self._fast_mode = 0

    # --- Low-level helpers ---

    def _digital_write(self, pin: int, value: int) -> None:
        _RadxaGPIO.output(pin, _RadxaGPIO.HIGH if value else _RadxaGPIO.LOW)

    def _digital_read(self, pin: int) -> int:
        raw = _RadxaGPIO.input(pin)
        if pin == self._pin_busy:
            busy = (0 if raw else 1) if self._busy_active_low else (1 if raw else 0)
            return busy
        return raw

    @staticmethod
    def _delay_ms(ms: int) -> None:
        time.sleep(float(ms) / 1000.0)

    def _spi_write(self, data) -> None:
        if self._spi is None:
            raise RuntimeError("SPI not initialized")
        if isinstance(data, (bytes, bytearray)):
            payload = list(data)
        elif isinstance(data, list):
            payload = data
        else:
            payload = [int(data) & 0xFF]

        # chunk to keep kernel happy
        for i in range(0, len(payload), 4096):
            self._spi.xfer3(payload[i : i + 4096])

    def _reset(self) -> None:
        self._digital_write(self._pin_rst, 1)
        self._delay_ms(100)
        self._digital_write(self._pin_rst, 0)
        self._delay_ms(2)
        self._digital_write(self._pin_rst, 1)
        self._delay_ms(100)

    def _send_command(self, command: int) -> None:
        self._digital_write(self._pin_dc, 0)
        self._digital_write(self._pin_cs, 0)
        self._spi_write([command])
        self._digital_write(self._pin_cs, 1)

    def _send_data(self, data: int) -> None:
        self._digital_write(self._pin_dc, 1)
        self._digital_write(self._pin_cs, 0)
        self._spi_write([data])
        self._digital_write(self._pin_cs, 1)

    def _send_data2(self, data) -> None:
        self._digital_write(self._pin_dc, 1)
        self._digital_write(self._pin_cs, 0)
        self._spi_write(data)
        self._digital_write(self._pin_cs, 1)

    def _read_busy(self) -> None:
        if self._blind_busy:
            time.sleep(0.05)
            return
        while self._digital_read(self._pin_busy) == 1:  # 0: idle, 1: busy
            self._delay_ms(20)

    def _turn_on_display(self) -> None:
        self._send_command(0x22)  # Display Update Control
        self._send_data(0xF7)
        self._send_command(0x20)  # Activate Display Update Sequence
        self._read_busy()

    def _turn_on_display_fast(self) -> None:
        self._send_command(0x22)  # Display Update Control
        self._send_data(0xC7)
        self._send_command(0x20)  # Activate Display Update Sequence
        self._read_busy()

    def _turn_on_display_partial(self) -> None:
        self._send_command(0x22)  # Display Update Control
        self._send_data(0xFF)
        self._send_command(0x20)  # Activate Display Update Sequence
        self._read_busy()

    # --- Waveshare 4.2" V2 init/display logic (adapted from Waveshare's epd4in2_V2.py) ---

    def _init_common(self) -> None:
        self._reset()
        self._read_busy()

        self._send_command(0x12)  # SWRESET
        self._read_busy()

        self._send_command(0x21)  # Display update control
        self._send_data(0x40)
        self._send_data(0x00)

        self._send_command(0x3C)  # BorderWavefrom
        self._send_data(0x05)

        self._send_command(0x11)  # data entry mode
        self._send_data(0x03)  # X-mode

        self._send_command(0x44)
        self._send_data(0x00)
        self._send_data(0x31)

        self._send_command(0x45)
        self._send_data(0x00)
        self._send_data(0x00)
        self._send_data(0x2B)
        self._send_data(0x01)

        self._send_command(0x4E)
        self._send_data(0x00)

        self._send_command(0x4F)
        self._send_data(0x00)
        self._send_data(0x00)
        self._read_busy()

    def _init_fast(self, mode: int) -> None:
        self._init_common()

        # temperature / speed tweak
        self._send_command(0x1A)
        self._send_data(0x6E if mode == 0 else 0x5A)

        self._send_command(0x22)  # Load temperature value
        self._send_data(0x91)
        self._send_command(0x20)
        self._read_busy()

    def _getbuffer(self, image: Image.Image) -> list[int]:
        buf = [0xFF] * (int(self.width / 8) * self.height)
        image_monocolor = image.convert("1")
        imwidth, imheight = image_monocolor.size
        pixels = image_monocolor.load()
        if imwidth != self.width or imheight != self.height:
            raise ValueError(f"Image must be {self.width}x{self.height}, got {imwidth}x{imheight}")
        for y in range(imheight):
            for x in range(imwidth):
                if pixels[x, y] == 0:
                    buf[int((x + y * self.width) / 8)] &= ~(0x80 >> (x % 8))
        return buf

    def clear(self) -> None:
        if self._spi is None:
            raise RuntimeError("Display not initialized")

        linewidth = int(self.width / 8) if (self.width % 8 == 0) else int(self.width / 8) + 1

        self._send_command(0x24)
        self._send_data2([0xFF] * int(self.height * linewidth))

        self._send_command(0x26)
        self._send_data2([0xFF] * int(self.height * linewidth))

        self._turn_on_display()

        if self._frame is not None:
            self._frame.paste(255, box=(0, 0, self.width, self.height))

    def _display_full(self, buf: list[int]) -> None:
        self._send_command(0x24)
        self._send_data2(buf)

        self._send_command(0x26)
        self._send_data2(buf)

        self._turn_on_display()

    def _display_partial(self, buf: list[int]) -> None:
        self._send_command(0x3C)  # BorderWavefrom
        self._send_data(0x80)

        self._send_command(0x21)  # Display update control
        self._send_data(0x00)
        self._send_data(0x00)

        self._send_command(0x3C)  # BorderWavefrom
        self._send_data(0x80)

        self._send_command(0x44)
        self._send_data(0x00)
        self._send_data(0x31)

        self._send_command(0x45)
        self._send_data(0x00)
        self._send_data(0x00)
        self._send_data(0x2B)
        self._send_data(0x01)

        self._send_command(0x4E)
        self._send_data(0x00)

        self._send_command(0x4F)
        self._send_data(0x00)
        self._send_data(0x00)

        self._send_command(0x24)  # WRITE_RAM
        self._send_data2(buf)
        self._turn_on_display_partial()

    def init(self, partial=True, **kwargs) -> None:
        if spidev is None:
            raise RuntimeError("spidev is required for the Radxa Zero driver")
        if gpiod is None:
            raise RuntimeError("libgpiod Python bindings (gpiod) are required for the Radxa Zero driver")

        self.partial_refresh = bool(partial)

        self._pin_cs = _env_int("EPD_PIN_CS", 32)
        self._pin_dc = _env_int("EPD_PIN_DC", 7)
        self._pin_rst = _env_int("EPD_PIN_RST", 11)
        self._pin_busy = _env_int("EPD_PIN_BUSY", 10)

        self._busy_active_low = _env_bool("EPD_BUSY_ACTIVE_LOW", default=False)
        self._blind_busy = _env_bool("EPD_BLIND_BUSY", default=False)
        self._use_init_fast = _env_bool("EPD_INIT_FAST", default=True)
        self._fast_mode = _env_int("EPD_FAST_MODE", 0)

        spi_dev = os.getenv("EPD_SPI_DEV", "/dev/spidev1.0")
        spi_hz = _env_int("EPD_SPI_HZ", 4_000_000)
        spi_bus, spi_cs = _parse_spidev(spi_dev)

        _RadxaGPIO.cleanup()
        _RadxaGPIO.setmode(_RadxaGPIO.BOARD)
        _RadxaGPIO.setup(self._pin_cs, _RadxaGPIO.OUT, initial=_RadxaGPIO.HIGH)
        _RadxaGPIO.setup(self._pin_dc, _RadxaGPIO.OUT, initial=_RadxaGPIO.LOW)
        _RadxaGPIO.setup(self._pin_rst, _RadxaGPIO.OUT, initial=_RadxaGPIO.HIGH)
        _RadxaGPIO.setup(self._pin_busy, _RadxaGPIO.IN)

        self._spi = spidev.SpiDev()
        self._spi.open(spi_bus, spi_cs)
        self._spi.mode = 0
        self._spi.max_speed_hz = spi_hz
        self._spi.bits_per_word = 8

        self._frame = Image.new("1", (self.width, self.height), 255)

        logger.info(
            "Radxa EPD init: %s @ %dHz, pins(CS=%d DC=%d RST=%d BUSY=%d) blind_busy=%s",
            spi_dev,
            spi_hz,
            self._pin_cs,
            self._pin_dc,
            self._pin_rst,
            self._pin_busy,
            self._blind_busy,
        )

        if self._use_init_fast:
            self._init_fast(self._fast_mode)
        else:
            self._init_common()

    def draw(self, x, y, image: Image.Image) -> None:
        if self._frame is None:
            raise RuntimeError("Display not initialized")

        # Keep a full-frame backing store so PaperTTY can call draw() with partial regions.
        if image.mode != "1":
            image = image.convert("1")
        self._frame.paste(image, box=(int(x), int(y)))

        buf = self._getbuffer(self._frame)
        if self.partial_refresh:
            self._display_partial(buf)
        else:
            self._display_full(buf)

