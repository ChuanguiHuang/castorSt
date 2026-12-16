# 同花顺行情采集

从 castorSt 项目根目录操作。Demo 使用单独的 Compose 项目 `castor-st-market`，
仅包含 Redis。采集器在宿主机前台运行，不依赖财联社、PostgreSQL 或 Web。
同花顺 Key 从进程环境或项目 `.env` 的 `HITHINK_FINANCE_API_KEY` 读取。
不要将真实 Key 写入代码、示例文件或终端命令。

## 启动

已有项目虚拟环境首次使用时，按照项目的锁文件安装依赖。以下是 macOS OrbStack 命令。

```bash
.venv/bin/python -I -B -m pip --isolated install --only-binary=:all: -r requirements.lock
.venv/bin/python -E -s -B -m scripts.collect_ths --prepare
docker --context orbstack compose -f compose.market.yaml up -d --wait redis
.venv/bin/python -E -s -B -u -m scripts.collect_ths
```

`--prepare` 只在文件缺失时生成 `.secrets/ths_redis`、只读账号密码 `.secrets/ths_reader` 和
`data/config/watchlist.json`。Redis 绑定本机 127.0.0.1，默认端口 16379。
默认的 `data` 目录跟随项目已有的 `CASTOR_DATA_ROOT` 配置。
运行无参数命令后，Ctrl+C 可结束采集。只有该进程在运行时才会自动执行盘后任务。
多次启动时，数据目录中的文件锁会阻止第二个采集器写入。

## 在本机 Web 查看自选

