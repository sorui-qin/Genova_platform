# 独立管理员监控（可选） / Administrator monitoring (optional)

监控是可选组件，普通 Genova 部署默认不安装、不启动监控服务。只有需要监控的用户才需执行本说明的独立安装脚本并启用监控 Compose overlay。启用后，宿主机采集服务每 60 秒保存一次状态，独立 Web 服务负责登录和读取已有数据。两者均由 systemd 管理，开机自动启动，与 Genova 普通网站独立运行。它们使用 Python 3 标准库及当前的 SQLite 历史数据库，不需要额外的数据库、Grafana 或监控镜像。监控要求 Linux、systemd 247 或更新版本、rootful Docker，GPU 统计使用宿主机的 nvidia-smi。不安装监控不影响平台。

## 安装与升级

1. 使用原来的 Compose 项目名（`docker compose ls`），继续使用已有环境、镜像和数据卷。如果首次启用监控，需要当前版本的业务镜像支持采集和维护锁，并在空闲时重新创建相应容器。已启用监控的环境应按实际变更范围升级，继续使用现有挂载和历史数据。仅更新网页展示时不需要重启 backend-api；涉及监控后端接口的变更时，才需要同步升级对应后端服务和发布镜像。
2. 准备独立网页。离线发布包已包含 `monitoring/web/`。从源码开发时，在 `genova_frontend/` 执行 `npm run build:monitor`，安装脚本会找到 `dist-monitor/`。使用在线发布镜像时，可从相同版本的 frontend 镜像提取网页文件（在发布目录执行，前提是已经设置 IMAGE_REPOSITORY 和 PLATFORM_VERSION）：

   ```bash
   container=$(docker create "${IMAGE_REPOSITORY}:frontend-${PLATFORM_VERSION}")
   mkdir -p monitoring/web
   docker cp "$container:/opt/genova-monitor-web/." monitoring/web/
   docker rm "$container"
   ```

   该临时容器只用于复制静态文件，无需启动。完整安装或升级监控服务时使用安装脚本；仅更新独立网页时，按下文更新静态资源即可。
3. 在发布目录安装。以下使用 genova 项目名、普通网站端口 18001 和管理员邮箱示例，请换成自己的值。

   ```bash
   sudo bash monitoring/install.sh genova 18001 admin@example.com
   export GENOVA_MONITOR_ROOT=/var/lib/genova-monitor/genova
   # 先在 .env 的现有 COMPOSE_FILE 末尾追加 :monitoring/compose.monitoring.yml。
   docker compose -p genova config -q
   docker compose -p genova up -d --no-build
   ```

   已安装并连接 Tailscale 的服务器可在安装命令末尾加入 `--tailscale`。安装脚本会输出本机和私人网络访问地址。独立后台使用 18002 端口，业务 API 只在宿主机的 `127.0.0.1:18000` 提供给本地服务。无需配置公网端口、域名或额外的反向代理。Tailscale 节点地址发生变化时重新执行安装命令。

   开发环境从仓库根目录执行 `sudo bash deploy/monitoring/install.sh verse 18001 admin@example.com --tailscale`（按实际需要使用 --tailscale）。Compose 命令在 VERSE/ 内执行。安装后在对应项目的 .env 中保留 `GENOVA_MONITOR_ROOT=/var/lib/genova-monitor/项目名`，并在已有 COMPOSE_FILE 末尾加入监控 overlay；不要覆盖已选定的 CDI 配置。例如 CDI 发布环境为 `COMPOSE_FILE=compose.yml:compose.cdi.yml:monitoring/compose.monitoring.yml`，传统方式省略 `compose.cdi.yml`。开发环境使用 `docker-compose.yml:../deploy/compose.cdi.yml:../deploy/monitoring/compose.monitoring.yml`（传统方式同样省略 CDI）。后续在该 Compose 目录使用 docker compose 即可，Vite 的开发启动脚本也会读取这份配置。
4. 首次安装会创建唯一的管理员账号，并在 `/var/lib/genova-monitor/项目名/first-login.txt` 保存邮箱和随机生成的初始密码。只有安装命令的本机执行用户能够读取该文件（root 安装则为 root）。请将密码保存到自己的密码管理器中。重复安装保留已有账号和密码，并自动配置监控与业务后端的专用凭据。管理员无需在普通网站注册，也无需手动授予业务管理员权限。

