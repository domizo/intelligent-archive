# ADR 0049 macOSアプリのPDFプレビュー

macOSアプリの詳細ペインと「プレビューのみ」で、選択したPDFのページを表示する。PDF内の前後の移動はページ用のボタンに割り当て、現在のページと総ページ数を示す。プレビュー専用表示の矢印キーは [ウインドウ内プレビュー](0048-macos-window-preview.md) で定めたファイル間の移動に使う。[PDFの操作と制限](../phase2.md#pdfのページ表示)

PDFを開くときは、既存Readerで選択されたファイルの範囲を検証して読み取る。PDFの原本は上限32 MiBのメモリ内データとしてCore Graphicsに渡す。総ページ数は1〜5,000ページとし、選択されたページを、裁ち落としを反映した表示領域と向きに合わせて白地へ描画する。描画の長辺は最大2,048ピクセルとする。アーカイブ内でPDFを選んだときだけ取り込み、原本ファイルや描画結果をディスクに書き出さない。[Core GraphicsのPDF文書](https://developer.apple.com/documentation/coregraphics/cgpdfdocument)・[PDFページの描画](https://developer.apple.com/documentation/coregraphics/cgcontext/drawpdfpage(_:))

プレビューは静的なページ表示として扱い、PDFに含まれるリンクやフォーム、添付、アクションのためにアプリやネットワークを起動しない。ロックされた文書、読み取れない文書、上限を超える文書はファイル情報に戻す。描画できないページには表示エラーを出し、ページの切替操作は使えるようにする。
