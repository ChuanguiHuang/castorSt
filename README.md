# castorSt 在 macOS 和 Linux 上的使用

项目使用独立的 Python 虚拟环境和 PostgreSQL 实例，包括 8 张新闻表、
4 张系统表和 7 个栏目。已支持财联社单页取样、单日试采、跨日历史采集、
断点续传、归档校验、实时增量采集和本机电报阅读。Compose 统一管理采集服务、
PostgreSQL、FastAPI 和提供 React 页面的 Nginx。定时归档尚未启用。

## 财联社实时增量采集

在已初始化数据库的项目根目录执行。首次使用先构建采集镜像，锁定依赖变更后重新构建。

```bash
sh scripts/compose.sh build clsTelegraph
./bin/castor_st --start postgreSQL
./bin/castor_st --start clsTelegraph
./bin/castor_st --status clsTelegraph
./bin/castor_st --logs clsTelegraph
```

采集器会持续请求财联社并写入本机 PostgreSQL，关闭网页或 FastAPI 不影响采集。
在项目 `.env` 配置 `CASTOR_CLS_REALTIME_INTERVAL=15`（秒）和
`CASTOR_CLS_REALTIME_COUNT=20`（每栏目首批，1 至 50），同名环境变量优先。
执行 `./bin/castor_st --restart clsTelegraph` 重新读取配置。
单独停止用 `./bin/castor_st --stop clsTelegraph`。

七个启用栏目依次请求，每轮起点默认相隔 15 秒，慢请求和限流不会启动重叠任务。
数据库会话锁防止重复运行。每栏首次从北京时间当天零点补到当前，重启时从最近成功
位置向前重叠 120 秒，分页覆盖中断区间。相同新闻按 ID 合并，修订留存版本。
异常页不推进该栏断点，下一轮重试。历史和实时断点分开。实时任务不发布日归档，
已结束日期可以用下文的历史命令补采、归档和校验。

## 本机电报阅读

在已初始化的项目目录执行以下命令，然后打开 <http://127.0.0.1:5173/>。
首次启动自动构建缺少的镜像，需要联网下载构建依赖。宿主机无需为容器安装 Node.js。

```bash
castor_st --start web
castor_st --status web
```

`web` 只管理前后端。实时阅读需要 PostgreSQL，持续抓取新电报还需要
`clsTelegraph`，两者按上节单独启动。关闭页面或停止 Web 不会停止采集。

| 动作 | 前后端一起 | React + Nginx | FastAPI |
| --- | --- | --- | --- |
| 启动 | `castor_st --start web` | `castor_st --start frontend` | `castor_st --start backend` |
| 停止 | `castor_st --stop web` | `castor_st --stop frontend` | `castor_st --stop backend` |
| 重启 | `castor_st --restart web` | `castor_st --restart frontend` | `castor_st --restart backend` |
| 状态 | `castor_st --status web` | `castor_st --status frontend` | `castor_st --status backend` |
| 日志 | `castor_st --logs web` | `castor_st --logs frontend` | `castor_st --logs backend` |

指定上表中的目标重启时，Compose 会利用缓存重新构建并替换所选容器。
修改 React 或 Nginx 配置后使用 `castor_st --restart frontend`。
前端将 `/api/` 代理到后端，关闭代理缓冲以便实时推送。后端只挂载
`castor_reader` 凭据并以只读方式访问财联社归档。前端健康检查访问首页，
后端检查 <http://127.0.0.1:8765/healthz>，二者独立于采集和数据库状态。

默认仅监听本机。可在 `.env` 修改 `CASTOR_FRONTEND_PORT=5173` 和
`CASTOR_BACKEND_PORT=8765`，再运行 `castor_st --start web` 应用端口映射。
容器版的 <http://127.0.0.1:8765/> 跳转到前端，`8765/api/` 下的接口仍可直接使用。
浏览器按端口分别保存收藏和偏好，原先在 8765 下保存的内容不会自动迁移。

