# youtube-clipping-agent

YouTube切り抜き動画自動制作システムの実装プロジェクトです。  
本リポジトリは、段階的に `Phase 0 -> Phase 9` を進める前提で構成します。

## 現在の実装範囲
- Phase 0: 基本設計・ガードレール定義（完了）
- Phase 1: 入力受付と動画取得（最小実装）
- Phase 2: 字幕取得/文字起こし/無音抽出（CLI実装）
- Phase 3: 切り抜き候補抽出（CLI実装）
- Phase 4: 切り抜き動画編集（CLI実装）
- Phase 5A: AIによる切り抜き候補再ランキング（CLI実装）
- Phase 5B: タイトル候補生成 + ルール検証（CLI実装）
- Phase 5C: サムネ候補生成（CLI実装）
- Phase 6: GUIレビュー結果保存（JSON）
- Phase 7: 差し戻し理由の構造化 + 学習データ化（CLI実装）

## ディレクトリ構成
- `docs/`: 要件定義・運用フロー文書
- `configs/`: ガードレール・カテゴリ定義などの設定ファイル
- `src/`: 実装コード（Phase 1以降）
- `outputs/`: 実行生成物（JSON、ログ、動画など）

## Phase 0 成果物
- `docs/requirements.md`
  - システム目的、スコープ、責務、権利確認、禁止条件、設定管理方針
- `docs/review_state_flow.md`
  - `pending_review/approved/rejected/on_hold` の状態遷移と必須記録項目
- `configs/guardrails.yaml`
  - 公開前ガードレール、禁止・除外条件、レビュー時の必須バリデーション
- `configs/rejection_categories.json`
  - 差し戻しカテゴリ定義、工程マッピング、レビュー記録要件

## 運用方針
- 公開可否の最終判断は必ず人間が行う
- 自動公開は実装しない
- ルール変更は `configs/` 更新を第一選択とする
- 差し戻し時はカテゴリ＋コメントを必須入力とする

## Phase 1 開始前チェックリスト
- [ ] YouTube Data API の利用準備（APIキーまたはOAuth）が完了している
- [ ] `configs/guardrails.yaml` の権利確認項目・禁止条件が運用に合っている
- [ ] `configs/rejection_categories.json` のカテゴリがレビュー運用に合っている
- [ ] 入力形式（`keyword` / `channel` / `url`）の優先順位を決めた
- [ ] 取得結果の共通JSONスキーマ草案（video_id, title, published_at など）を確認した
- [ ] 保存先（`outputs/`）とログ方針を確定した

## 次アクション（推奨）
1. Phase 1の最小実装としてURL直指定取得から着手
2. 候補動画JSONスキーマを先に固定
3. 除外ルールを `configs/` で読み込む構成を先に実装

## Phase 1 実行方法（CLI）
- 実装ファイル
  - `src/acquisition/youtube_fetcher.py`
  - `src/acquisition/youtube_search.py`
  - `configs/acquisition_rules.yaml`
  - `outputs/video_candidates.json`

- 実行例（URL直指定）
  - `python src/acquisition/youtube_search.py --mode url --input "https://www.youtube.com/watch?v=VIDEO_ID" --api-key "YOUR_API_KEY"`

- 実行例（キーワード）
  - `python src/acquisition/youtube_search.py --mode keyword --input "AI ニュース" --limit 10 --api-key "YOUR_API_KEY"`

- 実行例（チャンネル）
  - `python src/acquisition/youtube_search.py --mode channel --input "UC_x5XG1OV2P6uZZ5FSM9Ttw" --limit 10 --api-key "YOUR_API_KEY"`

- APIキー未設定時
  - エラー内容を `outputs/video_candidates.json` に保存し、処理を終了します。
  - `.env` がある場合は自動で読み込みます（`YOUTUBE_API_KEY=...`）。

## Phase 2 実行方法（CLI）
- 実装ファイル
  - `src/preprocess/transcript_loader.py`
  - `src/preprocess/audio_transcriber.py`
  - `src/preprocess/silence_detector.py`
  - `outputs/transcript.json`
  - `outputs/silence_segments.json`
  - `outputs/utterance_segments.json`

