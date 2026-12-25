# rulehub

**规则集构建仓库**：每 24 小时从三个上游拉取规则，归一化、合并、去重后输出
可供 mihomo / OpenClash 直接引用的文本规则集。

## 与 OpenClash-Config 的关系（重要）

本仓库与 [Ozero-top/OpenClash-Config](https://github.com/Ozero-top/OpenClash-Config)
是**两个独立的项目**：

- `rulehub` **只负责生成规则集**，专门为 `OpenClash-Config` 中的三份配置服务；
- `rulehub` **不会生成、不会修改 `OpenClash-Config` 仓库里的任何文件**；
- 两个仓库之间**唯一的关系**是：`OpenClash-Config` 的 YAML 通过 URL 引用
  `rulehub` 的 `dist/*.list`，规则更新后配置侧无需做任何改动。

| 项目 | 负责内容 |
|---|---|
| `rulehub`（本仓库） | 拉取上游 → 归一化 → 去重 → 输出 `dist/*.list`，每天自动构建 |
| `OpenClash-Config` | 插件 UCI 参数、三份 YAML 代理配置、Zashboard 主题 |

## 服务对象

为以下三份配置提供规则集（provider 名称与 `sources.yaml` 一一对应）：

- `profile-gateway-dual.yaml`（主配置，49 个 provider）
- `profile-dual-merged.yaml`（52 个 provider）
- `profile-single-sub.yaml`（52 个 provider）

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

## 产物

| 路径 | 说明 |
|---|---|
| `dist/<slug>.list` | 各规则集文本，配置中直接引用 |
| `dist/manifest.json` | 各集合条数与上游 commit 记录 |
| `dist/rule-providers.generated.yaml` | 按 provider 名称生成的**参考片段**，仅供手动对照，不会被写入其他仓库 |

## 引用地址

`OpenClash-Config` 中已使用 jsDelivr 加速地址：

```
https://cdn.jsdelivr.net/gh/Ozero-top/rulehub@main/dist/<slug>.list
```

备用镜像（仅替换域名，路径不变）：

```
https://fastly.jsdelivr.net/gh/Ozero-top/rulehub@main/dist/
https://gcore.jsdelivr.net/gh/Ozero-top/rulehub@main/dist/
```

原始地址（国内可能无法直连）：

```
https://raw.githubusercontent.com/Ozero-top/rulehub/main/dist/
```

## 自动化

1. 仓库需为 public，加速源与 raw 才能被路由器访问。
2. Settings → Actions → General → Workflow permissions 选择 **Read and write**。
3. 每天 03:00 UTC 自动构建；上游无变化则不产生空提交。
4. 每次构建若规则有新增或删除，会自动在 [Releases](https://github.com/Ozero-top/rulehub/releases) 发布一份**规则更新报告**：按规则集列出变动条数、新增与删除的规则明细（内容过长时正文展示摘要，完整差异见 Release 附件 `rulehub-diff-*.md`），并记录上游 commit 变化；无实际规则变化时不发布。
5. 也可在 Actions 页手动运行 `build-rules`。

> 报告由 `scripts/report.py` 对比「上次已提交的 `dist/`（`HEAD`）」与「本次构建结果」生成，因此报告内容与当次提交的 `dist` 改动一致。

## 本地构建

```bash
pip install pyyaml
python scripts/build.py
```

首次运行会在 `.cache/` 缓存上游文件（已 gitignore）；加 `--no-cache` 强制重新下载。
生成结果只写入本仓库的 `dist/`，不会触碰 `OpenClash-Config`。

## 致谢

本仓库的规则全部来自以下上游项目，感谢各位作者的长期维护：

- [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat)：提供 geosite / geoip 规则数据
- [666OS/rules](https://github.com/666OS/rules)：提供 mihomo 文本规则
- [liandu2024/clash](https://github.com/liandu2024/clash)：提供 list 规则清单

同时感谢以下项目与服务：

- [Mihomo](https://github.com/MetaCubeX/mihomo)：配置所依赖的内核
- [OpenClash](https://github.com/vernesong/OpenClash)：配置的运行环境
- [jsDelivr](https://www.jsdelivr.com)：提供国内可用的 CDN 加速
- [Zephyruso/zashboard](https://github.com/Zephyruso/zashboard)：配套面板主题

规则版权归各上游作者所有，本仓库仅做归一化、去重与格式转换，未对规则内容作额外主张。
