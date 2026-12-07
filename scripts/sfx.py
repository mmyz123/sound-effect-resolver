#!/usr/bin/env python3
"""Unified command-line front door for the sound-effect-resolver tool set.

One entry point to discover and invoke every tool, plus a keyword router from
plain-language requests. It never imports tool modules: each invocation is a
fresh subprocess, so a broken optional dependency in one tool cannot break
command discovery or any other tool.
"""
import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HIDDEN = {"sfx.py", "mcp_server.py", "smoke_test.py", "__init__.py"}
ROUTES = [
    ("convert_format", ("转格式", "格式转换", "转换格式", "音频格式", "换格式",
                        "转成mp3", "转成wav", "convert format", "format convert",
                        "transcode", "audio format")),
    ("launch_ui", ("打开界面", "可视化", "控制台", "桌面窗口", "界面", "open ui",
                   "open console", "launch ui", "show ui", "visualize")),
    ("soundscape", ("声景", "场景", "雨夜", "小巷", "soundscape", "ambience scene", "build scene")),
    ("nl_to_seds", ("设计", "规格", "seds", "design doc", "spec", "音高", "音符")),
    ("synth_seds", ("合成设计", "按设计", "render seds", "synth design")),
    ("resolve", ("找音效", "选音效", "挑音效", "find sound", "pick sound", "resolve")),
    ("audio_search", ("以音搜音", "相似音效", "similar sound", "audio query")),
    ("audio_repair", ("降噪", "修复", "削波", "去除直流", "denoise", "declip", "repair")),
    ("ducking", ("避让", "闪避", "duck", "background under voice")),
    ("loopify", ("循环", "无缝", "loop", "seamless")),
    ("variation", ("变体", "变化", "variation", "alternate takes")),
    ("layer_stack", ("分层", "叠加", "layer", "stack")),
    ("compose", ("时间码", "合成时间线", "cues", "compose")),
    ("video_align", ("视频", "画面", "镜头", "video", "shot change")),
    ("onset_detect", ("瞬态", "冲击点", "onset", "transient")),
    ("spectrogram", ("频谱图", "波形图", "spectrogram", "waveform image")),
    ("spatialize", ("空间", "方位", "双耳", "spatial", "binaural", "3d")),
    ("reverb_room", ("混响", "房间", "reverb", "room")),
    ("ambisonic", ("环绕", "ambisonic", "5.1", "7.1", "foa")),
    ("bandwidth_extend", ("扩带", "高频", "bandwidth", "upscale audio")),
    ("granular", ("颗粒", "拉伸", "granular", "time stretch")),
    ("sfx_family", ("音效族", "参数扫描", "family", "sweep")),
    ("transmit", ("电话音", "无线电", "传输", "telephone", "radio", "transmit")),
    ("platform_targets", ("平台响度", "交付标准", "youtube", "spotify", "ebu", "podcast")),
    ("pack_qa", ("整包", "质检", "qa", "audit pack")),
    ("blind_test", ("盲听", "ab测试", "blind", "a/b")),
    ("license_audit", ("许可", "商用", "license", "commercial")),
    ("bwf_meta", ("广播元数据", "bwf", "bext")),
    ("game_events", ("游戏事件", "状态机", "fmod", "wwise", "game event")),
    ("project_workspace", ("工程", "版本", "回滚", "workspace", "rollback", "undo")),
    ("package_sign", ("签名", "完整性", "校验包", "sign", "verify package")),
    ("diagnose", ("诊断", "听感问题", "diagnose", "why bad")),
    ("reaper_export", ("reaper", "daw", "工程导出")),
    ("timeline_editor", ("时间线编辑", "波形编辑", "timeline editor")),
    ("reference_match", ("参考音", "匹配混音", "reference match")),
    ("import_library", ("导入", "扫描目录", "import", "ingest")),
    ("provider_bridge", ("连接器", "真实生成", "provider", "realistic")),
    ("benchmark_corpus", ("基准语料", "评测集", "corpus", "evaluation set")),
    ("foley_materials", ("脚步", "材质", "foley", "footstep", "surface")),
    ("parallel_batch", ("批量", "并行", "batch", "parallel")),
    ("i18n_intents", ("多语言", "日语", "韩语", "i18n", "language")),
    ("voice_to_sfx", ("口语", "语音描述", "voice to")),
    ("motion_path", ("轨迹", "飞过", "环绕", "doppler", "flyby", "orbit")),
    ("occlusion", ("遮挡", "隔墙", "门", "occlusion", "obstruction")),
    ("reverb_zone", ("房间切换", "混响过渡", "reverb zone", "crossfade room")),
    ("beat_grid", ("节拍", "BPM", "对齐节拍", "tempo", "click track")),
    ("midi_export", ("MIDI", "音符导出", "cue to midi")),
    ("chain", ("处理链", "效果链", "chain", "dsp pipeline")),
    ("project_build", ("构建工程", "打包构建", "build workspace")),
    ("auto_organize", ("自动归类", "整理音频", "organize", "classify audio")),
    ("cue_sheet", ("提示表", "cue sheet", "时间码表")),
    ("release_gate", ("发布门禁", "交付门禁", "release gate", "preflight")),
    ("library_lint", ("库检查", "索引检查", "library lint", "orphan")),
    ("search_index", ("检索索引", "预计算索引", "search index", "fingerprint index")),
    ("script_to_foley", ("剧本", "台词", "分镜", "script to foley", "screenplay")),
    ("filename_normalize", ("文件名", "规范化命名", "slug", "filename normalize")),
    ("pack_delta", ("交付差分", "增量包", "pack delta", "incremental pack")),
    ("qa_report", ("测试报告", "回归报告", "qa report", "html report")),
    ("audio_watermark", ("水印", "溯源", "watermark", "provenance")),
    ("eq_designer", ("均衡", "eq", "频段", "equalizer", "biquad")),
    ("phase_align", ("相位", "对齐", "延时估计", "phase align", "gcc phat")),
    ("dynamic_range", ("压缩器", "门限", "噪声门", "compressor", "gate", "limiter")),
    ("ir_import", ("脉冲响应", "外部混响", "ir import", "impulse response")),
    ("audio_stats", ("批次统计", "统计", "异常值", "audio stats", "outlier")),
    ("hrtf", ("实测HRTF", "双耳卷积", "hrir", "hrtf", "measured binaural")),
    ("robust_watermark", ("鲁棒水印", "抗转码水印", "版权水印", "robust watermark", "ownership")),
    ("ambience_long", ("长环境音", "分钟环境", "氛围床", "long ambience", "ambience bed")),
    ("daw_export", ("DAW导出", "剪辑工程", "fcp7", "premiere", "resolve", "daw export")),
    ("contract_test", ("契约", "验收", "断言", "contract", "acceptance")),
    ("audibility", ("可听度", "掩蔽", "听不听得见", "audibility", "masking")),
    ("sfx_bom", ("供应链", "血缘", "清单", "bom", "lineage", "provenance graph")),
    ("capsule", ("胶囊", "复现", "冻结", "capsule", "reproducib", "freeze")),
    ("semantic_diff", ("语义diff", "版本对比", "变更日志", "semantic diff", "what changed")),
    ("coverage_planner", ("覆盖度", "缺口", "规划", "coverage", "gap plan")),
    ("fault_injection", ("故障注入", "劣化测试", "失效边界", "fault injection", "chaos")),
    ("accessibility", ("无障碍", "听力损失", "可辨识度审计", "accessibility", "hearing loss")),
    ("collision_analysis", ("冲突预测", "同触发", "撞音", "collision", "co-trigger")),
    ("sonic_map", ("听感地图", "库空白", "布局", "sonic map", "coverage gap")),
    ("size_optimizer", ("包体优化", "体积", "码率搜索", "size optimizer", "byte budget")),
    ("discriminability", ("可辨识度", "混淆", "区分度", "discriminability", "confusable")),
    ("spectrum_allocator", ("频段分配", "频谱规划", "互补", "spectrum plan", "frequency slot")),
    ("spatial_verify", ("方位验证", "双耳校验", "相位检查", "spatial verify", "azimuth check")),
    ("memory_budget", ("内存预算", "运行时", " voices", "memory budget", "runtime pcm")),
    ("device_response", ("设备响应", "手机外放", "扬声器", "device response", "phone speaker")),
    ("describe_sfx", ("反向描述", "打标签", "规格反推", "describe sound", "reverse seds")),
    ("gain_staging", ("响度层次", "优先级音量", "层次", "gain staging", "loudness hierarchy")),
    ("scorecard", ("健康分", "总分", "评分卡", "scorecard", "pack health")),
    ("artifact_detector", ("伪影检测", "削波", "频谱空洞", "artifact", "encoding defect")),
    ("changelog", ("变更日志", "发布说明", "changelog", "release notes")),
    ("variation_audit", ("变体审计", "变体检查", "重复感", "variation audit", "too similar")),
    ("voice_scheduler", ("发声调度", "抢占", "voice stealing", "voice cap", "优先级调度")),
    ("transient_fidelity", ("瞬态保真", "起音变钝", "attack lost", "transient fidelity", "codec blunt")),
    ("headroom_planner", ("总线余量", "削波预算", "headroom", "bus trim", "同时发声削波")),
    ("caption_timing", ("字幕", "听障字幕", "caption", "srt", "vtt", "sound caption")),
    ("pan_law", ("声像法则", "居中电平", "pan law", "constant power", "3dB跳变")),
    ("loudness_drift", ("响度漂移", "响度爬升", "loudness creep", "loudness drift", "版本响度")),
    ("room_from_reference", ("参考房间", "房间估计", "rt60估计", "room from reference", "match room")),
    ("sample_accuracy", ("采样率兼容", "低采样率", "sample accuracy", "bit depth", "降采样")),
    ("phase_coherence", ("相位一致性", "单声道折叠", "反相", "phase coherence", "mono fold")),
    ("bark_mask_budget", ("掩蔽预算", "临界带", "bark budget", "masking budget", "频段抢占")),
    ("trigger_rate_limit", ("触发频率", "冷却", "连点", "rate limit", "cooldown", "trigger spam")),
    ("exposure_dose", ("听力暴露", "剂量", "exposure dose", "nihl", "listening dose")),
    ("quality_badge", ("质量徽章", "SVG徽章", "quality badge", "readme badge")),
    ("ab_metrics", ("A/B指标", "对比指标", "ab metrics", "compare audio")),
    ("library_browser", ("试听检索", "音效浏览器", "browser", "audition")),
    ("doctor", ("自检", "安装检查", "doctor", "self check")),
    ("build_index", ("重建索引", "build index")),
    ("cluster_sounds", ("聚类", "去重分组", "cluster")),
    ("dedupe", ("查重", "重复", "dedupe")),
    ("auto_tag", ("自动标签", "auto tag")),
    ("feedback", ("反馈", "feedback")),
    ("orchestrate", ("编排", "工作流", "orchestrate")),
    ("html_preview", ("试听页", "预览页", "preview")),
    ("export_profiles", ("导出配置", "引擎导出", "export profiles")),
    ("inspect_audio", ("分析音频", "音频指标", "inspect", "compare", "比较音频")),
    ("alter_audio", ("修改音频", "alter")),
    ("retrieval_confidence", ("检索置信度", "决策路径", "语义缓存", "retrieval confidence")),
    ("index_maintenance", ("索引维护", "孤儿检测", "index maintenance", "orphan")),
    ("ambiguity", ("歧义评分", "需求澄清", "ambiguity", "clarify intent")),
    ("synthesizability", ("可合成性", "设计分级", "synthesizability", "renderable")),
    ("variation_constraints", ("变体距离", "变体约束", "variation constraints", "perceptual distance")),
    ("layer_alignment", ("层对齐", "相位补偿", "layer alignment", "phase delay")),
    ("spatial_ci", ("空间置信区间", "多距离校验", "spatial ci", "azimuth confidence")),
    ("reverb_calibration", ("混响校准", "T60校准", "reverb calibration", "schroeder")),
    ("gate_profiles", ("门禁配置", "平台阈值", "gate profiles", "release threshold")),
    ("watermark_fec", ("水印纠错", "攻击扫掠", "watermark fec", "error correction")),
    ("ab_confidence", ("A/B置信", "显著性", "ab confidence", "bootstrap", "significance")),
    ("benchmark_strata", ("分层评测", "分层MRR", "benchmark strata", "stratified mrr")),
    ("score_explain", ("评分解释", "权重配置", "score explain", "deduction")),
    ("artifact_calibration", ("伪影校准", "误报率", "artifact calibration", "false positive")),
    ("measured_data", ("实测数据", "数据导入", "measured data", "hrir import", "audiogram")),
]


