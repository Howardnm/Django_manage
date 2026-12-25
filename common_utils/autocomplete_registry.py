"""
通用自动补全注册表 — 解耦 common_utils 与各 app。

各 app 在 AppConfig.ready() 中调用 register_autocomplete() 注册自己的
模型类型、查询构建器和格式化器。common_utils/views.py 的 MaterialAutocompleteView
通过 get_registry() 查找，无需导入任何 app 模块。

用法（在 app 的 apps.py 中）：
    from common_utils.autocomplete_registry import register_autocomplete

    def _build_qs(query):
        from myapp.models import MyModel
        return MyModel.objects.filter(name__icontains=query)

    def _format(item):
        return {'value': item.pk, 'text': str(item)}

    register_autocomplete('my_model', _build_qs, _format, 'my_model_detail')
"""

_registry = {}


def register_autocomplete(model_key, builder_fn, formatter_fn, detail_url_name=None,
                          access_filter=None, filter_fn=None, bulk_formatter_fn=None,
                          scope_fn=None):
    """
    注册一个模型类型的自动补全处理器。

    Args:
        model_key: 字符串键（如 'material', 'project', 'user'）
        builder_fn: 函数 (query: str) -> QuerySet，用于构建查询
        formatter_fn: 函数 (item) -> {'value': ..., 'text': ...}，格式化单个结果
        detail_url_name: 可选的 Django URL 名称，用于生成详情页链接
        access_filter: 可选的权限过滤函数 (user, queryset) -> queryset，
                       用于在 autocomplete 中应用 L1/L4 权限隔离。
                       如果为 None，不做额外过滤（仅 LoginRequired 保护）。
                       可用 make_autocomplete_access_filter() 工厂创建。
        filter_fn: 可选的字段筛选函数 (queryset, params) -> queryset，
                   params 是请求的 QueryDict。供搜索选择器多字段模式使用：
                   前端把每个 search_fields 字段以字段名为参数名发过来
                   （只发非空字段），由本函数决定如何映射到查询集。
                   如果为 None，具名参数被忽略（旧行为不变）。
        bulk_formatter_fn: 可选的批量格式化函数 (items) -> [dict, ...]，
                           与 formatter_fn 输出同构、且与入参同序。
                           用于带出「关联表实时算出来」的字段（如价格）：
                           自动补全每敲一次键都会打接口，逐条格式化会变成 N+1。
                           提供后两种响应模式都走它；formatter_fn 仍是必填项，
                           可写成 `lambda x: bulk_fn([x])[0]` 保持两者一致。
        scope_fn: 可选的请求级收窄 (user, queryset, params) -> queryset。
                  只由 MaterialAutocompleteView 调用，不进 access_filter，
                  因此复用 access_filter 的调用方（如配方粘贴按编码匹配）不受影响。
                  这不是权限闸门：调用方不传对应参数时必须保持原 queryset。

    用法（多字段筛选）:
        def _filter_my_model(qs, params):
            if v := params.get('category_id', '').strip():
                qs = qs.filter(category_id=v)
            return qs

        register_autocomplete('my_model', build_qs, fmt, filter_fn=_filter_my_model)
    """
    _registry[model_key] = {
        'builder': builder_fn,
        'formatter': formatter_fn,
        'bulk_formatter': bulk_formatter_fn,
        'detail_url': detail_url_name,
        'access_filter': access_filter,
        'filter_fn': filter_fn,
        'scope_fn': scope_fn,
    }


def get_registry():
    """返回当前注册表（供 MaterialAutocompleteView 使用）。"""
    return _registry