### 可选的宿主机开发模式

先用 `castor_st --stop web` 释放默认端口。首次准备或依赖、前端代码更新时运行以下命令。

```bash
.venv/bin/python -I -m pip install --only-binary=:all: -r requirements.lock
npm --prefix frontend ci --ignore-scripts
npm --prefix frontend run build
```

在一个终端启动 FastAPI。已构建的静态前端也能通过 <http://127.0.0.1:8765/> 使用。

```bash
.venv/bin/python -B -s -m uvicorn backend.app.api.reader:app --host 127.0.0.1 --port 8765 --no-access-log --timeout-graceful-shutdown 3
```

独立前端在另一个终端运行，打开 <http://127.0.0.1:5173/>，Vite 将 `/api` 代理到
8765。两个终端都用 Ctrl+C 停止。不同端口的浏览器收藏和偏好分别保存。

```bash
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

### 阅读与实时更新

默认选择北京时间今天，按发布时间倒序。数据库提交后通过 PostgreSQL NOTIFY 和
`/api/events` 推送采集状态及变更提示，页面按当前筛选重新取数。列表顶部自动插入，
下滚或翻页时显示新电报数量，点击返回顶部。正文按新闻 ID 保持选中。连接中断后
浏览器会重新连接并补查。实时模式在午夜跟随日期，历史日期保持不变。

日历按实际数据生成。已归档日期读取 `CASTOR_DATA_ROOT/parquet/cls/YYYY/MM/`，
未归档日期通过 `castor_reader` 读取本机 PostgreSQL。手动替换同名归档后重启 API。
列表、详情和专题选项接口都传入 `month=YYYY-MM`，省略时读取北京时间当前月。
侧栏和顶部日历支持直接选择年月和逐月切换，翻月后显示目标月全部可用电报，
点击日期查看单日，点击“整月”恢复月视图。切换月份会保留频道、搜索词和专题等筛选条件。
日历每分钟检查新日期。回填中的日期在完成归档前可能只包含部分电报。
历史日期没有新闻时不可选，今天保留实时入口。

全部电报取各频道并集。重大、重要、普通对应源数据 A、B、C 级，重要电报频道包含
加红的 A、B 级。排序菜单可选重大置顶。连续点击正文下的 `#` 专题可多选，列表显示命中任一已选专题的
电报，保留日期、频道、关键词和股票条件。可在搜索栏下逐个点击 × 移除专题，
也可在筛选面板中勾选或取消。电报列表、标题、正文和相关电报中的证券链接只使用该条财联社电报
随附的股票和指数名称、代码，点击后在新标签页打开雪球。未标注的简称不自动补全。
正文下方证券标签的代码也可打开雪球，点名称可筛选关联电报（未选专题时查看整月）。相关电报根据
标题用词、共同股票、专题和日期间隔排序，仅辅助阅读。收藏、主题、字号和分栏
宽度保存在当前浏览器中。

## 日常使用

在 macOS 启动 OrbStack。在 Linux 使用已配置 Rootless Docker 的普通用户登录。
两端共用 `bin/castor_st`，需要 Python 依赖的操作会自行调用项目的
`.venv/bin/python`。无需激活虚拟环境。

```bash
./bin/castor_st --status
```

**交互终端**　进入项目或子目录后可直接使用 `castor_st --status`，离开时撤销
命令，保留原有 `PATH`。现有 Mac 的 `~/.zshrc` 已注册命令，可继续使用。
新机器可将下列对应的一行放入 `~/.zshrc` 或 `~/.bashrc`，按实际目录修改。
Linux 服务器的 `castor` 已配置此入口，首次同步代码后重新登录即可生效。

```bash
# macOS zsh
source "$HOME/CastorFiles/castorSt/scripts/shell.sh"
# Linux Bash
source "$HOME/castorSt/scripts/shell.sh"
```

