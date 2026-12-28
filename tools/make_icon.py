"""生成飞镖风格应用图标：dart_hmi/assets/dart_hmi.ico（多尺寸，PNG 压缩）。"""
import os
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "dart_hmi" / "assets"
OUT_ICO = OUT_DIR / "dart_hmi.ico"
OUT_PNG = OUT_DIR / "dart_hmi_preview.png"

D = QPointF(0.7071, -0.7071)      # 镖身轴向：右上
N = QPointF(0.7071, 0.7071)       # 法向


def draw(p: QPainter, S: int) -> None:
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    # 底板
    m = S * 0.025
    rect = QRectF(m, m, S - 2 * m, S - 2 * m)
    path = QPainterPath()
    path.addRoundedRect(rect, S * 0.22, S * 0.22)
    grad = QLinearGradient(0, 0, S, S)
    grad.setColorAt(0.0, QColor("#1a2a38"))
    grad.setColorAt(0.55, QColor("#101a24"))
    grad.setColorAt(1.0, QColor("#080e14"))
    p.fillPath(path, QBrush(grad))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(43, 66, 90, 220), max(1.0, S * 0.014)))
    p.drawPath(path)

    # 靶环（小尺寸省略，保证 16px 可读）
    if S >= 32:
        c = QPointF(S * 0.735, S * 0.265)
        for r, alpha, w in ((0.300, 45, 0.016), (0.200, 78, 0.018), (0.112, 125, 0.020)):
            p.setPen(QPen(QColor(18, 181, 203, alpha), max(1.2, S * w)))
            p.drawEllipse(c, S * r, S * r)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(229, 72, 77, 210))
        p.drawEllipse(c, S * 0.032, S * 0.032)

    tail = QPointF(S * 0.165, S * 0.835)

    def at(a: float, b: float) -> QPointF:
        """a 沿镖轴、b 沿法向，单位为一个图标边长。"""
        return QPointF(tail.x() + D.x() * a * S + N.x() * b * S,
                       tail.y() + D.y() * a * S + N.y() * b * S)

    # 尾翼（红 / 青双色，RM 风格）
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#e5484d"))
    p.drawPolygon(QPolygonF([at(0.015, 0.0), at(0.205, 0.165), at(0.270, 0.035), at(0.105, 0.0)]))
    p.setBrush(QColor("#12b5cb"))
    p.drawPolygon(QPolygonF([at(0.015, 0.0), at(0.205, -0.165), at(0.270, -0.035), at(0.105, 0.0)]))

    # 镖杆
    p.setPen(QPen(QColor("#d6e2ef"), max(1.7, S * 0.058), Qt.SolidLine, Qt.RoundCap))
    p.drawLine(at(0.10, 0.0), at(0.655, 0.0))

    # 镖尖
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(160, 182, 202, 235))
    p.drawPolygon(QPolygonF([at(0.615, 0.044), at(0.930, 0.0), at(0.615, -0.044)]))

    # 尾端小配重
    p.setBrush(QColor("#8fa6bd"))
    p.drawEllipse(at(0.055, 0.0), max(1.0, S * 0.030), max(1.0, S * 0.030))


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    draw(p, size)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("dart-icon-gen")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [(s, png_bytes(render(s))) for s in sizes]

    render(256).save(str(OUT_PNG), "PNG")

    header = struct.pack("<HHH", 0, 1, len(images))
    entries = b""
    body = b""
    offset = 6 + 16 * len(images)
    for size, png in images:
        w = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", w, w, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
        body += png
    OUT_ICO.write_bytes(header + entries + body)

    print(f"ico  : {OUT_ICO}  ({OUT_ICO.stat().st_size} bytes, {len(images)} sizes)")
    print(f"png  : {OUT_PNG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
