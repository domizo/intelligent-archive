# README画像の出典

| 画像 | 作成方法 |
| --- | --- |
| [キービジュアル](intelligent-archive-hero.webp) | 組み込みImageGenで生成し、1600 × 616 pxのWebPに変換した。 |
| [macOSの画像プレビュー](macos-image-preview.webp) | ビルド20でBasic 0.1の `Still-Forms.aiarc` を開き、「プレビューのみ」で [Pavilion at Dawn](artwork/Pavilion-at-Dawn.jpg) を表示した。1,640 × 1,212 px。 |
| [FinderのQuick Look](macos-quick-look.webp) | 同じBasicアーカイブをFinderで選び、スペースキーで一覧を開き、[Coastal Gallery](artwork/Coastal-Gallery.jpg) を表示した。1,700 × 1,166 px。 |
| [macOSのローカルAI](macos-local-ai.jpg) | ローカルAIを同梱したビルド20で `Still-Forms-Notes.aiarc` に質問した。gpt-oss-20bの回答と、参照した `Notes/Exhibition.txt` の原本範囲 `[0, 184)` が表示されている。1,220 × 1,056 px。 |

2026-12-09にApple Silicon Mac（macOS 26.6.2）で撮影した。資料は架空の展覧会用に作成した。画像のサンプルは組み込みImageGenで生成してJPEGに変換し、通常の `aiarc pack` でBasicに格納した。Finderとアプリでは原本を展開せずに画像を表示した。CLIで両画像と参照したテキストの原本バイトを照合した。

## 英語READMEのスクリーンショット

このMacでアプリの画面をビルド25、FinderのQuick Lookをビルド26で英語表示にして撮影し、WebPに変換した。CodexとClaudeの連携画面は初期画面から開き、利用者のアーカイブのパスが表示されない状態で撮影した。日本語READMEの画像は従来のキャプチャを使う。

| 画像 | 撮影内容 |
| --- | --- |
| [アプリ内プレビュー](macos-image-preview-en.webp) | `Still-Forms.aiarc` 内の [Pavilion at Dawn](artwork/Pavilion-at-Dawn.jpg) を **Preview Only** で表示した。 |
| [FinderのQuick Look](macos-quick-look-en.webp) | Finderで `Still-Forms.aiarc` を選んでスペースキーを押し、[Coastal Gallery](artwork/Coastal-Gallery.jpg) を表示した。**Original**、**Stored**、**Metadata verified** が英語で表示された。画像の原本をCLIで照合した。1,700 × 1,166 px。 |
| [Codex連携](macos-connect-codex-en.webp) | **Connect to AI** の **Codex Desktop** タブで、添付用スキルの導入済み版と同梱版を表示した。 |
| [Claude連携](macos-connect-claude-en.webp) | **Claude Desktop** タブで、拡張の導入済み版と同梱版、**Save Claude Extension…** を表示した。 |
| [ローカルAIの英語回答](macos-local-ai-en.webp) | `Still-Forms-Notes.aiarc` の展覧会開催日を英語で質問した。回答の開催日と、参照した `Notes/Exhibition.txt` の原本範囲 `[0, 184)` を、CLIで読み取った原本と照合した。 |

## プレビュー用作品の生成プロンプト

### Pavilion at Dawn

```text
Use case: photorealistic-natural. Asset: standalone landscape editorial photograph for a creative archive's media collection, approximately 3:2. An immaculate modernist concrete art pavilion intersecting a shallow reflective reflecting pool, with warm off-white limestone, a monolithic cantilever, one burgundy Japanese maple, soft mist, distant hills and a tranquil blue-gray sky. Shoot from low eye level at a diagonal, with the geometric building and dark red tree grouped near the center-right, legible at small size. Soft early morning cinematic light, subtle natural film grain, richly differentiated stone and water textures, restrained warm ivory, ink blue and oxblood color palette, refined editorial architectural photography. Strong clear silhouette and believable reflections, balanced margins, image fills the entire frame. No UI, no text, no framing mat, no logos, no watermark, no people.
```

### Coastal Gallery