Bash 在显示下一次提示符时更新命令。脚本、非交互 SSH 或刚完成首次同步的终端
可直接运行项目根目录下的 `./bin/castor_st`。

| 动作 | 所有已配置服务 | 仅数据库 |
| --- | --- | --- |
| 状态 | `castor_st --status` | `castor_st --status postgreSQL` |
| 启动 | `castor_st --start` | `castor_st --start postgreSQL` |
| 停止 | `castor_st --stop` | `castor_st --stop postgreSQL` |
| 重启 | `castor_st --restart` | `castor_st --restart postgreSQL` |
| 最近日志 | `castor_st --logs` | `castor_st --logs postgreSQL` |

服务名区分大小写。命令仅管理当前机器的 `castor-st` 项目。单独指定服务时
不会顺带启动依赖。以下是全部服务启动后的状态示例。

```text
web
  frontend active
  backend active
clsTelegraph active
postgreSQL active
```

终端只给状态文字着色。绿色 `active` 表示正常运行，红色 `inactive` 表示未运行，
黄色 `starting` 或 `restarting` 表示正在启动或重启，红色粗体 `unhealthy` 表示健康检查失败。
灰色 `notConfigured` 表示尚未配置，橙色 `unknown` 表示无法查询。
管道、文件重定向、`TERM=dumb` 或设置 `NO_COLOR=1` 时输出纯文本。
关闭终端或离开目录不会停止容器。四个服务都采用 `unless-stopped` 策略。

## 财联社单页采集

在项目根目录运行，依赖本机 PostgreSQL 和财联社接口。命令读取 `news.channels`
中启用的栏目，每栏请求一页，使用 `castor_app` 写入后检查外键，默认整批回滚。

```bash
.venv/bin/python -B -s -m scripts.collect_cls --before 2026-12-14T08:15 --count 10
```

- `--before` 为发布时间上界，不含该秒。默认取当前时刻，未指定时区时按北京时间。
  每栏独立取最近的记录，低频栏目可能跨天。每栏默认 10 条，最多 50 条。
- 加上 `--commit` 会保留有效新闻、任务和异常记录。栏目请求失败或有坏记录时返回
  非零退出码，分别记录为 `failed` 或 `partial`，坏记录的原文进入 `system.rejected_items`。
- 按 `cls:<id>` 合并，同一新闻在不同栏目的首次观测分别保留。完整原始对象保存在
  `news.versions.raw_json`。专题、股票和基金关系取并集，证券保留原始 `StockID` 及来源字段。
- 同一栏目的内容、标签等变化会保留观测。单纯阅读量、互动数、排序分数、
  专题关注量和行情价格涨跌变化不新增历史版本。当前版本按有效修改时间
  （缺失或为零时用发布时间）、获取时间、观测 ID 依次选取。
- 任务模式为 `import`，单页成功只表示该页处理完成。取样不更新历史或实时进度，
  不生成 Parquet，也不会启动 `clsTelegraph` 常驻容器。

运行采集测试时，HTTP 由测试模拟，数据库用例写入后回滚。

```bash
.venv/bin/python -E -s -B -m pytest -q -p no:cacheprovider backend/tests/test_cls_collection.py
```

## 单日历史试采

项目根目录的 `.env` 通过 `CASTOR_DATA_ROOT=./data` 指定数据目录。
相对路径以项目根目录为基准，也支持绝对路径。进程环境变量优先。
该配置只影响数据文件，PostgreSQL 仍使用独立数据卷。

```bash
.venv/bin/python -B -s -m scripts.collect_cls_day 2026-12-14
```

默认只在事务内写入并校验 70 列 Zstd Parquet，完成后回滚。加上 `--commit`
会保留 PostgreSQL 数据以及 `parquet/cls/2026/12/20261214.parquet`。
文件已存在时会在请求前停止。数据库先提交，文件经过回读和 SHA-256 校验后
发布，最终状态记录在 `system.archive_tasks`。若文件写入失败，已提交的新闻
仍然保留，可在目标文件不存在时重试。

