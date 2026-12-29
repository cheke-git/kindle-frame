#!/bin/sh
# Kindle Paperwhite 2 (5.10.1.1) — Interactive Touch Dashboard
# Renders modern 758x1024 E-Ink PNG from server (with instant local cache + offline text fallback).
# Shown ONLY on manual wake. Always switches back to Photo View on Back, Power button, or idle timeout.

set -u

BASE_DIR="/mnt/us/kindleframe"
CACHE_DIR="$BASE_DIR/cache"
STATE_DIR="$BASE_DIR/state"
CONFIG_FILE="$BASE_DIR/config.env"
SYNC_FILE="$STATE_DIR/last_sync.txt"
LOCAL_OVERRIDES="$STATE_DIR/local_overrides.env"
LOCAL_DIRTY="$STATE_DIR/local_dirty"
LAST_SYNC_AT_FILE="$STATE_DIR/last_sync_at"
DASH_PNG="$CACHE_DIR/dashboard.png"
MSG_PNG="$CACHE_DIR/messages.png"
WEATHER_PNG="$CACHE_DIR/weather.png"
MSG_TXT="$STATE_DIR/messages.txt"
LOG_FILE="$BASE_DIR/kindleframe.log"
EIPS_BIN="/usr/sbin/eips"

CURRENT_VIEW="dashboard"
MSG_PAGE=0
MSG_TOTAL_PAGES=1
WEATHER_CITY_IDX=0
WEATHER_CITY_COUNT=1
NOTES_CHANGED=0
ROW0_ID="" ; ROW0_READ=0
ROW1_ID="" ; ROW1_READ=0
ROW2_ID="" ; ROW2_READ=0

POWER_DEV="/dev/input/event0"
TOUCH_DEV="/dev/input/event1"

SERVER_URL="http://10.0.0.100:8080"
KINDLE_TOKEN=""
CURL_TIMEOUT=8
CURL_BIN="/usr/bin/curl"
CURL_EXTRA_ARGS=""

if [ -f "$CONFIG_FILE" ]; then
    # shellcheck disable=SC1090
    . "$CONFIG_FILE"
fi

if [ -x "$BASE_DIR/bin/curl" ]; then
    CURL_BIN="$BASE_DIR/bin/curl"
fi
CACERT_FILE=""
if [ -f "$BASE_DIR/bin/cacert.pem" ]; then
    CACERT_FILE="$BASE_DIR/bin/cacert.pem"
fi

kf_curl() {
    if [ -n "$KINDLE_TOKEN" ] && [ -n "$CACERT_FILE" ]; then
        "$CURL_BIN" -fsS --cacert "$CACERT_FILE" -H "Authorization: Bearer $KINDLE_TOKEN" $CURL_EXTRA_ARGS "$@"
    elif [ -n "$KINDLE_TOKEN" ]; then
        "$CURL_BIN" -fsS -H "Authorization: Bearer $KINDLE_TOKEN" $CURL_EXTRA_ARGS "$@"
    elif [ -n "$CACERT_FILE" ]; then
        "$CURL_BIN" -fsS --cacert "$CACERT_FILE" $CURL_EXTRA_ARGS "$@"
    else
        "$CURL_BIN" -fsS $CURL_EXTRA_ARGS "$@"
    fi
}

SYNC_STATUS="Cached"
SYNC_DONE_FLAG="$STATE_DIR/bg_sync_done"
EXIT_FLAG="$STATE_DIR/dash_exit"
TOUCH_PIPE="$STATE_DIR/touch_events.txt"

mkdir -p "$CACHE_DIR" "$STATE_DIR"
rm -f "$SYNC_DONE_FLAG" "$EXIT_FLAG"

log() {
    printf '%s [dash] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG_FILE"
}

# Defaults
REFRESH_HOURS=2
REFRESH_MINUTES=0
PHOTO_MODE="random"
ORIENTATION="portrait"
SHOW_PHOTO_OVERLAY=1
SYNC_ON_MANUAL_WAKE=1
IDLE_SLEEP_SECONDS=45
DASHBOARD_BRIGHTNESS=8
TIME_FORMAT="12h"
TEMP_UNIT="F"
WEATHER_TEMP=""
WEATHER_HIGH=""
WEATHER_LOW=""
WEATHER_CONDITION="Unavailable"
WEATHER_LOCATION=""
NOTE_TEXT=""
NOTE_AUTHOR=""
NOTE_CREATED_AT=""
DW_TIME=1
DW_BATTERY=1
DW_WEATHER=1
DW_NOTES=1
DW_PHOTO_CONTROLS=1

