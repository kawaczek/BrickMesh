#!/bin/sh
# ==============================================================================
# BrickMesh Launcher for TrimUI Brick (Knulli / Stock)
# ==============================================================================

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1

LOG_FILE="$APP_DIR/brickmesh.log"
echo "=== Starting BrickMesh $(date) ===" > "$LOG_FILE"

export LD_LIBRARY_PATH="$APP_DIR/lib:$LD_LIBRARY_PATH"
export PYTHONPATH="$APP_DIR:$APP_DIR/lib:$PYTHONPATH"
export DBUS_SYSTEM_BUS_ADDRESS="unix:path=/run/dbus/system_bus_socket"
bluetoothctl power on >/dev/null 2>&1 || true

PYTHON=""
if command -v python3 >/dev/null 2>&1; then
    PYTHON="python3"
elif [ -f "/mnt/SDCARD/System/bin/python3" ]; then
    PYTHON="/mnt/SDCARD/System/bin/python3"
elif [ -f "/usr/bin/python3" ]; then
    PYTHON="/usr/bin/python3"
elif [ -f "$APP_DIR/python/bin/python3" ]; then
    PYTHON="$APP_DIR/python/bin/python3"
fi

if [ -z "$PYTHON" ]; then
    echo "ERROR: python3 interpreter not found!" >> "$LOG_FILE"
    exit 1
fi

echo "Using Python: $PYTHON" >> "$LOG_FILE"
$PYTHON "$APP_DIR/brickmesh.py" >> "$LOG_FILE" 2>&1

EXIT_CODE=$?
echo "=== BrickMesh exited with code $EXIT_CODE at $(date) ===" >> "$LOG_FILE"
exit $EXIT_CODE
