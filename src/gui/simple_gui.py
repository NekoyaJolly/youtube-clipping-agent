from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.review.review_result_manager import ReviewResultManager


def _load_dotenv(dotenv_path: Path = Path(".env")) -> None:
    if not dotenv_path.exists():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("YouTube Clipping Agent - Simple GUI")
        self.root.geometry("960x660")

        self.project_root = PROJECT_ROOT
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.current_process: subprocess.Popen[str] | None = None
        self.worker_thread: threading.Thread | None = None
        self.clip_options_map: dict[str, dict] = {}
        self.title_options_map: dict[str, dict] = {}
        self.thumbnail_options_map: dict[str, dict] = {}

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
        self.pipeline_language = tk.StringVar(value="ja")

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

        ttk.Label(search_frame, text="language").grid(
            row=1, column=2, sticky="w", padx=(16, 8), pady=(8, 0)
        )
        ttk.Entry(search_frame, textvariable=self.pipeline_language, width=10).grid(
            row=1, column=3, sticky="w", pady=(8, 0)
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

        review_frame = ttk.LabelFrame(top, text="レビュー（Phase6）", padding=10)
        review_frame.pack(fill=tk.X, pady=(0, 8))
        self.review_job_dir = tk.StringVar(value="")
        self.review_clip_var = tk.StringVar()
        self.review_title_var = tk.StringVar()
        self.review_thumbnail_var = tk.StringVar()
        self.review_status_var = tk.StringVar(value="pending_review")
        self.review_comment_var = tk.StringVar()

        ttk.Label(review_frame, text="job-dir").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(review_frame, textvariable=self.review_job_dir, width=64).grid(
            row=0, column=1, sticky="we"
        )
        ttk.Button(
            review_frame, text="参照", command=lambda: self._pick_dir(self.review_job_dir)
        ).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(review_frame, text="最新", command=self.set_latest_job_dir).grid(
            row=0, column=3, padx=(8, 0)
        )
        ttk.Button(review_frame, text="読込", command=self.load_review_candidates).grid(
            row=0, column=4, padx=(8, 0)
        )

        ttk.Label(review_frame, text="clip").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.clip_combo = ttk.Combobox(
            review_frame, textvariable=self.review_clip_var, values=[], state="readonly", width=50
        )
        self.clip_combo.grid(row=1, column=1, columnspan=2, sticky="we", pady=(8, 0))

        ttk.Label(review_frame, text="title").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.title_combo = ttk.Combobox(
            review_frame, textvariable=self.review_title_var, values=[], state="readonly", width=50
        )
        self.title_combo.grid(row=2, column=1, columnspan=2, sticky="we", pady=(8, 0))

        ttk.Label(review_frame, text="thumbnail").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.thumbnail_combo = ttk.Combobox(
            review_frame,
            textvariable=self.review_thumbnail_var,
            values=[],
            state="readonly",
            width=50,
        )
        self.thumbnail_combo.grid(row=3, column=1, columnspan=2, sticky="we", pady=(8, 0))

        ttk.Label(review_frame, text="status").grid(row=1, column=3, sticky="w", padx=(16, 8), pady=(8, 0))
        ttk.Combobox(
            review_frame,
            textvariable=self.review_status_var,
            values=["pending_review", "approved", "rejected", "on_hold"],
            state="readonly",
            width=16,
        ).grid(row=1, column=4, sticky="w", pady=(8, 0))

        ttk.Label(review_frame, text="comment").grid(row=2, column=3, sticky="w", padx=(16, 8), pady=(8, 0))
        ttk.Entry(review_frame, textvariable=self.review_comment_var, width=32).grid(
            row=2, column=4, sticky="we", pady=(8, 0)
        )
        ttk.Button(review_frame, text="採用結果保存", command=self.save_review_result).grid(
            row=3, column=4, sticky="e", pady=(8, 0)
        )
        review_frame.columnconfigure(1, weight=1)
        review_frame.columnconfigure(4, weight=1)

        actions = ttk.Frame(top)
        actions.pack(fill=tk.X, pady=(0, 8))

        self.btn_search = ttk.Button(actions, text="検索実行 (Phase1)", command=self.run_search)
        self.btn_search.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_pipeline = ttk.Button(
            actions,
            text="一気通し実行 (Phase1-4)",
            command=self.run_pipeline,
        )
        self.btn_pipeline.pack(side=tk.LEFT, padx=(0, 8))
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
            self.btn_pipeline.configure(state=tk.DISABLED)
            self.btn_edit.configure(state=tk.DISABLED)
            self.btn_stop.configure(state=tk.NORMAL)
            self.status_var.set("実行中")
        else:
            self.btn_search.configure(state=tk.NORMAL)
            self.btn_pipeline.configure(state=tk.NORMAL)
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

    def _read_json(self, path: Path) -> dict:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def set_latest_job_dir(self) -> None:
        jobs_dir = self.project_root / "outputs" / "jobs"
        if not jobs_dir.exists():
            self._append_log("outputs/jobs が見つかりません。")
            return
        candidates = [p for p in jobs_dir.iterdir() if p.is_dir()]
        if not candidates:
            self._append_log("jobディレクトリがありません。")
            return
        latest = max(candidates, key=lambda p: p.stat().st_mtime)
        self.review_job_dir.set(str(latest))
        self._append_log(f"最新jobを選択: {latest}")

    def load_review_candidates(self) -> None:
        job_dir = Path(self.review_job_dir.get().strip())
        if not job_dir.exists():
            self._append_log("review用 job-dir が不正です。")
            return
        ranked_path = job_dir / "metadata" / "ranked_clip_candidates.json"
        title_path = job_dir / "metadata" / "title_candidates.json"
        thumbnail_path = job_dir / "metadata" / "thumbnail_candidates.json"
        if not ranked_path.exists() or not title_path.exists() or not thumbnail_path.exists():
            self._append_log("metadata成果物が不足しています（Phase5A〜5C 実行後に再試行）。")
            return

        ranked = self._read_json(ranked_path).get("candidates", [])
        title = self._read_json(title_path).get("candidates", [])
        thumb = self._read_json(thumbnail_path).get("candidates", [])

        self.clip_options_map = {}
        clip_values: list[str] = []
        for item in ranked:
            clip_id = str(item.get("clip_id", ""))
            label = f"{clip_id} | total={item.get('total_score', 0)}"
            self.clip_options_map[label] = item
            clip_values.append(label)

        self.title_options_map = {}
        title_values: list[str] = []
        for item in title:
            title_id = str(item.get("id", ""))
            text = str(item.get("title", ""))
            label = f"{title_id} | {text}"
            self.title_options_map[label] = item
            title_values.append(label)

        self.thumbnail_options_map = {}
        thumb_values: list[str] = []
        for item in thumb:
            thumb_id = str(item.get("id", ""))
            text = str(item.get("hook_text", ""))
            score = item.get("visual_score", 0)
            label = f"{thumb_id} | score={score} | {text}"
            self.thumbnail_options_map[label] = item
            thumb_values.append(label)

        self.clip_combo.configure(values=clip_values)
        self.title_combo.configure(values=title_values)
        self.thumbnail_combo.configure(values=thumb_values)
        if clip_values:
            self.review_clip_var.set(clip_values[0])
        if title_values:
            self.review_title_var.set(title_values[0])
        if thumb_values:
            self.review_thumbnail_var.set(thumb_values[0])
        self._append_log(
            f"レビュー候補読込完了: clips={len(clip_values)} titles={len(title_values)} thumbs={len(thumb_values)}"
        )

    def save_review_result(self) -> None:
        job_dir = Path(self.review_job_dir.get().strip())
        if not job_dir.exists():
            self._append_log("review用 job-dir を指定してください。")
            return
        clip = self.clip_options_map.get(self.review_clip_var.get().strip(), {})
        title = self.title_options_map.get(self.review_title_var.get().strip(), {})
        thumbnail = self.thumbnail_options_map.get(self.review_thumbnail_var.get().strip(), {})
        if not clip or not title or not thumbnail:
            self._append_log("clip/title/thumbnail を選択してください。")
            return
        status = self.review_status_var.get().strip() or "pending_review"
        comment = self.review_comment_var.get().strip()
        try:
            manager = ReviewResultManager(job_dir)
            manager.save(
                status=status,
                selected_clip=clip,
                selected_title=title,
                selected_thumbnail=thumbnail,
                comment=comment,
            )
            self._append_log(f"レビュー結果を保存しました: status={status}")
        except Exception as exc:  # noqa: BLE001
            self._append_log(f"レビュー保存失敗: {exc}")

    def _run_command(self, command: list[str]) -> None:
        if self.current_process is not None:
            self._append_log("既にプロセス実行中です。")
            return

        def sanitize_command_for_log(args: list[str]) -> str:
            masked: list[str] = []
            skip_next = False
            for token in args:
                if skip_next:
                    skip_next = False
                    continue
                if token == "--api-key":
                    masked.extend([token, "********"])
                    skip_next = True
                    continue
                if token.startswith("--api-key="):
                    masked.append("--api-key=********")
                    continue
                masked.append(token)
            return " ".join(masked)

        def worker() -> None:
            try:
                self.log_queue.put("コマンド開始: " + sanitize_command_for_log(command))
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

    def run_pipeline(self) -> None:
        search_input = self.search_input.get().strip()
        if not search_input:
            self._append_log("一気通し実行には検索inputを入力してください。")
            return

        mode = self.search_mode.get().strip()
        cmd = [
            sys.executable,
            "-u",
            "src/pipeline/run_pipeline.py",
            "--mode",
            mode,
            "--language",
            self.pipeline_language.get().strip() or "ja",
            "--limit",
            self.search_limit.get().strip() or "10",
            "--max-clips",
            self.max_clips.get().strip() or "1",
        ]
        if mode == "keyword":
            cmd.extend(["--query", search_input])
        elif mode == "url":
            cmd.extend(["--url", search_input])
        else:
            cmd.extend(["--channel", search_input])

        self._run_command(cmd)

    def stop_process(self) -> None:
        if self.current_process is None:
            self._append_log("停止対象のプロセスがありません。")
            return
        self.current_process.terminate()
        self._append_log("停止シグナルを送信しました。")


def main() -> int:
    _load_dotenv()
    root = tk.Tk()
    app = App(root)
    app._append_log("GUIを起動しました。")
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