def make_autocomplete_access_filter(access_mixin_class):
    """
    创建 autocomplete 权限过滤函数的工厂方法。

    直接接收 AccessMixin 子类，自动读取其 L1/L4/L5 类属性，
    避免手动配置与 AccessMixin 不一致。

    Args:
        access_mixin_class: UnifiedAccessMixin 子类（如 BasicResearchAccessMixin）。
                           传入 None 返回 None（不启用权限过滤）。

    Returns:
        函数 (user, queryset) -> queryset，或 None
        — superuser 直接返回原 queryset
        — L1 不匹配抛出 PermissionDenied（视图捕获后返回空列表）
        — bypass_role_groups 命中 → 原样返回
        — 所有者隔离 → 仅 owner；探测不到 owner 字段 → qs.none()（fail-closed）
        — L4 过滤到当前用户部门的拥有者
        — L5 过滤到当前用户同工作组的拥有者（含本人 + 未分配组的孤立用户）
        — L4/L5 尊重 l4/l5_bypass_min_level 等级跳过，与 UnifiedAccessMixin 一致

    用法:
        from app_basic_research.mixins import BasicResearchAccessMixin
        access_filter = make_autocomplete_access_filter(BasicResearchAccessMixin)
    """
    if access_mixin_class is None:
        return None

    from django.core.exceptions import PermissionDenied
    from django.db.models import Q, Exists, OuterRef
    import logging

    logger = logging.getLogger(__name__)

    # 从 AccessMixin 类属性自动提取权限配置
    # module_code 模式：从 DB 动态读取；否则从 class attribute 读取
    module_code = getattr(access_mixin_class, 'module_code', None)
    user_link_fields = getattr(access_mixin_class, 'user_link_fields', [])

    def _detect_user_link_field(model):
        """与 UnifiedAccessMixin._detect_user_link_field 同语义：按顺序精确匹配字段名。

        不能退化成 user_link_fields[0]：多字段 mixin（如 ['manager', 'creator']）
        需要按模型实际存在的字段解析，否则会筛到不存在的字段上。
        """
        model_fields = {f.name for f in model._meta.get_fields()}
        for field in user_link_fields:
            if field in model_fields:
                return field
        return None

    def _filter(user, qs):
        if user.is_superuser:
            return qs

        # L1: 角色白名单 — module_code 模式从 DB 读取，否则从 class attribute
        if module_code:
            from app_user.services.identity_service import IdentityService
            cfg = IdentityService.get_module_config(module_code)
            role_codes = cfg['role_codes']
            do_l4 = cfg['enforce_dept_isolation']
            do_l5 = cfg['enforce_group_isolation']
            # 等级跳过：与引擎一致（现状这里没读，导致高职级用户在补全里仍被过滤）
            l4_bypass = cfg.get('l4_bypass_min_level')
            l5_bypass = cfg.get('l5_bypass_min_level')
            # 新键一律 .get()：滚动发布期间旧 worker 只返回 6 键 dict
            owner_isolation = cfg.get('enforce_owner_isolation', False)
            bypass_codes = cfg.get('bypass_role_codes') or []
        else:
            role_codes = getattr(access_mixin_class, 'identity_required', [])
            do_l4 = getattr(access_mixin_class, 'enforce_dept_isolation', False)
            do_l5 = getattr(access_mixin_class, 'enforce_group_isolation', False)
            l4_bypass = l5_bypass = None
            owner_isolation = getattr(access_mixin_class, 'enforce_owner_isolation', False)
            bypass_codes = getattr(access_mixin_class, 'bypass_role_codes', []) or []

        if role_codes:
            # 已配置角色白名单 → 按配置检查
            if user.user_type_id not in role_codes:
                raise PermissionDenied()
        elif module_code:
            # 已配置 ModuleAccessConfig 但无 role_groups → 拒绝访问（与 has_permission() 保持一致）
            raise PermissionDenied()
        # 未配置 module_code 且 role_codes 为空 → 不限制（兼容旧行为）

        # bypass_role_groups：跳过全部数据隔离（优先级仅次于超管）
        if bypass_codes and user.user_type_id in bypass_codes:
            return qs

        user_link_field = _detect_user_link_field(qs.model)

        # 所有者隔离：fail-closed，与引擎一致
        if owner_isolation:
            if not user_link_field:
                logger.warning(
                    "autocomplete: model %s has no matching user_link_field (%s) "
                    "but enforce_owner_isolation is ON. Returning empty queryset.",
                    qs.model.__name__, user_link_fields,
                )
                return qs.none()
            return qs.filter(**{user_link_field: user})

        # L4/L5 分层：等级达到跳过门槛则该层不过滤
        skip_l4 = bool(l4_bypass and user.user_level >= l4_bypass)
        skip_l5 = bool(l5_bypass and user.user_level >= l5_bypass)

        # L4: 部门隔离
        if do_l4 and not skip_l4 and user_link_field:
            if user.department:
                qs = qs.filter(**{f'{user_link_field}__department': user.department})
            else:
                qs = qs.filter(**{user_link_field: user})

        # L5: 工作组隔离
        if do_l5 and not skip_l5 and user_link_field:
            from app_user.models import WorkGroup
            user_wg_ids = list(
                user.work_groups.filter(is_active=True).values_list('id', flat=True)
            )
            if user_wg_ids:
                qs = qs.filter(
                    Q(**{user_link_field: user}) |
                    Q(**{
                        f'{user_link_field}__work_groups__id__in': user_wg_ids,
                        f'{user_link_field}__work_groups__is_active': True,
                    })
                )
            else:
                owner_has_wg = WorkGroup.members.through.objects.filter(
                    user=OuterRef(user_link_field)
                )
                qs = qs.filter(
                    Q(**{user_link_field: user}) |
                    ~Q(Exists(owner_has_wg))
                )

        if (do_l4 and not skip_l4) or (do_l5 and not skip_l5):
            qs = qs.distinct()

        return qs

    return _filter