每次只处理一个已结束的北京时间自然日，包含当日零点，排除次日零点。
七栏串行，每页请求前等待 0.5 秒，按页尾时间重叠取数，同栏目按 ID 去重。
遇到异常行、分页停滞或单栏目超过 40 页时停止，不发布不完整的归档。
接口可能回传乱序或延迟修订的新闻，单日成功仅表示本次可见数据通过校验。
这条命令不推进实时进度，也不启动后台服务。

## 跨日历史采集和恢复

历史任务独立于容器启停。需要先启动项目 PostgreSQL。以下两条命令只读，
不请求财联社。`castor_st --progress` 默认统计 **2015-01-26 至北京时间昨天**
的归档覆盖率和独立新闻数，包含首尾两个自然日。每天北京时间零点更新截止日期。
若昨日归档尚未完成，昨日也计入应归档天数。缺少归档记录时显示未归档天数
和最近 5 个缺失日期。指定起止日期时只显示对应范围的历史任务进度。

默认输出还会单列**今日实时采集**。新闻条数按北京时间今天发布、已有实时采集记录的
财联社新闻统计，同一新闻跨栏目或多次修订只计一次。最新新闻时间取其中最晚的发布时间。
上次成功抓取取任一栏目最近一次实时采集成功的时间，即使没有新稿也会更新，跨日保留日期。
没有新闻时显示 0 条，无对应时间时显示“暂无”。以上时间均为北京时间。

```bash
castor_st --progress
castor_st --verify-history 2026-12-14 2026-12-14
```

以下是小范围**写入**示例。起止日期均包含在内，采用北京时间，只允许已经
结束的自然日。必须显式提供范围。跨日任务启动时从 `.env` 读取
`CASTOR_CLS_HISTORY_PAUSE=0.2`，单位为秒，同名环境变量优先。每页请求前
先等待该时长，调整后用相同范围重启即可从断点生效。`--max-pages`
限制本次调用中七栏合计的分页次数，HTTP 重试在单页请求内部完成。
省略页数限制会处理整个指定日期范围。

遇到 HTTP 429 时，按 5、15、45 秒退避重试同一页。服务端 `Retry-After`
要求等待更长时遵循该值。重试成功后，后续页的额外限速从至少 2 秒开始，
连续成功时逐页减半，直到回到设定间隔。页面重试预算为 3 次，耗尽后暂停，
保留断点。每次请求一个栏目，程序最多请求 50 条，实际条数以接口返回为准。

```bash
castor_st --history 2026-12-12 2026-12-13 --max-pages 10
castor_st --progress 2026-12-12 2026-12-13
```

- **续传**　使用相同起止日期再次执行采集即可继续。各栏目从新到旧独立翻页，
  跨午夜沿用上页位置，保存重叠记录的 ID。每页与断点同事务提交。中断时
  已提交的页仍然有效。不同范围有各自的断点，复用已验证的日归档。
- **单条异常**　标题、摘要、正文等可查询文本去掉 NUL 空字符，原始 JSON、
  标签和哈希保留。分页时间可信时，单条解析或入库失败会将原文和原因保存到
  `system.rejected_items`。其余记录继续入库，按异常新闻的北京时间发布日期
  标记待补拉，暂不发布该日 Parquet。再次采集覆盖该日的范围时，先从本地原文
  重试，补写成功后标记已解决，保留原任务的 `partial` 记录。翻页结束仍有
  未解决的日期时，进度会列出日期、栏目和条数，校验不会通过。
- **补拉**　请求失败、分页时间无效、分页停滞或未到已知源头的空页都会暂停。
  失败任务记录在 `system.crawl_tasks`，断点仍指向待重试位置。七栏越过
  当日零点后才生成日归档。默认栏目整日缺失时登记 `backfill` 任务，
  重跑会复查该栏目。低频栏目当天没有新闻本身不视为错误。
