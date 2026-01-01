#!/usr/bin/env bash
set -euo pipefail

LOG_DIR="/var/log/papertty-gui"
mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/session-$(date +%F_%H%M%S).log"
exec > >(tee -a "${LOG_FILE}") 2>&1
chmod 0644 "${LOG_FILE}" 2>/dev/null || true

LOGGER_TAG="papertty-gui-session"
if command -v logger >/dev/null 2>&1; then
  HAVE_LOGGER=1
else
  HAVE_LOGGER=0
fi

log() {
  local msg
  msg="$(date -Is) [papertty-gui] $*"
  echo "${msg}"
  if [[ "${HAVE_LOGGER}" == "1" ]]; then
    logger -t "${LOGGER_TAG}" -- "${msg}" || true
  fi
}

err() {
  local msg
  msg="$(date -Is) [papertty-gui][ERROR] $*"
  echo "${msg}" >&2
  if [[ "${HAVE_LOGGER}" == "1" ]]; then
    logger -t "${LOGGER_TAG}" -- "${msg}" || true
  fi
}

export DISPLAY="${DISPLAY:-:0}"
# Do not force XAUTHORITY here: when started via xinit, it sets up a per-session
# serverauth file and exports XAUTHORITY for clients. Overriding it breaks xrdb/xrandr.

PAPERTTY_SLEEP="${PAPERTTY_SLEEP:-0.1}"
PAPERTTY_FULLEVERY="${PAPERTTY_FULLEVERY:-50}"
PAPERTTY_INVERT="${PAPERTTY_INVERT:-1}"
PAPERTTY_DRIVER="${PAPERTTY_DRIVER:-EPD4in2_V2_Radxa}"
PAPERTTY_VNC_HOST="${PAPERTTY_VNC_HOST:-localhost}"
PAPERTTY_VNC_DISPLAY="${PAPERTTY_VNC_DISPLAY:-0}"

TARGET_W="${X_FB_W:-400}"
TARGET_H="${X_FB_H:-300}"

log "X session starting on DISPLAY=${DISPLAY}"

# We want the *e-ink* output to be white background + black text for readability.
# If PaperTTY is inverting (`--invert`), then the X session must use the opposite colors
# so that after inversion it looks correct on the panel.
if [[ "${PAPERTTY_INVERT}" == "1" ]]; then
  X_BG="black"
  X_FG="white"
else
  X_BG="white"
  X_FG="black"
fi
export X_BG X_FG
log "Color policy: PAPERTTY_INVERT=${PAPERTTY_INVERT} => X_BG=${X_BG} X_FG=${X_FG} (so e-ink ends up white bg / black fg)"

if command -v xrdb >/dev/null 2>&1; then
  log "Loading X resources for terminal colors"
  if xrdb -merge <<EOF; then
*background: ${X_BG}
*foreground: ${X_FG}
*cursorColor: ${X_FG}

XTerm*background: ${X_BG}
XTerm*foreground: ${X_FG}
XTerm*cursorColor: ${X_FG}
XTerm*pointerColor: ${X_FG}
XTerm*pointerColorBackground: ${X_BG}

UXTerm*background: ${X_BG}
UXTerm*foreground: ${X_FG}
UXTerm*cursorColor: ${X_FG}

LXTerm*background: ${X_BG}
LXTerm*foreground: ${X_FG}
LXTerm*cursorColor: ${X_FG}

XTerm*vt100*background: ${X_BG}
XTerm*vt100*foreground: ${X_FG}
XTerm*vt100*cursorColor: ${X_FG}
EOF
    log "xrdb merged terminal resources"
  else
    err "xrdb failed (continuing)"
  fi
  xrdb -query 2>/dev/null | egrep -i '^(xterm|xterm\\*|XTerm\\*)' | head -n 30 || true
else
  err "xrdb not found; xterm colors may use defaults (install x11-xserver-utils if you want this)"
fi

if command -v xsetroot >/dev/null 2>&1; then
  log "Setting root background to ${X_BG} (xsetroot)"
  xsetroot -solid "${X_BG}" || true
fi

if command -v xrandr >/dev/null 2>&1; then
  log "Setting X root size to ${TARGET_W}x${TARGET_H} (xrandr --fb)"
  if ! xrandr --fb "${TARGET_W}x${TARGET_H}"; then
    err "xrandr --fb failed (continuing); UI may be scaled down on e-ink"
  fi
else
  err "xrandr not found (continuing)"
fi

if [[ -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]] && command -v dbus-launch >/dev/null 2>&1; then
  log "Starting dbus session (dbus-launch)"
  # shellcheck disable=SC2046
  eval "$(dbus-launch --sh-syntax --exit-with-session)" || true
