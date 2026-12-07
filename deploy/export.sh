#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 || $# -gt 3 ]]; then
    echo "Usage: bash export.sh OUTPUT_DIRECTORY VERSION [IMAGE_REPOSITORY]" >&2
    exit 2
fi
output=$1
export PLATFORM_VERSION=$2 IMAGE_REPOSITORY=${3:-genova}
[[ $PLATFORM_VERSION =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ && $IMAGE_REPOSITORY =~ ^[a-zA-Z0-9][a-zA-Z0-9._:/-]*$ ]] || {
    echo 'Invalid version or image repository' >&2
    exit 2
}
[[ ! -e $output ]] || { echo "Output already exists: $output" >&2; exit 1; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# 仅解析镜像名称；不读取或导出源实例的密钥。
export POSTGRES_PASSWORD=export-placeholder REDIS_PASSWORD=export-placeholder JWT_SECRET=export-placeholder
image_list=$(docker compose --env-file "$root/.env.example" -f "$root/compose.yml" config --images | sort -u)
[[ -n $image_list ]] || { echo 'No images found' >&2; exit 1; }
mapfile -t images <<< "$image_list"
docker image inspect "${images[@]}" --format '{{.Id}}' >/dev/null

mkdir -p -- "$(dirname -- "$output")"
staging=$(mktemp -d "${output}.tmp.XXXXXX")
monitor_container=
cleanup() {
    if [[ -n $monitor_container ]]; then docker rm "$monitor_container" >/dev/null || true; fi
    rm -rf -- "$staging"
}
trap cleanup EXIT
cp "$root/compose.yml" "$root/compose.cdi.yml" "$root/configure-gpu.sh" "$root/README.md" "$root/README.en.md" "$root/DELETE.md" "$root/EPSO.md" "$root/SURFGEN_COMPATIBILITY.md" "$root/THIRD_PARTY_LICENSES.md" "$root/../LICENSE" "$root/../README.zh-CN.md" "$staging/"
mkdir "$staging/licenses" "$staging/monitoring"
cp "$root/monitoring/monitor.py" "$root/monitoring/web.py" "$root/monitoring/install.sh" "$root/monitoring/genova-monitor@.service" "$root/monitoring/genova-monitor-web@.service" "$root/monitoring/compose.monitoring.yml" "$root/monitoring/README.md" "$staging/monitoring/"
# Extract the monitoring website built alongside this exact frontend image.
mkdir "$staging/monitoring/web"
monitor_container=$(docker create "${IMAGE_REPOSITORY}:frontend-${PLATFORM_VERSION}")
docker cp "$monitor_container:/opt/genova-monitor-web/." "$staging/monitoring/web/"
docker rm "$monitor_container" >/dev/null
monitor_container=
[[ -f $staging/monitoring/web/index.html ]] || { echo 'Monitoring Web bundle missing from frontend image' >&2; exit 1; }
cp "$root/../licenses/SurfGen.LICENSE" "$root/../licenses/GNINA.GPL-2.0" "$root/../licenses/GNINA.Apache-2.0" "$root/../licenses/NVIDIA.DeepLearningContainer.LICENSE" "$staging/licenses/"
cp "$root/../VERSE/tarpass/LICENSE" "$staging/licenses/TarPass.LICENSE"
{
    printf 'IMAGE_REPOSITORY=%s\nPLATFORM_VERSION=%s\n' "$IMAGE_REPOSITORY" "$PLATFORM_VERSION"
    tail -n +3 "$root/.env.example"
} > "$staging/.env.example"
printf '%s\n' "${images[@]}" > "$staging/images.txt"
for image in "${images[@]}"; do
    printf '%s ' "$image"
    docker image inspect "$image" --format '{{.Id}}'
done > "$staging/image-ids.txt"
docker image inspect "${images[@]}" --format \
    '{"id":{{json .Id}},"tags":{{json .RepoTags}},"registry_digests":{{json .RepoDigests}},"os":{{json .Os}},"architecture":{{json .Architecture}},"labels":{{json (index .Config "Labels")}}}' \
    > "$staging/image-manifest.jsonl"
compressor=(gzip)
if command -v pigz >/dev/null 2>&1; then
    compressor=(pigz -p 4)
fi
docker image save "${images[@]}" | "${compressor[@]}" > "$staging/images.tar.gz"
(
    cd "$staging"
    sha256sum compose.yml compose.cdi.yml configure-gpu.sh README.md README.en.md README.zh-CN.md DELETE.md EPSO.md SURFGEN_COMPATIBILITY.md THIRD_PARTY_LICENSES.md LICENSE licenses/* .env.example images.txt image-ids.txt image-manifest.jsonl images.tar.gz > SHA256SUMS
    find monitoring -type f -print0 | sort -z | xargs -0 sha256sum >> SHA256SUMS
)
mv -T -- "$staging" "$output"
echo "Exported: $output"
