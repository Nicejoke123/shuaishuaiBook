# 甩甩日程 · 网页端 + 数据服务

课表 / 作业 / 笔记 / 信箱的网页版，以及多端（小程序 + 网页）共用的数据接口。

**生产环境：阿里云 ECS（`cn-hangzhou`，与「持仓管家」同一台）· `http://120.26.36.114:8081`**
发布方式：**push 到 `main` 即自动部署**（GitHub Actions → SSH → 服务器 `docker build` + 重建容器）。

> 2026-12-23 从腾讯云 COS 直连迁到阿里云 ECS + MySQL（同机 `cc-mysql` 容器的 `shuaishuai` 库）。
> 网页端与小程序不再持有任何云存储密钥：数据接口走口令（`APP_PWD`）。

## 一、线上结构

| 组件 | 位置 |
| --- | --- |
| 容器 `shuai` | 本仓库 `Dockerfile` 构建，宿主机 `8081` → 容器 `80`，网络 `cc-net` |
| 数据库 | 容器 `cc-mysql`（mysql:8.0），库 `shuaishuai`，应用账号 `shuai` |
| 环境变量 | 服务器 `/root/.shuaishuai.env`（600，不入库）：`MYSQL_ADDRESS=cc-mysql` `MYSQL_USERNAME` `MYSQL_PASSWORD` `MYSQL_DATABASE=shuaishuai` `APP_PWD` |
| 部署脚本 | 服务器 `/root/auto-deploy.sh shuaishuaiBook`：`git reset --hard` → `docker build -t shuai:local .` → 删旧容器 → `docker run --network cc-net --env-file /root/.shuaishuai.env -p 8081:80 shuai:local` |

小程序端数据层是同仓库外的 `D:\DeskTop\miniprogram-native\utils\cloud.js`（`CFG.base`、`CFG.pwd`）。

## 二、数据接口（全部要口令：`?pwd=…` 或 JSON 体里的 `pwd`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/all?pwd=…` | 返回全部键的对象（1 个文档：`{"kb_tasks_ic":"...", ...}`）。值绝大部分是 JSON 字符串，个别是数字，保持原类型 |
| POST | `/api/all?pwd=…` | 整份覆盖写：`{"pwd":"…","data":{…}}`。客户端先与本地做条目级合并（`merge.js`），有差异才整份提交 |
| POST | `/api/set` | 单键写：`{"pwd":"…","key":"kb_xxx","value":"…"}`（旧版兼容） |
| GET | `/healthz` | `{"ok":true,"mode":"mysql","keys":22}`（未配数据库时为 `mode:"file"`） |
| GET | `/version` | 构建时间戳（`build-time.txt`） |

- 写全量时在一个事务里 `DELETE` + `INSERT`，失败回滚。
- `APP_PWD` 从容器环境变量注入；仓库里 `server.py` 的默认值 `kb2026` 只在本地开发用，**生产不是它**。
- 网页 `?pwd=…` 记在地址栏；没带口令或口令不对会显示口令遮罩。
- 无数据库配置时退回文件模式（`data/store.json`），仅本地开发兜底用。

## 三、部署 / 发版

```bash
git push origin main      # 自动：GitHub Actions → SSH 120.26.36.114 → bash /root/auto-deploy.sh shuaishuaiBook
curl -s http://120.26.36.114:8081/healthz
curl -s http://120.26.36.114:8081/version   # build 时间对得上 = 这次 push 生效
```

- 工作流：`.github/workflows/auto-deploy.yml`（`secrets.SERVER_SSH_KEY` 与持仓管家共用）。
- 首次/换机器要做的服务器侧准备：`/root/.shuaishuai.env`、MySQL 库与账号、`/root/auto-deploy.sh` 的 `shuaishuaiBook)` 分支。
- 同机 MySQL 的 root 密码只在 `cc-mysql` 容器环境里（`docker inspect cc-mysql`），不要写进仓库或聊天。

## 四、迁移记录（2026-12-23）

- 迁出：腾讯 COS 直连（`all.json`），网页 `config/cos.json`、小程序 `utils/cos.js` 的密钥已删除。
- 迁入：ECS Flask（`server.py`）+ MySQL `kv_store(k, v)`，值 = `json.dumps(原值)`；与旧 `all.json` 同构。
- 迁数据时腾讯 COS 已**欠费**（HTTP 451 `account is arrears`），无法取线上最新版；
  用 2026-10-15 本地全量快照 `all-backup-before-clean.json` 重建「清理掉测试数据之后」的干净版（22 个键）导入。
  手机/浏览器本地若有更新的改动，打开新版后会按 `merge.js` 的条目级合并规则自动并回云端。
- 历史顺序：Flask 后端 → 腾讯 COS 直连（免服务器）→ 阿里云 ECS（本次）。

## 五、本地开发

```bash
pip install -r requirements.txt
python server.py        # 不设 DB_HOST → 文件模式，http://127.0.0.1:5000
```

设 `DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME`（或旧的 `MYSQL_ADDRESS/MYSQL_USERNAME/MYSQL_PASSWORD/MYSQL_DATABASE`）即走 MySQL；
`APP_PWD` 设口令。`PORT` 默认 5000，容器里设 80。

## 六、网页 / 小程序注意

- 网页：`index.html` 里 `ensureLoaded()` 用 `fetch(apiUrl("/api/all"))` 读，`cloudSaveAll()` 500ms 防抖 POST 整份；每 60s 自动拉一次做合并。
- 小程序：`utils/cloud.js`（`CFG.base` / `CFG.pwd`）→ `GET /api/all`、`POST /api/all`；`utils/store.js` 的合并/墓碑逻辑不变。
- **IP + HTTP 的限制**：小程序要求 HTTPS + 已备案域名才能进「request 合法域名」。当前 `http://120.26.36.114:8081` 只适合开发工具 / 预览（项目里 `urlCheck:false` = 不校验合法域名）。要发体验版/正式版得配 HTTPS 域名并加白名单。
