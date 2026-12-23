# Laxland-Icons 图标来源与许可说明

`Laxland-Icons` 是个人图标覆写层（overlay），通过 `index.theme` 的 `Inherits=Adwaita,hicolor`
引用系统已安装的图标主题，不复制或重新分发这些基础主题中的文件。

## 包含的第三方图标

| 文件 | 来源 | 许可证 | 说明 |
| --- | --- | --- | --- |
| `templates/fcitx-rime.svg` | [Simple Icons (`simple-icons:rime`)](https://simpleicons.org/) | CC0 1.0 Universal | 用于 Rime 输入法托盘图标（指示性使用）；保留原版内部字形与 `0 0 24 24` 视口，将外框圆角半径由 `2.27` 调整为 `5`（约 20.8%）并将填充色改为由 Noctalia 动态渲染的 `on_surface` 占位符 |
| `hooks/clash-verge/{common,sysproxy,tun}.png` | [Clash Verge Rev v1.5.0](https://github.com/clash-verge-rev/clash-verge-rev/tree/v1.5.0/src-tauri/icons)（`tray-icon.png`、`tray-icon-sys.png`、`tray-icon-tun.png`） | GPL-3.0 | 用于 Clash Verge Rev 常态 / 系统代理 / TUN 模式托盘图标；与 `clash-verge-rev/icon-hub` 的 `origin-colorful/` 字节一致，由钩子按收据静态投放到应用数据目录 |