- **进度**　统计已完成的日期和归档新闻数。指定范围时还会显示各栏目下次请求的时间上界。
  平均速度按成功页数和任务用时计算，完成首个新归档后按已用时间和完成
  天数估计剩余时间。进度查询只看归档状态和文件大小，未归档的部分数据
  不计入已完成新闻数。
- **校验**　`--verify-history` 检查缺失日期、文件 SHA-256、70 列数据、原始
  观测和栏目关联，异常时返回非零退出码。重跑时已登记的文件若缺失，
  可从数据库重建，须匹配原哈希。内容冲突时停止，保留现有文件。
  校验范围是本机已获取的数据，无法证明上游从未遗漏、撤稿或改稿。

## 表结构和校验

`castor_st --migrate` 先备份，再通过 Alembic 升级结构。每次运行都会生成备份，
已应用的版本不会重复执行。迁移记录保存在 `public.alembic_version`。
初始迁移 `backend/migrations/versions/0001_news.py` 仅支持向前升级，防止误删历史版本。

- `news` 包含 articles、versions、observations、channels、article_channels、subjects、
  article_subjects、article_securities。全量新闻取所有栏目关联的并集，`all` 仅表示默认栏目。
- `system` 包含 crawl_tasks、checkpoints、archive_tasks、rejected_items。
- 新建新闻时先分配观测 UUID，在同一事务中写入主记录、原始版本及对应观测，
  提交时检查选定观测归属。写入原始秒级时间戳即可，数据库自动计算两个时间字段。
- `castor_app` 对原始版本和观测只能读取、追加，对七个栏目定义只读。

`castor_st --check` 验证三个账号、权限、时区、SQLAlchemy 连接、Zstd Parquet 回读、
新闻表约束和栏目字典。测试数据在事务内回滚，Parquet 在内存中往返。

## Docker 与用户权限

服务管理和备份共用 `scripts/compose.sh`，固定使用仓库的 `compose.yaml`。
macOS 选择 `orbstack`，Linux 使用当前用户的 `$XDG_RUNTIME_DIR/docker.sock`，
未设置运行目录时使用 `/run/user/$(id -u)/docker.sock`。脚本仅在子进程中
清除可能切换目标的 Docker 环境变量。Linux 用户服务不可用时不会转向系统 Docker。

Linux 上以 `castor` 运行项目命令。该用户的 Rootless Docker 服务与系统 Docker
各自管理镜像、容器和数据卷。服务器已启用用户服务自启和 linger。以下命令可核对状态。

```bash
systemctl --user status docker
loginctl show-user "$USER" -p Linger
docker --context rootless info
./bin/castor_st --status
```

## 连接与权限

主机为 `127.0.0.1`，端口取项目 `.env` 的 `CASTOR_DB_PORT`，默认 `15432`。
同名 Shell 变量会覆盖文件设置。库名为 `castor_st`，编码 UTF-8，时区 `Asia/Shanghai`。
客户端密码分别保存在 `.secrets/<角色名>`，目录权限 700，文件权限 600。
本机无需额外安装 PostgreSQL 命令行工具。

| 角色 | 用途 |
| --- | --- |
| `castor_admin` | 容器初始化超级用户，负责建表、迁移和备份 |
| `castor_app` | 读取、插入和更新 news、system 的业务数据，可使用序列 |
| `castor_reader` | 只读访问 news，默认事务只读，无 system 访问权限 |

默认授权作用于今后由 `castor_admin` 在对应命名空间创建的表。
使用容器内的 psql 做只读检查时，按提示输入只读账号密码。

```bash
sh scripts/compose.sh exec postgres psql -X -W -U castor_reader -d castor_st
```

## 备份与持久化

PostgreSQL 18.7 镜像固定了版本和摘要，数据存放在外部命名卷
`castor_st_pgdata`，挂载到容器 `/var/lib/postgresql`。
保留该卷和凭据，清理 Docker 数据或删除卷会造成数据丢失。

