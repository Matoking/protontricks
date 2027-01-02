#!/bin/bash
# Helper script
set -o errexit

function log_debug () {
    if [[ "$PROTONTRICKS_LOG_LEVEL" != "DEBUG" ]]; then
        return
    fi

    log "$@"
}

function log_info () {
    if [[ "$PROTONTRICKS_LOG_LEVEL" = "WARNING" ]]; then
        return
    fi

    log "$@"
}

function log_warning () {
    if [[ "$PROTONTRICKS_LOG_LEVEL" = "INFO" || "$PROTONTRICKS_LOG_LEVEL" = "WARNING" ]]; then
        return
    fi

    log "$@"
}

function log () {
    >&2 echo "protontricks - $(basename "$0") $$: $*"
}

function normalize_path () {
    local path="$1"
    while [[ "$path" != "/" && "$path" == */ ]]; do
        path="${path%/}"
    done
    printf '%s' "$path"
}

BLACKLISTED_ROOT_DIRS=(
    /bin /dev /lib /lib64 /proc /run /sys /var /usr
)

ADDITIONAL_MOUNT_DIRS=(
    /run/media "$PROTON_PATH" "$WINEPREFIX" "$STEAM_RUNTIME_PATH"
    "$STEAM_APP_PATH"
)

mount_dirs=()

# Add any root directories that are not blacklisted
for dir in /* ; do
    if [[ ! -d "$dir" ]]; then
        continue
    fi
    is_blacklisted=false
    for blacklisted_dir in "${BLACKLISTED_ROOT_DIRS[@]}"; do
        if [[ "$dir" = "$blacklisted_dir" ]]; then
            is_blacklisted=true
            break
        fi
    done
    if [[ "$is_blacklisted" = true ]]; then
        continue
    fi
    mount_dirs+=("$dir")
done

# Add additional mount directories, including the Wine prefix and Proton
# installation directory
for dir in "${ADDITIONAL_MOUNT_DIRS[@]}"; do
    # Skip empty or relative paths. Non-Steam shortcuts don't have an
    # install directory, which leaves STEAM_APP_PATH empty. Passing an
    # empty --filesystem argument causes pressure-vessel to reject it.
    if [[ -z "$dir" || "$dir" != /* ]]; then
        continue
    fi

    if [[ ! -d "$dir" ]]; then
        continue
    fi

    normalized_dir=$(normalize_path "$dir")
    already_mounted=false
    # Check if the additional mount directory is already covered by one
    # of the existing root directories.
    # Most of the time this is the case, but if the user has placed the Proton
    # installation or prefix inside a blacklisted directory (eg. '/lib'),
    # we'll want to ensure it's mounted even if we're not mounting the entire
    # root directory.
    for mount_dir in "${mount_dirs[@]}"; do
        normalized_mount_dir=$(normalize_path "$mount_dir")
        if [[ "$normalized_mount_dir" = "/" \
              || "$normalized_dir" = "$normalized_mount_dir" \
              || "$normalized_dir" == "${normalized_mount_dir}/"* ]]; then
            # This directory is already covered by one of the existing mount
            # points
            already_mounted=true
            break
        fi
    done

    if [[ "$already_mounted" = false ]]; then
        mount_dirs+=("$normalized_dir")
    fi
done

mount_params=()

for mount in "${mount_dirs[@]}"; do
    mount_params+=(--filesystem "${mount}")
done

log_info "Following directories will be mounted inside container: ${mount_dirs[*]}"
log_info "Using temporary directory: $PROTONTRICKS_TEMP_PATH"

# Protontricks will listen to this file descriptor. Once it's closed,
# the launcher has finished starting up.
status_fd="$1"

exec "$STEAM_RUNTIME_PATH"/run --share-pid --launcher --pass-fd "$status_fd" \
"${mount_params[@]}" -- \
--info-fd "$status_fd" --bus-name="com.github.Matoking.protontricks.App${STEAM_APPID}_${PROTONTRICKS_SESSION_ID}"
