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
from PIL import Image, ImageTk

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
        self.root.geometry("1180x820")

        self.project_root = PROJECT_ROOT
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.current_process: subprocess.Popen[str] | None = None
        self.worker_thread: threading.Thread | None = None
        self.clip_options_map: dict[str, dict] = {}
        self.title_options_map: dict[str, dict] = {}
        self.all_title_candidates: list[dict] = []
        self.thumbnail_options_map: dict[str, dict] = {}
        self.clip_video_map: dict[str, str] = {}
        self.review_packet: dict[str, object] = {}
        self.search_result_map: dict[str, dict] = {}
        self.search_results_raw: list[dict] = []
        self.review_status_options: list[tuple[str, str]] = [
            ("レビュー待ち", "pending_review"),
            ("承認", "approved"),
            ("却下", "rejected"),
            ("保留", "on_hold"),
        ]
        self.preview_image_ref: ImageTk.PhotoImage | None = None

        self._build_ui()
        self._poll_logs()

    def _build_ui(self) -> None:
        top = ttk.Frame(self.root, padding=12)
        top.pack(fill=tk.BOTH, expand=True)

        notebook = ttk.Notebook(top)
        notebook.pack(fill=tk.BOTH, expand=True)

        flow_tab = ttk.Frame(notebook, padding=8)
        manual_tab = ttk.Frame(notebook, padding=8)
        notebook.add(flow_tab, text="メインフロー")
        notebook.add(manual_tab, text="手動編集")

        search_frame = ttk.LabelFrame(flow_tab, text="検索指示（Phase1）", padding=10)
        search_frame.pack(fill=tk.X, pady=(0, 8))

        self.search_mode = tk.StringVar(value="keyword")
        self.search_input = tk.StringVar()
        self.search_limit = tk.StringVar(value="10")
        self.pipeline_language = tk.StringVar(value="ja")
        self.output_profile_var = tk.StringVar(value="clip")
        self.search_result_var = tk.StringVar()
        self.long_only_var = tk.BooleanVar(value=True)
        self.min_duration_var = tk.StringVar(value="600")
        self.search_result_count_var = tk.StringVar(value="表示 0 / 全 0")

        ttk.Label(search_frame, text="モード").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Combobox(
            search_frame,
            textvariable=self.search_mode,
            values=["keyword", "channel", "url"],
            state="readonly",
            width=10,
        ).grid(row=0, column=1, sticky="w")

        ttk.Label(search_frame, text="入力").grid(row=0, column=2, sticky="w", padx=(16, 8))
        ttk.Entry(search_frame, textvariable=self.search_input, width=56).grid(
            row=0, column=3, sticky="we"
        )

        ttk.Label(search_frame, text="取得件数").grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Entry(search_frame, textvariable=self.search_limit, width=10).grid(
            row=1, column=1, sticky="w", pady=(8, 0)
        )

        ttk.Label(search_frame, text="言語").grid(
            row=1, column=2, sticky="w", padx=(16, 8), pady=(8, 0)
        )
        ttk.Entry(search_frame, textvariable=self.pipeline_language, width=10).grid(
            row=1, column=3, sticky="w", pady=(8, 0)
        )
        ttk.Label(search_frame, text="出力プロファイル").grid(
            row=1, column=4, sticky="w", padx=(16, 8), pady=(8, 0)
        )
        ttk.Combobox(
            search_frame,
            textvariable=self.output_profile_var,
            values=["shorts", "clip", "digest"],
            state="readonly",
            width=10,
        ).grid(row=1, column=5, sticky="w", pady=(8, 0))
        search_actions = ttk.Frame(search_frame)
        search_actions.grid(row=2, column=0, columnspan=4, sticky="we", pady=(10, 0))
        self.btn_search = ttk.Button(search_actions, text="検索実行 (Phase1)", command=self.run_search)
        self.btn_search.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_pipeline = ttk.Button(
            search_actions,
            text="一気通し実行 (Phase1-5C)",
            command=self.run_pipeline,
        )
        self.btn_pipeline.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_stop = ttk.Button(search_actions, text="停止", command=self.stop_process, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT)
        self.status_var = tk.StringVar(value="待機中")
        ttk.Label(search_actions, textvariable=self.status_var).pack(side=tk.RIGHT)

        search_frame.columnconfigure(3, weight=1)

        result_frame = ttk.LabelFrame(flow_tab, text="検索結果（候補選択）", padding=10)
        result_frame.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(result_frame, text="候補").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.search_result_combo = ttk.Combobox(
            result_frame,
            textvariable=self.search_result_var,
            values=[],
            state="readonly",
            width=92,
        )
        self.search_result_combo.grid(row=0, column=1, columnspan=3, sticky="we")
        self.search_result_combo.bind(
            "<<ComboboxSelected>>", lambda _event: self._show_selected_candidate_summary()
        )
        ttk.Label(result_frame, textvariable=self.search_result_count_var).grid(
            row=0, column=4, sticky="e", padx=(8, 0)
        )
        ttk.Button(result_frame, text="検索結果読込", command=self.load_search_results).grid(
            row=0, column=5, padx=(8, 0)
        )
        ttk.Checkbutton(
            result_frame,
            text="10分以上のみ",
            variable=self.long_only_var,
            command=self.apply_search_result_filter,
        ).grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Label(result_frame, text="最低秒数").grid(row=1, column=1, sticky="e", pady=(8, 0))
        ttk.Entry(result_frame, textvariable=self.min_duration_var, width=8).grid(
            row=1, column=2, sticky="w", pady=(8, 0), padx=(6, 0)
        )
        ttk.Button(result_frame, text="再フィルタ", command=self.apply_search_result_filter).grid(
            row=1, column=3, sticky="e", pady=(8, 0)
        )
        self.btn_run_selected = ttk.Button(
            result_frame,
            text="選択候補で実行 (Phase2-6)",
            command=self.run_selected_candidate_pipeline,
        )
        self.btn_run_selected.grid(row=1, column=5, sticky="e", padx=(8, 0), pady=(8, 0))
        self.search_result_summary = ScrolledText(result_frame, wrap=tk.WORD, width=90, height=5)
        self.search_result_summary.grid(row=2, column=0, columnspan=4, sticky="we", pady=(8, 0))
        self.search_result_summary.configure(state=tk.DISABLED)
        result_frame.columnconfigure(1, weight=1)

        self.input_video = tk.StringVar()
        self.candidates_path = tk.StringVar(value="outputs/clip_candidates.json")
        self.rules_path = tk.StringVar(value="configs/editing_rules.yaml")
        self.subtitle_file = tk.StringVar()
        self.output_dir = tk.StringVar(value="outputs/rendered")
        self.max_clips = tk.StringVar(value="1")

        review_frame = ttk.LabelFrame(flow_tab, text="レビュー（Phase6）", padding=10)
        review_frame.pack(fill=tk.X, pady=(0, 8))
        self.review_job_dir = tk.StringVar(value="")
        self.review_clip_var = tk.StringVar()
        self.review_title_var = tk.StringVar()
        self.review_thumbnail_var = tk.StringVar()
        self.review_status_var = tk.StringVar(value=self.review_status_options[0][0])
        self.review_comment_var = tk.StringVar()

        ttk.Label(review_frame, text="ジョブフォルダ").grid(row=0, column=0, sticky="w", padx=(0, 8))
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

        ttk.Label(review_frame, text="切り抜き候補").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.clip_combo = ttk.Combobox(
            review_frame, textvariable=self.review_clip_var, values=[], state="readonly", width=50
        )
        self.clip_combo.grid(row=1, column=1, columnspan=2, sticky="we", pady=(8, 0))
        self.clip_combo.bind("<<ComboboxSelected>>", lambda _event: self.on_clip_selected())

        ttk.Label(review_frame, text="タイトル候補").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.title_combo = ttk.Combobox(
            review_frame, textvariable=self.review_title_var, values=[], state="readonly", width=50
        )
        self.title_combo.grid(row=2, column=1, columnspan=2, sticky="we", pady=(8, 0))
        self.title_combo.bind("<<ComboboxSelected>>", lambda _event: self.update_candidate_preview())

        ttk.Label(review_frame, text="サムネ候補").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.thumbnail_combo = ttk.Combobox(
            review_frame,
            textvariable=self.review_thumbnail_var,
            values=[],
            state="readonly",
            width=50,
        )
        self.thumbnail_combo.grid(row=3, column=1, columnspan=2, sticky="we", pady=(8, 0))
        self.thumbnail_combo.bind("<<ComboboxSelected>>", lambda _event: self.update_candidate_preview())

        ttk.Label(review_frame, text="審査状態").grid(row=1, column=3, sticky="w", padx=(16, 8), pady=(8, 0))
        ttk.Combobox(
            review_frame,
            textvariable=self.review_status_var,
            values=[label for label, _ in self.review_status_options],
            state="readonly",
            width=16,
        ).grid(row=1, column=4, sticky="w", pady=(8, 0))

        ttk.Label(review_frame, text="コメント").grid(row=2, column=3, sticky="w", padx=(16, 8), pady=(8, 0))
        ttk.Entry(review_frame, textvariable=self.review_comment_var, width=32).grid(
            row=2, column=4, sticky="we", pady=(8, 0)
        )
        ttk.Button(review_frame, text="採用結果保存", command=self.save_review_result).grid(
            row=3, column=4, sticky="e", pady=(8, 0)
        )
        ttk.Button(review_frame, text="選択clip再生", command=self.play_selected_clip).grid(
            row=4, column=4, sticky="e", pady=(8, 0)
        )
        ttk.Label(review_frame, text="複数clip選択").grid(
            row=5, column=4, sticky="w", pady=(8, 0)
        )
        self.multi_clip_listbox = tk.Listbox(
            review_frame,
            selectmode=tk.EXTENDED,
            exportselection=False,
            height=6,
            width=34,
        )
        self.multi_clip_listbox.grid(row=6, column=4, sticky="we")

        preview_frame = ttk.LabelFrame(review_frame, text="候補プレビュー", padding=8)
        preview_frame.grid(row=5, column=0, columnspan=4, rowspan=2, sticky="nsew", pady=(8, 0))
        self.preview_thumbnail_label = ttk.Label(preview_frame, text="サムネ画像プレビュー")
        self.preview_thumbnail_label.grid(row=0, column=0, rowspan=2, sticky="nw")
        self.preview_info = ScrolledText(preview_frame, wrap=tk.WORD, width=70, height=9)
        self.preview_info.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        self.preview_info.configure(state=tk.DISABLED)
        ttk.Button(preview_frame, text="サムネ画像を開く", command=self.open_selected_thumbnail).grid(
            row=1, column=1, sticky="e", padx=(10, 0), pady=(6, 0)
        )
        preview_frame.columnconfigure(1, weight=1)
        review_frame.rowconfigure(4, weight=1)
        review_frame.columnconfigure(1, weight=1)
        review_frame.columnconfigure(4, weight=1)

        log_frame = ttk.LabelFrame(flow_tab, text="進捗ログ", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = ScrolledText(log_frame, wrap=tk.WORD, height=18)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.configure(state=tk.DISABLED)

        manual_info = ttk.LabelFrame(manual_tab, text="手動編集用途（必要時のみ）", padding=10)
        manual_info.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(
            manual_info,
            text="通常運用はメインフローを使用。ここは個別にPhase4のみ実行したい場合に使います。",
        ).pack(anchor="w")

        edit_frame = ttk.LabelFrame(manual_tab, text="動画編集（Phase4）", padding=10)
        edit_frame.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(edit_frame, text="入力動画").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(edit_frame, textvariable=self.input_video, width=64).grid(
            row=0, column=1, sticky="we"
        )
        ttk.Button(
            edit_frame, text="参照", command=lambda: self._pick_file(self.input_video)
        ).grid(row=0, column=2, padx=(8, 0))

        ttk.Label(edit_frame, text="候補JSON").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(edit_frame, textvariable=self.candidates_path, width=64).grid(
            row=1, column=1, sticky="we", pady=(8, 0)
        )

        ttk.Label(edit_frame, text="ルール").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        ttk.Entry(edit_frame, textvariable=self.rules_path, width=64).grid(
            row=2, column=1, sticky="we", pady=(8, 0)
        )

        ttk.Label(edit_frame, text="字幕ファイル").grid(
            row=3, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(edit_frame, textvariable=self.subtitle_file, width=64).grid(
            row=3, column=1, sticky="we", pady=(8, 0)
        )
        ttk.Button(
            edit_frame, text="参照", command=lambda: self._pick_file(self.subtitle_file)
        ).grid(row=3, column=2, padx=(8, 0), pady=(8, 0))

        ttk.Label(edit_frame, text="出力フォルダ").grid(
            row=4, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(edit_frame, textvariable=self.output_dir, width=64).grid(
            row=4, column=1, sticky="we", pady=(8, 0)
        )
        ttk.Button(
            edit_frame, text="参照", command=lambda: self._pick_dir(self.output_dir)
        ).grid(row=4, column=2, padx=(8, 0), pady=(8, 0))

        ttk.Label(edit_frame, text="最大クリップ数").grid(
            row=5, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(edit_frame, textvariable=self.max_clips, width=10).grid(
            row=5, column=1, sticky="w", pady=(8, 0)
        )

        edit_frame.columnconfigure(1, weight=1)

        manual_actions = ttk.Frame(manual_tab)
        manual_actions.pack(fill=tk.X, pady=(0, 8))
        self.btn_edit = ttk.Button(manual_actions, text="編集実行 (Phase4)", command=self.run_edit)
        self.btn_edit.pack(side=tk.LEFT)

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
            self.btn_run_selected.configure(state=tk.DISABLED)
            self.btn_edit.configure(state=tk.DISABLED)
            self.btn_stop.configure(state=tk.NORMAL)
            self.status_var.set("実行中")
        else:
            self.btn_search.configure(state=tk.NORMAL)
            self.btn_pipeline.configure(state=tk.NORMAL)
            self.btn_run_selected.configure(state=tk.NORMAL)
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

    def _open_path(self, path: str) -> None:
        target = Path(path)
        if not target.exists():
            self._append_log(f"ファイルが見つかりません: {path}")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)], cwd=str(self.project_root))
            else:
                subprocess.Popen(["xdg-open", str(target)], cwd=str(self.project_root))
        except Exception as exc:  # noqa: BLE001
            self._append_log(f"ファイル起動失敗: {exc}")

    def _set_preview_info(self, text: str) -> None:
        self.preview_info.configure(state=tk.NORMAL)
        self.preview_info.delete("1.0", tk.END)
        self.preview_info.insert(tk.END, text)
        self.preview_info.configure(state=tk.DISABLED)

    def _set_search_result_summary(self, text: str) -> None:
        self.search_result_summary.configure(state=tk.NORMAL)
        self.search_result_summary.delete("1.0", tk.END)
        self.search_result_summary.insert(tk.END, text)
        self.search_result_summary.configure(state=tk.DISABLED)

    def _status_label_to_value(self, status_label: str) -> str:
        for label, value in self.review_status_options:
            if label == status_label:
                return value
        # 既存値互換: 直接英語値が入っていてもそのまま扱う
        known_values = {value for _label, value in self.review_status_options}
        if status_label in known_values:
            return status_label
        return "pending_review"

    def _status_value_to_label(self, status_value: str) -> str:
        for label, value in self.review_status_options:
            if value == status_value:
                return label
        return self.review_status_options[0][0]

    def _set_preview_image(self, image_path: str) -> None:
        if not image_path:
            self.preview_thumbnail_label.configure(text="サムネ画像プレビュー", image="")
            self.preview_image_ref = None
            return
        path = Path(image_path)
        if not path.exists():
            self.preview_thumbnail_label.configure(text=f"画像なし: {path.name}", image="")
            self.preview_image_ref = None
            return
        try:
            image = Image.open(path)
            image.thumbnail((280, 180))
            self.preview_image_ref = ImageTk.PhotoImage(image)
            self.preview_thumbnail_label.configure(image=self.preview_image_ref, text="")
        except Exception as exc:  # noqa: BLE001
            self.preview_thumbnail_label.configure(text=f"画像表示エラー: {exc}", image="")
            self.preview_image_ref = None

    def update_candidate_preview(self) -> None:
        clip = self.clip_options_map.get(self.review_clip_var.get().strip(), {})
        title = self.title_options_map.get(self.review_title_var.get().strip(), {})
        thumbnail = self.thumbnail_options_map.get(self.review_thumbnail_var.get().strip(), {})
        if not clip and not title and not thumbnail:
            self._set_preview_info("候補を読み込んでください。")
            self._set_preview_image("")
            return
        clip_id = str(clip.get("clip_id", ""))
        clip_note = ""
        packet_notes = self.review_packet.get("clip_review_notes", [])
        if isinstance(packet_notes, list):
            for note in packet_notes:
                if not isinstance(note, dict):
                    continue
                if str(note.get("clip_id", "")) == clip_id:
                    clip_note = str(note.get("why_selected", ""))
                    break
        structure_lines: list[str] = []
        packet_structure = self.review_packet.get("overall_structure", [])
        if isinstance(packet_structure, list):
            for section in packet_structure[:4]:
                if not isinstance(section, dict):
                    continue
                sid = str(section.get("section_id", ""))
                trange = str(section.get("time_range", ""))
                summary = str(section.get("summary", ""))
                structure_lines.append(f"- {sid} {trange} {summary}")
        text_policy = ""
        policy = self.review_packet.get("evaluation_policy", {})
        if isinstance(policy, dict):
            text_items = policy.get("text_based", [])
            reaction_items = policy.get("reaction_based", [])
            if isinstance(text_items, list) and isinstance(reaction_items, list):
                text_policy = (
                    f"text評価軸: {', '.join(str(x) for x in text_items[:3])}\n"
                    f"reaction評価軸: {', '.join(str(x) for x in reaction_items[:3])}"
                )
        preview_text = "\n".join(
            [
                f"clip_id: {clip.get('clip_id', '')}",
                f"clip_range: {clip.get('start', '')} - {clip.get('end', '')}",
                f"total_score: {clip.get('total_score', '')}",
                f"rule_reason: {clip.get('reason', '')}",
                f"ai_reason: {clip.get('ai_reason', '')}",
                f"review_note: {clip_note}",
                "",
                f"video_type: {self.review_packet.get('video_type', '')}",
                f"video_type_reason: {self.review_packet.get('video_type_reason', '')}",
                f"overall_summary: {self.review_packet.get('overall_summary', '')}",
                "overall_structure:",
                "\n".join(structure_lines) if structure_lines else "(なし)",
                text_policy,
                "",
                f"title: {title.get('title', '')}",
                f"title_style: {title.get('style', '')}",
                "",
                f"thumbnail_hook: {thumbnail.get('hook_text', '')}",
                f"thumbnail_score: {thumbnail.get('visual_score', '')}",
                f"thumbnail_reason: {thumbnail.get('reason', '')}",
            ]
        )
        self._set_preview_info(preview_text)
        self._set_preview_image(str(thumbnail.get("thumbnail_path", "")))

    def on_clip_selected(self) -> None:
        self._refresh_title_options_for_selected_clip()
        self.update_candidate_preview()

    def _refresh_title_options_for_selected_clip(self) -> None:
        clip = self.clip_options_map.get(self.review_clip_var.get().strip(), {})
        selected_clip_id = str(clip.get("clip_id", ""))
        filtered = [
            item
            for item in self.all_title_candidates
            if isinstance(item, dict) and str(item.get("clip_id", "")) == selected_clip_id
        ]
        if not filtered:
            filtered = [item for item in self.all_title_candidates if isinstance(item, dict)]
        self.title_options_map = {}
        title_values: list[str] = []
        for item in filtered:
            title_id = str(item.get("id", ""))
            text = str(item.get("title", ""))
            item_clip_id = str(item.get("clip_id", ""))
            label = f"{title_id} | {text} | clip={item_clip_id}"
            self.title_options_map[label] = item
            title_values.append(label)
        self.title_combo.configure(values=title_values)
        if title_values:
            self.review_title_var.set(title_values[0])

    def play_selected_clip(self) -> None:
        clip = self.clip_options_map.get(self.review_clip_var.get().strip(), {})
        clip_id = str(clip.get("clip_id", ""))
        if not clip_id:
            self._append_log("clipを選択してください。")
            return
        video_path = self.clip_video_map.get(clip_id, "")
        if not video_path:
            self._append_log(f"動画パス未取得: {clip_id}")
            return
        self._open_path(video_path)
        self._append_log(f"動画プレビューを開きました: {video_path}")

    def open_selected_thumbnail(self) -> None:
        thumbnail = self.thumbnail_options_map.get(self.review_thumbnail_var.get().strip(), {})
        thumb_path = str(thumbnail.get("thumbnail_path", ""))
        if not thumb_path:
            self._append_log("thumbnailを選択してください。")
            return
        self._open_path(thumb_path)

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
        render_log_path = job_dir / "rendered" / "render_log.json"
        if not ranked_path.exists() or not title_path.exists() or not thumbnail_path.exists():
            self._append_log("metadata成果物が不足しています（Phase5A〜5C 実行後に再試行）。")
            return

        ranked_payload = self._read_json(ranked_path)
        ranked = ranked_payload.get("candidates", [])
        self.review_packet = (
            ranked_payload.get("review_packet", {})
            if isinstance(ranked_payload.get("review_packet", {}), dict)
            else {}
        )
        title = self._read_json(title_path).get("candidates", [])
        thumb = self._read_json(thumbnail_path).get("candidates", [])
        rendered = self._read_json(render_log_path).get("rendered", []) if render_log_path.exists() else []

        self.clip_options_map = {}
        self.clip_video_map = {}
        clip_values: list[str] = []
        for item in ranked:
            clip_id = str(item.get("clip_id", ""))
            label = f"{clip_id} | total={item.get('total_score', 0)}"
            self.clip_options_map[label] = item
            clip_values.append(label)
        for item in rendered:
            if not isinstance(item, dict):
                continue
            clip_id = str(item.get("clip_id", ""))
            output_video = str(item.get("output_video", ""))
            if clip_id and output_video:
                self.clip_video_map[clip_id] = output_video

        self.all_title_candidates = [item for item in title if isinstance(item, dict)]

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
        self.multi_clip_listbox.delete(0, tk.END)
        for label in clip_values:
            self.multi_clip_listbox.insert(tk.END, label)
        self.thumbnail_combo.configure(values=thumb_values)
        if clip_values:
            self.review_clip_var.set(clip_values[0])
            self.multi_clip_listbox.selection_set(0)
        self._refresh_title_options_for_selected_clip()
        if thumb_values:
            self.review_thumbnail_var.set(thumb_values[0])
        self.update_candidate_preview()
        self._append_log(
            f"レビュー候補読込完了: clips={len(clip_values)} titles={len(self.all_title_candidates)} thumbs={len(thumb_values)}"
        )

    def _load_review_candidates_safe(self) -> bool:
        self.load_review_candidates()
        return len(self.clip_options_map) > 0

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
        selected_status_label = self.review_status_var.get().strip()
        status = self._status_label_to_value(selected_status_label)
        comment = self.review_comment_var.get().strip()
        selected_indices = list(self.multi_clip_listbox.curselection())
        selected_labels = [self.multi_clip_listbox.get(idx) for idx in selected_indices]
        selected_clips = [
            self.clip_options_map.get(label, {})
            for label in selected_labels
            if isinstance(self.clip_options_map.get(label, {}), dict)
        ]
        selected_clips = [item for item in selected_clips if item.get("clip_id")]
        if not selected_clips and clip.get("clip_id"):
            selected_clips = [clip]
        selected_clip_ids = {str(item.get("clip_id", "")) for item in selected_clips}
        thumb_candidates = sorted(
            [item for item in self.thumbnail_options_map.values() if isinstance(item, dict)],
            key=lambda item: float(item.get("visual_score", 0.0)),
            reverse=True,
        )
        selected_thumbnails_by_clip: list[dict[str, Any]] = []
        mapped_clip_ids: set[str] = set()
        for thumb_item in thumb_candidates:
            clip_id = str(thumb_item.get("clip_id", ""))
            if not clip_id or clip_id not in selected_clip_ids or clip_id in mapped_clip_ids:
                continue
            selected_thumbnails_by_clip.append(
                {
                    "clip_id": clip_id,
                    "thumbnail_id": thumb_item.get("id", ""),
                    "thumbnail_path": thumb_item.get("thumbnail_path", ""),
                    "visual_score": thumb_item.get("visual_score", 0),
                }
            )
            mapped_clip_ids.add(clip_id)
        try:
            manager = ReviewResultManager(job_dir)
            manager.save(
                status=status,
                selected_clip=clip,
                selected_title=title,
                selected_thumbnail=thumbnail,
                selected_clips=selected_clips,
                selected_thumbnails_by_clip=selected_thumbnails_by_clip,
                comment=comment,
            )
            self._append_log(
                "レビュー結果を保存しました: "
                f"status={self._status_value_to_label(status)} ({status}) "
                f"selected_clips={len(selected_clips)}"
            )
        except Exception as exc:  # noqa: BLE001
            self._append_log(f"レビュー保存失敗: {exc}")

    def _run_command(self, command: list[str], *, run_kind: str = "generic") -> None:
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
            detected_artifacts_dir = ""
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
                    text = line.rstrip("\n")
                    self.log_queue.put(text)
                    if "Artifacts:" in text:
                        detected_artifacts_dir = text.split("Artifacts:", 1)[1].strip()
                return_code = proc.wait()
                self.log_queue.put(f"コマンド終了: exit_code={return_code}")
                if return_code == 0 and run_kind == "pipeline":
                    self.root.after(0, lambda: self._after_pipeline_success(detected_artifacts_dir))
                if return_code == 0 and run_kind == "search":
                    self.root.after(0, self._after_search_success)
            except Exception as exc:  # noqa: BLE001
                self.log_queue.put(f"実行エラー: {exc}")
            finally:
                self.current_process = None
                self.root.after(0, lambda: self._set_running(False))

        self._set_running(True)
        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()

    def _after_pipeline_success(self, artifacts_dir: str) -> None:
        job_dir = artifacts_dir.strip()
        if job_dir and Path(job_dir).exists():
            self.review_job_dir.set(job_dir)
            self._append_log(f"レビュー対象を自動設定: {job_dir}")
        else:
            self.set_latest_job_dir()
        loaded = self._load_review_candidates_safe()
        if loaded:
            self._append_log("一気通し完了 -> レビュー候補を自動読込しました。")
        else:
            self._append_log(
                "一気通しは完了しましたがレビュー候補の自動読込に失敗しました。"
                "job-dir を確認して [読込] を再実行してください。"
            )

    def _after_search_success(self) -> None:
        self.load_search_results()
        self._append_log("検索完了 -> 候補一覧を自動読込しました。")

    def _show_selected_candidate_summary(self) -> None:
        selected = self.search_result_map.get(self.search_result_var.get().strip(), {})
        if not selected:
            self._set_search_result_summary("候補を選択してください。")
            return
        summary = "\n".join(
            [
                f"video_id: {selected.get('video_id', '')}",
                f"title: {selected.get('title', '')}",
                f"channel: {selected.get('channel_title', '')}",
                f"duration: {selected.get('duration', '')} sec",
                f"url: {selected.get('url', '')}",
                f"description: {str(selected.get('description', ''))[:240]}",
            ]
        )
        self._set_search_result_summary(summary)

    def load_search_results(self) -> None:
        path = self.project_root / "outputs" / "video_candidates.json"
        if not path.exists():
            self._append_log("検索結果ファイルが見つかりません: outputs/video_candidates.json")
            return
        payload = self._read_json(path)
        videos = payload.get("videos", [])
        if not isinstance(videos, list) or not videos:
            self._append_log("検索結果が空です。先に検索実行してください。")
            self.search_result_map = {}
            self.search_results_raw = []
            self.search_result_combo.configure(values=[])
            self.search_result_var.set("")
            self.search_result_count_var.set("表示 0 / 全 0")
            self._set_search_result_summary("候補なし")
            return
        self.search_results_raw = [item for item in videos if isinstance(item, dict)]
        self.apply_search_result_filter()

    def _safe_int(self, value: object, default: int) -> int:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return default

    def _resolve_min_duration_for_search(self) -> int:
        if not self.long_only_var.get():
            return 0
        min_duration = self._safe_int(self.min_duration_var.get(), 600)
        if min_duration < 0:
            return 0
        return min_duration

    def _resolve_video_duration_for_search(self) -> str:
        return "long" if self.long_only_var.get() else "any"

    def apply_search_result_filter(self) -> None:
        if not self.search_results_raw:
            self.search_result_map = {}
            self.search_result_combo.configure(values=[])
            self.search_result_var.set("")
            self.search_result_count_var.set("表示 0 / 全 0")
            self._set_search_result_summary("候補なし")
            return
        min_duration = self._safe_int(self.min_duration_var.get(), 600)
        if min_duration < 0:
            min_duration = 0
        values: list[str] = []
        mapping: dict[str, dict] = {}
        filtered: list[dict] = []
        for item in self.search_results_raw:
            duration = self._safe_int(item.get("duration", 0), 0)
            if self.long_only_var.get() and duration < min_duration:
                continue
            filtered.append(item)
        for idx, item in enumerate(filtered, start=1):
            title = str(item.get("title", "")).replace("\n", " ").strip()
            if len(title) > 55:
                title = title[:55] + "..."
            duration = item.get("duration", "")
            label = f"{idx:02d} | {duration}s | {title}"
            mapping[label] = item
            values.append(label)
        self.search_result_map = mapping
        self.search_result_combo.configure(values=values)
        if values:
            self.search_result_var.set(values[0])
            self._show_selected_candidate_summary()
        else:
            self.search_result_var.set("")
            self._set_search_result_summary("フィルタ条件に一致する候補がありません。")
        all_count = len(self.search_results_raw)
        self.search_result_count_var.set(f"表示 {len(values)} / 全 {all_count}")
        self._append_log(
            f"検索候補を読込: 表示={len(values)} / 全件={all_count} (min_duration={min_duration}s long_only={self.long_only_var.get()})"
        )

    def run_selected_candidate_pipeline(self) -> None:
        selected = self.search_result_map.get(self.search_result_var.get().strip(), {})
        if not selected:
            self._append_log("先に検索結果候補を選択してください。")
            return
        url = str(selected.get("url", "")).strip()
        if not url:
            self._append_log("選択候補にURLがありません。")
            return
        cmd = [
            sys.executable,
            "-u",
            "src/pipeline/run_pipeline.py",
            "--mode",
            "url",
            "--url",
            url,
            "--language",
            self.pipeline_language.get().strip() or "ja",
            "--max-clips",
            self.max_clips.get().strip() or "1",
            "--output-profile",
            self.output_profile_var.get().strip() or "clip",
        ]
        self._run_command(cmd, run_kind="pipeline")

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
            "--min-duration-seconds",
            str(self._resolve_min_duration_for_search()),
            "--video-duration",
            self._resolve_video_duration_for_search(),
        ]
        self._run_command(cmd, run_kind="search")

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

        self._run_command(cmd, run_kind="edit")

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
            "--output-profile",
            self.output_profile_var.get().strip() or "clip",
            "--min-duration-seconds",
            str(self._resolve_min_duration_for_search()),
            "--video-duration",
            self._resolve_video_duration_for_search(),
        ]
        if mode == "keyword":
            cmd.extend(["--query", search_input])
        elif mode == "url":
            cmd.extend(["--url", search_input])
        else:
            cmd.extend(["--channel", search_input])

        self._run_command(cmd, run_kind="pipeline")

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
