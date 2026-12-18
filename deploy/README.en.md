# Genova installation and migration

**[中文安装说明](README.md) | [Online platform](http://cadd.zju.edu.cn/genova/) | [Download Docker images (Zenodo)](https://zenodo.org/records/24141476)**

Genova integrates protein preparation, molecular generation or optimization,
and candidate evaluation in an end-to-end molecular design platform. This
guide is for researchers who want to install it on their own workstation or
server rather than use the online platform.

For local installation, use the prebuilt Docker images and matching deployment
files from Zenodo. The published archive is a fixed release snapshot; the
current source checkout and its deployment configuration may be newer.
Use the documentation bundled with the downloaded archive for version-specific
behavior.

## Requirements

- Linux x86_64, Docker Engine, Docker Compose 2.30 or newer, and OpenSSL.
- A compatible NVIDIA GPU and driver, with the
  [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
  configured for Docker.
- Sufficient disk space for the downloaded archive, imported image layers,
  and persistent data.

The eight application images are backend, frontend, protein-preparation,
SurfGen, ECloudGen, EPSO, DELETE, and TarPass. PostgreSQL and Redis use
official images, bringing the total to ten images. Model code, weights,
and tools are included: Git, Node.js, Conda, and a host CUDA toolkit are
not required for image deployment.

The default deployment uses one shared GPU. SurfGen, ECloudGen, and EPSO use
CUDA 12.1 environments; DELETE uses CUDA 11.3 and TarPass uses the CUDA 12.1
runtime. GPU compatibility is not guaranteed for every architecture.
See [SURFGEN_COMPATIBILITY.md](SURFGEN_COMPATIBILITY.md).

Check the host before starting:

```bash
docker compose version
nvidia-smi
```

For Windows, first follow the [WSL 2 instructions](#windows--wsl-2).

## Install from Zenodo (recommended)

### 1. Download and import images

Download the offline archive from [Zenodo](https://zenodo.org/records/24141476)
and extract it. Run the following commands from the directory containing
`compose.yml`, `.env.example`, `images.tar.gz`, and `SHA256SUMS`:

```bash
sha256sum -c SHA256SUMS
docker image load -i images.tar.gz
```

Do not mix configuration files from other releases. The archive's
`images.txt`, `image-ids.txt`, and `image-manifest.jsonl` identify the packaged
images. Application labels record build version, source revision, and creation
time; registry digests may be empty for locally built images.

### 2. Configure

For a new installation, create a private configuration:

```bash
test ! -e .env && cp .env.example .env
chmod 600 .env
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
```

Enter the three different generated values as `POSTGRES_PASSWORD`,
`REDIS_PASSWORD`, and `JWT_SECRET` in `.env`. Keep the image repository and
version from the packaged template. Change `WEB_PORT` if port 18001 is occupied.

When migrating an existing instance, preserve the original secrets instead
of regenerating them.

### 3. Select GPU assignment and start the services

For release bundles containing configure-gpu.sh, after importing images and configuring .env, run the one-time GPU selection helper. It tests native CDI first and falls back to a tested legacy GPU request. If neither works, the existing configuration is left unchanged. Run `bash configure-gpu.sh cdi` or `bash configure-gpu.sh legacy` to select a mode explicitly. The helper saves the chosen COMPOSE_FILE, uses only a local disposable GPU probe, and does not start business services. For source development, run `bash ../deploy/configure-gpu.sh` inside VERSE/. Wait for all running work to finish before changing the mode of an existing instance. Subsequent Compose commands use the saved selection.

```bash
if [ -f configure-gpu.sh ]; then bash configure-gpu.sh || exit 1; fi
docker compose --env-file .env config --quiet
docker compose --env-file .env up -d --no-build --pull never --wait
docker compose --env-file .env ps
```

Open [http://localhost:18001/genova/](http://localhost:18001/genova/),
or substitute the server address and configured port. Only the frontend
web port is published; API requests and WebSockets use the same entry point.
For public deployments, configure HTTPS separately. When placing an additional
reverse proxy in front of the frontend, ensure Nginx trusts the proxy address
so client IP-based sign-in limits remain effective. Set `PUBLIC_BASE_URL` to
the access address including `/genova` where supported.

Keep the installation directory and Compose project name stable so that the
same PostgreSQL, Redis, and shared data volumes are used. Back up the data and
original secrets before an upgrade or host migration.

## Verify the installation

Check the Compose service status, configured web address, and port. Confirm
that the platform page loads and that sign-in and sessions work. If optional
monitoring is installed, use its documentation to check the monitoring website.
These installation checks are separate from model validation; historical
validation notes do not establish the result for the current release.

## Stop or restart

```bash
docker compose --env-file .env stop
docker compose --env-file .env up -d --no-build --pull never --wait
```

Stopping services preserves their data. Do not use `down -v` when you need
to keep the database and shared files.

## Alternative: install from a registry

This is available only if a maintainer has supplied a matching image registry
and deployment configuration. Zenodo is the primary public release source;
no public registry address is assumed.

After configuring the matching repository and version:

```bash
docker compose --env-file .env config --quiet
docker compose --env-file .env pull
bash configure-gpu.sh
docker compose --env-file .env up -d --no-build --wait
```

## Windows / WSL 2

Use Windows with a supported NVIDIA GPU and the Windows NVIDIA driver.
In administrator PowerShell:

```powershell
wsl --install -d Ubuntu
wsl --update
wsl -l -v
```

Confirm Ubuntu uses version 2. Install Docker Desktop, enable **Use the WSL 2 based
engine**, and enable Ubuntu under **Resources → WSL Integration**. Use Linux
containers. With Docker Desktop integration, do not install a second Docker daemon
inside Ubuntu. Do not install a Linux NVIDIA display driver inside WSL.

Extract the Zenodo release into the Ubuntu filesystem, such as
`~/genova`, then follow the installation and validation steps above in Ubuntu.
Open `http://localhost:18001/genova/` in Windows.
Linux images are reused unchanged. WSL deployment has not been end-to-end validated
for this release; verify each model on your actual GPU.

References: [Docker WSL backend](https://docs.docker.com/desktop/features/wsl/),
[Docker GPU support](https://docs.docker.com/desktop/features/gpu/),
[NVIDIA CUDA on WSL](https://docs.nvidia.com/cuda/wsl-user-guide/).

## Account recovery

For platform versions that support account recovery, the following applies.

No mail service is required. Registration, conversion from a guest account, and password recovery issue a new long-lived, single-use recovery code. Save the code when it is displayed. Existing registered users can create or replace a code in Settings → Account security by confirming their current password.

On the sign-in page, use the account email, saved recovery code, and new password to reset a forgotten password. A successful reset invalidates the old code and sign-in credentials and issues a new code. If the user has no recovery code and cannot sign in, an operator may issue a 30-minute, single-use reset link only after verifying account ownership:

```bash
docker compose --env-file .env exec backend-api python -m backend.password_reset user@example.com
```

Set `PUBLIC_BASE_URL` to the platform address including `/genova` for complete administrator reset links and ChatGPT authorization. Use HTTPS for public deployments.

## Access troubleshooting

If the website is unavailable, check the configured address, port, and frontend service status. For runtime-specific issues, use the maintenance material for the matching release rather than assuming that a historical incident applies.

## Migrate accounts, jobs, and files

Image transfer alone creates no backup of business data. Use the **same application
version** for a host migration; schema upgrades are a separate operation.
Block new submissions, let queued/running jobs finish, then stop application
writers. Redis queues persist in the `redisdata` volume, but running model
processes cannot resume on another host. Drain all work before migration.

### Source: current image deployment

Run inside its deployment directory. Choose a new, private backup directory:

```bash
umask 077
mkdir -p ~/genova-backup
docker compose --env-file .env stop \
  frontend backend-api backend-worker workflow-worker dispatcher worker-protein-preparation \
  worker-surfgen worker-ecloudgen worker-epso worker-delete worker-tarpass
docker compose --env-file .env exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > ~/genova-backup/database.dump
docker compose --env-file .env run --rm --no-deps -T \
  --entrypoint tar backend-api -C /app/data -czf - . > ~/genova-backup/data.tar.gz
cp .env ~/genova-backup/instance.env
(cd ~/genova-backup && sha256sum database.dump data.tar.gz instance.env > SHA256SUMS)
```

Check command exit status and transfer this private backup securely. Keep the
source stopped during cutover to avoid diverging writes. If only testing the
backup, resume it with `docker compose --env-file .env up -d --no-build`.

### Source: earlier source-mounted deployment

For `VERSE/docker-compose.yml`, stop its application services in the same way,
using `docker compose` from the existing VERSE/ directory.
Dump its PostgreSQL with that Compose command. Archive **the contents** of
`VERSE/data/` with `tar -C VERSE/data -czf /path/to/private-backup/data.tar.gz .`.
Save `VERSE/.env` privately. On the destination, use the release template and
transfer matching database settings and `JWT_SECRET`; do not blindly replace it
with the development `.env`. Keep database/file paths under `/app/data`.

### Destination: empty deployment only

Prepare matching images and Compose first. Check the backup's `SHA256SUMS`.
Restore the source release `.env` (or map development settings as above), keeping
its secrets private. Do not restore into an already initialized platform database.
From the destination deployment directory, select the GPU mode for the new host before starting services:

```bash
bash configure-gpu.sh
docker compose --env-file .env up -d --wait postgres redis
docker compose --env-file .env exec -T postgres sh -c \
  'pg_restore --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < ~/genova-backup/database.dump
docker compose --env-file .env run --rm --no-deps -T \
  --entrypoint tar backend-api -C /app/data -xzf - < ~/genova-backup/data.tar.gz
docker compose --env-file .env up -d --no-build --pull never --wait
```

Verify an existing account, historical job, and artifact download before retiring
the source. Never merge unrelated destination data into the restored volumes.



## Optional monitoring

Standard registration and guest access do not grant administrator privileges.
The monitoring website uses a separate administrator account.
Monitoring is not required to run Genova. For releases that include the
optional monitoring package, follow [the monitoring guide](monitoring/README.md)
after installing the platform. The version of Genova and its monitoring
components must match; do not copy components from a newer checkout into
an older release.


## License

The release archive includes the platform license (`LICENSE`) and
[third-party license information](THIRD_PARTY_LICENSES.md).
