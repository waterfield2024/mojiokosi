# Whisper Local のファイル構成

アプリの入口は [app.py](../app.py) です。メイン画面は入力、操作ボタン、進捗、結果、書き出しの順に組み立てます。画面の「使い方」に表示する文章は [quickstart.txt](quickstart.txt) で変更できます。

## 変更したい機能から探す

| 目的 | 主なファイル | 確認すること |
| --- | --- | --- |
| メイン画面と配色 | [app.py](../app.py)、[ui_theme.py](../ui_theme.py) | 最小サイズでの一覧表示、ライト・ダーク切り替え |
| 開始、進捗、停止、途中結果の復元 | [app_jobs.py](../app_jobs.py)、[engine.py](../engine.py) | 完了と中断でそれぞれ正しい結果を開くか |
| 動画と音声の区切り方 | [file_segmentation.py](../file_segmentation.py)、[file_transcription.py](../file_transcription.py) | 区間をまたいでも発言と単語の時刻がずれないか |
| モデルの選択とプロセス管理 | [recognition_models.py](../recognition_models.py)、[recognizer_process.py](../recognizer_process.py) | 認識中の停止、GPUからCPUへの切り替え、再開 |
| モデル固有の設定 | [whisper_hf_asr.py](../whisper_hf_asr.py)、[granite_asr.py](../granite_asr.py)、[haas_asr.py](../haas_asr.py) | 言語、ヒント、対応する処理方式 |
| リアルタイム設定 | [realtime_settings_ui.py](../realtime_settings_ui.py)、[realtime_ui.py](../realtime_ui.py)、[recording_settings.py](../recording_settings.py) | 順に画面の配置、操作、設定の保存を担当 |
| 録音、リアルタイム認識 | [realtime.py](../realtime.py)、[realtime_audio.py](../realtime_audio.py)、[live_models.py](../live_models.py) | 初回起動、停止、同じモデルでの再開 |
| 字幕表示と後から届く補正 | [realtime_events.py](../realtime_events.py)、[live_context.py](../live_context.py)、[overlap_service.py](../overlap_service.py) | 確定済みの字幕や手動の変更を保てるか |
| 話者の名前と学習用音声 | [speaker_memory.py](../speaker_memory.py)、[speaker_review_ui.py](../speaker_review_ui.py)、[live_speakers.py](../live_speakers.py) | 発言と話者の対応、移動や削除の取り消し |
| 誤変換の学習と辞書 | [manual_corrections.py](../manual_corrections.py)、[correction_memory.py](../correction_memory.py)、[corrections.py](../corrections.py) | メイン画面とプレビューで同じ修正を記憶するか |
| 比較、保存した記録、記事検索 | [comparison.py](../comparison.py)、[transcript_library.py](../transcript_library.py)、[research_library.py](../research_library.py) | 同じ元音声、検索条件、記録の参照先 |
| 動画の選択、編集、出力 | [video_source_ui.py](../video_source_ui.py)、[video_preview_ui.py](../video_preview_ui.py)、[preview_edits.py](../preview_edits.py)、[video.py](../video.py) | キャンセル、編集だけ保存、MP4保存 |
| 字幕バーと時刻の調整 | [caption_timeline_ui.py](../caption_timeline_ui.py)、[caption_timeline.py](../caption_timeline.py)、[caption_timing.py](../caption_timing.py) | ドラッグと数値入力の両方で同じ制限が働くか |
| 更新、データの引き継ぎ | [app_update.py](../app_update.py)、[user_data.py](../user_data.py)、[data_backup.py](../data_backup.py) | 旧版からの更新、復元、元に戻す操作 |

## 処理を追うときの入口

### ファイルとYouTube

1. `App.start` が入力を確認し、`JobControls.launch_worker` がジョブごとの作業フォルダに `request.json` を作ります。
2. `engine.run_job` が処理を振り分けます。通常の文字起こしは `run_transcription_job`、2モデル比較は `comparison.run_comparison` に進みます。
3. バックグラウンド処理から届いた結果を `JobControls.handle_worker_event` が受け取ります。中断時は、保存済みの途中結果があればそこから開きます。

### リアルタイム

1. `live_models.LiveModels` は読み込んだモデルを保持します。録音ごとに `realtime.run_live` が新しい `_LiveSession` を作ります。
2. `_transcribe_chunk` が音声を認識します。途中の字幕は `live_preview`、確定した発言は `live_segments` で画面に送ります。ノイズ除去は認識用の音声にだけ適用します。
3. 発言を送った後で、声の分離と文章整理を行います。`LiveEventHandlers` が遅れて届いた補正と、ユーザーが行った編集を照合します。
4. 停止後に `_LiveSession.close` が録音や録画を終了し、`_finish_transcript` が最終結果を保存します。

### 編集と保存

字幕の調整時刻は `caption_timing` に記録します。音声の再生や話者の学習には元の `start` と `end` を使います。プレビューで保存を確定すると `edited.json` に編集結果が残り、元の `result.json` から区別できます。

## 更新とテスト

旧版の更新機能は [app_update.py](../app_update.py) の `source_path` で受け取れるファイルを制限しています。実行用のPythonファイルはルート、テストは `tests/`、説明書は `docs/` に配置しています。配布対象に `UserData/`、学習音声、モデル本体、仮想環境、作業用キャッシュは含みません。

[READMEのテスト手順](../README.md#検証と開発)で一括確認できます。[tests/test_recognizer_process.py](../tests/test_recognizer_process.py) はモデル間の通信や再試行を、[tests/test_app_workflows.py](../tests/test_app_workflows.py) は停止後の復元や手動修正の保護を検証します。Macの自動テストには [字幕プレビューと書き出した映像を確認するテスト](../tests/timeline_smoke.py) も含まれています。