fi

RUNTIME_DIR="/run/papertty-gui"
mkdir -p "${RUNTIME_DIR}"

log "Writing i3 config (+ rofi config) to ${RUNTIME_DIR}"
I3_CONFIG="${RUNTIME_DIR}/i3-config"
ROFI_CONFIG="${RUNTIME_DIR}/rofi-config.rasi"

cat > "${ROFI_CONFIG}" <<EOF
configuration {
  modi: "drun,run";
  show-icons: false;
  font: "Monospace 12";
  drun-display-format: "{name}";
}

* {
  bg: ${X_BG};
  fg: ${X_FG};
}

window {
  background-color: @bg;
  border: 2px;
  border-color: @fg;
  width: 95%;
}

mainbox {
  background-color: @bg;
}

listview {
  background-color: @bg;
  scrollbar: false;
  fixed-height: true;
}

element {
  background-color: @bg;
  text-color: @fg;
}

element selected {
  background-color: @fg;
  text-color: @bg;
}

inputbar {
  background-color: @bg;
  text-color: @fg;
  border: 0px;
}

prompt {
  text-color: @fg;
}

entry {
  background-color: @bg;
  text-color: @fg;
}
EOF

cat > "${I3_CONFIG}" <<EOF
# i3 config file (v4)
set \$mod Mod4

# Keep things stable on e-ink.
focus_follows_mouse no
mouse_warping none

font pango:monospace 10

# Use a known terminal (and force readable colors based on PAPERTTY_INVERT policy).
set \$term xterm -bg ${X_BG} -fg ${X_FG} -fa Monospace -fs 10

bindsym \$mod+Return exec --no-startup-id \$term
bindsym \$mod+f exec --no-startup-id rofi -show drun -config ${ROFI_CONFIG}
bindsym \$mod+q kill

# Convenience
bindsym \$mod+Shift+r restart
bindsym \$mod+Shift+e exec --no-startup-id i3-nagbar -t warning -m 'Exit i3?' -b 'Yes' 'i3-msg exit'

# Minimal look (save pixels).
default_border pixel 1
default_floating_border pixel 1
EOF

log "Starting window manager (i3)"
if command -v i3 >/dev/null 2>&1; then
  if i3 -C -c "${I3_CONFIG}" >/dev/null 2>&1; then
    log "i3 config validated OK"
  else
    err "i3 config validation failed; dumping config for debugging:"
    nl -ba "${I3_CONFIG}" >&2 || true
    i3 -C -c "${I3_CONFIG}" || true
    exit 1
  fi
  i3 -c "${I3_CONFIG}" &
else
  err "i3 is not installed"
  exit 1
fi

log "Starting x11vnc on localhost:5900 (shared)"
# Force cursor to be drawn into the framebuffer (PaperTTY's VNC capture does not render client-side cursor shapes).
x11vnc -display "${DISPLAY}" -auth guess -localhost -nopw -forever -shared -rfbport 5900 -nocursorshape -nocursorpos &
X11VNC_PID=$!

log "Waiting for VNC port 5900 to accept connections"
ready=0
for _ in $(seq 1 100); do
  if (echo >/dev/tcp/127.0.0.1/5900) >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 0.1
done
if [[ "${ready}" != "1" ]]; then
  err "x11vnc did not open port 5900; exiting"
  kill "${X11VNC_PID}" >/dev/null 2>&1 || true
  exit 1
fi

log "Starting PaperTTY VNC mirror -> e-ink (driver=${PAPERTTY_DRIVER}, invert=${PAPERTTY_INVERT}, sleep=${PAPERTTY_SLEEP})"
args=()
if [[ "${PAPERTTY_INVERT}" == "1" ]]; then
  args+=(--invert)
fi

stop_requested=0
trap 'stop_requested=1; log "Stop requested (signal received), exiting cleanly"; exit 0' INT TERM

python3 -m papertty.papertty \
  --driver "${PAPERTTY_DRIVER}" \
  vnc --host "${PAPERTTY_VNC_HOST}" --display "${PAPERTTY_VNC_DISPLAY}" \
  "${args[@]}" --sleep "${PAPERTTY_SLEEP}" --fullevery "${PAPERTTY_FULLEVERY}" || rc=$?

rc="${rc:-0}"
if [[ "${stop_requested}" == "1" ]]; then
  exit 0
fi
if [[ "${rc}" == "0" ]]; then
  err "PaperTTY exited with code 0 unexpectedly; treating as failure"
  exit 1
fi
err "PaperTTY exited with code ${rc}"
exit "${rc}"
