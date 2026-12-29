#!/bin/sh
# Kindle Paperwhite 2 (5.10.1.1) — Incremental Sync, Config Push & E-Ink Renderer
# Pure POSIX sh (BusyBox v1.17.1 safe: no python3, jq, grep -E, or grep -x).
#
# Modes:
#   (default)        Push dirty local config -> sync manifest & changed PNGs -> pick next photo -> render
#   --sync-only      Push dirty local config -> sync manifest & changed PNGs (does not draw to screen)
#   --render-current Render the currently selected photo + overlay from local cache (offline/instant)
#   --next-photo     Advance to next cached photo and render immediately (offline/instant)
#   --push-config    Push local config overrides to PATCH /api/config if dirty

set -u

MODE="${1:-full}"

BASE_DIR="/mnt/us/kindleframe"
CACHE_DIR="$BASE_DIR/cache"
STATE_DIR="$BASE_DIR/state"
CONFIG_FILE="$BASE_DIR/config.env"
SYNC_FILE="$STATE_DIR/last_sync.txt"
TMP_SYNC="$STATE_DIR/sync.tmp"
LOCAL_OVERRIDES="$STATE_DIR/local_overrides.env"
LOCAL_DIRTY="$STATE_DIR/local_dirty"
LAST_PHOTO_FILE="$STATE_DIR/last_photo_id"
SEQ_INDEX_FILE="$STATE_DIR/seq_index"
PRIORITY_QUEUE="$STATE_DIR/priority_queue"
ROTATION_BAG="$STATE_DIR/rotation_bag"
LAST_SYNC_AT_FILE="$STATE_DIR/last_sync_at"
LOG_FILE="$BASE_DIR/kindleframe.log"

mkdir -p "$CACHE_DIR" "$STATE_DIR"

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG_FILE"
}

# Defaults
SERVER_URL="http://10.0.0.100:8080"
KINDLE_TOKEN=""
CURL_TIMEOUT=15
CURL_BIN="/usr/bin/curl"
CURL_EXTRA_ARGS=""

if [ -f "$CONFIG_FILE" ]; then
    # shellcheck disable=SC1090
    . "$CONFIG_FILE"
fi

# Prefer bundled modern static ARMv7/armel curl + fresh CA bundle when installed (for Vercel HTTPS)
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

# Locate fbink if available, otherwise fall back to stock /usr/sbin/eips
FBINK_BIN=""
for candidate in \
    "$(command -v fbink 2>/dev/null || true)" \
    "/mnt/us/usbnet/bin/fbink" \
    "/mnt/us/libkh/bin/fbink" \
    "/usr/bin/fbink" \
    "/var/local/kmc/bin/fbink"
do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
        FBINK_BIN="$candidate"
        break
    fi
done

EIPS_BIN="/usr/sbin/eips"

push_local_config() {
    [ -f "$LOCAL_DIRTY" ] || return 0
    [ -f "$LOCAL_OVERRIDES" ] || return 0

    # shellcheck disable=SC1090
    . "$LOCAL_OVERRIDES"

    OV_BOOL="false"
    [ "${SHOW_PHOTO_OVERLAY:-1}" = "1" ] && OV_BOOL="true"

    PAYLOAD=$(printf '{"configUpdatedAt":"%s","orientation":"%s","photoMode":"%s","showPhotoOverlay":%s,"refreshTimer":{"hours":%s,"minutes":%s}}' \
        "${CONFIG_UPDATED_AT:-$(date -u '+%Y-%m-%dT%H:%M:%SZ')}" \
        "${ORIENTATION:-portrait}" \
        "${PHOTO_MODE:-random}" \
        "$OV_BOOL" \
        "${REFRESH_HOURS:-2}" \
        "${REFRESH_MINUTES:-0}")

    log "Pushing local config edits to $SERVER_URL/api/config"
    if kf_curl --connect-timeout "$CURL_TIMEOUT" --max-time "$CURL_TIMEOUT" \
        -X PATCH -H "Content-Type: application/json" -d "$PAYLOAD" \
        "$SERVER_URL/api/config" >/dev/null 2>>"$LOG_FILE"; then
        rm -f "$LOCAL_DIRTY" "$LOCAL_OVERRIDES"
        log "Local config reconciled with server"
        return 0
    else
        log "Failed to push local config (will retry next sync)"
        return 1
    fi
}

