"""DasGrain end-of-comp wiring and movie export for Nuke."""
import json
import os
import re
from pathlib import Path

import nuke
import wantie_grain_media as media
import wantie_grain_movies as movies


DEFAULT_FOLDER = "DAS Grain 噪点还原"
ROLES = ("合成", "原素材", "降噪素材")


def path_of(read):
    text = nuke.callbacks.filenameFilter(nuke.filename(read) or "")
    if not text:
        return None
    base = nuke.root()["project_directory"].evaluate() or os.path.dirname(nuke.root().name())
    return (Path(base) / text).resolve()


def original_path(read):
    if read.knob("wantie_source_path") and read["wantie_source_path"].value():
        recorded = Path(read["wantie_source_path"].value())
        if recorded.is_absolute() and recorded.is_file():
            return recorded.resolve()
    path = path_of(read)
    if not path or path.parent.name.lower() != "denoised":
        return None
    match = re.fullmatch(r"(.+)_denoised(?:_v\d+)?", path.stem, re.I)
    if match:
        return path.parent.parent / (match[1] + path.suffix)


def live_denoise(node):
    return node.Class() == "Group" and node.knob("denoise_tab") and node.node("ReduceNoise")


def ancestors(node):
    result = set()
    stack = [node] if node is not None else []
    while stack:
        current = stack.pop()
        if current not in result:
            result.add(current)
            stack.extend(n for n in (current.input(i) for i in range(current.inputs())) if n)
    return result


def unique(nodes, upstream):
    preferred = [n for n in nodes if n in upstream]
    choices = preferred or nodes
    return choices[0] if len(choices) == 1 else None


def materialize(path, reference, original):
    # Create a missing Read only when the time correspondence is known.
    if not path or not path.is_file() or reference.Class() != "Read":
        return None
    count = media.video(media.inspect(path)).get("nb_frames")
    if not count:
        return None
    ref_origin = int(reference["origfirst"].value())
    ref_count = int(reference["origlast"].value()) - ref_origin + 1
    start, end, skipped = movies.frame_range(reference)
    offset = 0
    if original and reference.knob("wantie_source_offset"):
        offset = int(reference["wantie_source_offset"].value())
    elif int(count) != ref_count:
        return None
    with reference.parent():
        node = nuke.nodes.Read(inputs=[])
        try:
            node["file"].fromUserText(path.as_posix())
            node["frame_mode"].setValue("start at")
            node["frame"].setValue(str(start - skipped - offset))
            node["raw"].setValue(reference["raw"].value())
            if not reference["raw"].value():
                node["colorspace"].setValue(movies.resolved(reference["colorspace"].value()))
            node.setXYpos(reference.xpos() + 160, reference.ypos())
        except Exception:
            nuke.delete(node)
            raise
    return node


