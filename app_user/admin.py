"""Django Admin 配置。注册全部 app_user 模型的管理界面。"""

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.auth.admin import UserAdmin, GroupAdmin
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import Group
from django.shortcuts import render
from .models import (
    User, Department, Subsidiary, OrgRole, OrgRoleAssignment,
    ReviewGroup, WorkGroup, PermissionGroup,
    UserRole, RoleGroup, ModuleAccessConfig,
    SidebarModule, SidebarSubItem, ServiceApiKey,
)
from .services.service_api_key import issue_token, rotate_service_api_key

admin.site.unregister(Group)


class PermissionGroupForm(forms.ModelForm):
    """自定义表单，显式声明 user_set 反向 M2M 字段。"""
    user_set = forms.ModelMultipleChoiceField(
        queryset=User.objects.all().order_by('username'),
        required=False,
        widget=FilteredSelectMultiple('用户', False),
    )

    class Meta:
        model = PermissionGroup
        fields = '__all__'


@admin.register(PermissionGroup)
class PermissionGroupAdmin(GroupAdmin):
    """PermissionGroup（auth.Group 代理）的 Admin 配置。

    分组详情页可同时管理：组成员 + Django 权限码。
    """
    form = PermissionGroupForm
    fieldsets = (
        (None, {'fields': ('name',)}),
        ('组成员', {'fields': ('user_set',)}),
        ('权限码', {'fields': ('permissions',)}),
    )
    filter_horizontal = ('permissions',)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if obj:
            form.base_fields['user_set'].initial = obj.user_set.all()
        return form

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        obj.user_set.set(form.cleaned_data.get('user_set', []))


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    """Department 的 Admin 配置：列表显示 name/code/description/created_at，支持搜索和排序。"""
    list_display = ('name', 'code', 'description', 'created_at')
    search_fields = ('name', 'code')
    ordering = ('name',)


@admin.register(Subsidiary)
class SubsidiaryAdmin(admin.ModelAdmin):
    """Subsidiary 的 Admin 配置：列表显示 name/code/description/created_at，支持搜索和排序。"""
    list_display = ('name', 'code', 'description', 'created_at')
    search_fields = ('name', 'code')
    ordering = ('name',)
    fieldsets = (
        (None, {
            'fields': ('name', 'code', 'description'),
        }),
    )


class OrgRoleAssignmentInline(admin.TabularInline):
    """OrgRole 的内联指派编辑器。在角色详情页直接管理所有指派。"""
    model = OrgRoleAssignment
    extra = 1
    fields = ('user', 'workgroup', 'department', 'subsidiary', 'is_primary')
    autocomplete_fields = ('user',)
    verbose_name = "角色人员指派"
    verbose_name_plural = "角色人员指派（在此直接添加/编辑该角色在各组织单元中的负责人）"


