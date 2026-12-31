"""Windows window for the Codex backup restore workflow."""

import csv
import os
from pathlib import Path, PureWindowsPath
import queue
import sqlite3
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import restore_codex
import codex_backup


class RestoreWindow:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.project_maps = {}
        self.busy = False
        root.title("Codex 恢复工具")
        root.geometry("780x595")
        root.minsize(640, 545)
        root.protocol("WM_DELETE_WINDOW", self.close)

        panel = ttk.Frame(root, padding=22)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(9, weight=1)
        ttk.Label(panel, text="恢复 Codex 聊天记录", font=("Microsoft YaHei UI", 19, "bold")).grid(
            row=0, columnspan=3, sticky="w", pady=(0, 6)
        )
        ttk.Label(panel, text="选择备份并填写原电脑路径。正式恢复前，请完全退出 Codex。").grid(
            row=1, columnspan=3, sticky="w", pady=(0, 13)
        )

        profile = str(Path.home())
        default_backup = Path(__file__).with_name("CodexBackup")
        fields = [
            ("备份目录", str(default_backup) if default_backup.is_dir() else "", True),
            ("目标 Codex 目录", str(codex_backup.data_home()), True),
            ("原 Windows 用户目录", "", False),
            ("原 Codex 目录（可选）", "", False),
            ("新 Windows 用户目录", profile, True),
        ]
        self.values = []
        self.controls = []
        for row, (label, value, browse) in enumerate(fields, start=2):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            variable = tk.StringVar(value=value)
            self.values.append(variable)
            entry = ttk.Entry(panel, textvariable=variable)
            entry.grid(row=row, column=1, columnspan=1 if browse else 2, sticky="ew", pady=4)
            self.controls.append(entry)
            if browse:
                button = ttk.Button(panel, text="浏览…", command=lambda v=variable: self.browse(v))
                button.grid(row=row, column=2, padx=(8, 0), pady=4)
                self.controls.append(button)

        ttk.Label(panel, text=r"原用户目录示例 C:\Users\OldUser。原 Codex 目录留空时使用其下的 .codex。").grid(
            row=7, columnspan=3, sticky="w", pady=(4, 15)
        )
        actions = ttk.Frame(panel)
        actions.grid(row=8, columnspan=3, sticky="ew", pady=(0, 12))
        self.status = tk.StringVar(value="等待操作")
        ttk.Label(actions, textvariable=self.status).pack(side="left")
        for label, apply in [("一键恢复", True), ("预览", False)]:
            button = ttk.Button(actions, text=label, command=lambda mode=apply: self.start(mode))
            button.pack(side="right", padx=(8, 0))
            self.controls.append(button)

        log_panel = ttk.Frame(panel)
        log_panel.grid(row=9, columnspan=3, sticky="nsew")
        self.log = tk.Text(log_panel, height=8, wrap="word", state="disabled", font=("Microsoft YaHei UI", 10))
        scrollbar = ttk.Scrollbar(log_panel, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        backup_button = ttk.Button(actions, text="在旧电脑备份…", command=self.open_backup)
        backup_button.pack(side="right", padx=(8, 0))
        self.controls.append(backup_button)
        project_button = ttk.Button(actions, text="项目目录…", command=self.edit_projects)
        project_button.pack(side="right", padx=(8, 0))
        self.controls.append(project_button)
        self.controls[0].focus_set()
        threading.Thread(target=self.detect_installation, daemon=True).start()
        root.after(150, self.poll_installation)
        if default_backup.is_dir():
            self.load_manifest(default_backup)

    def detect_installation(self):
        try:
            self.installation = codex_backup.installations()
        except (OSError, KeyError):
            self.installation = []

    def poll_installation(self):
        if not hasattr(self, "installation"):
            self.root.after(150, self.poll_installation)
            return
        location = self.installation[0] if self.installation else "未自动找到"
        self.root.title(f"Codex 迁移工具 ｜ 安装位置 {location}")

    def load_manifest(self, folder):
        try:
            manifest = codex_backup.read_manifest(folder)
            if manifest:
                self.values[2].set(manifest["old_profile"])
                self.values[3].set(manifest["old_codex_home"])
        except (OSError, ValueError, KeyError) as error:
            messagebox.showwarning("备份路径信息", str(error), parent=self.root)


    def edit_projects(self):
        try:
            source = Path(self.values[0].get().strip().strip('"')).resolve()
            if not self.values[0].get().strip():
                raise ValueError("请先选择备份目录。")
            roots = codex_backup.project_directories(source)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            messagebox.showerror("项目目录", str(error), parent=self.root)
            return

        saved = self.project_maps.get(source, {})
        mappings = {old: saved.get(old, "") for old in dict.fromkeys([*roots, *saved])}
        dialog = tk.Toplevel(self.root)
        dialog.title("项目目录映射")
        dialog.geometry("1000x460")
        dialog.transient(self.root)
        dialog.grab_set()
        panel = ttk.Frame(dialog, padding=14)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="双击项目行可编辑。新目录留空时沿用默认路径转换。").pack(anchor="w", pady=(0, 8))
        table = ttk.Treeview(panel, columns=("old", "new"), show="headings", selectmode="browse")
        table.heading("old", text="旧项目目录")
        table.heading("new", text="当前项目目录")
        scrollbar = ttk.Scrollbar(panel, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        toolbar = ttk.Frame(panel)
        toolbar.pack(side="bottom", fill="x", pady=(8, 0))
        scrollbar.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)

        def update():
            table.delete(*table.get_children())
            for old, new in mappings.items():
                table.insert("", "end", values=(old, new))

        def edit(existing=None):
            editor = tk.Toplevel(dialog)
            editor.title("编辑项目目录" if existing else "添加项目目录")
            editor.transient(dialog)
            editor.grab_set()
            fields = ttk.Frame(editor, padding=14)
            fields.pack(fill="both", expand=True)
            old = tk.StringVar(value=existing or "")
            new = tk.StringVar(value=mappings.get(existing, ""))
            for row, (label, variable) in enumerate((("旧项目目录", old), ("当前项目目录", new))):
                ttk.Label(fields, text=label).grid(row=row, column=0, sticky="w", pady=4)
                ttk.Entry(fields, textvariable=variable, width=65).grid(row=row, column=1, padx=8)
            ttk.Button(fields, text="浏览…", command=lambda: self.browse(new)).grid(row=1, column=2)

            def close_editor():
                editor.destroy()
                dialog.grab_set()

            def save_row():
                original, current = (value.get().strip().strip('"') for value in (old, new))
                for value in (original, current) if current else (original,):
                    path = PureWindowsPath(value)
                    if not path.is_absolute() or path == PureWindowsPath(path.anchor) or ".." in path.parts:
                        messagebox.showerror("项目目录", "请输入有效的 Windows 绝对目录路径。", parent=editor)
                        return
                original = str(PureWindowsPath(original))
                if any(key != existing and key.casefold() == original.casefold() for key in mappings):
                    messagebox.showerror("项目目录", "该旧目录已在表格中。", parent=editor)
                    return
                if existing and existing != original:
                    del mappings[existing]
                mappings[original] = str(PureWindowsPath(current)) if current else ""
                update()
                close_editor()

            ttk.Button(fields, text="确定", command=save_row).grid(row=2, column=2, pady=(10, 0))
            editor.protocol("WM_DELETE_WINDOW", close_editor)

        def edit_selected():
            if table.selection():
                edit(table.item(table.selection()[0], "values")[0])

        def save():
            self.project_maps[source] = mappings
            dialog.destroy()

        ttk.Button(toolbar, text="添加项目…", command=edit).pack(side="left")
        ttk.Button(toolbar, text="编辑选中项…", command=edit_selected).pack(side="left", padx=8)
        ttk.Button(toolbar, text="保存映射", command=save).pack(side="right")
        table.bind("<Double-1>", lambda event: edit_selected())
        update()

    def open_backup(self):
        try:
            source = codex_backup.automatic_backup_source()
        except OSError:
            source = None
        if source is not None:
            self.choose_backup_source([source])
            return

        def search():
            try:
                matches = codex_backup.search_backup_sources()
            except OSError:
                matches = []
            self.events.put(("sources", matches))

        self.begin_work("正在搜索本地磁盘…", search)

    def choose_backup_source(self, matches):
        source = None
        if matches:
            suggested = matches[0]
            text = f"找到 Codex 数据目录：\n{suggested}\n\n请完全退出 Codex。"
            if len(matches) > 1:
                text += f"\n共找到 {len(matches)} 个目录，可选择其他位置。"
            answer = messagebox.askyesnocancel(
                "在旧电脑备份", text + "\n\n使用这个目录？选择「否」可浏览其他目录。",
                parent=self.root,
            )
            if answer is None:
                return
            if answer:
                source = suggested
        else:
            messagebox.showinfo(
                "在旧电脑备份", "常用位置和本地磁盘搜索未找到 Codex 数据。请浏览选择数据目录。",
                parent=self.root,
            )
        if source is None:
            source = filedialog.askdirectory(
                parent=self.root, title="选择旧电脑的 Codex 数据目录",
                initialdir=matches[0].parent if matches else Path.home(),
            )
            if not source:
                return

        destination = filedialog.asksaveasfilename(
            parent=self.root, title="指定新建的备份文件夹名称", initialfile="CodexBackup",
        )
        if not destination:
            return

        def run():
            try:
                codex_backup.backup(
                    Path(source), Path(destination), str(Path.home()), ensure_codex_closed,
                    lambda line: self.events.put(("log", line)),
                )
            except Exception as error:
                self.events.put(("error", str(error)))
            else:
                self.events.put(("done", "备份完成，请将整个备份文件夹复制到新电脑。"))

        self.begin_work("正在备份…", run)

    def browse(self, variable):
        current = Path(variable.get().strip() or Path.home())
        initial = current if current.is_dir() else current.parent
        selected = filedialog.askdirectory(parent=self.root, initialdir=initial)
        if selected:
            variable.set(str(Path(selected)))
            if variable is self.values[0]:
                self.load_manifest(Path(selected))

    def start(self, apply):
        try:
            source, destination, old_profile, old_codex, new_profile = [
                value.get().strip().strip('"') for value in self.values
            ]
            if not old_profile and source:
                manifest = codex_backup.read_manifest(Path(source))
                old_profile = manifest.get("old_profile", "")
                old_codex = old_codex or manifest.get("old_codex_home", "")
                self.values[2].set(old_profile)
                self.values[3].set(old_codex)
            for label, value in [
                ("备份目录", source), ("目标 Codex 目录", destination),
                ("原 Windows 用户目录", old_profile), ("原 Codex 目录", old_codex or old_profile),
                ("新 Windows 用户目录", new_profile),
            ]:
                path = PureWindowsPath(value)
                if not path.is_absolute() or path == PureWindowsPath(path.anchor) or ".." in path.parts:
                    raise ValueError(f"请输入有效的{label}绝对路径。")
            source, destination = restore_codex.resolve_directories(Path(source), Path(destination))
            if not source.is_dir():
                raise ValueError("找不到备份目录。")
            if destination.exists() and not destination.is_dir():
                raise ValueError("目标路径必须是目录。")
            if not destination.parent.is_dir():
                raise ValueError("目标 Codex 目录的上一级目录必须已存在。")
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("请检查路径", str(error), parent=self.root)
            return

        if apply and not messagebox.askokcancel(
            "确认恢复",
            f"将替换下列目录中的相关聊天和项目数据，并将被替换的数据备份到同级目录。\n\n{destination}\n\n"
            "请确认 Codex 已完全退出，再点击确定。",
            parent=self.root,
        ):
            return

        self.begin_work(
            "正在恢复…" if apply else "正在预览…", self.run,
            (source, destination, old_profile, old_codex, new_profile, apply,
             tuple((old, new) for old, new in self.project_maps.get(source, {}).items() if new)),
        )

    def begin_work(self, status, target, args=()):
        self.busy = True
        for control in self.controls:
            control.state(["disabled"])
        self.status.set(status)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        threading.Thread(target=target, args=args, daemon=True).start()
        self.root.after(100, self.poll)

    def run(self, source, destination, old_profile, old_codex, new_profile, apply, project_paths):
        try:
            if apply:
                ensure_codex_closed()
            restore_codex.restore(
                source, destination, old_profile, old_codex, new_profile, apply,
                report=lambda line: self.events.put(("log", line)),
                before_install=ensure_codex_closed,
                project_paths=project_paths,
            )
        except Exception as error:
            self.events.put(("error", str(error)))
        else:
            self.events.put(("done", "恢复完成，可以重新启动 Codex。" if apply else "预览完成。"))

    def poll(self):
        while not self.events.empty():
            kind, line = self.events.get_nowait()
            if kind == "sources":
                self.busy = False
                self.status.set("等待操作")
                for control in self.controls:
                    control.state(["!disabled"])
                self.choose_backup_source(line)
                return
            self.log.configure(state="normal")
            self.log.insert("end", line + "\n")
            self.log.see("end")
            self.log.configure(state="disabled")
            if kind != "log":
                self.busy = False
                self.status.set("操作失败" if kind == "error" else line)
                for control in self.controls:
                    control.state(["!disabled"])
        if self.busy:
            self.root.after(100, self.poll)

    def close(self):
        if self.busy:
            messagebox.showinfo("操作进行中", "请等待当前操作完成后再关闭窗口。", parent=self.root)
        else:
            self.root.destroy()


def ensure_codex_closed():
    tasklist = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
    result = subprocess.run(
        [str(tasklist), "/FO", "CSV", "/NH"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=20,
    )
    names = {row[0].casefold() for row in csv.reader(result.stdout.decode("ascii", errors="replace").splitlines()) if row}
    if "codex.exe" in names:
        raise RuntimeError("仍检测到 Codex 进程。请完全退出 Codex 桌面端和命令行，再重试。")


def main():
    restore_codex.add_local_dependencies()
    root = tk.Tk()
    RestoreWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