def match_sources(group, comp):
    graph = group.parent().nodes()
    upstream = ancestors(comp)
    reads = [n for n in graph if n.Class() == "Read" and n.knob("file")]
    plates, cleans, live = {}, {}, {}
    for r in reads:
        source = original_path(r)
        if source:
            cleans.setdefault(source, []).append(r)
        elif path_of(r):
            plates.setdefault(path_of(r), []).append(r)
    for n in graph:
        if live_denoise(n) and n.input(0) and n.input(0).Class() == "Read":
            live.setdefault(path_of(n.input(0)), []).append(n)
    keys = {p for p in set(cleans) | set(live) if
            any(n in upstream for n in cleans.get(p, []) + live.get(p, []))}
    if not keys:
        keys = {p for p, nodes in plates.items() if any(n in upstream for n in nodes)
                and (p in cleans or p in live or (p.parent / "Denoised" /
                     (p.stem + "_denoised" + p.suffix)).exists())}
    if not keys:
        # A flattened comp may have no upstream graph. Require a shot suffix,
        # a corresponding folder, and exactly one matching original/clean pair.
        for n in upstream.intersection(reads):
            p = path_of(n)
            if not p:
                continue
            suffix = re.fullmatch(r"(.+?)[_.-](?:comp|composite|合成)(?:[_.-]v\d+)?", p.stem, re.I)
            if suffix:
                keys.update(k for k in set(cleans) | set(live) if k and
                            k.stem.casefold() == suffix[1].casefold()
                            and k.parent in (p.parent, p.parent.parent))
    if len(keys) != 1:
        return None, None
    key = keys.pop()
    plate = unique(plates.get(key, []), upstream)
    nodes = cleans.get(key, []) + live.get(key, [])
    preferred = [n for n in nodes if n in upstream] or cleans.get(key, []) or nodes
    clean = unique(preferred, upstream)
    if not plate and not plates.get(key) and clean:
        plate = materialize(key, clean, original=True)
    if plate and not nodes:
        base = key.parent / "Denoised"
        stem = key.stem + "_denoised"
        found = [f for f in base.iterdir() if f.suffix.lower() == key.suffix.lower()
                 and re.fullmatch(re.escape(stem) + r"(?:_v\d+)?", f.stem, re.I)]
        if len(found) == 1:
            clean = materialize(found[0], plate, original=False)
    return plate, clean


def source(group, index):
    node = group.input(index)
    return node.input(0) if node and node.Class() == "PostageStamp" else node


def bind(group, nodes):
    with group.parent():
        for i, node in enumerate(nodes):
            stamp = group.input(i)
            if stamp is None or stamp.Class() != "PostageStamp" or not stamp.knob("wantie_grain_stamp"):
                stamp = nuke.nodes.PostageStamp(inputs=[], name=("CompStamp", "PlateStamp", "CleanStamp")[i])
                marker = nuke.Boolean_Knob("wantie_grain_stamp")
                marker.setVisible(False)
                stamp.addKnob(marker)
                stamp.setXYpos(group.xpos() + (i - 1) * 140, group.ypos() - 105)
                group.setInput(i, stamp)
            stamp["hide_input"].setValue(True)
            stamp["label"].setValue(ROLES[i] + "\n[value input.name]" if node else ROLES[i] + " · 待选")
            stamp.setInput(0, node)
    if nodes[1] and nodes[2]:
        try:
            first, last, _ = movies.frame_range(nodes[1])
            clean = nodes[2].input(0) if live_denoise(nodes[2]) else nodes[2]
            start, end, _ = movies.frame_range(clean)
            set_ranges(group, max(first, start), min(last, end))
        except (ValueError, AttributeError):
            pass
    group["state"].setValue("已连接，可以输出" if all(nodes) else "请点「选择素材」补全输入")


def choose(group):
    from PySide6 import QtWidgets as W
    graph = group.parent().nodes()
    options = [n for n in graph if n != group and not n.knob("wantie_grain_stamp")
               and n.Class() not in ("Viewer", "BackdropNode", "StickyNote", "Write")
               and group not in ancestors(n)]
    dlg = W.QDialog(W.QApplication.activeWindow())
    dlg.setWindowTitle("选择 DasGrain 输入")
    form = W.QFormLayout(dlg)
    boxes = []
    for i, name in enumerate(ROLES):
        combo = W.QComboBox()
        combo.addItem("请选择", "")
        for n in sorted(options, key=lambda n: n.name()):
            if i == 1 and n.Class() != "Read":
                continue
            if i == 2 and n.Class() != "Read" and not live_denoise(n):
                continue
            path = path_of(n) if n.Class() == "Read" else None
            combo.addItem(n.name() + ("   ·   " + str(path) if path else ""), n.name())
        current = source(group, i)
        combo.setCurrentIndex(max(0, combo.findData(current.name() if current else "")))
        form.addRow(name, combo)
        boxes.append(combo)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    form.addRow(buttons)
    buttons.rejected.connect(dlg.reject)
    def apply():
        nodes = [group.parent().node(box.currentData()) if box.currentData() else None for box in boxes]
        if not all(nodes) or nodes[1] == nodes[2]:
            W.QMessageBox.warning(dlg, "选择素材", "请选齐三个输入，原素材和降噪素材需分别指定。")
            return
        bind(group, nodes)
        group["analysis_key"].setValue("")
        dlg.accept()
    buttons.accepted.connect(apply)
    dlg.exec()


