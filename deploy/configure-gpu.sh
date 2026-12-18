#!/usr/bin/env bash
# Run once from the deployment directory after importing the selected images.
# This only selects the Compose configuration; it never starts business services.
set -euo pipefail

mode=${1:-auto}
if [[ $# -gt 1 || ! $mode =~ ^(auto|cdi|legacy)$ ]]; then
    echo "Usage: bash configure-gpu.sh [auto|cdi|legacy]" >&2
    exit 2
fi
fail() { echo "$*" >&2; exit 1; }
if [[ -f compose.yml && -f compose.cdi.yml ]]; then
    base=compose.yml
    cdi=compose.cdi.yml
elif [[ -f docker-compose.yml && -f ../deploy/compose.cdi.yml ]]; then
    base=docker-compose.yml
    cdi=../deploy/compose.cdi.yml
else
    fail "Run from the release directory or VERSE/."
fi
[[ -f .env && ! -L .env ]] || fail "Create and configure the local .env first."
[[ -z ${COMPOSE_FILE:-} ]] || fail "Unset the shell COMPOSE_FILE override; use the instance .env."

# Ask Compose to resolve just its file selection; do not source or print .env.
compose=(docker compose --env-file .env)
selection=$("${compose[@]}" -f "$base" config --environment | awk '/^COMPOSE_FILE=/{sub(/^COMPOSE_FILE=/,""); print}')
separator=$("${compose[@]}" -f "$base" config --environment | awk '/^COMPOSE_PATH_SEPARATOR=/{sub(/^COMPOSE_PATH_SEPARATOR=/,""); print}')
separator=${separator:-:}
[[ ${#separator} -eq 1 ]] || fail "Invalid COMPOSE_PATH_SEPARATOR."
IFS="$separator" read -r -a current <<< "${selection:-$base}"
files=()
legacy_args=()
for file in "${current[@]}"; do
    [[ -f $file ]] || fail "Compose file not found: $file"
    if [[ $(realpath "$file") == "$(realpath "$cdi")" ]]; then
        continue
    fi
    files+=("$file")
    legacy_args+=(-f "$file")
done
[[ ${#files[@]} -gt 0 && $(realpath "${files[0]}") == "$(realpath "$base")" ]] ||
    fail "COMPOSE_FILE must start with $base."

# The release already includes a Python/CUDA-capable image for this probe.
# Select it from the resolved project, not from a hard-coded release version.
images=$("${compose[@]}" "${legacy_args[@]}" config --images worker-tarpass)
mapfile -t candidates < <(printf '%s\n' "$images" | grep ':tarpass-' | sort -u)
[[ ${#candidates[@]} == 1 ]] || fail "Cannot identify the local GPU probe image."
image=${candidates[0]}
docker image inspect "$image" >/dev/null 2>&1 || fail "Import the matching local images before selecting GPU mode."

host_smi=$(command -v nvidia-smi || true)
if [[ -z $host_smi && -x /usr/lib/wsl/lib/nvidia-smi ]]; then
    host_smi=/usr/lib/wsl/lib/nvidia-smi
fi
if [[ -n $host_smi ]]; then
    timeout 8s "$host_smi" -L || fail "Host GPU check failed; repair the driver before deployment."
else
    echo "Host nvidia-smi not found; checking GPU access inside a local container."
fi

probe_code=$(cat <<'PY'
import ctypes as c
cuda = c.CDLL("libcuda.so.1")
def check(name, *args):
    code = getattr(cuda, name)(*args)
    if code:
        error = c.c_char_p()
        cuda.cuGetErrorName(code, c.byref(error))
        raise RuntimeError(f"{name}: {error.value.decode() if error.value else code}")
device, context = c.c_int(), c.c_void_p()
ptr, value = c.c_uint64(), c.c_uint32()
check("cuInit", 0)
check("cuDeviceGet", c.byref(device), 0)
check("cuCtxCreate_v2", c.byref(context), 0, device)
try:
    check("cuMemAlloc_v2", c.byref(ptr), c.c_size_t(4))
    try:
        check("cuMemsetD32_v2", ptr, c.c_uint(7), c.c_size_t(1))
        check("cuMemcpyDtoH_v2", c.byref(value), ptr, c.c_size_t(4))
        assert value.value == 7, "CUDA readback mismatch"
    finally:
        check("cuMemFree_v2", ptr)
finally:
    check("cuCtxDestroy_v2", context)
print("CUDA_OK")
PY
)
probe_dir=$(mktemp -d)
probe_project=genova-gpu-probe-$(basename "$probe_dir" | tr '[:upper:]_' '[:lower:]-' | tr -cd 'a-z0-9-')
probe_compose=(docker compose --env-file /dev/null -p "$probe_project" -f "$probe_dir/compose.yml")
env_temp=
cleanup_probe() {
    # Only this randomly named, isolated probe project; never business containers.
    local ids
    local -a ids_array
    ids=$(docker ps -aq --filter "label=com.docker.compose.project=$probe_project") || return 1
    if [[ -n $ids ]]; then
        mapfile -t ids_array <<< "$ids"
        docker rm -fv "${ids_array[@]}" >/dev/null || return 1
    fi
}
cleanup() {
    cleanup_probe || true
    rm -rf -- "$probe_dir"
    if [[ -n $env_temp ]]; then rm -f -- "$env_temp"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

probe() {
    local candidate=$1 output
    local args=("${legacy_args[@]}")
    if [[ $candidate == cdi ]]; then args+=(-f "$cdi"); fi
    echo "Testing GPU mode: $candidate"
    "${compose[@]}" "${args[@]}" config --quiet || return 1
    {
        printf 'services:\n  probe:\n    image: "%s"\n    pull_policy: never\n    network_mode: none\n' "$image"
        if [[ $candidate == cdi ]]; then
            printf '    devices:\n      - "nvidia.com/gpu=all"\n'
        else
            printf '    gpus: all\n'
        fi
    } > "$probe_dir/compose.yml"
    local passed=1
    if output=$(timeout -k 2s 35s "${probe_compose[@]}" run --rm --no-deps --pull never -T \
        --entrypoint /bin/sh probe -c 'nvidia-smi -L && exec timeout -k 2s 20s python -c "$1"' probe "$probe_code" 2>&1) &&
        grep -qx CUDA_OK <<< "$output"; then
        echo "$output"
        passed=0
    else
        printf '%s\n' "$output" | tail -n 5 >&2
    fi
    cleanup_probe || fail "Could not clean up the temporary GPU probe."
    return "$passed"
}

selected=
if [[ $mode != legacy ]] && probe cdi; then
    selected=cdi
elif [[ $mode == cdi ]]; then
    fail "CDI verification failed; .env was not changed."
else
    if [[ $mode == auto ]]; then echo "CDI unavailable; trying the legacy GPU request."; fi
    probe legacy || fail "GPU verification failed; .env was not changed."
    selected=legacy
fi
if [[ $selected == cdi ]]; then files+=("$cdi"); fi
joined=$(IFS="$separator"; printf '%s' "${files[*]}")
[[ $joined != *"'"* && $joined != *$'\n'* && $joined != *$'\r'* ]] || fail "Unsupported Compose path."

# Keep all existing settings, including optional monitoring and credentials.
if [[ $selection != "$joined" ]]; then
    env_temp=$(mktemp .env.gpu.XXXXXX)
    cp -p .env "$env_temp"
    awk '!/^[[:space:]]*(export[[:space:]]+)?COMPOSE_FILE[[:space:]]*=/' .env > "$env_temp"
    printf "\nCOMPOSE_FILE='%s'\n" "$joined" >> "$env_temp"
    mv -f -- "$env_temp" .env
    env_temp=
fi
echo "Selected GPU mode: $selected"
echo "COMPOSE_FILE=$joined"
echo "Selection saved. No business containers were changed."