```text
Use case: photorealistic-natural. Asset: a second standalone landscape editorial photograph, 3:2, for the same design archive as an art pavilion photo. The scene is a minimalist gallery interior: soft raking daylight on a tall rust-red rectangular steel sculpture, warm textured travertine floors, and one large circular cutout framing a sliver of blue-gray coastal sky. Minimal architectural photography with clean perspective, soft shadows, a spare composition, subtle film grain, restrained warm ivory, rust, and cool slate palette. Sculpture and aperture well clear of edges, rich but calm, believable materials. The picture fills the frame. No people, text, logos, UI, watermark or picture frame.
```

## キービジュアルの生成プロンプト

```text
Use case: stylized-concept. Asset type: landscape GitHub README hero for Intelligent Archive, illustrating reading only the needed part of an archive. Center the entire scene vertically in a wide horizontal strip, with good empty margins above and below for a 2.6:1 crop. Show a single elegant closed archive case made from a few stacked machined layers slightly left of center, its forest green satin metal edges softly illuminated. From a precise, narrow seam near the top, just one thin semitranslucent pale mint page-like slice is sliding out to the right, separating into the light. Keep all the other layers physically contained and visibly closed. Dark petroleum green seamless studio backdrop, soft side lighting, muted mint highlights, restrained depth, generous negative space on the sides. A refined tactile product photograph feel with natural shadows and no overbright glow. No type, numbers, binary code, interface, circuitry, symbols, branding, watermark, human figures, or decoration. No stacks of loose pages. Make the archive and isolated slice legible as a thumbnail.
```

## 内蔵索引の説明図とベンチマーク

[説明図](indexed-archive-flow.webp)は、複数の原本を検索索引と一緒に収め、該当箇所を照合する流れを示す。組み込みのImageGenでテキストから新規生成し、`cwebp -q 89 -m 6 -metadata none` でWebPに変換した。日英のREADMEで同じ画像を使用する。

グラフの[英語版](codex-embedded-search-en.svg)と[日本語版](codex-embedded-search-ja.svg)は、[Codexの実測値](../../../benchmarks/results/desktop-read/codex-embedded.json)から[生成スクリプト](../../../benchmarks/render_embedded_search.py)で描画する。リポジトリ直下で `python3 -B benchmarks/render_embedded_search.py` を実行すると再生成できる。`--check` を付けるとファイルを書き換えずに照合できる。棒の長さは各行とも0〜100%の共通目盛りで、索引なしと比べて短縮した時間の割合を示す。速度比は丸める前の中央値から求めた。

### 説明図の生成プロンプト

```text
Use case: infographic-diagram. Create a premium, minimalist 3D editorial illustration for the README of a macOS archive tool. Very wide panoramic banner, 2.75:1 landscape, all items on a single soft warm ivory seamless studio surface. Visual story from left to right across the width: many documents, one searchable archive with its index inside, one verified passage. On the LEFT a small fanned stack of cream paper documents with precise slate hairlines and subtle terracotta, blue and ochre index tabs. A short slim graphite arrow points to the RIGHT, to the CENTER object. In the CENTER one iconic low rectangular archive case with tactile dark petrol-green satin anodized metal, softly rounded corners, and a single contrasting thin brass index layer integrated flush between its tiers. On its broad front edge engrave the exact lowercase extension ".aiarc" once in clean, legible white sans-serif. A beautiful small magnifier tilted over the integrated index layer, glass lens and brass rim. A second short matching graphite arrow points RIGHT to a single ivory excerpt slip with three fine slate rules and one distinctly highlighted golden yellow line. A small deep teal circle bearing a simple white checkmark touches the lower right corner of this slip. Use an orderly near-isometric view, all objects on the same baseline and all clearly separated. Elegant precise industrial design, natural soft contact shadows, realistic paper edges and glass reflections, balanced negative space around silhouettes. Make the archive the largest form, the paper groups smaller, fit the whole composition with generous side margins, little empty space vertically. Quiet neutral palette, no tint over the background. The only text anywhere is ".aiarc". No other letters, digits, labels, UI, logos, faces, scenic decoration or frame.
```
