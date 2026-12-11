"""通用权限 Mixin 模块。

遵循 L1~L5 权限规范，继承 UnifiedAccessMixin 复用全套权限逻辑。
权限由超管在 Admin 后台通过 ModuleAccessConfig 动态配置。

导出: InternalUserRequiredMixin。
"""

from app_user.mixins import UnifiedAccessMixin


class InternalUserRequiredMixin(UnifiedAccessMixin):
    """通用 API 视图权限控制 Mixin，继承 UnifiedAccessMixin 复用 L1~L5 安全模型。

    权限来源（优先级从高到低）：
        1. 超管 → 直接放行
        2. ModuleAccessConfig (DB) 已配置 → 走父类完整 L1→L2→L3 检查
        3. 回退规则 → 未配置时，检查 user.user_type.is_internal

    module_code 已在 Mixin 中声明，子类无需重复声明：
        class UserTreeAPIView(InternalUserRequiredMixin, View):
            pass
    """

    module_code = 'common.user_tree'
    module_name = '用户树'
    module_description = (
        '用户树 API。控制组织架构人员树接口（部门→工作组→人员、评审组）。'
        '不做数据隔离。'
    )
    module_notes = """
【视图】1 个（common_utils/views.py:113 UserTreeAPIView）
  · 组织架构人员树 API（Department → WorkGroup → User + ReviewGroup + 未分配用户）
  · 路由 common_utils/urls.py:14 的 user_tree_api
  · permission_required 未声明 → 继承 []

【非视图消费点】无（不注册自动补全 / 附件 / 菜单）

【覆写方法】
  · has_permission()（:33-63）：已配 role_codes → super().has_permission()
    （补全 L2/L3）；module_code 在 DB 有记录但 role_groups 空 → 拒绝（E3）；
    DB 完全无记录 → 回退 IdentityService.get_internal_role_codes() 的 is_internal 检查
  · 类属性 enforce_dept_isolation=False / enforce_group_isolation=False（:30-31）
    —— module_code 模式下不生效，仅静态回退用

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 全部 6 个角色组（配色/注塑/挤出/研发工程师/研发管理层/测试）
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 「未配置时回退 is_internal」这条 fallback 分支是本 mixin 独有的 ——
    与其他模块「role_groups 留空 = fail-closed」的行为不同
  · 已被配置后（DB 有记录），role_groups 为空即拒绝，不会回退
"""

    # 通用 API 视图不涉及 L4/L5 数据隔离
    enforce_dept_isolation = False
    enforce_group_isolation = False

    def has_permission(self):
        """准入判定：超管已配置 → 走父类 L1→L2→L3；未配置 → 回退 is_internal。

        修复 A1: 已配置时调用 super().has_permission() 补全 L2/L3 检查。
        修复 E3: 已配置但无 role_groups 时拒绝访问（而非回退）。
        """
        user = self.request.user

        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True

        cfg = self._resolve_config()
        role_codes = cfg['role_codes']

        if role_codes:
            # 超管已配置 L1 角色白名单 → 走父类完整 L1→L2→L3 检查
            return super().has_permission()
        else:
            # role_codes 为空：检查是否已有 ModuleAccessConfig 记录
            from app_user.services.identity_service import IdentityService
            configs = IdentityService.get_all_module_configs()

            if self.module_code in configs:
                # 已配置但无 role_groups → 拒绝所有非超管用户（修复 E3）
                return False

            # 未配置 ModuleAccessConfig → 回退到 is_internal 检查
            internal_codes = IdentityService.get_internal_role_codes()
            return user.user_type_id in internal_codes