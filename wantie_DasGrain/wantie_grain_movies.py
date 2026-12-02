"""Movie export and Read creation for the DasGrain wrapper."""
import os
import re
import tempfile
from pathlib import Path

import nuke
import wantie_grain_media as media


def frame_range(read):
    first, last = int(read["first"].value()), int(read["last"].value())
    original = int(read["origfirst"].value())
    expression = read["frame"].value().strip()
    mode = read["frame_mode"].value()
    shift = 0
    if expression and expression != "frame":
        if mode == "expression" or not re.fullmatch(r"[+-]?\d+", expression):
            raise ValueError("当前 Read 使用了帧重映射表达式，无法同步原片时间轴。")
        shift = int(expression) - first if mode == "start at" else int(expression)
    if last < first or first < original or last > int(read["origlast"].value()):
        raise ValueError("Read 的帧范围超出源视频。")
    return first + shift, last + shift, first - original


def resolved(value):
    match = re.fullmatch(r"default \((.*)\)", value)
    return match.group(1) if match else value


def configure(writer, read, stream, target, first, last):
    writer["file"].setValue(target.as_posix())
    if media.native(stream):
        writer["file_type"].setValue("mov")
        if stream["codec_name"] == "prores":
            writer["mov64_codec"].setValue("appr")
            writer["mov_prores_codec_profile"].setValue(media.PRORES[stream["codec_tag_string"]])
        else:
            writer["mov64_codec"].setValue("h264")
            writer["mov_h264_codec_profile"].setValue(0 if stream["profile"] == "Main" else 1)
            if stream.get("bit_rate"):
                writer["mov64_limit_bitrate"].setValue(True)
                writer["mov64_bitrate"].setValue(max(1, round(int(stream["bit_rate"]) / 1000)))
        writer["mov64_fps"].setValue(float(media.fps(stream)))
        if "mov64_decode_video_levels" in read.knobs():
            levels = resolved(read["mov64_decode_video_levels"].value())
            if levels in writer["dataRange"].values():
                writer["dataRange"].setValue(levels)
        if "mov64_ycbcr_matrix" in read.knobs():
            matrix = resolved(read["mov64_ycbcr_matrix"].value())
            if matrix in writer["mov64_ycbcr_matrix_type"].values():
                writer["mov64_ycbcr_matrix_type"].setValue(matrix)
    else:
        writer["file_type"].setValue("tiff")
        writer["datatype"].setValue("16 bit")
        writer["compression"].setValue("LZW")
    alpha = stream["pix_fmt"].startswith(("yuva", "gbrap", "rgba", "argb", "bgra", "abgr", "ya"))
    writer["channels"].setValue("rgba" if alpha else "rgb")
    writer["raw"].setValue(read["raw"].value())
    space = resolved(read["colorspace"].value())
    if not read["raw"].value():
        writer["colorspace"].setValue(space)
        if resolved(writer["colorspace"].value()) != space:
            raise ValueError("Write 无法匹配 Read 的色彩空间 " + space)
    writer["use_limit"].setValue(True)
    writer["first"].setValue(first)
    writer["last"].setValue(last)


def stamp(path):
    try:
        s = path.stat()
        return s.st_size, s.st_mtime_ns, s.st_ino
    except FileNotFoundError:
        return None


def write_movie(group, writer, src, info, dest, first, last, skip, action):
    stream = media.video(info)
    existing = stamp(dest)
    if existing and not (nuke.GUI and nuke.ask("替换已有的成片？\n" + str(dest))):
        group["state"].setValue("已保留已有文件")
        return None
    dest.parent.mkdir(exist_ok=True)
    previous_file = writer["file"].value()
    proxy = nuke.root()["proxy"].value()
    try:
        nuke.root()["proxy"].setValue(False)
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".neat-") as temp:
            folder = Path(temp)
            rendered = folder / ("video.mov" if media.native(stream) else "frame.%08d.tif")
            complete = folder / ("complete" + dest.suffix)
            writer["file"].setValue(rendered.as_posix())
            group["state"].setValue("正在" + action)
            nuke.execute(writer, first, last, 1, [nuke.views()[0]], continueOnError=False)
            group["state"].setValue("正在封装并校验成片")
            media.assemble(src, info, rendered, complete, skip, last - first + 1, first)
            media.verify(info, complete, last - first + 1)
            if stamp(dest) != existing:
                raise ValueError("输出期间目标文件发生变化，请重新输出。")
            if existing:
                try:
                    os.replace(complete, dest)
                except PermissionError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32, 33) or not result_reads(group, dest):
                        raise
                    # A movie open in Nuke can be locked by the Windows decoder.
                    for version in range(2, 10000):
                        alternate = dest.with_name(f"{dest.stem}_v{version:03d}{dest.suffix}")
                        try:
                            os.rename(complete, alternate)
                        except FileExistsError:
                            continue
                        dest = alternate
                        break
                    else:
                        raise ValueError("找不到空闲的输出版本号。")
            else:
                # On Windows rename fails if a concurrent render just claimed the name.
                os.rename(complete, dest)
    finally:
        writer["file"].setValue(previous_file)
        nuke.root()["proxy"].setValue(proxy)
    group["state"].setValue("输出完成")
    return dest


def result_reads(group, key):
    return [r for r in group.parent().nodes() if r.Class() == "Read"
            and r.knob("wantie_result_for") and Path(r["wantie_result_for"].value()) == key]


def load_result(group, dest, writer, source):
    key = Path(group["destination"].value())
    matches = result_reads(group, key)
    with group.parent():
        read = matches[0] if matches else nuke.nodes.Read(inputs=[])
        try:
            if not matches:
                tag = nuke.String_Knob("wantie_result_for")
                tag.setVisible(False)
                read.addKnob(tag)
                tag.setValue(key.as_posix())
                read.setXYpos(group.xpos() + 130, group.ypos() + 85)
            read["file"].fromUserText(dest.as_posix())
            read["reload"].execute()
            first, last = int(writer["first"].value()), int(writer["last"].value())
            origin = int(read["origfirst"].value())
            read["first"].setValue(origin)
            read["last"].setValue(origin + last - first)
            read["frame_mode"].setValue("start at")
            read["frame"].setValue(str(first))
            read["raw"].setValue(source["raw"].value())
            if not source["raw"].value():
                read["colorspace"].setValue(resolved(source["colorspace"].value()))
            for node in nuke.selectedNodes():
                node.setSelected(False)
            read.setSelected(True)
        except Exception:
            if not matches:
                nuke.delete(read)
            raise
    return read