@admin.register(OrgRole)
class OrgRoleAdmin(admin.ModelAdmin):
    """OrgRole 的 Admin 配置。支持内联编辑角色指派 + 组织架构总览矩阵。

    操作指引：
        第一步：在此创建组织角色（如「组长」「部门经理」）
        第二步：在下方 inline 表格中将人员指派到具体的组织单元
        第三步：到 app_workflow →「Task 节点配置」中关联 task_id 与组织角色
        第四步：点击右上角「组织架构总览」查看完整的指派矩阵
    """
    list_display = ('code', 'name', 'scope', 'allow_escalation', 'description', 'created_at')
    list_filter = ('scope',)
    search_fields = ('code', 'name')
    ordering = ('scope', 'name')
    inlines = [OrgRoleAssignmentInline]
    fieldsets = (
        ('角色基本信息', {
            'fields': ('code', 'name', 'scope', 'allow_escalation'),
        }),
        ('补充说明', {
            'fields': ('description',),
        }),
    )

    # ── 自定义 URL ──────────────────────────────────────────

    def get_urls(self):
        """注入自定义 URL：说明页 + 组织架构总览矩阵。"""
        from django.urls import path
        urls = super().get_urls()
        custom_urls = [
            path('overview/', self.admin_site.admin_view(self.org_role_overview_view),
                 name='app_user_org_role_overview'),
            path('org-matrix/', self.admin_site.admin_view(self.org_structure_matrix_view),
                 name='app_user_org_structure_matrix'),
        ]
        return custom_urls + urls

    def org_role_overview_view(self, request):
        """组织角色体系说明页。"""
        context = {
            **self.admin_site.each_context(request),
            'title': '组织角色体系 — 说明',
            'opts': self.model._meta,
        }
        return render(request, 'admin/app_user/org_role_overview.html', context)

    def org_structure_matrix_view(self, request):
        """组织架构总览矩阵视图 — 按作用域分段展示。

        三个独立区块：
            — 子公司/基地级角色 × 子公司列
            — 部门级角色 × 部门列
            — 工作组级角色 × 工作组列
        每个角色只展示其作用域匹配的组织单元，不会出现无关列。
        """
        # ── 预加载所有指派 ──
        all_assignments = list(OrgRoleAssignment.objects.select_related(
            'role', 'user', 'subsidiary', 'department', 'workgroup',
        ))
        assignment_map = {}
        for a in all_assignments:
            if a.subsidiary:
                assignment_map[(a.role.code, 'subsidiary', a.subsidiary_id)] = a
            if a.department:
                assignment_map[(a.role.code, 'department', a.department_id)] = a
            if a.workgroup:
                assignment_map[(a.role.code, 'workgroup', a.workgroup_id)] = a

        # ── 构建三个作用域的独立数据 ──
        scope_configs = [
            {
                'scope': 'subsidiary',
                'label': '子公司 / 基地级角色',
                'units': [
                    {'type': 'subsidiary', 'name': s.name, 'id': s.id,
                     'full_path': str(s), 'get_type_display': '子公司/基地'}
                    for s in Subsidiary.objects.all().order_by('name')
                ],
            },
            {
                'scope': 'department',
                'label': '部门级角色',
                'units': [
                    {'type': 'department', 'name': d.name, 'id': d.id,
                     'full_path': str(d), 'get_type_display': '部门'}
                    for d in Department.objects.all().order_by('name')
                ],
            },
            {
                'scope': 'workgroup',
                'label': '工作组级角色',
                'units': [
                    {'type': 'workgroup', 'name': wg.name, 'id': wg.id,
                     'full_path': f'{wg.department.name} ＞ {wg.name}',
                     'get_type_display': '工作组'}
                    for wg in WorkGroup.objects.filter(is_active=True)
                    .select_related('department').order_by('department__name', 'name')
                ],
            },
        ]

        # ── 为每个作用域构建角色行 ──
        total_assignments = 0
        total_cells = 0
        assigned_cells = 0

        for cfg in scope_configs:
            roles = list(OrgRole.objects.filter(scope=cfg['scope']).order_by('name'))
            cfg['roles'] = roles
            cfg['has_data'] = len(roles) > 0 and len(cfg['units']) > 0
            cfg['rows'] = []

            for role in roles:
                cells = []
                for unit in cfg['units']:
                    key = (role.code, unit['type'], unit['id'])
                    assignment = assignment_map.get(key)
                    cells.append({'assignment': assignment})
                    total_cells += 1
                    if assignment:
                        assigned_cells += 1

                cfg['rows'].append({
                    'name': role.name,
                    'code': role.code,
                    'scope': role.scope,
                    'allow_escalation': role.allow_escalation,
                    'get_scope_display': role.get_scope_display(),
                    'cells': cells,
                    'columns': cfg['units'],
                })
                total_assignments += OrgRoleAssignment.objects.filter(role=role).count()

        # ── 统计 ──
        stats = {
            'total_roles': OrgRole.objects.count(),
            'total_assignments': OrgRoleAssignment.objects.count(),
            'total_units': sum(len(c['units']) for c in scope_configs),
            'coverage': round(assigned_cells / max(total_cells, 1) * 100),
        }

        context = {
            **self.admin_site.each_context(request),
            'title': '组织架构总览 — 角色指派矩阵',
            'scope_configs': scope_configs,
            'stats': stats,
            'opts': self.model._meta,
        }
        return render(request, 'admin/app_user/org_structure_matrix.html', context)

    # ── Changelist 入口按钮 ──────────────────────────────────

    def changelist_view(self, request, extra_context=None):
        """在列表页顶部注入快捷入口。"""
        from django.urls import reverse
        from django.utils.html import format_html
        extra_context = extra_context or {}
        overview_url = reverse('admin:app_user_org_role_overview')
        extra_context['matrix_url'] = reverse('admin:app_user_org_structure_matrix')
        self.message_user(
            request,
            format_html(
                '💡 <a href="{}" style="font-weight:600;">点击查看「组织角色体系」说明</a>'
                ' &nbsp;|&nbsp;'
                '<a href="{}">组织架构总览矩阵</a>',
                overview_url,
                extra_context['matrix_url'],
            ),
            level='info',
        )
        return super().changelist_view(request, extra_context)