- 実行例（YouTube字幕を優先）
  - `python src/preprocess/transcript_loader.py --video-url "https://www.youtube.com/watch?v=VIDEO_ID" --language ja`

- 実行例（字幕が無い場合にローカル媒体から文字起こし）
  - `python src/preprocess/transcript_loader.py --media-path "C:/path/to/input.mp4" --language ja --whisper-model base`

- 依存条件
  - 無音検出・音声抽出には `ffmpeg` が必要
  - 文字起こしフォールバックには `openai-whisper` が必要

## Phase 3 実行方法（CLI）
- 実装ファイル
  - `src/clipping/candidate_generator.py`
  - `src/clipping/scorer.py`
  - `src/clipping/run_clipping.py`
  - `configs/clipping_rules.yaml`
  - `outputs/clip_candidates.json`

- 実行例
  - `python src/clipping/run_clipping.py --transcript outputs/transcript.json --silence outputs/silence_segments.json --source-video-id "VIDEO_ID"`

- 出力スキーマ（候補ごと）
  - `clip_id`
  - `start`
  - `end`
  - `score`
  - `reason`
  - `source_video_id`

- 注意
  - `transcript.json` の `segments` が空の場合、候補は生成されずエラー理由のみ出力されます。

## Phase 4 実行方法（CLI）
- 実装ファイル
  - `src/editing/clip_renderer.py`
  - `src/editing/subtitle_burner.py`
  - `src/editing/thumbnail_extractor.py`
  - `configs/editing_rules.yaml`
  - `outputs/rendered/render_log.json`

- 実行例
  - `python src/editing/clip_renderer.py --input-video "C:/path/to/input.mp4" --candidates outputs/clip_candidates.json --rules configs/editing_rules.yaml --output-dir outputs/rendered --max-clips 1`

- オプション例（字幕焼き込み）
  - `python src/editing/clip_renderer.py --input-video "C:/path/to/input.mp4" --subtitle-file "C:/path/to/subtitles.srt"`
  - `configs/editing_rules.yaml` の `render.burn_subtitle` を `true` に設定してください。

- 主な出力
  - `outputs/rendered/{clip_id}.mp4`
  - `outputs/rendered/{clip_id}.jpg`
  - `outputs/rendered/render_log.json`

## Phase 4 前提条件
- `ffmpeg` が `PATH` 上で実行可能であること
- `outputs/clip_candidates.json` の `candidates` が空でないこと
- `--input-video` に Phase4 で切り抜く元動画ファイルを指定すること

## トラブルシュート
- `ffmpeg is required but not found in PATH.` が出る
  - `ffmpeg -version` で確認し、シェル再起動後に再実行してください。
- `No clip candidates were found in outputs/clip_candidates.json.` が出る
  - 先に Phase2 と Phase3 を実行してください。
  - `outputs/transcript.json` の `errors`、`outputs/clip_candidates.json` の `errors` / `notes` を確認してください。
- `Input video not found` が出る
  - `--input-video` のパスを絶対パスで再指定してください。

## 簡易GUI（検索入力 + 編集進捗表示）
- 起動
  - `python src/gui/simple_gui.py`
- できること
  - Phase1: 検索指示（`mode` と `input`）をGUIから実行
  - 統合CLI: 検索指示から Phase1〜5C の一気通し実行
  - Phase4: 動画編集をGUIから実行
  - Phase6: 生成済み候補を読み込み、採用結果をJSON保存
  - 下部の「進捗ログ」に実行中ログを動的表示（Phase4はクリップごとのステップ表示）
- 補足
  - GUIは内部で既存CLIを呼び出す薄いラッパーです。
  - 既存の `outputs/*.json` / `outputs/rendered/*` をそのまま利用します。
  - 一気通し実行では `mode` / `input` / `limit` / `language` / `max-clips` を使って `src/pipeline/run_pipeline.py` を起動します。

