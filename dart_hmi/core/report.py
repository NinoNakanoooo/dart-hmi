"""离线标定报告：把标定点、拟合结果与分组统计渲染成一份自包含 HTML。

为什么不用 matplotlib / jinja2
------------------------------
报告要能在没有 Python、没有网络的电脑上直接双击打开（赛场裁判席、队内复盘）。
所以输出是单文件 HTML + 内联 SVG：不依赖任何外部资源，也不会因为库版本变化而
改变排版。SVG 由本模块直接生成，图表样式与应用暗色主题保持一致。
"""
from __future__ import annotations

import html
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

from .calibration import CalibPoint, FitResult

# ------------------------------------------------------------------ 设计常量
BG = "#0d1319"
PANEL = "#141c26"
BORDER = "#22303f"
TEXT = "#d8e2ee"
DIM = "#8a9bb0"
FAINT = "#5b6b7d"
ACCENT = "#12b5cb"
OK = "#22c55e"
WARN = "#f5a623"
DANGER = "#e5484d"
FONT = ("-apple-system,'Segoe UI','Microsoft YaHei UI',sans-serif")
MONO = "'Cascadia Mono','Consolas',monospace"


@dataclass
class GroupStat:
    distance_m: float
    n: int
    tension_mean: float
    mean_x_mm: float
    mean_y_mm: float
    radial_mean_mm: float
    sigma_mm: float
    max_radius_mm: float
    all_within: bool

    @property
    def label(self) -> str:
        return f"{self.distance_m:.1f} m"


def group_stats(points: list[CalibPoint], threshold_mm: float) -> list[GroupStat]:
    """按距离聚合：同距离的点应该只有机构随机散布，没有系统性偏差。"""
    buckets: dict[float, list[CalibPoint]] = {}
    for p in points:
        if p.distance_m > 0 and p.tension_kg > 0:
            buckets.setdefault(round(p.distance_m, 1), []).append(p)

    out: list[GroupStat] = []
    for dist in sorted(buckets):
        pts = buckets[dist]
        xs = [p.off_x_mm for p in pts]
        ys = [p.off_y_mm for p in pts]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        radii = [p.radius_mm for p in pts]
        # 绕组内质心的均方根半径：这是散布，不是相对靶心的偏移
        spread = [math.hypot(x - mx, y - my) for x, y in zip(xs, ys)]
        sigma = math.sqrt(sum(s * s for s in spread) / len(spread))
        out.append(GroupStat(
            distance_m=dist,
            n=len(pts),
            tension_mean=statistics.fmean([p.tension_kg for p in pts]),
            mean_x_mm=mx,
            mean_y_mm=my,
            radial_mean_mm=statistics.fmean(radii),
            sigma_mm=sigma,
            max_radius_mm=max(radii),
            all_within=max(radii) <= threshold_mm,
        ))
    return out


@dataclass
class Quality:
    score: int
    grade: str
    color: str
    coverage: float

    @property
    def comment(self) -> str:
        return {
            "A": "拟合优秀，可直接下发",
            "B": "可用，建议补 1–2 个远距离点",
            "C": "勉强可用，检查机械重复性",
            "D": "不建议下发，先排查数据",
        }.get(self.grade, "")


def quality_of(fit_res: FitResult | None, points: list[CalibPoint], threshold_mm: float) -> Quality:
    """把统计量压成一个 0–100 分，方便赛场上快速判断能不能写 Flash。"""
    if fit_res is None or not points:
        return Quality(0, "D", DANGER, 0.0)
    r2_score = max(0.0, min(1.0, fit_res.r2)) * 100.0
    resid_score = max(0.0, 100.0 - fit_res.rmse / 0.5 * 100.0)
    within = sum(1 for p in points if p.radius_mm <= threshold_mm)
    coverage = within / len(points)
    score = round(0.45 * r2_score + 0.35 * resid_score + 0.20 * coverage * 100.0)
    grade = "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D"
    color = {"A": OK, "B": ACCENT, "C": WARN, "D": DANGER}[grade]
    return Quality(score, grade, color, coverage)


# --------------------------------------------------------------------- SVG
def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi - lo < 1e-9:
        return [lo]
    raw = (hi - lo) / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw:
            break
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 0.5:
        ticks.append(round(v, 6))
        v += step
    return ticks


