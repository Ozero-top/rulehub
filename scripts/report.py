#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rulehub 更新报告生成器

对比本次构建产物 dist/ 与 HEAD 中已提交的 dist/，统计每个规则集新增、删除的规则，
生成适合作为 GitHub Release 正文的摘要（--out）和完整差异报告（--asset）。
"""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
CST = timezone(timedelta(hours=8))

MAX_BODY_CHARS = 100_000
FALLBACK_PREVIEW = 20

KIND_ORDER = ["DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR", "IP-CIDR6"]


def git_show(path):
    """读取 HEAD 中指定文件的文本；文件不存在时返回 None。"""
    proc = subprocess.run(
        ["git", "show", f"HEAD:{path}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        return None
    return proc.stdout


def rule_lines(text):
    """提取规则行（去掉注释、空行），排序去重。"""
    if not text:
        return []
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return sorted(set(lines))


def kind_of(line):
    if "," in line:
        return line.split(",", 1)[0].strip() or "OTHER"
    return "IP-CIDR6" if ":" in line else "IP-CIDR"


def kind_summary(lines):
    counter = Counter(kind_of(line) for line in lines)
    ordered = [k for k in KIND_ORDER if k in counter]
    ordered += sorted(k for k in counter if k not in KIND_ORDER)
    return " / ".join(f"{k} {counter[k]}" for k in ordered)


def short_sha(sha):
    return sha[:7] if sha else "—"


def load_upstream_names():
    names = {}
    try:
        conf = yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8")) or {}
        for key, info in (conf.get("upstreams") or {}).items():
            repo = str(info.get("repo", "")).strip()
            repo = repo.removesuffix(".git")
            repo = repo.replace("https://github.com/", "").replace("http://github.com/", "")
            names[key] = repo or key
    except Exception:  # noqa: BLE001
        pass
    return names


def collect_changes(old_manifest, new_manifest):
    old_sets = old_manifest.get("sets") or {}
    new_sets = new_manifest.get("sets") or {}
    names = load_upstream_names()

    changes = []
    for name, new_entry in new_sets.items():
        old_entry = old_sets.get(name) or {}
        new_path = new_entry.get("file") or f"dist/{new_entry.get('slug', name)}.list"
        new_file = ROOT / new_path
        new_text = new_file.read_text(encoding="utf-8") if new_file.exists() else ""
        new_lines = rule_lines(new_text)

        old_path = old_entry.get("file") or new_path
        old_lines = rule_lines(git_show(old_path))

        added = sorted(set(new_lines) - set(old_lines))
        removed = sorted(set(old_lines) - set(new_lines))
        if not added and not removed:
            continue

        changes.append(
            {
                "name": name,
                "slug": new_entry.get("slug", ""),
                "file": new_path,
                "old_count": len(old_lines),
                "new_count": len(new_lines),
                "added": added,
                "removed": removed,
                "removed_set": False,
                "source_changed": sorted(
                    set(new_entry.get("sources") or []) - set(old_entry.get("sources") or [])
                ),
            }
        )

    for name, old_entry in old_sets.items():
        if name in new_sets:
            continue
        old_path = old_entry.get("file") or f"dist/{old_entry.get('slug', name)}.list"
        old_lines = rule_lines(git_show(old_path))
        changes.append(
            {
                "name": name,
                "slug": old_entry.get("slug", ""),
                "file": old_path,
                "old_count": len(old_lines),
                "new_count": 0,
                "added": [],
                "removed": old_lines,
                "removed_set": True,
                "source_changed": [],
            }
        )

    old_up = old_manifest.get("upstreams") or {}
    new_up = new_manifest.get("upstreams") or {}
    upstream_changes = []
    for key in sorted(set(old_up) | set(new_up)):
        old_sha, new_sha = old_up.get(key), new_up.get(key)
        if old_sha != new_sha:
            upstream_changes.append((names.get(key, key), old_sha, new_sha))

    return changes, upstream_changes


def render(changes, upstream_changes, now, preview_limit=None, budget=None):
    out = []
    used = 0

    def add(text):
        nonlocal used
        out.append(text)
        used += len(text) + 1

    total_added = sum(len(c["added"]) for c in changes)
    total_removed = sum(len(c["removed"]) for c in changes)
    truncated = False

    add("# rulehub 规则更新报告\n")
    add(f"- 生成时间：{now.strftime('%Y-%m-%d %H:%M')}（北京时间）")
    add("- 对比基线：上次已提交版本（`HEAD`） → 本次构建")
    add(
        f"- 共更新 **{len(changes)}** 个规则集：新增 **{total_added}** 条，删除 **{total_removed}** 条\n"
    )

    if upstream_changes:
        add("## 上游提交变化\n")
        add("| 上游 | 变更前 | 变更后 |")
        add("|---|---|---|")
        for repo, old_sha, new_sha in upstream_changes:
            add(f"| {repo} | `{short_sha(old_sha)}` | `{short_sha(new_sha)}` |")
        add("")
    else:
        add("上游提交未变化（仅规则内容可能因归一化 / 去重而变动）\n")

    add("## 变更概览\n")
    add("| 规则集 | 文件 | 变更前 | 变更后 | 新增 | 删除 |")
    add("|---|---|---:|---:|---:|---:|")
    for c in changes:
        delta = c["new_count"] - c["old_count"]
        delta_text = f"{delta:+d}" if delta else "0"
        name = f"{c['name']}（已移除）" if c["removed_set"] else c["name"]
        add(
            f"| {name} | `{c['file']}` | {c['old_count']:,} | {c['new_count']:,}（{delta_text}）"
            f" | +{len(c['added'])} | -{len(c['removed'])} |"
        )
    add("")

    for c in changes:
        if budget is not None and used > budget:
            truncated = True
            break

        delta = c["new_count"] - c["old_count"]
        delta_text = f"{delta:+d}" if delta else "0"
        add(f"## {c['name']}\n")
        add(f"- 文件：`{c['file']}`")
        if c["removed_set"]:
            add("- 状态：该规则集已从 `sources.yaml` 移除")
        else:
            add(f"- 规则数：{c['old_count']:,} → {c['new_count']:,}（{delta_text}）")
        if c["source_changed"]:
            add("- 新增来源：" + "、".join(f"`{s}`" for s in c["source_changed"]))
        if c["added"]:
            add(f"- 新增 **{len(c['added'])}** 条：{kind_summary(c['added'])}")
        else:
            add("- 新增 **0** 条")
        if c["removed"]:
            add(f"- 删除 **{len(c['removed'])}** 条：{kind_summary(c['removed'])}")
        else:
            add("- 删除 **0** 条")

        for label, lines, sign in (("新增", c["added"], "+"), ("删除", c["removed"], "-")):
            if not lines:
                continue
            shown = lines
            if preview_limit is not None and len(lines) > preview_limit:
                shown = lines[:preview_limit]
                truncated = True
                add(f"\n### {label}（仅展示前 {preview_limit} 条，共 {len(lines)} 条）\n")
            else:
                add(f"\n### {label}（{len(lines)} 条）\n")
            add("```diff")
            for line in shown:
                add(f"{sign} {line}")
            if preview_limit is not None and len(lines) > preview_limit:
                add(f"... 其余 {len(lines) - preview_limit} 条见完整差异附件")
            add("```\n")

        if budget is not None and used > budget:
            truncated = True
            break

    if preview_limit is not None and truncated:
        add(
            "\n> 报告过长，以上仅展示摘要与部分明细；"
            "**完整差异**（全部新增 / 删除规则）见本 Release 附件 `rulehub-diff-*.md`。\n"
        )

    return "\n".join(out) + "\n"


def write_github_output(changed):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"changed={'true' if changed else 'false'}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="Release 正文输出路径")
    ap.add_argument("--asset", required=True, help="完整差异报告输出路径")
    args = ap.parse_args()

    new_manifest_path = DIST / "manifest.json"
    if not new_manifest_path.exists():
        raise SystemExit("未找到 dist/manifest.json，请先运行 scripts/build.py")
    new_manifest = json.loads(new_manifest_path.read_text(encoding="utf-8"))

    old_text = git_show("dist/manifest.json")
    old_manifest = json.loads(old_text) if old_text else {}

    changes, upstream_changes = collect_changes(old_manifest, new_manifest)
    now = datetime.now(CST)
    changed = bool(changes)

    out_path = Path(args.out)
    asset_path = Path(args.asset)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    asset_path.parent.mkdir(parents=True, exist_ok=True)

    if changed:
        full_report = render(changes, upstream_changes, now)
        if len(full_report) <= MAX_BODY_CHARS:
            body = full_report
        else:
            body = render(
                changes,
                upstream_changes,
                now,
                preview_limit=FALLBACK_PREVIEW,
                budget=MAX_BODY_CHARS,
            )
        asset_path.write_text(full_report, encoding="utf-8")
        out_path.write_text(body, encoding="utf-8")

        total_added = sum(len(c["added"]) for c in changes)
        total_removed = sum(len(c["removed"]) for c in changes)
        print(
            f"规则有变化：{len(changes)} 个规则集，新增 {total_added} 条，删除 {total_removed} 条"
        )
        print(f"Release 正文 {len(body)} 字符 -> {out_path}")
        print(f"完整差异 {len(full_report)} 字符 -> {asset_path}")
    else:
        out_path.write_text("", encoding="utf-8")
        asset_path.write_text("", encoding="utf-8")
        print("规则无新增或删除，不发布 Release")

    write_github_output(changed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
