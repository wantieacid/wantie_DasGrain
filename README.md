# wantie_DasGrain 噪点还原

在 Nuke 的节点图中选中最终合成节点，按 **Tab** 搜索 **wantie_DasGrain**。插件会沿合成分支寻找降噪 Read，再按记录的原片路径或同目录的 `Denoised/镜头名_denoised.mov` 命名匹配原素材。使用实时 Neat 降噪节点做合成时，也可以直接配对它上游的 Read。

节点附近有三个 PostageStamp，分别标记合成、原素材和降噪素材。它们隐藏通往来源节点的长连线，内部连接 DasGrain、Output 和 Write。匹配不唯一时，用 **选择素材…** 核对带完整路径的输入。独立导入的合成片也可以在这里指定。

点 **一键还原并输出**，第一次输出会运行 DasGrain 的 Analyse，完成后创建并选中成片 Read。按 **1** 可查看。输出沿用原片的视频规格和音轨，帧范围取原片和降噪片在时间轴上的交集。若合成输入本身是 Read，还会取它的帧范围。

例如原片为 `拍摄/A001.mov`，默认成片为 `拍摄/DAS Grain 噪点还原/A001_regrained.mov`。同一目录里的其他镜头共用这个文件夹。在面板中修改 **输出文件夹名**，即可将成片写入原片旁的另一个子目录。

点 **调整 DasGrain** 可调整颗粒响应、采样区域和 scatter。调整分析参数后点 **重新分析噪点**。默认使用工程的场景线性色彩空间。分析曲线随工程保存。

## 安装
     
1. 确认 Nuke 能单独创建 DasGrain 节点，并将 FFmpeg 的 `ffmpeg` 和 `ffprobe` 加入 PATH。已在 Windows、Nuke 16.0v5 和 DasGrain v1.7 上验证。
2. 从本仓库的 Releases 下载插件 ZIP，解压后将整个 `wantie_DasGrain` 文件夹复制到用户目录的 `.nuke` 下。
3. 在 `.nuke/init.py` 末尾添加下面两行，然后重启 Nuke。

```python
if nuke.NUKE_VERSION_MAJOR >= 16:
    nuke.pluginAddPath('./wantie_DasGrain')
```

降噪素材可以来自独立的 Read。使用 wantie_NeatDenoise 时也可以识别它记录的原片路径。
