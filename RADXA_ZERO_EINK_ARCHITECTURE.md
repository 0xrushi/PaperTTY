# Radxa Zero e‑ink “Monitor” Architecture (PaperTTY)

This document describes how the Radxa Zero + Waveshare 4.2" V2 (400×300) setup works in this repo, and the recommended ways to display both **TTY** and **GUI** on the e‑ink panel.

## High-level idea

PaperTTY is the “renderer” that pushes pixels to the e‑ink display. It can take pixels from:

- the Linux **framebuffer** (`/dev/fb0`) via `papertty fb`, or
- a **VNC server** via `papertty vnc`.

On Radxa Zero, driving the Waveshare panel is done over **SPI** + **GPIO**.

## Hardware/control plane (e‑ink driver)

**Physical panel:** Waveshare 4.2" V2 (400×300).

**PaperTTY driver used:** `EPD4in2_V2_Radxa`

- File: `papertty/drivers/driver_radxa_4in2_v2.py`
- SPI backend: `spidev` (default `/dev/spidev1.0`)
- GPIO backend: `gpiod` via a BOARD-pin mapping (derived from the RadxaZero shim you already had)
- Supports partial refresh: PaperTTY can call `draw(x, y, image)` for a sub-rectangle; the driver keeps a full-frame backing store and pushes a full buffer to the panel using Waveshare’s “partial” display command.

**Key knobs (environment variables):**

- SPI: `EPD_SPI_DEV` (default `/dev/spidev1.0`), `EPD_SPI_HZ` (default `4000000`)
- Pins (BOARD numbering): `EPD_PIN_CS`/`EPD_PIN_DC`/`EPD_PIN_RST`/`EPD_PIN_BUSY` (defaults `32/7/11/10`)
- Busy behavior: `EPD_BUSY_ACTIVE_LOW` (`1` to invert), `EPD_BLIND_BUSY=1` (skip busy waits if BUSY is broken/stuck)

If your BUSY line is stuck / not connected, set `EPD_BLIND_BUSY=1`.

## Data plane option A: TTY via `/dev/fb0` (simple)

idea: mirror the Linux console framebuffer.

```
TTY (tty1) ──> fbcon ──> /dev/fb0 ──> PaperTTY fb ──> EPD4in2_V2_Radxa ──> e‑ink
```

**Important detail:** the e‑ink panel is only 400×300, but Radxa’s `/dev/fb0` is often larger (example: 1024×768). PaperTTY supports:

- **resize** (default): scales the whole framebuffer to 400×300
- **crop** (`--crop`): takes a 400×300 window (often top-left) with no scaling (usually better for text)

Example (top-left crop, inverted colors, fast refresh loop):

With Poetry:
```bash
sudo -E poetry run papertty --driver EPD4in2_V2_Radxa fb --fb-num 0 --crop --crop-x 0 --crop-y 0 --invert --sleep 0.1
```

With system Python:
```bash
sudo apt install -y python3-click python3-pil python3-spidev python3-libgpiod
cd /home/radxa/e-Paper/PaperTTY
sudo -E PYTHONPATH=. python3 -m papertty.papertty list
sudo -E PYTHONPATH=. EPD_BLIND_BUSY=1 python3 -m papertty.papertty --driver EPD4in2_V2_Radxa \
  fb --fb-num 0 --crop --crop-x 0 --crop-y 0 --invert --sleep 0.1
```

## Data plane option B: GUI without HDMI using Xorg + x11vnc bridge (recommended)

On many modern ARM/DRM systems (Radxa included), `/dev/fb0` is a **DRM fbdev console** (e.g. `mesondrmfb`) and Xorg/DRM rendering does **not** reliably show up in `/dev/fb0`.

The most reliable GUI pipeline is:

1) Run a real Xorg session on `:0` (so your locally-connected keyboard/mouse work normally).
2) Export `:0` using `x11vnc` to a local VNC server on `localhost`.
3) Run PaperTTY `vnc` mode to **read** that VNC stream and show it on e‑ink.

