"""InforCenter 登录校验：账号密码 + 许可中心。

流程对齐平台 TryLogin / ApiLoginCheck 的核心步骤：
1. 按用户编号查 USERINFO
2. 在职状态必须为 Incumbent
3. 明文密码按 PassWordUtil 规则与 USERPWD 比对
4. 调用许可中心 GetLicenseState / GetLimit（htlicense）
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from icplogin.config import get_config
from icplogin.db import DatabaseError, UserRecord, get_user_by_code
from icplogin.password import INIT_PWD, hash_for_store, verify_stored_password
import icplogin.loginlog as loginlog

INCUMBENT_STATE = "Incumbent"


class LoginError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class LoginResult:
    ok: bool
    code: str = "ok"
    message: str = "登录成功"
    user: dict[str, Any] = field(default_factory=dict)
    license: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _user_public(user: UserRecord) -> dict[str, Any]:
    return {
        "user_id": user.user_id,
        "user_code": user.user_code,
        "user_name": user.user_name,
        "state_id": user.state_id,
        "company_id": user.company_id,
        "language": user.language,
        "timezone": user.timezone,
        "theme": user.theme,
        "home_page_mode": user.home_page_mode,
        "must_change_pwd": user.must_change_pwd,
        "is_read_only": user.is_read_only,
        "user_role_type": user.user_role_type,
        "security_level": user.security_level,
    }


def check_password(user: UserRecord, plain_password: str) -> None:
    stored = (user.password or "").strip()
    loginlog.step(
        "5. 密码校验开始",
        user_id=user.user_id,
        user_code=user.user_code,
        plain_password=plain_password,
        stored_userpwd=stored,
        is_init_password=stored == INIT_PWD,
        encrypt_raw=f"{user.user_id}{plain_password}",
    )
    if stored == INIT_PWD:
        loginlog.step("5. 密码校验失败", reason="库中 USERPWD 为初始密码 ##XYZ##")
        raise LoginError("init_password", "用户使用初始密码，请先在 PLM 中修改密码后再登录")
    expected_utf8 = hash_for_store(user.user_id, plain_password, encoding="utf-8")
    expected_unicode = hash_for_store(user.user_id, plain_password, encoding="unicode")
    matched = verify_stored_password(user.user_id, plain_password, stored)
    loginlog.step(
        "5. 密码哈希比对",
        stored_userpwd=stored,
        expected_utf8=expected_utf8,
        expected_unicode=expected_unicode,
        utf8_equal=expected_utf8 == stored,
        unicode_equal=expected_unicode == stored,
        verify_result=matched,
    )
    if not matched:
        loginlog.step("5. 密码校验失败", reason="计算出的 USERPWD 与库中不一致")
        raise LoginError("password_error", "账号或密码错误")
    loginlog.step("5. 密码校验通过")


def check_user_state(user: UserRecord) -> None:
    loginlog.step(
        "4. 校验在职状态",
        state_id=user.state_id,
        required=INCUMBENT_STATE,
        passed=user.state_id == INCUMBENT_STATE,
    )
    if user.state_id != INCUMBENT_STATE:
        raise LoginError("dimission", "离职用户不能登录")


def check_license(user: UserRecord, cfg: Optional[dict] = None) -> dict[str, Any]:
    """走现有许可体系（htlicense → 许可中心 HTTP API）。"""
    try:
        from htlicense.aspect import configure, get_client
        from htlicense.client import LicenseError
    except ImportError as ex:
        loginlog.fail("6. 许可 SDK 未安装", ex)
        raise LoginError(
            "license_sdk_missing",
            "未安装 htlicense，无法校验许可。请先 pip install htlicense",
        ) from ex

    data = cfg or get_config()
    from icplogin.config import resolve_config_path

    configure(str(resolve_config_path()))
    login_cfg = data.get("login") or {}
    lic_cfg = data.get("license") or {}
    module = str(
        login_cfg.get("module")
        or lic_cfg.get("module")
        or lic_cfg.get("default_module")
        or "PC"
    )
    body = {"uid": user.user_id, "module": module}
    loginlog.step(
        "6. 开始许可校验",
        request=body,
        license_server=(lic_cfg.get("server") if isinstance(lic_cfg, dict) else None),
        project_code=(lic_cfg.get("project_code") if isinstance(lic_cfg, dict) else None),
    )
    client = get_client()
    try:
        state = client.is_valid(body)
        loginlog.step("6. GetLicenseState / is_valid 返回", result=state)
    except LicenseError as ex:
        loginlog.fail("6. 许可中心 is_valid 失败", ex)
        raise LoginError("license_error", f"许可校验失败：{ex.message}") from ex

    if not state.get("valid"):
        label = state.get("label") or "许可无效"
        loginlog.step("6. 许可无效", label=label, state=state)
        raise LoginError("license_invalid", f"许可无效：{label}")

    applicable: dict[str, Any] = {}
    try:
        applicable = client.check_applicable(body)
        loginlog.step("6. GetLimit / check_applicable 返回", result=applicable)
        if not applicable.get("applicable", True):
            loginlog.step("6. 模块限额不通过", applicable=applicable)
            raise LoginError(
                "license_module",
                f"许可无效：{applicable.get('summary') or '没有该模块使用权限'}",
            )
    except LoginError:
        raise
    except Exception as ex:
        loginlog.fail("6. check_applicable 异常（忽略，不阻断登录）", ex)
        applicable = {}

    info = {
        "valid": True,
        "module": module,
        "project_code": state.get("project_code"),
        "code": state.get("code"),
        "label": state.get("label"),
        "start_date": state.get("start_date"),
        "end_date": state.get("end_date"),
        "range": state.get("range"),
        "applicable": applicable.get("summary") if applicable else None,
    }
    loginlog.step("6. 许可校验通过", license=info)
    return info


def authenticate(
    user_code: str,
    password: str,
    check_lic: Optional[bool] = None,
    config_path: Optional[str] = None,
) -> LoginResult:
    """用账号密码登录，并按配置校验许可。

    其它网页只需调用本函数，或请求 HTTP 接口 /api/login。
    """
    loginlog.ensure_request()
    try:
        loginlog.step(
            "1. 入参检查",
            user_code=user_code,
            password=password,
            password_len=len(str(password or "")),
            check_lic=check_lic,
            config_path=config_path,
        )
        if not (user_code or "").strip():
            raise LoginError("empty_user", "请输入用户编号")
        if password is None or str(password) == "":
            raise LoginError("empty_password", "请输入密码")

        cfg = get_config(config_path)
        login_cfg = cfg.get("login") or {}
        if check_lic is None:
            check_lic = bool(login_cfg.get("check_license", False))
        loginlog.step(
            "2. 已加载配置",
            config=loginlog.mask_config(cfg),
            check_license=check_lic,
        )

        try:
            user = get_user_by_code(user_code.strip(), cfg)
        except DatabaseError as ex:
            loginlog.fail("3. 查库失败", ex)
            raise LoginError("db_error", str(ex)) from ex
        if user is None:
            loginlog.step("3. 未查到用户", user_code=user_code.strip())
            raise LoginError("user_not_found", "账号或密码错误")

        check_user_state(user)
        check_password(user, str(password))

        license_info: dict[str, Any] = {}
        if check_lic:
            license_info = check_license(user, cfg)
        else:
            loginlog.step("6. 跳过许可校验", reason="check_license=false")

        result = LoginResult(
            ok=True,
            code="ok",
            message="登录成功",
            user=_user_public(user),
            license=license_info,
        )
        loginlog.step("7. 登录成功", result=result.to_dict())
        return result
    except LoginError as ex:
        loginlog.step("7. 登录失败", code=ex.code, message=ex.message)
        raise
    except Exception as ex:
        loginlog.fail("7. 登录未捕获异常", ex)
        raise


def login(
    user_code: str,
    password: str,
    check_lic: Optional[bool] = None,
    config_path: Optional[str] = None,
) -> dict[str, Any]:
    """authenticate 的 dict 形式，便于其它系统直接使用。"""
    try:
        return authenticate(
            user_code, password, check_lic=check_lic, config_path=config_path
        ).to_dict()
    except LoginError as ex:
        return {
            "ok": False,
            "code": ex.code,
            "message": ex.message,
            "user": {},
            "license": {},
        }
