# iOS Klick'r (Smart-AutoClicker for iOS on Linux)

免越獄、無需 Mac，透過 Linux 電腦 USB + WebDriverAgent (WDA) 遙控 iPhone，並完整相容 Android 版 Klick'r (`version 21` `.zip`) 腳本的自動化點擊系統。

## 1. 啟動桌面控制介面

```bash
cd /home/cliff/Desktop/MHN/Click
.venv/bin/python -m ios_klickr.app
```

## 2. iPhone 實機連線與 WDA 啟動（純 Linux）

### 初次安裝 WebDriverAgent 到 iPhone
1. 開啟 iPhone「設定 → 隱私權與安全性 → 開發者模式」並重新開機。
2. 取得開源預編譯的 `WebDriverAgent.ipa`（例如 `appium/WebDriverAgent` Release），使用 Linux/跨平台工具（如 `AltServer-Linux` / `SideStore` / `Sideloadly`）以你的 Apple ID 簽名安裝到 iPhone。
3. 在 iPhone「設定 → 一般 → VPN 與裝置管理」信任該開發者憑證。

### 日常透過 USB 啟動 WDA
插上 USB 並信任此電腦後，於介面點擊 **「檢查 USB / WDA」**，或於終端機執行：

- **iOS 17 / 18+**：
  ```bash
  # 終端機 1：建立開發者通道
  sudo .venv/bin/pymobiledevice3 remote tunneld

  # 終端機 2：啟動 WDA（請替換為你簽名後的 Bundle ID）
  .venv/bin/pymobiledevice3 developer dvt xcuitest com.facebook.WebDriverAgentRunner.xctrunner
  ```
- **iOS 16 以下**：
  ```bash
  .venv/bin/pymobiledevice3 developer dvt xcuitest com.facebook.WebDriverAgentRunner.xctrunner
  ```

接著在主介面點擊 **「連線裝置」** 即可取得即時畫面。

## 3. 匯入 Android Klick'r 腳本與微調
1. 連線後點擊 **「匯入 Klick'r (.zip)」**，選擇 `SmartAutoClicker-new.zip`。
2. 系統會自動依 iPhone 解析度換算所有偵測區、點擊/滑動座標與縮放範本圖。
3. 若少數按鈕因 iOS/Android 長寬比差異偏移，在右側選擇該事件與條件後，點擊 **「📷 重拍此條件圖」** 並在左側畫面拖曳框選即可單鍵替換；完成後可點 **「匯出 (.zip)」** 保存。

## 4. Windows 使用與打包 `.exe` 說明

### 方式 A：直接從 GitHub Actions 下載打包好的 `iOS-Klickr.exe`
1. 將本專案推上 GitHub 後，到 **Actions → Build Windows Executable (`iOS-Klickr.exe`) → Run workflow**。
2. 下載 `iOS-Klickr-windows.zip` 解壓縮（內含 `iOS-Klickr.exe` 與 `start_windows.bat`）。
3. 在 Windows 電腦先安裝官方 **iTunes**（提供 Apple USB 驅動），並用 **Sideloadly** 將 `WebDriverAgentRunner-Runner.ipa` 簽名安裝到 iPhone。
4. 右鍵以 **「系統管理員身分」** 執行 `start_windows.bat`（供 `tunneld` 建立開發者通道），接著視窗內點 **「連線裝置」** 即可。

### 方式 B：Windows 直接以 Python 執行（可安裝成桌面／開始功能表 App）
1. 安裝好 Python 3.10+（勾選 `Add python.exe to PATH`）與 iTunes。
2. 雙擊 `install_windows_app.bat` 即可沿用本機 `.venv` 自動產生 App 圖示並建立 **桌面** 與 **開始功能表** 的 `iOS Klick'r` 捷徑（啟動無黑視窗，且關閉主視窗時自動收掉背景 `tunneld`）。
3. 若想移除捷徑可雙擊 `uninstall_windows_app.bat`；若需要檢視終端機輸出除錯，可改執行 `start_windows.bat`。

## 5. 執行自動化測試
```bash
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v
```