```
Keyboard/Mouse ──> Xorg :0 ──> Openbox/X apps
                         │
                         └── x11vnc (localhost:5900) ──> PaperTTY vnc ──> e‑ink
```

### Why the “VNC bridge” works well

- Your **local input** goes directly to Xorg (no VNC viewer needed).
- PaperTTY only needs to **read** pixels (VNC client), which matches its design.
- You can optionally attach a VNC viewer too (use `x11vnc -shared`) for remote control/debugging.

### Make the GUI readable: set X screen size to 400×300

If Xorg runs at 1024×768, PaperTTY must downscale to 400×300 and everything becomes tiny.
Because the e‑ink panel is 400×300, run Xorg at **400×300**.

If `xrandr` shows no connected outputs (headless/DRM quirks), you can still resize the root screen:

```bash
AUTH=$(pgrep -af "Xorg :0" | sed -n 's/.*-auth \([^ ]*\).*/\1/p' | head -n1)
sudo DISPLAY=:0 XAUTHORITY="$AUTH" xrandr --fb 400x300
```

### Alternative GUI approaches

#### Option 1: Headless X server (Xvfb) - for SSH-only setups

If `startx` fails with `xf86OpenConsole: Cannot open virtual console ... (Permission denied)`, you're likely starting X from SSH (no local VT/seat). A simple workaround is to run a headless X server (`Xvfb`) and mirror it with PaperTTY `vnc` mode:

```bash
sudo apt install -y xvfb openbox xterm x11vnc python3-vncdotool python3-twisted

# Headless X at 400x300 on display :1
Xvfb :1 -screen 0 400x300x16 -nolisten tcp &
DISPLAY=:1 openbox-session &
DISPLAY=:1 xterm &

# VNC server for that X display (port 5901)
# Use --shared so both PaperTTY and a VNC viewer can connect at the same time.
x11vnc -display :1 -localhost -nopw -forever -shared -rfbport 5901 &

# Mirror to e-ink
sudo -E PYTHONPATH=. EPD_BLIND_BUSY=1 python3 -m papertty.papertty --driver EPD4in2_V2_Radxa vnc --host localhost --display 1 --invert --sleep 0.1
```

Note: PaperTTY's `vnc` mode is display-only (it doesn't send mouse/keyboard events). To control the GUI, connect a VNC viewer to the `x11vnc` server. Over SSH, use port forwarding from your laptop/desktop:

```bash
ssh -L 5901:localhost:5901 radxa@radxa-zero
# then connect your VNC client to: localhost:5901
```

#### Option 2: Xorg with fbdev driver (legacy, may not work on modern DRM systems)

If you want to use a keyboard/mouse plugged into the Radxa itself (no VNC viewer), you can try running a real Xorg server on the local VT and mirror `/dev/fb0` with PaperTTY `fb` mode:

```bash
sudo apt install -y xserver-xorg xinit openbox xterm xserver-xorg-video-fbdev

# Optional: force Xorg to use /dev/fb0
sudo mkdir -p /etc/X11/xorg.conf.d
sudo tee /etc/X11/xorg.conf.d/10-fbdev.conf >/dev/null <<'EOF'
Section "Device"
  Identifier "fbdev"
  Driver "fbdev"
  Option "fbdev" "/dev/fb0"
EndSection
EOF

# Start PaperTTY mirroring (run this in one shell)
sudo -E PYTHONPATH=. EPD_BLIND_BUSY=1 python3 -m papertty.papertty --driver EPD4in2_V2_Radxa fb --fb-num 0 --crop --invert --sleep 0.1

# Start Openbox on VT1 (works even when launched over SSH)
sudo openvt -c 1 -- startx /usr/bin/openbox-session -- :0 vt1
```

**Note:** On many modern setups `/dev/fb0` is a DRM fbdev console (`mesondrmfb`, etc.) and Xorg/DRM output won't appear in `/dev/fb0`. In that case, use Option 3 below.