def tools():
    out = []
    for fn in sorted(os.listdir(HERE)):
        if not fn.endswith(".py") or fn in HIDDEN:
            continue
        path = os.path.join(HERE, fn)
        try:
            with open(path, encoding="utf-8") as fh:
                head = fh.read(1200)
        except OSError:
            continue
        m = re.search(r'"""(.*?)"""', head, re.S)
        doc = " ".join((m.group(1) if m else fn).split())
        out.append({"name": fn[:-3], "file": fn, "description": doc[:160]})
    return out


def route(text):
    low = text.lower()
    scores = []
    for name, kws in ROUTES:
        hits = [k for k in kws if k.lower() in low]
        if hits:
            scores.append((len(hits), -len(low), name, hits))
    scores.sort(reverse=True)
    if not scores:
        return {"ok": False, "error": "NO_ROUTE", "input": text,
               "hint": "use 'sfx list' to see all tools"}
    best = scores[0]
    return {"ok": True, "input": text, "tool": best[2], "matched": best[3],
            "alternatives": [s[2] for s in scores[1:4]]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", nargs="?", help="tool name, 'list', 'help' or 'do'")
    ap.add_argument("rest", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if not a.command or a.command in ("list", "--list", "-l"):
        rows = tools()
        print(json.dumps({"count": len(rows), "tools": rows}, ensure_ascii=False, indent=2))
        return 0
    if a.command == "do":
        if not a.rest:
            ap.error("do requires a request string")
        d = route(" ".join(a.rest))
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0
    if a.command == "help":
        if not a.rest:
            ap.error("help requires a tool name")
        name = a.rest[0]
        script = os.path.join(HERE, name + ".py")
        if not os.path.exists(script):
            print(json.dumps({"error": "UNKNOWN_TOOL", "tool": name}, ensure_ascii=False))
            return 1
        r = subprocess.run([sys.executable, script, "--help"], cwd=HERE)
        return r.returncode
    name = a.command
    script = os.path.join(HERE, name + ".py")
    if not os.path.exists(script):
        print(json.dumps({"error": "UNKNOWN_TOOL", "tool": name,
                          "hint": "run 'sfx list'"}, ensure_ascii=False))
        return 1
    r = subprocess.run([sys.executable, script] + a.rest, cwd=HERE)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
