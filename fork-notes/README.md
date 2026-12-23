# Fork 开发记录

本目录保存个人 fork 的开发与验收历史，不作为项目现行契约或任务台账。
维护规则见 [本 fork 规则](../llms-wiki/fork-rules.md#本-fork-增量约定)；
整个目录仅保留在个人 fork，不随上游 PR 导出。

- [Ubuntu 兼容开发与验收](2026-10-25-ubuntu-compatibility.md)：2026-10-24 至 25 日的依赖调查、Plasma/Niri 验证、故障定位及恢复点。
- [本机配置命令接管与冲突](2026-10-27-local-config-adoption.md)：2026-10-27 的单元接管、个人预设、`on` / `update` 冲突与恢复边界。
- [管理生命周期审查与修复方向](2026-10-27-management-lifecycle-audit.md)：2026-10-27 的管理与兼容审查，含两部分提交要求、交互界面变更报告和验收方案；干净 Ubuntu 虚拟机及恢复点已准备，已获授权开始实施。
- [管理生命周期修复与 Ubuntu 流程验收](2026-10-27-lifecycle-acceptance.md)：本轮实现、分批提交、验证证据与完整交互变化清单（已完成、冻结）。
- [本机 Greeter 与 SDDM 恢复](2026-10-28-local-greeter.md)：本机安装与切换状态，以及普通恢复和文本控制台应急恢复方法。
- [多平台环境与桌面仓库重构需求](2026-12-22-env-architecture-requirements.md)：跨平台 `chezmoi` 个人仓与 Nyxuri 桌面仓双仓边界、Rime 词库同步、tar/AppImage 治理与个人脚本收口需求（2026-12-22 已定稿）。
- [Laxland 桌面仓独立改造方案（Phase 3）](2026-12-23-laxland-phase3-plan.md)：全栈改名 `laxland`、模块裁留、三 WM 键位对齐、`nautilus`/`mpv` 新插件、`fish`/`kitty` 升级与 Fedora 第三方源交互预检落地方案（2026-12-23 对齐）。
