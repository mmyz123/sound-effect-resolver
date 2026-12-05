# 逐功能继续优化清单

基于优化前代码（121 个 MCP 工具 / 114 条 CLI 路由）梳理。优先级：**P0** = 先做，影响可信度或正确率；**P1** = 提升效果；**P2** = 体验与规模化。每条都是可以在现有结构上继续落地的方向，不依赖重写。

## 1. 检索、路由与反馈

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `list_sounds` | 库 + 260 程序化目录联合检索 | 加入多样性重排与许可过滤前置，避免 Top-N 全是同族 | P1 |
| `resolve_sound` | 按意图返回库/银行/生成文件 | 返回候选置信度与决策路径，缓存同语义请求 | P0 |
| `batch_resolve` | 批量意图生成音效包 | 加入失败隔离与部分成功清单，支持断点续跑 | P1 |
| `parallel_batch` | 多进程批量解析 | 限制并发峰值并记录每个 worker 的确定性种子 | P1 |
| `audio_search` | 按参考音频做声学相似检索 | 支持多参考融合与分时段查询（前 200ms / 整体） | P1 |
| `search_index` | 持久化声学指纹索引 | 增量索引 + 删除/移动文件后的孤儿检测 | P0 |
| `semantic_info` | 报告文本嵌入后端 | 增加各后端在同一 golden set 上的召回率对照 | P2 |
| `provider_bridge` | 列出/检查生成 provider | 加入 dry-run 报价与超时退避，统一凭证占位符 | P1 |
| `sfx_cli` | 工具发现与自然语言路由 | 路由结果给出置信度与备选工具，支持纠错 | P2 |
| `feedback` | 记录 accept/reject 偏好 | 用偏好做离线 rerank 评估，防止过拟合少量点击 | P1 |

## 2. 需求转设计与精确合成

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `nl_to_seds` | 自然语言转 SEDS 设计 | 引入歧义评分，低置信字段自动请求澄清 | P0 |
| `voice_to_sfx` | 口语需求转 provider prompt | 加入 prompt 回归集与离线模拟，避免连接器沉默降级 | P0 |
| `script_to_foley` | 剧本转拟音 cue 设计 | 角色/场景记忆，跨镜头保持同一物体音色一致 | P1 |
| `describe_sfx` | 音频反推描述与 SEDS 草稿 | 输出字段置信度与可听证据片段时间点 | P1 |
| `i18n_intents` | 多语意映射到英语意图 | 扩充方言/口语测试集并报告每语召回率 | P1 |
| `validate_seds` | schema + 语义预检 | 增加“设计可合成性”分级：阻塞 / 警告 / 可接受近似 | P0 |
| `synthesize_seds` | 设计文档渲染母带/交付 | 缓存每个 entry 的渲染指纹，失败只重跑受影响项 | P1 |
| `coverage_planner` | 产品事件表规划缺口 | 把已有库覆盖率与商业许可一起纳入规划 | P1 |
| `soundscape` | 场景描述转分层声景 | 增加层间响度预算与自动 ducking，避免堆叠浑浊 | P1 |

## 3. 程序化合成与变体

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `foley_materials` | 参数化表面/动作/力度拟音 | 用实测材料冲击响应替换理想化模型 | P1 |
| `sfx_family` | 配方 + 参数轴展开家族 | 增加“参数轴是否真的改变听感”的自动判定 | P0 |
| `granular` | 粒子拉伸/变调/云纹理 | 增加密度与位置包络，减少金属颗粒感 | P1 |
| `make_variations` | 生成 N 个确定性变体 | 加入感知距离约束，避免变体过近或过远 | P0 |
| `alter_audio` | 自然语言 DSP 偏移 | 让每个偏移输出前后差异度量与可撤销脚本 | P1 |
| `compose_audio` | 时间线合成单个 WAV | 支持自动化包络与总线发送，而不只是静态增益 | P1 |
| `layer_stack` | 多层叠加 + 共享总线 | 增加层间相位对齐建议与自动增益补偿 | P0 |
| `beat_grid` | BPM 检测与节拍对齐 | 对变速/摇摆素材加入 tempo map 而非单一 BPM | P2 |
| `ambience_long` | 长时间无缝环境床 | 加入事件密度随时间变化与更长的循环哈希验证 | P1 |