def _chart(points: list[CalibPoint], fit_res: FitResult | None, threshold_mm: float,
           width: int = 720, height: int = 340) -> str:
    """拉力-距离散点 + 拟合曲线 + 残差垂线；点色表示是否落在命中阈值内。"""
    L, R, T, B = 58, 18, 16, 42
    iw, ih = width - L - R, height - T - B

    ds = [p.distance_m for p in points] or [10.0, 30.0]
    ts = [p.tension_kg for p in points] or [20.0, 40.0]
    x0, x1 = min(ds) - 1.2, max(ds) + 1.2
    y0, y1 = min(ts) - 2.5, max(ts) + 2.5
    y0 = max(0.0, y0)
    if y1 - y0 < 1e-6:
        y1 = y0 + 1.0
    x0 = max(0.0, x0)

    def sx(x: float) -> float:
        return L + (x - x0) / (x1 - x0) * iw

    def sy(y: float) -> float:
        return T + ih - (y - y0) / (y1 - y0) * ih

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="拉力-距离拟合图" xmlns="http://www.w3.org/2000/svg">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{PANEL}" rx="10"/>',
    ]

    for gx in _nice_ticks(x0, x1, 6):
        if not (x0 <= gx <= x1):
            continue
        X = sx(gx)
        parts.append(f'<line x1="{X:.1f}" y1="{T}" x2="{X:.1f}" y2="{T + ih}" stroke="{BORDER}" stroke-width="1"/>')
        parts.append(f'<text x="{X:.1f}" y="{T + ih + 18}" fill="{FAINT}" font-size="11" '
                     f'font-family="{MONO}" text-anchor="middle">{gx:g}</text>')
    for gy in _nice_ticks(y0, y1, 5):
        if not (y0 <= gy <= y1):
            continue
        Y = sy(gy)
        parts.append(f'<line x1="{L}" y1="{Y:.1f}" x2="{L + iw}" y2="{Y:.1f}" stroke="{BORDER}" stroke-width="1"/>')
        parts.append(f'<text x="{L - 8}" y="{Y + 3.5:.1f}" fill="{FAINT}" font-size="11" '
                     f'font-family="{MONO}" text-anchor="end">{gy:g}</text>')

    parts.append(f'<text x="{L + iw / 2:.0f}" y="{height - 8}" fill="{DIM}" font-size="11" '
                 f'text-anchor="middle">距离 / m</text>')
    parts.append(f'<text transform="translate(14,{T + ih / 2:.0f}) rotate(-90)" fill="{DIM}" '
                 f'font-size="11" text-anchor="middle">设定拉力 / kg</text>')

    # 拟合曲线
    if fit_res is not None and len(points) >= 2:
        xs = [x0 + (x1 - x0) * i / 59 for i in range(60)]
        pts = " ".join(f"{sx(x):.1f},{sy(fit_res.predict(x)):.1f}" for x in xs)
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{OK}" stroke-width="2.2" '
                     f'stroke-linecap="round"/>')

    # 散点 + 残差垂线
    for p in points:
        X, Y = sx(p.distance_m), sy(p.tension_kg)
        ok = p.radius_mm <= threshold_mm
        color = OK if ok else DANGER
        if fit_res is not None:
            yf = sy(fit_res.predict(p.distance_m))
            parts.append(f'<line x1="{X:.1f}" y1="{Y:.1f}" x2="{X:.1f}" y2="{yf:.1f}" '
                         f'stroke="{WARN}" stroke-width="1" stroke-dasharray="2 3" opacity="0.75"/>')
        parts.append(f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="5" fill="{color}" '
                     f'stroke="{BG}" stroke-width="1.4"/>')

    parts.append("</svg>")
    return "".join(parts)