load_state() {
    if [ -f "$SYNC_FILE" ]; then
        TAB=$(printf '\t')
        while IFS="$TAB" read -r rec f1 f2 f3 f4; do
            [ "$rec" = "KV" ] || continue
            case "$f1" in
                REFRESH_HOURS) REFRESH_HOURS="$f2" ;;
                REFRESH_MINUTES) REFRESH_MINUTES="$f2" ;;
                PHOTO_MODE) PHOTO_MODE="$f2" ;;
                ORIENTATION) ORIENTATION="$f2" ;;
                SHOW_PHOTO_OVERLAY) SHOW_PHOTO_OVERLAY="$f2" ;;
                SYNC_ON_MANUAL_WAKE) SYNC_ON_MANUAL_WAKE="$f2" ;;
                IDLE_SLEEP_SECONDS) IDLE_SLEEP_SECONDS="$f2" ;;
                DASHBOARD_BRIGHTNESS) DASHBOARD_BRIGHTNESS="$f2" ;;
                TIME_FORMAT) TIME_FORMAT="$f2" ;;
                TEMP_UNIT) TEMP_UNIT="$f2" ;;
                WEATHER_TEMP) WEATHER_TEMP="$f2" ;;
                WEATHER_HIGH) WEATHER_HIGH="$f2" ;;
                WEATHER_LOW) WEATHER_LOW="$f2" ;;
                WEATHER_CONDITION) WEATHER_CONDITION="$f2" ;;
                WEATHER_LOCATION) WEATHER_LOCATION="$f2" ;;
                WEATHER_CITY_COUNT) WEATHER_CITY_COUNT="$f2" ;;
                NOTE_TEXT) NOTE_TEXT="$f2" ;;
                NOTE_AUTHOR) NOTE_AUTHOR="$f2" ;;
                NOTE_CREATED_AT) NOTE_CREATED_AT="$f2" ;;
                DW_TIME) DW_TIME="$f2" ;;
                DW_BATTERY) DW_BATTERY="$f2" ;;
                DW_WEATHER) DW_WEATHER="$f2" ;;
                DW_NOTES) DW_NOTES="$f2" ;;
                DW_PHOTO_CONTROLS) DW_PHOTO_CONTROLS="$f2" ;;
            esac
        done < "$SYNC_FILE"
    fi

    if [ -f "$LOCAL_DIRTY" ] && [ -f "$LOCAL_OVERRIDES" ]; then
        # shellcheck disable=SC1090
        . "$LOCAL_OVERRIDES"
    fi
}

save_local_overrides() {
    TS=$(date -u '+%Y-%m-%dT%H:%M:%SZ')
    cat > "$LOCAL_OVERRIDES" <<EOF
CONFIG_UPDATED_AT="$TS"
ORIENTATION="$ORIENTATION"
PHOTO_MODE="$PHOTO_MODE"
SHOW_PHOTO_OVERLAY="$SHOW_PHOTO_OVERLAY"
REFRESH_HOURS="$REFRESH_HOURS"
REFRESH_MINUTES="$REFRESH_MINUTES"
EOF
    touch "$LOCAL_DIRTY"
    printf '%s\n' "$(( (REFRESH_HOURS * 60 + REFRESH_MINUTES) * 60 ))" > "$STATE_DIR/refresh_seconds"
}

get_battery_pct() {
    PCT=$(gasgauge-info -s 2>/dev/null | tr -dc '0-9')
    [ -z "$PCT" ] && PCT="--"
    printf '%s' "$PCT"
}

get_charging_flag() {
    if [ -f /sys/class/power_supply/max77696-charger/online ]; then
        [ "$(cat /sys/class/power_supply/max77696-charger/online 2>/dev/null)" = "1" ] && printf '1' && return
    fi
    printf '0'
}