## 4. 空间、房间与双耳

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `spatialize` | ITD/ILD/耳廓/距离/反射渲染 | 引入实测 HRIR 数据集并保留解析回退 | P0 |
| `spatial_verify` | GCC-PHAT 实测方位校验 | 扩展到俯仰角与多距离，输出置信区间 | P0 |
| `hrtf` | HRTF 渲染与数据集探测 | 增加受试者自适应选择流程与前后混淆率报告 | P1 |
| `motion_path` | 飞越/环绕/自定义路径 | 加入加速度与多普勒曲线可视化 | P2 |
| `ambisonic` | FOA / 5.1 / 7.1 编码 | 加入 SN3D/ACN 往返一致性检查 | P1 |
| `reverb` |  shoebox IR 与卷积 | 用 Schroeder 积分校准 T60，减少参数与实测偏差 | P0 |
| `reverb_zone` | 房间 IR 交叉淡入 | 加入等功率与早期反射连续性度量 | P1 |
| `ir_import` | 外部 IR 分析与归一化 | 自动检测 IR 起点、噪声底与非因果拖尾 | P1 |
| `occlusion` | 时间变化遮挡滤波 | 加入过渡速度限制，避免门开关的滤波跳变 | P1 |
| `room_from_reference` | 从参考音估 RT60 并匹配 | 用更多房间样本校准 T20/T30 估计偏差 | P0 |

## 5. 编码、传输与交付

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `postprocess` | R128 归一化/格式转换/provenance | 加入批量并行与逐文件失败隔离 | P1 |
| `check_audio` | 响度/真峰值/最小时长门禁 | 把阈值与平台目标绑定，而不是分散硬编码 | P0 |
| `platform_targets` | 平台响度目标与审计 | 增加平台规则版本字段与变更说明 | P1 |
| `export_profiles` | 引擎就绪格式/命名 | 增加各引擎导入后回读校验 | P2 |
| `transmit` | 电话/收音机/lo-fi 传输音色 | 加入真实编解码器链路而非仅滤波近似 | P1 |
| `bandwidth_extend` | 谐波着色或镜像扩带 | 加入可听伪影检测，自动限制扩带强度 | P1 |
| `audio_watermark` | 脆弱参考水印 | 增加 payload 版本与误报率自检 | P1 |
| `robust_watermark` | 扩频鲁棒水印 | 加入纠错码与更多攻击扫掠（变速/裁剪） | P0 |
| `bwf_meta` | BWF bext / sfxp 元数据 | 增加交付方 schema 校验与字段自动补全 | P1 |
| `package_sign` | sha256 清单签名/验签 | 支持分层清单，避免大包全量重算 | P2 |

## 6. 测量、门禁与可观测性

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `inspect_audio` | 音频特征测量/比较/排序 | 增加测量置信度与重复测量一致性 | P1 |
| `audio_stats` | 批量统计与 z-score 离群 | 加入分层统计（按 family/bus）而非全局混合 | P1 |
| `ab_metrics` | A/B 客观对比与修复建议 | 加入置信区间与显著性地标记 | P0 |
| `benchmark` | 检索 golden set 评估 | 增加按意图类别分层 MRR，定位具体短板 | P0 |
| `benchmark_corpus` | 外部评测语料管理 | 语料版本化 + 许可清单随结果一起归档 | P1 |
| `pack_qa` | 包级响度/峰值/DC/采样率审计 | 加入跨文件相关性检查，发现重复或相位冲突 | P1 |
| `diagnose` | 解释问题并指向修复工具 | 让建议可一键生成修复 chain | P2 |
| `doctor` | 运行环境与依赖检查 | 直接输出可复制的修复命令，区分阻塞/可选依赖 | P1 |
| `qa_report` | 自包含 HTML QA 报告 | 加入趋势视图与历史运行对比 | P2 |
| `quality_badge` | SVG 质量徽章 | 增加阈值图例与版本水印 | P2 |
| `scorecard` | 0–100 包健康分 | 权重可配置并说明扣分来源 | P0 |
| `release_gate` | 交付前组合门禁 | 支持 profile：内部/平台/广播，各用不同阈值 | P1 |
| `artifact_detector` | 削波/DC/空洞/量化伪影 | 用合成伪影标注集校准误报率 | P0 |
| `contract_test` | 可执行验收契约 | 契约模板库与自动从 SEDS 生成初始阈值 | P1 |
| `fault_injection` | 故障注入找失败边界 | 加入攻击组合（转码+裁剪+增益）而非单故障 | P1 |

