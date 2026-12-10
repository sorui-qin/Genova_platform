<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">
    <img src="genova_frontend/public/genova-logo.svg" alt="Genova logo" width="320">
  </a>
</p>

<h1 align="center">Genova：基于结构的分子生成与优化一体化平台，支持智能体辅助工作流</h1>

<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">在线平台</a> |
  <a href="https://zenodo.org/records/24141476">Docker 镜像（Zenodo）</a> |
  <a href="#本地安装">本地安装</a> |
  <a href="README.md">English</a>
</p>

## 平台简介

**Genova 是基于结构的分子设计一体化科研平台。**
平台整合蛋白准备、分子生成或优化，以及候选分子评价，形成端到端的研究流程。
Genova 集成 SurfGen、ECloudGen、DELETE 和 EPSO，并结合 TarPass 评价框架，支持在线使用和本地部署。

## 主要功能

**蛋白准备 → 从头分子生成或先导优化 → 评价与筛选**

| 功能模块     | 模型与工具         | 研究用途                                     |
| ------------ | ------------------ | -------------------------------------------- |
| 蛋白准备     | Protein Context    | 准备蛋白结构和结合口袋，作为后续计算的输入。 |
| 从头分子生成 | SurfGen、ECloudGen | 根据靶蛋白结构生成候选分子。                 |
| 先导优化     | DELETE、EPSO       | 基于蛋白结构探索已有配体的改造方案。         |
| 评价与筛选   | TarPass            | 评估和整理候选分子，辅助后续分析。           |

各模块统一在「数据资源」和「任务与结果」中管理文件与任务。研究人员可以查看计算输入与参数、跟踪任务状态，
并根据模块下载 CSV 或 SDF 格式的分子结果。

### 智能体助手

Genova 提供图形界面及对话式助手。用户可在界面中审阅拟执行操作和确认提示。
各页面与控件的使用说明见平台内的「使用指南」。

## 本地安装

请阅读与下载发布包相配套的安装说明。发布包是固定版本快照，源码仓库可能包含后续更新，不要混用不同版本的文档和配置。

- [中文安装与迁移指南](deploy/README.md)
- [English installation and migration guide](deploy/README.en.md)
- [可选管理员监控](deploy/monitoring/README.md)

## 文档导航

### 开发与维护

以下文档记录源码实现及历史维护工作，普通使用者和发布包接收方无需阅读。

<a id="gpu-排障系统升级后容器无法使用-cuda"></a>

| 文档 | 内容 |
| --- | --- |
| [前端开发](genova_frontend/README.md) | 界面开发与构建验证 |
| [源码维护参考](deploy/MAINTENANCE.md) | 维护者原有技术说明 |
| [历史维护记录](deploy/HISTORY.md) | 版本更新和历史故障记录 |
| [历史 GPU 排障参考](deploy/MAINTENANCE.md#gpu-排障系统升级后容器无法使用-cuda) | 维护者的环境排障记录 |
| [后端](VERSE/backend/README.md) | 内部接口与服务实现 |
| [Runtime](VERSE/genova_runtime/README.md) | 内部运行实现参考 |
| [TarPass](VERSE/tarpass/README.md) | 模块实现参考 |
| [历史验证记录](VERSE/tarpass/VALIDATION.md) | 已归档的验证与性能对照 |

## 许可证

Genova 自有平台代码仅供非商业研究和教育使用，允许课题组内部部署和修改。
商业使用和对外再分发需事先取得书面授权。第三方组件仍遵循各自的许可证。
详见 [平台许可证](LICENSE) 和 [第三方许可说明](deploy/THIRD_PARTY_LICENSES.md)。
