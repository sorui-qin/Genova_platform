# 后端实现参考

本文件面向源码维护者，记录内部接口与服务实现。普通部署者请阅读 [安装与迁移指南](../../deploy/README.md)。

API 使用 `/api/v1`，入口为 `backend.main:app`；`python -m backend.worker` 负责 Outbox 投递、结果回写和文件清理，`python -m backend.workflow_worker` 负责工作流。

Workflow Worker 有待处理的工作流、会话或运行中的 Agent 轮次时，按 `WORKFLOW_POLL_SECONDS`（默认 1 秒）检查状态；没有待处理工作时按 `WORKFLOW_IDLE_POLL_SECONDS`（默认 5 秒，且不短于前者）检查。空闲时新工作可能需要等待至下一次检查。

`POST /api/v1/jobs` 必须传 `job_type`，仅接受 `protein_preparation`、`molecule_generation`、`property_optimization`、`molecule_postprocessing`。模型参数分别放入对应 `params` 子对象，文件使用 Dataset ID，不接收服务器路径。

- 分子生成：`params.molecule_generation.engine` 为 `surfgen` 或 `ecloudgen`。
- 先导优化：`params.property_optimization.engine` 为 `delete` 或 `epso`。
- 后处理：`params.postprocessing.source_job_id` 指向原生成任务。
- 蛋白准备使用 v2 preparation，生成使用已准备、校验通过的 v4 Context。

普通账号认证通过 Bearer JWT 或访客码；改密撤销旧访问令牌、刷新令牌和 WebSocket。独立监控使用安装时创建的管理员账号，通过本机专用凭据访问内部任务管理接口，普通账号及历史业务管理员标记不参与监控授权。

正式账号在注册、绑定访客账号或重置密码成功时取得一次性账户恢复码。数据库仅保存 `users.recovery_code_hash`；`GET /api/v1/auth/me` 返回是否已设置，不返回原码。已登录用户通过 `POST /api/v1/auth/recovery_code` 验证当前密码后重新生成，旧码立即失效。自助找回通过 `POST /api/v1/auth/recover_password` 提交邮箱、恢复码及两次新密码；密码更新、旧会话撤销和恢复码更换在同一事务中完成。访客恢复码保持原有用途，管理员人工重置链接仍由 `python -m backend.password_reset` 生成。

已有数据库启动时自动应用 `migrations/20261130_account_recovery.sql`（包括关闭自动建表的实例）。老用户没有恢复码时正常登录后在设置中生成即可。

删除先调用 `POST /api/v1/jobs/deletions/preview` 获取关联清单与签名确认令牌，再调用 `POST /api/v1/jobs/deletions`，传 `job_ids` 和 `confirmation_token`。确认后删除关联任务、会话与专属文件，保留原始输入。相关版本的变更背景见 [历史维护记录](../../deploy/HISTORY.md)，具体约定以当前实现和对应版本文档为准。

历史任务通过通用结果和文件接口读取，不提供旧模型的新任务入口。
