# 日本在住の個人OSS開発者向けコード署名証明書

2026-12-09（JST）に確認。Intelligent Archiveを個人名義で配布する前提で、macOSはAppleのDeveloper ID Application、Windowsの初回署名はSSL.comのIV Code Signing＋eSigner Tier 1を第一候補とする。円建て・国内窓口・手元のUSBトークンを優先する場合はセクティゴジャパン、公開済みの無料OSS向けに費用を抑える場合はCertum Open Sourceが候補になる。申請、契約、本人確認書類の提出、GitHubへの公開は未実施。[署名と公証の準備](release-distribution-signing.md)

## macOS　Apple Developer Programの個人登録

| 比較項目 | 確認内容 |
|---|---|
| 申請先 | Apple Developerアプリの日本向け画面でApple Developer Programに「個人」として登録する。加入後にAccount HolderとしてApple DeveloperのCertificates, Identifiers & Profiles、またはXcodeから **Developer ID Application** を発行する。準備済みのCLI・`.app`・Quick Look・DMGに使う。Developer ID Installerの検討は`.pkg`を選ぶ場合。[登録](https://developer.apple.com/jp/help/account/membership/enrolling-in-the-app/)・[証明書発行](https://developer.apple.com/jp/help/account/certificates/create-developer-id-certificates/) |
| 初年度・更新 | 日本のApp StoreでApple Developerアプリ内のメンバーシップは **12,800円** と表示。アプリ経由は年額の自動更新で、更新時はその時点の表示額を確認する。Appleの一般案内は年99米ドルまたは現地通貨相当。Developer IDとMacソフトウェア公証はメンバーシップの機能。[日本でのアプリ内価格](https://apps.apple.com/jp/app/apple-developer/id640199958)・[自動更新の説明](https://developer.apple.com/jp/help/account/membership/enrolling-in-the-app/)・[登録区分と機能](https://developer.apple.com/help/account/basics/about-your-developer-account/) |
| 本人確認と名義 | 2ファクタ認証を有効にしたApple Account、法的な氏名、現住所、電話番号、写真付きの公的本人確認書類を用意する。日本語の氏名はAppleの登録案内に従い半角ローマ字で入力する。書類は有効なパスポートを準備候補とし、運転免許証などが選べるかはアプリの案内に従う。地域・状況によって本人確認書類番号、追加書類や自撮りが求められる場合がある。表示名は申請する正式な個人名を基準にする。[個人登録](https://developer.apple.com/jp/programs/enroll/)・[本人確認](https://developer.apple.com/jp/help/account/membership/identity-verification/)・[アプリでの書類撮影](https://developer.apple.com/jp/help/account/membership/enrolling-in-the-app/)・[取得される本人確認情報](https://developer.apple.com/jp/support/privacy/) |

## Windows　初回リリースに使える個人名義の候補

| 優先順位と申請先 | 初年度・更新の予算 | 本人確認と条件 |
|---|---|---|
| **第一候補　SSL.com IV Code Signing＋eSigner Tier 1** | 証明書 **129米ドル／年**とeSigner年払い **180米ドル／年**を合わせて**通常309米ドル／年**、年240署名。月払いは20米ドル／月・月20署名で、12か月分を有料で利用した場合の合計は369米ドル。eSigner初回30日の無料枠、税・超過料金、更新時の価格変更は別に扱う。[IV価格](https://www.ssl.com/products/software-integrity/code-signing/iv/)・[eSigner料金](https://www.ssl.com/guide/esigner-pricing-for-code-signing/) | 日本を含む本人確認ガイドでは有効なパスポート、写真付き運転免許証などを案内。スマートフォンで書類撮影とライブ顔確認。手動の場合は書類表裏またはパスポートの顔写真ページと、書類を持った5 MP以上の自撮り。現住所が確認できないときは追加の公的書類や郵送確認の可能性がある。証明書には審査済みの個人名が入る。IVの公開要件に公開済みプロジェクトのURLは挙げられていない。[日本を含む本人確認ガイド](https://www.ssl.com/guide/identity-validation-for-ssl-com-certificates-a-complete-guide/)・[個人名義](https://www.ssl.com/products/software-integrity/code-signing/iv/) |
| **国内・物理トークンの候補　セクティゴジャパン スタンダード** | **税込60,500円／1年、USBトークン込み**の公示価格。更新時のトークン再利用とその料金、専門家への依頼費、配送費は公開情報から確定できなかった。[現行価格表](https://www.comodo.jp/products/code.html)・[トークン込みの価格案内](https://comodo.jp/topics/dtl_142) | 個人向けFAQに本人所有のドメイン、運転免許証またはパスポート、電話番号入りの公共料金の支払明細。取引銀行からのはがきと、弁護士・税理士・公認会計士・公証人による所定の意見書も列記され、両方の提出が必要かは明記されていない。トークンの案内には身分証を持った自撮りも記載されている。申込前に書類と証明書の氏名表記を国内窓口で確認する余地がある。[個人向けFAQ](https://www.comodo.jp/support/dtl_33)・[トークンの申請案内](https://comodo.jp/support/ovcodesign.html) |

eSignerはクラウドHSMに鍵を置くため、USBトークンの輸送が不要。更新時はSSL.comから本人確認資料の再提出を求められる場合がある。住所確認用の日本語書類について、翻訳の要否や受理される発行書類の日本向け一覧は確認できなかった。[署名方式の比較](https://www.ssl.com/guide/esigner-vs-hardware-token/)・[IVの更新手順](https://www.ssl.com/how-to/renewing-ev-ov-and-iv-certificates/)

SSL.com自身の物理方式は、IV用の公式価格と注文画面でYubiKeyが379米ドル、1年の証明書と合わせて**508米ドル**の表示。別の同社クラウド製品ページには249米ドルの表示もあり、日本への配送・税・更新時のトークン再利用を含めた確定額は得られなかった。物理方式では国内窓口のあるセクティゴジャパンを優先候補とした。[IVの公式価格](https://www.ssl.com/products/software-integrity/code-signing/iv/)・[IV注文画面の公示額](https://secure.ssl.com/certificates/iv-codesigning/buy)・[別表示のある比較ページ](https://www.ssl.com/products/software-integrity/signing-service/)

## Windows　公開後の低価格候補と選外の理由

- **Certum Open Source Code Signing in the Cloud（SimplySign）**は**1年49ユーロ**。別の公式米ドルストアでは**58米ドル**。本人確認用のパスポートなどに加えて、本人名義の公共料金請求書と、申込者とプロジェクトの関係を確認できる**公開済みのOSSのURL**が必要。個人の氏名に `Open Source Developer` が付き、商用配布に使うと失効対象。Certumが案内する自動認証の対応表には日本旅券の一部の版が掲載されている。現在の旅券・日本語の住所書類の受理方法、税、更新価格は要確認。Certumの更新手順では、前回の有効化から13か月以内の更新で過去の確認書類を使える場合がある。[商品・ユーロ価格](https://shop.certum.eu/open-source-code-signing-on-simplysign.html)・[米ドル価格](https://certum.store/code-signing.html)・[契約期間](https://www.certum.eu/en/code-signing-certificates/)・[本人確認と公開条件](https://support.certum.eu/en/code-signing-required-documents/)・[対応書類一覧](https://files.certum.eu/documents/manual_en/ARIADNEXT_IDnow_Document_Coverage_Release_23.04_PUBLIC.pdf#page=11)・[更新](https://support.certum.eu/en/how-to-renew-code-signing/)
- **Certum Standard in the Cloud**は個人の氏名で申し込め、公開済みOSSのURLはStandardの必要書類に挙げられていない。公式表示は**209ユーロから**、米ドル店では**249米ドルから**。本人確認と本人名義の公共料金請求書が必要。日本在住の個人の発行可否、日本語書類の取扱い、希望する契約期間の選択・更新価格を確定できなかったため、今回は保留候補とする。[商品](https://shop.certum.eu/standard-code-signing-in-the-cloud.html)・[米ドル価格](https://certum.store/code-signing.html)・[必要書類](https://support.certum.eu/en/code-signing-required-documents/)
- **Microsoft Artifact Signing Public Trust**の個人は米国・カナダが対象。**GMOグローバルサイン**は日本での個人向け新規・更新受付を終了した。**SignPath Foundation**の無償プランは既にリリースされたOSS向けで、無償証明書の発行者名義は同財団。いずれも今回の日本在住・個人名義での初回署名の候補から外した。[Microsoftの地域条件](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart#prerequisites)・[GMOの受付条件](https://jp.globalsign.com/support/codesign/certificates/)・[SignPathの条件](https://signpath.org/terms.html)

表示される署名者名、初回と更新の支払総額、および住所確認書類の種類・翻訳の要否が申請時の確認事項となる。証明書の取得と署名方式を承認した後は、前回の署名・公証手順を使用する。[macOSとWindowsの手順](release-distribution-signing.md)
