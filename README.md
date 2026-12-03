> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 儿童图书交换取件路线推荐

公益换书站管理员提交街区童书交换取件凭单，服务返回有路段观测或可解释兜底的取件路线。每条建议带有效版本、检索来源和观测状态。站点闭站和童书包批量可达性过滤。

## 本地运行

```sh
export PYTHONPATH=src
python3 -m bookrelay demo
python3 -m bookrelay demo --dirty
python3 -m unittest
pytest -q
```

`demo --dirty` 使用独立的临时库，先查询登记册，再签发含错误行的增量、变更限制与观测值，最后展示变化前后的结果与拒绝原因。

## 查询与发布

```sh
python3 -m bookrelay seed
python3 -m bookrelay relay '童书接力' --request-id local-example
python3 -m bookrelay versions
python3 -m bookrelay serve --seed
```

`--input` 可以读取由 `working_register.json` 的 `query` 对象另存的请求。`load` 接收登记、签发、恢复、词典、限制和观测 JSON。

## 路段更正与凭单裁决

站点更正路段读数后，用带 `correction_id` 的更正文档提交（同一文档重试/并发只生效一回）：

```sh
python3 -m bookrelay load corrections sample_data/pass_correction.json
python3 -m bookrelay receipt first-look          # 回执附带 trip_review：proceed / suspend
python3 -m bookrelay passes --actor reader      # 列出已签发凭单及逐单结论
python3 -m bookrelay confirm confirm.json        # 结论为 suspend 时返回 409 pass_suspended
```

更正只进入独立台账，不改写旧单签发时的估时与依据；系统按原单约定的关站时刻和当前仍可核实的路段记录逐路线重算，只停用被更正触及且赶不上关站的凭单。`GET /api/relay/receipt` 回读、`GET /api/relay/passes` 列表与 `POST /api/relay/confirm`（及 `feedback` 的 `confirm_route` 种类）都按同一结论处理；管理接口为 `POST /api/admin/corrections`，需要 `SEARCH_OPERATOR_KEY`。字段与裁决规则见 [接口与运行数据](docs/SPEC.md) 的「路段更正与凭单裁决」。

## Compose

```sh
docker compose up --build -d
curl -fsS http://127.0.0.1:18209/healthz
curl -fsS http://127.0.0.1:18209/routes
docker compose exec app python3 -m bookrelay demo --dirty
docker compose exec app python3 -m unittest
docker compose down
```

使用 `POST /api/relay` 提交查询，`GET /api/relay/receipt?request_id=…` 回读判断，`POST /api/relay/feedback` 记反馈。变更接口需要 `SEARCH_OPERATOR_KEY`。通过 `SEARCH_READER_KEYS` 配置可读取授权条目的身份。两项均由环境注入。查询与管理的字段字典见 [接口与运行数据](docs/SPEC.md)。
