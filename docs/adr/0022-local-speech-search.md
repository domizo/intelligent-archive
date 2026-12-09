# ADR 0022　音声の文字起こしを原本の時刻に結び付けて検索する

2026-12-08採用。§12.3とR16の音声検証では、Coreを使うPython SDKで、アーカイブ内の16 kHz・16 bit・モノラルPCM WAVを読み取る。Coreで原本のチャンクと全体のハッシュを確認し、PythonのWAVパーサーで入力を検査してからPCMサンプルを渡す。結果のファイルID・パス・BLAKE3・バイト範囲はCoreの正本レコードに基づく。時刻は原本のPCMサンプルを起点としたミリ秒の半開区間で表す。[Python SDK](../phase4-python.md)

既存のローカルCTranslate2版Whisper tinyをCPU int8で使う。モデルの指定はローカルディレクトリーに限定し、トークナイザーを含む必要ファイルの存在を推論前に確認する。faster-whisper同梱のSileroで発話区間を見つけ、それぞれ独立に文字起こしする。認識器が返した区間のローカル時刻に開始サンプルの位置を加えて原本の時刻へ戻す。合成試料では、同じモデルで音声全体を処理した場合に抜けた後半の発話をこの方法で認識できた。[Whisper tinyのモデルカード](https://huggingface.co/Systran/faster-whisper-tiny)・[faster-whisperのVAD](https://github.com/SYSTRAN/faster-whisper#vad-filter)

文字起こしの索引は実行中だけSQLiteのFTS5に置く。既存のIntelligenceと同じ `unicode61` トークナイザーを使い、検索語は引用符付きの語に分解して `MATCH` へバインドする。BM25の昇順と正本の順で順位を決め、結果に発話時刻と原本のlocatorを返す。WAV・アーカイブ・文字起こしの上限は試作で明示し、使用したモデル資産とパッケージの版は検証記録に残す。[SQLite FTS5](https://www.sqlite.org/fts5.html)・[検証結果と入力上限](../phase5-audio-search.md)
