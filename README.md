# DSH-AddRestartButton

> 在 DeepSeek Harness 桌面端的「应用」菜单里，于「退出」正上方加一项
> **「重启 DeepSeek Harness」**。点它按正常退出流程关掉再自己回来，
> 不是暴力 kill，也不是在 DSH 里面重启 DSH。

```
应用
  关于 DeepSeek Harness
  …
  开发者工具
  重启 DeepSeek Harness   ← 新增，就在下面这一项正上方
  退出
```

重启走的是应用自己的干净退出路径：停 Host → `backend.close()` → 关窗 → `app.relaunch()`。
所以重启完配置、插件、Host 全都是重新加载的，等于你手动关一次再开一次。

---

## 为什么这不是一个普通插件

DSH 的插件系统覆盖的是 **Web UI** 与 **Host 服务**。那个「应用」弹出菜单是 Electron
主进程用原生 `Menu` 建的，入口在 `app.asar` 里的 `/lib/main.js` 的 `applicationItems()`
——**原生 Electron 菜单项没有插件扩展点**，所以这件事只能改 desktop shell 的 `main.js`。

在 Windows 上，标题栏那个「应用」按钮走的是 `DESKTOP_IPC.windowsMenu` → `applicationItems()`，
正是本补丁改的地方；原生菜单栏里那一份由 `windowsDevToolsShortcuts` 接管，不受影响。

因此这个包不是 `cordis.patch.yml` 那种插件，而是一个**带校验的安装器**：
在你的机器上现场生成打过补丁的 `app.asar`，验完再换上去。

## 装

**双击 `install.cmd`**（在文件资源管理器里双击，不要从 DSH 的终端里跑），UAC 点「是」。
应用会自己关掉，几秒后自动重开。重开后「应用」菜单里就能看到新项。

安装器做的事，按顺序：

1. **拒绝在 DSH 里运行** —— 见下面「三个坑」第 2 条。
2. 自动找到安装目录（注册表卸载项 → 常见安装路径），找不到才要你传 `-InstallDir`。
3. 用 `tools/patch_asar.py` 从**你机器上当前的** `app.asar` 现生成补丁包。
4. 用 `tools/verify_patch.py` 校验这个补丁包（归档完整性 + 补丁形状），不过就停。
5. 提权后交给 stage 2：停应用 → 备份 → 换文件 → 校验标记 → 无论成败都把应用拉起来。

第 3 步意味着**不需要随包分发 209 MB 的 `app.patched.asar`**；补丁是从本机安装文件
派生出来的，天然跟着你的版本走。

### 回滚 / 升级后重打

```powershell
# 还原最近的 app.asar.bak-*（原版归档）
powershell -ExecutionPolicy Bypass -File scripts\install_restart_menu.ps1 -Rollback

# 应用升级覆盖了 app.asar 之后，重新打
powershell -ExecutionPolicy Bypass -File scripts\install_restart_menu.ps1 -Rebuild
```

回滚同样会校验：还原后必须**没有** `restartAppMenu` 标记才算成功。

## 那 4 处改动

`docs/diff.txt` 是完整 unified diff（101 行）。改动只有四处：

| # | 改什么 | 在哪 |
|---|---|---|
| 1 | 8 种语言的文案，每份 locale 字典在 `restartAppHostMenu` 后插入 `restartAppMenu` | 8 处 locale 对象 |
| 2 | 菜单项本身，插在 `...hideCommands` 之后、`role: "quit"` 之前 | `applicationItems()` |
| 3 | 状态位 `let relaunchOnQuit = false;` | `main()` 作用域 |
| 4 | `finishQuit()` 开头检查该位，为真先 `app.relaunch()` 再照常关闭 | `finishQuit()` |

补丁器对每个锚点都要求**恰好出现一次**，出现 0 次或多次都会拒绝打补丁而不是瞎试。
这就是它能在应用升级后安全重打的原因：锚点对不上时发布会失败，不会写出半个补丁。

## 三个踩过的坑（都在代码里修掉了）

### 1. `install.cmd` 里的中文把 cmd 解析器打崩了

上一版 `install.cmd` 存成了 **UTF-8（带 BOM）+ LF + 中文提示**。`cmd.exe` 按 OEM 代码页
（中文 Windows 是 936/GBK）逐行解码，一个 UTF-8 汉字是 3 字节，936 按 2 字节读就错位，
于是下一行首字符被吞掉，每一行命令都掉第一个字母：

```
'cho' 不是内部或外部命令
'§echo' 不是内部或外部命令
```

**结果是最致命的那种：双击后一行都没跑对，补丁从来没装上，而界面还"看起来在跑"。**

修法：`install.cmd` 保持**纯 ASCII + CRLF + 无 BOM**，中文提示全部搬到 `.ps1`
（PowerShell 对 UTF-8 BOM 处理是正确的）。这两条编码规则现在由
`tools/normalize_scripts.py` 强制、由 `test/run-tests.py` 断言 —— 编辑器再顺手存成 LF 也会被测出来。

### 2. 「关了但没重启」—— 安装器自己是 DSH 的子进程

从 DSH 里调用安装器时，`Stop-Process` 掉 DSH 会把安装器一起杀掉，
stage 2（备份/换文件/重启）永远到不了。日志最后一行就停在 `stopping N process(es)`。