@admin.register(OrgRoleAssignment)
class OrgRoleAssignmentAdmin(admin.ModelAdmin):
    """OrgRoleAssignment 的 Admin 配置。列表显示角色-用户-组织单元映射。

    操作指引：
        在此将具体用户指派为某个组织单元的某个角色负责人。
        例如：张三 在「配方组」担任「组长」；李四 在「研发中心」担任「部门经理」。
    """
    list_display = ('role', 'user', 'get_org_unit', 'is_primary', 'created_at')
    list_filter = ('role', 'is_primary')
    search_fields = ('user__username', 'role__name', 'role__code')
    autocomplete_fields = ('user',)
    fieldsets = (
        ('角色与人员', {
            'fields': ('role', 'user'),
        }),
        ('组织单元归属', {
            'fields': ('subsidiary', 'department', 'workgroup'),
        }),
        ('指派属性', {
            'fields': ('is_primary',),
        }),
    )

    @admin.display(description='组织单元')
    def get_org_unit(self, obj):
        """返回该指派关联的组织单元名称。"""
        return str(obj.workgroup or obj.department or obj.subsidiary or '—')

    def changelist_view(self, request, extra_context=None):
        from django.urls import reverse
        from django.utils.html import format_html
        self.message_user(
            request,
            format_html(
                '💡 <a href="{}" style="font-weight:600;">点击查看「组织角色体系」说明</a>',
                reverse('admin:app_user_org_role_overview'),
            ),
            level='info',
        )
        return super().changelist_view(request, extra_context)


class AdminUserCreationForm(UserCreationForm):
    """Admin 新增用户表单：邮箱必填且唯一（作为登录账号）。"""
    email = forms.EmailField(label="邮箱", required=True)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def clean_email(self):
        """邮箱转小写并校验唯一性。Raises: ValidationError。Returns: 归一化后的邮箱。"""
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("该邮箱已被使用")
        return email


