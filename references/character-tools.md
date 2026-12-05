# 声音设计收尾层：家族、质感、聚类、可视化

单条音效的处理（选/改/验/交付）已经闭环；这四件工具补的是**内容创作与库组织**那一层——从一条声音产生一族声音、给一条声音叠加"材质"、把一库声音整理出结构、把一条声音变成一张图。

## 1) 程序化音效族（`sfx_family.py`）

游戏音频要求"一族声音"而不是一个：8 种敌人受击、5 种开门、3 级递增的警报。手工做费时且不一致；本工具用 **一个 recipe + 参数轴** 全量衍生：

```bash
# 6 个成员：pitch 0.8/1.2/1.6 倍 × rumble 40/80 Hz
python scripts/sfx_family.py --recipe impact --base '{"body":120,"rumble":55}' \
    --axis pitch:0.8:1.6:3 --axis rumble:40:80:2 --family enemy_hits \
    --base-id hit --render --render-dir out/family
```

也可以给设计 JSON：`{"base":{...},"axes":[{name,from,to,steps}]}`。

关键语义（都经过实测校准，不是拍脑袋）：

- **`pitch` 轴是倍率**：0.8x~1.6x 乘到 recipe 的真实主频参数上。每个 recipe 的主频参数**从源码提取**（`impact` 读 `body`，不是 `freq`；`sweep/call/motor` 读 `f0`；`droplet` 读 `pitch`）——凭记忆写会静默产出 0.8Hz 的怪声。
- **轴有效性检查**：每个 recipe 真正读取的参数列表也在源码里提取。轴写的参数若不被 recipe 读取（如 `impact` 不读 `noise` 而读 `noise_decay_ms`），会**显式警告**而不是生成 6 个一模一样的文件。
- **确定性**：id 由 base_id + 轴值哈希；同设计必得同文件（md5 已验证）。
- **可审计**：渲染后逐成员测量 LUFS/TP/质心/时长，`family_manifest.json` 记录每个成员的完整参数与指标，方便"选第 3 档音高"这种精确需求。

## 2) 传输质感模拟（`transmit.py`）

"让这条声音听起来像从手机里、老收音机里、廉价喇叭里传出来"是音效设计的基本功，纯 EQ 做不像。本工具把真实传输路径的几个环节（带通 + 压缩 + 底噪 + 采样率往返）叠成确定性滤镜链：

| 预设 | 特征 | 处理 |
|---|---|---|
| `phone` | 听筒：300–3400Hz 窄带 + 底噪 + 8k 往返 | bandpass×2 + compressor + 周期性嘶声 |
| `radio` | AM 收音机：200–4000Hz + 主频谐振 + 交流哼声 | bandpass + 强压缩 + tremolo 6Hz + 100Hz hum |
| `tinny` | 廉价喇叭：中频凹陷 + 轻微回声 | bandpass + 2k 凹坑 + aecho |
| `lo-fi` | 磁带低保真：宽带 + 偶发掉磁 | bandpass + 弱失谐 + 掉磁噪声 |
| `megaphone` | 喊话器：600–3000Hz + 驱动削波 + 空间回响 | bandpass + 强压缩 + 回响 |

- **自动匹配源响度**：滤镜链会把电平压掉 ~15dB；不传 `--lufs` 时默认匹配源文件的响度，`--lufs -18` 可显式指定。
- **确定性**：底噪由固定种子 LCG 生成，不读随机源；同输入必同输出。
- 返回 before/after 的质心/频带/响度，可验证"真的变窄了"。

## 3) 声学聚类整理（`cluster_sounds.py`）

库越来越大时，"这条跟哪条差不多、哪几条其实是一族、谁的名字起错了"只能靠听。本工具用**声学特征**（不是文件名）把一目录声音分组：

```bash
python scripts/cluster_sounds.py --dir sounds --out clusters.json
python scripts/cluster_sounds.py --dir a --dir b --min-similarity 0.9
```

- **特征设计**：分两块各归一化——[频谱块]（5 频带＋质心＋平直度，定义音色）＋[动态块]（crest×2＋起音＋衰减＋时长，定义姿态），动态块再加权 2.5。装不进同一向量是因为 5 个频带值会淹没动态判别：白噪声床（雨，crest 8dB）和宽带瞬态（敲击，crest 15dB）谱形几乎一样，必须分开归一化才不会误聚。
- **输出**：每组给出大小、组内平均相似度、代表成员（最靠近质心）、建议（merge/trim / review / keep）；**疑似命名错误**（成员 tag 与组主流不同）与 **靠近某组的单例**（伪装者）被显式点名。
- 默认阈值 0.85 落在实测的类内（>0.95）与类间（<0.69）分界间隙里。
- 纯标准库实现（无 numpy），确定性贪心单链聚类。

## 4) 频谱/波形图导出（`spectrogram.py`）

报告、设计文档、QA 面板需要"看到"声音。本工具封装 ffmpeg 的 `showspectrumpic`/`showwavespic`，一条命令出图：

```bash
python scripts/spectrogram.py in.wav --out spec.png --palette viridis --title "Laser 700ms"
python scripts/spectrogram.py a.wav b.wav --out-dir shots/   # 逐个出图
```

- 谱图含时间/频率坐标刻度与 dBFS 色标（真·出版物级，不是裸图）；`magma/viridis/cool/...` 选配色；可选标题（drawtext 进同一滤镜链，避免 `-lavfi`+`-vf` 冲突）。
- 波形图走 `showwavespic`。
- 每条返回 JSON（路径/尺寸/时长/响度），Agent 可校验导出真实发生。

## 验证

`smoke_test.py` AF 段覆盖：家族轴展开与倍率映射（AF1-2）、死轴告警（AF3）、传输质感响应度匹配与确定性（AF4-6）、聚类分组与单例点名（AF7-8）、谱图 PNG 魔数与双类型（AF9-10）。