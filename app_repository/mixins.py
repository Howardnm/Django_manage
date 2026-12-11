from django.core.exceptions import PermissionDenied
from django.db.models import Q
from app_user.mixins import UnifiedAccessMixin
from app_project.mixins import ProjectAccessMixin

class RepositoryAccessMixin(UnifiedAccessMixin):
    """档案中心权限管控 (双重负责制适配)。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'repository'
    module_name = '客户档案中心'
    module_description = (
        '客户档案中心。控制客户公司、主机厂、项目档案的增删改查与评分排行。'
        '双重负责制（业务部或研发部）。'
    )
    module_notes = """
【视图】13 个（app_repository/views/）
  · 客户公司 列表/新增/编辑/详情/评分排行（Customer.py）
  · 主机厂 OEM 列表/详情/新增/编辑（OEM.py）
  · 项目档案更新（ProjectRepository.py:21，写权限不走 mixin，用自有
    _check_repo_edit_permission：超管 / repo.project.manager_id / repo.salesperson_id）
  · 项目资料库详情、档案变更记录、客户与主机厂跨组搜索

【非视图消费点】
  · 附件：OEM（apps.py:67，分类 MATERIAL/TEST/QUALITY/OTHER）
    —— ProjectRepository 的附件走 project 模块（permission_parent_chain='project'）
  · 菜单：顶级「客户档案中心」+ 3 个子项（客户资料库 / 客户评分排行 / 主机厂库）
  · app_user/checks.py 标注本模块不适用 owner 隔离

【覆写方法】
  · get_queryset()（:17-48）：先 super() 的 L4/L5 隔离；超管直接返回；
    模型无 salesperson 字段直接返回；enforce_dept_isolation 为真时按
    salesperson__department OR project__manager__department 过滤
    （用户无部门则退化为 salesperson=user OR project__manager=user）
  · check_object_permission()（:50-89）：try super() → 捕获 PermissionDenied 后
    走双重负责制备选（业务 owner/部门 OR 研发 owner/部门）；
    对象无 salesperson 字段直接拒绝；都不命中拒绝「跨部门保护中」

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 旧描述讲「双重负责制」但 L4=关 → get_queryset 的双重负责制分支只在
    enforce_dept_isolation=True 时执行，**列表侧当前不生效**；
    只有 check_object_permission 的备选穿透在跑
  · 🔴 user_link_fields 含 'project__manager'（点号路径）→ 基类
    _detect_user_link_field 做精确字段名匹配，永远探测不到，实际只命中 salesperson。
    所以绝不能配 enforce_owner_isolation（会 fail-closed 返回空）
  · get_queryset 读的是 _resolve_config()['enforce_dept_isolation']，
    不读 _isolation_mode() → bypass_role_groups 命中者仍会被套部门过滤
  · 项目档案的编辑权限不走 check_edit_permission（基类不解析 project__manager，
    会把负责人误拒），由视图级 _check_repo_edit_permission 把关
"""
    user_link_fields = ['salesperson', 'project__manager']

    def get_queryset(self):
        """
        逻辑 = (L4/L5 部门/工作组隔离结果) AND 在此基础上叠加双重负责制过滤。
        自动探测模型是否支持 salesperson 字段，不支持则直接返回基类结果。
        """
        user = self.request.user
        qs = super().get_queryset()  # 先获取基类 L4/L5 隔离后的查询集

        if qs is None:
            return None

        if user.is_superuser:
            return qs

        # 探测模型是否包含 salesperson 字段，以决定是否执行双重负责制过滤
        if not hasattr(qs.model, 'salesperson'):
            return qs

        # 双重负责制：业务部（salesperson 所属部门）OR 研发部（project.manager 所属部门）
        if self._resolve_config()['enforce_dept_isolation']:
            if user.department:
                return qs.filter(
                    Q(salesperson__department=user.department) |
                    Q(project__manager__department=user.department)
                ).distinct()
            else:
                return qs.filter(
                    Q(salesperson=user) |
                    Q(project__manager=user)
                ).distinct()

        return qs

    def check_object_permission(self, obj):
        """
        对象级检查：
        逻辑 = 基类标准化检查 OR 双重负责制穿透
        """
        user = self.request.user
        if user.is_superuser:
            return True

        # 1. 调用基类的标准化检查（owner 等价 + L4/L5 部门/工作组）
        try:
            return super().check_object_permission(obj)
        except PermissionDenied:
            pass  # 基类不通过，尝试双重负责制备选

        # 2. 备选：双重负责制穿透检查
        if not hasattr(obj, 'salesperson'):
            # 没有 salesperson 字段的对象，无法走双重负责制逻辑，直接拒绝
            raise PermissionDenied("您的账号无权操作该档案（无法匹配双重负责制）")

        is_sales_dept = (
            user.department
            and getattr(obj.salesperson, 'department', None) == user.department
        )
        is_sales_owner = (obj.salesperson == user)

        project = getattr(obj, 'project', None)
        if project:
            is_rnd_dept = (
                user.department
                and getattr(project.manager, 'department', None) == user.department
            )
            is_rnd_owner = (project.manager == user)
        else:
            is_rnd_dept = is_rnd_owner = False

        if not (is_sales_owner or is_sales_dept or is_rnd_owner or is_rnd_dept):
            raise PermissionDenied("您的账号无权操作该档案（跨部门保护中）")

        return True


class ProjectRepositoryFileAccessMixin(ProjectAccessMixin):
    """项目仓库附件权限（按项目访问 + 写操作仅限负责人）。

    查看/下载：沿用 ProjectAccessMixin 的项目访问（负责人 + 协同/销售成员）。
    上传/删除：仅项目负责人（obj.manager）可执行。
    依赖 PermissionAdapter 在调用前注入 self.action（'view' | 'add' | 'delete'）。
    """

    def check_object_permission(self, obj):
        user = self.request.user
        if user.is_superuser:
            return True

        action = getattr(self, 'action', 'view')
        if action in ('add', 'delete'):
            if getattr(obj, 'manager', None) != user:
                raise PermissionDenied("仅项目负责人可上传/删除该附件")
            return True

        return super().check_object_permission(obj)