#### Option 3: Xorg + x11vnc bridge (recommended)

This is the most reliable approach for modern DRM systems. Start a local-input X session on `:0` and mirror it via `x11vnc` + PaperTTY `vnc`:

```bash
sudo apt install -y x11vnc python3-vncdotool python3-twisted

# Start a local-input X session on :0 (if not already running)
sudo openvt -c 1 -- startx /usr/bin/i3 -- :0 vt1

# Export that X display over VNC (PaperTTY connects as a client)
# Note: Force the cursor to be drawn into the framebuffer, otherwise some VNC clients (including vncdotool)
# may receive the cursor only as a "cursor shape" update which PaperTTY won't render.
sudo x11vnc -display :0 -auth guess -localhost -nopw -forever -shared -rfbport 5900 -nocursorshape -nocursorpos &

# Mirror to e-ink (no VNC viewer needed; keyboard/mouse go directly to Xorg)
sudo -E PYTHONPATH=. EPD_BLIND_BUSY=1 python3 -m papertty.papertty --driver EPD4in2_V2_Radxa vnc --host localhost --display 0 --invert --sleep 0.1
```

## Update strategy (performance/ghosting)

PaperTTY detects changes between frames and usually updates only the changed region.

Notes:

- PaperTTY forces a **full refresh for the first frame** in `fb` mode to avoid “inverted-looking”/stale backgrounds on startup.
- The Radxa driver supports partial updates but still uploads a full buffer; the *panel* refreshes partially.
- If you see ghosting, increase `--fullevery` (more frequent full refreshes) or run `scrub` occasionally.

## Services

You can run these as systemd units:

- A "mirror" service (PaperTTY `fb` or `vnc`) to keep the e‑ink updated
- Optionally an X/Openbox service on `tty1` (via `openvt`) if you want a headless "e‑ink desktop"

### Systemd auto-start on boot

There is a ready-made systemd unit for the "no VNC viewer required" GUI pipeline (Xorg `:0` + i3 + rofi + `x11vnc` + PaperTTY `vnc`):

- `papertty/resources/papertty-gui.service`
- `papertty/resources/radxa-eink-xinit.sh`

Install:

```bash
sudo install -m 0755 /home/radxa/e-Paper/PaperTTY/papertty/resources/radxa-eink-xinit.sh /usr/local/bin/radxa-eink-xinit.sh
sudo install -m 0644 /home/radxa/e-Paper/PaperTTY/papertty/resources/papertty-gui.service /etc/systemd/system/papertty-gui.service

# Make sure your fallback service is installed too:
sudo install -m 0644 /home/radxa/e-Paper/epd-mirror.service /etc/systemd/system/epd-mirror.service

sudo systemctl daemon-reload
sudo systemctl disable --now epd-mirror.service  # keep it disabled; papertty-gui will start it only on failure
sudo systemctl enable --now papertty-gui.service
```

If the whole GUI appears "negative" (dark background everywhere), flip the mirroring inversion:

```bash
sudo systemctl edit papertty-gui.service
# add:
# [Service]
# Environment=PAPERTTY_INVERT=1
# (or 0)
sudo systemctl daemon-reload && sudo systemctl restart papertty-gui.service
```

Logs:

```bash
journalctl -u papertty-gui.service -b -n 200 --no-pager
journalctl -u epd-mirror.service -b -n 200 --no-pager
```

Session debug log file (useful if `openvt` output doesn't show up in journald):

```bash
ls -lt /var/log/papertty-gui/session-*.log | head
tail -n 200 /var/log/papertty-gui/session-*.log
```

### Required packages (APT)

To recreate the GUI pipeline on a fresh install, these packages are typically needed:

```bash
sudo apt update
sudo apt install -y xorg xinit x11vnc xterm x11-xserver-utils i3-wm rofi dbus-x11 openbox
```
