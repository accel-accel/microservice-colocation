#!/usr/bin/env python3
"""Presentation figures from the archived CloudLab pilot; never contacts nodes."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import cluster

CASES = [('BrowseProductUser', '浏览商品'), ('ViewCartUser', '查看购物车'),
         ('CheckoutUser', '结账')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summary', type=Path,
                        default=ROOT / 'evidence/2026-11-24-pilot/summary-all.csv')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    rows = list(csv.DictReader(args.summary.open()))
    cells = {}
    for row in rows:
        key = row['placement'], row['class'], int(row['delay_ms'])
        if key in cells:
            raise ValueError('This presentation expects single-run pilot cells; repeated runs need uncertainty figures')
        if int(row['N']) <= 0 or int(row['fail']) != 0:
            raise ValueError('Expected nonempty, zero-failure archived pilot cells')
        cells[key] = row
    out = args.output
    if out:
        out.mkdir(parents=True, exist_ok=False)
    else:
        out = cluster.result_dir('presentation')
    os.environ.setdefault('MPLCONFIGDIR', str(ROOT / '.state/matplotlib'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from matplotlib.ticker import MaxNLocator
    from matplotlib import font_manager
    font_path = Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')
    if not font_path.exists():
        raise ValueError('Install a CJK font and configure font_path to render Chinese labels')
    font_manager.fontManager.addfont(str(font_path))
    family = font_manager.FontProperties(fname=font_path).get_name()
    plt.rcParams.update({'font.family': family, 'font.size': 12,
                         'axes.unicode_minus': False, 'pdf.fonttype': 42,
                         'savefig.facecolor': 'white'})
    slate, teal = '#8A98A8', '#087F78'
    ink, muted, grid = '#15283A', '#596B7C', '#E5EAF0'

    def style(ax):
        ax.set_axisbelow(True)
        ax.grid(axis='x', color=grid, linewidth=.8)
        for side in ('top', 'right', 'left'):
            ax.spines[side].set_visible(False)
        ax.spines['bottom'].set_color(grid)
        ax.tick_params(length=0, colors=muted)

    def save(fig, name):
        fig.savefig(out / (name + '.png'), dpi=220)
        fig.savefig(out / (name + '.pdf'))
        plt.close(fig)

    # Same added RTT, same physical cluster: directly compare placement outcomes.
    fig, ax = plt.subplots(figsize=(12.8, 6.4))
    fig.subplots_adjust(left=.255, right=.79, bottom=.20, top=.76)
    fig.text(.045, .94, '协同放置后，业务请求快了多少？', fontsize=23, weight='bold', color=ink)
    fig.text(.045, .875, '相同条件：额外跨节点 RTT = 10 ms  ·  平均响应时间越低越好', color=muted, fontsize=13)
    fig.legend(handles=[Patch(facecolor=slate, label='分散放置 spread'),
                        Patch(facecolor=teal, label='协同放置 colocate')],
               loc='upper left', bbox_to_anchor=(.25, .83), ncol=2, frameon=False, fontsize=12)
    labels, records = [], []
    for y, (cls, title) in enumerate(CASES):
        spread = cells['spread', cls, 10]
        co = cells['colocate', cls, 10]
        a, b = float(spread['avg_ms']), float(co['avg_ms'])
        pct = (a - b) / a * 100
        ax.barh(y - .17, a, height=.28, color=slate)
        ax.barh(y + .17, b, height=.28, color=teal)
        ax.text(a + 6, y - .17, f'{a:.1f}', va='center', color=ink, fontsize=12)
        ax.text(b + 6, y + .17, f'{b:.1f}', va='center', color=teal, fontsize=12, weight='bold')
        labels.append(f'{title}\n跨节点 RPC：{spread["cross_rpc"]} → {co["cross_rpc"]}')
        ax.text(1.055, y - .04, f'↓ {pct:.1f}%', transform=ax.get_yaxis_transform(),
                va='center', color=teal, fontsize=23, weight='bold')
        ax.text(1.055, y + .25, '平均延迟降低', transform=ax.get_yaxis_transform(),
                va='center', color=muted, fontsize=10)
        records.append({'behaviour': cls, 'extra_rtt_ms': 10,
                        'spread_mean_ms': a, 'colocate_mean_ms': b,
                        'reduction_pct': pct, 'spread_N': int(spread['N']),
                        'colocate_N': int(co['N']), 'spread_cross_rpc': int(spread['cross_rpc']),
                        'colocate_cross_rpc': int(co['cross_rpc'])})
    ax.set_yticks(range(3), labels, fontsize=12)
    ax.tick_params(axis='y', pad=16)
    ax.set_ylim(2.55, -.65)
    ax.set_xlim(0, 465)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
    ax.set_xlabel('平均响应时间（ms）', labelpad=10, color=muted)
    style(ax)
    fig.text(.045, .072, 'CloudLab pilot：2 个物理 worker；每组合 1 次短测，1 用户、5 秒预热、20 秒采样。',
             fontsize=10, color=muted)
    fig.text(.045, .035, '降幅 =（spread − colocate）/ spread；图中展示平均值，不表示 P95 或置信区间。',
             fontsize=10, color=muted)
    save(fig, 'placement_comparison_10ms')
    with (out / 'placement_comparison_10ms.csv').open('w') as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)

    # Dose comparison replaces the scatter fit with familiar business categories.
    fig, ax = plt.subplots(figsize=(12.8, 6.4))
    fig.subplots_adjust(left=.10, right=.97, bottom=.26, top=.76)
    fig.text(.045, .94, '网络延迟如何放大业务耗时', fontsize=23, weight='bold', color=ink)
    fig.text(.045, .875, '固定 spread 放置方案，直接比较 0 / 5 / 10 ms 额外 RTT', fontsize=13, color=muted)
    colors = {0: '#ABB5C1', 5: '#E7AD4C', 10: '#D66B43'}
    for offset, delay in enumerate((0, 5, 10)):
        x = [i * 1.7 + (offset - 1) * .37 for i in range(3)]
        values = [float(cells['spread', cls, delay]['avg_ms']) for cls, _ in CASES]
        bars = ax.bar(x, values, width=.31, color=colors[delay], label=f'+{delay} ms RTT')
        ax.bar_label(bars, labels=[f'{value:.1f}' for value in values], padding=6, fontsize=12, color=ink)
    ax.set_xticks([i * 1.7 for i in range(3)],
                  [f'{title}\n跨节点 RPC：{cells["spread", cls, 0]["cross_rpc"]}' for cls, title in CASES])
    ax.set_ylabel('平均响应时间（ms）', labelpad=14, color=muted)
    ax.set_ylim(0, 465)
    style(ax)
    ax.grid(axis='x', visible=False)
    ax.grid(axis='y', color=grid, linewidth=.8)
    ax.legend(loc='upper left', bbox_to_anchor=(0, 1.17), ncol=3, frameon=False)
    fig.text(.045, .07, 'CloudLab pilot；每个组合仅 1 次短测，1 用户、5 秒预热、20 秒采样；柱为平均值。',
             fontsize=10, color=muted)
    fig.text(.045, .033, '用于展示短测中的变化趋势；尚未完成多次重复实验。', fontsize=10, color=muted)
    save(fig, 'network_delay_comparison')
    (out / 'source.json').write_text(json.dumps({
        'source_csv': str(args.summary), 'sha256': hashlib.sha256(args.summary.read_bytes()).hexdigest(),
        'scope': 'Archived CloudLab pilot only; no new workload or remote commands executed',
        'runs_in_source': len(rows), 'uncertainty': 'One run per cell; no confidence intervals inferred'
    }, indent=2) + '\n')
    print(out)


if __name__ == '__main__':
    main()