def create():
    comp = nuke.selectedNode() if nuke.selectedNodes() else None
    if comp and comp.Class() in ("Write", "Viewer", "Output"):
        comp = comp.input(comp.activeInput() if comp.Class() == "Viewer" and hasattr(comp, "activeInput") else 0)
    group = nuke.nodes.Group(inputs=[], name="wantie_DasGrain")
    if comp:
        group.setXYpos(comp.xpos() + 160, comp.ypos() + 245)
    try:
        with group:
            refs = []
            for i, name in enumerate(("Comp", "Plate", "Clean")):
                inp = nuke.nodes.Input(name=name)
                inp["number"].setValue(i)
                inp.setXYpos(i * 170, 0)
                span = nuke.nodes.FrameRange(inputs=[inp], name=name + "Range")
                span.setXYpos(i * 170, 65)
                refs.append(span)
            das = nuke.nodes.DasGrain(inputs=[], name="DasGrainEngine")
            ports = {n.name().upper(): int(n["number"].value()) for n in das.nodes() if n.Class() == "Input"}
            for name, node in zip(("COMP", "PLATE", "DEGRAINED_PLATE"), refs):
                das.setInput(ports[name], node)
            for key in ("in_colorspace", "out_colorspace"):
                das[key].setValue("scene_linear")
            das.setXYpos(170, 145)
            nuke.nodes.Output(inputs=[das], name="Output1").setXYpos(170, 230)
            nuke.nodes.Write(inputs=[das], name="WriteRegrained").setXYpos(340, 145)
    except Exception:
        nuke.delete(group)
        raise RuntimeError("无法建立 DasGrain，请检查 DasGrain.gizmo 是否已加载及其输入名称。")
    group.addKnob(nuke.Tab_Knob("grain_tab", "噪点还原"))
    for key, label, call in (("export_grain", "一键还原并输出", "export"),
                             ("pick_grain", "选择素材…", "choose"),
                             ("analyse_grain", "重新分析噪点", "analyse_button")):
        group.addKnob(nuke.PyScript_Knob(key, label, f"import wantie_grain\nwantie_grain.{call}(nuke.thisNode())"))
    group.addKnob(nuke.PyScript_Knob("adjust_grain", "调整 DasGrain", "nuke.thisNode().node('DasGrainEngine').showControlPanel()"))
    for key, label in (("folder", "输出文件夹名"), ("destination", "输出文件"),
                       ("state", "状态"), ("analysis_key", "已分析素材")):
        knob = nuke.String_Knob(key, label)
        group.addKnob(knob)
        knob.setEnabled(key == "folder")
        knob.setVisible(key != "analysis_key")
    group["folder"].setValue(DEFAULT_FOLDER)
    plate, clean = match_sources(group, comp)
    bind(group, (comp, plate, clean))
    for node in group.parent().nodes():
        node.setSelected(node == group)
    if nuke.GUI:
        group.showControlPanel()
        if not (comp and plate and clean):
            choose(group)
    return group


def set_ranges(group, first, last):
    for name in ("CompRange", "PlateRange", "CleanRange"):
        span = group.node(name)
        span["first_frame"].setValue(first)
        span["last_frame"].setValue(last)