def _residual_chart(points: list[CalibPoint], fit_res: FitResult | None,
                    width: int = 720, height: int = 220) -> str:
    """残差图：横轴距离，纵轴残差（kg），零线 + ±2σ 带。"""
    L, R, T, B = 58, 18, 14, 38
    iw, ih = width - L - R, height - T - B
    resid = list(fit_res.residuals) if fit_res else [0.0] * len(points)
    ds = [p.distance_m for p in points] or [10.0, 30.0]
    x0, x1 = min(ds) - 1.2, max(ds) + 1.2
    lim = max(0.05, max((abs(r) for r in resid), default=0.0) * 1.25)
    y0, y1 = -lim, lim

    def sx(x: float) -> float:
        return L + (x - x0) / max(1e-9, x1 - x0) * iw

    def sy(y: float) -> float:
        return T + ih - (y - y0) / (y1 - y0) * ih

    sigma = (sum(r * r for r in resid) / len(resid)) ** 0.5 if resid else 0.0
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="拟合残差图" xmlns="http://www.w3.org/2000/svg">',
        f'<rect width="{width}" height="{height}" fill="{PANEL}" rx="10"/>',
    ]
    if sigma > 0:
        parts.append(f'<rect x="{L}" y="{sy(2 * sigma):.1f}" width="{iw}" '
                     f'height="{max(1.0, sy(-2 * sigma) - sy(2 * sigma)):.1f}" fill="{ACCENT}" opacity="0.07"/>')
    parts.append(f'<line x1="{L}" y1="{sy(0):.1f}" x2="{L + iw}" y2="{sy(0):.1f}" '
                 f'stroke="{BORDER}" stroke-width="1.4"/>')
    parts.append(f'<text x="{L - 8}" y="{sy(0) + 4:.1f}" fill="{FAINT}" font-size="11" '
                 f'font-family="{MONO}" text-anchor="end">0</text>')
    for r, p in zip(resid, points):
        X, Y = sx(p.distance_m), sy(r)
        color = OK if abs(r) <= 2 * sigma else WARN
        parts.append(f'<line x1="{X:.1f}" y1="{sy(0):.1f}" x2="{X:.1f}" y2="{Y:.1f}" '
                     f'stroke="{color}" stroke-width="2"/>')
        parts.append(f'<circle cx="{X:.1f}" cy="{Y:.1f}" r="3.4" fill="{color}"/>')
    parts.append(f'<text x="{L + iw / 2:.0f}" y="{height - 8}" fill="{DIM}" font-size="11" '
                 f'text-anchor="middle">距离 / m　（阴影带 = ±2σ，σ = {sigma:.3f} kg）</text>')
    parts.append("</svg>")
    return "".join(parts)


# --------------------------------------------------------------------- HTML
def _kpi(label: str, value: str, sub: str, color: str) -> str:
    return (
        f'<div class="kpi"><div class="kpi-l">{html.escape(label)}</div>'
        f'<div class="kpi-v" style="color:{color}">{html.escape(value)}</div>'
        f'<div class="kpi-s">{html.escape(sub)}</div></div>'
    )


def _suggestions(points: list[CalibPoint], fit_res: FitResult | None,
                 groups: list[GroupStat], q: Quality, threshold_mm: float) -> list[str]:
    tips: list[str] = []
    if len(points) < 4:
        tips.append(f"标定点只有 {len(points)} 个，建议至少 5 个并覆盖 16 m 与 25.6 m 两档。")
    if fit_res is None:
        tips.append("尚未执行拟合：先运行最小二乘，再评估是否下发。")
        return tips
    if fit_res.r2 < 0.98:
        tips.append(f"R² = {fit_res.r2:.4f} 偏低，建议改用二次拟合，或检查同距离拉力是否波动。")
    if fit_res.rmse > 0.3:
        tips.append(f"RMSE {fit_res.rmse:.3f} kg 偏大：优先复查机械重复性（撒放一致性、弓片温度）。")
    bad_groups = [g for g in groups if not g.all_within]
    if bad_groups:
        names = "、".join(g.label for g in bad_groups)
        tips.append(f"{names} 存在超出 {threshold_mm:.0f} mm 命中阈值的落点，先排查该距离的装配与风况。")
    if groups:
        worst = max(groups, key=lambda g: g.sigma_mm)
        if worst.n >= 3 and worst.sigma_mm > threshold_mm * 0.35:
            tips.append(f"{worst.label} 组内散布 σ = {worst.sigma_mm:.1f} mm 偏大，"
                        f"同距离多发落点离散，说明机构一致性不足。")
    if q.grade in ("A", "B") and not tips:
        tips.append("数据质量良好：可以下发标定表并存入 Flash，随后做 4 发一组验收。")
    return tips


