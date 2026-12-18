# Genova 源码维护参考

本文件面向项目维护者，不是发布包接收方的安装指南。以下技术内容从原 README 移入，保留原有版本背景，不代表本次重新验证了其中的命令、兼容性或实验结果。
普通用户与部署者请看 [中文安装说明](README.md) 或 [English installation guide](README.en.md)。

## 发布者构建

以下命令在完整源码仓库根目录执行。按模板创建 `deploy/.env`，填入本次发布的 `IMAGE_REPOSITORY` 和 `PLATFORM_VERSION`。
本地构建可使用仓库名 `genova`。版本发布后不覆盖同名标签。
接收方不必执行本节的构建步骤。

平台仓库不再包含 SurfGen/DELETE 模型源码。正常部署使用 Zenodo 最终镜像。
维护者更新 SurfGen adapter 时，将已验证的 SurfGen 镜像作为构建基础；如果该镜像位于维护者的仓库中，可按以下示例获取：

```bash
export SURFGEN_BASE_IMAGE='你的镜像仓库域名/你的命名空间/genova:surfgen-1.0.2'
docker pull "$SURFGEN_BASE_IMAGE"
```

将示例中的标签替换为实际保留的已发布版本；构建配置要求显式指定该基础镜像，不自动选择历史版本。

DELETE 发布构建使用本地已清理的 `genova/delete:1.0.1`；制作记录见
[DELETE.md](DELETE.md)。这些构建前提仅适用于维护者，接收方无需准备。

ECloudGen 构建使用本地 `ecloudgen:latest` 环境镜像（可由 `ECLOUDGEN_BASE_IMAGE` 覆盖），
以及平台根目录下的 `ECloudGen_official/` 模型源码和 `ckpt/32_ldm_4channel_ddpm_100.pt`、
`ckpt/ecloudgen_decipher_ckpt` 两份权重。基础环境可用 `docker build -t ecloudgen:latest ECloudGen_official` 构建。
平台 Dockerfile 会补入 Redis 客户端、当前模型代码、两份权重及 adapter；模型目录继续不纳入平台 Git。
发布新版本时修改 `deploy/.env` 中的 `PLATFORM_VERSION`，再构建：

```bash
export SOURCE_REVISION=$(git rev-parse HEAD)
export BUILD_CREATED=$(date -u +%Y-%m-%dT%H:%M:%SZ)
docker compose --env-file deploy/.env -f deploy/compose.yml -f deploy/compose.build.yml build \
  backend-api worker-protein-preparation worker-surfgen worker-ecloudgen worker-epso worker-delete worker-tarpass frontend
```

后端 API、后台服务与 Dispatcher 共用 `backend` 镜像，无需重复构建。
应用镜像标签记录发布版本、源码 commit 和构建时间；发布应用代码应来自已确认的源码版本。
离线包的 `image-manifest.jsonl` 记录镜像 ID、仓库 digest、架构及标签；本地新构建镜像在推送前可能没有仓库 digest。
模型本身或权重更新需要由模型维护者提供新镜像。
前端固定构建为 `/genova/`，由 Nginx 提供服务。前端镜像也包含单独构建的监控网页文件，供监控安装脚本使用。修改代码后重新构建对应发布镜像。

**可选：推送应用镜像到维护者仓库。** 八个应用镜像共用一个仓库，分别以
`backend-${PLATFORM_VERSION}`、`frontend-${PLATFORM_VERSION}`、`protein-preparation-${PLATFORM_VERSION}`、
`surfgen-${PLATFORM_VERSION}`、`ecloudgen-${PLATFORM_VERSION}`、`epso-${PLATFORM_VERSION}`、
`delete-${PLATFORM_VERSION}`、`tarpass-${PLATFORM_VERSION}` 标签区分。仓库推送不是 Zenodo 发布的前提。

使用新配置构建的镜像已经具有目标标签，可直接推送：

```bash
docker compose --env-file deploy/.env -f deploy/compose.yml push \
  backend-api worker-protein-preparation worker-surfgen worker-ecloudgen worker-epso worker-delete worker-tarpass frontend
```