if [ "$MODE" = "--push-config" ]; then
    push_local_config
    exit $?
fi

ONLINE=0
if [ "$MODE" = "full" ] || [ "$MODE" = "--sync-only" ]; then
    push_local_config || true

    log "Fetching sync manifest from $SERVER_URL/api/kindle/sync.txt"
    if kf_curl --connect-timeout "$CURL_TIMEOUT" --max-time "$CURL_TIMEOUT" \
        "$SERVER_URL/api/kindle/sync.txt" -o "$TMP_SYNC" 2>>"$LOG_FILE"; then
        mv "$TMP_SYNC" "$SYNC_FILE"
        date '+%H:%M' > "$LAST_SYNC_AT_FILE"
        ONLINE=1
        log "Sync manifest fetched successfully"
    else
        rm -f "$TMP_SYNC"
        ONLINE=0
        log "Offline or server unreachable; falling back to cached state"
    fi
fi

if [ ! -f "$SYNC_FILE" ]; then
    log "ERROR: No sync manifest available yet"
    if [ "$MODE" != "--sync-only" ]; then
        if [ -n "$FBINK_BIN" ]; then
            "$FBINK_BIN" -c -f -m -y 10 "Kindle Frame: cannot reach $SERVER_URL"
        else
            "$EIPS_BIN" -f -c
            "$EIPS_BIN" 2 10 "Kindle Frame: cannot reach $SERVER_URL"
        fi
    fi
    exit 1
fi

# Parse KV config & photo list safely (tab-delimited, no eval)
REFRESH_SECONDS=7200
REFRESH_HOURS=2
REFRESH_MINUTES=0
PHOTO_MODE="random"
ORIENTATION="portrait"
SHOW_PHOTO_OVERLAY=1
OV_NOTES=1
OV_WEATHER=1
OV_DATE=1
HAS_OVERLAY=0
OVERLAY_X=0
OVERLAY_Y=950
OVERLAY_PNG="$CACHE_DIR/overlay.png"
HAS_NOTE_CARD=0
NOTE_CARD_X=36
NOTE_CARD_Y=416
NOTE_CARD_PNG="$CACHE_DIR/note_card.png"
TEMP_UNIT="F"
WEATHER_TEMP=""
WEATHER_HIGH=""
WEATHER_LOW=""
WEATHER_CONDITION=""
NOTE_TEXT=""
NOTE_AUTHOR=""
NOTE_CREATED_AT=""

PHOTO_LIST="$STATE_DIR/photos.tsv"
KEEP_LIST="$STATE_DIR/keep_files.txt"
: > "$PHOTO_LIST"
: > "$KEEP_LIST"

