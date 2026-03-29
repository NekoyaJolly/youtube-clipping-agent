# Phase6 レビュー運用フロー（4-2版）

## 目的
Phase5A〜5Cで生成された候補を既存GUIで比較し、採用結果を構造化JSONとして保存する。

## 入力ファイル
- `outputs/jobs/<job_id>/metadata/ranked_clip_candidates.json`
- `outputs/jobs/<job_id>/metadata/title_candidates.json`
- `outputs/jobs/<job_id>/metadata/thumbnail_candidates.json`

## 出力ファイル
- `outputs/jobs/<job_id>/review/review_result.json`
- `outputs/jobs/<job_id>/review/selected_title.json`
- `outputs/jobs/<job_id>/review/selected_thumbnail.json`

## GUI手順
1. `python src/gui/simple_gui.py` を起動する。
2. 「レビュー（Phase6）」で `job-dir` を指定する。
   - `最新` ボタンで最新ジョブを自動選択可能。
3. `読込` ボタンで clip/title/thumbnail 候補を読み込む。
4. 採用候補を選択し、`status` を設定する。
5. `rejected` の場合は `comment` を必須入力する。
6. `採用結果保存` を実行する。

## ステータス定義
- `pending_review`: 一次確認待ち
- `approved`: 採用
- `rejected`: 差し戻し（コメント必須）
- `on_hold`: 保留

## バリデーション
- `rejected` のときコメント未入力は保存エラーにする。
- clip/title/thumbnail 未選択時は保存しない。

## 備考
- 本Phaseでは Google Sheets/GAS 連携は行わない。
- 後続Phaseで外部通知や台帳連携を追加する前提で、まずJSON保存を正とする。