PostgreSQL 与 Redis 使用官方镜像，在线安装直接拉取。
向接收方提供本目录的 `compose.yml`、`.env.example`、`README.md`、`DELETE.md`、`SURFGEN_COMPATIBILITY.md` 及 `monitoring/`（若使用监控），并告知镜像仓库地址和版本。
不要发送自己的 `.env`。

**导出完整离线包：** 先确保官方镜像也在本地，并在当前 Shell 设置与发布配置一致的 `PLATFORM_VERSION`、`IMAGE_REPOSITORY`。

```bash
docker compose --env-file deploy/.env -f deploy/compose.yml pull postgres redis
bash deploy/export.sh "deploy/dist/genova-${PLATFORM_VERSION}" "$PLATFORM_VERSION" "$IMAGE_REPOSITORY"
```

第三个参数填写实际镜像仓库地址（本地构建默认是 `genova`），输出到新的版本目录。

导出脚本包含十个去重后的运行镜像、部署文件、独立监控网页、空密钥模板、镜像名称和 ID 清单及 SHA-256
校验文件。它不读取实例 `.env`、数据卷或业务数据；目标目录已存在时拒绝覆盖。
镜像缺失或导出中断时不会产生完整发布目录。
对外发布前核对镜像清单、校验文件、适用的许可证及其他发布材料，再将完整目录打包上传至 Zenodo。
公开发布入口为 [Zenodo record 24141476](https://zenodo.org/records/24141476)。

## 验证与维护

在安装目录执行：

```bash
docker compose --env-file .env ps
docker compose --env-file .env exec -T backend-api \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:18000/healthz').read().decode())"
docker compose --env-file .env exec -T worker-surfgen \
  /opt/conda/envs/surfgen/bin/python -c \
  "import torch; assert torch.cuda.is_available(); torch.zeros(1, device='cuda'); torch.cuda.synchronize(); print(torch.cuda.get_device_name(0))"
docker compose --env-file .env exec -T worker-epso \
  /opt/conda/envs/ecloudgen/bin/python -c \
  'import torch; print(torch.ones(1, device="cuda").item())' </dev/null
docker compose --env-file .env exec -T worker-tarpass \
  python -c "import ctypes; assert ctypes.CDLL('libcuda.so.1').cuInit(0) == 0"
docker compose --env-file .env exec -T worker-tarpass gnina --version
docker compose --env-file .env exec -T worker-delete \
  python3 -c "import torch; assert torch.cuda.is_available(); print(torch.cuda.get_device_name(0))"
```

验收：注册账号，使用内置 `3cl` 蛋白和配体完成蛋白准备，生成一个 SurfGen 分子，再提交
TarPass 后处理；再用上传的 PDB/SDF 完成蛋白准备与 DELETE 自动改造、指定生长点生成，
并将 DELETE 结果提交 TarPass；检查任务成功、有效 SMILES、CSV/SDF 下载，以及刷新结果页和实时状态更新。
下载的 SDF 可用模型容器中的 RDKit 验证：

```bash
docker compose --env-file .env exec -T worker-tarpass python -c \
  "import sys; from rdkit import Chem; mols=list(Chem.ForwardSDMolSupplier(sys.stdin.buffer)); assert mols and all(m is not None and m.GetNumConformers() for m in mols); print(len(mols))" \
  < generated.sdf
```

升级前等待任务完成并备份业务数据，导入新版本镜像、使用配套 Compose 和配置，保留实例密钥及 Compose 项目名，再启动服务。
同版本主机迁移参考中文安装指南；当前不提供自动跨版本数据库迁移流程。

容器报告 NVML 或 CUDA 初始化错误时，先对照宿主机和同镜像临时容器，再决定是否重新创建受影响的 Worker。原有排障参考见本文件的 [GPU 排障](#gpu-排障系统升级后容器无法使用-cuda)，历史个案见 [历史维护记录](HISTORY.md)。

## 原有数据持久化与运行维护说明

### 数据持久化与升级

PostgreSQL 使用 `pgdata` 命名卷，上传文件和结果使用 `data` 命名卷；卷名由 Compose
项目名隔离。API 首次启动时自动建表并初始化内置数据集，后台服务等待初始化完成。
所有处理文件的容器均使用 `/app/data`，内置数据集固定为 `/app/builtin_datasets`。
单卡默认 GPU 0：`SURFGEN_CUDA_VISIBLE_DEVICES` 控制 SurfGen/ECloudGen/EPSO/TarPass，
`DELETE_CUDA_VISIBLE_DEVICES` 控制 DELETE。各模型服务共用 GPU 文件锁，串行执行 GPU 阶段。
保留安装目录名称及项目名，避免启动到另一组空卷。不要使用 `down -v` 删除需要保留的数据。
Redis 使用 `redisdata` 卷和 AOF（`appendfsync always`）持久化队列。消息处理成功后才确认，
进程重启恢复未确认消息；后台重启会重新投递未完成任务的 Outbox，已保存的模型回执避免重复推理。
执行中断且没有成功回执的模型任务明确失败，需要用户新建任务重试。

首次从非持久化配置升级前，先排空任务并停止 API、后台进程及所有 Worker。
如需保留现有 Redis 键，先在旧 Redis 启用 AOF，等待重写完成，再将其完整 `/data/`
复制到新容器的 `redisdata` 卷后启动；不要直接用空卷替换仍有待处理消息的 Redis。

运行中的 Job 取消后先进入 `cancel_requested`，执行进程退出后才进入 `canceled`。
取消指令由数据库持久化，模型 Worker 回收任务子进程组后释放资源，普通取消无需重建 Worker。
升级到支持此行为的版本时，请先排空任务，并同时更新后端、所有模型 Worker 和前端镜像。

## 原项目主页的维护参考

### 安装及数据管理注意事项

`WEB_PORT` 控制宿主机端口。仅前端端口对外映射，API 和 WebSocket 通过 Nginx 转发。
公网部署应另行配置 HTTPS；支持相关设置的版本可通过 `PUBLIC_BASE_URL` 指定包含 `/genova` 的访问地址。

数据库、共享文件和 Redis 队列分别保存在 `pgdata`、`data` 和 `redisdata` 命名卷，文件的容器内路径统一为 `/app/data`。
后续运行保持安装目录及 Compose 项目名稳定，避免启动到另一组空卷。
需要保留数据时不要执行 `docker compose down -v`。

> 若维护者另行提供了镜像仓库及配套部署配置，也可使用 Docker Compose 拉取镜像安装。
> Zenodo 是公开发布镜像的首选来源，不需要配置公共或私有镜像仓库。

### 验证安装

在解压后的安装目录中执行：

```bash
docker compose --env-file .env exec -T backend-api \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:18000/healthz').read().decode())"
docker compose --env-file .env exec -T worker-surfgen \
  /opt/conda/envs/surfgen/bin/python -c \
  "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env exec -T worker-delete \
  python3 -c "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env exec -T worker-tarpass gnina --version
```

登录平台后，可使用随镜像提供的内置示例验证相应计算模块，并检查任务状态和结果下载。
仅检测到 GPU 不代表所有推理任务兼容。
支持账户恢复码的版本请在注册或补发恢复码时妥善保存。

排查日志：

```bash
docker compose --env-file .env logs --tail=100
```

取消 Job 后，运行中的任务先进入 `cancel_requested`，待执行进程停止后才标记为 `canceled`。
新版 Worker 会结束任务的子进程组并释放资源，普通取消无需重建 Worker 容器。
升级时同时更新后端及所有模型 Worker。

#### GPU 排障：系统升级后容器无法使用 CUDA

遇到 `Failed to initialize NVML: Unknown Error`、`CUDA_ERROR_NO_DEVICE` 或
`No CUDA GPUs are available` 时，先检查宿主机、现有 Worker 和同镜像的临时容器。
以下示例从发布安装目录执行。源码开发请在 VERSE/ 内执行 `docker compose`，沿用实例 .env 中的 COMPOSE_FILE。把 `worker` 改成受影响的 Compose 服务名。

```bash
worker=worker-epso
nvidia-smi
docker compose --env-file .env exec -T "$worker" nvidia-smi </dev/null
container_id=$(docker compose --env-file .env ps -q "$worker")
image_id=$(docker inspect --format '{{.Image}}' "$container_id")
docker run --rm --pull never --network none --gpus all --entrypoint nvidia-smi "$image_id"
```

- 宿主机失败时，先检查 NVIDIA 驱动和内核模块。驱动或内核升级后如果需要重启，重启后先确认宿主机 `nvidia-smi` 正常。
- 宿主机正常、临时容器也失败时，用本地已知可用的 CUDA 基础镜像重复临时容器测试。如果仍失败，检查 Docker 的 GPU 配置和 NVIDIA Container Toolkit。如果基础镜像成功，检查业务镜像及服务的 GPU 配置。 [Docker GPU 文档](https://docs.docker.com/engine/containers/gpu/)
- 同镜像临时容器正常、现有 Worker 失败时，重点检查现有容器的 GPU 设备访问权限。Docker 使用 `systemd` 管理 cgroup 时，`systemctl daemon-reload` 等更新可能导致运行中的容器丢失 GPU 权限。可通过 `docker info --format '{{.CgroupDriver}}'` 和系统日志核对。 [NVIDIA 排障说明](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/troubleshooting.html#containers-losing-access-to-gpus-with-error-failed-to-initialize-nvml-unknown-error)

确认受影响的 Worker 没有正在执行的任务后，用本地镜像重新创建该服务。

```bash
docker compose --env-file .env up -d --no-build --pull never \
  --force-recreate --no-deps "$worker"
```

用业务进程的运行环境验证一次实际 CUDA 运算。EPSO 和 ECloudGen 使用 `/opt/conda/envs/ecloudgen/bin/python`，SurfGen 使用 `/opt/conda/envs/surfgen/bin/python`，DELETE 使用 `python3`。TarPass 用其 Python 环境调用 CUDA runtime 分配和释放显存。

```bash
docker compose --env-file .env exec -T worker-epso \
  /opt/conda/envs/ecloudgen/bin/python -c \
  'import torch; print(torch.ones(1, device="cuda").item())' </dev/null
docker compose --env-file .env exec -T worker-tarpass python - <<'PY'
import ctypes

cuda = ctypes.CDLL("libcudart.so.12")
buffer = ctypes.c_void_p()
status = cuda.cudaMalloc(ctypes.byref(buffer), ctypes.c_size_t(16))
if status:
    raise SystemExit(f"cudaMalloc failed: {status}")
status = cuda.cudaFree(buffer)
if status:
    raise SystemExit(f"cudaFree failed: {status}")
print("TarPass CUDA OK")
PY
```

若 `nvidia-smi` 正常但计算失败，检查 `CUDA_VISIBLE_DEVICES`、框架的 CUDA 构建版本和报错算子对当前 GPU 架构的支持。CUDA 运算通过后，可重新提交因 GPU 不可用而失败的任务。

### 离线迁移镜像

Zenodo 发布包已包含全部运行镜像。迁移到没有镜像仓库访问权限的主机时，将完整发布包传输到目标机器即可，按 [接收方安装](README.md#接收方安装) 的步骤校验、导入和配置。
接收方不需要 Git 仓库、模型源码或构建缓存。

需要导出其他版本时，维护者可参考本文件原有发布者构建记录。
脚本将全部运行镜像、部署文件、空密钥模板、镜像 ID 和校验文件打包至新的版本目录。
只分发该输出目录，不要分发整个 `deploy/dist/`，其中可能包含私有备份。
已存在的导出目录不会被脚本覆盖。

镜像、Compose 和配置模板必须来自同一发布版本。镜像和源码不包含已有实例的账号、上传文件、历史任务或业务数据库，已有实例迁移请继续参考 [实例迁移说明](README.md#保留账号历史任务和上传文件的迁移)。

### 开发、发布和升级

发布部署使用包内 `compose.yml`（源码仓库中的对应文件为 `deploy/compose.yml`）。`VERSE/docker-compose.yml` 是单独的源码开发入口。
发布容器不挂载仓库源码，因此修改代码或 `git pull` 不会自动更新运行中的镜像。

源码开发使用 `VERSE/.env.example` 创建 `VERSE/.env`，设置模型镜像所用的
`IMAGE_REPOSITORY` 和 `PLATFORM_VERSION`。前端开发需要 Node.js 22，执行
`npm ci --legacy-peer-deps`，再用 `npm --ignore-scripts run dev` 避免自动启动后端的 hook。
TarPass 细节见 [TarPass 实现参考](../VERSE/tarpass/README.md)。

构建和发布见 本文件的原有发布者构建记录。维护者更新 SurfGen adapter 时，
使用 `SURFGEN_BASE_IMAGE` 指定已发布模型镜像；DELETE 构建目前依赖维护者本地的
清理基础镜像 `genova/delete:1.0.1`。源码仓库不包含全部外部模型环境，正常安装使用 Zenodo 预构建镜像。
模型代码或权重更新由模型维护者提供新镜像，分发时保留上游许可证。

升级前等待任务完成并备份，获取新版本镜像及配套的 Compose 和配置模板。
校验并导入镜像，保留原实例密钥和其他实例专用配置，使用新版本对应的镜像仓库名和版本。
保持原 Compose 项目名，再执行 `up -d --no-build --pull never --wait`。不覆盖已经发布的版本标签，也不把版本回退视作数据库回退。
当前未提供自动跨版本数据库迁移流程。Git 提交和镜像发布是独立操作；
实例 `.env`、权重、数据卷及备份不应进入 Git。

## Original English maintenance reference

### Verify the installation

Run from the installation directory:

```bash
docker compose --env-file .env exec -T backend-api \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:18000/healthz').read().decode())"
docker compose --env-file .env exec -T worker-surfgen \
  /opt/conda/envs/surfgen/bin/python -c \
  "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env exec -T worker-epso \
  /opt/conda/envs/ecloudgen/bin/python -c \
  "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env exec -T worker-delete \
  python3 -c "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env exec -T worker-tarpass gnina --version
```

Check that the web interface and results pages load, and use the bundled examples
to validate the computational modules you need. GPU detection alone does not
establish full inference compatibility. To use the local Agent, configure a
supported model API in Settings.

Inspect recent logs if a service fails:

```bash
docker compose --env-file .env logs --tail=100
```

### GPU troubleshooting after a system upgrade

If a worker reports `Failed to initialize NVML: Unknown Error`, `CUDA_ERROR_NO_DEVICE`,
or `No CUDA GPUs are available`, check the host, the running worker, and a temporary
container from the exact same image. Run these commands from the release installation
directory. For source development, run `docker compose` inside VERSE/ to retain the saved COMPOSE_FILE. Set `worker` to the affected service.

```bash
worker=worker-epso
nvidia-smi
docker compose --env-file .env exec -T "$worker" nvidia-smi </dev/null
container_id=$(docker compose --env-file .env ps -q "$worker")
image_id=$(docker inspect --format '{{.Image}}' "$container_id")
docker run --rm --pull never --network none --gpus all --entrypoint nvidia-smi "$image_id"
```

- If the host check fails, check the NVIDIA driver and kernel modules, then complete
  any reboot required by a driver or kernel upgrade and rerun `nvidia-smi` on the host.
- If the host passes and the temporary container fails, repeat the test with a known-good
  CUDA base image. If it also fails, check Docker GPU configuration and NVIDIA Container
  Toolkit. If it passes, check the application image and service GPU settings. [Docker GPU access](https://docs.docker.com/engine/containers/gpu/)
- If the temporary container passes and the running worker fails, check GPU device
  access in the existing container. With systemd-managed cgroups, updates such as
  `systemctl daemon-reload` can cause running containers to lose GPU access. Check the
  cgroup driver with `docker info --format '{{.CgroupDriver}}'` and review system logs. [NVIDIA troubleshooting](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/troubleshooting.html#containers-losing-access-to-gpus-with-error-failed-to-initialize-nvml-unknown-error)

Once the affected worker has finished running tasks, recreate it from the local image.

```bash
docker compose --env-file .env up -d --no-build --pull never \
  --force-recreate --no-deps "$worker"
```

Verify a CUDA operation in the worker's own runtime. EPSO and ECloudGen use
`/opt/conda/envs/ecloudgen/bin/python`, SurfGen uses `/opt/conda/envs/surfgen/bin/python`,
and DELETE uses `python3`. For TarPass, use its Python environment to check CUDA memory allocation.

```bash
docker compose --env-file .env exec -T worker-epso \
  /opt/conda/envs/ecloudgen/bin/python -c \
  'import torch; print(torch.ones(1, device="cuda").item())' </dev/null
docker compose --env-file .env exec -T worker-tarpass python - <<'PY'
import ctypes

cuda = ctypes.CDLL("libcudart.so.12")
buffer = ctypes.c_void_p()
status = cuda.cudaMalloc(ctypes.byref(buffer), ctypes.c_size_t(16))
if status:
    raise SystemExit(f"cudaMalloc failed: {status}")
status = cuda.cudaFree(buffer)
if status:
    raise SystemExit(f"cudaFree failed: {status}")
print("TarPass CUDA OK")
PY
```

If `nvidia-smi` passes but computation fails, check `CUDA_VISIBLE_DEVICES`, the
framework's CUDA build, and whether the failing operation supports the GPU architecture.
Resubmit GPU-related failed jobs after the CUDA check passes.

On 2026-11-24, the local EPSO and TarPass containers lost GPU access while temporary
containers from the same images worked. A systemd reload had occurred after the affected
containers started; the exact trigger is unconfirmed. Recreating both workers restored
CUDA operations. Business inference and docking were not tested in this incident.
The dated incident note is retained separately in [HISTORY.md](HISTORY.md).

### Development and subsequent releases

Deployment uses `deploy/compose.yml`; `VERSE/docker-compose.yml` is the separate
source-development entry point. Frontend/backend/TarPass and runtime adapters
remain editable in Git. Release containers do not bind-mount that source: changing
Git files alone does not update a running image deployment.

For source development, configure `VERSE/.env` from its template, including
`IMAGE_REPOSITORY` and `PLATFORM_VERSION` for external model images. Frontend
development requires Node.js 22 and `npm ci --legacy-peer-deps`; use
`npm --ignore-scripts run dev` to avoid the automatic backend startup hook.
See [TarPass documentation](../VERSE/tarpass/README.md) for that package.

The original Chinese maintainer notes are retained above in this document.
SurfGen adapter builds use an existing model image via `SURFGEN_BASE_IMAGE`;
DELETE builds currently require the maintainer's cleaned `genova/delete:1.0.1`
base. A source checkout alone does not supply the external model environments. Preserve upstream licenses when distributing images.

For updates, wait for jobs to finish, back up data, and obtain the new release
archive and its matching Compose configuration. Verify and load the new images,
transfer instance-specific settings and original secrets, and use the matching
image repository and version. Keep the same Compose project name and run
`up -d --no-build --pull never --wait` after preparing the configuration.
Do not overwrite published version tags. This repository does not provide an
automatic cross-version database migration procedure. Git commits and registry
pushes are separate actions; never commit `.env`, data volumes, weights, or backups.

## 原前端开发环境维护说明

### 本地启动与 CUDA

运行 `npm run dev`（或 `dev:force`）会先启动后端和全部模型 Worker，再并发检查 Agent API 和 SurfGen、DELETE、ECloudGen、EPSO、TarPass 容器内的 CUDA。正常运行的容器会复用；停止的服务会启动，Compose 配置变化时会更新对应容器。检查失败的 GPU Worker 自动重新创建一次；仍不可用时终止启动并输出错误。`dev:force` 只强制刷新 Vite 依赖缓存，不强制重建后端。

启动检查需要当前用户能访问 Docker，并且宿主机 NVIDIA 驱动正常。脚本在运行环境中检查 CUDA。直接运行 Vite 会跳过该流程。平台运行期间若只有个别 Worker 报 NVML 或 CUDA 初始化错误，可按手动步骤定位并恢复对应服务。 [GPU 排障](#gpu-排障系统升级后容器无法使用-cuda)

机器正常重启后通常不需要重新创建容器。后端进程未启用源码热重载，修改后端源码后需手动重启受影响的服务；在本目录执行：

```bash
docker compose -f ../VERSE/docker-compose.yml restart backend-api backend-worker workflow-worker
```

修改 `genova_runtime` 后，同样需要重启对应 Worker 或 Dispatcher。
