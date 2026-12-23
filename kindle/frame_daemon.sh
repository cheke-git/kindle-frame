#!/bin/sh
# Unattended Kindle Paperwhite 2 frame daemon:
# - Scheduled rtcwake -> silently syncs, renders next photo, Wi-Fi off, sleeps (never shows Dashboard)
# - Manual wake (power button in deep-sleep) -> opens Interactive Dashboard, syncs in background,
#   and ALWAYS switches back to Photo View before sleeping again.

set -u
trap '' HUP

BASE_DIR="/mnt/us/kindleframe"
STATE_DIR="$BASE_DIR/state"
LOG_FILE="$BASE_DIR/kindleframe.log"

log() {
    printf '%s [daemon] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG_FILE"
}

wifi_up() {
    lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null || true
    i=0
    while [ "$i" -lt 20 ]; do
        if ip route 2>/dev/null | grep -q default; then
            return 0
        fi
        sleep 1
        i=$((i + 1))
    done
    return 1
}

wifi_down() {
    lipc-set-prop com.lab126.cmd wirelessEnable 0 2>/dev/null || true
}

log "Starting Kindle Frame daemon (with manual-wake Dashboard support)"

# Prevent native Kindle UI / screensaver from overwriting our framebuffer or grabbing touches
lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null || true
/sbin/stop lab126_gui 2>/dev/null || true

# Initial sync & photo render on startup
wifi_up || log "Wi-Fi unavailable on boot; using cached photos"
"$BASE_DIR/sync_and_render.sh"
wifi_down

while true; do
    SLEEP_SEC=7200
    if [ -f "$STATE_DIR/refresh_seconds" ]; then
        VAL=$(cat "$STATE_DIR/refresh_seconds")
        [ -n "$VAL" ] && [ "$VAL" -ge 60 ] && SLEEP_SEC="$VAL"
    fi

    log "Entering rtcwake deep sleep for ${SLEEP_SEC}s"
    # Turn off frontlight before deep sleep
    lipc-set-prop com.lab126.powerd flIntensity 0 2>/dev/null || true
    START_EPOCH=$(date '+%s')
    sleep 2
    /usr/bin/rtcwake -m mem -s "$SLEEP_SEC" 2>>"$LOG_FILE" || sleep "$SLEEP_SEC"
    END_EPOCH=$(date '+%s')
    ELAPSED=$((END_EPOCH - START_EPOCH))

    # If we woke up significantly earlier than the scheduled timer, it was a MANUAL wake (power button)!
    if [ "$ELAPSED" -lt $((SLEEP_SEC - 10)) ]; then
        log "Manual wake detected (slept ${ELAPSED}s of ${SLEEP_SEC}s) -> launching Dashboard"
        "$BASE_DIR/dashboard.sh"
        wifi_down
    else
        log "Scheduled rtcwake trigger -> silent photo sync & render"
        wifi_up || log "Wi-Fi unavailable; cycling cached photos"
        "$BASE_DIR/sync_and_render.sh"
        wifi_down
    fi
done
