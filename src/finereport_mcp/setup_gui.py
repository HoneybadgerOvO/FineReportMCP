"""FineReport MCP 桌面可视化配置向导（基于 Python 标准库 tkinter/ttk）。"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any

from .config import _parse_env_file, get_app_root
from .setup_cli import (
    _build_mcp_entry,
    _client_config_path,
    _detect_default_fr_home,
    apply_setup_config,
    format_doctor_report,
    run_doctor,
)


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _open_directory(path: Path) -> None:
    target = path if path.is_dir() else path.parent
    target.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


class SetupGuiApp:
    """FineReport MCP 中文图形配置界面。"""

    def __init__(
        self,
        root: tk.Tk,
        *,
        env_path: Path | None = None,
        python_exe: str = "",
        server_exe: str = "",
    ) -> None:
        self.root = root
        self.is_frozen = bool(getattr(sys, "frozen", False))
        self.env_path = (env_path or (get_app_root() / ".env")).expanduser()
        self.python_exe = python_exe.strip()
        self.server_exe = server_exe.strip()
        if not self.server_exe and self.is_frozen and not self.python_exe:
            self.server_exe = str(Path(sys.executable).resolve())
        if not self.python_exe and not self.server_exe:
            self.python_exe = sys.executable

        existing = _parse_env_file(self.env_path)
        default_fr_home = _detect_default_fr_home(existing)
        default_rep = existing.get("FR_REPORTLETS_DIR") or (
            str(Path(default_fr_home) / "webapps" / "webroot" / "WEB-INF" / "reportlets")
            if default_fr_home
            else ""
        )
        default_db = existing.get("FR_DEMO_DB") or (
            str(Path(default_fr_home) / "webapps" / "webroot" / "help" / "FRDemo.db")
            if default_fr_home
            else ""
        )
        default_url = existing.get("FR_BASE_URL") or "http://localhost:8075/webroot/decision"

        self.frm_skill_dir = existing.get("FR_FRM_SKILL_DIR", "")
        self.var_fr_home = tk.StringVar(value=default_fr_home)
        self.var_reportlets = tk.StringVar(value=default_rep)
        self.var_demo_db = tk.StringVar(value=default_db)
        self.var_base_url = tk.StringVar(value=default_url)
        self.var_username = tk.StringVar(value=existing.get("FR_USERNAME", ""))
        self.var_password = tk.StringVar(value=existing.get("FR_PASSWORD", ""))
        self.var_show_pwd = tk.BooleanVar(value=False)
        self.var_dsn = tk.StringVar(value=existing.get("FR_READONLY_DSN", ""))

        self.var_client_antigravity = tk.BooleanVar(value=True)
        self.var_client_workbuddy = tk.BooleanVar(value=True)
        self.var_client_claude = tk.BooleanVar(value=False)
        self.var_path_status = tk.StringVar(value="")

        self._busy = False
        self._build_ui()
        self._refresh_path_status()

        self.var_fr_home.trace_add("write", lambda *_: self._refresh_path_status())
        self.var_reportlets.trace_add("write", lambda *_: self._refresh_path_status())
        self.var_demo_db.trace_add("write", lambda *_: self._refresh_path_status())

    def _build_ui(self) -> None:
        self.root.title("FineReport MCP 可视化配置工具")
        self.root.geometry("800x710")
        self.root.minsize(720, 620)

        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")

        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(5, weight=1)

        # 顶部信息栏
        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(0, weight=1)

        ttk.Label(
            header,
            text="FineReport MCP 可视化配置工具",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w")

        mode_label = (
            f"运行模式：独立版 EXE（无需 Python）  |  配置输出：{self.env_path}"
            if self.server_exe
            else f"运行模式：Python 环境 ({Path(self.python_exe).name})  |  配置输出：{self.env_path}"
        )
        ttk.Label(header, text=mode_label, foreground="#4b5563").grid(
            row=1, column=0, sticky="w", pady=(2, 0)
        )

        # 区块 1：FineReport 目录配置
        sec1 = ttk.LabelFrame(outer, text=" 1. FineReport 安装与模板路径 ", padding=10)
        sec1.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        sec1.columnconfigure(1, weight=1)

        ttk.Label(sec1, text="FineReport 安装目录:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(sec1, textvariable=self.var_fr_home).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Button(sec1, text="浏览...", width=9, command=self._browse_fr_home).grid(
            row=0, column=2, padx=(6, 0), pady=3
        )

        ttk.Label(sec1, text="模板目录 (reportlets):").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(sec1, textvariable=self.var_reportlets).grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Button(sec1, text="浏览...", width=9, command=self._browse_reportlets).grid(
            row=1, column=2, padx=(6, 0), pady=3
        )

        ttk.Label(sec1, text="内置演示库 (FRDemo.db):").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(sec1, textvariable=self.var_demo_db).grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Button(sec1, text="浏览...", width=9, command=self._browse_demo_db).grid(
            row=2, column=2, padx=(6, 0), pady=3
        )

        self.lbl_path_status = ttk.Label(sec1, textvariable=self.var_path_status)
        self.lbl_path_status.grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # 区块 2：预览服务与可选配置
        sec2 = ttk.LabelFrame(outer, text=" 2. 预览服务与可选数据库连接 ", padding=10)
        sec2.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        sec2.columnconfigure(1, weight=1)
        sec2.columnconfigure(3, weight=1)

        ttk.Label(sec2, text="预览服务地址:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(sec2, textvariable=self.var_base_url).grid(
            row=0, column=1, columnspan=3, sticky="ew", pady=3
        )

        ttk.Label(sec2, text="平台账号 (可选):").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(sec2, textvariable=self.var_username).grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(sec2, text="平台密码 (可选):").grid(row=1, column=2, sticky="w", padx=(14, 8), pady=3)
        pwd_box = ttk.Frame(sec2)
        pwd_box.grid(row=1, column=3, sticky="ew", pady=3)
        pwd_box.columnconfigure(0, weight=1)
        self.entry_pwd = ttk.Entry(pwd_box, textvariable=self.var_password, show="*")
        self.entry_pwd.grid(row=0, column=0, sticky="ew")
        ttk.Checkbutton(
            pwd_box,
            text="显示",
            variable=self.var_show_pwd,
            command=self._toggle_password_mask,
        ).grid(row=0, column=1, padx=(6, 0))

        ttk.Label(sec2, text="外部只读 DSN (可选):").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(sec2, textvariable=self.var_dsn).grid(
            row=2, column=1, columnspan=3, sticky="ew", pady=3
        )
        ttk.Label(
            sec2,
            text="提示：不开启登录校验或仅用内置 FRDemo.db 时，账号、密码与 DSN 均可留空。",
            foreground="#6b7280",
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(2, 0))

        # 区块 3：目标客户端选择
        sec3 = ttk.LabelFrame(outer, text=" 3. 一键挂载到 AI 客户端 ", padding=10)
        sec3.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        sec3.columnconfigure(1, weight=1)

        client_rows = [
            ("Antigravity", self.var_client_antigravity, _client_config_path("antigravity")),
            ("WorkBuddy", self.var_client_workbuddy, _client_config_path("workbuddy")),
            ("Claude Desktop", self.var_client_claude, _client_config_path("claude")),
        ]
        for idx, (label, var, cfg_path) in enumerate(client_rows):
            ttk.Checkbutton(sec3, text=label, variable=var, width=16).grid(
                row=idx, column=0, sticky="w", pady=2
            )
            ttk.Label(sec3, text=str(cfg_path), foreground="#4b5563").grid(
                row=idx, column=1, sticky="w", padx=(8, 0), pady=2
            )

        ttk.Label(
            sec3,
            text="说明：更新配置前会自动备份原文件，保留你已有的其他 MCP 服务；小e 等客户端请点下方「复制通用 JSON」。",
            foreground="#6b7280",
        ).grid(row=len(client_rows), column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 操作按钮区
        actions = ttk.Frame(outer)
        actions.grid(row=4, column=0, sticky="ew", pady=(0, 8))

        self.btn_save = ttk.Button(actions, text="一键保存并挂载", command=self._on_save_and_mount)
        self.btn_save.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_doctor = ttk.Button(actions, text="环境体检", command=self._on_run_doctor)
        self.btn_doctor.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_copy = ttk.Button(actions, text="复制通用 JSON（小e等）", command=self._on_copy_json)
        self.btn_copy.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_open_dir = ttk.Button(
            actions, text="打开配置目录", command=lambda: _open_directory(self.env_path)
        )
        self.btn_open_dir.pack(side=tk.LEFT)

        # 日志区
        sec_log = ttk.LabelFrame(outer, text=" 运行日志与环境体检结果 ", padding=8)
        sec_log.grid(row=5, column=0, sticky="nsew")
        sec_log.columnconfigure(0, weight=1)
        sec_log.rowconfigure(0, weight=1)

        self.log_box = scrolledtext.ScrolledText(
            sec_log,
            height=10,
            wrap=tk.WORD,
            state="disabled",
            font=("Consolas", 9),
        )
        self.log_box.grid(row=0, column=0, sticky="nsew")
        self._append_log("就绪。请选择 FineReport 安装目录后点击「一键保存并挂载」。")

    def _toggle_password_mask(self) -> None:
        self.entry_pwd.configure(show="" if self.var_show_pwd.get() else "*")

    def _browse_fr_home(self) -> None:
        initial = self.var_fr_home.get().strip() or str(Path.home())
        chosen = filedialog.askdirectory(title="选择 FineReport 安装根目录 (FR_HOME)", initialdir=initial)
        if not chosen:
            return
        fr_path = Path(chosen)
        self.var_fr_home.set(str(fr_path))
        self.var_reportlets.set(str(fr_path / "webapps" / "webroot" / "WEB-INF" / "reportlets"))
        self.var_demo_db.set(str(fr_path / "webapps" / "webroot" / "help" / "FRDemo.db"))

    def _browse_reportlets(self) -> None:
        initial = self.var_reportlets.get().strip() or self.var_fr_home.get().strip() or str(Path.home())
        chosen = filedialog.askdirectory(title="选择 FineReport 模板目录 (reportlets)", initialdir=initial)
        if chosen:
            self.var_reportlets.set(chosen)

    def _browse_demo_db(self) -> None:
        initial = self.var_demo_db.get().strip() or self.var_fr_home.get().strip() or str(Path.home())
        initial_dir = str(Path(initial).parent) if Path(initial).suffix else initial
        chosen = filedialog.askopenfilename(
            title="选择 FRDemo.db 文件",
            initialdir=initial_dir,
            filetypes=[("SQLite Database", "*.db *.sqlite"), ("All Files", "*.*")],
        )
        if chosen:
            self.var_demo_db.set(chosen)

    def _refresh_path_status(self) -> None:
        rep_raw = self.var_reportlets.get().strip()
        db_raw = self.var_demo_db.get().strip()
        rep_ok = bool(rep_raw and Path(rep_raw).is_dir())
        db_ok = bool(db_raw and Path(db_raw).is_file())
        if rep_ok and db_ok:
            self.var_path_status.set("路径检测：模板目录 (OK) | FRDemo.db (OK)")
            self.lbl_path_status.configure(foreground="#15803d")
        elif rep_ok:
            self.var_path_status.set("路径检测：模板目录 (OK) | 未找到 FRDemo.db（如仅连外部库可忽略）")
            self.lbl_path_status.configure(foreground="#b45309")
        else:
            self.var_path_status.set("路径检测：尚未定位到有效 reportlets 模板目录，请检查 FR_HOME")
            self.lbl_path_status.configure(foreground="#b91c1c")

    def _selected_clients(self) -> list[str]:
        clients: list[str] = []
        if self.var_client_antigravity.get():
            clients.append("antigravity")
        if self.var_client_workbuddy.get():
            clients.append("workbuddy")
        if self.var_client_claude.get():
            clients.append("claude")
        return clients

    def build_current_snippet(self) -> str:
        """生成当前面板对应的标准 MCP JSON 配置文本。"""
        base_url = self.var_base_url.get().strip().rstrip("/") or "http://localhost:8075/webroot/decision"
        entry = _build_mcp_entry(
            self.python_exe,
            self.env_path,
            base_url,
            server_exe=self.server_exe or None,
        )
        return json.dumps({"mcpServers": {"finereport": entry}}, ensure_ascii=False, indent=2)

    def _append_log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert(tk.END, text.rstrip() + "\n")
        self.log_box.see(tk.END)
        self.log_box.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.btn_save.configure(state=state)
        self.btn_doctor.configure(state=state)

    def _on_save_and_mount(self) -> None:
        if self._busy:
            return
        fr_home = self.var_fr_home.get().strip()
        reportlets_dir = self.var_reportlets.get().strip()
        demo_db = self.var_demo_db.get().strip()
        base_url = self.var_base_url.get().strip().rstrip("/") or "http://localhost:8075/webroot/decision"

        if not fr_home and not reportlets_dir:
            messagebox.showwarning("缺少必填路径", "请先填写或浏览选择 FineReport 安装目录（FR_HOME）。")
            return
        if reportlets_dir and not Path(reportlets_dir).is_dir():
            ok = messagebox.askyesno(
                "目录提示",
                f"未检测到模板目录：\n{reportlets_dir}\n\n仍要保存这份配置吗？",
            )
            if not ok:
                return

        clients = self._selected_clients()
        result = apply_setup_config(
            env_path=self.env_path,
            fr_home=fr_home,
            reportlets_dir=reportlets_dir,
            demo_db=demo_db,
            base_url=base_url,
            username=self.var_username.get().strip(),
            password=self.var_password.get(),
            readonly_dsn=self.var_dsn.get().strip(),
            frm_skill_dir=self.frm_skill_dir,
            clients=clients,
            python_exe=self.python_exe,
            server_exe=self.server_exe,
        )

        self._append_log("-" * 56)
        self._append_log(f"[OK] 已写入配置文件: {result['env_path']}")
        if result["env_backup"]:
            self._append_log(f"     已备份原配置: {result['env_backup']}")

        for item in result["merged"]:
            self._append_log(f"[OK] 已挂载 {item['client']}: {item['path']}")
            if item["backup"]:
                self._append_log(f"     已备份原文件: {item['backup']}")

        if not result["merged"] and not result["errors"]:
            self._append_log("[提示] 未勾选自动挂载客户端，你可点击「复制通用 JSON」手动粘贴配置。")

        if result["errors"]:
            for err in result["errors"]:
                self._append_log(f"[ERROR] {err}")
            messagebox.showerror("部分客户端写入失败", "\n".join(result["errors"]))
            return

        self._run_doctor_thread(show_done_popup=True, merged_clients=[m["client"] for m in result["merged"]])

    def _on_run_doctor(self) -> None:
        if self._busy:
            return
        self._append_log("-" * 56)
        self._run_doctor_thread(show_done_popup=False, merged_clients=[])

    def _run_doctor_thread(self, *, show_done_popup: bool, merged_clients: list[str]) -> None:
        self._set_busy(True)
        self._append_log("正在执行环境体检（可能需要 1-2 秒检测预览端口）...")

        def worker() -> None:
            try:
                target_env = self.env_path if self.env_path.is_file() else None
                rep = run_doctor(target_env)
                text = format_doctor_report(rep)
                err_msg = ""
            except Exception as exc:  # pragma: no cover - GUI 兜底保护
                text = ""
                err_msg = str(exc)

            def finish() -> None:
                self._set_busy(False)
                if err_msg:
                    self._append_log(f"[ERROR] 体检失败: {err_msg}")
                else:
                    self._append_log(text)
                    if show_done_popup:
                        mounted = "、".join(merged_clients) if merged_clients else "无自动挂载客户端"
                        messagebox.showinfo(
                            "配置完成",
                            f"配置已保存至：\n{self.env_path}\n\n已挂载客户端：{mounted}\n\n请刷新或重启对应的 AI 客户端即可使用。",
                        )

            self.root.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    def _on_copy_json(self) -> None:
        snippet = self.build_current_snippet()
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(snippet)
            self.root.update()
        except tk.TclError:
            pass

        win = tk.Toplevel(self.root)
        win.title("通用 MCP JSON 配置（已复制到剪贴板）")
        win.geometry("620x360")
        frame = ttk.Frame(win, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="以下配置已复制到剪贴板，可直接粘贴到「小e」或其他支持 STDIO 的客户端：",
        ).pack(anchor="w", pady=(0, 6))
        txt = scrolledtext.ScrolledText(frame, height=13, font=("Consolas", 9))
        txt.pack(fill=tk.BOTH, expand=True)
        txt.insert("1.0", snippet)
        txt.configure(state="disabled")
        ttk.Button(frame, text="关闭", command=win.destroy).pack(anchor="e", pady=(8, 0))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="finereport-mcp-gui",
        description="FineReport MCP 图形配置工具",
    )
    parser.add_argument("--env-file", default="", help="指定读写的 .env 路径")
    parser.add_argument("--python", dest="python_exe", default="", help="写入 MCP 配置的 Python 路径")
    parser.add_argument("--server-exe", dest="server_exe", default="", help="写入 MCP 配置的独立 EXE 路径")
    args = parser.parse_args(argv)

    _enable_dpi_awareness()
    root = tk.Tk()
    env_p = Path(args.env_file).expanduser() if args.env_file else None
    SetupGuiApp(
        root,
        env_path=env_p,
        python_exe=args.python_exe,
        server_exe=args.server_exe,
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
