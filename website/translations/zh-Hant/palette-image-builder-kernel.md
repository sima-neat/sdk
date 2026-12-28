# 建置核心套件

使用 `pib package` 建置自訂 Modalix 核心 Debian 套件。編譯作業在 PIB (Palette Image Builder) 容器內執行，容器已內含編譯器和建置工具。

請先依[自訂映像工作流程](palette-image-builder.md)完成專案建立、映像設定、簽署設定和板端登入設定。**建置映像之前**回到此處，在主機的專案目錄中執行以下命令。

此流程支援 `minimal` 和 `palette`，並可選擇使用自己的 U-Boot 與 ATF (Arm Trusted Firmware)：請參閱[選用：U-Boot 與 ATF](#optional-u-boot-and-atf)。使用您自己金鑰的 `securepalette` 映像需要這兩者，另加一個重新設定金鑰的 tRoot：請參閱[自有開機韌體](palette-image-builder-reference.md#your-own-boot-firmware)。

## 1. 選擇並提交核心來源

選擇其中一種來源方式。下方本機範例從 Platform 3.0.0/3.0.1 測試使用的提交開始；其他平台版本需選擇相容來源與設定。

### 本機修改

macOS 請在區分大小寫的檔案系統編輯核心：來源包含僅大小寫不同的路徑。也可使用 Neat Minimal 的 bare 儲存庫工具。本機儲存庫須有完整自身物件；不支援過濾/共用複本及 Git worktree。Git 設定不能含認證資訊。

```bash
git clone https://github.com/SiMa-ai/simaai-linux.git ../simaai-linux
KERNEL_BASE=d0e1422923f0ce920928c405ca6d5ec40d8fa23b
git -C ../simaai-linux switch -c my-kernel "$KERNEL_BASE"
```

編輯所需設定或來源，並只提交這些檔案。設定修改從 `simaai_modalix_defconfig` 開始；範例暫存該檔案，其他修改也需明確加入。

```bash
git -C ../simaai-linux add arch/arm64/configs/simaai_modalix_defconfig
git -C ../simaai-linux commit -m 'Customize the Modalix kernel configuration'
export PIB_KERNEL_SRC="$(cd ../simaai-linux && pwd)"
```

PIB 建置已提交物件，本機 Git 目錄以唯讀掛載。請保留套件名 `linux-image-6.18.3-modalix` 及相容 UAPI (userspace application programming interface)、FIT (Flattened Image Tree) 封裝。允許 `CONFIG_WIREGUARD=m` 等設定變更，但改動核心版本或名稱會使 PIB 在建置後停止。

### 公開儲存庫或分支複本

使用公開分支複本取代本機來源時，指定 URL 及分支或完整提交。請使用不含認證的 HTTPS URL：

```bash
unset PIB_KERNEL_SRC
export PIB_KERNEL_URL='https://github.com/<you>/simaai-linux.git'
export PIB_KERNEL_REF='<branch-or-full-commit>'
```

若無覆寫，PIB 使用設定的公開儲存庫與 `master`。每次執行重新解析分支，內容可能改變。為可重複建置，請固定完整提交，並保存 PIB 輸出的提交 ID。

## 2. 建置並檢查套件

每個專案建立一次核心 FIT 簽署金鑰，再使用選定的來源進行建置：

```bash
pib keys fit
pib package -p linux
```

`custom-debs/` 的預期檔案:

| 套件 | 用途 |
|---|---|
| `linux-image-6.18.3-modalix` | 核心、樹內模組及 `boot/fitImage` 等開機檔案 |
| `linux-headers-6.18.3-modalix` | 編譯此核心模組所需標頭 |
| `linux-libc-dev` | 使用者空間核心標頭 |

對於 `palette` 專案，PIB 也會使用新的核心標頭重建 smifb 和 lttng 模組套件。

繼續前請檢查最後訊息。FIT 缺失或 SiMa UAPI 不同是需調查的相容性問題，不代表已可開機。有效 FIT 簽章也不會自行建立開機載入程式信任或強制安全開機。

## 選用：U-Boot 與 ATF

每種 flavor 都啟動相同的核心、U-Boot 與 ATF，只有 tRoot 不同。若要交付以您自己的金鑰建置的 U-Boot 與 ATF，請建立一次 ROT 金鑰，然後在與核心分開的另一次執行中建置 ATF：

```bash
pib keys rot
pib package -p atf
```

`-p atf` 會先以核心的 FIT 金鑰建置 U-Boot，再建置 ATF；ATF 的 `fip.bin` 內含該 U-Boot，並以 `keys/rot-key.pem` 簽署。它會將 `u-boot-modalix` 與 `atf-modalix` 放入 `custom-debs/`。請將兩者一起保留：`pib build` 會拒絕沒有與其一起建置之 ATF 的自訂 U-Boot。只有 `securepalette` 會讓開發板強制使用這些金鑰。請參閱[建置 U-Boot 與 ATF](palette-image-builder-reference.md#building-u-boot-and-atf)。

## 3. 將核心納入映像

套件已位於 `custom-debs/`。請回到自訂映像工作流程的[建置與驗證](palette-image-builder.md#5-build-and-verify)，簽署套件並組合映像，再依部署步驟操作。僅建置套件不會更新 DevKit。

如需採用 `CONFIG_WIREGUARD=m` 的完整範例及開機後檢查，請參閱 [Neat Minimal](palette-image-builder-neat-minimal.md#custom-kernel-with-wireguard)。

## 重建與復原

來源提交、配方或 FIT 金鑰變更時會重建。修正錯誤後若需強制從頭重建，保留相同來源設定執行：

```bash
pib package -p linux -t clean+
```

狀態、記錄與 ccache 位於 Docker 套件磁碟區，通常為 `pib-package-<uid>`。設定專用 `PIB_PACKAGE_VOLUME` 可區隔專案。單獨建置 smifb/lttng 要求專案核心與磁碟區一致，不符會被拒絕；請先重建專案核心。初次下載及無快取建置的時間與空間取決於主機、設定及映像類型。
