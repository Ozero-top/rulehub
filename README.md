# rulehub

为 `gateway-dual-v2.yaml` 定制的规则集构建仓库：每 24 小时从三个上游拉取规则，
归一化、合并、去重后输出可直接被 mihomo / OpenClash 引用的文本规则集。

## 上游

| 代号 | 仓库 | 分支 | 使用内容 |
|---|---|---|---|
| `meta` | [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat) | `meta` | `geo/geosite/*.yaml`、`geo/geoip/*.yaml` |
| `os` | [666OS/rules](https://github.com/666OS/rules) | `release` | `mihomo/*.txt` |
| `ld` | [liandu2024/clash](https://github.com/liandu2024/clash) | `main` | `list/*.list` |

## 处理流程

```
上游文本 ──► 解析(canonical 前缀) ──► 按规则集合并(并集) ──► 去重
                                                        ├─ DOMAIN-SUFFIX 父子包含剪枝
                                                        ├─ DOMAIN 被后缀覆盖剔除
                                                        └─ IP-CIDR / IP-CIDR6 汇总合并
                                            ──► dist/<slug>.list
```

- 输出统一为 classical 文本（`DOMAIN,` / `DOMAIN-SUFFIX,` / `DOMAIN-KEYWORD,` / `IP-CIDR,` / `IP-CIDR6,`），
  全部 `format: text`，不依赖 mrs 内核能力。
- 排序固定、内容哈希稳定，上游无变化时不会产生提交。

## 规则集映射（与配置中的 provider 名称一一对应）

见 [sources.yaml](sources.yaml)。

## 部署

1. 仓库需为 public，raw 地址才可被路由器直接访问。
2. 仓库 Settings → Actions → General → Workflow permissions 选择 **Read and write**。
3. Actions 页手动运行一次 `build-rules`，确认 `dist/` 生成并提交。
4. 之后每天 03:00 UTC 自动构建；上游没变化则不会产生空提交。

## 在配置中引用

构建产物 `dist/rule-providers.generated.yaml` 是按 provider 名称生成的完整片段，
直接替换 `gateway-dual-v2.yaml` 中的 `rule-providers` 段即可。

## 本地构建

```bash
pip install pyyaml
python scripts/build.py
```

首次运行会在 `.cache/` 缓存上游文件（已 gitignore）；加 `--no-cache` 强制重新下载。
