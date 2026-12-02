<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">
    <img src="genova_frontend/public/genova-logo.svg" alt="Genova logo" width="320">
  </a>
</p>

<h1 align="center">Genova：基于结构的分子生成与优化一体化平台，支持 Agent 辅助工作流</h1>

<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">在线平台</a>  · 
  <a href="https://zenodo.org/records/24141476">Docker 镜像（Zenodo）</a>  · 
  <a href="#本地安装">本地安装</a>  · 
  <a href="https://github.com/sorui-qin/Genova_platform">English</a>
</p>

## 平台简介

**Genova 是基于结构的分子设计一体化科研平台。**
平台整合蛋白准备、分子生成或优化，以及候选分子评价，形成端到端的研究流程。
Genova 集成 SurfGen、ECloudGen、Delete 和 EPSO，并结合 TarPass 评价框架，支持在线使用和本地部署。

**在线使用：** [cadd.zju.edu.cn/genova/](http://cadd.zju.edu.cn/genova/)

## 主要功能

**蛋白准备 → 分子生成或优化 → 候选分子评价**

| 功能模块     | 模型与工具         | 研究用途                                     |
| ------------ | ------------------ | -------------------------------------------- |
| 蛋白准备     | Protein Context    | 准备蛋白结构和结合口袋，作为后续计算的输入。 |
| 从头分子生成 | SurfGen、ECloudGen | 根据靶蛋白结构生成候选分子。                 |
| 先导优化     | Delete、EPSO       | 基于蛋白结构探索已有配体的改造方案。         |
| 候选分子评价 | TarPass            | 评估和整理候选分子，辅助后续分析。           |

各模块共用数据中心、任务队列和结果管理界面。研究人员可以查看计算输入与参数、跟踪任务状态，
并根据模块下载 CSV 或 SDF 格式的分子结果。

### Agent 辅助工作流

研究人员既可以直接通过可视化界面开展研究，也可以用自然语言与集成的 AI Agent 交互，规划并开展从头分子生成或多轮优化流程。
Agent 还可以帮助理解参数、解读结果及排查任务失败原因。
在工作流的关键阶段，用户可以审阅拟执行的操作并确认是否继续。

## 本地安装

如需在本地工作站或服务器运行 Genova，可从 [Zenodo](https://zenodo.org/records/24141476) 下载预构建的 Docker 镜像包。
其中包含八个应用镜像和 PostgreSQL、Redis 两个基础服务镜像，以及配套的部署文件、模型权重和运行依赖。
无需克隆源代码或重新构建模型环境，导入镜像即可离线部署。

镜像包对应固定的版本快照，当前 Git 源码可能包含后续更新。
请使用镜像包内配套的 Compose 和配置模板；镜像名称及版本以包内 `images.txt` 和 `.env.example` 为准。

### 环境要求

- Linux x86_64，Docker Engine、Docker Compose 2.30+、OpenSSL。
- NVIDIA 显卡与驱动，并为 Docker 配置
  [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)。
- SurfGen、ECloudGen 和 EPSO 的 PyTorch 为 2.2.2，编译 CUDA 为 12.1。DELETE 使用 PyTorch
  1.10.1 和 CUDA 11.3，TarPass 使用 CUDA 12.1 runtime。新型号显卡可能需要重新构建模型镜像。
- 默认单卡运行，共享 GPU 文件锁。请为下载的压缩包、导入后的镜像层和持续增长的数据预留磁盘空间。

镜像部署不需要宿主机安装 Node.js、Conda 或 CUDA Toolkit。

```bash
docker compose version
nvidia-smi
```

Windows 用户可先参考 [WSL 2 安装说明](#windows--wsl-2)。

### 快速部署

**1. 下载并导入镜像**

从 [Zenodo](https://zenodo.org/records/24141476) 下载离线镜像压缩包并解压。
进入解压后包含 `compose.yml`、`.env.example`、`images.tar.gz` 和 `SHA256SUMS` 的目录。

先校验文件，再导入全部镜像：

```bash
sha256sum -c SHA256SUMS
docker image load -i images.tar.gz
```

必须使用包内配套的 Compose 和配置模板，不要混用其他版本或当前 Git 源码中的配置。

**2. 创建实例配置**

全新安装时执行：

```bash
test ! -e .env && cp .env.example .env
chmod 600 .env
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
```

编辑 `.env`，将三次生成的随机值分别填入 `POSTGRES_PASSWORD`、`REDIS_PASSWORD` 和 `JWT_SECRET`。
保留包内 `IMAGE_REPOSITORY`、`PLATFORM_VERSION` 及其他默认配置。
已有实例迁移时保留原密钥，不要重新生成。

**3. 启动服务**

```bash
docker compose --env-file .env -f compose.yml config --quiet
docker compose --env-file .env -f compose.yml up -d --no-build --pull never --wait
docker compose --env-file .env -f compose.yml ps
```

本机浏览器访问 **[http://localhost:18001/genova/](http://localhost:18001/genova/)**，远程访问时替换为服务器地址。
需要使用 Agent 时，在设置中配置支持的模型 API。

## 文档导航

| 文档                                                                       | 内容                                          |
| -------------------------------------------------------------------------- | --------------------------------------------- |
| [详细部署与迁移](#详细部署与维护)                                           | 安装验证、GPU 排障、Windows / WSL 2、实例迁移 |
| [English installation guide](deploy/README.en.md)                           | 英文安装与迁移指南                            |
| [镜像发布与维护](deploy/README.md)                                          | 镜像构建、分发和维护                          |
| [后端](VERSE/backend/README.md) · [Runtime](VERSE/genova_runtime/README.md) | 平台 API、任务执行与模型接入                  |
| [TarPass](VERSE/tarpass/README.md)                                          | 候选分子评价与后处理                          |
| [第三方许可说明](deploy/THIRD_PARTY_LICENSES.md)                            | 第三方组件许可证及归属说明                    |

离线镜像包中的部署说明、英文指南及第三方许可说明分别位于同目录的 `README.md`、`README.en.md` 和 `THIRD_PARTY_LICENSES.md`。

## 许可证

Genova 自有平台代码仅供非商业研究和教育使用，允许课题组内部部署和修改。
商业使用和对外再分发需事先取得书面授权。第三方组件仍遵循各自的许可证。
详见 [平台许可证](LICENSE) 和 [第三方许可说明](deploy/THIRD_PARTY_LICENSES.md)。

## 详细部署与维护

以下内容面向需要自行部署、维护或迁移实例的研究人员，不影响直接使用在线平台。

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
docker compose --env-file .env -f compose.yml exec -T backend-api \
  python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:18000/healthz').read().decode())"
docker compose --env-file .env -f compose.yml exec -T worker-surfgen \
  /opt/conda/envs/surfgen/bin/python -c \
  "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env -f compose.yml exec -T worker-delete \
  python3 -c "import torch; assert torch.cuda.is_available(); print(torch.ones(1, device='cuda').cpu())"
docker compose --env-file .env -f compose.yml exec -T worker-tarpass gnina --version
```

登录平台后，可使用随镜像提供的内置示例验证相应计算模块，并检查任务状态和结果下载。
仅检测到 GPU 不代表所有推理任务兼容。
支持账户恢复码的版本请在注册或补发恢复码时妥善保存。

排查日志：

```bash
docker compose --env-file .env -f compose.yml logs --tail=100
```

取消 Job 后，运行中的任务先进入 `cancel_requested`，待执行进程停止后才标记为 `canceled`。
新版 Worker 会结束任务的子进程组并释放资源，普通取消无需重建 Worker 容器。
升级时同时更新后端及所有模型 Worker。

#### GPU 排障：系统升级后容器无法使用 CUDA

遇到 `Failed to initialize NVML: Unknown Error`、`CUDA_ERROR_NO_DEVICE` 或
`No CUDA GPUs are available` 时，先检查宿主机、现有 Worker 和同镜像的临时容器。
以下示例从发布安装目录执行。源码开发从仓库根目录执行，将 `docker compose --env-file .env -f compose.yml`
换成 `docker compose -f VERSE/docker-compose.yml`。把 `worker` 改成受影响的 Compose 服务名。

```bash
worker=worker-epso
nvidia-smi
docker compose --env-file .env -f compose.yml exec -T "$worker" nvidia-smi </dev/null
container_id=$(docker compose --env-file .env -f compose.yml ps -q "$worker")
image_id=$(docker inspect --format '{{.Image}}' "$container_id")
docker run --rm --pull never --network none --gpus all --entrypoint nvidia-smi "$image_id"
```

- 宿主机失败时，先检查 NVIDIA 驱动和内核模块。驱动或内核升级后如果需要重启，重启后先确认宿主机 `nvidia-smi` 正常。
- 宿主机正常、临时容器也失败时，用本地已知可用的 CUDA 基础镜像重复临时容器测试。如果仍失败，检查 Docker 的 GPU 配置和 NVIDIA Container Toolkit。如果基础镜像成功，检查业务镜像及服务的 GPU 配置。 [Docker GPU 文档](https://docs.docker.com/engine/containers/gpu/)
- 同镜像临时容器正常、现有 Worker 失败时，重点检查现有容器的 GPU 设备访问权限。Docker 使用 `systemd` 管理 cgroup 时，`systemctl daemon-reload` 等更新可能导致运行中的容器丢失 GPU 权限。可通过 `docker info --format '{{.CgroupDriver}}'` 和系统日志核对。 [NVIDIA 排障说明](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/troubleshooting.html#containers-losing-access-to-gpus-with-error-failed-to-initialize-nvml-unknown-error)

确认受影响的 Worker 没有正在执行的任务后，用本地镜像重新创建该服务。

```bash
docker compose --env-file .env -f compose.yml up -d --no-build --pull never \
  --force-recreate --no-deps "$worker"
```

用业务进程的运行环境验证一次实际 CUDA 运算。EPSO 和 ECloudGen 使用 `/opt/conda/envs/ecloudgen/bin/python`，SurfGen 使用 `/opt/conda/envs/surfgen/bin/python`，DELETE 使用 `python3`。TarPass 用其 Python 环境调用 CUDA runtime 分配和释放显存。

```bash
docker compose --env-file .env -f compose.yml exec -T worker-epso \
  /opt/conda/envs/ecloudgen/bin/python -c \
  'import torch; print(torch.ones(1, device="cuda").item())' </dev/null
docker compose --env-file .env -f compose.yml exec -T worker-tarpass python - <<'PY'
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

##### 2026-11-24 本机排障记录

2026-11-24，本机 EPSO 和 TarPass 容器无法访问 NVIDIA 设备，同镜像临时容器正常。系统日志显示故障容器启动后发生过 systemd 重载，具体触发操作未确认。用原镜像重新创建两个 Worker 后，EPSO 的 CUDA 张量运算及 TarPass 的显存分配、写入和读回通过；未在此次排障中验证业务推理和对接。

### Windows / WSL 2

Windows 安装支持 WSL 的 NVIDIA 驱动。在管理员 PowerShell 执行：

```powershell
wsl --install -d Ubuntu
wsl --update
wsl -l -v
```

确认 Ubuntu 的 VERSION 为 2。安装 Docker Desktop，启用：

- `Use the WSL 2 based engine`。
- `Resources → WSL Integration` 中的 Ubuntu。
- 使用 Linux containers。

采用 Docker Desktop 集成时，不需要在 Ubuntu 另装 Docker 守护进程。
不要在 WSL 内安装 Linux NVIDIA 显卡驱动，GPU 驱动由 Windows 提供。

将 Zenodo 发布包解压到 Ubuntu 文件系统中，例如 `~/genova`，按照 [快速部署](#快速部署) 和 [验证安装](#验证安装) 的说明安装。
Windows 浏览器访问 `http://localhost:18001/genova/`，镜像无需转换。
本版本尚未完成 WSL 端到端验收，需要在实际显卡上逐个验证模型。

参考：[Docker WSL](https://docs.docker.com/desktop/features/wsl/)、
[Docker GPU](https://docs.docker.com/desktop/features/gpu/)、
[NVIDIA WSL](https://docs.nvidia.com/cuda/wsl-user-guide/)。

### 离线迁移镜像

Zenodo 发布包已包含全部运行镜像。迁移到没有镜像仓库访问权限的主机时，将完整发布包传输到目标机器即可，按 [快速部署](#快速部署) 的步骤校验、导入和配置。
接收方不需要 Git 仓库、模型源码或构建缓存。

需要导出其他版本时，由维护者按 [镜像分发说明](deploy/README.md)（离线包中为同目录的 `README.md`）执行 `deploy/export.sh`。
脚本将全部运行镜像、部署文件、空密钥模板、镜像 ID 和校验文件打包至新的版本目录。
只分发该输出目录，不要分发整个 `deploy/dist/`，其中可能包含私有备份。
已存在的导出目录不会被脚本覆盖。

镜像、Compose 和配置模板必须来自同一发布版本。镜像和源码不包含已有实例的账号、上传文件、历史任务或业务数据库，已有实例迁移请继续参考 [保留账号、历史任务和上传文件的迁移](#保留账号历史任务和上传文件的迁移)。

### 保留账号、历史任务和上传文件的迁移

迁移镜像不等于备份数据。跨主机迁移先保持相同应用版本，数据库版本升级另行处理。
停止新提交，等待排队及运行任务完成，再停止应用写入。Redis 队列通过 `redisdata` 卷持久化，
执行中的模型进程仍不能跨主机恢复，迁移前必须排空任务。

#### 来源是当前镜像部署

在来源部署目录执行，备份目录使用新的私有目录：

```bash
umask 077
mkdir -p ~/genova-backup
docker compose --env-file .env -f compose.yml stop \
  frontend backend-api backend-worker workflow-worker dispatcher worker-protein-preparation \
  worker-surfgen worker-ecloudgen worker-epso worker-delete worker-tarpass
docker compose --env-file .env -f compose.yml exec -T postgres sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > ~/genova-backup/database.dump
docker compose --env-file .env -f compose.yml run --rm --no-deps -T \
  --entrypoint tar backend-api -C /app/data -czf - . > ~/genova-backup/data.tar.gz
cp .env ~/genova-backup/instance.env
(cd ~/genova-backup && sha256sum database.dump data.tar.gz instance.env > SHA256SUMS)
```

确认每条命令成功，再安全传输备份。正式切换期间保持来源应用停止，避免两边继续写入。
若仅演练备份，可通过 `docker compose --env-file .env -f compose.yml up -d --no-build`
恢复来源服务。备份包含敏感数据和密钥，不能提交 Git 或放入公开分发包。

#### 来源是旧的源码挂载部署

从旧仓库根目录用 `docker compose -f VERSE/docker-compose.yml` 停止其应用服务，
并使用相同 Compose 前缀执行上述 `pg_dump`。
旧版文件位于宿主机 `VERSE/data/`，需要打包目录内容：

```bash
tar -C VERSE/data -czf /path/to/private-backup/data.tar.gz .
```

私下保存 `VERSE/.env`。目标端以发布模板创建配置，迁移原数据库设置与 `JWT_SECRET`，
不要直接用开发 `.env` 覆盖发布配置。数据文件的容器路径仍保持 `/app/data`。

#### 恢复到空目标实例

先准备相同版本镜像及部署文件，校验备份的 `SHA256SUMS`。
当前发布部署的 `instance.env` 可恢复为目标 `.env`；开发配置则按上一节映射。
使用目标机器适用的仓库地址和 GPU 设置，保留原实例密钥。
不要预先启动后端初始化数据库，也不要向已有业务数据库执行下面的恢复。

在目标部署目录执行：

```bash
docker compose --env-file .env -f compose.yml up -d --wait postgres redis
docker compose --env-file .env -f compose.yml exec -T postgres sh -c \
  'pg_restore --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < ~/genova-backup/database.dump
docker compose --env-file .env -f compose.yml run --rm --no-deps -T \
  --entrypoint tar backend-api -C /app/data -xzf - < ~/genova-backup/data.tar.gz
docker compose --env-file .env -f compose.yml up -d --no-build --pull never --wait
```

用已有账号登录，检查历史任务和文件下载正常后，再停用旧主机。
数据库和文件必须来自同一次停止写入后的备份，不能混入目标原有数据。

### 开发、发布和升级

发布部署使用包内 `compose.yml`（源码仓库中的对应文件为 `deploy/compose.yml`）。`VERSE/docker-compose.yml` 是单独的源码开发入口。
发布容器不挂载仓库源码，因此修改代码或 `git pull` 不会自动更新运行中的镜像。

源码开发使用 `VERSE/.env.example` 创建 `VERSE/.env`，设置模型镜像所用的
`IMAGE_REPOSITORY` 和 `PLATFORM_VERSION`。前端开发需要 Node.js 22，执行
`npm ci --legacy-peer-deps`，再用 `npm --ignore-scripts run dev` 避免自动启动后端的 hook。
TarPass 细节见 [VERSE/tarpass/README.md](VERSE/tarpass/README.md)。

构建和发布见 [deploy/README.md](deploy/README.md)（离线包同目录的 `README.md`）。维护者更新 SurfGen adapter 时，
使用 `SURFGEN_BASE_IMAGE` 指定已发布模型镜像；DELETE 构建目前依赖维护者本地的
清理基础镜像 `genova/delete:1.0.1`。源码仓库不包含全部外部模型环境，正常安装使用 Zenodo 预构建镜像。
模型代码或权重更新由模型维护者提供新镜像，分发时保留上游许可证。

升级前等待任务完成并备份，获取新版本镜像及配套的 Compose 和配置模板。
校验并导入镜像，保留原实例密钥和其他实例专用配置，使用新版本对应的镜像仓库名和版本。
保持原 Compose 项目名，再执行 `up -d --no-build --pull never --wait`。不覆盖已经发布的版本标签，也不把版本回退视作数据库回退。
当前未提供自动跨版本数据库迁移流程。Git 提交和镜像发布是独立操作；
实例 `.env`、权重、数据卷及备份不应进入 Git。
