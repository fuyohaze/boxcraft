#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
箱の仕切り(ディバイダー)レイアウトを計算し、G-codeを生成するローカルサーバー。
標準ライブラリのみを使用しているため、追加インストールは不要です。
index.html をブラウザで開くのではなく、このファイルを実行してください
(run.bat から起動すると自動でブラウザが開きます)。
"""

import http.server
import json
import math
import os
import socket
import threading
import webbrowser
from urllib.parse import urlparse

DEFAULT_WALL = 3.0   # 仕切り/箱壁の厚さ(mm) のデフォルト値(UIから変更可能)
LOCAL_PORT = 8765     # ローカル実行時の使用ポート(使用中なら自動で+1しながら空きを探す)

# Render/Railway/Herokuなどのクラウドホスティングは環境変数 PORT でポート番号を渡してくる。
# これが設定されている場合は「クラウド上で動いている」とみなし、0.0.0.0で待ち受けて
# ブラウザの自動起動はしない。設定されていなければ、これまで通りローカルPCでの
# run.bat実行とみなし、127.0.0.1で待ち受けてブラウザを自動で開く。
IS_CLOUD = "PORT" in os.environ

HERE = os.path.dirname(os.path.abspath(__file__))
HTML_PATH = os.path.join(HERE, "index.html")


# =========================================================
#  レイアウト計算
# =========================================================

def split_lengths(total, n, values, value_mode="ratio", wall=DEFAULT_WALL):
    """total(mm) を n 個に、(n-1)個の仕切り(wall幅)を挟んで分割したときの
    各区画の長さのリストを返す。
    value_mode == "ratio": values を比率として解釈し、余った長さを比率配分する。
    value_mode == "mm"   : values を実寸(mm)として解釈する。
                           (仕切り込みの合計が total とぴったり一致している必要あり)
    """
    if n <= 0:
        return []

    if value_mode == "mm":
        if not values or len(values) != n:
            raise ValueError("mm指定の場合は数値を%d個すべて入力してください" % n)
        lengths = [float(v) for v in values]
        if any(v <= 0 for v in lengths):
            raise ValueError("mm指定の値はすべて正の数にしてください")
        total_needed = sum(lengths) + wall * (n - 1)
        diff = total - total_needed
        if abs(diff) > 0.05:
            if diff > 0:
                raise ValueError(
                    "mmの合計(仕切り%.1fmm込み)が寸法より%.1fmm足りません。"
                    "合計がちょうど%.1fmmになるように入力してください" % (wall, diff, total))
            else:
                raise ValueError(
                    "mmの合計(仕切り%.1fmm込み)が寸法より%.1fmm超えています。"
                    "合計がちょうど%.1fmmになるように入力してください" % (wall, -diff, total))
        return lengths

    # value_mode == "ratio"
    if not values or len(values) != n:
        values = [1.0] * n
    ratios = [max(0.0001, r) for r in values]
    usable = total - wall * (n - 1)
    if usable <= 0:
        raise ValueError("寸法が小さすぎて仕切り(%.1fmm)を入れるスペースがありません" % wall)
    s = sum(ratios)
    return [usable * r / s for r in ratios]


def row_layout(x0, y0, w, h, n, ratios, value_mode="ratio", wall=DEFAULT_WALL):
    """横一列(幅方向)に n 分割した (区画リスト, 仕切り壁セグメントリスト) を返す"""
    lens = split_lengths(w, n, ratios, value_mode, wall)
    rects = []
    dividers = []
    x = x0
    for i, L in enumerate(lens):
        rects.append({"x": x, "y": y0, "w": L, "h": h, "label": str(i + 1)})
        x += L
        if i < len(lens) - 1:
            dividers.append({"x": x, "y": y0, "w": wall, "h": h})
        x += wall
    return rects, dividers


def best_grid(n):
    """n に最も近い正方形になる (rows, cols) の組を返す (rows*cols == n, rows<=cols)"""
    best = (1, n)
    for r in range(1, int(n ** 0.5) + 1):
        if n % r == 0:
            c = n // r
            if abs(c - r) < abs(best[1] - best[0]):
                best = (r, c)
    return best


def layout_full(iw, idepth, n, layout_type, ratios, big_position,
                 value_mode="ratio", wall=DEFAULT_WALL):
    """
    iw, idepth : 内寸(幅, 奥行き) mm
    n          : 分割数 (1〜10、1は分割なし)
    layout_type: 'row'(横並び) | 'grid'(グリッド/四隅) | 'big_front'(奇数専用: 大きい1つ+残りを列)
    ratios     : 比率(またはmm実寸)情報の辞書(未指定なら均等割り。mm指定時は必須)
    big_position: 'back'(奥) | 'front'(手前)  ※ big_front 時のみ使用
    value_mode : 'ratio'(比率で指定) | 'mm'(mm実寸で指定)
    wall       : 仕切り(壁)の厚さ mm

    戻り値: (区画の矩形リスト, 仕切り壁セグメントのリスト)
    どちらも内寸(0,0)を原点とする座標系。仕切り壁セグメントは box外周は含まない。
    """
    ratios = ratios or {}

    if layout_type == "row":
        return row_layout(0, 0, iw, idepth, n, ratios.get("row"), value_mode, wall)

    if layout_type == "grid":
        rows, cols = best_grid(n)
        row_lens = split_lengths(idepth, rows, ratios.get("gridRow"), value_mode, wall)
        col_lens = split_lengths(iw, cols, ratios.get("gridCol"), value_mode, wall)

        rects = []
        y = 0.0
        idx = 1
        for rh in row_lens:
            x = 0.0
            for cw in col_lens:
                rects.append({"x": x, "y": y, "w": cw, "h": rh, "label": str(idx)})
                x += cw + wall
                idx += 1
            y += rh + wall

        dividers = []
        y = 0.0
        for rh in row_lens[:-1]:
            y += rh
            dividers.append({"x": 0.0, "y": y, "w": iw, "h": wall})
            y += wall
        x = 0.0
        for cw in col_lens[:-1]:
            x += cw
            dividers.append({"x": x, "y": 0.0, "w": wall, "h": idepth})
            x += wall
        return rects, dividers

    if layout_type == "big_front":
        if n < 3 or n % 2 == 0:
            raise ValueError("「大きい1つ+手前分割」は3以上の奇数分割のみ選択できます")
        sub_n = n - 1
        big_split_input = ratios.get("bigSplit")
        if value_mode != "mm" and not big_split_input:
            big_split_input = [2, 1]
        big_len, small_len = split_lengths(idepth, 2, big_split_input, value_mode, wall)
        sub_ratios = ratios.get("frontRow")

        if big_position == "front":
            # 奥(上)に小さい区画を並べ、手前(下)に大きい1区画
            small_rects, small_dividers = row_layout(0, 0, iw, small_len, sub_n, sub_ratios, value_mode, wall)
            h_divider = {"x": 0.0, "y": small_len, "w": iw, "h": wall}
            big_rect = {"x": 0, "y": small_len + wall, "w": iw, "h": big_len,
                        "label": str(sub_n + 1)}
            return small_rects + [big_rect], small_dividers + [h_divider]
        else:
            # 奥(上)に大きい1区画、手前(下)に残りを並べる
            big_rect = {"x": 0, "y": 0, "w": iw, "h": big_len, "label": "1"}
            small_rects, small_dividers = row_layout(0, big_len + wall, iw, small_len, sub_n, sub_ratios, value_mode, wall)
            for i, rct in enumerate(small_rects):
                rct["label"] = str(i + 2)
            h_divider = {"x": 0.0, "y": big_len, "w": iw, "h": wall}
            return [big_rect] + small_rects, [h_divider] + small_dividers

    raise ValueError("不明な配置タイプです: %s" % layout_type)


def compute_layout(data):
    try:
        dim_mode = data.get("dimMode", "outer")
        value_mode = data.get("ratioMode", "ratio")
        if value_mode not in ("ratio", "mm"):
            value_mode = "ratio"
        width = float(data["width"])
        depth = float(data["depth"])
        n = int(float(data["divisions"]))
        layout_type = data.get("layoutType", "row")
        big_position = data.get("bigPosition", "back")
        ratios = data.get("ratios", {}) or {}
        wall = float(data.get("wallThickness", DEFAULT_WALL))
    except KeyError as e:
        raise ValueError("必須項目が入力されていません: %s" % e)
    except (TypeError, ValueError):
        raise ValueError("数値項目に数値以外の値が入力されています")

    for label, v in (("幅", width), ("奥行き", depth), ("壁厚", wall)):
        if not math.isfinite(v):
            raise ValueError("%sには有限の数値を入力してください" % label)
    for key, arr in (ratios or {}).items():
        if arr:
            try:
                if any(not math.isfinite(float(v)) for v in arr):
                    raise ValueError("比率/mm欄には有限の数値を入力してください")
            except (TypeError, ValueError) as e:
                if "有限の数値" in str(e):
                    raise
                raise ValueError("比率/mm欄には数値を入力してください")

    if width <= 0 or depth <= 0:
        raise ValueError("幅と奥行きは正の数で入力してください")
    if not (1 <= n <= 10):
        raise ValueError("分割数は1〜10の範囲で指定してください")
    if not (0.5 <= wall <= 20):
        raise ValueError("壁厚(仕切りの厚さ)は0.5〜20mmの範囲で指定してください")

    if dim_mode == "outer":
        iw = width - wall * 2
        idepth = depth - wall * 2
    else:
        iw = width
        idepth = depth

    if iw <= 0 or idepth <= 0:
        raise ValueError("内寸が0以下になっています。寸法を見直してください")

    rects, dividers = layout_full(iw, idepth, n, layout_type, ratios, big_position, value_mode, wall)

    outer_w = iw + wall * 2
    outer_d = idepth + wall * 2

    return {
        "outer": {"w": outer_w, "d": outer_d},
        "inner": {"w": iw, "d": idepth},
        "rects": rects,
        "dividers": dividers,
        "wall": wall,
    }


# =========================================================
#  G-code 生成
# =========================================================

def rect_to_gcode(x, y, w, h, radius=0.0, feed=800, z_up=5.0, z_cut=-1.0):
    """矩形の輪郭をなぞるG-codeを生成する。radius>0なら角を丸める(G2/G3円弧)。"""
    r = 0.0
    if radius > 0:
        r = max(0.0, min(radius, min(w, h) / 2 - 0.001))

    lines = ["G0 Z%.2f" % z_up]

    if r <= 0:
        lines.append("G0 X%.3f Y%.3f" % (x, y))
        lines.append("G1 Z%.2f F%d" % (z_cut, feed))
        lines.append("G1 X%.3f Y%.3f F%d" % (x + w, y, feed))
        lines.append("G1 X%.3f Y%.3f" % (x + w, y + h))
        lines.append("G1 X%.3f Y%.3f" % (x, y + h))
        lines.append("G1 X%.3f Y%.3f" % (x, y))
    else:
        lines.append("G0 X%.3f Y%.3f" % (x + r, y))
        lines.append("G1 Z%.2f F%d" % (z_cut, feed))
        # 下辺
        lines.append("G1 X%.3f Y%.3f F%d" % (x + w - r, y, feed))
        # 右下の丸め(CCW)
        lines.append("G3 X%.3f Y%.3f I%.3f J%.3f" % (x + w, y + r, 0.0, r))
        # 右辺
        lines.append("G1 X%.3f Y%.3f" % (x + w, y + h - r))
        # 右上の丸め
        lines.append("G3 X%.3f Y%.3f I%.3f J%.3f" % (x + w - r, y + h, -r, 0.0))
        # 上辺
        lines.append("G1 X%.3f Y%.3f" % (x + r, y + h))
        # 左上の丸め
        lines.append("G3 X%.3f Y%.3f I%.3f J%.3f" % (x, y + h - r, 0.0, -r))
        # 左辺
        lines.append("G1 X%.3f Y%.3f" % (x, y + r))
        # 左下の丸め
        lines.append("G3 X%.3f Y%.3f I%.3f J%.3f" % (x + r, y, r, 0.0))

    lines.append("G0 Z%.2f" % z_up)
    return lines


def build_gcode(layout, options=None):
    options = options or {}
    radius = float(options.get("corner_radius", 0.0) or 0.0)
    z_cut = -abs(float(options.get("z_cut", 1.0) or 1.0))
    feed = int(options.get("feed", 800) or 800)
    box_height = options.get("box_height")
    divider_height = options.get("divider_height")

    outer = layout["outer"]
    rects = layout["rects"]
    lines = []
    lines.append("; Box divider layout G-code")
    lines.append("; outer box: %.2f x %.2f mm / wall(divider) thickness: %.1f mm" %
                  (outer["w"], outer["d"], layout["wall"]))
    if box_height:
        lines.append("; box height: %.1f mm" % float(box_height))
    if divider_height:
        lines.append("; divider height: %.1f mm" % float(divider_height))
    if radius > 0:
        lines.append("; corner radius: %.1f mm" % radius)
    lines.append("; compartments: %d" % len(rects))
    lines.append("G21 ; units = mm")
    lines.append("G90 ; absolute positioning")
    lines.append("G17 ; XY plane (for arc moves)")
    lines.append("G0 Z5")

    lines.append("; --- outer box outline ---")
    lines += rect_to_gcode(0, 0, outer["w"], outer["d"], radius, feed, 5.0, z_cut)

    for r in rects:
        lines.append("; --- compartment %s ---" % r["label"])
        lines += rect_to_gcode(r["x"] + layout["wall"], r["y"] + layout["wall"],
                                r["w"], r["h"], radius, feed, 5.0, z_cut)

    lines.append("M5")
    lines.append("M30")
    return "\n".join(lines) + "\n"


# =========================================================
#  STL 生成 (3Dプリンター用)
# =========================================================

def cuboid_triangles(x0, y0, z0, x1, y1, z1):
    """直方体を構成する12個の三角形 [(nx,ny,nz),(p1,p2,p3)] のリストを返す"""
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if z1 < z0:
        z0, z1 = z1, z0

    A = (x0, y0, z0); B = (x1, y0, z0); C = (x1, y1, z0); D = (x0, y1, z0)
    E = (x0, y0, z1); F = (x1, y0, z1); G = (x1, y1, z1); H = (x0, y1, z1)

    faces = [
        ((0, 0, -1), A, D, C, B),  # 底面
        ((0, 0, 1), E, F, G, H),   # 上面
        ((0, -1, 0), A, B, F, E),  # 手前面
        ((0, 1, 0), D, H, G, C),   # 奥面
        ((-1, 0, 0), A, E, H, D),  # 左面
        ((1, 0, 0), B, C, G, F),   # 右面
    ]
    tris = []
    for normal, p1, p2, p3, p4 in faces:
        tris.append((normal, (p1, p2, p3)))
        tris.append((normal, (p1, p3, p4)))
    return tris


def write_ascii_stl(triangles, name="box_divider"):
    lines = ["solid %s" % name]
    for normal, (p1, p2, p3) in triangles:
        lines.append("  facet normal %.6f %.6f %.6f" % normal)
        lines.append("    outer loop")
        for p in (p1, p2, p3):
            lines.append("      vertex %.6f %.6f %.6f" % p)
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append("endsolid %s" % name)
    return "\n".join(lines) + "\n"


def rounded_rect_polygon(x0, y0, x1, y1, r, segments=8):
    """(x0,y0)-(x1,y1)の角丸長方形の輪郭点(反時計回り)を返す。
    常に 4*(segments+1) 個の点を返す(r<=0でも同じ点数になるよう、角が縮退した
    円弧として扱う)。これは他の輪郭とペアで筒状メッシュを組み立てる際に
    頂点数を一致させるために必要。"""
    r = max(0.0, r)
    if r > 0:
        r = min(r, (x1 - x0) / 2 - 1e-6, (y1 - y0) / 2 - 1e-6)
        r = max(r, 0.0)
    pts = []
    corners = [
        (x1 - r, y0 + r, -90, 0),    # 右下
        (x1 - r, y1 - r, 0, 90),     # 右上
        (x0 + r, y1 - r, 90, 180),   # 左上
        (x0 + r, y0 + r, 180, 270),  # 左下
    ]
    for cx, cy, a0, a1 in corners:
        for i in range(segments + 1):
            a = math.radians(a0 + (a1 - a0) * i / segments)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def extrude_polygon_triangles(points, z0, z1):
    """凸多角形(反時計回り)を z0〜z1 で押し出した中身の詰まった立体の三角形リストを返す。"""
    n = len(points)
    tris = []
    for i in range(1, n - 1):
        p0 = (points[0][0], points[0][1], z1)
        p1 = (points[i][0], points[i][1], z1)
        p2 = (points[i + 1][0], points[i + 1][1], z1)
        tris.append(((0.0, 0.0, 1.0), (p0, p1, p2)))
    for i in range(1, n - 1):
        p0 = (points[0][0], points[0][1], z0)
        p1 = (points[i][0], points[i][1], z0)
        p2 = (points[i + 1][0], points[i + 1][1], z0)
        tris.append(((0.0, 0.0, -1.0), (p0, p2, p1)))
    for i in range(n):
        j = (i + 1) % n
        xi, yi = points[i]
        xj, yj = points[j]
        dx, dy = xj - xi, yj - yi
        length = math.hypot(dx, dy)
        if length < 1e-9:
            continue
        nx, ny = dy / length, -dx / length
        Pi_b = (xi, yi, z0); Pj_b = (xj, yj, z0)
        Pj_t = (xj, yj, z1); Pi_t = (xi, yi, z1)
        tris.append(((nx, ny, 0.0), (Pi_b, Pj_b, Pj_t)))
        tris.append(((nx, ny, 0.0), (Pi_b, Pj_t, Pi_t)))
    return tris


def ring_prism_triangles(outer_pts, inner_pts, z0, z1):
    """外側輪郭(outer_pts)と内側輪郭(inner_pts、同じ頂点数)の間を z0〜z1 で
    押し出したリング状(筒状)の壁の三角形リストを返す。"""
    n = len(outer_pts)
    tris = []
    # 上面(トラペゾイド帯、+z向き)
    for i in range(n):
        j = (i + 1) % n
        Ao = (outer_pts[i][0], outer_pts[i][1], z1)
        Bo = (outer_pts[j][0], outer_pts[j][1], z1)
        Ai = (inner_pts[i][0], inner_pts[i][1], z1)
        Bi = (inner_pts[j][0], inner_pts[j][1], z1)
        tris.append(((0.0, 0.0, 1.0), (Ao, Bo, Bi)))
        tris.append(((0.0, 0.0, 1.0), (Ao, Bi, Ai)))
    # 底面(-z向き)
    for i in range(n):
        j = (i + 1) % n
        Ao = (outer_pts[i][0], outer_pts[i][1], z0)
        Bo = (outer_pts[j][0], outer_pts[j][1], z0)
        Ai = (inner_pts[i][0], inner_pts[i][1], z0)
        Bi = (inner_pts[j][0], inner_pts[j][1], z0)
        tris.append(((0.0, 0.0, -1.0), (Ao, Bi, Bo)))
        tris.append(((0.0, 0.0, -1.0), (Ao, Ai, Bi)))
    # 外周の側面(外向き)
    for i in range(n):
        j = (i + 1) % n
        xi, yi = outer_pts[i]; xj, yj = outer_pts[j]
        dx, dy = xj - xi, yj - yi
        length = math.hypot(dx, dy)
        if length < 1e-9:
            continue
        nx, ny = dy / length, -dx / length
        Pi_b = (xi, yi, z0); Pj_b = (xj, yj, z0)
        Pj_t = (xj, yj, z1); Pi_t = (xi, yi, z1)
        tris.append(((nx, ny, 0.0), (Pi_b, Pj_b, Pj_t)))
        tris.append(((nx, ny, 0.0), (Pi_b, Pj_t, Pi_t)))
    # 内周の側面(内向き=空洞側)
    for i in range(n):
        j = (i + 1) % n
        xi, yi = inner_pts[i]; xj, yj = inner_pts[j]
        dx, dy = xj - xi, yj - yi
        length = math.hypot(dx, dy)
        if length < 1e-9:
            continue
        nx, ny = -dy / length, dx / length
        Pi_b = (xi, yi, z0); Pj_b = (xj, yj, z0)
        Pj_t = (xj, yj, z1); Pi_t = (xi, yi, z1)
        tris.append(((nx, ny, 0.0), (Pi_b, Pj_t, Pj_b)))
        tris.append(((nx, ny, 0.0), (Pi_b, Pi_t, Pj_t)))
    return tris


def build_stl(layout, options=None):
    """箱の床(任意)+外周の壁+内部の仕切り壁を1つの立体としてSTL化する。
    各パーツは独立した直方体(または角丸パーツ)として出力し、重なり合う部分は
    スライサー側で自然に結合されるため、ブーリアン演算は行っていない(単純・軽量な実装)。"""
    options = options or {}
    wall = layout["wall"]
    outer = layout["outer"]
    dividers = layout["dividers"]

    box_height = float(options.get("box_height") or 30.0)
    divider_height = float(options.get("divider_height") or box_height)
    include_floor = bool(options.get("include_floor", True))
    floor_thickness = wall
    radius = float(options.get("corner_radius", 0.0) or 0.0)

    if box_height <= 0 or divider_height <= 0:
        raise ValueError("高さは正の数で指定してください")

    z0 = floor_thickness if include_floor else 0.0
    ow, od = outer["w"], outer["d"]
    wtop = z0 + box_height

    triangles = []

    if radius > 0:
        outer_pts = rounded_rect_polygon(0, 0, ow, od, radius)
        if include_floor:
            triangles += extrude_polygon_triangles(outer_pts, 0, floor_thickness)
        inner_r = max(0.0, radius - wall)
        inner_pts = rounded_rect_polygon(wall, wall, ow - wall, od - wall, inner_r)
        triangles += ring_prism_triangles(outer_pts, inner_pts, z0, wtop)
    else:
        cuboids = []
        if include_floor:
            cuboids.append((0, 0, 0, ow, od, floor_thickness))
        cuboids.append((0, 0, z0, ow, wall, wtop))              # 手前
        cuboids.append((0, od - wall, z0, ow, od, wtop))        # 奥
        cuboids.append((0, 0, z0, wall, od, wtop))              # 左
        cuboids.append((ow - wall, 0, z0, ow, od, wtop))        # 右
        for c in cuboids:
            triangles += cuboid_triangles(*c)

    # 内部の仕切り壁(常に直方体、角丸は付けない)
    dtop = z0 + divider_height
    for d in dividers:
        x0 = d["x"] + wall
        y0 = d["y"] + wall
        x1 = x0 + d["w"]
        y1 = y0 + d["h"]
        triangles += cuboid_triangles(x0, y0, z0, x1, y1, dtop)

    return write_ascii_stl(triangles)


# =========================================================
#  HTTPハンドラ
# =========================================================

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            try:
                with open(HTML_PATH, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except FileNotFoundError:
                self.send_error(404, "index.html が見つかりません")
        elif path == "/robots.txt":
            body = b"User-agent: *\nAllow: /\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def do_HEAD(self):
        path = urlparse(self.path).path
        self.send_response(200 if path in ("/", "/index.html", "/robots.txt") else 404)
        self.end_headers()

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"error": "リクエストの形式が正しくありません"}, 400)
            return

        if path == "/api/preview":
            try:
                layout = compute_layout(data)
                self._send_json(layout)
            except Exception as e:
                self._send_json({"error": str(e)}, 400)
            return

        if path == "/api/generate":
            try:
                layout = compute_layout(data)
                output_format = data.get("outputFormat", "stl")
            except Exception as e:
                self._send_json({"error": str(e)}, 400)
                return

            if output_format == "stl":
                try:
                    stl_options = {
                        "box_height": data.get("boxHeight"),
                        "divider_height": data.get("dividerHeight"),
                        "include_floor": data.get("includeFloor", True),
                        "corner_radius": data.get("cornerRadius", 0),
                    }
                    body_text = build_stl(layout, stl_options)
                except Exception as e:
                    self._send_json({"error": str(e)}, 400)
                    return
                body = body_text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "model/stl")
                self.send_header("Content-Disposition", 'attachment; filename="box_divider.stl"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            # output_format == "gcode"
            try:
                gcode_options = {
                    "corner_radius": data.get("cornerRadius", 0),
                    "z_cut": data.get("zCut", 1.0),
                    "feed": data.get("feed", 800),
                    "box_height": data.get("boxHeight"),
                    "divider_height": data.get("dividerHeight"),
                }
                gcode = build_gcode(layout, gcode_options)
            except Exception as e:
                self._send_json({"error": str(e)}, 400)
                return
            body = gcode.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="box_divider.gcode"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_error(404)


def find_free_port(start=LOCAL_PORT):
    port = start
    while port < start + 50:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
        port += 1
    return start


def main():
    if IS_CLOUD:
        port = int(os.environ.get("PORT", LOCAL_PORT))
        host = "0.0.0.0"
    else:
        port = find_free_port(LOCAL_PORT)
        host = "127.0.0.1"

    server = http.server.ThreadingHTTPServer((host, port), Handler)

    if IS_CLOUD:
        print("箱ディバイダー ジェネレーターを起動しました(クラウド環境、ポート %d で待受中)" % port)
    else:
        url = "http://127.0.0.1:%d/" % port
        print("箱ディバイダー ジェネレーターを起動しました: %s" % url)
        print("終了するにはこのウィンドウを閉じるか Ctrl+C を押してください。")
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