### 仅更新独立监控网页

如果改动只涉及界面布局、样式或文案，且未改变监控接口，可以单独更新静态网页：

1. 从源码构建时，在 `genova_frontend/` 执行 `npm run build:monitor`，生成 `dist-monitor/`；也可使用对应版本的发布网页包。
2. 在已有安装目录 `/usr/local/share/genova-monitor/项目名/` 中先同步新网页引用的静态资源，确认文件完整后再原子替换 `index.html`。保留旧的带内容哈希的资源文件，避免已打开的页面暂时无法加载原版本资源。
3. 刷新监控网页，确认入口和新版资源可以正常访问。Web 服务会按请求读取静态文件，因此无需重新执行完整安装脚本，也无需重启监控采集、Web 服务、backend-api 或 Worker。

如果同时修改了监控服务程序或后端接口，应按对应服务的升级要求处理，不能只替换网页。

## 日常访问

- 在服务器本机打开 `http://localhost:18002/`。远程时在自己的电脑连接 Tailscale，再打开安装时提供的 `http://服务器的Tailscale地址:18002/`。页面要求独立的监控邮箱和密码。
- 登录一次即可访问全部五个栏目。任务管理通过本机专用授权连接查询和取消计算任务，无需再次输入 Genova 密码。任务列表只读取必要的名称、状态、时间和计数等信息，避免传输大量原始计算参数与结果。监控登录有效期为 12 小时。退出监控后台清除该登录状态，普通网站的个人用户登录状态独立保留。
- 普通前台、业务 API 或数据库发生故障时，仍可以登录监控后台，查看主机、容器、GPU、告警和历史数据。业务数据不可用或过期时会在页面提示；任务查询和取消需要可用的业务 API 与数据库。
- 任务详情按需读取失败子任务的 Worker、失败时间和已保存的原始异常提示。管理员可以手动点击「查看执行日志错误」，仅读取对应失败子任务的已知日志文件末尾（每个文件最多 32 KiB），展示有限的错误提示。不扫描任务树、不轮询日志；省略完整命令与堆栈，并过滤常见敏感字段。历史日志已清理或没有错误记录时会明确提示。
- 「监控总览」和「系统与服务」的服务列表区分宿主机 GPU 检查、Worker 内 GPU 可见性和 CUDA 实际验证。展开状态可以查看各自的检查时间及原始错误提示；点击「验证 CUDA」直接执行宿主机 GPU、容器 GPU 可见性及轻量 CUDA 实际计算检查，不再弹出确认窗口或要求填写原因。
- 任务取消使用原有停止逻辑，取消单个任务与取消关联工作流分别确认。安全重启限于业务 Worker 和 Dispatcher，登录后的管理员可直接点击「安全重启」，无需再次确认或填写原因。服务端仍暂停领取新工作后最多等待 30 秒，服务忙碌时拒绝重启。GPU Worker 重启确认后，在保护任务的维护锁下立即检查宿主机 GPU、容器 GPU 可见性及 CUDA 实际计算；共享 GPU 忙碌时，先恢复容器服务，等待空闲后自动补做检查。连续重启时优先完成已提交的重启操作，再串行连续验证，无需等下一轮分钟采集。等待时记录具体 Worker 和原因；延期验证关联保存在原有 SQLite，重复点击返回同一操作。服务行显示最近一次操作的实时阶段、结果和错误提示，也可在「告警与运维」查看完整操作记录。仅在页面可见且操作进行中（含延期）时每 2 秒读取该操作记录；不轮询容器运行日志。数据库、Redis、API 和普通前端由宿主机管理员维护。

修改或忘记监控密码时，在服务器终端执行（以 genova 为例）：

```bash
sudo python3 /usr/local/lib/genova-monitor/web.py --root /var/lib/genova-monitor/genova --reset-password
sudo systemctl restart genova-monitor-web@genova.service
```

按提示输入长度为 8–128 个字符的新监控密码两次。重启网页服务会使原来的监控会话失效，不会中断计算服务。

## 数据和维护