@admin.register(User)
class MyUserAdmin(UserAdmin):
    """自定义 User Admin。展示 L1~L5 五层权限字段，按权限模型分层组织 fieldsets。"""
    # L1 角色 / L2 等级 / L3 权限组 / L4 部门 / L5 工作组
    list_display = (
        'username', 'employee_no', 'email',
        'user_type',           # L1: 角色白名单
        'user_level',          # L2: 用户等级
        'get_groups',          # L3: Django 权限组（权限码容器）
        'subsidiary',          # 子公司/基地归属
        'department',          # L4: 部门数据隔离
        'get_work_groups',     # L5: 工作组数据隔离
        'mcp_api_key_enabled',
        'phone', 'is_staff',
    )
    list_filter = (
        'user_type', 'is_staff', 'is_superuser', 'is_active',
        'mcp_api_key_enabled', 'subsidiary', 'department',
    )
    
    # 在详情页管理 5D 权限和公司归属
    fieldsets = UserAdmin.fieldsets + (
        ('权限层级配置 (L1 角色 / L2 等级 / L4 部门)', {
            'fields': ('user_type', 'user_level', 'subsidiary', 'department'),
        }),
        ('业务归属 (External)', {
            'fields': ('associated_customer', 'associated_oem', 'member_token'),
        }),
        ('个人详细资料', {
            'fields': ('employee_no', 'job_title', 'phone', 'address', 'description'),
        }),
        ('MCP API Key', {
            'fields': ('mcp_api_key_enabled', 'mcp_api_key_prefix', 'mcp_api_key_expires_at'),
        }),
    )
    
    # 账号创建时的快捷字段
    add_form = AdminUserCreationForm  # 新增用户时邮箱必填且唯一
    add_fieldsets = (
        (None, {
            'fields': ('username', 'employee_no', 'email', 'password1', 'password2'),
        }),
        ('初始业务分配', {
            'fields': ('user_type', 'subsidiary', 'department', 'phone'),
        }),
    )

    search_fields = ('username', 'employee_no', 'first_name', 'last_name', 'email', 'phone')
    ordering = ('username',)
    readonly_fields = ('member_token', 'mcp_api_key_prefix', 'mcp_api_key_expires_at')

    @admin.display(description='[L3] 权限组')
    def get_groups(self, obj):
        """返回用户所属权限组的逗号分隔列表。Returns: 组名字符串或 '—'。"""
        groups = obj.groups.all()
        if not groups:
            return '—'
        return ', '.join(g.name for g in groups)

    @admin.display(description='[L5] 工作组')
    def get_work_groups(self, obj):
        """返回用户所属工作组的逗号分隔列表。Returns: 工作组名字符串或 '—'。"""
        wgs = obj.work_groups.filter(is_active=True)
        if not wgs:
            return '—'
        return ', '.join(wg.name for wg in wgs)


@admin.register(ReviewGroup)
class ReviewGroupAdmin(admin.ModelAdmin):
    """ReviewGroup 的 Admin 配置。"""
    list_display = ('name', 'department', 'is_active', 'member_count', 'created_at', 'updated_at')
    list_filter = ('is_active', 'department')
    search_fields = ('name', 'description')
    ordering = ('name',)
    filter_horizontal = ('members',)
    fieldsets = (
        ('基本信息', {
            'fields': ('name', 'description', 'is_active'),
        }),
        ('成员与范围', {
            'fields': ('members', 'department'),
        }),
    )

    @admin.display(description='成员数')
    def member_count(self, obj):
        """返回审核组成员数。Returns: 整数。"""
        return obj.members.count()

    def changelist_view(self, request, extra_context=None):
        from django.urls import reverse
        from django.utils.html import format_html
        self.message_user(
            request,
            format_html(
                '💡 <a href="{}" style="font-weight:600;">点击查看「组织角色体系」说明</a>',
                reverse('admin:app_user_org_role_overview'),
            ),
            level='info',
        )
        return super().changelist_view(request, extra_context)


@admin.register(WorkGroup)
class WorkGroupAdmin(admin.ModelAdmin):
    """WorkGroup 的 Admin 配置。"""
    list_display = ('name', 'department', 'is_active', 'member_count', 'created_at', 'updated_at')
    list_filter = ('is_active', 'department')
    search_fields = ('name', 'description')
    ordering = ('department', 'name',)
    filter_horizontal = ('members',)
    fieldsets = (
        ('基本信息', {'fields': ('name', 'department', 'description', 'is_active')}),
        ('组成员', {'fields': ('members',)}),
    )

    @admin.display(description='成员数')
    def member_count(self, obj):
        """返回工作组成员数。Returns: 整数。"""
        return obj.members.count()