## 7. 感知、无障碍与运行时

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `audibility` | 掩蔽下可听度分析 | 用真实对白/音乐掩蔽体校准阈值 | P0 |
| `bark_mask_budget` | Bark 临界带注意力预算 | 加入时间重叠权重，区分同时与相邻触发 | P1 |
| `spectrum_allocator` | 频率槽分配与移动建议 | 分配后自动验证听感差异是否达标 | P1 |
| `collision_analysis` | 同触发碰撞风险 | 加入运行时事件日志回放验证 | P1 |
| `discriminability` | 过于相似 cue 检测 | 引入听者混淆实验数据校准距离阈值 | P0 |
| `variation_audit` | 变体相似度双界限 | 与 `make_variations` 联动生成修复建议 | P1 |
| `accessibility` | 听力损失信息保留率 | 支持个体听力图导入而非仅预设曲线 | P0 |
| `exposure_dose` | 听力暴露剂量 | 加入间歇/峰值修正因子并明确免责声明 | P1 |
| `caption_timing` | 带方位描述的 SRT/VTT | 支持多语言标签与字幕长度限制 | P2 |
| `device_response` | 设备响应模拟 | 用真实设备频响测量替换典型曲线 | P1 |
| `sample_accuracy` | 低采样率/位深存活度 | 加入实际重采样器差异，而非理想抽取 | P1 |
| `transient_fidelity` | 有损编码起音保真 | 与 codec 参数联动给出推荐码率 | P1 |
| `phase_coherence` | L/R 极性、单声道折叠 | 加入多段短窗分析，定位瞬时反相 | P1 |
| `pan_law` | 等功率/线性声像法则 | 输出引擎配置文件片段，而不只是报告 | P2 |
| `gain_staging` | 事件相对响度层次 | 加入优先级冲突时的自动折中方案 | P1 |
| `headroom_planner` | 同触发总线余量 | 用真实 co-trigger 日志替换概率输入 | P0 |
| `loudness_drift` | 版本间响度爬升 | 加入趋势图与自动回滚建议 | P1 |
| `voice_scheduler` | 发声抢占模拟 | 与引擎日志对齐验证 DROP/STEAL 决策 | P0 |
| `trigger_rate_limit` | 连点冷却建议 | 按玩家行为分位数而非固定最小值 | P2 |
| `memory_budget` | PCM 内存预算 | 加入压缩格式驻留内存估算 | P1 |

## 8. 库治理与供应链

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `library_browser` | 离线试听页 | 加入收藏/评分与导出筛选结果 | P2 |
| `library_lint` | 库一致性只读检查 | 修复建议可直接生成补丁而非仅报告 | P1 |
| `library_stats` | 统计与 connector 可用性 | 增加时间维度（新增/删除趋势） | P2 |
| `import_library` | 外部目录导入与去重 | 加入许可嗅探与来源 URL 回填 | P1 |
| `auto_tag` | 从音频推断场景标签 | 多标签一致性评估，减少同音异标 | P1 |
| `auto_organize` | 分类/去重/搬移 dry-run | 加入可逆操作日志与一键回滚 | P0 |
| `filename_normalize` | 跨平台文件名规范化 | 处理 Unicode 等价形式与长度截断碰撞 | P1 |
| `fingerprint_compare` | 感知重复检测 | 加入索引化大规模扫描与误报复核队列 | P1 |
| `cluster_sounds` | 声学聚类与错分提示 | 让聚类数自动选择并解释依据 | P2 |
| `sonic_map` | 2D 感知地图与空白区 | 把空白区直接转成可执行的 SEDS 草稿 | P1 |
| `license_audit` | 商业就绪与来源审计 | 引入 SPDX 表达式与许可证冲突规则 | P0 |
| `sfx_bom` | 音频供应链 BOM | 与 CI 联动，许可证变化自动阻断发布 | P0 |

## 9. 项目、时间线与 DAW 集成

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `project_workspace` | 版本化 .sfxproj 工作区 | 加入并发编辑冲突检测与锁文件 | P1 |
| `project_build` | 哈希缓存签名交付包 | 构建缓存跨机器可复用与失效原因说明 | P1 |
| `cue_sheet` | cue 时间码 CSV/XML | 支持隐藏字幕与多语言栏位 | P2 |
| `daw_export` | FCP7 XML / OMF CSV | 增加 AAF 与 DaVinci Resolve 回读验证 | P1 |
| `reaper_export` | Reaper RPP 工程 | 加入 REAPER 版本兼容矩阵 | P2 |
| `midi_export` | Type-1 MIDI cue | 支持 tempo map 与音符名双向映射 | P2 |
| `game_events` | 状态图与 FMOD/Wwise 表 | 加入运行时状态机仿真验证 | P1 |
| `timeline_editor` | 离线波形时间线页 | 支持撤销/重做与多轨编辑 | P2 |
| `html_preview` | 离线试听页 | 加入键盘导航与无障碍标签 | P1 |
| `blind_test` | 随机 A/B 盲听页 | 加入统计显著性判定，而非只看票数 | P1 |
| `capsule` | 复现胶囊 | 自动包含运行环境哈希与依赖锁 | P0 |
| `changelog` | 语义 diff 转发布说明 | 按 breaking/added/fixed 自动归类 | P2 |
| `semantic_diff` | 人类可读声音差异 | 差异阈值按素材类型自适应 | P1 |
| `pack_delta` | 包内容 hash diff | 增量包支持断点续传与校验分片 | P2 |
| `size_optimizer` | 码率/采样率尺码搜索 | 生成质量-体积 Pareto 前沿而非单一解 | P1 |

