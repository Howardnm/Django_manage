from django.core.exceptions import PermissionDenied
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
  · 有 project 的模型（ProjectRepository）：列表和对象级转给 ProjectAccessMixin。
    能看/能改项目，就能看/能改档案。跟的是项目模块的 share_read / share_edit / L4 / edit_mode
  · 没有 project 的（Customer、OEM）：只走基类，用档案模块自己的配置
  · ProjectRepositoryFileAccessMixin 不再写死「仅负责人可上传」。查看走项目可见性，
    上传/删除的编辑权由附件适配器调用 check_edit_permission

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=open
  无 l4/l5_bypass_min_level

【注意】
  · 项目档案跟随项目模块，不看档案自己的 L4。只写在 salesperson 上、又不是项目参与人的人打不开档案
  · 客户/主机厂没有 owner。档案模块自己开所有者隔离会把这两张表滤空
  · 视图 ProjectRepositoryUpdateView 仍有手写的「业务员可改」，但对象级若已拒绝就走不到
"""
    user_link_fields = ['salesperson']

    def _project_access(self):
        """用项目模块的配置和协同成员开关裁决，不看档案模块自己的开关。"""
        from app_project.models import Project
        checker = ProjectAccessMixin()
        checker.request = self.request
        checker.model = Project
        checker.queryset = None
        return checker

    def _unsliced_queryset(self):
        if getattr(self, 'queryset', None) is not None:
            return self.queryset.all()
        if getattr(self, 'model', None) is not None:
            return self.model.objects.all()
        return None

    def get_queryset(self):
        qs = self._unsliced_queryset()
        if qs is None:
            return None
        if not hasattr(qs.model, 'project'):
            return self.apply_isolation(qs)
        visible = self._project_access().get_queryset()
        return qs.filter(project__in=visible)

    def check_object_permission(self, obj):
        if not hasattr(obj, 'project'):
            return super().check_object_permission(obj)
        project = obj.project
        if project is None:
            raise PermissionDenied("该档案未关联项目")
        return self._project_access().check_object_permission(project)

    def check_edit_permission(self, obj):
        if not hasattr(obj, 'project'):
            return super().check_edit_permission(obj)
        project = obj.project
        if project is None:
            raise PermissionDenied("该档案未关联项目")
        return self._project_access().check_edit_permission(project)


class ProjectRepositoryFileAccessMixin(ProjectAccessMixin):
    """项目档案附件。父对象经 permission_parent_chain 解析为 Project。

    查看走项目可见性（含共享只读）。上传/删除由附件适配器再调
    check_edit_permission，跟项目的 edit_mode 和共享编辑。
    """
