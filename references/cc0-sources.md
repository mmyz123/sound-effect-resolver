# CC0 音效来源指引（含待替换的 5 条环境/动物音）

本 skill 的音效库 `library/index.json` 中：

- **13 条已替换为真实 Kenney CC0 音频**（CC0 = 公共领域，可商用、可再分发、无需署名）。
  来源包：Kenney Interface Sounds / Impact Sounds / Sci-Fi Sounds / RPG Audio 的社区镜像
  （`Calinou/kenney-interface-sounds`、`Boyquotes/kenney-*-sounds-for-godot` 等），
  所有文件均经 `ffmpeg` 统一转为 16-bit WAV。
- **5 条环境/动物音仍为合成占位**（Kenney 不出自然/动物音效）：
  `ambient_rain` / `ambient_wind` / `ambient_fire` / `animal_dog_bark` / `animal_cat_meow`。
  索引已按 `library/sounds/<id>.wav` 基名引用，只需把真实 CC0 文件放进去即生效。

## 如何替换这 5 条为真实 CC0

索引期望的文件名固定为：

| 意图 | 目标文件 |
|---|---|
| rain ambience | `library/sounds/ambient_rain.wav` |
| wind ambience | `library/sounds/ambient_wind.wav` |
| fire / campfire loop | `library/sounds/ambient_fire.wav` |
| dog bark | `library/sounds/animal_dog_bark.wav` |
| cat meow | `library/sounds/animal_cat_meow.wav` |

推荐的真 CC0 来源（均允许自由再分发，可被本 skill 的库打包带走）：

1. **OpenGameArt.org** — 搜索 "rain loop" / "wind" / "fire" / "dog bark" / "cat meow"，
   用左侧 License 筛选 **CC0**；下载后重命名为上方基名丢进 `library/sounds/`。
2. **freesound.org** — 搜索后筛选 **CC0** 许可（License: CC0）；注意 freesound 上多数音效并非 CC0，
   务必逐条确认许可再使用。
3. **jsfxr / ChipTone / bfxr**（sfxr.me / sfbgames.itch.io/chiptone）— 浏览器内程序化生成，
   导出文件按 CC0 归你所有，适合游戏化音效（dog/cat 这类也可近似生成）。
4. **Kenney 官网** 无自然/动物包；不要为了这 5 条改用 Mixkit/Pixabay——
   它们的许可禁止"作为音效库再分发"，不适合打进本 skill 的库里分发。

替换完成后的校验：

```bash
# 确认 18 个文件都在且非占位
python scripts/download_samples.py --check

# 让 resolver 命中并交付真实文件
python scripts/get_sfx.py "rain ambience" --out-dir ./assets/sfx
```
