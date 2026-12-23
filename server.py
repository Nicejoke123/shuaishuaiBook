"""甩甩日程 数据服务：托管网页 + 多端同步接口。

部署：阿里云 ECS（与持仓管家同一台机器）上跑 Docker 容器，数据存同机 MySQL 容器 cc-mysql。
多端（小程序 + 网页）读写同一份 all.json 结构（{ "kb_xxx": "<JSON 字符串>" }）。

接口（都要口令，?pwd= 或请求体里的 pwd）：
  GET  /api/all          读全部键
  POST /api/all          整份覆盖写入（body: {pwd, data:{k:v}}），客户端先合并再整份提交
  POST /api/set          写单个键（body: {pwd, key, value}），旧版兼容
  GET  /healthz          {ok, mode, keys}
  GET  /version          运行中的版本（构建时间）
"""

import os
import json

import pymysql
from flask import Flask, request, jsonify, send_from_directory

APP = Flask(__name__)
BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
DATA_FILE = os.path.join(DATA_DIR, "store.json")
MAX_BODY = 4 * 1024 * 1024
APP.config["MAX_CONTENT_LENGTH"] = MAX_BODY

# 访问口令：生产环境通过容器环境变量 APP_PWD 注入（不要用仓库里的默认值）
APP_PWD = os.environ.get("APP_PWD", "kb2026")


# ===================== 数据库配置 =====================
def _db_conf():
    """优先 DB_* （与持仓管家一致），其次旧版 MYSQL_* 变量。"""
    host = os.environ.get("DB_HOST") or os.environ.get("MYSQL_ADDRESS") or ""
    port = 3306
    if host and ":" in host:            # 兼容 host:port 写法
        host, _, p = host.rpartition(":")
        try:
            port = int(p)
        except ValueError:
            port = 3306
    if os.environ.get("DB_PORT"):
        port = int(os.environ["DB_PORT"])
    if "DB_PASSWORD" in os.environ:
        pwd = os.environ.get("DB_PASSWORD", "")
    else:
        pwd = os.environ.get("MYSQL_PASSWORD", "")
    return {
        "host": host,
        "port": port,
        "user": os.environ.get("DB_USER") or os.environ.get("MYSQL_USERNAME") or "root",
        "password": pwd,
        "database": os.environ.get("DB_NAME") or os.environ.get("MYSQL_DATABASE") or "shuaishuai",
    }


USE_DB = bool(os.environ.get("DB_HOST") or os.environ.get("MYSQL_ADDRESS"))


def _conn():
    c = _db_conf()
    return pymysql.connect(
        host=c["host"], port=c["port"], user=c["user"], password=c["password"],
        database=c["database"], charset="utf8mb4", autocommit=True, connect_timeout=5,
    )


_schema_ready = False


def ensure_schema():
    """建表（幂等）。库由部署时用 root 建好并授权给应用账号。"""
    global _schema_ready
    if _schema_ready:
        return
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""CREATE TABLE IF NOT EXISTS kv_store (
                k VARCHAR(191) PRIMARY KEY,
                v MEDIUMTEXT
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
    finally:
        conn.close()
    _schema_ready = True


# ===================== 文件兜底（未配置 MySQL 时本地开发用） =====================
STORE = {}
if not USE_DB:
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                STORE = json.load(f)
        except Exception:
            STORE = {}


def persist_file():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(STORE, f, ensure_ascii=False, indent=2)


# ===================== 通用 =====================
def pwd_ok():
    p = request.args.get("pwd")
    if p is None:
        try:
            p = (request.get_json(silent=True) or {}).get("pwd")
        except Exception:
            p = None
    return p == APP_PWD


@APP.after_request
def _headers(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@APP.route("/")
def index():
    resp = send_from_directory(BASE, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@APP.route("/healthz")
def healthz():
    if USE_DB:
        try:
            ensure_schema()
            conn = _conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM kv_store")
                    n = cur.fetchone()[0]
            finally:
                conn.close()
            return jsonify(ok=True, mode="mysql", keys=n)
        except Exception as e:                       # noqa: BLE001
            return jsonify(ok=False, mode="mysql", error=str(e)[:200]), 500
    return jsonify(ok=True, mode="file", keys=len(STORE))


@APP.route("/version")
def version():
    try:
        with open(os.path.join(BASE, "build-time.txt"), encoding="utf-8") as f:
            build = f.read().strip()
    except Exception:
        build = ""
    return jsonify(app="shuaishuaiBook", build=build)


# ===================== 数据接口 =====================
@APP.route("/api/all", methods=["GET", "POST", "OPTIONS"])
def api_all():
    if request.method == "OPTIONS":
        return ("", 204)
    if not pwd_ok():
        return jsonify(error="unauthorized"), 401

    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        data = body.get("data")
        if not isinstance(data, dict):
            return jsonify(error="missing data"), 400
        # 与腾讯 COS 时代的 all.json 同构：键 → 字符串值
        clean = {}
        for k, v in data.items():
            if not isinstance(k, str) or not k.startswith("kb_"):
                return jsonify(error="bad key: %s" % str(k)[:50]), 400
            clean[k] = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        if USE_DB:
            ensure_schema()
            conn = _conn()
            try:
                conn.begin()
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM kv_store")
                    if clean:
                        cur.executemany("INSERT INTO kv_store (k, v) VALUES (%s, %s)",
                                        [(k, json.dumps(v, ensure_ascii=False)) for k, v in clean.items()])
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        else:
            STORE.clear()
            STORE.update(clean)
            persist_file()
        return jsonify(ok=True, keys=len(clean))

    if USE_DB:
        ensure_schema()
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT k, v FROM kv_store")
                rows = cur.fetchall()
        finally:
            conn.close()
        out = {}
        for k, v in rows:
            try:
                out[k] = json.loads(v)
            except Exception:
                out[k] = v
        return jsonify(out)
    return jsonify(STORE)


@APP.route("/api/set", methods=["POST", "OPTIONS"])
def api_set():
    if request.method == "OPTIONS":
        return ("", 204)
    if not pwd_ok():
        return jsonify(error="unauthorized"), 401
    d = request.get_json(silent=True) or {}
    k = d.get("key")
    v = d.get("value")
    if not isinstance(k, str) or not k:
        return jsonify(error="missing key"), 400
    if USE_DB:
        ensure_schema()
        conn = _conn()
        try:
            with conn.cursor() as cur:
                js = json.dumps(v, ensure_ascii=False)
                cur.execute(
                    "INSERT INTO kv_store (k, v) VALUES (%s, %s) "
                    "ON DUPLICATE KEY UPDATE v=%s",
                    (k, js, js),
                )
        finally:
            conn.close()
        return jsonify(ok=True)
    STORE[k] = v
    try:
        persist_file()
    except Exception as e:                        # noqa: BLE001
        return jsonify(error=str(e)), 500
    return jsonify(ok=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    APP.run(host="0.0.0.0", port=port)
