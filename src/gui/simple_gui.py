from __future__ import annotations

import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("YouTube Clipping Agent - Simple GUI")
        self.root.geometry("960x660")

        self.project_root = Path(__file__).resolve().parents[2]
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.current_process: subprocess.Popen[str] | None = None
        self.worker_thread: threading.Thread | None = None

        self._build_ui()
        self._poll_logs()

    def _build_ui(self) -> None:
        top = ttk.Frame(self.root, padding=12)
        top.pack(fill=tk.BOTH, expand=True)

        search_frame = ttk.LabelFrame(top, text="検索指示（Phase1）", padding=10)
        search_frame.pack(fill=tk.X, pady=(0, 8))

        self.search_mode = tk.StringVar(value="keyword")
        self.search_input = tk.StringVar()
        self.search_limit = tk.StringVar(value="10")
        self.api_key = tk.StringVar()

        ttk.Label(search_frame, text="mode").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Combobox(
            search_frame,
            textvariable=self.search_mode,
            values=["keyword", "channel", "url"],
            state="readonly",
            width=10,
        ).grid(row=0, column=1, sticky="w")

        ttk.Label(search_frame, text="input").grid(row=0, column=2, sticky="w", padx=(16, 8))
        ttk.Entry(search_frame, textvariable=self.search_input, width=56).grid(
            row=0, column=3, sticky="we"
        )

        ttk.Label(search_frame, text="limit").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(search_frame, textvariable=self.search_limit, width=10).grid(
            row=1, column=1, sticky="w", pady=(8, 0)
        )

        ttk.Label(search_frame, text="api-key").grid(
            row=1, column=2, sticky="w", padx=(16, 8), pady=(8, 0)
        )
        ttk.Entry(search_frame, textvariable=self.api_key, width=56, show="*").grid(
            row=1, column=3, sticky="we", pady=(8, 0)
        )

        search_frame.columnconfigure(3, weight=1)

        edit_frame = ttk.LabelFrame(top, text="動画編集（Phase4）", padding=10)
        edit_frame.pack(fill=tk.X, pady=(0, 8))

        self.input_video = tk.StringVar()
        self.candidates_path = tk.StringVar(value="outputs/clip_candidates.json")
        self.rules_path = tk.StringVar(value="configs/editing_rules.yaml")
        self.subtitle_file = tk.StringVar()
        self.output_dir = tk.StringVar(value="outputs/rendered")
        self.max_clips = tk.StringVar(value="1")

        ttk.Label(edit_frame, text="input-video").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(edit_frame, textvariable=self.input_video, width=64).grid(
            row=0, column=1, sticky="we"
        )
        ttk.Button(
            edit_frame, text="参照", command=lambda: self._pick_file(self.input_video)
        ).grid(row=0, column=2, padx=(8, 0))

        ttk.Label(edit_frame, text="candidates").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Entry(edit_frame, textvariable=self.candidates_path, width=64).grid(
            row=1, column=1, sticky="we", pady=(8, 0)
        )

        ttk.Label(edit_frame, text="rules").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Entry(edit_frame, textvariable=self.rules_path, width=64).grid(
            row=2, column=1, sticky="we", pady=(8, 0)
        )

        ttk.Label(edit_frame, text="subtitle-file").grid(
            row=3, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(edit_frame, textvariable=self.subtitle_file, width=64).grid(
            row=3, column=1, sticky="we", pady=(8, 0)
        )
        ttk.Button(
            edit_frame, text="参照", command=lambda: self._pick_file(self.subtitle_file)
        ).grid(row=3, column=2, padx=(8, 0), pady=(8, 0))

        ttk.Label(edit_frame, text="output-dir").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Entry(edit_frame, textvariable=self.output_dir, width=64).grid(
            row=4, column=1, sticky="we", pady=(8, 0)
        )
        ttk.Button(
            edit_frame, text="参照", command=lambda: self._pick_dir(self.output_dir)
        ).grid(row=4, column=2, padx=(8, 0), pady=(8, 0))

        ttk.Label(edit_frame, text="max-clips").grid(row=5, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Entry(edit_frame, textvariable=self.max_clips, width=10).grid(
            row=5, column=1, sticky="w", pady=(8, 0)
        )

        edit_frame.columnconfigure(1, weight=1)

        actions = ttk.Frame(top)
        actions.pack(fill=tk.X, pady=(0, 8))

        self.btn_search = ttk.Button(actions, text="検索実行 (Phase1)", command=self.run_search)
        self.btn_search.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_edit = ttk.Button(actions, text="編集実行 (Phase4)", command=self.run_edit)
        self.btn_edit.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_stop = ttk.Button(actions, text="停止", command=self.stop_process, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="待機中")
        ttk.Label(actions, textvariable=self.status_var).pack(side=tk.RIGHT)

        log_frame = ttk.LabelFrame(top, text="進捗ログ", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = ScrolledText(log_frame, wrap=tk.WORD, height=18)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.configure(state=tk.DISABLED)

    def _timestamp(self) -> str:
        return datetime.now().strftime("%H:%M:%S")

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, f"[{self._timestamp()}] {message}\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _poll_logs(self) -> None:
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self._append_log(msg)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_logs)

    def _set_running(self, running: bool) -> None:
        if running:
            self.btn_search.configure(state=tk.DISABLED)
            self.btn_edit.configure(state=tk.DISABLED)
            self.btn_stop.configure(state=tk.NORMAL)
            self.status_var.set("実行中")
        else:
            self.btn_search.configure(state=tk.NORMAL)
            self.btn_edit.configure(state=tk.NORMAL)
            self.btn_stop.configure(state=tk.DISABLED)
            self.status_var.set("待機中")

    def _pick_file(self, target: tk.StringVar) -> None:
        path = filedialog.askopenfilename(initialdir=str(self.project_root))
        if path:
            target.set(path)

    def _pick_dir(self, target: tk.StringVar) -> None:
        path = filedialog.askdirectory(initialdir=str(self.project_root))
        if path:
            target.set(path)

    def _run_command(self, command: list[str]) -> None:
        if self.current_process is not None:
            self._append_log("既にプロセス実行中です。")
            return

        def worker() -> None:
            try:
                self.log_queue.put("コマンド開始: " + " ".join(command))
                proc = subprocess.Popen(
                    command,
                    cwd=str(self.project_root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                )
                self.current_process = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    self.log_queue.put(line.rstrip("\n"))
                return_code = proc.wait()
                self.log_queue.put(f"コマンド終了: exit_code={return_code}")
            except Exception as exc:  # noqa: BLE001
                self.log_queue.put(f"実行エラー: {exc}")
            finally:
                self.current_process = None
                self.root.after(0, lambda: self._set_running(False))

        self._set_running(True)
        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()

    def run_search(self) -> None:
        search_input = self.search_input.get().strip()
        if not search_input:
            self._append_log("検索inputを入力してください。")
            return

        cmd = [
            sys.executable,
            "-u",
            "src/acquisition/youtube_search.py",
            "--mode",
            self.search_mode.get().strip(),
            "--input",
            search_input,
            "--limit",
            self.search_limit.get().strip() or "10",
        ]
        api_key = self.api_key.get().strip()
        if api_key:
            cmd.extend(["--api-key", api_key])
        self._run_command(cmd)

    def run_edit(self) -> None:
        input_video = self.input_video.get().strip()
        if not input_video:
            self._append_log("input-videoを入力してください。")
            return

        cmd = [
            sys.executable,
            "-u",
            "src/editing/clip_renderer.py",
            "--input-video",
            input_video,
            "--candidates",
            self.candidates_path.get().strip() or "outputs/clip_candidates.json",
            "--rules",
            self.rules_path.get().strip() or "configs/editing_rules.yaml",
            "--output-dir",
            self.output_dir.get().strip() or "outputs/rendered",
            "--max-clips",
            self.max_clips.get().strip() or "1",
        ]
        subtitle = self.subtitle_file.get().strip()
        if subtitle:
            cmd.extend(["--subtitle-file", subtitle])

        self._run_command(cmd)

    def stop_process(self) -> None:
        if self.current_process is None:
            self._append_log("停止対象のプロセスがありません。")
            return
        self.current_process.terminate()
        self._append_log("停止シグナルを送信しました。")


def main() -> int:
    root = tk.Tk()
    app = App(root)
    app._append_log("GUIを起動しました。")
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
