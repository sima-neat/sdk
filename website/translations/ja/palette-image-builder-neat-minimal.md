# Neat Minimal

Neat Minimal は、Modalix システムをカスタマイズするための小さな参照イメージであり、Neat Library をすぐに使える開発イメージでもあります。Neat C++ ランタイム、システム Python の PyNeat、sima-cli、Sentinel 監視を用意済みです。

## 含まれるもの

WireGuard カーネルモジュール（`wireguard.ko`）とユーザー空間の `wireguard-tools` パッケージも含みます。

最小 eLxr イメージの対象は Platform 3.0.1 です。Neat/PyNeat 0.6.2、sima-cli 2.1.23、固定 Sentinel、システム pip を含みます。[ソースレシピ](../palette-image-builder/examples/neat-minimal/README.md)にバージョンと成果物の固定情報があります。CI (continuous integration) は署名済み SWU (software update package)、対応する公開 `ca.crt`、パッケージマニフェスト、SBOM (software bill of materials)、レシピ、チェックサム、取得メタデータを `sdk/neat-minimal` として公開します。秘密署名鍵は破棄します。

## DevKit 上でダウンロードする

取得と更新は **DevKit 上**のローカルコンソールまたは認可された更新エージェントから実行します。ホストや SSH (Secure Shell) は不要です。互換 Modalix eLxr と sima-cli が必要です。空または非互換のボードはプラットフォームの初期プロビジョニング手順を使用します。

以下のコマンドは、`main` から公開された、検証に成功した最新の Neat Minimal イメージをダウンロードします。

```bash
sima-cli neat download sdk/neat-minimal --install-dir neat-minimal
```

## DevKit 上で検証してインストールする

同じ公開ビルドの SWU と `ca.crt` を使用します。ダウンロード先でチェックサムを確認し、`downloaded-image.swu` を正確なファイル名に置き換えます。最初の更新コマンドでプレビューし、次のコマンドでローカルに適用して成功後に再起動します。

```bash
cd neat-minimal
sha256sum -c SHA256SUMS
SWU=downloaded-image.swu
sudo sima-cli update "$SWU" --signing-cert ca.crt --dryrun
sudo sima-cli update "$SWU" --signing-cert ca.crt --reboot
```

再起動後、DevKit 上でスロット状態とランタイムを確認します。

```bash
sudo sima-cli update --inspect
uname -r
sima-cli --version
python3 -c 'import pyneat; print(pyneat)'
systemctl is-active simaai-sentinel
```

## DevKit でコンテナーを実行する

Docker Engine、CLI、containerd、runc はインストール済みです。Docker と containerd は ext4 の `/data` パーティションがマウントされてから起動します。Docker は `overlay2` を使用し、イメージ、コンテナー、ボリュームを `/data/docker` に保存します。containerd は `/data/containerd` を使用します。コンテナーストレージはデータパーティションの容量を使用し、OverlayFS ルートファイルシステムとは分離されています。

```bash
sudo docker info
sudo docker run --rm hello-world
```

テストにはレジストリへの接続が必要です。ARM64 コンテナーイメージを使用してください。Docker は `sudo` で実行します。イメージは `sima` に Docker グループのアクセス権を付与せず、デーモンを TCP で公開しません。CI はバイナリー、設定、サービス、カーネル機能を検証します。ボードの起動とコンテナーの実行には、別途ハードウェアでの検証が必要です。

## 本番環境と SSH

公開例は **開発用イメージ**で、共通の `sima / edgeai` コンソール/SSH ログインを持ち、`root / root` の共通コンソール/SSH ログインも利用できます。root の SSH は認証済み公開鍵にも対応し、Kerrigan によるボードの登録と管理が可能です。既存の書き込み可能オーバーレイがこれらを上書きする場合があります。この認証情報と SSH 設定は本番用のセキュリティ設定ではありません。

本番機器では、デバイス起点で認証済みの更新を取得し、ローカルで署名を検証する設計を推奨します。リモートシェルが不要なら、本番イメージの SSH サービスとソケット起動を無効にし、例の SSH ポリシーと共通パスワードを削除してください。認可された初期設定・復旧経路は確保します。リモート管理が必要なら、アクセスを明示的に設計して強化してください。

本番の更新 CA (certificate authority) は配備前に独立して設定し、通常の更新で保持します。CI 例では毎回 CA が変わります。SWU と一緒に CA を取得する方式は開発用の便宜であり、独立した本番の信頼の起点ではありません。チェックサムは信頼する CA による署名検証の代替になりません。デバイス内更新は受信管理アクセスの必要性を減らしますが、それだけで安全性を保証しません。

コンテナの検証は実機起動、推論、更新の検証を保証しません。独自ビルドは [Neat Minimal レシピ](../palette-image-builder/examples/neat-minimal/README.md)を参照してください。

## ホストでディスクイメージをダウンロードする

eMMC の初回書き込みには、ホストで `-t img` を指定し、圧縮ディスクイメージをダウンロードします。これにより `metadata-img.json` が選択され、既定のパッケージは引き続き SWU をダウンロードします。以下は Ubuntu または macOS でディスクイメージのリソース一式を検証するコマンドです。

```bash
sima-cli neat download sdk/neat-minimal -t img \
  --install-dir neat-minimal-img
cd neat-minimal-img
shasum -a 256 -c SHA256SUMS-img
```

`.img.gz` は圧縮したままにします。対応する SiMa TFTP アーカイブを別途ダウンロードし、[ボードの初回書き込み](palette-image-builder-flashing.md)に従ってください。パッケージのダウンロードだけではボードに書き込みません。

## WireGuard を含むカスタムカーネル

Neat Minimal は固定 Neat 入力に加え、`CONFIG_WIREGUARD=m` の固定 Modalix カーネルと `wireguard-tools` を標準で含みます。[Neat Minimal ビルドレシピ](../palette-image-builder/examples/neat-minimal/README.md)でソース準備、カーネルパッケージ、署名済みイメージを作成します。コミットは `kernel-source.json` に記録します。DevKit で `modinfo wireguard`、`sudo modprobe wireguard`、`wg --version` を確認します。ピア鍵、ルート、サービスは別途設定し、トンネルは自動起動しません。


カーネルパッケージには `wireguard.ko` モジュールが含まれます。