从旧版采集 Demo 升级时，先重新执行上面的 `--prepare` 和 Redis 启动命令，补齐只读账号。
保持采集器运行，再在另一个终端执行 `./bin/castor_st --restart web` 构建前后端。
打开 [我的自选](http://127.0.0.1:5173/#/watchlist)。如果修改过前端端口，使用配置的端口。

“添加自选”支持按名称或代码搜索 A 股和场内 ETF。例如输入 `科创半导体ETF华夏`、
`588170`、`588170.SH` 或 `SH:588170`，选择带 ETF 标识的结果并保存。
批量导入可混合使用股票和 ETF 代码，用逗号、空格或换行分隔。
在行情表的筛选框输入 `ETF`，可以只查看 ETF。ETF 价格和涨跌额显示三位小数，
成交量以份为单位。股票价格和涨跌额保留两位小数。
“管理自选”支持拖动、上下移动和移除，保存时校验版本并原子替换配置文件。
盘中下一轮采集会读取新配置，休市时新加入的证券显示等待行情。
点击表头依次切换两种排序并恢复自选顺序，手机上点证券名称旁的箭头可展开更多字段。

点击股票或 ETF 名称及其右侧小图，默认打开当日分时折线。左右轴分别显示价格和相对昨收的涨跌幅，
午休时段压缩，缺失的分钟留空。移动指针、触摸图表或按左右键可逐点查看时间和价格。
手机窄屏下成交额随其他字段一起展开。

列表小图通过 `/api/market/intraday` 按分钟批量读取精简数据，分钟内跟随自选快照更新末点。
打开分时详情时，`/api/market/intraday/samples` 只查询选中证券的当日完整采样，
此后用已读点数 `offset` 增量读取。每次有效采集都保留，包括价格和批次时间未变化的查询。
每个点表示一次快照采样，同一时刻可能有多个点。分时从收到有效报价时开始，盘中新增自选不会补齐之前的时段。
升级后需用上面的命令更新 Redis 容器以加载分时只读权限，并使用新版采集器。

切到「日 K」查看前复权日线。可切换最近 30、60、120 个交易日，
桌面端默认 120 日，手机端默认 60 日。移动指针、触摸图表或聚焦后按左右键可逐日查看。
MA5、MA10、MA20 使用当日及之前对应交易日的收盘价。布林带中轨为 MA20，
上下轨为中轨加减两倍 20 日总体标准差。数据不足时对应指标显示为横线。
首次切换到日 K 或手动刷新时才向同花顺请求该证券的日线，保留最多 140 根用于计算和显示。
盘中使用已有快照更新最后一根和指标，收盘前数值会变化。关闭图表后释放数据，不做历史归档。
日 K 和列表快照分开更新。收盘后至 15:05 盘后任务更新快照前，两处价格可能短暂不同。

在只读凭据和本机行情网络都存在时，`scripts/compose.sh` 加载 `compose.market-web.yaml`。
Web 后端通过只读账号访问 Redis，通过独立挂载写入自选配置，证券搜索使用 Compose 密钥。
默认仅允许本机同源页面访问。盘中页面每 2 秒读取当日快照，其他时段每 15 秒检查状态。
打开页面不会启动采集器或直接请求上游报价。前端筛选只匹配当前自选。

## 在本机 Web 查看涨跌停池

从只有自选的版本升级时，先更新 Redis 只读账号的授权，再重建 Web，挂载只读归档目录。

```bash
docker --context orbstack compose -f compose.market.yaml up -d --wait redis
sh scripts/compose.sh up -d --no-deps --build frontend backend
```

打开 [涨跌停池](http://127.0.0.1:5173/#/limit-pools)，可切换两池、选择归档日、
搜索或点击星标编辑同一份自选。点名称或代码在新标签页打开雪球，点旁边的箭头或涨停原因展开详情。
访问权限与“我的自选”一致。盘中页面每 10 秒读取本机快照，
采集器默认每 60 秒更新两池。新进和移出按页面看到的相邻快照计算，无法反映两轮之间的所有变化。
盘中只保留最新结果。收盘后两池独立切换到已校验归档，无需等待龙虎榜发布。

## 通过 HTTPS 访问自选

仅在使用 HTTPS 反向代理时启用。保留前后端端口的回环绑定，外层 Nginx
将 HTTP 重定向到 HTTPS，并使用 `proxy_set_header Host $host` 和
`proxy_set_header X-Forwarded-Proto $scheme` 覆盖客户端提供的值。
当前端口为标准 HTTPS 端口时，服务器 `.env` 的配置示例如下。

```dotenv
CASTOR_MARKET_ORIGINS=https://stocks.example.com
```

多个完整来源用逗号分隔，不加路径或末尾斜杠。首次启用或从旧版访问码升级时，
在服务器项目目录运行以下命令，按提示输入两次独立的行情密码。终端不回显输入。
不要将密码写在命令行、代码或 `.env` 中。旧的 `CASTOR_MARKET_ACCESS_SHA256` 不再使用。

```bash
.venv/bin/python -E -s -B -m scripts.set_market_password
```

更新代码或来源配置后重建 Web 容器。公网自选与涨跌停池共用密码。
登录后每个浏览器从登录时起保持 30 天，刷新不续期。关闭浏览器或重启 Web 服务不影响会话。
清除站点 Cookie 后需要重新登录。最多保留 16 个会话，超出时最早的会话失效。
退出只注销当前会话。重新运行上述命令设置密码后，所有旧会话立即失效，无需重启服务。
共享密码在 5 分钟内连续输错 5 次会限制新登录，已登录的设备仍可使用。

密码盐和 scrypt 校验值、随机会话令牌的摘要及到期时间存放在
`CASTOR_DATA_ROOT/config/market_access.sqlite3`，默认位于 `data/config`。
保留该目录的持久挂载。丢失文件后需重新设置密码。新闻和本机访问方式不变。

## 自选列表及查看

从页面保存时，后端按同花顺标的类型识别 ETF。手动修改 `data/config/watchlist.json`
时，用 `stocks` 保存所有代码的显示顺序，另在 `etfs` 中列出 ETF 代码和名称。
纯股票列表可省略 `etfs`，旧配置无需迁移。下一轮采集会重新读取。

```json
{"stocks": ["600519.SH", "588170.SH"], "etfs": {"588170.SH": "科创半导体ETF华夏"}}
```

空列表清空自选快照并停止请求自选行情，两个股票池继续更新。配置损坏时保留最近
有效值并显示错误。行情只查询指定代码，股票每批最多 500 只，
[场内基金快照](https://github.com/Hithink-Tech-Org/Financial-API/blob/main/docs/api/fund/fund-market.md#market-snapshot)
每批最多 100 只。两类快照分别保留上游时间，缺报时保留当日旧值并标记延迟。
终端中的批次时间是上游整批时间。盘中若行情或池长时间未更新，终端标注延迟。
`--show` 只查 Redis，可与采集器同时运行。其余采集命令单独运行。

```bash
.venv/bin/python -E -s -B -m scripts.collect_ths --show
.venv/bin/python -E -s -B -m scripts.collect_ths --once
.venv/bin/python -E -s -B -u -m scripts.collect_ths --rounds 22
.venv/bin/python -E -s -B -m scripts.collect_ths --archive 2026-12-15
```

- `--once` 在交易日 09:30 后立即更新一次自选行情和两池。
- `--rounds 22` 在交易时段按正常频率取 22 轮自选行情，默认可跨过一次两池刷新。
- `--archive` 校验指定交易日，只补齐缺失或文件哈希不符的归档。当天从 15:05 起可用。
  若当天未运行采集器，之后可用此命令手动补采。

## 时间和数据

全部时间使用北京时间。按同花顺交易日历运行，09:30–11:30、13:00–15:00 盘中采集。
默认每 3 秒更新自选，每 60 秒分别更新涨停池和跌停池。可以在 `.env` 中设置
`CASTOR_THS_QUOTE_INTERVAL`、`CASTOR_THS_POOL_INTERVAL`（秒）和
`CASTOR_THS_REDIS_PORT`，重启采集器生效。修改端口也要重新执行 Compose 的启动命令。

Redis 中 `market:quotes:YYYYMMDD` 是按代码覆盖的 Hash。
`market:samples:YYYYMMDD:证券代码` 是按采集顺序追加的 List。每个元素为 `[上游毫秒时间戳, 最新价]`。
当日交易时段内有成交的有效报价和盘后刷新均写入。缺报、时间或成交量回退时跳过该笔。
`market:intraday:YYYYMMDD:证券代码` 是供列表预览的 Hash，每分钟只更新最后一个价格。
盘后快照保留原始时间戳，图表统一在 15:00 显示收盘点。分时仅保留当天。`market:limit_up:YYYYMMDD` 和
`market:limit_down:YYYYMMDD` 是完整 JSON。`market:status:quotes` 和 `market:status:pools`
记录最近一轮状态。`market:session:YYYYMMDD` 保存交易日判断。这些键在次日零点过期。
Redis 开启 AOF 每秒同步，写入独立数据卷，
异常断电可能损失最近的写入。AOF 重写前可能包含旧操作，不提供行情历史查询。
部分个股缺失、时间戳或成交量回退时保留该股上次有效值并标记异常。
股票池逐页校验数量、页码及重复代码，完整后再替换。上游时间戳不能独立证明数据新鲜。

交易日 15:05 启动一轮盘后任务，更新收盘行情、归档涨跌停池和当日龙虎榜（全部榜、
机构榜、游资榜）。两池归档成功后将同一份数据写回 Redis。龙虎榜未发布、日期不匹配
或采集失败的项目在 15:35、16:05 等半小时节点补查，当天最多补到 23:35。
已通过校验的归档不会重复拉取。进程当天在 15:05 后启动会立即检查并补齐缺项。
数据存放在 `data/market/ths/YYYY/MM/DD/`。涨跌停池各保留一份收盘文件
`limit_up.parquet` 和 `limit_down.parquet`，采用 Zstd 压缩，每只股票一行。
Parquet 元数据 `pool` 保存交易日、上游时间、采集时间和总数等，`kind` 标记池类型。
`manifest.json` 记录文件格式、数量、内容哈希、完成状态和错误。未声明格式的旧归档按 JSON 读取。
龙虎榜按全部榜、机构榜、游资榜分别校验和保存到 `dragon_tiger_all.json`、
`dragon_tiger_org.json`、`dragon_tiger_hot_money.json`，重试仅请求缺失或损坏的榜单。
旧版 `dragon_tiger.json` 保留原件。重新处理旧日期时优先从哈希正确的合并文件中拆出合格榜单。

按照[同花顺龙虎榜字段说明](https://fuyao.aicubes.cn/docs/api-reference/dragon-tiger-data/)，
清单中的 `count`、`stock_count` 保留上游记录数和去重证券数，`rows`、`stocks`
记录实际明细行数和对应的去重证券数。全部榜和机构榜逐项核对两组数字。
游资榜另记分组数 `groups`，同一证券可关联多个游资，分组展开后的数量可以与上游统计不同。
逐组核验名称、明细、证券标识及净买入合计，组内明细金额合计与 `buying` 的差额不得超过一分钱。
保留原始上榜区间和全部分组。空榜按待发布处理，接口后续可能修订，归档只代表采集时可见的数据。

## 本地验证和停止

```bash
CASTOR_THS_TEST_REDIS=1 .venv/bin/python -E -s -B -m pytest -q -p no:cacheprovider backend/tests/test_ths_market.py backend/tests/test_limit_pools.py backend/tests/test_market_web.py
docker --context orbstack compose -f compose.market.yaml ps
docker --context orbstack compose -f compose.market.yaml stop redis
```

测试模拟上游 HTTP，使用独立前缀访问本地 Demo Redis。去掉环境变量可跳过 Redis 用例。
停止容器会保留数据卷。用前面的 Compose 启动命令可重新启动。

## Linux 用户服务

在 `~/castorSt` 使用项目虚拟环境和当前用户的 Rootless Docker。先配置本机
`.env`，安装锁定依赖并运行上面的 `--prepare`。确认服务器自选列表后执行

```bash
mkdir -p ~/.config/systemd/user
install -m 644 deploy/castor-ths-market.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now castor-ths-market.service
systemctl --user status castor-ths-market.service --no-pager
.venv/bin/python -E -s -B -m scripts.collect_ths --show
```

服务仅启动行情专用 Redis 和一个采集进程。使用 `--quiet` 避免把盘中价格写入日志。
`castor_st --status` 仅查询主 Compose 服务。行情采集进程由用户级 systemd 管理，
可单独用 `systemctl --user is-active castor-ths-market.service` 查询。
用 `journalctl --user -u castor-ths-market.service -n 30 --no-pager` 检查错误和盘后任务。
用户需启用 linger 才能在退出登录后持续运行。服务更新后使用
`systemctl --user restart castor-ths-market.service`。单独停止采集用
`systemctl --user stop castor-ths-market.service`，Redis 仍会运行。