def calibration_report_html(
    points: list[CalibPoint],
    fit_res: FitResult | None,
    *,
    threshold_mm: float = 60.0,
    robot: str = "",
    operator: str = "",
    note: str = "",
    generated: float | None = None,
    app_version: str = "1.1.0",
) -> str:
    """生成完整报告 HTML 文本。所有用户输入都经过 html.escape。"""
    ts = generated if generated is not None else time.time()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    groups = group_stats(points, threshold_mm)
    q = quality_of(fit_res, points, threshold_mm)
    n = len(points)
    dists = [p.distance_m for p in points]
    dist_txt = f"{min(dists):.1f} – {max(dists):.1f} m" if dists else "--"
    formula = fit_res.describe() if fit_res else "未拟合"
    r2_txt = f"{fit_res.r2:.5f}" if fit_res else "--"
    rmse_txt = f"{fit_res.rmse:.3f} kg" if fit_res else "--"
    max_res = f"{max((abs(r) for r in fit_res.residuals), default=0.0):.3f} kg" if fit_res else "--"
    coverage_txt = f"{q.coverage * 100:.0f}%"

    kpis = "".join([
        _kpi("标定点", str(n), dist_txt, ACCENT),
        _kpi("拟合优度 R²", r2_txt, "越接近 1 越好", OK if fit_res and fit_res.r2 > 0.99 else WARN),
        _kpi("残差 RMSE", rmse_txt, f"最大 {max_res}", OK if fit_res and fit_res.rmse < 0.2 else WARN),
        _kpi("阈值内占比", coverage_txt, f"命中阈值 {threshold_mm:.0f} mm",
             OK if q.coverage >= 0.99 else WARN),
        _kpi("质量评分", f"{q.score}", f"{q.grade} 级 · {q.comment}", q.color),
    ])

    group_rows = "".join(
        f"<tr><td>{g.label}</td><td>{g.n}</td><td>{g.tension_mean:.2f}</td>"
        f"<td>{g.mean_x_mm:+.1f}</td><td>{g.mean_y_mm:+.1f}</td>"
        f"<td>{g.radial_mean_mm:.1f}</td><td>{g.sigma_mm:.1f}</td>"
        f"<td>{g.max_radius_mm:.1f}</td>"
        f'<td class="{"ok" if g.all_within else "bad"}">{"是" if g.all_within else "否"}</td></tr>'
        for g in groups
    ) or '<tr><td colspan="9" class="muted">无有效标定点</td></tr>'

    detail = sorted(points, key=lambda p: p.radius_mm, reverse=True)[:24]
    detail_rows = "".join(
        f"<tr><td>{i + 1}</td><td>{p.distance_m:.2f}</td><td>{p.tension_kg:.2f}</td>"
        f"<td>{p.off_x_mm:+.0f}</td><td>{p.off_y_mm:+.0f}</td><td>{p.radius_mm:.1f}</td>"
        f'<td class="{"ok" if p.radius_mm <= threshold_mm else "bad"}">'
        f'{"达标" if p.radius_mm <= threshold_mm else "超差"}</td>'
        f"<td class='muted'>{html.escape(p.note)}</td></tr>"
        for i, p in enumerate(detail)
    ) or '<tr><td colspan="8" class="muted">无数据</td></tr>'

    tips = _suggestions(points, fit_res, groups, q, threshold_mm)
    tips_html = "".join(f"<li>{html.escape(t)}</li>" for t in tips)

    coeffs = ""
    if fit_res:
        coeffs = (f"k = {fit_res.k:.5f} kg/m　·　b = {fit_res.b:.4f} kg　·　"
                  f"quad = {fit_res.quad:.6f} kg/m²")

    meta_bits = [f"生成时间 {stamp}"]
    if robot:
        meta_bits.append(f"机器人 {robot}")
    if operator:
        meta_bits.append(f"操作者 {operator}")
    if note:
        meta_bits.append(note)
    meta = "　·　".join(meta_bits)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>飞镖标定报告 · {html.escape(stamp)}</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: {BG}; color: {TEXT}; font-family: {FONT};
         font-size: 14px; line-height: 1.6; }}
  .wrap {{ max-width: 1080px; margin: 0 auto; padding: 28px 24px 48px; }}
  header {{ display: flex; align-items: flex-end; gap: 16px; flex-wrap: wrap;
            border-bottom: 1px solid {BORDER}; padding-bottom: 16px; }}
  h1 {{ font-size: 24px; margin: 0; letter-spacing: 1px; }}
  h1 span {{ color: {ACCENT}; }}
  .meta {{ color: {FAINT}; font-size: 12px; margin-left: auto; }}
  .kpis {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin: 20px 0; }}
  .kpi {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; padding: 12px 14px; }}
  .kpi-l {{ color: {DIM}; font-size: 12px; }}
  .kpi-v {{ font-size: 24px; font-weight: 700; font-family: {MONO}; margin: 2px 0; }}
  .kpi-s {{ color: {FAINT}; font-size: 11px; }}
  .grid {{ display: grid; grid-template-columns: 1fr; gap: 16px; }}
  .card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; padding: 14px 16px; }}
  .card h2 {{ font-size: 13px; color: {DIM}; font-weight: 600; letter-spacing: 1px;
              margin: 0 0 10px; text-transform: uppercase; }}
  .formula {{ font-family: {MONO}; font-size: 18px; color: {ACCENT}; margin: 4px 0 6px; }}
  .coeff {{ font-family: {MONO}; color: {DIM}; font-size: 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th {{ text-align: left; color: {DIM}; font-weight: 600; padding: 6px 8px;
        border-bottom: 1px solid {BORDER}; font-size: 11.5px; }}
  td {{ padding: 5px 8px; border-bottom: 1px solid #1a2532; font-family: {MONO}; }}
  td.muted, .muted {{ color: {FAINT}; font-family: inherit; }}
  .ok {{ color: {OK}; }} .bad {{ color: {DANGER}; }}
  ul.tips {{ margin: 6px 0 0; padding-left: 20px; }}
  ul.tips li {{ margin: 4px 0; color: {TEXT}; }}
  footer {{ margin-top: 24px; color: {FAINT}; font-size: 11.5px;
            border-top: 1px solid {BORDER}; padding-top: 12px; display: flex; gap: 16px; }}
  @media (max-width: 860px) {{ .kpis {{ grid-template-columns: repeat(2, 1fr); }} }}
  @media print {{ body {{ background: #fff; color: #111; }}
                  .kpi, .card {{ border-color: #ccc; background: #fafafa; }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>飞镖标定<span>报告</span></h1>
    <div class="meta">{html.escape(meta)}</div>
  </header>

  <div class="kpis">{kpis}</div>

  <div class="grid">
    <div class="card">
      <h2>拟合结果</h2>
      <div class="formula">{html.escape(formula)}</div>
      <div class="coeff">{html.escape(coeffs) or "—"}</div>
    </div>

    <div class="card">
      <h2>拉力 - 距离拟合（虚线 = 残差）</h2>
      {_chart(points, fit_res, threshold_mm)}
    </div>

    <div class="card">
      <h2>残差分布</h2>
      {_residual_chart(points, fit_res)}
    </div>

    <div class="card">
      <h2>分组统计（组内 σ = 绕质心散布）</h2>
      <table>
        <thead><tr><th>距离</th><th>发数</th><th>平均拉力 kg</th><th>平均 X mm</th>
        <th>平均 Y mm</th><th>平均半径 mm</th><th>组内 σ mm</th><th>最大半径 mm</th><th>全达标</th></tr></thead>
        <tbody>{group_rows}</tbody>
      </table>
    </div>

    <div class="card">
      <h2>标定点明细（按偏差从大到小）</h2>
      <table>
        <thead><tr><th>#</th><th>距离 m</th><th>拉力 kg</th><th>X mm</th>
        <th>Y mm</th><th>半径 mm</th><th>判定</th><th>备注</th></tr></thead>
        <tbody>{detail_rows}</tbody>
      </table>
    </div>

    <div class="card">
      <h2>结论与建议</h2>
      <ul class="tips">{tips_html}</ul>
    </div>
  </div>

  <footer>
    <span>DART HMI v{html.escape(app_version)}</span>
    <span>协议 v1 · AA55 + CRC16/CCITT-FALSE</span>
    <span>质量评分 = 0.45·R² + 0.35·残差 + 0.20·达标率</span>
  </footer>
</div>
</body>
</html>
"""


def write_calibration_report(path: str | Path, points: list[CalibPoint],
                             fit_res: FitResult | None, **kwargs) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(calibration_report_html(points, fit_res, **kwargs), encoding="utf-8")
    return path
