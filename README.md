# 芸窗 · 本地古籍校勘台

把扫描版古籍 PDF 转成可校对的竖排或横排 Word、Markdown 和 JSONL。左侧看书影，右侧改文字；夹注、印章、缺字和模型原文分开保留，可从转写段落追溯到原 PDF 页。

芸窗使用 [通古 OCR](https://huggingface.co/jzzh2004/TongGuOCR) 在本机推理。首次安装要联网下载程序、依赖和模型，日常校勘无需上传书影。适合单机使用，不是多人在线校勘服务。

## 一行安装并启动

在自己的电脑上打开终端，按系统选择一行。无需预装 Git 或 Python。命令会执行远程脚本，可先阅读 [macOS / Linux 脚本](install.sh)、[Windows 脚本](install.ps1) 和 [安装逻辑](setup_local.py)。无需管理员权限。

**macOS（Apple 芯片）或 Linux x86-64 · 终端**

```bash
curl -fsSL https://raw.githubusercontent.com/Libidooo/yunchuang-ocr/main/install.sh | bash
```

**Windows 10/11 x64 · PowerShell（不是 CMD）**

```powershell
irm https://raw.githubusercontent.com/Libidooo/yunchuang-ocr/main/install.ps1 | iex
```

**Windows Intel 独显或支持 XPU 的核显**：改用这一行。普通 Intel 处理器不等于支持 XPU。

```powershell
$env:OCR_DEVICE='xpu'; irm https://raw.githubusercontent.com/Libidooo/yunchuang-ocr/main/install.ps1 | iex
```

### 首次启动会发生什么？

1. 在用户主目录创建 `yunchuang-ocr`，下载源码与花园明朝字库。使用 [uv](https://docs.astral.sh/uv/) 准备 Python 3.12 和独立虚拟环境，安装 PyTorch、Transformers 和其他依赖。
2. 从 ModelScope 分片下载约 **4.74 GB** 的模型，按 `manifest.json` 校验 SHA-256。建议预留 **至少 20 GB**，另加书影空间。网络中断后重跑同一行命令，已完成的模型分片可以复用。
3. 浏览器打开 [本地工作台](http://127.0.0.1:8716/)。首次加载模型时会试读竖排校样。终端请保持打开；关闭浏览器不会退出，按 `Ctrl+C` 停止服务。

需要系统自带的 curl；macOS / Linux 还需 Bash 和 tar。显卡驱动需自行安装。Apple 芯片使用 MPS；Windows / Linux 初装检测到 `nvidia-smi` 时安装 CUDA 12.8 版，否则默认 CPU。可用 `OCR_DEVICE=cpu`、`cuda` 或 `xpu` 指定后端。Linux 在安装行的 `bash` 前加 `OCR_DEVICE=xpu `，Windows 参照上方示例。CPU 较慢；不提供 Intel Mac 原生环境。Apple 芯片上做过实机测试，Windows 和 Linux 尚待实机验证。

### 再次打开（离线可用）

- **macOS**：双击安装目录的 `启动芸窗.command`，或在终端运行 `~/yunchuang-ocr/.venv/bin/python ~/yunchuang-ocr/launch.py`。Linux 也可用这条终端命令。
- **Windows**：双击 `start-windows.bat`，或在 PowerShell 运行 `& "$HOME\yunchuang-ocr\.venv\Scripts\python.exe" "$HOME\yunchuang-ocr\launch.py"`。
- 重复安装命令会复用已有项目，**不会更新源码或重置书库**。更新前退出并备份 `library/`，仅替换程序文件，保留 `library/`、`weights/` 和 `.venv/`，再运行安装命令。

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

## 书库与数据导出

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