# ============================================================
# 动态 RBAC 权限体系 — Admin 注册
# ============================================================
# 注意：RBAC 缓存失效统一由 app_user.signals 的 post_save / post_delete /
# m2m_changed 信号负责，覆盖 Admin 与 shell 等所有变更路径，
# 此处不再调用 IdentityService.invalidate_cache()，避免双重失效。

@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_internal', 'sort_order', 'is_active')
    list_filter = ('is_internal', 'is_active')
    search_fields = ('code', 'name')
    ordering = ('sort_order', 'code')


@admin.register(RoleGroup)
class RoleGroupAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active')
    search_fields = ('code', 'name')
    filter_horizontal = ('roles',)


@admin.register(ModuleAccessConfig)
class ModuleAccessConfigAdmin(admin.ModelAdmin):
    # ── 列表页：按控制颗粒度由粗到细排列 ──
    #   角色组级（L1 准入 → 豁免）→ 部门级（L4）→ 工作组级（L5）→ 个人级（所有者）
    #   → 写操作豁免（独立维度，单独收尾）
    list_display = ('module_code', 'module_name', 'module_description', 'is_active',
                    'role_group_codes', 'allowed_user_count', 'min_level',
                    'bypass_group_codes',
                    'enforce_dept_isolation', 'l4_bypass_min_level',
                    'enforce_group_isolation', 'l5_bypass_min_level',
                    'enforce_owner_isolation',
                    'share_read', 'share_edit',
                    'edit_mode',
                    'edit_group_codes')
    list_editable = ('l4_bypass_min_level', 'l5_bypass_min_level')
    # edit_mode 不放进 list_editable：批量误改编辑权的影响面比等级门槛大得多
    list_filter = ('is_active', 'enforce_dept_isolation', 'enforce_group_isolation',
                   'enforce_owner_isolation', 'edit_mode')
    # module_notes 加进 search_fields 便于按视图名搜模块；不进 list_display（列表页保持不变）
    search_fields = ('module_code', 'module_name', 'module_notes')
    filter_horizontal = ('role_groups', 'edit_role_groups', 'bypass_role_groups',
                         'allowed_users')

    # module_notes 只读：内容是 sync_rbac_modules 从 mixin 覆盖同步的（代码是唯一真相），
    # Admin 里改了下次 sync 会被覆盖。readonly_fields 会走 linebreaksbr() 渲染，
    # 换行保留、HTML 转义 —— 呈现为只读文档而非可编辑 textarea，更易读。
    readonly_fields = ('module_notes',)

    # ── 详情页：同样由粗到细分节 ──
    # 优先级（实际生效顺序）：超管 > bypass_role_groups > 所有者隔离 > L4/L5 分层 > 全开放。
    # 排列顺序（颗粒度）：角色组级 → 部门级 → 工作组级 → 个人级。
    fieldsets = (
        (None, {
            'fields': ('module_code', 'module_name', 'module_description', 'is_active'),
            'description': '模块标识。module_code 与 mixin 声明一致，由 sync_rbac_modules 维护。',
        }),
        ('技术详注（视图清单 / 非视图消费点 / 当前配置 / 已知陷阱）', {
            'fields': ('module_notes',),
            'classes': ('collapse',),
            'description': '只读，由 sync_rbac_modules 从 mixin 的 module_notes 覆盖同步'
                           '（代码是唯一真相，Admin 里改了下次 sync 会被覆盖）。'
                           '其中「当前配置」段是快照，以本页面其它字段的实际值为准。',
        }),
        ('L1 准入 · 角色组级（最粗：谁能进这个模块）', {
            'fields': ('role_groups',),
            'description': '命中任一勾选组的角色即可访问本模块。'
                           '留空 = 拒绝所有非超管用户（fail-closed）。',
        }),
        ('L1 准入 · 额外用户（点名放行，不改角色组）', {
            'fields': ('allowed_users',),
            'description': '点名的用户即使角色不在上方角色组里，也视同通过 L1。'
                           '与角色组是或关系，留空不影响现有角色组准入。'
                           '不跳过 L2 等级和 L3 权限码：被点名的人权限组里仍要有本模块的权限码，'
                           '否则菜单不出现、写操作 403。也不豁免数据隔离与编辑权。',
        }),
        ('L2 准入 · 用户等级', {
            'fields': ('min_level',),
            'description': '用户等级低于该值时拒绝准入。',
        }),
        ('隔离豁免 · 角色组级（跳过下面全部数据隔离）', {
            'fields': ('bypass_role_groups',),
            'description': '命中任一勾选组的角色跳过 L4/L5/所有者隔离及子类自定义的项目视野，'
                           '可见全部数据。用于「车间共享 / 团队共享」。'
                           '⚠️ 只影响【可见性】，不豁免【编辑权】。留空 = 不豁免。',
        }),
        ('L4 数据隔离 · 部门级', {
            'fields': ('enforce_dept_isolation', 'l4_bypass_min_level'),
            'description': '开启后只看本部门拥有的数据。'
                           '等级 ≥ 跳过门槛的用户不受此层约束。',
        }),
        ('L5 数据隔离 · 工作组级（比部门细）', {
            'fields': ('enforce_group_isolation', 'l5_bypass_min_level'),
            'description': '开启后只看本工作组拥有的数据（含本人与未分配组的孤立用户）。'
                           '等级 ≥ 跳过门槛的用户不受此层约束。',
        }),
        ('所有者隔离 · 个人级（最细：仅本人可见）', {
            'fields': ('enforce_owner_isolation',),
            'description': '优先级高于 L4/L5，开启后 L4/L5 门控失效。'
                           '探测不到 owner 字段时 fail-closed：列表返回空、对象级抛 PermissionDenied。'
                           '注意：project / repository 等做并集穿透的模块不适用本开关。'
                           '开启时 edit_mode 只能是「仅数据所有者」（clean() 会拦截其它取值）。',
        }),
        ('协同成员 · 共享只读 / 共享编辑', {
            'fields': ('share_read', 'share_edit'),
            'description': '只对在 mixin 里声明了成员关系的模块生效（项目、以及用项目成员做视野的配色/测试）。'
                           '共享只读：协同成员可以看，加在上面的隔离结果上。'
                           '共享编辑：协同成员可以改，和编辑模式是或关系；必须同时打开共享只读。'
                           '两个都关 = 不按协同成员放行。',
        }),
        ('写操作 · 编辑隔离模式（数据关系级）', {
            'fields': ('edit_mode',),
            'description': '写操作的对象级门槛，与可见性对称。'
                           'owner=仅数据所有者（默认）；dept=所有者或同部门；'
                           'group=所有者或同工作组；open=通过 L1~L3 准入即可编辑；'
                           'owner_or_orphan=无 owner 字段的记录放行、有 owner 的仅本人。'
                           '⚠️ 探测不到 owner 字段的模型（原材料/供应商/全局配置表/评分规则等）'
                           '必须用 open 或 owner_or_orphan，否则整个模块不可编辑。'
                           '⚠️ dept/group 会复用 L4/L5 的等级跳过门槛。'
                           '⚠️ 编辑权以可见性为前置：看不见的记录不可能被编辑。',
        }),
        ('写操作 · 编辑豁免（角色组级，独立维度）', {
            'fields': ('edit_role_groups',),
            'description': '命中任一勾选组的角色可越过「仅所有者可编辑」校验。'
                           '与上一节的 edit_mode 是【或】关系：任一命中即可编辑。'
                           '用于原材料/供应商等无归属的共享参考数据。留空 = 不豁免。',
        }),
    )

    @admin.display(description='准入角色组')
    def role_group_codes(self, obj):
        """M2M 不能直接进 list_display（admin.E109），用方法展示组名。

        展示 name 而非 code —— 超管看的是「研发工程师组」这种可读名，
        code（RND_Center_Engineer_Team）只在配权限码时用。
        """
        return '、'.join(obj.role_groups.values_list('name', flat=True)) or '—'

    @admin.display(description='额外准入')
    def allowed_user_count(self, obj):
        """名单人数。具体是谁在详情页看，列表只给规模。"""
        count = obj.allowed_users.count()
        return f'{count} 人' if count else '—'

    @admin.display(description='豁免隔离组')
    def bypass_group_codes(self, obj):
        return '、'.join(obj.bypass_role_groups.values_list('name', flat=True)) or '—'

    @admin.display(description='可编辑组')
    def edit_group_codes(self, obj):
        return '、'.join(obj.edit_role_groups.values_list('name', flat=True)) or '—'

    class Media:
        """列表页加宽「配置说明」列，避免长描述被挤成多行。"""
        css = {'all': ('css/admin/moduleaccessconfig.css',)}

    # ── 自定义 URL：权限体系说明页 ──

    def get_urls(self):
        from django.urls import path
        urls = super().get_urls()
        custom_urls = [
            path('overview/', self.admin_site.admin_view(self.rbac_overview_view),
                 name='app_user_rbac_overview'),
        ]
        return custom_urls + urls

    def rbac_overview_view(self, request):
        """权限管控中心 — 全套权限体系说明页。"""
        context = {
            **self.admin_site.each_context(request),
            'title': '权限管控中心 — 全套权限体系说明',
            'opts': self.model._meta,
        }
        return render(request, 'admin/app_user/rbac_overview.html', context)

    def changelist_view(self, request, extra_context=None):
        """在列表页顶部注入说明页链接。"""
        from django.urls import reverse
        from django.utils.html import format_html
        extra_context = extra_context or {}
        overview_url = reverse('admin:app_user_rbac_overview')
        self.message_user(
            request,
            format_html(
                '💡 <a href="{}" style="font-weight:600;">点击查看「权限管控中心」全套权限体系说明</a>',
                overview_url,
            ),
            level='info',
        )
        return super().changelist_view(request, extra_context)


