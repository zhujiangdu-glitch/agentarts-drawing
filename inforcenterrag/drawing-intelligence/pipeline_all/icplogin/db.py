"""按配置连接 InforCenter 库，查询 USERINFO。

USERINFO 继承 ENTITY：物理表 USERINFO 已包含 EID/ECODE/ENAME/STATEID 等基类列。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

from icplogin.config import get_config
import icplogin.loginlog as loginlog


@dataclass
class UserRecord:
    user_id: str
    user_code: str
    user_name: str
    password: str
    state_id: str
    company_id: str = ""
    language: str = "zhs"
    timezone: str = "+08:00"
    theme: str = ""
    home_page_mode: str = ""
    must_change_pwd: bool = False
    is_read_only: bool = False
    user_role_type: str = ""
    security_level: str = ""


class DatabaseError(Exception):
    """查库失败（表/列不存在、连不上等）。"""


# InforCenter 物理表是 USERINFO（已含 ENTITY 继承列），没有单独 ENTITY 表。
# USERSECURITYLEVEL 在部分版本不存在，登录校验不依赖该列。
_USER_SQL = """
SELECT
    EID,
    ECODE,
    ENAME,
    STATEID,
    ECOMPANYID,
    USERPWD,
    LANGUAGE,
    TIMEZONE,
    THEME,
    HOMEPAGEMODE,
    MODIFYPWD,
    READONLYUSER,
    USERROLETYPE
FROM USERINFO
WHERE ECODE = {placeholder}
"""

_JOIN_SQL = """
SELECT
    E.EID,
    E.ECODE,
    E.ENAME,
    E.STATEID,
    E.ECOMPANYID,
    U.USERPWD,
    U.LANGUAGE,
    U.TIMEZONE,
    U.THEME,
    U.HOMEPAGEMODE,
    U.MODIFYPWD,
    U.READONLYUSER,
    U.USERROLETYPE
FROM USERINFO U
INNER JOIN ENTITY E ON E.EID = U.EID
WHERE E.ECODE = {placeholder}
"""

# 部分客户库列名略少；全列失败时回退到登录必需列。
_USER_SQL_MINIMAL = """
SELECT
    EID,
    ECODE,
    ENAME,
    STATEID,
    ECOMPANYID,
    USERPWD
