# Genova 前端开发

本文件面向界面源码开发。普通使用者可阅读 [项目主页](../README.zh-CN.md) 和平台内的使用指南；发布包部署者请阅读 [安装与迁移指南](../deploy/README.md)。

## 前端开发与构建

- 前端使用 Vue 3 和 Vite，默认开发入口为 `http://localhost:18001/genova/`。
- `npm run dev` 包含项目原有的 `predev` 环境启动检查，不是仅启动前端的命令。
- 仅修改界面时，使用已运行的 Vite 热更新即可；不需要重启后台服务。只验证前端时使用 `npm run build`。
- 独立监控前端使用 `npm run build:monitor` 构建。静态网页升级见 [监控说明](../deploy/monitoring/README.md#仅更新独立监控网页)。
- 类型检查使用 `npm run check:types`。测试与回归脚本在 `test` 分支维护。

依赖或 Vite 配置变化时，按实际变更范围更新前端环境。原有后台维护说明见 [源码维护参考](../deploy/MAINTENANCE.md)，不属于普通前端改动的必做步骤。
