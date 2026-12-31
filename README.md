# Codex 迁移工具 / Codex Migration Tool for Windows

[中文](#中文) · [English](#english) · [下载 / Download ZIP](https://github.com/Greenlobby/codex-migration-windows/raw/refs/heads/main/Codex-Migration-Windows.zip)

## 中文

这是一个独立的 Windows 图形工具，用于在两台电脑之间备份和恢复 Codex 的本地聊天、归档、项目关联和相关附件。如果项目目录变了，可以为每个项目指定新路径。

**运行要求**：Windows、64 位 Python 3.9、Tcl/Tk 和 Windows Python Launcher。完整解压上方的 ZIP 后，双击 `Start-Codex-Restore.cmd`。

1. **旧电脑**：完全退出 Codex 桌面端和命令行，打开工具，点击「在旧电脑备份…」，确认自动找到的数据目录，再选择备份保存位置。常用位置无结果时，工具会搜索本地固定磁盘，也可手动浏览。
2. **复制备份**：将整个备份文件夹复制到新电脑，保留其中的 `.codex` 子目录和 `codex-migration.json`。
3. **新电脑**：打开工具，选择备份并核对目标数据目录。如果项目搬到了别处，点击「项目目录…」填写新路径。可以先点「预览」，再退出 Codex 并点击「一键恢复」。

被替换的数据会保存在目标目录旁的 `codex-before-restore-*` 文件夹中。项目工作文件和登录凭据需单独处理。详见[中文使用说明](使用说明.md)。

## English

This standalone Windows GUI backs up and restores local Codex chats, archived sessions, project associations, and related attachments across computers. You can map each project to its new folder if it moved.

**Requirements:** Windows, 64-bit Python 3.9, Tcl/Tk, and the Windows Python Launcher. Extract the entire ZIP linked above, then double-click `Start-Codex-Restore.cmd`.

1. **Old PC:** Fully exit the Codex desktop app and CLI. Open the tool, select **Back up on the old PC** (「在旧电脑备份…」), confirm the automatically detected data folder, and choose a backup location. If the usual locations do not match, the tool searches local fixed drives and offers manual browsing.
2. **Copy the backup:** Move the entire backup folder to the new PC, including its `.codex` subfolder and `codex-migration.json`.
3. **New PC:** Open the tool, select the backup, and review the destination data folder. If a project moved, use **Project folders** (「项目目录…」) to enter its new path. You can select **Preview** (「预览」), then exit Codex and select **Restore** (「一键恢复」).

Replaced data is saved in a `codex-before-restore-*` folder next to the destination. Transfer project working files separately and sign in again on the new PC. The tool interface is in Chinese.

## 许可证 / License

[MIT](LICENSE)
