> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 陶艺窑炉釉料跨语检索

陶艺工坊釉料库管理员处理试烧委托的釉料代号和窑温区间。服务产出带烧成温域和样片核验的替釉建议。
[请求与发布契约](docs/SPEC.md) · [规则和退化场景](docs/DEPTH.md)

## 本地演示

```sh
PYTHONPATH=src python3 -m glazebench.cli demo
python3 -m unittest
```

演示在临时数据库中执行正常决策、业务变更、退化决策与回滚。`diagnostics` 包含来源版本、过滤原因和排序证据。

## HTTP 服务

```sh
docker compose up -d --build --wait
curl http://127.0.0.1:18217/healthz
curl http://127.0.0.1:18217/routes
```

Compose 使用固定时钟的演示档案，端口只绑定本机。演示请求和变更数据位于 `sample_data/glaze_specs.json`。
决策端点是 `POST /substitute`。在本地演示中可用 `Authorization: Bearer field-demo-local`。
接入真实数据时直接启动 `python3 -m glazebench.api --db state/decisions.sqlite`，通过环境变量配置运营端与读取端身份，按《请求与发布契约》导入档案。

## 开窑前替釉建议清单

`POST /substitute/pre-kiln`（请求体与 `/substitute` 相同）在同一检索链路上产出当班格位清单：先保护落座首位合格可领替釉与多给的一份备份，再为最贴近目标、只差复烧一次的实验釉留一格；胎土、釉面、气氛不符、试片过期或缺凭据的卡片拒绝领用；需换胎的实验釉路由到目标胎新制试片（禁止原胎补烧），缺样片档案的留待补档。`/substitute` 回执的 `pre_kiln` 段携带同一份清单。

```sh
PYTHONPATH=src python3 -m glazebench.cli --db /tmp/pk.sqlite seed --sample sample_data/prekiln_specs.json
PYTHONPATH=src python3 -m glazebench.cli --db /tmp/pk.sqlite prekiln sample_data/prekiln_request.json
```

端到端规则样例档案是 `sample_data/prekiln_specs.json`（含合格主替釉、备份、换胎实验釉、过期复烧实验釉、缺档案卡与各类不符卡）；`cli demo` 的输出新增 `pre_kiln` 段，直接基于内置 `glaze_specs.json` 展示 `glz-03` 可领、`glz-05` 换胎补试的 planted 场景。

## 连续操作

`cli seed` 写入初始示例，`cli publish FILE` 发布增量，`cli versions` 查看切换历史。
`cli substitute FILE` 执行在线决策，`cli inspect FILE` 查看分模块证据，`cli rollback FILE` 恢复历史快照。
`FILE` 支持 `-` 作为标准输入。CLI 命令通过 `PYTHONPATH=src python3 -m glazebench.cli` 调用。