fetch_dashboard_png() {
    BAT=$(get_battery_pct)
    CHG=$(get_charging_flag)
    LSYNC="--:--"
    [ -f "$LAST_SYNC_AT_FILE" ] && LSYNC=$(cat "$LAST_SYNC_AT_FILE")
    S_ENC=$(printf '%s' "$SYNC_STATUS" | tr ' ' '_')

    URL="${SERVER_URL}/api/kindle/dashboard.png?battery=${BAT}&charging=${CHG}&syncStatus=${S_ENC}&lastSync=${LSYNC}&orientation=${ORIENTATION}&photoMode=${PHOTO_MODE}&showPhotoOverlay=${SHOW_PHOTO_OVERLAY}&refreshHours=${REFRESH_HOURS}&refreshMinutes=${REFRESH_MINUTES}"
    if kf_curl --connect-timeout 4 --max-time 8 "$URL" -o "${DASH_PNG}.tmp" 2>>"$LOG_FILE"; then
        mv "${DASH_PNG}.tmp" "$DASH_PNG"
        return 0
    else
        rm -f "${DASH_PNG}.tmp"
        return 1
    fi
}

draw_offline_fallback() {
    "$EIPS_BIN" -f -c
    "$EIPS_BIN" 2 2 "KINDLE FRAME DASHBOARD [$SYNC_STATUS]"
    "$EIPS_BIN" 2 5 "BATTERY: $(get_battery_pct)%"
    "$EIPS_BIN" 2 22 "[ NEXT PHOTO ]      [ MODE: $PHOTO_MODE ]"
    "$EIPS_BIN" 2 26 "[ ORIENT: $ORIENTATION ] [ OVERLAY: $SHOW_PHOTO_OVERLAY ]"
    "$EIPS_BIN" 2 30 "[-1h] [+1h]  $(printf '%02d:%02d' "$REFRESH_HOURS" "$REFRESH_MINUTES")  [-15m] [+15m]"
    "$EIPS_BIN" 2 34 "[ SYNC NOW ]        [ BACK TO PHOTO ]"
}

draw_dashboard() {
    FULL_FLASH="${1:-0}"
    DO_FETCH="${2:-0}"

    if [ "$DO_FETCH" = "1" ]; then
        fetch_dashboard_png || true
    fi

    if [ -s "$DASH_PNG" ]; then
        if [ "$FULL_FLASH" = "1" ]; then
            "$EIPS_BIN" -f -c
            sleep 1
            "$EIPS_BIN" -f -g "$DASH_PNG"
        else
            "$EIPS_BIN" -g "$DASH_PNG"
        fi
    else
        draw_offline_fallback
    fi
}

draw_messages_screen() {
    FULL_FLASH="${1:-0}"
    S_ENC=$(printf '%s' "$SYNC_STATUS" | tr ' ' '_')
    ROW0_ID="" ; ROW0_READ=0
    ROW1_ID="" ; ROW1_READ=0
    ROW2_ID="" ; ROW2_READ=0

    if kf_curl --connect-timeout 4 --max-time 8 \
        "${SERVER_URL}/api/kindle/messages.txt?page=${MSG_PAGE}" -o "${MSG_TXT}.tmp" 2>>"$LOG_FILE"; then
        mv "${MSG_TXT}.tmp" "$MSG_TXT"
        TAB=$(printf '\t')
        while IFS="$TAB" read -r rec f1 f2 f3; do
            if [ "$rec" = "META" ]; then
                MSG_PAGE="$f1"
                MSG_TOTAL_PAGES="$f2"
            elif [ "$rec" = "ROW" ]; then
                case "$f1" in
                    0) ROW0_ID="$f2" ; ROW0_READ="$f3" ;;
                    1) ROW1_ID="$f2" ; ROW1_READ="$f3" ;;
                    2) ROW2_ID="$f2" ; ROW2_READ="$f3" ;;
                esac
            fi
        done < "$MSG_TXT"
    else
        rm -f "${MSG_TXT}.tmp"
    fi

    if kf_curl --connect-timeout 4 --max-time 8 \
        "${SERVER_URL}/api/kindle/messages.png?page=${MSG_PAGE}&syncStatus=${S_ENC}" -o "${MSG_PNG}.tmp" 2>>"$LOG_FILE"; then
        mv "${MSG_PNG}.tmp" "$MSG_PNG"
    else
        rm -f "${MSG_PNG}.tmp"
    fi

    if [ -s "$MSG_PNG" ]; then
        if [ "$FULL_FLASH" = "1" ]; then
            "$EIPS_BIN" -f -c
            sleep 1
            "$EIPS_BIN" -f -g "$MSG_PNG"
        else
            "$EIPS_BIN" -g "$MSG_PNG"
        fi
    else
        "$EIPS_BIN" -f -c
        "$EIPS_BIN" 2 10 "Messages unavailable (offline)"
        "$EIPS_BIN" 2 34 "[ <- DASHBOARD ]"
    fi
}

