# Neat Minimal

Neat Minimal 既是自訂 Modalix 系統的精簡參考映像，也是可直接使用 Neat Library 的開發映像。它預先提供 Neat C++ 執行環境、系統 Python 的 PyNeat、sima-cli 與 Sentinel 監控。

## 包含內容

映像也包含 WireGuard 核心模組（`wireguard.ko`）與使用者空間的 `wireguard-tools` 套件。

最小 eLxr 映像適用於 Platform 3.0.1，包含 Neat/PyNeat 0.6.2、sima-cli 2.1.23、固定 Sentinel 與系統 pip。[原始碼配方](../palette-image-builder/examples/neat-minimal/README.md)記錄版本與固定產物。CI (continuous integration) 以 `sdk/neat-minimal` 發佈已簽署 SWU (software update package)、對應公開 `ca.crt`、套件資訊清單、SBOM (software bill of materials)、配方、檢查碼與下載中繼資料，並刪除私密簽署金鑰。

## 在 DevKit 上下載

下載與更新命令應透過本機主控台或授權更新代理程式在 **DevKit 上**執行，不需要主機電腦或 SSH (Secure Shell)。裝置需已執行相容 Modalix eLxr 並具備 sima-cli。空白或不相容開發板需使用平台初始佈建程序。

以下指令會下載從 `main` 發布且已成功通過驗證的最新 Neat Minimal 映像。

```bash
sima-cli neat download sdk/neat-minimal --install-dir neat-minimal
```

## 在 DevKit 上驗證並安裝

使用同次發佈的 SWU 與 `ca.crt`。在下載目錄驗證檢查碼，並將 `downloaded-image.swu` 換成確切檔名。第一個更新命令預覽作業；第二個在本機套用，成功後重新啟動。

```bash
cd neat-minimal
sha256sum -c SHA256SUMS
SWU=downloaded-image.swu
sudo sima-cli update "$SWU" --signing-cert ca.crt --dryrun
sudo sima-cli update "$SWU" --signing-cert ca.crt --reboot
```

重新啟動後，在 DevKit 上檢查槽位狀態及執行環境：

```bash
sudo sima-cli update --inspect
uname -r
sima-cli --version
python3 -c 'import pyneat; print(pyneat)'
systemctl is-active simaai-sentinel
```

## 在 DevKit 上執行容器

Docker Engine、CLI、containerd 和 runc 已預先安裝。Docker 和 containerd 會在 ext4 `/data` 分割區掛載後啟動。Docker 使用 `overlay2`，並將映像、容器和磁碟區儲存在 `/data/docker`；containerd 使用 `/data/containerd`。容器儲存會使用資料分割區空間，並與 OverlayFS 根檔案系統分開。

```bash
sudo docker info
sudo docker run --rm hello-world
```

測試需要連線至映像登錄庫。請使用 ARM64 容器映像，並以 `sudo` 執行 Docker。此映像不會授予 `sima` 使用者 Docker 群組權限，也不會透過 TCP 公開常駐程式。CI 會檢查已封裝的執行檔、設定、服務及核心功能。板卡開機及容器執行仍需另行進行硬體驗證。

## 正式部署與 SSH

發佈的範例是 **開發映像**，使用共用的 `sima / edgeai` 主控台/SSH 登入，另提供共用的 `root / root` 主控台/SSH 登入。root SSH 也接受已授權的金鑰，讓 Kerrigan 能註冊及管理開發板。既有可寫覆蓋層可能覆寫這些設定。這些開發認證與 SSH 設定不是正式環境的安全性設定。

正式設備建議由裝置主動取得經驗證的更新並在本機驗證簽章。若不需要遠端 Shell，請在正式映像停用 SSH 服務與 Socket 啟動，移除範例 SSH 政策及共用密碼，並保留授權的初始設定與復原途徑。若需要遠端管理，請明確設計並強化存取方式。

正式更新 CA (certificate authority) 應在部署前獨立佈建，並於一般更新期間保留。CI 範例每次都使用新 CA；將替代 CA 與 SWU 一起下載是開發便利措施，不是獨立建立的正式信任根。檢查碼不能取代使用可信 CA 的簽章驗證。裝置內更新可減少傳入管理存取需求，但本身不代表映像已通過安全性驗證。

容器檢查不代表已完成實機開機、推論或更新驗證。自訂建置請參閱 [Neat Minimal 配方](../palette-image-builder/examples/neat-minimal/README.md)。

## 在主機下載磁碟映像檔

首次燒錄 eMMC 時，請在主機使用 `-t img` 下載壓縮磁碟映像檔。此選項會選用 `metadata-img.json`；預設套件仍會下載 SWU。下方指令可在 Ubuntu 或 macOS 驗證磁碟映像檔的整組資源。

```bash
sima-cli neat download sdk/neat-minimal -t img \
  --install-dir neat-minimal-img
cd neat-minimal-img
shasum -a 256 -c SHA256SUMS-img
```

請保持 `.img.gz` 的壓縮狀態。另行下載相符的 SiMa TFTP 壓縮檔，並依[開發板初次燒錄](palette-image-builder-flashing.md)操作。下載套件本身不會燒錄開發板。

## 含 WireGuard 的自訂核心

Neat Minimal 預設包含固定的 Modalix 核心（`CONFIG_WIREGUARD=m`）與 `wireguard-tools`，以及固定 Neat 輸入。依 [Neat Minimal 建置配方](../palette-image-builder/examples/neat-minimal/README.md)準備來源、建置核心套件及已簽署映像。提交記錄在 `kernel-source.json`。在 DevKit 上執行 `modinfo wireguard`、`sudo modprobe wireguard` 與 `wg --version` 檢查。對等端金鑰、路由與服務需另行設定；映像不會自動啟動通道。


核心套件包含 `wireguard.ko` 模組。