TAB=$(printf '\t')
while IFS="$TAB" read -r rec f1 f2 f3 f4 f5 f6 f7; do
    case "$rec" in
        KV)
            case "$f1" in
                REFRESH_SECONDS) REFRESH_SECONDS="$f2" ;;
                REFRESH_HOURS) REFRESH_HOURS="$f2" ;;
                REFRESH_MINUTES) REFRESH_MINUTES="$f2" ;;
                PHOTO_MODE) PHOTO_MODE="$f2" ;;
                ORIENTATION) ORIENTATION="$f2" ;;
                SHOW_PHOTO_OVERLAY) SHOW_PHOTO_OVERLAY="$f2" ;;
                OV_NOTES) OV_NOTES="$f2" ;;
                OV_WEATHER) OV_WEATHER="$f2" ;;
                OV_DATE) OV_DATE="$f2" ;;
                HAS_OVERLAY) HAS_OVERLAY="$f2" ;;
                OVERLAY_X) OVERLAY_X="$f2" ;;
                OVERLAY_Y) OVERLAY_Y="$f2" ;;
                HAS_NOTE_CARD) HAS_NOTE_CARD="$f2" ;;
                NOTE_CARD_X) NOTE_CARD_X="$f2" ;;
                NOTE_CARD_Y) NOTE_CARD_Y="$f2" ;;
                TEMP_UNIT) TEMP_UNIT="$f2" ;;
                WEATHER_TEMP) WEATHER_TEMP="$f2" ;;
                WEATHER_HIGH) WEATHER_HIGH="$f2" ;;
                WEATHER_LOW) WEATHER_LOW="$f2" ;;
                WEATHER_CONDITION) WEATHER_CONDITION="$f2" ;;
                NOTE_TEXT) NOTE_TEXT="$f2" ;;
                NOTE_AUTHOR) NOTE_AUTHOR="$f2" ;;
                NOTE_CREATED_AT) NOTE_CREATED_AT="$f2" ;;
            esac
            ;;
        PHOTO)
            printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$f1" "$f2" "$f3" "${f4:-}" "${f5:-}" "${f6:-}" "${f7:-0}" >> "$PHOTO_LIST"
            ;;
    esac
done < "$SYNC_FILE"

# Apply any unsynced local overrides from the Dashboard
if [ -f "$LOCAL_DIRTY" ] && [ -f "$LOCAL_OVERRIDES" ]; then
    # shellcheck disable=SC1090
    . "$LOCAL_OVERRIDES"
    REFRESH_SECONDS=$(( (REFRESH_HOURS * 60 + REFRESH_MINUTES) * 60 ))
fi

printf '%s\n' "$REFRESH_SECONDS" > "$STATE_DIR/refresh_seconds"

