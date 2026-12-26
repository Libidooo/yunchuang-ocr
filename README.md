<img src="docs/cover.png" width="100%" alt="芸窗 · 本地古籍校勘台">

**把古籍 PDF 转成能逐页核对、能回查原书的校勘稿。** 左看书影，右改文字。夹注、印章和模型原文分开保留，整册可导出竖排或横排 Word、Markdown 和 JSONL。

[安装并启动](#install)　·　[校对与导出](#proof)　·　[书库与维护](#library)　·　[详细使用说明](使用说明.md)

<a id="install"></a>

<img src="docs/section1.png" width="100%" alt="01 安装并启动">

## 先选安装位置，再复制一行命令

建议留出 **至少 20 GB**，另给 PDF 和书影留空间。通古 OCR 模型约 **4.74 GB**，合并校验时还要暂存分片。程序、字库、专用环境、模型和书库都放在你选的文件夹里，**不会再套一层目录**。不要直接在桌面、下载目录或磁盘根目录执行。

首次需要联网，不用预装 Git 或 Python，也不用等本项目发布 Release。命令会执行网上的脚本，可先查看 [Windows 脚本](install.ps1)、[Mac / Linux 脚本](install.sh) 和 [安装流程](setup_local.py)。

### Windows 10 / 11 x64 · PowerShell

1. 在空间充足的盘上新建空文件夹，例如 `D:\古籍工具\芸窗`，双击进入。
2. 点击资源管理器上方的**地址栏**，输入 `powershell`，回车。确认提示符是 `PS D:\古籍工具\芸窗>`，不是 `C:\Windows\System32`。
3. 复制下面整行，粘贴到 PowerShell，回车。

```powershell
$env:YUNCHUANG_HOME=$PWD.Path; $script=curl.exe -fL --retry 3 -H 'Accept: application/vnd.github.raw+json' https://api.github.com/repos/Libidooo/yunchuang-ocr/contents/install.ps1; if ($LASTEXITCODE -eq 0) { Invoke-Expression ($script -join "`n") }
```

### macOS（Apple 芯片）／ Linux x86-64 · 终端

1. 新建空文件夹，例如「芸窗」。Mac 在访达中右键点这个文件夹，选择「服务 → 新建位于文件夹位置的终端窗口」。也可在终端输入 `cd `（末尾有空格），拖入文件夹，回车。Linux 可在文件夹内右键打开终端。
2. 输入 `pwd` 回车，确认显示的是刚选的文件夹，再粘贴下面整行，回车。

```bash
curl -fL --retry 3 --max-time 45 -H 'Accept: application/vnd.github.raw+json' https://api.github.com/repos/Libidooo/yunchuang-ocr/contents/install.sh | YUNCHUANG_HOME="$PWD" bash
```

如果第一步出现 `403`（GitHub 接口限流），可在同一个文件夹使用备用命令，直接从 GitHub 下载脚本：

<details>
<summary>备用安装命令</summary>

Windows PowerShell：

```powershell
$env:YUNCHUANG_HOME=$PWD.Path; $script=curl.exe -fL --retry 3 --max-time 45 https://github.com/Libidooo/yunchuang-ocr/raw/refs/heads/main/install.ps1; if ($LASTEXITCODE -eq 0) { Invoke-Expression ($script -join "`n") }
```

Mac / Linux：

```bash
curl -fL --retry 3 --max-time 45 https://github.com/Libidooo/yunchuang-ocr/raw/refs/heads/main/install.sh | YUNCHUANG_HOME="$PWD" bash
```

</details>

### 怎么看进度？断网了怎么办？

| 终端阶段 | 正在做什么 | 存放位置 |
| :--- | :--- | :--- |
| 1 / 5 | 从 GitHub 的 `main` 分支取源码和花园明朝字库 | 当前目录、`fonts/` |
| 2 / 5 | 准备 uv 和 Python 3.12 | `.tools/`、`.venv/` |
| 3 / 5 | 安装 PyTorch、Transformers 等，终端逐包显示进度 | `.venv/` |
| 4 / 5 | 从 ModelScope 下载模型，每两秒显示文件名、百分比、已下 / 总 MB 和平均速度 | `weights/ocr/` |
| 5 / 5 | 校验通过，启动并试读竖排校样 | [打开本地工作台](http://127.0.0.1:8716/) |

<img src="docs/progress.png" width="100%" alt="模型进度示例：已下载 107.18 MB，共 4733.09 MB，速度 1.00 MB/s">

**要暂停模型下载，按 `Ctrl+C`。要继续，回到原文件夹，重新执行上面同一行。** 不要删除 `.chunk` 分片或隐藏目录，也不要同时开两个窗口安装。短时断网会自动重试；如果 GitHub 暂时连不上，已有源码时可用下方「已有源码」的本地命令继续。

大模型按 32 MiB 分片。完整文件校验通过就跳过，未完成的分片从已有字节继续，损坏的分片单独重下，合并后再核对 SHA-256。已装好的依赖会复用；源码压缩包、运行工具或单个依赖包中途失败，可能要重下该包。

<details>
<summary>显卡选择与系统要求（NVIDIA / Intel / Apple / CPU）</summary>

需有 curl，Mac / Linux 还需 Bash 和 tar。显卡驱动请自行安装。Apple 芯片默认 MPS；Windows / Linux 检测到 `nvidia-smi` 时默认 CUDA 12.8，否则使用 CPU。Intel 处理器不等于支持 XPU。支持 XPU 的 Intel 显卡可在 PowerShell 安装前执行 `$env:OCR_DEVICE='xpu'`，Linux 在安装行的 `bash` 前插入 `OCR_DEVICE=xpu `。也可指定 `cpu` 或 `cuda`。CPU 较慢。暂不提供 Intel Mac 原生环境。Windows 和 Linux 尚待实机验证。

</details>

### 下次打开，不必再安装

- **Windows** 双击 `start-windows.bat`，**Mac** 双击 `启动芸窗.command`，**Linux** 在安装目录运行 `.venv/bin/python launch.py`。
- 首次安装完成后可离线校勘。终端保持打开，关闭网页不会退出；在终端按 `Ctrl+C` 停止服务。
- **更新**：工作台打开时和每半小时向 GitHub 检查 `main`，不上传书目或文献。也可点「检查更新」。先保存各窗口的修改、停止识别，再点「有可用更新」并确认。程序校验变更文件后自动重启，旧文件备份到 `.yc-backup-*`，不会替换书库和模型。离线时不影响校对。
- **没有更新按钮的旧版**：退出并备份 `library/`，将新版源码覆盖到原目录，保留 `library/`、`weights/`、`.tools/` 和 `.venv/`，再运行安装命令。Git 开发目录请自行用 Git 更新。

<a id="proof"></a>

<img src="docs/section2.png" width="100%" alt="02 校对与导出">

## 第一次校对

1. **导入**：先选几页含夹注或印章的样本。自动切分支持单幅、左右对开、四幅。展开「检查切分」查看版心；切分有误请指定版式重新导入。
2. **校订**：红色越深越需要关注。可标记 `【夹注：小字】` 和 `【印章：印文】`。缺字统一为 `〓`，避免误作「口」。生僻字若仅在 Word 中显示为空框，先看生僻字报告，不要直接改为缺字。
3. **保存**：「保存待校」保留草稿，「核定并下一页」确认本幅。重点未核对按幅统计，包含夹注、印章或超过 20 处重点提示的未核定书影。
4. **下载**：整本识别完成即可导出，无需全部核定。默认竖排 Word 保留断行，也可选横排、连续排文、Markdown、JSONL、模型原文或全套 ZIP。

### 重新识别本页：普通页不用框

先保存尚未提交的修改，再点翻页旁的「重新识别本页」。只重跑这一幅，不会继续已暂停的全书。

| 页面情况 | 怎么操作 |
| --- | --- |
| 普通页，想重新跑一次 | 保持无框，直接开始。若已有旧框，先点「清除框选」。 |
| 拓片上的图形被当成正文 | 用红框圈住拓片，框内不读。 |
| 拓片下方还有容易漏掉的释文 | 红框排除拓片，再用绿框圈住整段释文。绿框先读，余下正文随后读。 |

每种框只能画一个，重画会替换同色框。两框不要重叠。框选不改原图。成功后重新核对；失败保留旧稿。再次打开窗口可恢复上次旧稿，仅保留一版。详见工作台「使用指南 → 05 重新识别本页」。

<a id="library"></a>

<img src="docs/section3.png" width="100%" alt="03 书库与维护">

## 书库与数据导出

**删除书目**：鼠标或手指向左拖动书名，点红色「删除」并确认。右滑或点别处可收起。键盘可用 ← 展开、Esc 收起。请先停止该册识别。删除不可撤销，清除本地 PDF 副本、识别和校对记录，不会删除导入前的原件。

- `library/` 包含原 PDF 与 SQLite 校订记录，未加密。退出程序后整体备份，不要公开上传。`weights/` 是模型缓存，不必随书库备份。
- JSONL 每行对应一幅。`source_page` 是 PDF 实际页序（含封面），`position` 是分幅位置，`n` 是书影序号，与古籍版心、Word 页脚页码不同。`blocks[].raw` 保留方向代码，`spans` 区分正文、夹注和印章。向量化时可先筛选 `checked=true`，再按段落入库并保留来源。
- 工作台仅监听 `127.0.0.1`，请勿直接暴露到公网。仅处理有权使用的文献。

## 排障与开发

- **下载慢**：需能访问 GitHub、Astral、PyTorch、清华 PyPI 镜像和 ModelScope。可设置 `GUJI_INDEX=https://pypi.org/simple` 或 `MODEL_URL=https://huggingface.co/jzzh2004/TongGuOCR/resolve/main/`（保留末尾斜杠）。模型文件必须与清单一致。
- **端口占用**：设置 `GUJI_PORT` 为其他端口后启动。**显存不足**：退出后指定 `OCR_DEVICE=cpu` 重新安装对应后端。
- **已有源码**：在仓库根目录运行 `YUNCHUANG_HOME="$PWD" bash install.sh`；Windows 在 PowerShell 中运行 `$env:YUNCHUANG_HOME=$PWD.Path; .\install.ps1`。已有 Python 的手动启动方式见 [使用说明](使用说明.md)。
- 在虚拟环境运行 `python -m unittest` 做流程测试；`python smoke.py` 使用真实模型试读校样，不要与批量识别同时运行。`python package.py` 生成不含书库和权重的 ZIP。

## 来源与边界

[论文](https://arxiv.org/html/2608.07917v3) · [通古官方项目](https://github.com/jzzh2004/TongGuOCR) · [模型下载源](https://modelscope.ai/models/jzzh2004/TongGuOCR) · [花园明朝字体许可](fonts/LICENSE.txt)

本项目直接使用已训练的识别器，分幅、夹注候选和校订导出由本地程序完成，未复现论文的全部流程。复杂版式、异体字和印文仍需对照原图。模型不随仓库分发；使用模型及字体时请遵守各自许可。