```bash
castor_st --backup
```

备份脚本将自定义格式的逻辑备份写入 `backups/postgresql/`，
检查目录并读取完整归档后才添加 `.dump` 后缀。没有后缀的文件可能是失败的临时备份。
这两项检查无法替代实际恢复演练。脚本仅手动执行，未注册后台任务。

备份只含 `castor_st` 数据库，不含集群角色口令、项目文件和 Parquet。
请独立加密备份凭据，并将重要归档另存到其他设备。本机数据卷与本机备份存在同盘风险。
恢复到全新的独立实例时先配置同名角色，再用 `pg_restore` 在干净的目标库中恢复，
核对表、权限和数据后再切换。不要把恢复命令直接指向在用的数据库。

## 从零搭建

现有环境日常使用无需重复这一节。Python 依赖声明见 `requirements.in`，
`requirements.lock` 来自 macOS ARM64、CPython 3.12。已在 Ubuntu 26.04 amd64、
CPython 3.14 的独立虚拟环境中验证同一组 29 个锁定版本和 Parquet 读写。

```bash
if [ ! -e .venv ]; then
  case "$(uname -s)" in
    Darwin) python3.12 -I -m venv .venv ;;
    Linux) python3.14 -I -m venv .venv ;;
  esac
fi
.venv/bin/python -I -m pip --isolated --cache-dir .cache/pip config --site set global.cache-dir "$PWD/.cache/pip"
.venv/bin/python -I -m pip --isolated --cache-dir .cache/pip install --only-binary=:all: -r requirements.lock
.venv/bin/python -I -m pip --isolated check
```

在新项目的干净 Docker 环境中初始化。先检查卷名和端口，若存在同名卷，先确认归属及原有凭据。
复用已有数据库时要恢复配套密钥，重新生成本地密码不会修改已有数据库角色的口令。

```bash
.venv/bin/python -I -B scripts/local_db.py prepare
case "$(uname -s)" in
  Darwin) context=orbstack ;;
  Linux) context=rootless ;;
esac
docker --context "$context" volume create --label com.castorst.project=castor-st castor_st_pgdata
./bin/castor_st --start postgreSQL
.venv/bin/python -I -B scripts/local_db.py init
./bin/castor_st --migrate
./bin/castor_st --check
```

首次准备会从 `.env.example` 生成 `.env` 并创建随机口令。已有完整凭据会保留。
项目配置、密钥、虚拟环境、依赖缓存、数据、日志和备份均已列入 `.gitignore`。

## 通过 Git 更新代码

每台机器保留自己的 `.env`、`.secrets/`、`.venv/`、`.cache/`、`data/`、`logs/`
和 `backups/`。首次推送前用 `git status --short` 检查清单，保留 `.env.example`、
`requirements.lock` 以及 `bin/castor_st` 的可执行权限。日常在开发机提交推送，
服务器用 `castor` 登录，在项目根目录运行 `git pull --ff-only`。

**服务器首次接入**　当前 `~/castorSt` 已有虚拟环境、缓存和一份锁文件。
以下示例仅适用于尚未初始化 Git、仓库主分支为 `main`、本地只有上述准备文件的
情况。先把 `REPO_URL` 设为实际 Git 仓库地址。锁文件不同或出现冲突时停止核对。

```bash
(
  set -e
  cd "$HOME/castorSt"
  test -n "${REPO_URL:?请先设置远端仓库地址}"
  test ! -e .git
  git init -b main
  git remote add origin "$REPO_URL"
  git fetch origin main
  git show origin/main:requirements.lock | cmp - requirements.lock
  git add -- requirements.lock
  git merge --ff-only origin/main
  git branch --set-upstream-to=origin/main main
  git status --short
  ./bin/castor_st --status
)
```

Git 只同步代码。锁文件变化时在目标机复核并安装依赖，数据库迁移与服务重启
单独执行。数据库卷、Parquet 和采集断点需另行迁移。