# Incremental checksum cache sync (only when online — 1 PNG per photo)
if [ "$ONLINE" -eq 1 ]; then
    while IFS="$TAB" read -r pid sha img_url _h _x _y is_guest; do
        [ -z "$pid" ] && continue
        short_sha=$(printf '%s' "$sha" | cut -c1-12)
        c_file="${pid}_${short_sha}.png"
        printf '%s\n' "$c_file" >> "$KEEP_LIST"

        if [ ! -s "$CACHE_DIR/$c_file" ]; then
            log "Downloading $c_file (guest=${is_guest:-0})"
            if kf_curl --connect-timeout "$CURL_TIMEOUT" --max-time 60 \
                "${SERVER_URL}${img_url}" -o "$CACHE_DIR/$c_file.tmp"; then
                mv "$CACHE_DIR/$c_file.tmp" "$CACHE_DIR/$c_file"
                # Newly arrived guest photos jump to the front of the priority queue!
                if [ "${is_guest:-0}" = "1" ]; then
                    touch "$PRIORITY_QUEUE"
                    if ! grep -Fq "$pid" "$PRIORITY_QUEUE"; then
                        printf '%s\n' "$pid" >> "$PRIORITY_QUEUE"
                        log "Queued new guest photo $pid for priority display"
                    fi
                fi
            else
                rm -f "$CACHE_DIR/$c_file.tmp"
            fi
        fi
    done < "$PHOTO_LIST"

    for f in "$CACHE_DIR"/*.png; do
        [ -e "$f" ] || continue
        base=$(basename "$f")
        [ "$base" = "dashboard.png" ] && continue
        [ "$base" = "messages.png" ] && continue
        [ "$base" = "weather.png" ] && continue
        [ "$base" = "overlay.png" ] && continue
        [ "$base" = "note_card.png" ] && continue
        if ! grep -Fq "$base" "$KEEP_LIST"; then
            log "Pruning removed cached image $base"
            rm -f "$f"
        fi
    done

    # Fetch fresh floating overlay card PNG (~5 KB) if overlay is enabled
    if [ "$SHOW_PHOTO_OVERLAY" = "1" ] && [ "$HAS_OVERLAY" = "1" ]; then
        OV_URL="${SERVER_URL}/api/kindle/overlay.png?orientation=${ORIENTATION}&showPhotoOverlay=1"
        if kf_curl --connect-timeout "$CURL_TIMEOUT" --max-time 15 \
            "$OV_URL" -o "${OVERLAY_PNG}.tmp" 2>>"$LOG_FILE"; then
            if [ -s "${OVERLAY_PNG}.tmp" ]; then
                mv "${OVERLAY_PNG}.tmp" "$OVERLAY_PNG"
            else
                rm -f "${OVERLAY_PNG}.tmp" "$OVERLAY_PNG"
            fi
        else
            rm -f "${OVERLAY_PNG}.tmp"
        fi
    else
        rm -f "$OVERLAY_PNG"
    fi
    # Fetch fresh centered unread message card PNG (~6 KB) if unread note is active
    if [ "$SHOW_PHOTO_OVERLAY" = "1" ] && [ "$HAS_NOTE_CARD" = "1" ]; then
        NC_URL="${SERVER_URL}/api/kindle/note_card.png?orientation=${ORIENTATION}&showPhotoOverlay=1"
        if kf_curl --connect-timeout "$CURL_TIMEOUT" --max-time 15 \
            "$NC_URL" -o "${NOTE_CARD_PNG}.tmp" 2>>"$LOG_FILE"; then
            if [ -s "${NOTE_CARD_PNG}.tmp" ]; then
                mv "${NOTE_CARD_PNG}.tmp" "$NOTE_CARD_PNG"
            else
                rm -f "${NOTE_CARD_PNG}.tmp" "$NOTE_CARD_PNG"
            fi
        else
            rm -f "${NOTE_CARD_PNG}.tmp"
        fi
    else
        rm -f "$NOTE_CARD_PNG"
    fi
fi

if [ "$MODE" = "--sync-only" ]; then
    log "Sync-only complete"
    exit 0
fi

# Pick photo
PHOTO_COUNT=$(wc -l < "$PHOTO_LIST" | tr -d ' ')
if [ "$PHOTO_COUNT" -eq 0 ]; then
    log "No photos in manifest"
    if [ -n "$FBINK_BIN" ]; then
        "$FBINK_BIN" -c -f -m -y 10 "Kindle Frame: upload photos at $SERVER_URL"
    else
        "$EIPS_BIN" -f -c
        "$EIPS_BIN" 2 10 "Kindle Frame: upload photos at $SERVER_URL"
    fi
    exit 0
fi

LAST_ID=""
[ -f "$LAST_PHOTO_FILE" ] && LAST_ID=$(cat "$LAST_PHOTO_FILE")

SEL_ROW=""
if [ "$MODE" = "--render-current" ] && [ -n "$LAST_ID" ]; then
    SEL_ROW=$(grep -F "${LAST_ID}${TAB}" "$PHOTO_LIST" | head -n 1)
fi

# Priority queue for newly uploaded 3rd-party guest photos (pops FIFO without disturbing normal order)
if [ -z "$SEL_ROW" ] && [ -s "$PRIORITY_QUEUE" ]; then
    while [ -s "$PRIORITY_QUEUE" ]; do
        PQ_ID=$(head -n 1 "$PRIORITY_QUEUE")
        sed -n '2,$p' "$PRIORITY_QUEUE" > "${PRIORITY_QUEUE}.tmp" && mv "${PRIORITY_QUEUE}.tmp" "$PRIORITY_QUEUE"
        [ -z "$PQ_ID" ] && continue
        CAND_ROW=$(grep -F "${PQ_ID}${TAB}" "$PHOTO_LIST" | head -n 1)
        if [ -n "$CAND_ROW" ]; then
            SEL_ROW="$CAND_ROW"
            log "Selected priority guest photo $PQ_ID"
            break
        fi
    done
fi

if [ -z "$SEL_ROW" ]; then
    SELECTED_LINE=1
    if [ "$PHOTO_MODE" = "sequential" ]; then
        IDX=0
        [ -f "$SEQ_INDEX_FILE" ] && IDX=$(cat "$SEQ_INDEX_FILE")
        IDX=$(( (IDX % PHOTO_COUNT) + 1 ))
        printf '%s\n' "$IDX" > "$SEQ_INDEX_FILE"
        SELECTED_LINE="$IDX"
        SEL_ROW=$(sed -n "${SELECTED_LINE}p" "$PHOTO_LIST")
    else
        # --- Shuffle-bag rotation -------------------------------------------
        # Instead of a memoryless random pick (which lets the same photo repeat
        # twice in a row while others go unseen for weeks), keep a "bag" of all
        # current photo IDs, shuffle it once, and pop one per cycle. Stale IDs
        # (photos removed from the manifest since last cycle) are dropped and
        # newly uploaded photos are mixed in without re-adding photos already
        # shown during the current cycle (tracked in rotation_seen).
        PICKED_ID=""
        BAG_TMP="$STATE_DIR/rotation_bag.filter"
        SEEN_FILE="$STATE_DIR/rotation_seen"
        SHUF_TMP="$STATE_DIR/rotation_bag.shuf"

        # Rebuild the working list: kept bag entries (still in the manifest)
        # first, then newly added photo IDs not shown yet this cycle.
        touch "$ROTATION_BAG" "$SEEN_FILE"
        awk -F'\t' -v pl="$PHOTO_LIST" -v bg="$ROTATION_BAG" -v sn="$SEEN_FILE" '
            FILENAME==pl { valid[$1]=1; n++; order[n]=$1; next }
            FILENAME==bg { if (($1 in valid) && !($1 in kept)) { kept[$1]=1; korder[++m]=$1 } next }
            FILENAME==sn { seen[$1]=1; next }
            END {
                t=0
                for (i=1; i<=m; i++) ids[++t]=korder[i]
                for (i=1; i<=n; i++) { k=order[i]; if (!(k in kept) && !(k in seen)) ids[++t]=k }
                # If new photos were mixed in, shuffle the combined list so they
                # land at spread-out positions instead of queuing at the end
                if (t > m && t > 1) {
                    srand()
                    for (i=t; i>1; i--) { j=int(rand()*i)+1; x=ids[i]; ids[i]=ids[j]; ids[j]=x }
                }
                for (i=1; i<=t; i++) print ids[i]
            }' "$PHOTO_LIST" "$ROTATION_BAG" "$SEEN_FILE" > "$BAG_TMP" 2>/dev/null || : > "$BAG_TMP"
        BAG_LEFT=$(wc -l < "$BAG_TMP" | tr -d ' ')

        if [ "$BAG_LEFT" -gt 0 ]; then
            PICKED_ID=$(head -n 1 "$BAG_TMP")
            SKIP=1
            if [ "$PICKED_ID" = "$LAST_ID" ]; then
                if [ "$BAG_LEFT" -gt 1 ]; then
                    PICKED_ID=$(sed -n '2p' "$BAG_TMP")
                    SKIP=2
                elif [ "$PHOTO_COUNT" -gt 1 ]; then
                    # Only bag entry left is the previous photo but more photos
                    # exist -> ignore the bag and reshuffle fresh.
                    PICKED_ID=""
                fi
            fi
            if [ -n "$PICKED_ID" ]; then
                sed -n "$((SKIP + 1)),\$p" "$BAG_TMP" > "${BAG_TMP}.rest" && mv "${BAG_TMP}.rest" "$ROTATION_BAG"
            fi
        fi

        if [ -z "$PICKED_ID" ]; then
            # Bag empty/exhausted: reshuffle all current photo IDs (Fisher-Yates,
            # single awk pass: head goes to a temp file, the rest straight into
            # the bag). Seed mixes wall-clock time with urandom entropy so two
            # reshuffles in the same second don't match. PW2 BusyBox has no od,
            # only hexdump; the 16-bit value keeps 32-bit shell math safe.
            SEED=$(date '+%s')
            ENTROPY=$(/usr/bin/hexdump -n 2 -e '1/2 "%u"' /dev/urandom 2>/dev/null | awk 'END{print $NF}')
            SEED=$(( (SEED + ${ENTROPY:-0}) % 2147483647 ))
            cut -f1 "$PHOTO_LIST" > "$STATE_DIR/rotation_ids.tmp"
            awk -v s="$SEED" -v last="$LAST_ID" -v pickf="$SHUF_TMP" -v bagf="$ROTATION_BAG" '
                BEGIN { srand(s); n=0 }
                { n++; ids[n]=$1 }
                END {
                    for (i=n; i>1; i--) { j=int(rand()*i)+1; t=ids[i]; ids[i]=ids[j]; ids[j]=t }
                    # Never hand back the previously shown photo right after a reshuffle
                    if (n > 1 && last != "" && ids[1] == last) {
                        j = 2 + int(rand() * (n - 1))
                        t=ids[1]; ids[1]=ids[j]; ids[j]=t
                    }
                    print ids[1] > pickf
                    for (i=2; i<=n; i++) print ids[i] > bagf
                    close(pickf); close(bagf)
                }' "$STATE_DIR/rotation_ids.tmp"
            PICKED_ID=$(cat "$SHUF_TMP" 2>/dev/null)
            rm -f "$SHUF_TMP" "$STATE_DIR/rotation_ids.tmp"
            if [ -n "$PICKED_ID" ]; then
                : > "$SEEN_FILE"
                log "Reshuffled rotation bag ($PHOTO_COUNT photos)"
            fi
        fi
        rm -f "$BAG_TMP"

        if [ -n "$PICKED_ID" ]; then
            SEL_ROW=$(grep -F "${PICKED_ID}${TAB}" "$PHOTO_LIST" | head -n 1)
            if [ -n "$SEL_ROW" ]; then
                printf '%s\n' "$PICKED_ID" >> "$SEEN_FILE"
                BAG_NOW=$(wc -l < "$ROTATION_BAG" 2>/dev/null | tr -d ' ')
                log "Selected photo $PICKED_ID (rotation bag, ${BAG_NOW:-0} left)"
            fi
        fi

        # Fallback: legacy memoryless random pick if the bag logic failed
        if [ -z "$SEL_ROW" ]; then
            SELECTED_LINE=1
            SEED=$(date '+%s')
            ATTEMPTS=0
            while [ "$ATTEMPTS" -lt 6 ]; do
                RAND_NUM=$(awk -v s="$((SEED + ATTEMPTS * 31))" -v n="$PHOTO_COUNT" 'BEGIN{srand(s); print int(rand()*n)+1}')
                CAND_ID=$(sed -n "${RAND_NUM}p" "$PHOTO_LIST" | cut -f1)
                SELECTED_LINE="$RAND_NUM"
                if [ "$PHOTO_COUNT" -le 1 ] || [ "$CAND_ID" != "$LAST_ID" ]; then
                    break
                fi
                ATTEMPTS=$((ATTEMPTS + 1))
            done
            SEL_ROW=$(sed -n "${SELECTED_LINE}p" "$PHOTO_LIST")
            log "Rotation bag unavailable; used legacy random pick"
        fi
    fi
fi

SEL_ID=$(printf '%s' "$SEL_ROW" | cut -f1)
SEL_SHA=$(printf '%s' "$SEL_ROW" | cut -f2 | cut -c1-12)
SEL_HAS_OV=$(printf '%s' "$SEL_ROW" | cut -f4)
SEL_OV_X=$(printf '%s' "$SEL_ROW" | cut -f5)
SEL_OV_Y=$(printf '%s' "$SEL_ROW" | cut -f6)
[ -n "$SEL_HAS_OV" ] && HAS_OVERLAY="$SEL_HAS_OV"
[ -n "$SEL_OV_X" ] && OVERLAY_X="$SEL_OV_X"
[ -n "$SEL_OV_Y" ] && OVERLAY_Y="$SEL_OV_Y"
printf '%s\n' "$SEL_ID" > "$LAST_PHOTO_FILE"

# Fetch photo-specific bottom bar (includes this photo's caption if set)
if [ "$SHOW_PHOTO_OVERLAY" = "1" ] && [ "$HAS_OVERLAY" = "1" ]; then
    OV_URL="${SERVER_URL}/api/kindle/overlay.png?orientation=${ORIENTATION}&showPhotoOverlay=1&photoId=${SEL_ID}"
    if kf_curl --connect-timeout 4 --max-time 10 \
        "$OV_URL" -o "${OVERLAY_PNG}.tmp" 2>>"$LOG_FILE"; then
        if [ -s "${OVERLAY_PNG}.tmp" ]; then
            mv "${OVERLAY_PNG}.tmp" "$OVERLAY_PNG"
        else
            rm -f "${OVERLAY_PNG}.tmp"
        fi
    else
        rm -f "${OVERLAY_PNG}.tmp"
    fi
fi

IMG_PATH="$CACHE_DIR/${SEL_ID}_${SEL_SHA}.png"

if [ ! -s "$IMG_PATH" ]; then
    log "ERROR: Selected image missing in cache: $IMG_PATH"
    exit 1
fi

# Render photo to E-Ink framebuffer (double clear flash to fully erase dark-photo ghosting)
log "Rendering $IMG_PATH (mode=$MODE, orientation=$ORIENTATION)"
if [ -n "$FBINK_BIN" ]; then
    "$FBINK_BIN" -c -f -g "file=$IMG_PATH,w=0,h=0"
else
    "$EIPS_BIN" -f -c
    sleep 1
    "$EIPS_BIN" -f -c
    sleep 1
    "$EIPS_BIN" -f -g "$IMG_PATH"
fi

# Optional configurable Photo Overlay (bottom Date/Weather bar + centered unread message card)
if [ "$SHOW_PHOTO_OVERLAY" = "1" ]; then
    if [ "$HAS_OVERLAY" = "1" ] && [ -s "$OVERLAY_PNG" ]; then
        log "Stamping bottom overlay $OVERLAY_PNG at x=$OVERLAY_X y=$OVERLAY_Y"
        sleep 1
        if [ -n "$FBINK_BIN" ]; then
            "$FBINK_BIN" -g "file=$OVERLAY_PNG,x=$OVERLAY_X,y=$OVERLAY_Y"
        else
            "$EIPS_BIN" -g "$OVERLAY_PNG" -x "$OVERLAY_X" -y "$OVERLAY_Y"
        fi
    fi
    if [ "$HAS_NOTE_CARD" = "1" ] && [ -s "$NOTE_CARD_PNG" ]; then
        log "Stamping centered note card $NOTE_CARD_PNG at x=$NOTE_CARD_X y=$NOTE_CARD_Y"
        sleep 1
        if [ -n "$FBINK_BIN" ]; then
            "$FBINK_BIN" -g "file=$NOTE_CARD_PNG,x=$NOTE_CARD_X,y=$NOTE_CARD_Y"
        else
            "$EIPS_BIN" -g "$NOTE_CARD_PNG" -x "$NOTE_CARD_X" -y "$NOTE_CARD_Y"
        fi
    fi
fi

log "Render complete"