def prepare(group):
    comp, plate, clean = [source(group, i) for i in range(3)]
    if not all((comp, plate, clean)) or plate.Class() != "Read" or plate == clean:
        raise ValueError("请点「选择素材」，确认合成、原素材 Read 和降噪素材。")
    src = path_of(plate)
    info = media.inspect(src)
    stream = media.video(info)
    media.preflight(src, stream)
    rate = media.fps(stream)
    clean_read = clean.input(0) if live_denoise(clean) else clean
    if clean_read.Class() != "Read":
        raise ValueError("请将降噪素材设为 Read 或 Neat 降噪节点。")
    clean_path = path_of(clean_read)
    if media.fps(media.video(media.inspect(clean_path))) != rate:
        raise ValueError("原素材与降噪素材的帧率不同，请检查所选镜头。")
    original_first, original_last, skip = movies.frame_range(plate)
    clean_first, clean_last, clean_skip = movies.frame_range(clean_read)
    if clean_read.knob("wantie_source_offset") and (
            clean_read["wantie_source_offset"].value() + clean_skip - clean_first != skip - original_first):
        raise ValueError("原片与降噪片在时间轴上的位置不对应，请核对两个 Read 的起始帧。")
    first, last = max(original_first, clean_first), min(original_last, clean_last)
    if comp.Class() == "Read":
        start, end, unused = movies.frame_range(comp)
        first, last = max(first, start), min(last, end)
    if last < first:
        raise ValueError("三个输入没有共同的时间轴帧，请检查 Read 的起始帧。")
    formats = {(n.width(), n.height(), round(n.pixelAspect(), 5)) for n in (comp, plate, clean)}
    if len(formats) != 1:
        raise ValueError("三个输入的分辨率或像素宽高比不同，请检查素材或合成格式。")
    folder = group["folder"].value().strip()
    if not folder or re.search(r'[<>:"/\\|?*\x00-\x1f]', folder) or folder.endswith(".") or Path(folder).is_reserved():
        raise ValueError("请填写一个有效的输出子文件夹名称。")
    dest = src.parent / folder / (src.stem + "_regrained" + src.suffix)
    group["destination"].setValue(dest.as_posix())
    set_ranges(group, first, last)
    signature = json.dumps([str(src), movies.stamp(src), str(clean_path), movies.stamp(clean_path),
                            plate.name(), clean.name(), first, last, original_first, clean_first,
                            plate["colorspace"].value(), clean_read["colorspace"].value(),
                            str(clean.opHashes()) if live_denoise(clean) else None], ensure_ascii=True)
    return plate, src, info, dest, first, last, skip + first - original_first, signature


def analyse(group, signature):
    das = group.node("DasGrainEngine")
    group["analysis_key"].setValue("")
    group["state"].setValue("正在分析噪点")
    das["analyse"].execute()
    warp = das.node("TimeWarp1")
    if warp and not warp["disable"].value():
        raise RuntimeError("DasGrain 分析未完成，请重新分析。")
    group["analysis_key"].setValue(signature)
    group["state"].setValue("分析完成")


def run(group, write):
    proxy = nuke.root()["proxy"].value()
    try:
        nuke.root()["proxy"].setValue(False)
        plate, src, info, dest, first, last, skip, signature = prepare(group)
        if not write or signature != group["analysis_key"].value():
            analyse(group, signature)
        if write:
            das = group.node("DasGrainEngine")
            das["output"].setValue("regrained comp")
            writer = group.node("WriteRegrained")
            stream = media.video(info)
            target = dest if media.native(stream) else dest.parent / "frame.%08d.tif"
            movies.configure(writer, plate, stream, target, first, last)
            result = movies.write_movie(group, writer, src, info, dest, first, last, skip, "还原噪点")
            if result:
                group["state"].setValue("已输出 " + result.name)
                movies.load_result(group, result, writer, plate)
                group["destination"].setValue(result.as_posix())
                group["state"].setValue("已载入 " + result.name)
            return result
    except Exception as exc:
        group["state"].setValue(str(exc))
        if nuke.GUI:
            nuke.message(str(exc))
        else:
            raise
    finally:
        nuke.root()["proxy"].setValue(proxy)


def analyse_button(group):
    return run(group, False)


def export(group):
    return run(group, True)