FROM USERINFO
WHERE ECODE = {placeholder}
"""

# 列名因版本/定制差异较大时，直接 SELECT * 再按列名映射。
_USER_SQL_STAR = """
SELECT *
FROM USERINFO
WHERE ECODE = {placeholder}
"""

# 密码列在各版本常见别名（映射时按顺序取第一个非空）。
_PASSWORD_COLUMNS = (
    "USERPWD",
    "PASSWORD",
    "PWD",
    "USERPASSWORD",
    "PASSWD",
    "LOGINPWD",
    "USER_PWD",
)


def _database_cfg(cfg: Optional[dict] = None) -> dict:
    data = cfg or get_config()
    db = data.get("database") or {}
    if not isinstance(db, dict):
        raise ValueError("登录配置缺少 database 段")
    return db


def _parse_ado_net(conn: str) -> dict[str, str]:
    parts: dict[str, str] = {}
    for item in conn.split(";"):
        item = item.strip()
        if not item or "=" not in item:
            continue
        key, value = item.split("=", 1)
        parts[key.strip().lower()] = value.strip()
    return parts


def _detect_type(db: dict) -> str:
    raw = str(db.get("type") or db.get("DatabaseType") or "").strip().upper()
    if raw:
        return raw
    conn = str(db.get("connection_string") or db.get("ConnectionString") or "")
    lower = conn.lower()
    if "mysql" in lower or "uid=root" in lower:
        return "MYSQL"
    if "oracle" in lower or "service_name" in lower or "sid=" in lower:
        return "ORACLE"
    return "SQLSERVER"


def connect(cfg: Optional[dict] = None):
    db = _database_cfg(cfg)
    db_type = _detect_type(db)
    conn_str = str(
        db.get("connection_string") or db.get("ConnectionString") or ""
    ).strip()
    if not conn_str:
        raise ValueError("请在登录配置的 database.connection_string 填写数据库连接")

    if db_type in ("SQLSERVER", "MSSQL", "SQL SERVER"):
        return _connect_sqlserver(conn_str, db), "sqlserver"
    if db_type == "MYSQL":
        return _connect_mysql(conn_str, db), "mysql"
    if db_type == "ORACLE":
        return _connect_oracle(conn_str, db), "oracle"
    raise ValueError(f"暂不支持的数据库类型：{db_type}")


def _connect_sqlserver(conn_str: str, db: dict):
    import pyodbc

    parts = _parse_ado_net(conn_str)
    server = parts.get("server") or parts.get("data source") or db.get("host")
    database = parts.get("database") or parts.get("initial catalog") or db.get("name")
    uid = parts.get("uid") or parts.get("user id") or db.get("user")
    pwd = parts.get("pwd") or parts.get("password") or db.get("password")
    driver = (
        db.get("odbc_driver")
        or os_env_driver()
        or _pick_sqlserver_driver()
    )
    odbc = (
        f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
        f"UID={uid};PWD={pwd};TrustServerCertificate=yes;"
    )
    loginlog.step(
        "3. 连接 SQL Server",
        driver=driver,
        server=server,
        database=database,
        uid=uid,
        timeout=int(db.get("timeout", 15)),
    )
    return pyodbc.connect(odbc, timeout=int(db.get("timeout", 15)))


def os_env_driver() -> str:
    import os

    return os.getenv("ICPLOGIN_ODBC_DRIVER", "").strip()


def _pick_sqlserver_driver() -> str:
    import pyodbc

    preferred = [
        "ODBC Driver 18 for SQL Server",
        "ODBC Driver 17 for SQL Server",
        "ODBC Driver 13 for SQL Server",
        "SQL Server Native Client 11.0",
        "SQL Server",
    ]
    installed = set(pyodbc.drivers())
    for name in preferred:
        if name in installed:
            return name
    raise RuntimeError(
        "未找到 SQL Server ODBC 驱动。请安装 ODBC Driver 17/18 for SQL Server，"
        "或在 database.odbc_driver 中指定驱动名。"
    )


def _connect_mysql(conn_str: str, db: dict):
    import pymysql

    parts = _parse_ado_net(conn_str)
    return pymysql.connect(
        host=parts.get("server") or parts.get("host") or db.get("host") or "127.0.0.1",
        user=parts.get("uid") or parts.get("user") or db.get("user"),
        password=parts.get("pwd") or parts.get("password") or db.get("password") or "",
        database=parts.get("database") or db.get("name"),
        port=int(parts.get("port") or db.get("port") or 3306),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.Cursor,
    )


def _connect_oracle(conn_str: str, db: dict):
    import oracledb

    parts = _parse_ado_net(conn_str)
    user = (
        db.get("user")
        or parts.get("user id")
        or parts.get("uid")
        or parts.get("user")
    )
    password = db.get("password")
    if password is None or password == "":
        password = parts.get("password") or parts.get("pwd") or ""
    dsn = (
        db.get("dsn")
        or parts.get("data source")
        or parts.get("dsn")
        or ""
    ).strip()
    if not dsn:
        # 勿把整段 ADO 连接串当作 Easy Connect DSN
        server = parts.get("server") or parts.get("host") or ""
        port = parts.get("port") or "1521"
        sid = parts.get("sid") or parts.get("service_name") or parts.get("database") or ""
        if server and sid:
            dsn = f"{server}:{port}/{sid}"
        else:
            dsn = conn_str.strip()
    if not user:
        raise ValueError("Oracle 登录缺少 user/uid（请在 login.local.yaml 填写 database.user）")
    if not dsn:
        raise ValueError("Oracle 登录缺少 dsn / Data Source")
    loginlog.step(
        "3. Oracle 连接参数",
        user=user,
        dsn=dsn,
        has_password=bool(password),
    )
    return oracledb.connect(user=user, password=password, dsn=dsn)


def _placeholder(kind: str) -> str:
    """按驱动返回绑定占位符。

    - SQL Server / pyodbc：``?``
    - MySQL / pymysql：``%s``
    - Oracle / oracledb：``:1``（用 ``%s`` 会触发 DPY-4009）
    """
    if kind == "sqlserver":
        return "?"
    if kind == "oracle":
        return ":1"
    return "%s"


def _as_bool(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    return text in ("1", "true", "yes", "y")


def _row_to_user(row: Any, columns: list[str]) -> UserRecord:
    data = {columns[i].upper(): row[i] for i in range(len(columns))}

    def g(*names: str, default: str = "") -> str:
        for name in names:
            value = data.get(name)
            if value is not None and str(value) != "":
                return str(value)
        return default

    return UserRecord(
        user_id=g("EID"),
        user_code=g("ECODE"),
        user_name=g("ENAME"),
        password=g(*_PASSWORD_COLUMNS),
        state_id=g("STATEID"),
        company_id=g("ECOMPANYID"),
        language=g("LANGUAGE", default="zhs"),
        timezone=g("TIMEZONE", default="+08:00"),
        theme=g("THEME"),
        home_page_mode=g("HOMEPAGEMODE"),
        must_change_pwd=_as_bool(data.get("MODIFYPWD")),
        is_read_only=g("READONLYUSER", default="0") not in ("", "0", "false", "False"),
        user_role_type=g("USERROLETYPE"),
        security_level=g("USERSECURITYLEVEL"),
    )


def get_user_by_code(user_code: str, cfg: Optional[dict] = None) -> Optional[UserRecord]:
    loginlog.step("3. 开始按用户编号查库", user_code=user_code)
    try:
        conn, kind = connect(cfg)
    except Exception as ex:
        loginlog.fail("3. 连接数据库失败", ex)
        raise DatabaseError(f"连接数据库失败：{ex}") from ex
    loginlog.step("3. 数据库已连接", kind=kind)
    placeholder = _placeholder(kind)
    last_error: Optional[Exception] = None
    try:
        cursor = conn.cursor()
        # InforCenter 物理表 USERINFO 已含 ENTITY 列；多数库无独立 ENTITY 表。
        # Oracle 上 JOIN ENTITY 常触发 ORA-00942；部分库无 USERPWD 列，故最后回退 SELECT *。
        sql_pairs = [
            ("USERINFO 单表", _USER_SQL),
            ("USERINFO 最小列", _USER_SQL_MINIMAL),
            ("USERINFO SELECT *", _USER_SQL_STAR),
        ]
        if kind != "oracle":
            sql_pairs.insert(2, ("USERINFO JOIN ENTITY", _JOIN_SQL))
        for name, sql_tmpl in sql_pairs:
            sql = sql_tmpl.format(placeholder=placeholder)
            loginlog.step("3. 执行 SQL", name=name, sql=sql.strip(), params=[user_code])
            try:
                cursor.execute(sql, (user_code,))
            except Exception as ex:
                last_error = ex
                loginlog.step(
                    "3. SQL 执行失败，尝试下一条",
                    name=name,
                    error_type=type(ex).__name__,
                    error=str(ex),
                )
                continue
            row = cursor.fetchone()
            columns = [col[0] for col in cursor.description] if cursor.description else []
            if row is None:
                loginlog.step(
                    "3. 查询结果",
                    name=name,
                    row_count=0,
                    columns=columns,
                    row=None,
                    message="未找到匹配的 USERINFO 记录",
                )
                return None
            raw = {columns[i]: row[i] for i in range(len(columns))}
            user = _row_to_user(row, columns)
            loginlog.step(
                "3. 查询结果（原始行）",
                name=name,
                row_count=1,
                columns=columns,
                row={k: ("***" if str(k).upper() in _PASSWORD_COLUMNS else v) for k, v in raw.items()},
            )
            loginlog.step("3. 查询结果（映射后）", user={**asdict(user), "password": "***" if user.password else ""})
            if not user.password:
                col_upper = [str(c).upper() for c in columns]
                loginlog.step(
                    "3. 警告：未映射到密码列",
                    columns=col_upper,
                    tried=_PASSWORD_COLUMNS,
                )
            return user
        raise DatabaseError(f"查询 USERINFO 失败：{last_error}") from last_error
    except DatabaseError:
        raise
    except Exception as ex:
        loginlog.fail("3. 查库异常", ex)
        raise
    finally:
        conn.close()
        loginlog.step("3. 数据库连接已关闭")
