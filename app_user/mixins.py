"""权限控制核心 Mixin 模块。提供基于 L1~L5 五层安全模型的统一访问控制。

权限配置通过 module_code 从 ModuleAccessConfig (DB) 动态读取，
不再依赖硬编码的 IdentityConfig 静态常量。

导出: UnifiedAccessMixin。"""

import logging
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import redirect, get_object_or_404
from django.conf import settings
from django.db.models import Q, Exists, OuterRef
from .models import WorkGroup
from .services.identity_service import IdentityService

logger = logging.getLogger(__name__)


class UnifiedAccessMixin(PermissionRequiredMixin):
    """
    统一权限架构控制 Mixin — 5 维安全模型。

    准入控制（has_permission，按从粗到细依次校验）：
        L1  角色白名单 (identity_required)     — 你是谁？从 ModuleAccessConfig 动态读取
        L2  用户等级   (min_level_required)    — 你等级够吗？
        L3  权限码     (permission_required)   — 你能做这个操作吗？查数据库，最后校验

    数据隔离（get_queryset / check_object_permission，准入通过后按需生效）：
        L4  部门隔离   (enforce_dept_isolation)   — 只看本部门数据
        L5  工作组隔离 (enforce_group_isolation)   — 只看本工作组数据

    Attributes:
        module_code: 模块标识符，对应 ModuleAccessConfig.module_code。
                     子类声明此属性后，L1/L2/L4/L5 自动从 DB 读取。
        module_name: 模块中文名，与 module_code 配套声明，
                     供 sync_rbac_modules 初始化注册时写入 ModuleAccessConfig.module_name。
        identity_required: 直接声明 L1 角色白名单（不使用 module_code 时）。
        min_level_required: L2 最低用户等级（默认 1）。
        permission_required: L3 Django 原生权限码（空列表 = 跳过）。
        enforce_dept_isolation: L4 部门隔离开关（module_code 模式下从 DB 读取）。
        enforce_group_isolation: L5 工作组隔离开关（module_code 模式下从 DB 读取）。
        user_link_fields: 用于探测「数据所有者」的字段名列表（按优先级排序）。
    """
    # —— 模块标识（声明后 L1/L2/L4/L5 从 ModuleAccessConfig 动态读取）——
    module_code = None
    module_name = None  # 模块中文名，与 module_code 配套声明，供 sync_rbac_modules 注册使用
    module_description = None  # 一句话功能概括（列表页可读，建议 ≤120 字符），供 sync 覆盖同步
    module_notes = None  # 完整技术说明（详情页展示），供 sync_rbac_modules 覆盖同步

    # —— 准入控制（module_code 模式下从 DB 读取，否则从以下 class attribute 读取）——
    identity_required = []
    min_level_required = 1
    permission_required = []

    # —— 数据隔离（module_code 模式下从 DB 读取）——
    enforce_dept_isolation = True
    enforce_group_isolation = False
    # —— 所有者隔离 / 角色组豁免（module_code=None 时的静态回退）——
    enforce_owner_isolation = False
    edit_role_codes = []
    bypass_role_codes = []
    edit_mode = 'owner'
    share_read = False
    share_edit = False
    # union：隔离结果并上协同成员。replace：共享只读打开且分层时，只认所有者或协同成员。
    share_style = 'union'

    # —— 辅助配置 ——
    user_link_fields = ['manager', 'creator', 'user', 'owner', 'uploader', 'salesperson']

    # —— 隔离模式常量（子类覆写 apply_isolation / check_object_permission 时复用）——
    ISOLATION_SUPERUSER = 'superuser'
    ISOLATION_BYPASS = 'bypass'
    ISOLATION_OWNER = 'owner'      # 仅所有者，fail-closed
    ISOLATION_LAYERED = 'layered'  # L4 部门 / L5 工作组
    ISOLATION_OPEN = 'open'        # 不隔离

    # —— 编辑模式常量（与 ISOLATION_* 对称，取值对齐 ModuleAccessConfig.EditMode）——
    EDIT_OWNER = 'owner'
    EDIT_DEPT = 'dept'
    EDIT_GROUP = 'group'
    EDIT_OPEN = 'open'
    EDIT_OWNER_OR_ORPHAN = 'owner_or_orphan'

    # ══════════════════════════════════════════════════════════
    #  类方法：供模板/View 做 UI 权限判断
    # ══════════════════════════════════════════════════════════

    @classmethod
    def user_has_access(cls, user) -> bool:
        """检查 user 是否有权访问本模块（处理 superuser 绕过 + DB 动态读取）。

        类方法，无需实例化 request，供 View.get_context_data()、模板、context processor 使用。
        """
        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        if not cls.module_code:
            return True
        cfg = IdentityService.get_module_config(cls.module_code)
        # 角色组与额外准入用户都空 = 未配置 → 拒绝（与 has_permission() 一致）
        return cls._user_in_l1(user, cfg)

    @classmethod
    def user_can(cls, user, perm=None) -> bool:
        """模板/UI 权限判断：user 能否执行本模块内某操作（对齐 has_permission 的 L1→L2→L3）。

        与 has_permission() 唯一差异：perm 为显式传入的权限码（而非实例的 permission_required）。
        供 View.get_context_data() 计算按钮显隐等，避免在模板里硬编码权限码。
        """
        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        if cls.module_code:
            cfg = IdentityService.get_module_config(cls.module_code)
            # L1: 角色白名单或额外准入用户（都空 = 未配置 → 拒绝）
            if not cls._user_in_l1(user, cfg):
                return False
            # L2: 用户等级
            if user.user_level < cfg['min_level']:
                return False
        # L3: Django 原生权限码
        if perm and not user.has_perm(perm):
            return False
        return True

    @classmethod
    def user_has_bypass(cls, user) -> bool:
        """身份标识：user 是否命中本模块 bypass_role_groups（跳过全部数据隔离）。

        供 View.get_context_data() / 模板 / 跨模块判断「团队共享」身份，
        用于替换 ColorCenterTeamAccessMixin.user_has_access 这类纯身份 mixin。
        语义与 user_has_access 对齐：未登录 False；超管 True。
        """
        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        if not cls.module_code:
            codes = cls.bypass_role_codes
        else:
            codes = IdentityService.get_module_config(cls.module_code).get('bypass_role_codes') or []
        return bool(codes) and user.user_type_id in codes

    @classmethod
    def user_has_edit_role(cls, user) -> bool:
        """身份标识：user 是否命中本模块 edit_role_groups（豁免「仅所有者可编辑」）。"""
        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        if not cls.module_code:
            codes = cls.edit_role_codes
        else:
            codes = IdentityService.get_module_config(cls.module_code).get('edit_role_codes') or []
        return bool(codes) and user.user_type_id in codes

    # ══════════════════════════════════════════════════════════
    #  统一配置解析入口（单请求内缓存）
    # ══════════════════════════════════════════════════════════

    def _resolve_config(self):
        """返回模块权限配置 dict，首次调用后缓存在实例上。

        Returns:
            {'role_codes': [...], 'allowed_user_ids': [...], 'min_level': int,
             'enforce_dept_isolation': bool, 'enforce_group_isolation': bool,
             'l4_bypass_min_level': int|None, 'l5_bypass_min_level': int|None,
             'enforce_owner_isolation': bool,
             'edit_role_codes': [...], 'bypass_role_codes': [...],
             'edit_mode': str, 'share_read': bool, 'share_edit': bool}

        注意：module_code 模式下返回的是 IdentityService 的共享缓存对象，只读、禁止 mutate。
        """
        if not hasattr(self, '_cached_config'):
            if self.module_code:
                self._cached_config = IdentityService.get_module_config(self.module_code)
            else:
                self._cached_config = {
                    'role_codes': self.identity_required,
                    'allowed_user_ids': [],
                    'min_level': self.min_level_required,
                    'enforce_dept_isolation': self.enforce_dept_isolation,
                    'enforce_group_isolation': self.enforce_group_isolation,
                    'l4_bypass_min_level': None,
                    'l5_bypass_min_level': None,
                    'enforce_owner_isolation': self.enforce_owner_isolation,
                    'edit_role_codes': self.edit_role_codes,
                    'bypass_role_codes': self.bypass_role_codes,
                    'edit_mode': self.edit_mode,
                    'share_read': self.share_read,
                    'share_edit': self.share_edit,
                }
        return self._cached_config

    # ══════════════════════════════════════════════════════════
    #  准入控制
    # ══════════════════════════════════════════════════════════

    def dispatch(self, request, *args, **kwargs):
        """全局拦截 PermissionDenied，统一转为 handle_no_permission 处理"""
        try:
            return super().dispatch(request, *args, **kwargs)
        except PermissionDenied as e:
            return self.handle_no_permission(message=str(e))

    def has_permission(self):
        """准入判定引擎：L1 角色 → L2 等级 → L3 权限码（由粗到细，尽早拒绝）。

        L1/L2 通过 _resolve_config() 从 ModuleAccessConfig (DB) 动态读取。

        Returns: bool — 通过 L1→L2→L3 全部准入检查则为 True。
        """
        user = self.request.user

        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True

        # 防御性检查：用户自身角色是否被停用（修复 #5）
        if user.user_type_id and not getattr(user.user_type, 'is_active', True):
            return False

        cfg = self._resolve_config()

        # L1: 角色白名单，或额外准入用户（只越过角色，L2/L3 照常）
        if self.module_code:
            # 动态模块（DB 驱动）：角色组与额外用户都空 → 拒绝所有非超管用户
            if not self._user_in_l1(user, cfg):
                return False
        else:
            # 静态模块（类属性回退）：role_codes 为空 = 无限制（兼容旧行为）
            role_codes = cfg['role_codes']
            if role_codes and user.user_type_id not in role_codes:
                return False

        # L2: 用户等级
        if user.user_level < cfg['min_level']:
            return False

        # L3: Django 原生权限码
        perms = self.get_permission_required()
        if perms and not super().has_permission():
            return False

        return True

    def handle_no_permission(self, message=None):
        """
        权限不足时的智能处理逻辑：
        1. 未登录 -> 跳转登录页
        2. AJAX/HTMX 请求 -> 返回 403 JSON
        3. 普通页面请求 -> 设置提示消息 + 跳转 PERM_DENIED_URL
        4. check_object_permission 抛出的 PermissionDenied 也会被 dispatch() 拦截后走进这里

        Args: message: 可选的自定义错误消息字符串。
        Returns: HttpResponseRedirect 或 JsonResponse。
        """
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()

        request = self.request
        is_ajax = (
            request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.headers.get('HX-Request') == 'true'
            or (request.headers.get('Accept') or '').startswith('application/json')
        )
        if is_ajax:
            detail = message or '权限不足，无法执行此操作。'
            return JsonResponse({'status': 'error', 'message': detail}, status=403)

        perm_denied_url = getattr(settings, 'PERM_DENIED_URL', 'permission_denied')
        from django.contrib import messages
        messages.error(self.request, message or "您的账号权限不足，无法访问该页面。")
        return redirect(perm_denied_url)

    # ══════════════════════════════════════════════════════════
    #  隔离模式判定（唯一入口 —— 子类覆写 apply_isolation /
    #  check_object_permission 时必须先调它，不要各写一遍）
    # ══════════════════════════════════════════════════════════

    @staticmethod
    def _user_in_l1(user, cfg) -> bool:
        """L1：角色在白名单，或用户在额外准入名单。两者都空 = 未配置，拒绝。

        只回答「是不是这个模块的准入用户」，不看等级和权限码。
        """
        role_codes = cfg.get('role_codes') or []
        allowed_ids = cfg.get('allowed_user_ids') or []
        if user.user_type_id in role_codes:
            return True
        if user.pk in allowed_ids:
            return True
        return False

    def _has_bypass_role(self, cfg, user) -> bool:
        """user 是否命中 bypass_role_groups（跳过全部数据隔离）。"""
        codes = cfg.get('bypass_role_codes') or []
        return bool(codes) and user.user_type_id in codes

    def _has_edit_role(self, cfg, user) -> bool:
        """user 是否命中 edit_role_groups（豁免 check_edit_permission 的所有者校验）。"""
        codes = cfg.get('edit_role_codes') or []
        return bool(codes) and user.user_type_id in codes

    def _isolation_mode(self, cfg=None):
        """统一隔离模式判定。优先级：超管 > bypass > 所有者隔离 > L4/L5 分层 > 全开放。

        Returns: self.ISOLATION_* 常量之一。

        注意：分层判定只看**配置开关**，不看 l4/l5_bypass_min_level ——
        等级跳过只影响该层是否真正过滤，不影响「模块是否声明了隔离」。
        """
        user = self.request.user
        if user.is_superuser:
            return self.ISOLATION_SUPERUSER
        if cfg is None:
            cfg = self._resolve_config()
        if self._has_bypass_role(cfg, user):
            return self.ISOLATION_BYPASS
        if cfg.get('enforce_owner_isolation'):
            return self.ISOLATION_OWNER
        if cfg.get('enforce_dept_isolation') or cfg.get('enforce_group_isolation'):
            return self.ISOLATION_LAYERED
        return self.ISOLATION_OPEN

    def get_queryset(self):
        """数据隔离引擎：模式判定走 _isolation_mode()，开关从 _resolve_config() 动态读取。

        Returns: 经隔离过滤的 QuerySet；若视图无 model/queryset 则为 None。
        """
        if hasattr(self, 'queryset') and self.queryset is not None:
            qs = self.queryset.all()
        elif hasattr(self, 'model') and self.model is not None:
            qs = self.model.objects.all()
        else:
            return None
        return self.apply_isolation(qs)

    def apply_isolation(self, qs):
        """对任意 QuerySet 应用数据隔离（复用 _resolve_config 读 DB 开关/等级跳过）。

        判定走 _isolation_mode()：
            superuser / bypass / open → 原样返回
            owner（最严格）          → 仅 owner 本人；探测不到 owner 字段 → qs.none()（fail-closed）
            layered（L4/L5）         → 现有逻辑，保持「探测不到 owner 就 WARNING + 跳过」

        供自定义 get_queryset（未调 super().get_queryset 的视图）手动复用。
        Returns: 经隔离过滤的 QuerySet。
        """
        user = self.request.user
        cfg = self._resolve_config()
        mode = self._isolation_mode(cfg)

        if mode in (self.ISOLATION_SUPERUSER, self.ISOLATION_BYPASS, self.ISOLATION_OPEN):
            return qs

        share = self.member_share_for(qs.model)
        if (share is not None and cfg.get('share_read')
                and self.share_style == 'replace'
                and mode == self.ISOLATION_LAYERED):
            return self._filter_participants(qs, user, share)

        user_field = self._isolation_field_name(qs.model)

        # —— 所有者隔离（优先级高于 L4/L5）：fail-closed ——
        if mode == self.ISOLATION_OWNER:
            if not user_field:
                logger.warning(
                    "apply_isolation: model %s has no matching user_link_field (%s) "
                    "but enforce_owner_isolation is ON. Returning empty queryset (fail-closed).",
                    qs.model.__name__, self.user_link_fields,
                )
                qs = qs.none()
            else:
                qs = qs.filter(**{user_field: user})
        else:
            qs = self._apply_layered_isolation(qs, user, cfg, user_field)

        if (share is not None and cfg.get('share_read')
                and self.share_style != 'replace'
                and mode in (self.ISOLATION_LAYERED, self.ISOLATION_OWNER)):
            extra = qs.model.objects.filter(share.q(user))
            return (qs.distinct() | extra.distinct()).distinct()
        return qs

    def member_share_for(self, model):
        """子类返回 MemberShare，声明这个模型的协同成员路径。默认没有。"""
        return None

    def _filter_participants(self, qs, user, share):
        """replace 风格：所有者本人或协同成员，不走部门/工作组。"""
        participant = share.q(user)
        owner_field = self._isolation_field_name(qs.model)
        if owner_field:
            participant = Q(**{owner_field: user}) | participant
        return qs.filter(participant).distinct()

    def _apply_layered_isolation(self, qs, user, cfg, user_field):
        """L4 部门 + L5 工作组。调用方已确认 mode == LAYERED。"""

        # —— LAYERED：现有 L4/L5 逻辑，行为逐字保持不变 ——

        # L4: 部门级数据隔离
        if cfg['enforce_dept_isolation'] and not self._bypass_level(cfg, 'l4', user):
            if user_field:
                if user.department:
                    qs = qs.filter(**{f"{user_field}__department": user.department})
                else:
                    qs = qs.filter(**{user_field: user})
            else:
                # 修复 C1: 无 user_link_field 时记录警告，避免静默跳过数据隔离
                logger.warning(
                    "apply_isolation: model %s has no matching user_link_field (%s). "
                    "L4 department isolation skipped. "
                    "Add a matching field or set user_link_fields on the mixin.",
                    qs.model.__name__, self.user_link_fields,
                )

        # L5: 工作组级数据隔离
        if cfg['enforce_group_isolation'] and not self._bypass_level(cfg, 'l5', user):
            if user_field:
                user_wg_ids = list(
                    user.work_groups.filter(is_active=True).values_list('id', flat=True)
                )
                if user_wg_ids:
                    qs = qs.filter(
                        Q(**{user_field: user}) |
                        Q(**{
                            f"{user_field}__work_groups__id__in": user_wg_ids,
                            f"{user_field}__work_groups__is_active": True,
                        })
                    ).distinct()
                else:
                    owner_has_wg = WorkGroup.members.through.objects.filter(
                        user=OuterRef(user_field)
                    )
                    qs = qs.filter(
                        Q(**{user_field: user}) |
                        ~Q(Exists(owner_has_wg))
                    ).distinct()

        return qs

    def _isolation_field_name(self, model):
        """L4/L5 列表过滤的 owner 关联字段名。

        默认走单字段探测；子类可覆写为跨关系路径（如 'project__manager'）。
        Args: model: 要扫描字段的 Django 模型类。
        Returns: 关联字段名字符串或 None。
        """
        return self._detect_user_link_field(model)

    def _detect_user_link_field(self, model):
        """探测模型实际存在的关联字段。

        Args: model: 要扫描字段的 Django 模型类。
        Returns: 匹配的 user_link_fields 条目名称，未找到则为 None。
        """
        model_fields = [f.name for f in model._meta.get_fields()]
        for field in self.user_link_fields:
            if field in model_fields:
                return field
        return None

    def _bypass_level(self, cfg, layer, user):
        """用户等级是否达到某层隔离的跳过门槛（用于泛化 L4/L5 等级跳过）。

        Args:
            cfg: _resolve_config() 返回的模块权限配置 dict。
            layer: 'l4' | 'l5'，对应 l4/l5_bypass_min_level 字段。
            user: 当前请求用户。
        Returns:
            bool — 配置了门槛且 user_level >= 门槛则为 True（跳过该层隔离）。
            门槛未配置（None/0）→ False（不跳过，保持原有隔离）。
        """
        threshold = cfg.get(f'{layer}_bypass_min_level')
        return bool(threshold and user.user_level >= threshold)

    # ══════════════════════════════════════════════════════════
    #  对象级权限
    # ══════════════════════════════════════════════════════════

    def get_object_or_deny(self):
        """
        Detail 视图标准取对象方法：用未过滤的 queryset 获取对象，再走 check_object_permission。
        避免 get_queryset() 的 L4/L5 数据隔离把无权对象过滤掉导致 404（应为 403）。

        Returns: 模型实例，已通过 check_object_permission 校验。
        """
        pk = self.kwargs[self.pk_url_kwarg]
        qs = self.model.objects.all()
        base_qs = self.get_queryset()
        # 注意：这里只能用 `is not None` 判断。get_queryset() 返回的是**未按 pk 过滤**的
        # queryset，对它做真值判断（`if base_qs`）会触发 QuerySet.__bool__ → 全量求值，
        # 把整张表连同 prefetch_related 的关联数据全拉一遍（详情页因此常慢几秒）。
        if base_qs is not None:
            if base_qs.query.select_related:
                qs = qs.select_related(*base_qs.query.select_related)
            lookups = getattr(base_qs, '_prefetch_related_lookups', None)
            if lookups:
                qs = qs.prefetch_related(*lookups)
        obj = get_object_or_404(qs, pk=pk)
        self.check_object_permission(obj)
        return obj

    def _resolve_owner(self, obj):
        """解析对象的数据所有者（默认：遍历 user_link_fields 里的单字段名）。

        子类可重写以支持跨关系所有者（如 测试任务 → 工单 → 项目 → 负责人）。
        Returns: User 实例或 None。
        """
        for attr in self.user_link_fields:
            if hasattr(obj, attr):
                owner = getattr(obj, attr)
                if owner:
                    return owner
        return None

    def check_object_permission(self, obj):
        """对象级权限校验。

        判定走 _isolation_mode()：
            superuser / bypass / open → 放行
            owner（最严格）          → 仅 owner 本人；探测不到 owner → PermissionDenied（fail-closed）
            layered（L4/L5）         → 现有逻辑：所有者 → L4 部门 → L5 工作组（任一命中即放行），
                                       无 owner 且 L4/L5 开启 → PermissionDenied（现状即如此）

        Args: obj: 要检查权限的模型实例。
        Returns: True 若通过。
        Raises: PermissionDenied: 若不满足当前隔离模式。
        """
        user = self.request.user
        cfg = self._resolve_config()
        mode = self._isolation_mode(cfg)

        if mode in (self.ISOLATION_SUPERUSER, self.ISOLATION_BYPASS, self.ISOLATION_OPEN):
            return True

        share = self.member_share_for(type(obj))
        if (share is not None and cfg.get('share_read')
                and self.share_style == 'replace'
                and mode == self.ISOLATION_LAYERED):
            if self._participant_allows(obj, user, share):
                return True
            raise PermissionDenied("您不是该项目的负责人或成员，无权操作此项目")

        try:
            return self._check_base_object_permission(obj, user, cfg, mode)
        except PermissionDenied:
            if (share is not None and cfg.get('share_read')
                    and self.share_style != 'replace'
                    and mode in (self.ISOLATION_LAYERED, self.ISOLATION_OWNER)
                    and share.matches(obj, user)):
                return True
            raise

    def _participant_allows(self, obj, user, share):
        """replace 风格的对象级：所有者本人，或协同成员。"""
        owner = self._resolve_owner(obj)
        if owner is not None and owner == user:
            return True
        return share.matches(obj, user)

    def _check_base_object_permission(self, obj, user, cfg, mode):
        """不含协同成员的对象级检查。"""
        owner = self._resolve_owner(obj)

        # —— 所有者隔离（优先级高于 L4/L5）：fail-closed ——
        if mode == self.ISOLATION_OWNER:
            if not owner:
                logger.warning(
                    "check_object_permission: object %s (pk=%s) has no matching "
                    "user_link_field (%s) but enforce_owner_isolation is ON. Denying access.",
                    type(obj).__name__, obj.pk, self.user_link_fields,
                )
                raise PermissionDenied("无法确定数据所有者，操作被拒绝。")
            if owner != user:
                raise PermissionDenied("仅数据所有者可操作此记录。")
            return True

        # —— LAYERED：现有 L4/L5 逻辑，行为逐字保持不变 ——

        # 1. 探测不到所有者：L4/L5 已启用 → 拒绝访问（fail-closed，修复 #8）
        if not owner:
            logger.warning(
                "check_object_permission: object %s (pk=%s) has no matching "
                "user_link_field (%s), but L4/L5 isolation is enabled. Denying access.",
                type(obj).__name__, obj.pk, self.user_link_fields,
            )
            raise PermissionDenied("无法确定数据所有者，操作被拒绝。")

        # 2. 所有者本人 → 直接放行
        if owner == user:
            return True

        # 3. L4: 部门级检查
        if cfg['enforce_dept_isolation'] and not self._bypass_level(cfg, 'l4', user):
            if not self._same_department(owner, user):
                raise PermissionDenied("您的账号无权操作其他部门的数据资产")

        # 4. L5: 工作组级检查
        if cfg['enforce_group_isolation'] and not self._bypass_level(cfg, 'l5', user):
            if not self._shares_work_group(owner, user):
                raise PermissionDenied("您的工作组无权操作该数据资产")

        return True

    def _same_department(self, owner, user) -> bool:
        """L4 部门比对。语义与 check_object_permission 第 3 步逐字一致：
        用户无部门 → False（不放行）。

        抽成纯判定器供 check_edit_permission 复用，避免部门比对重复实现。
        """
        return bool(user.department) and getattr(owner, 'department', None) == user.department

    def _shares_work_group(self, owner, user) -> bool:
        """L5 工作组比对。语义与 check_object_permission 第 4 步逐字一致：
        用户有启用组 → 必须与 owner 有交集；用户无启用组 → owner 也必须无启用组。

        抽成纯判定器供 check_edit_permission 复用，避免工作组比对重复实现。
        """
        user_wg_ids = set(
            user.work_groups.filter(is_active=True).values_list('id', flat=True)
        )
        owner_wg_ids = set(
            owner.work_groups.filter(is_active=True).values_list('id', flat=True)
        )
        if user_wg_ids:
            return bool(user_wg_ids & owner_wg_ids)
        return not owner_wg_ids

    def check_edit_permission(self, obj):
        """对象级编辑权限。

        优先级链（任一命中即放行）：
            1. 超管
            2. edit_role_groups 命中（角色组豁免，与数据关系无关）
            3. edit_mode == 'open'  → 准入即可编辑
            4. 数据所有者本人
            5. edit_mode == 'dept'  → l4 跳过门槛命中 或 同部门
            6. edit_mode == 'group' → l5 跳过门槛命中 或 同工作组
            7. edit_mode == 'owner_or_orphan' 且 owner 为 None → 放行
            其余（含探测不到 owner）→ 拒绝，fail-closed。

        与 check_object_permission 的语义对齐：
            - 部门/工作组比对复用 _same_department / _shares_work_group
            - 等级跳过复用 _bypass_level(cfg, 'l4'|'l5', user)，
              避免「level≥门槛 看得见却改不了」的错配（project 的门槛是 14）
            - 探测不到 owner → 拒绝（与 LAYERED 对象级 fail-closed 一致）

        故意不查 bypass_role_groups：bypass 只跳过可见性，不豁免编辑权。

        子类可重写以添加模块特定的编辑权限逻辑（如审批人、管理员角色等）。
        调用方：所有写操作视图（UpdateView 的 post/form_valid 方法）。

        Raises: PermissionDenied，message 固定为「仅数据所有者可编辑此记录。」
        """
        user = self.request.user
        if user.is_superuser:
            return

        # 1) 可见性是编辑权的前置：看不见的记录不可能被编辑。
        #    这让所有「只调 check_edit_permission」的调用点自动获得可见性保护，
        #    未来新增调用点也不会再漏（当前有 3 处缺前置：quality 编辑/删除、material 编辑）。
        #    注意：check_object_permission 抛的是「您的账号无权操作其他部门的数据资产」
        #    等可见性文案，与本方法末尾的编辑文案不同 —— 前者表示「看不见」，
        #    后者表示「看得见但不能改」，便于运维定位卡在哪一层。
        self.check_object_permission(obj)

        cfg = self._resolve_config()

        # 2) 角色组豁免必须排在 owner 探测之前：原材料/供应商等共享参考数据
        #    没有任何 owner 字段，先探测 owner 会拿不到人而直接拒绝整个模块。
        if self._has_edit_role(cfg, user):
            return

        mode = cfg.get('edit_mode') or self.EDIT_OWNER

        # 3) 准入即可编辑：同样必须排在 owner 探测之前（无 owner 字段的共享表）
        if mode == self.EDIT_OPEN:
            return

        # 4) 走 _resolve_owner() 而非内联遍历：子类覆写 _resolve_owner 后编辑校验会跟着走
        owner = self._resolve_owner(obj)
        if owner and owner == user:
            return

        if owner is None:
            if mode == self.EDIT_OWNER_OR_ORPHAN:
                return
            logger.warning(
                "check_edit_permission: object %s (pk=%s) has no matching "
                "user_link_field (%s) but edit_mode=%s. Denying edit (fail-closed).",
                type(obj).__name__, obj.pk, self.user_link_fields, mode,
            )
        elif mode == self.EDIT_DEPT:
            if self._bypass_level(cfg, 'l4', user) or self._same_department(owner, user):
                return
        elif mode == self.EDIT_GROUP:
            if self._bypass_level(cfg, 'l5', user) or self._shares_work_group(owner, user):
                return
        # EDIT_OWNER / EDIT_OWNER_OR_ORPHAN（有 owner 时）→ 落到共享编辑或拒绝

        share = self.member_share_for(type(obj))
        if share is not None and cfg.get('share_edit') and share.matches(obj, user):
            return

        raise PermissionDenied("仅数据所有者可编辑此记录。")