class SidebarSubItemInline(admin.TabularInline):
    model = SidebarSubItem
    extra = 0
    can_delete = False
    fields = ('name', 'url_name', 'role_groups', 'min_level', 'permissions', 'sort_order', 'is_active')
    # menu_modules.py 控制的字段只读；管理员只能调整 role_groups / min_level / sort_order / is_active
    filter_horizontal = ('role_groups',)

    def has_add_permission(self, request, obj=None):
        return False
    readonly_fields = ('name', 'url_name', 'permissions')


@admin.register(SidebarModule)
class SidebarModuleAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'module_access', 'sort_order', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')
    # menu_modules.py 控制的字段只读；管理员只能调整 sort_order / is_active
    readonly_fields = ('code', 'name', 'icon', 'url_name', 'module_access')
    inlines = [SidebarSubItemInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ServiceApiKey)
class ServiceApiKeyAdmin(admin.ModelAdmin):
    """服务端 API 密钥。新建或轮换时明文只提示一次。"""

    list_display = ('name', 'key_prefix', 'is_active', 'expires_at', 'last_used_at', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('name', 'key_prefix')
    readonly_fields = ('key_prefix', 'last_used_at', 'created_at')
    fields = ('name', 'is_active', 'expires_at', 'key_prefix', 'last_used_at', 'created_at')
    actions = ('deactivate_keys', 'rotate_keys')

    def save_model(self, request, obj, form, change):
        token = None
        if not change:
            token = issue_token(obj)
        super().save_model(request, obj, form, change)
        if token:
            messages.warning(request, f"密钥明文只显示这一次，请立即复制：{token}")

    @admin.action(description='停用所选密钥')
    def deactivate_keys(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"已停用 {updated} 把密钥")

    @admin.action(description='轮换所选密钥（旧密钥立即失效）')
    def rotate_keys(self, request, queryset):
        for obj in queryset:
            token = rotate_service_api_key(obj)
            messages.warning(
                request,
                f"{obj.name}（{obj.key_prefix}）新密钥只显示这一次：{token}",
            )