draw_weather_screen() {
    FULL_FLASH="${1:-0}"
    FORCE_REFRESH="${2:-0}"

    if kf_curl --connect-timeout 6 --max-time 12 \
        "${SERVER_URL}/api/kindle/weather.png?city=${WEATHER_CITY_IDX}&refresh=${FORCE_REFRESH}" \
        -o "${WEATHER_PNG}.tmp" 2>>"$LOG_FILE"; then
        mv "${WEATHER_PNG}.tmp" "$WEATHER_PNG"
    else
        rm -f "${WEATHER_PNG}.tmp"
    fi

    if [ -s "$WEATHER_PNG" ]; then
        if [ "$FULL_FLASH" = "1" ]; then
            "$EIPS_BIN" -f -c
            sleep 1
            "$EIPS_BIN" -f -g "$WEATHER_PNG"
        else
            "$EIPS_BIN" -g "$WEATHER_PNG"
        fi
    else
        "$EIPS_BIN" -f -c
        "$EIPS_BIN" 2 10 "10-day weather unavailable (offline)"
        "$EIPS_BIN" 2 34 "[ <- DASHBOARD ]"
    fi
}

toggle_message_row() {
    NID="$1"
    CUR_READ="$2"
    [ -z "$NID" ] && return
    if [ "$CUR_READ" = "1" ]; then
        NEXT_BOOL="false"
        flash_feedback "Marking unread..."
    else
        NEXT_BOOL="true"
        flash_feedback "Marking read..."
    fi
    if kf_curl --connect-timeout 4 --max-time 8 -X PATCH \
        -H "Content-Type: application/json" -d "{\"read\":${NEXT_BOOL}}" \
        "${SERVER_URL}/api/notes/${NID}" >/dev/null 2>>"$LOG_FILE"; then
        NOTES_CHANGED=1
    fi
    draw_messages_screen 0
}

cleanup_and_return_to_photo() {
    log "Exiting Dashboard -> returning to Photo View"
    [ -n "${BG_SYNC_PID:-}" ] && kill "$BG_SYNC_PID" 2>/dev/null || true
    [ -n "${PWR_WATCH_PID:-}" ] && kill "$PWR_WATCH_PID" 2>/dev/null || true
    [ -n "${TOUCH_READ_PID:-}" ] && kill "$TOUCH_READ_PID" 2>/dev/null || true

    if [ -f "$LOCAL_DIRTY" ]; then
        "$BASE_DIR/sync_and_render.sh" --push-config || true
    fi
    # Refresh overlay/sync state (fast ~150ms when Wi-Fi is up) so newly posted or read notes appear immediately
    "$BASE_DIR/sync_and_render.sh" --sync-only || true

    # Always return to Photo View and turn frontlight off before sleeping
    lipc-set-prop com.lab126.powerd flIntensity 0 2>/dev/null || true
    "$BASE_DIR/sync_and_render.sh" --render-current
    exit 0
}

trap cleanup_and_return_to_photo INT TERM

# 1. Instant cached Dashboard render (~0.3s) + turn on manual-wake frontlight
load_state
if [ "${DASHBOARD_BRIGHTNESS:-8}" -gt 0 ] 2>/dev/null; then
    lipc-set-prop com.lab126.powerd flIntensity "$DASHBOARD_BRIGHTNESS" 2>/dev/null || true
fi
if [ "$SYNC_ON_MANUAL_WAKE" = "1" ]; then
    SYNC_STATUS="Syncing"
fi
if [ -s "$DASH_PNG" ]; then
    draw_dashboard 1 0
else
    draw_dashboard 1 1
fi

# 2. Background metadata + incremental photo sync + fresh Dashboard PNG
BG_SYNC_PID=""
if [ "$SYNC_ON_MANUAL_WAKE" = "1" ]; then
    (
        lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null || true
        i=0
        while [ "$i" -lt 15 ]; do
            ip route 2>/dev/null | grep -q default && break
            sleep 1
            i=$((i + 1))
        done
        if "$BASE_DIR/sync_and_render.sh" --sync-only; then
            printf 'Synced\n' > "$SYNC_DONE_FLAG"
        else
            printf 'Offline\n' > "$SYNC_DONE_FLAG"
        fi
    ) &
    BG_SYNC_PID=$!