总览显示最近一分钟的访问和 API 指标、资源、服务、队列及告警。活跃账号以近五分钟实际认证请求估计，活跃浏览器以页面访问估计。UV 是按 UTC 日去重的轮换浏览器标识。P95 为 API 返回响应头耗时的分桶估计。GPU 监控复用宿主机每分钟的设备统计，并为运行中的 GPU Worker 每 5 分钟执行一次容器内 `nvidia-smi`，新启动的容器立即安排检查。实际 CUDA 验证只在启动、GPU 可见性发生变化、上次验证失败后（至少间隔 15 分钟且 GPU 可见），或管理员手动触发时执行。每次只验证一个 Worker；周期性后台验证避开已有排队或处理中的任务，重启或手动请求的延期验证由现有控制线程连续处理。对于已通过心跳证明维护锁能力的同一个容器 ID，实际维护锁即可判断是否空闲，不必等待下一次心跳；新容器身份则仍须先确认维护能力。若共享 GPU 的任务锁未释放，最多等待 6 秒后退出，5 秒起逐步延长至最多 30 秒再尝试，仅在存在待验项时安排重试，不反复运行 GPU 检查。计算验证本身限时 20 秒，不加载模型、不强制中断任务。带 PyTorch 的 Worker 运行一个小张量运算，未安装 PyTorch 的 TarPass 使用 CUDA 驱动完成设备内存读写。GPU 可见性恢复不代表实际计算已恢复；相应检查通过后才解除对应告警。监控不自动重启容器，不持续读取执行日志。每小时共享数据目录体积统计以低优先级执行并限制 30 秒，失败保留上次统计值和时间。监控不计算文件哈希。

容器 CPU 按两次约 60 秒间隔的 Linux cgroup 累计 CPU 时间之差计算平均值，100% 表示占满一个逻辑核心。首次采集、容器重启及计数器暂不可读时没有有效平均值，页面显示缺失。升级前的历史 CPU 数据仍保留原来的短时采样口径。

```bash
sudo systemctl status genova-monitor@genova genova-monitor-web@genova
sudo journalctl -u genova-monitor@genova -n 30 --no-pager
sudo journalctl -u genova-monitor-web@genova -n 30 --no-pager
```

SQLite 历史在 `/var/lib/genova-monitor/项目名/history/`，保存近 24 小时分钟样本和其余至 14 天的小时聚合，目标不超过 256 MiB。迁移同一实例时可单独备份该目录与 `web-auth/account.json`，后者保存管理员密码的加盐哈希。目标机器恢复该账号配置后用原管理员邮箱执行安装程序，即可自动建立本机专用授权。为其他用户安装全新实例时，由他们指定自己的邮箱创建新账号即可。初始密码文件和本机专用凭据不随发布包分发。

Web 服务以专用非 root 用户运行。主机监控与服务操作通过现有 Unix socket，任务管理通过只供本机访问的业务后端专用路由。安装器生成随机凭据，保存在 root 保护的目录中，并由 systemd 提供给 Web 服务。凭据不进入浏览器、`.env` 或普通登录系统，只授权任务查询和取消。操作记录统一使用独立管理员身份。业务容器原有维护锁继续保护计算任务。

如果重启过程中失联，已提交的维护标记保持暂停，直到采集服务恢复并确认结果。遇到容器身份变化或结果未知时，由宿主机管理员核实。停用监控前确认无进行中的运维操作，停止 genova-monitor-web@项目名，从 .env 移除监控 overlay 配置并使用原 Compose 配置重新创建相关容器，随后停止 genova-monitor@项目名。历史数据保留。

## English summary

For a static-only UI update with unchanged API contracts, publish the rebuilt web assets to the existing static directory and replace the entry HTML after the assets are available. Keep older hashed assets for open tabs. Do not rerun the full installer or restart backend, collector, web, or worker services solely for this UI update.

The optional collector and independent administrator website require Linux, rootful Docker and systemd 247 or later. Use the same Compose project and existing application data. Run `sudo bash monitoring/install.sh PROJECT WEB_PORT ADMIN_EMAIL [--tailscale]` with the bundled static website. The installer creates one administrator, a private first-login file and a scoped credential for the local business API. Open `http://localhost:18002/` or the printed Tailscale IPv4 URL. One sign-in covers all five tabs; no business administrator grant or second login is required. Monitoring and its login work independently of the ordinary frontend, API and PostgreSQL. The collector retains the bounded 14-day history, and safe worker operations use the existing maintenance locks. The Web service runs as an unprivileged account without Docker access.
