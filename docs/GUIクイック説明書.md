# YouTube Clipping Agent GUI クイック説明書

![GUI画面](./gui_manual_screen.png)

## 1. 起動方法

プロジェクトルートで以下を実行します。

```bash
python src/gui/simple_gui.py
```

起動後、上の画像の画面が開きます。

## 2. まずやること（最短）

1. **検索指示（Phase1）**  
   - `mode` を選択（`keyword` / `url` / `channel`）  
   - `input` に検索語やURLを入力  
   - `limit` と `language` を必要に応じて設定

2. **一気通し実行（Phase1-4）ボタン**  
   - まずは既存の取得〜切り抜き生成までを実行  
   - 下部の **進捗ログ** で実行状況を確認

## 3. Phase6 レビュー保存の使い方

1. **レビュー（Phase6）** 枠で `job-dir` を指定  
   - `最新` ボタンで最新ジョブを自動選択可能
2. `読込` を押して候補を読み込む  
   - `clip` / `title` / `thumbnail` の候補が選択可能になる
3. `status` を選ぶ  
   - `pending_review` / `approved` / `rejected` / `on_hold`
4. `rejected` の場合は `comment` を入力
5. `採用結果保存` を押す

## 4. 保存されるファイル

レビュー結果は以下に保存されます。

- `outputs/jobs/<job_id>/review/review_result.json`
- `outputs/jobs/<job_id>/review/selected_title.json`
- `outputs/jobs/<job_id>/review/selected_thumbnail.json`

## 5. よくあるつまずき

- `読込` で候補が出ない  
  - 先に Phase5A〜5C（メタデータ生成）まで実行されているか確認
- 起動できない  
  - プロジェクトルートで実行しているか確認
  - 仮想環境利用時は先に有効化