## 統合CLI（Phase1〜5C 一気通し）
- 実装ファイル
  - `src/pipeline/run_pipeline.py`
  - `src/pipeline/artifact_manager.py`
  - `src/pipeline/state_manager.py`
  - `src/acquisition/video_selector.py`
  - `src/acquisition/asset_downloader.py`
  - `configs/pipeline_rules.yaml`

- 前提条件
  - `YOUTUBE_API_KEY` が `.env` または環境変数に設定されていること
  - `GEMINI_API_KEY` が `.env` または環境変数に設定されていること
  - `ffmpeg` が `PATH` 上で実行可能であること
  - 動画取得のため `yt-dlp` が利用可能であること
    - 例: `pip install yt-dlp`
  - 統合CLIは `yt-dlp` の更新を 24 時間に 1 回だけ自動で試行します。失敗時は現行版で続行します。

- 実行例（キーワード）
  - `python src/pipeline/run_pipeline.py --mode keyword --query "AI ニュース"`

- 実行例（URL）
  - `python src/pipeline/run_pipeline.py --mode url --url "https://www.youtube.com/watch?v=VIDEO_ID"`

- 実行例（Phase5A〜5Cを含める）
  - `python src/pipeline/run_pipeline.py --mode keyword --query "AI ニュース" --metadata-rules configs/metadata_rules.yaml --thumbnail-rules configs/thumbnail_rules.yaml`

- 選択ルールの例
  - 先頭1件: `--select top1`
  - インデックス指定: `--select index --select-index 2`
  - `video_id` 指定: `--select-video-id VIDEO_ID`

- 主な出力先
  - `outputs/jobs/<job_id>/candidate_videos.json`
  - `outputs/jobs/<job_id>/selected_video.json`
  - `outputs/jobs/<job_id>/source/`
  - `outputs/jobs/<job_id>/preprocess/transcript.json`
  - `outputs/jobs/<job_id>/clipping/clip_candidates.json`
  - `outputs/jobs/<job_id>/rendered/`
  - `outputs/jobs/<job_id>/metadata/ranked_clip_candidates.json`
  - `outputs/jobs/<job_id>/metadata/ai_clip_evaluation.json`
  - `outputs/jobs/<job_id>/metadata/title_candidates.json`
  - `outputs/jobs/<job_id>/metadata/thumbnail_candidates.json`
  - `outputs/jobs/<job_id>/review/review_result.json`
  - `outputs/jobs/<job_id>/review/selected_title.json`
  - `outputs/jobs/<job_id>/review/selected_thumbnail.json`
  - `outputs/jobs/<job_id>/pipeline_state.json`
  - `outputs/jobs/<job_id>/pipeline.log`

- 失敗時の確認ポイント
  - `pipeline_state.json` の `current_step` / `error_step` / `error_message`
  - `pipeline.log` の各 Phase の標準出力・標準エラー
  - `selected_video.json` の `source_url` と `local_video_path`
  - 統合CLIは `yt-dlp` で字幕取得できる場合、それを優先して `transcript.json` を生成します。

## Phase 7 実行方法（CLI）
- 実装ファイル
  - `src/feedback/normalizer.py`
  - `src/feedback/classifier.py`
  - `src/feedback/retriever.py`
  - `src/feedback/run_feedback_pipeline.py`
  - `src/feedback/retrieve_feedback_context.py`
  - `configs/feedback_rules.yaml`

- 実行例（レビュー結果を学習データ化）
  - `python src/feedback/run_feedback_pipeline.py --jobs-root outputs/jobs --rules configs/feedback_rules.yaml`

- 主な出力
  - `outputs/feedback/feedback_dataset.json`
  - `outputs/feedback/feedback_index.json`

- 実行例（生成APIに渡す参考文脈を取得）
  - `python src/feedback/retrieve_feedback_context.py --query "タイトルが弱い" --stage title`

- 設計メモ
  - 現在は `local_keyword` retriever を利用（軽量RAG）。
  - 将来は `retriever.py` の `VectorDbFeedbackRetriever` を実装して差し替え可能な構造。
