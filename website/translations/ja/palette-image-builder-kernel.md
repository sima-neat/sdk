# カーネルパッケージのビルド

`pib package` で Modalix のカスタムカーネル Debian パッケージを作成します。コンパイラーとビルドツールを内蔵した PIB (Palette Image Builder) コンテナ内でコンパイルします。

先に[カスタムイメージの作成フロー](palette-image-builder.md)に従い、プロジェクト作成、イメージ設定、署名設定、ボードログイン設定まで進めてください。**イメージをビルドする前に**ここへ戻り、ホスト上のプロジェクトディレクトリで以下のコマンドを実行します。

この手順は `minimal` と `palette` に対応し、オプションで独自の U-Boot と ATF (Arm Trusted Firmware) も使えます。[オプション：U-Boot と ATF](#optional-u-boot-and-atf)を参照してください。自社の鍵で作る `securepalette` イメージには、両方に加えて自社の鍵に載せ替えた tRoot が必要です。[独自のブートファームウェア](palette-image-builder-reference.md#your-own-boot-firmware)を参照してください。

## 1. カーネルソースを選択してコミットする

以下のいずれかの方法を選びます。ローカル例は Platform 3.0.0/3.0.1 のテストで使用したコミットから開始します。別のリリースでは互換性のあるソースと設定を選択してください。

### ローカルで変更する

macOS では大文字小文字を区別するファイルシステムで編集してください。ソースには大文字小文字だけが異なるパスがあります。代わりに Neat Minimal の bare リポジトリ用ヘルパーも使用できます。ローカルリポジトリはオブジェクトを完全に保持し、フィルター付き・共有クローンや Git worktree は使用できません。Git 設定に認証情報を含めないでください。

```bash
git clone https://github.com/SiMa-ai/simaai-linux.git ../simaai-linux
KERNEL_BASE=d0e1422923f0ce920928c405ca6d5ec40d8fa23b
git -C ../simaai-linux switch -c my-kernel "$KERNEL_BASE"
```

必要な設定またはソースを編集し、対象ファイルだけをコミットします。設定変更は `simaai_modalix_defconfig` から始めます。例はそのファイルをステージします。他の変更も明示的に追加してください。

```bash
git -C ../simaai-linux add arch/arm64/configs/simaai_modalix_defconfig
git -C ../simaai-linux commit -m 'Customize the Modalix kernel configuration'
export PIB_KERNEL_SRC="$(cd ../simaai-linux && pwd)"
```

PIB がビルドするのはコミット済みオブジェクトです。ローカル Git ディレクトリは読み取り専用でマウントされます。`linux-image-6.18.3-modalix` という名前と互換 UAPI (userspace application programming interface)・FIT (Flattened Image Tree) パッケージングを維持してください。`CONFIG_WIREGUARD=m` などの設定変更は可能ですが、カーネルのリリースや名前が変わるとビルド後に停止します。

### 公開リポジトリまたはフォーク

ローカルの代わりに公開フォークを使う場合は URL とブランチまたは完全なコミットを指定します。認証情報を含まない HTTPS URL を使用します。

```bash
unset PIB_KERNEL_SRC
export PIB_KERNEL_URL='https://github.com/<you>/simaai-linux.git'
export PIB_KERNEL_REF='<branch-or-full-commit>'
```

上書き指定がなければ、設定済みの公開リポジトリと `master` を使用します。ブランチは毎回解決されるため移動し得ます。再現可能なビルドには完全なコミットを使用し、PIB が表示したコミットを記録してください。

## 2. パッケージをビルドして確認する

プロジェクトごとに一度カーネル FIT 署名鍵を作成し、選択したソースをビルドします。

```bash
pib keys fit
pib package -p linux
```

`custom-debs/` に出力されるファイル:

| パッケージ | 用途 |
|---|---|
| `linux-image-6.18.3-modalix` | カーネル、ツリー内モジュール、`boot/fitImage` などの起動ファイル |
| `linux-headers-6.18.3-modalix` | このカーネル向けにモジュールをコンパイルするヘッダー |
| `linux-libc-dev` | ユーザー空間向けカーネルヘッダー |

`palette` プロジェクトでは、新しいカーネルヘッダーを使い、smifb と lttng のモジュールパッケージも再ビルドします。

最後のメッセージを確認してください。FIT の欠落や SiMa UAPI の違いは調査すべき互換性の問題です。有効な FIT 署名だけで、ボードの信頼設定やセキュアブート強制が確立されるわけではありません。

## オプション：U-Boot と ATF

どのフレーバーも同じカーネル、U-Boot、ATF で起動し、異なるのは tRoot だけです。自社の鍵でビルドした U-Boot と ATF を出荷するには、ROT 鍵を一度作成し、カーネルとは別の実行で ATF をビルドします。

```bash
pib keys rot
pib package -p atf
```

`-p atf` は先にカーネルの FIT 鍵で U-Boot をビルドし、次に ATF をビルドします。ATF の `fip.bin` にはその U-Boot が格納され、`keys/rot-key.pem` で署名されます。`custom-debs/` に `u-boot-modalix` と `atf-modalix` が追加されます。2 つはそろえて使用してください。`pib build` は、一緒にビルドした ATF のないカスタム U-Boot を拒否します。ボードにこれらの鍵を強制させるのは `securepalette` だけです。[U-Boot と ATF のビルド](palette-image-builder-reference.md#building-u-boot-and-atf)を参照してください。

## 3. カーネルをイメージに組み込む

パッケージは `custom-debs/` にあります。カスタムイメージの作成フローの[ビルドと検証](palette-image-builder.md#5-build-and-verify)に戻り、パッケージの署名とイメージ作成を行ってから、デプロイ手順に進みます。パッケージの作成だけでは DevKit は更新されません。

`CONFIG_WIREGUARD=m` を使用する完全な例と起動後の確認は [Neat Minimal](palette-image-builder-neat-minimal.md#custom-kernel-with-wireguard) を参照してください。

## 再ビルドと復旧

ソースコミット、レシピ、FIT 鍵が変わると再ビルドします。失敗原因を解決してからクリーンビルドを強制する場合は、同じソース設定で実行します。

```bash
pib package -p linux -t clean+
```

状態、ログ、ccache は通常 Docker ボリューム `pib-package-<uid>` に保存されます。分離する場合は `PIB_PACKAGE_VOLUME` に専用名を指定します。単独の smifb/lttng ビルドではプロジェクトとボリュームのカーネル一致が必要です。不一致なら拒否されるため、先にプロジェクトのカーネルを再ビルドしてください。初回取得とキャッシュなしのビルドに必要な時間・容量はホスト、設定、フレーバーで変わります。
