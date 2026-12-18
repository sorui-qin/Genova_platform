# Genova 安装与迁移

**[在线平台](http://cadd.zju.edu.cn/genova/) | [Docker 镜像（Zenodo）](https://zenodo.org/records/24141476) | [English installation guide](README.en.md)**

Genova 将蛋白准备、分子生成或优化及候选分子评价整合为端到端的分子设计平台。研究人员可以直接使用在线平台，也可以自行部署。

本地安装优先下载 Zenodo 离线镜像包，并使用包内配套的镜像、Compose 和配置模板完成部署。
本文件面向使用既有发布包的部署者。Zenodo 的发布包是固定版本快照；请使用该发布版本配套的文档和配置。

## 分发与迁移边界

接收方使用同一发布版本的镜像和配套配置，无需自行构建镜像。
预构建镜像通过 Zenodo 离线包分发；仅在另有配套镜像仓库时使用在线拉取。

迁移已有实例时，还需单独备份和恢复 PostgreSQL、共享 `data` 以及原密钥配置；仅迁移镜像不会迁移用户、任务与结果。
恢复已有加密与认证数据时应保留相关原密钥。密钥通过私密渠道转移，不放入通用分发包。
## 接收方安装

目标主机需要 Linux x86_64、Docker Engine、Docker Compose 2.30+、NVIDIA 驱动和
已配置的 NVIDIA Container Toolkit。GPU 需兼容现有 CUDA 12.1 推理环境。
DELETE 沿用已验证的 CUDA 11.3 / PyTorch 1.10.1 环境；其他 GPU 模块使用各自镜像内的环境。
不需要在宿主机安装 Node.js、Conda 或模型依赖。
SurfGen 当前仅完成 RTX 4070 实机验收，RTX 5060 / 50 系列不能据此认定兼容；环境核查与诊断命令见
[SurfGen GPU 兼容性检查](SURFGEN_COMPATIBILITY.md)。

### 下载并导入 Zenodo 发布包

从 [Zenodo](https://zenodo.org/records/24141476) 下载并解压完整发布包，
进入包含 `compose.yml`、`.env.example`、`SHA256SUMS` 和 `images.tar.gz` 的目录；新发布包另包含 `compose.cdi.yml` 与 `configure-gpu.sh`。
先校验文件并导入全部镜像：

```bash
sha256sum -c SHA256SUMS
docker image load -i images.tar.gz
```

### 配置实例

仍在解压后的安装目录执行。先生成独立配置，已有 `.env` 时不要覆盖：

```bash
test ! -e .env && cp .env.example .env
chmod 600 .env
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
```

将三次生成的值分别填入 `.env` 的 `POSTGRES_PASSWORD`、`REDIS_PASSWORD`、
`JWT_SECRET`。数据库与 Redis 的密码使用上述十六进制值，避免连接 URL 的转义问题。
`IMAGE_REPOSITORY` 和 `PLATFORM_VERSION` 保持包内模板的值，不混用其他发布版本的配置。已有实例迁移时保留原密钥。
默认网页端口为 `18001`，可通过 `WEB_PORT` 修改；数据库和 Redis 不暴露宿主机端口。
### 选择 GPU 分配方式并启动服务

导入镜像、配置 .env 后运行一次 `bash configure-gpu.sh`。默认优先实测 CDI，失败时验证传统 GPU 分配；两者均失败则保留原配置并报告错误。使用 `bash configure-gpu.sh cdi` 或 `bash configure-gpu.sh legacy` 可指定方式。脚本只更新本实例的 COMPOSE_FILE，不重启业务容器、不联网、不运行模型。源码开发在 VERSE/ 内执行 `bash ../deploy/configure-gpu.sh`。已有实例切换或迁移到新主机前须等待计算任务完成，再重新选择方式。后续命令沿用 .env 中的 COMPOSE_FILE，不显式用 `-f compose.yml` 覆盖它。

使用已导入的离线镜像启动，不访问镜像仓库：

```bash
if [ -f configure-gpu.sh ]; then bash configure-gpu.sh || exit 1; fi
docker compose --env-file .env config --quiet
docker compose --env-file .env up -d --no-build --pull never --wait
docker compose --env-file .env ps
```

打开 [http://localhost:18001/genova/](http://localhost:18001/genova/)，远程访问时替换为服务器地址。
API、文件下载和 WebSocket 通过同一入口代理。
公网部署应使用 HTTPS。额外配置反向代理时，应正确配置 Nginx 的可信代理地址，避免影响基于客户端 IP 的登录限流。
支持相关配置的版本可通过 `PUBLIC_BASE_URL` 指定含 `/genova` 的实际访问地址。

### 备选方式：通过镜像仓库安装

仅当维护者额外提供了镜像仓库及与镜像版本匹配的部署配置时，才使用此方式。
Zenodo 是公开镜像的主要分发渠道，不假定存在公共 Docker Registry。

```bash
docker compose --env-file .env config --quiet
docker compose --env-file .env pull
docker compose --env-file .env up -d --no-build --wait
```

## 数据持久化与升级

数据库、共享文件和 Redis 队列分别使用 `pgdata`、`data` 和 `redisdata` 命名卷。保留安装目录和 Compose 项目名，避免误用另一组空卷。
需要保留数据时，不要执行 `docker compose down -v`。升级和迁移前做好备份，并使用相应发布版本的配套文件。

重启服务无需重新导入镜像或配置数据库。

## 验证安装

核对 Compose 服务状态、配置端口和实际访问地址。确认平台网页可以加载，账户登录与会话功能正常。启用了独立监控的实例可按其说明检查监控网页。
安装检查与模型验收是不同事项；历史维护或实验记录不能视为当前版本的验收结果。

## 常见访问问题

如果网页无法打开，先核对访问地址、配置端口和前端服务状态。涉及运行环境或版本兼容性的问题，应使用对应发行版本的维护资料，不应直接套用旧版本的内部记录。

## Windows / WSL 2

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

将 Zenodo 发布包解压到 Ubuntu 文件系统中，例如 `~/genova`，按照 [接收方安装](#接收方安装) 和 [验证安装](#验证安装) 的说明安装。
Windows 浏览器访问 `http://localhost:18001/genova/`，镜像无需转换。
本版本尚未完成 WSL 端到端验收，需要在实际显卡上逐个验证模型。

参考：[Docker WSL](https://docs.docker.com/desktop/features/wsl/)、
[Docker GPU](https://docs.docker.com/desktop/features/gpu/)、
[NVIDIA WSL](https://docs.nvidia.com/cuda/wsl-user-guide/)。

## 账户恢复

支持账户恢复码的版本无需邮件服务。注册、访客转为正式账号或重置密码后，用户应保存平台提供的长期有效、仅可使用一次的恢复码。
已有正式账号可在「设置 → 账户安全」中补发或更换恢复码，需要确认当前密码。忘记密码时，在登录页输入注册邮箱、恢复码与新密码即可完成重置。改密或重置后，原有登录凭据失效。

如果用户没有恢复码且忘记密码，管理员须先核实账号归属，再生成 30 分钟内有效的一次性链接并私下转交。链接使用 `.env` 的 `PUBLIC_BASE_URL`（须含 `/genova`），与 ChatGPT 授权共用此配置。公网部署应使用 HTTPS。

```bash
docker compose --env-file .env exec backend-api python -m backend.password_reset user@example.com
```

## 保留账号、历史任务和上传文件的迁移

迁移镜像不等于备份数据。跨主机迁移先保持相同应用版本，数据库版本升级另行处理。
停止新提交，等待排队及运行任务完成，再停止应用写入。Redis 队列通过 `redisdata` 卷持久化，
执行中的模型进程仍不能跨主机恢复，迁移前必须排空任务。

### 来源是当前镜像部署

在来源部署目录执行，备份目录使用新的私有目录：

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

确认每条命令成功，再安全传输备份。正式切换期间保持来源应用停止，避免两边继续写入。
若仅演练备份，可通过 `docker compose --env-file .env up -d --no-build`
恢复来源服务。备份包含敏感数据和密钥，不能提交 Git 或放入公开分发包。

### 来源是旧的源码挂载部署

在旧仓库的 VERSE/ 内用 `docker compose` 停止其应用服务，
并使用相同 Compose 前缀执行上述 `pg_dump`。
旧版文件位于宿主机 `VERSE/data/`，需要打包目录内容：

```bash
tar -C VERSE/data -czf /path/to/private-backup/data.tar.gz .
```

私下保存 `VERSE/.env`。目标端以发布模板创建配置，迁移原数据库设置与 `JWT_SECRET`，
不要直接用开发 `.env` 覆盖发布配置。数据文件的容器路径仍保持 `/app/data`。

### 恢复到空目标实例

先准备相同版本镜像及部署文件，校验备份的 `SHA256SUMS`。
当前发布部署的 `instance.env` 可恢复为目标 `.env`；开发配置则按上一节映射。
使用目标机器适用的仓库地址，保留原实例密钥；重新选择该机器的 GPU 分配方式。
不要预先启动后端初始化数据库，也不要向已有业务数据库执行下面的恢复。

在目标部署目录执行：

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

用已有账号登录，检查历史任务和文件下载正常后，再停用旧主机。
数据库和文件必须来自同一次停止写入后的备份，不能混入目标原有数据。

## 可选监控

普通注册和访客绑定不会授予后台管理权限，独立监控使用单独的管理员账号。
普通安装无需监控服务。对于包含监控组件的发布版本，管理员可在平台安装完成后参照 [管理员监控安装说明](monitoring/README.md) 进行配置。监控组件和平台须使用匹配的版本。

## 许可证

发布包包含平台许可证 `LICENSE` 和 [第三方许可说明](THIRD_PARTY_LICENSES.md)。请遵守对应条款。
