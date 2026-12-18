# TarPass 实现参考

本文件面向模块维护者，记录现有接口、结果与指标语义。历史验证和性能对照已单独归档，不代表当前版本的重新验收。

TarPass 是 Genova 端到端分子设计流程中的候选分子评价框架。它接收分子生成或先导优化模块的结果，在平台的 Postprocessing 页面中完成评价，并提供结果管理和分析。

文中的回归测试和 benchmark 命令在 `test` 分支执行。

从 TarPass `aaf59c876eb2681d788a55ca46fcb629c7901fa5` 提取必要计算功能。
源码来源：https://github.com/sorui-qin/TarPass 。保留 MIT 许可证；SuCOS 和静电积分文件保留其上游来源标识。
不依赖原仓库的 `Targets`、benchmark CLI、pickle 文件或 Reference/Random 基准集合。

## 使用与部署

左侧 **Postprocessing** (`/postprocessing`) 选择自己的成功生成任务后提交；生成结果页的 **Open in Postprocessing** 自动选中源任务。左侧 **Results** (`/results`) 提供全部个人任务的类型/状态筛选和分页；后处理详情为 `/postprocessing/results?job_id=...`，旧详情链接自动跳转。
输入支持平台任务的三维／二维 SDF 和含 `smiles` 列的 CSV，优先使用 SDF；蛋白、对接框和参考配体继承源任务。非 3D 分子复用原项目 LigPrep 的 RDKit/MMFF → Open Babel MMFF94 流程生成构象，计算体积并参与性质前筛，通过后准备配体并对接；不执行原始姿态评分及原始 DockEval。流程为完整 MoleEval → 用户性质前筛（默认无条件，AND）→ 通过者的配体准备 → 对接及完整 DockEval；有有效原始三维姿态的记录额外执行原始姿态评分及完整 DockEval。被筛掉的记录保留性质和原因，全部淘汰时正常完成、不运行 Gnina/PLIP。缺少参考配体时相关三维比较标记不可用，不影响其他指标。
参考集合格式为 SDF 或每行首列 SMILES 的 `.smi` / `.txt`。无环分子的骨架相似度为空，不把两个空骨架当作完全相同。


在平台根目录执行：

```bash
docker compose -f VERSE/docker-compose.yml build worker-tarpass
docker compose -f VERSE/docker-compose.yml up -d --no-deps worker-tarpass
docker compose -f VERSE/docker-compose.yml restart backend-api backend-worker dispatcher worker-surfgen
```

维护前确认没有活跃任务。`tarpass/` 和 `genova_runtime/` 均挂载；源码变化重启 `worker-tarpass`，依赖和 Dockerfile 变化重新构建。
镜像默认下载 Gnina 1.3；已有可信的二进制 HTTP 缓存时，可通过构建参数 `GNINA_URL` 指定。
`TARPASS_CPUS=8`、`TARPASS_BATCH_SIZE=64` 为默认值。与 SurfGen 使用同一张 GPU，通过 `/app/data/.locks/gpu-0.lock` 互斥；CPU 评估不持锁。

## 指标语义与失败行为

- 前筛默认为空；用户设定的条件之间为 AND。后筛调整不触发重新计算。缺失值不能通过依赖该值的条件。
- 原始姿态保留重原子坐标。Gnina 输入在副本上按任务 pH 加氢/质子化；原始下载文件保留输入结构。
- 分子量使用 RDKit 平均分子量，Lipinski 记录标准四项阈值的违规数。区别于上游的精确质量和混合条件计数；旋转键单独展示。
- 质心偏移统一使用重原子；不因加氢数量不同而出现人工偏移。
- PLIP 氢键供体/受体以配体为视角。保留 TarPass 的盐桥并入合并氢键、π 堆积并入疏水接触规则。私有 PDB 副本重编号后映射回原始链、残基和插入码。
- 没有关键相互作用规则时匹配率为空；没有参考配体时三维参考比较为空。参考集合最近邻默认关闭，不计算 FCD 等集合级指标。
- Gnina 固定 `fast`、`rescore`、`exhaustiveness=8`、`num_modes=1`、`seed=42`，按其默认 CNN 排名选第一姿态。`affinity` 为 `minimizedAffinity`，另外保留 `cnn_score`、`cnn_affinity`，不能混用。
- 无效记录、前筛淘汰和单分子错误保留状态及原因；部分指标失败记为 `partial`。任务级故障进入 `failed`，原生成 Job 不变。全部正常前筛淘汰仍为成功。
- `manifest.json` 保存输入哈希、程序版本、命令、规则和分阶段耗时。保存每批中间输出用于定位错误；首期不自动恢复被中断的批次，重新提交会创建新 Job。

## 历史验证

见 [历史验证与性能记录](VALIDATION.md)，普通使用者无需阅读。