## 10. 修复、增强与同步

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `audio_repair` | DC/削波/稳态噪声保守修复 | 加入修复前后可听差异门槛，防止过修 | P0 |
| `eq_designer` | RBJ biquad 设计与响应图 | 加入匹配目标频谱的自动求解模式 | P1 |
| `dynamic_range` | 压缩/门/扩展/限制 | 增益还原曲线与自动化参数导出 | P1 |
| `ducking` | 无模型 VAD 闪避 | 用多麦克风/音乐场景验证阈值鲁棒性 | P1 |
| `phase_align` | GCC-PHAT 对齐 | 加入多段一致性检查，避免对齐到错误周期 | P0 |
| `reference_match` | 粗 spectral envelope 匹配 | 加入多尺度匹配（音色/响度/瞬态） | P1 |
| `make_loop` | 无缝点搜索与交叉淡化 | 使用感知相似度而非纯波形能量选点 | P0 |
| `detect_onsets` | 谱通量瞬态检测 | 降低高密度打击乐的误检率 | P1 |
| `video_align` | 视频切点转拟音 cue | 加入镜头内容分类，区分硬切与渐变 | P1 |
| `spectrogram` | 频谱/波形 PNG | 加入自适应动态范围与标注层 | P2 |
| `chain` | 声明式 DSP 链 | chain 模板库与逐节点耗时/误差报告 | P1 |

## 11. 元工具与运维

| 功能 | 当前能力 | 下一步优化 | 优先级 |
|---|---|---|---|
| `doctor` / `project_check` | 环境、注册表、包与副本一致性 | 把修复动作从“提示”升级为可审阅的自动补丁 | P1 |
| `sfx_cli` / MCP dispatch | 自然语言路由 + JSON-RPC | 工具级版本号与 schema 迁移说明 | P1 |
| `smoke_test` | 260 项离线回归 | 按层分批执行，支持 `--layer` 缩短反馈周期 | P1 |
| HTTP 桥接 | loopback JSON-RPC | 加本地 token 与来源校验（默认仍仅本机） | P1 |

---

## 建议执行顺序

1. **先修可信度（P0）**：检索置信度、SEDS 歧义、空间实测、伪影/可听度阈值校准、许可证 gate、复现胶囊环境锁。
2. **再提效果（P1）**：变体/家族感知约束、房间与设备实测数据、更多引擎格式回读、质量-体积 Pareto。
3. **最后做体验（P2）**：报告可视化、多语言字幕、趋势图、批量并发与缓存优化。

每条优化都应沿用现有原则：numpy-only、ffmpeg 可选、确定性种子、离线、变更前后都跑 `project_check.py` 与 `smoke_test.py`。

---

## 本轮落地状态

路线图中可离线真正落地的 P0 已作为 15 个新模块加入，MCP 工具数 121 → 136、CLI 路由 114 → 129：

`retrieval_confidence`（检索置信度/决策路径/缓存）、`index_maintenance`（增量索引孤儿检测）、
`ambiguity`（歧义评分/澄清）、`synthesizability`（可合成性分级）、
`variation_constraints`（变体感知距离）、`layer_alignment`（层相位对齐/增益补偿）、
`spatial_ci`（方位置信区间/多距离）、`reverb_calibration`（Schroeder T60 校准）、
`gate_profiles`（版本化门禁配置）、`watermark_fec`（水印纠错/攻击扫掠）、
`ab_confidence`（bootstrap CI/显著性）、`benchmark_strata`（分层 MRR）、
`score_explain`（权重/扣分来源）、`artifact_calibration`（伪影误报率）、
`measured_data`（实测数据导入 + advisory 边界）。

同时新增 HTTP loopback 强绑定与可选 `X-WorkBuddy-Token` 本地令牌。

**未造数的项**：需要真实 HRIR 数据集、真实设备频响、听者混淆实验、真实房间样本校准的条目，
不做伪造校准；由 `measured_data` 提供导入接口，未导入时在报告中明确标为 ADVISORY。
这些条目仍保留在上方清单中，供接入真实测量数据后继续优化。
