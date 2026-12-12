# Whisper Local のファイル構成

アプリの入口は [app.py](../app.py) です。[main_window.py](../whisper_local/ui/main_window.py) でメイン画面を入力、操作ボタン、進捗、結果、書き出しの順に組み立てます。画面の「使い方」に表示する文章は [quickstart.txt](quickstart.txt) で変更できます。

## フォルダーの役割

| 場所 | 内容 |
| --- | --- |
| 直下 | Windowsの `start.cmd`、Macの `start.command`、起動・セットアップ・更新復旧の入口、利用案内 |
| `whisper_local/ui`、`core` | メイン画面、テーマ、更新画面、処理の振り分けとメディアの読み込み |
| `whisper_local/recognition` | 音声の区切り、認識処理。モデル固有の実装は `whisper`、`granite`、`haas` に分かれています |
| `whisper_local/live`、`capture`、`noise` | リアルタイム文字起こし、画面・ウィンドウ・Chromeタブの録画、ノイズ除去 |
| `whisper_local/speakers`、`overlap` | 話者判別と声の記憶、同時発話の分離 |
| `whisper_local/corrections`、`comparison`、`library` | 校正と辞書、モデル比較、履歴と記事の検索 |
| `whisper_local/subtitles`、`video` | 字幕表示とタイムライン、映像のプレビューとMP4出力 |
| `whisper_local/storage`、`system`、`setup` | 保存・バックアップ、OS別の処理、セットアップ |
| `resources`、`requirements` | アイコンとモデルの検証用ファイル、必要なライブラリの一覧 |
| `UserData`、`models`、`backups` | 利用者のデータ、取得済みのモデル、バックアップ。ソース更新の対象外です |

## 変更したい機能から探す

| 目的 | 主なファイル | 確認すること |
| --- | --- | --- |
| メイン画面と配色 | [main_window.py](../whisper_local/ui/main_window.py)、[ui_theme.py](../whisper_local/ui/ui_theme.py) | 最小サイズでの一覧表示、ライト・ダーク切り替え |
| 開始、進捗、停止、途中結果の復元 | [app_jobs.py](../whisper_local/ui/app_jobs.py)、[engine.py](../whisper_local/core/engine.py) | 完了と中断でそれぞれ正しい結果を開くか |
| 動画と音声の区切り方 | [file_segmentation.py](../whisper_local/recognition/file_segmentation.py)、[file_transcription.py](../whisper_local/recognition/file_transcription.py) | 区間をまたいでも発言と単語の時刻がずれないか |
| モデルの選択とプロセス管理 | [recognition_models.py](../whisper_local/recognition/recognition_models.py)、[recognizer_process.py](../whisper_local/recognition/recognizer_process.py) | 認識中の停止、GPUからCPUへの切り替え、再開 |
| モデル固有の設定 | [whisper_hf_asr.py](../whisper_local/recognition/whisper/whisper_hf_asr.py)、[granite_asr.py](../whisper_local/recognition/granite/granite_asr.py)、[haas_asr.py](../whisper_local/recognition/haas/haas_asr.py) | 言語、ヒント、対応する処理方式 |
| リアルタイム設定 | [realtime_settings_ui.py](../whisper_local/live/realtime_settings_ui.py)、[realtime_ui.py](../whisper_local/live/realtime_ui.py)、[recording_settings.py](../whisper_local/live/recording_settings.py) | 順に画面の配置、操作、設定の保存を担当 |
| 録音、リアルタイム認識 | [realtime.py](../whisper_local/live/realtime.py)、[realtime_audio.py](../whisper_local/live/realtime_audio.py)、[live_models.py](../whisper_local/live/live_models.py) | 初回起動、停止、同じモデルでの再開 |
| 字幕表示と後から届く補正 | [realtime_events.py](../whisper_local/live/realtime_events.py)、[live_context.py](../whisper_local/corrections/live_context.py)、[overlap_service.py](../whisper_local/overlap/overlap_service.py) | 確定済みの字幕や手動の変更を保てるか |
| 話者の名前と学習用音声 | [speaker_memory.py](../whisper_local/speakers/speaker_memory.py)、[speaker_review_ui.py](../whisper_local/speakers/speaker_review_ui.py)、[live_speakers.py](../whisper_local/speakers/live_speakers.py) | 発言と話者の対応、移動や削除の取り消し |
| 誤変換の学習と辞書 | [manual_corrections.py](../whisper_local/corrections/manual_corrections.py)、[correction_memory.py](../whisper_local/corrections/correction_memory.py)、[corrections.py](../whisper_local/corrections/corrections.py) | メイン画面とプレビューで同じ修正を記憶するか |
| 比較、保存した記録、記事検索 | [comparison.py](../whisper_local/comparison/comparison.py)、[transcript_library.py](../whisper_local/library/transcript_library.py)、[research_library.py](../whisper_local/library/research_library.py) | 同じ元音声、検索条件、記録の参照先 |
| 動画の選択、編集、出力 | [video_source_ui.py](../whisper_local/video/video_source_ui.py)、[video_preview_ui.py](../whisper_local/video/video_preview_ui.py)、[preview_edits.py](../whisper_local/video/preview_edits.py)、[video.py](../whisper_local/video/video.py) | キャンセル、編集だけ保存、MP4保存 |
| 字幕バーと時刻の調整 | [caption_timeline_ui.py](../whisper_local/subtitles/caption_timeline_ui.py)、[caption_timeline.py](../whisper_local/subtitles/caption_timeline.py)、[caption_timing.py](../whisper_local/subtitles/caption_timing.py) | ドラッグと数値入力の両方で同じ制限が働くか |
| 更新、データの引き継ぎ | [app_update.py](../app_update.py)、[user_data.py](../whisper_local/storage/user_data.py)、[data_backup.py](../whisper_local/storage/data_backup.py) | 旧版からの更新、復元、元に戻す操作 |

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

開発と配布のブランチは `stable` です。`main` は旧版からの移行専用です。旧版の許可リストにないフォルダーを `main` に入れると旧版から更新できなくなります。移行用の版は直前の更新が成功した記録を確認し、利用者が開始した更新の続きを一度だけ実行します。

[app_update.py](../app_update.py) は単独で復旧できるようにルートに置き、アプリ本体に依存させません。更新対象は `source_path` で検証します。新しい実装は `whisper_local/` に配置し、テストは `tests/`、説明書は `docs/` に追加します。設定や学習データ、モデル本体、仮想環境、作業用キャッシュは配布しません。

ルートの参照には [whisper_local.paths.ROOT](../whisper_local/paths.py) を使います。別プロセスはインストール先を作業フォルダーにして `python -m whisper_local.core.engine` のようにモジュール名で起動します。サブフォルダーを個別に `sys.path` には追加しません。

[READMEのテスト手順](../README.md#検証と開発)で一括確認できます。[tests/test_recognizer_process.py](../tests/test_recognizer_process.py) はモデル間の通信や再試行を、[tests/test_app_workflows.py](../tests/test_app_workflows.py) は停止後の復元や手動修正の保護を検証します。Macの自動テストには [字幕プレビューと書き出した映像を確認するテスト](../tests/timeline_smoke.py) も含まれています。