fi

# 3. Power-button watcher (/dev/input/event0 -> KEY_POWER code 116) on a PERSISTENT fd (zero dropped events)
PWR_WATCH_PID=""
if [ -r "$POWER_DEV" ]; then
    (
        exec 4<"$POWER_DEV"
        while true; do
            LINE=$(dd bs=16 count=1 <&4 2>/dev/null | /usr/bin/hexdump -v -e '1/4 "%u " 1/4 "%u " 1/2 "%u " 1/2 "%u " 1/4 "%d\n"')
            [ -z "$LINE" ] && break
            set -- $LINE
            TYPE="${3:-0}"
            CODE="${4:-0}"
            VAL="${5:-0}"
            if [ "$TYPE" = "1" ] && [ "$CODE" = "116" ] && [ "$VAL" = "0" ]; then
                touch "$EXIT_FLAG"
                break
            fi
        done
    ) &
    PWR_WATCH_PID=$!
fi

# 4. Unbuffered touchscreen reader (/dev/input/event1 -> cyttsp4_mt) on a PERSISTENT fd (zero dropped events)
rm -f "$TOUCH_PIPE"
: > "$TOUCH_PIPE"
TOUCH_READ_PID=""
if [ -r "$TOUCH_DEV" ]; then
    (
        exec 3<"$TOUCH_DEV"
        TX=-1
        TY=-1
        while true; do
            LINE=$(dd bs=16 count=1 <&3 2>/dev/null | /usr/bin/hexdump -v -e '1/4 "%u " 1/4 "%u " 1/2 "%u " 1/2 "%u " 1/4 "%d\n"')
            [ -z "$LINE" ] && break
            set -- $LINE
            TYPE="${3:-0}"
            CODE="${4:-0}"
            VAL="${5:-0}"
            if [ "$TYPE" = "3" ] && [ "$CODE" = "53" ]; then
                TX="$VAL"
            elif [ "$TYPE" = "3" ] && [ "$CODE" = "54" ]; then
                TY="$VAL"
            elif [ "$TYPE" = "1" ] && [ "$CODE" = "330" ] && [ "$VAL" = "0" ]; then
                if [ "$TX" -ge 0 ] && [ "$TY" -ge 0 ]; then
                    printf '%s %s %s\n' "$TX" "$TY" "$(date '+%s')" >> "$TOUCH_PIPE"
                fi
                TX=-1
                TY=-1
            fi
        done
    ) &
    TOUCH_READ_PID=$!
fi

# 5. Main UI event loop
LAST_ACTIVITY=$(date '+%s')
LAST_TAP_AT=0
PROCESSED_TAPS=0

adjust_timer() {
    DELTA_MIN="$1"
    TOTAL=$(( REFRESH_HOURS * 60 + REFRESH_MINUTES + DELTA_MIN ))
    [ "$TOTAL" -lt 1 ] && TOTAL=1
    [ "$TOTAL" -gt 10080 ] && TOTAL=10080
    REFRESH_HOURS=$(( TOTAL / 60 ))
    REFRESH_MINUTES=$(( TOTAL % 60 ))
    save_local_overrides
}

flash_feedback() {
    "$EIPS_BIN" 2 39 "$(printf '%-44s' "$1")"
}

