"""生成应用图标：assets/app.png + assets/app.ico（多尺寸）。

设计：深蓝渐变圆角方块 + 白色文件夹 + 三条分类色条 + 右上角四角星（一键/智能）。
纯 PIL 程序化绘制，4 倍超采样后 LANCZOS 缩放，保证 16×16 也不糊。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"
BASE = 1024
SS = 4  # 超采样倍数
W = BASE * SS

TOP = (59, 130, 246)
BOTTOM = (26, 55, 135)
WHITE = (255, 255, 255, 255)
BAR = (37, 99, 235, 235)
BAR_LIGHT = (96, 165, 250, 235)


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def build_master() -> Image.Image:
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))

    # 圆角渐变底：先画渐变，再用圆角蒙版贴上
    grad = Image.new("RGBA", (W, W))
    gd = ImageDraw.Draw(grad)
    for y in range(W):
        c = _lerp(TOP, BOTTOM, y / W)
        gd.line([(0, y), (W, y)], fill=c + (255,))
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, W - 1, W - 1], radius=int(W * 0.235), fill=255
    )
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img, "RGBA")

    # 顶部柔光，增加立体感
    glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    gdd = ImageDraw.Draw(glow)
    gdd.ellipse([-W * 0.35, -W * 0.75, W * 1.15, W * 0.45], fill=(255, 255, 255, 42))
    img.alpha_composite(Image.composite(glow, Image.new("RGBA", (W, W), (0, 0, 0, 0)), mask))

    # 文件夹：背板 + 标签
    d.rounded_rectangle(
        [W * 0.185, W * 0.268, W * 0.505, W * 0.395], radius=W * 0.030, fill=WHITE
    )
    d.rounded_rectangle(
        [W * 0.185, W * 0.335, W * 0.820, W * 0.745], radius=W * 0.050, fill=WHITE
    )
    # 文件夹正面压一层浅色，制造前后层次
    d.rounded_rectangle(
        [W * 0.205, W * 0.420, W * 0.800, W * 0.735], radius=W * 0.045,
        fill=(255, 255, 255, 255), outline=(203, 213, 225, 255), width=int(W * 0.008),
    )

    # 三条分类色条（宽窄递减，象征归档）
    bars = ((0.415, 0.590), (0.330, 0.470), (0.245, 0.350))
    for i, (w, x1) in enumerate(bars):
        y = 0.470 + i * 0.083
        d.rounded_rectangle(
            [W * 0.262, W * y, W * (0.262 + w), W * (y + 0.030)],
            radius=W * 0.015,
            fill=BAR if i % 2 == 0 else BAR_LIGHT,
        )

    # 右上角四角星
    cx, cy, r, r2 = W * 0.795, W * 0.232, W * 0.105, W * 0.030
    d.polygon(
        [
            (cx, cy - r), (cx + r2, cy - r2), (cx + r, cy),
            (cx + r2, cy + r2), (cx, cy + r), (cx - r2, cy + r2),
            (cx - r, cy), (cx - r2, cy - r2),
        ],
        fill=WHITE,
    )
    return img


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    master = build_master().resize((BASE, BASE), Image.LANCZOS)

    png = OUT / "app.png"
    master.save(png, "PNG")
    master.resize((256, 256), Image.LANCZOS).save(OUT / "app_256.png", "PNG")

    ico = OUT / "app.ico"
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    master.save(ico, format="ICO", sizes=sizes)

    print(f"png: {png} ({png.stat().st_size / 1024:.1f} KB)")
    print(f"ico: {ico} ({ico.stat().st_size / 1024:.1f} KB) 尺寸: {[s[0] for s in sizes]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
