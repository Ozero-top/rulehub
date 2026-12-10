#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
rulehub 构建脚本

拉取三个上游的规则文本 -> 归一化 -> 按 gateway-dual-v2.yaml 的规则集分类合并
-> 集合内去重（后缀包含剪枝、CIDR 合并）-> 输出 dist/*.list + 清单

用法:
    python scripts/build.py
    python scripts/build.py --base-url https://raw.githubusercontent.com/OWNER/REPO/main/dist
"""

import argparse
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
CACHE = ROOT / ".cache"
DEFAULT_BASE = "https://raw.githubusercontent.com/OWNER/REPO/main/dist"

DOMAIN_RE = re.compile(r"^[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?(\.[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?)*$")


def log(msg):
    print(msg, flush=True)


def fetch(url, retries=3, timeout=90):
    """带本地缓存的下载；失败重试，最终抛错（避免把残缺结果推上去）。"""
    CACHE.mkdir(exist_ok=True)
    key = hashlib.sha256(url.encode()).hexdigest()[:24]
    cached = CACHE / key
    if cached.exists():
        return cached.read_text(encoding="utf-8", errors="replace")

    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rulehub/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            cached.write_text(text, encoding="utf-8")
            return text
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"下载失败 {url}: {last}")


def norm_domain(value):
    v = value.strip().lower().rstrip(".")
    if v.startswith("+."):
        return "suffix", v[2:]
    if v.startswith("."):
        return "suffix", v[1:]
    return "domain", v


def add_domain_entry(bucket, typ, value):
    if not value or len(value) > 253:
        return
    if typ == "suffix":
        bucket["suffix"].add(value)
    elif DOMAIN_RE.match(value):
        bucket["domain"].add(value)


def parse_meta_yaml(text, bucket):
    """MetaCubeX geo/*.yaml：
    - geosite: payload 为域名，'+.x' 为后缀，裸域名为精确匹配
    - geoip:   payload 为 CIDR（如 1.1.8.0/24），直接并入 IP 集合
    """
    data = yaml.safe_load(text) or {}
    payload = data.get("payload") or []
    for item in payload:
        s = str(item).strip()
        if not s or s.startswith("#"):
            continue
        try:
            ipaddress.ip_network(s, strict=False)
        except ValueError:
            pass
        else:
            add_ip(bucket, s)
            continue
        typ, val = norm_domain(s)
        add_domain_entry(bucket, typ, val)


def parse_classical(text, bucket):
    """666OS mihomo/*.txt 与 liandu list/*.list：classical 文本。"""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split(",")]
        head = parts[0].upper()
        if head in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR", "IP-CIDR6") and len(parts) >= 2:
            typ, val = head, parts[1]
        else:
            # 无前缀的裸值：以 +. / . 开头视为后缀，其余按精确域名
            kind, val = norm_domain(s)
            typ = "DOMAIN-SUFFIX" if kind == "suffix" else "DOMAIN"

        if typ == "DOMAIN-KEYWORD":
            kw = val.lower().strip()
            if kw:
                bucket["keyword"].add(kw)
        elif typ in ("IP-CIDR", "IP-CIDR6"):
            add_ip(bucket, val)
        elif typ in ("DOMAIN", "DOMAIN-SUFFIX"):
            if typ == "DOMAIN-SUFFIX":
                _, v = norm_domain(val)
                add_domain_entry(bucket, "suffix", v)
            else:
                _, v = norm_domain(val)
                add_domain_entry(bucket, "domain", v)


def add_ip(bucket, value):
    v = value.strip()
    try:
        net = ipaddress.ip_network(v, strict=False)
    except ValueError:
        return
    if net.version == 4:
        bucket["ip4"].add(net)
    else:
        bucket["ip6"].add(net)


def prune_suffixes(suffixes):
    """父后缀已存在时，删除子后缀（a.b.com 被 b.com 覆盖）。"""
    kept = set()
    for s in sorted(suffixes, key=lambda d: d.count(".")):
        labels = s.split(".")
        if any(".".join(labels[i:]) in kept for i in range(1, len(labels))):
            continue
        kept.add(s)
    return kept


def prune_domains(domains, suffixes):
    """精确域名若被后缀覆盖则删除。"""
    kept = set()
    for d in domains:
        labels = d.split(".")
        if any(".".join(labels[i:]) in suffixes for i in range(0, len(labels))):
            continue
        kept.add(d)
    return kept


def dedupe_set(bucket):
    suffixes = prune_suffixes(bucket["suffix"])
    domains = prune_domains(bucket["domain"], suffixes)
    keywords = set(bucket["keyword"])

    ip4 = sorted(ipaddress.collapse_addresses(bucket["ip4"]), key=lambda n: (int(n.network_address), n.prefixlen))
    ip6 = sorted(ipaddress.collapse_addresses(bucket["ip6"]), key=lambda n: (int(n.network_address), n.prefixlen))

    return {
        "domain": sorted(domains),
        "suffix": sorted(suffixes),
        "keyword": sorted(keywords),
        "ip4": [str(n) for n in ip4],
        "ip6": [str(n) for n in ip6],
    }


def render_list(name, behavior, data, sources_text):
    lines = [
        f"# RULEHUB: {name}",
        f"# behavior: {behavior}",
        f"# generated: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"# sources: {sources_text}",
        f"# count: {sum(len(v) for v in data.values())}",
        "",
    ]
    if behavior == "ipcidr":
        # ipcidr 行为：每行一个 CIDR，不能带 IP-CIDR 前缀
        lines += data["ip4"] + data["ip6"]
    else:
        lines += [f"DOMAIN,{d}" for d in data["domain"]]
        lines += [f"DOMAIN-SUFFIX,{d}" for d in data["suffix"]]
        lines += [f"DOMAIN-KEYWORD,{k}" for k in data["keyword"]]
        lines += [f"IP-CIDR,{n}" for n in data["ip4"]]
        lines += [f"IP-CIDR6,{n}" for n in data["ip6"]]
    return "\n".join(lines) + "\n"


def write_if_changed(path, content):
    old = path.read_text(encoding="utf-8") if path.exists() else None
    if old != content:
        path.write_text(content, encoding="utf-8", newline="\n")
        return True
    return False


def upstream_commits(upstreams):
    result = {}
    for name, info in upstreams.items():
        try:
            out = subprocess.run(
                ["git", "ls-remote", info["repo"], f"refs/heads/{info['branch']}"],
                capture_output=True, text=True, timeout=60, check=True,
            ).stdout.strip()
            result[name] = out.split()[0] if out else None
        except Exception:  # noqa: BLE001
            result[name] = None
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=os.environ.get("RULEHUB_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()

    if args.no_cache and CACHE.exists():
        for p in CACHE.iterdir():
            p.unlink()

    conf = yaml.safe_load((ROOT / "sources.yaml").read_text(encoding="utf-8"))
    upstreams = conf["upstreams"]
    sets = conf["sets"]
    DIST.mkdir(exist_ok=True)

    tasks = []
    for set_name, cfg in sets.items():
        for src in cfg["sources"]:
            base = upstreams[src["up"]]["base"].rstrip("/")
            tasks.append((set_name, src["up"], f"{base}/{src['path']}", src["path"]))

    log(f"下载 {len(tasks)} 个上游文件 ...")
    texts = {}

    def work(task):
        set_name, up, url, path = task
        return set_name, up, path, fetch(url)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for set_name, up, path, text in pool.map(work, tasks):
            texts[(set_name, up, path)] = text

    manifest = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_url": args.base_url.rstrip("/"),
        "upstreams": upstream_commits(upstreams),
        "sets": {},
    }

    providers = [
        "# 自动生成：替换 gateway-dual-v2.yaml 中的 rule-providers 段",
        "# 所有集合均为 format: text，无需 mrs 内核支持",
        "rule-providers:",
    ]

    for set_name, cfg in sets.items():
        bucket = {"domain": set(), "suffix": set(), "keyword": set(), "ip4": set(), "ip6": set()}
        used = []
        for src in cfg["sources"]:
            key = (set_name, src["up"], src["path"])
            text = texts[key]
            if src["path"].endswith((".yaml", ".yml")):
                parse_meta_yaml(text, bucket)
            else:
                parse_classical(text, bucket)
            used.append(f"{src['up']}:{src['path']}")

        data = dedupe_set(bucket)
        behavior = "ipcidr" if cfg["slug"].endswith("-ip") else "classical"
        content = render_list(set_name, behavior, data, ", ".join(used))
        out = DIST / f"{cfg['slug']}.list"
        changed = write_if_changed(out, content)

        total = sum(len(v) for v in data.values())
        digest = hashlib.sha256(content.encode()).hexdigest()
        manifest["sets"][set_name] = {
            "slug": cfg["slug"],
            "behavior": behavior,
            "file": f"dist/{cfg['slug']}.list",
            "count": {
                "domain": len(data["domain"]),
                "suffix": len(data["suffix"]),
                "keyword": len(data["keyword"]),
                "ipv4": len(data["ip4"]),
                "ipv6": len(data["ip6"]),
                "total": total,
            },
            "sha256": digest,
            "sources": used,
        }
        providers.append(
            f'  "{set_name}": {{type: http, interval: 86400, behavior: {behavior}, format: text, '
            f'url: "{args.base_url.rstrip("/")}/{cfg["slug"]}.list"}}'
        )
        log(f"  {set_name:<18} {behavior:<9} {total:>7}  {'updated' if changed else 'unchanged'}")

    write_if_changed(DIST / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    write_if_changed(DIST / "rule-providers.generated.yaml", "\n".join(providers) + "\n")

    log(f"完成：{len(sets)} 个规则集 -> {DIST}")


if __name__ == "__main__":
    sys.exit(main())