修法：**不试图脱离进程树**（沙箱每次调用后清理整棵进程树，那条路走不通），而是
**在提权前**就检测自己是否在 DSH 进程树里，是就**直接 exit 2** 让你去资源管理器里双击。
两个信号：继承的 `DSH_SESSION_ID` / `DSH_SHELL` 环境变量，以及 WMI 父进程链
（WMI 被拒时降级用前者）。从资源管理器双击时进程链是
`explorer.exe → cmd.exe → powershell.exe`，停 DSH 碰不到它。

### 3. 按进程名杀进程会误伤正式安装

演练时用 `Get-Process -Name 'DeepSeek Harness'` 匹配，把正在运行的正式 DSH 杀了。

修法：改成按 **exe 完整路径**精确匹配（`$_.Path -eq <InstallDir>\DeepSeek Harness.exe`），
另加 `Win32_Process.ExecutablePath` 兜底。演练日志是 `stopping 0 process(es)`，正式进程完好。

### 附带：路径含空格导致参数被拆开

`-InstallDir 'D:\Program Files\deepseek'` 直接拼字符串传给 `Start-Process -ArgumentList`
会在空格处断成两个参数。已加 `Quote-Arg` / `Join-Args` 做正规的 Windows 命令行引号
（含反斜杠+引号的转义规则）。

## 文件

| 文件 | 作用 |
|---|---|
| `install.cmd` | 双击入口（纯 ASCII，中文提示全在 ps1 里） |
| `scripts/install_restart_menu.ps1` | 前置检查（是否在 DSH 内）→ 自提权 → 探测安装目录 → 生成并校验证补丁包 → 调 stage 2 |
| `scripts/apply_patch.ps1` | 停应用 → 备份 → 替换 → 校验 → 重启（失败自动还原，且无论如何都把应用拉起来） |
| `tools/patch_asar.py` | 打补丁：改 `main.js` → 重算 offset/哈希 → 回读 → `node --check` |
| `tools/asar.py` | 极简 asar 读写（`build()` 已用逐字节 round-trip 证明） |
| `tools/verify_patch.py` | 校验归档完整性 + 补丁形状；`--expect pristine` 校验回滚 |
| `tools/normalize_scripts.py` | 把 `.cmd` / `.ps1` 修成 Windows 需要的编码与换行 |
| `test/run-tests.py` | 离线回归，全部在几 KB 的合成归档上跑 |
| `docs/diff.txt` | 完整 unified diff |
| `.github/workflows/verify.yml` | CI：Python 3.9 / 3.12 跑回归 + 编码自检 |

只依赖 Python 3（标准库）与系统自带的 PowerShell 5.1，没有第三方包。

## 验证

`python test/run-tests.py` 是纯离线的，不读真实安装、不联网：

| 分组 | 覆盖 |
|---|---|
| 1. asar 往返 | 重打包后读回逐字节一致；header base 与 pickle size 相符 |
| 2. 补丁形状 | 8 语言全插入、菜单项 1 次、状态位 1 次、`finishQuit` 钩子 1 次；菜单项位置在 `...hideCommands` 与 `role:quit` 之间；`app.relaunch()` 在 `finishQuit` 内 |
| 3. 拒绝未知源 | 锚点对不上时抛 `SystemExit`，不写半成品 |
| 4. 校验器判决 | 补丁包通过、原版被拒、`--expect pristine` 翻转后原版通过、**改动 1 个字节即失败** |
| 5. CLI 端到端 | `tools/patch_asar.py` 跑通，产物可校验，源文件不被改动 |
| 6. 脚本编码 | `.cmd` 纯 ASCII / 无 BOM / 仅 CRLF；两个 `.ps1` 有 BOM / 仅 CRLF |
| 7. 文档与代码一致 | `docs/diff.txt` 与补丁器的 locale 表数量一致 |

在真实 209 MB 归档上也验过（本机实测）：

| 检查 | 结果 |
|---|---|
| 用包内 `patch_asar.py` 重打原版 `app.asar` | 产物 SHA256 `47F9914…E624`，与已装补丁**逐字节相同** |
| 用包内 `verify_patch.py` 校验该产物 | 归档完整性 + 补丁形状全部通过 |
| `.ps1` 语法（PS 5.1 `Parser::ParseFile`） | 两个脚本都 PARSE OK |
| `main.js` 语法（`node --check`） | 通过 |
| 菜单位置（acorn 解析真实 AST） | 第 9 项是重启项，第 10 项是 `role: "quit"`，紧邻其上方 |

**没有在这里替你实测的**：真实提权 + 在 `Program Files` 下写 `app.asar`。
这一步需要你双击 `install.cmd` 并点 UAC 的「是」。

## 日志

- `install.log` —— 包目录下，主安装器日志
- `C:\ProgramData\dsh-restart-menu\apply.log` —— stage 2 日志（停进程/备份/替换/校验/重启每一步）

装失败时把这两个日志贴出来即可定位。

## 免责

改的是 `Program Files` 下的应用文件，属于**本机自用改造**，不是 DSH 官方支持的扩展点。
应用更新会覆盖 `app.asar`，更新后需要重跑一次（`-Rebuild`）。安装器自带备份与自动还原，
但请自担风险；MIT 许可，见 `LICENSE`。