handle_messages_tap() {
    X="$1"
    Y="$2"
    log "Messages tap at x=$X y=$Y"

    # Bottom bar (y: 855..960): Mark All Read / Back to Dashboard
    if [ "$Y" -ge 855 ] && [ "$Y" -le 960 ]; then
        if [ "$X" -ge 379 ]; then
            flash_feedback "Returning to Dashboard..."
            CURRENT_VIEW="dashboard"
            draw_dashboard 1 1
            return
        else
            flash_feedback "Marking all read..."
            if kf_curl --connect-timeout 4 --max-time 8 -X POST \
                "${SERVER_URL}/api/notes/mark-all-read" >/dev/null 2>>"$LOG_FILE"; then
                NOTES_CHANGED=1
            fi
            draw_messages_screen 0
            return
        fi
    fi

    # Pagination (y: 770..848)
    if [ "$Y" -ge 770 ] && [ "$Y" -le 848 ]; then
        if [ "$X" -lt 250 ] && [ "$MSG_PAGE" -gt 0 ]; then
            flash_feedback "Previous page..."
            MSG_PAGE=$((MSG_PAGE - 1))
            draw_messages_screen 0
        elif [ "$X" -ge 500 ] && [ "$MSG_PAGE" -lt $((MSG_TOTAL_PAGES - 1)) ]; then
            flash_feedback "Next page..."
            MSG_PAGE=$((MSG_PAGE + 1))
            draw_messages_screen 0
        fi
        return
    fi

    # Message card Mark Read / Unread buttons (rows 0, 1, 2)
    if [ "$X" -ge 480 ]; then
        if [ "$Y" -ge 100 ] && [ "$Y" -le 306 ]; then
            toggle_message_row "$ROW0_ID" "$ROW0_READ"
        elif [ "$Y" -ge 322 ] && [ "$Y" -le 528 ]; then
            toggle_message_row "$ROW1_ID" "$ROW1_READ"
        elif [ "$Y" -ge 544 ] && [ "$Y" -le 750 ]; then
            toggle_message_row "$ROW2_ID" "$ROW2_READ"
        fi
    fi
}

handle_weather_tap() {
    X="$1"
    Y="$2"
    log "Weather tap at x=$X y=$Y"

    # Bottom bar (y: 855..960): Refresh / Back to Dashboard
    if [ "$Y" -ge 855 ] && [ "$Y" -le 960 ]; then
        if [ "$X" -ge 379 ]; then
            flash_feedback "Returning to Dashboard..."
            CURRENT_VIEW="dashboard"
            draw_dashboard 1 0
            return
        else
            flash_feedback "Refreshing 10-day forecast..."
            draw_weather_screen 0 1
            return
        fi
    fi

    # City Switcher Row (y: 775..850) when multiple cities are configured
    if [ "${WEATHER_CITY_COUNT:-1}" -gt 1 ] && [ "$Y" -ge 775 ] && [ "$Y" -le 850 ]; then
        if [ "$X" -lt 260 ]; then
            flash_feedback "Loading previous city..."
            WEATHER_CITY_IDX=$(( (WEATHER_CITY_IDX - 1 + WEATHER_CITY_COUNT) % WEATHER_CITY_COUNT ))
            draw_weather_screen 0 0
        elif [ "$X" -ge 490 ]; then
            flash_feedback "Loading next city..."
            WEATHER_CITY_IDX=$(( (WEATHER_CITY_IDX + 1) % WEATHER_CITY_COUNT ))
            draw_weather_screen 0 0
        fi
    fi
}

handle_tap() {
    X="$1"
    Y="$2"
    if [ "$CURRENT_VIEW" = "messages" ]; then
        handle_messages_tap "$X" "$Y"
        return
    fi
    if [ "$CURRENT_VIEW" = "weather" ]; then
        handle_weather_tap "$X" "$Y"
        return
    fi
    log "Tap at x=$X y=$Y"

    # Weather card (y: 250..375) -> open on-demand 10-day multi-city Weather screen
    if [ "$DW_WEATHER" = "1" ] && [ "$Y" -ge 250 ] && [ "$Y" -le 375 ]; then
        flash_feedback "Loading 10-day weather..."
        CURRENT_VIEW="weather"
        WEATHER_CITY_IDX=0
        draw_weather_screen 1 0
        return
    fi

    # Messages card (y: 385..520) -> open dedicated Messages screen
    if [ "$DW_NOTES" = "1" ] && [ "$Y" -ge 385 ] && [ "$Y" -le 520 ]; then
        flash_feedback "Opening messages..."
        CURRENT_VIEW="messages"
        MSG_PAGE=0
        draw_messages_screen 1
        return
    fi

    # Row 4 (y: 850..960): Sync Now / Back to Photo
    if [ "$Y" -ge 850 ] && [ "$Y" -le 960 ]; then
        if [ "$X" -ge 379 ]; then
            flash_feedback "Returning to Photo..."
            touch "$EXIT_FLAG"
            return
        elif [ "$DW_PHOTO_CONTROLS" = "1" ]; then
            flash_feedback "Syncing with server..."
            SYNC_STATUS="Syncing"
            draw_dashboard 0 1
            if "$BASE_DIR/sync_and_render.sh" --sync-only; then
                SYNC_STATUS="Synced"
            else
                SYNC_STATUS="Offline"
            fi
            load_state
            draw_dashboard 0 1
            return
        fi
    fi

    [ "$DW_PHOTO_CONTROLS" = "1" ] || return

    # Row 1 (y: 535..635): Next Photo / Order Mode
    if [ "$Y" -ge 535 ] && [ "$Y" -le 635 ]; then
        if [ "$X" -lt 379 ]; then
            flash_feedback "Loading next photo..."
            "$BASE_DIR/sync_and_render.sh" --next-photo
            sleep 2
            draw_dashboard 1 0
        else
            flash_feedback "Switching order mode..."
            if [ "$PHOTO_MODE" = "random" ]; then
                PHOTO_MODE="sequential"
            else
                PHOTO_MODE="random"
            fi
            save_local_overrides
            draw_dashboard 0 1
        fi
    # Row 2 (y: 640..740): Orientation / Photo Overlay
    elif [ "$Y" -ge 640 ] && [ "$Y" -le 740 ]; then
        if [ "$X" -lt 379 ]; then
            flash_feedback "Switching orientation..."
            if [ "$ORIENTATION" = "portrait" ]; then
                ORIENTATION="landscape"
            else
                ORIENTATION="portrait"
            fi
            save_local_overrides
            draw_dashboard 0 1
        else
            flash_feedback "Toggling photo overlay..."
            if [ "$SHOW_PHOTO_OVERLAY" = "1" ]; then
                SHOW_PHOTO_OVERLAY=0
            else
                SHOW_PHOTO_OVERLAY=1
            fi
            save_local_overrides
            draw_dashboard 0 1
        fi
    # Row 3 (y: 745..845): Refresh Timer HH:MM (-1h, +1h, -15m, +15m)
    elif [ "$Y" -ge 745 ] && [ "$Y" -le 845 ]; then
        if [ "$X" -lt 150 ]; then
            flash_feedback "Timer -1h..."
            adjust_timer -60
            draw_dashboard 0 1
        elif [ "$X" -lt 275 ]; then
            flash_feedback "Timer +1h..."
            adjust_timer 60
            draw_dashboard 0 1
        elif [ "$X" -ge 485 ] && [ "$X" -lt 608 ]; then
            flash_feedback "Timer -15m..."
            adjust_timer -15
            draw_dashboard 0 1
        elif [ "$X" -ge 608 ]; then
            flash_feedback "Timer +15m..."
            adjust_timer 15
            draw_dashboard 0 1
        fi
    fi
}

while true; do
    if [ -f "$EXIT_FLAG" ]; then
        cleanup_and_return_to_photo
    fi

    if [ -f "$SYNC_DONE_FLAG" ]; then
        SYNC_STATUS=$(cat "$SYNC_DONE_FLAG")
        rm -f "$SYNC_DONE_FLAG"
        load_state
        if [ "$CURRENT_VIEW" = "dashboard" ]; then
            draw_dashboard 0 1
        fi
    fi

    TOTAL_TAPS=$(wc -l < "$TOUCH_PIPE" | tr -d ' ')
    if [ "$TOTAL_TAPS" -gt "$PROCESSED_TAPS" ]; then
        # Read latest tap and discard any duplicate queued taps from the same press
        COORD=$(sed -n "${TOTAL_TAPS}p" "$TOUCH_PIPE")
        PROCESSED_TAPS="$TOTAL_TAPS"
        set -- $COORD
        if [ $# -ge 2 ]; then
            NOW_TAP=$(date '+%s')
            if [ $((NOW_TAP - LAST_TAP_AT)) -ge 1 ]; then
                LAST_TAP_AT="$NOW_TAP"
                LAST_ACTIVITY="$NOW_TAP"
                handle_tap "$1" "$2"
                # Flush any events that arrived while redrawing
                PROCESSED_TAPS=$(wc -l < "$TOUCH_PIPE" | tr -d ' ')
            fi
        fi
        continue
    fi

    NOW_SEC=$(date '+%s')
    if [ $((NOW_SEC - LAST_ACTIVITY)) -ge "$IDLE_SLEEP_SECONDS" ]; then
        log "Idle timeout (${IDLE_SLEEP_SECONDS}s) reached"
        cleanup_and_return_to_photo
    fi

    usleep 100000 2>/dev/null || sleep 1
done
