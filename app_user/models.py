"""app_user 数据模型。

导出: UserRole, RoleGroup, ModuleAccessConfig, SidebarModule, SidebarSubItem,
      PermissionGroup, Subsidiary, Department, OrgRole,
      OrgRoleAssignment, ReviewGroup, WorkGroup, User, ServiceApiKey。"""

import uuid
from django.db import models
from django.contrib.auth.models import AbstractUser, Group as AuthGroup


class PermissionGroup(AuthGroup):
    """[L3 权限容器] Django 原生权限组：管理各模块的增删改查权限码，在准入链最后被校验。"""
    class Meta:
        proxy = True
        app_label = 'app_user'
        verbose_name = '[L3 权限容器] 权限角色组'
        verbose_name_plural = '[L3 权限容器] 权限角色组'


class Subsidiary(models.Model):
    """子公司/基地模型。用于标识员工所属的法人实体或办公基地，便于按子公司维度统计。"""
    name = models.CharField("子公司名称", max_length=50, unique=True)
    code = models.CharField("子公司编码", max_length=20, blank=True, help_text="用于系统内部逻辑识别")
    description = models.TextField("描述", blank=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "子公司/基地"
        verbose_name_plural = "子公司/基地"
        ordering = ['name']

    def __str__(self):
        """返回子公司名称。"""
        return self.name


class Department(models.Model):
    """
    组织架构/部门模型
    用于逻辑分组，控制数据隔离
    """
    name = models.CharField("部门名称", max_length=50, unique=True)
    code = models.CharField("部门编码", max_length=20, blank=True, help_text="用于系统内部逻辑识别")
    description = models.TextField("部门描述", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        """返回部门名称。"""
        return self.name

    class Meta:
        verbose_name = "[L4] 部门"
        verbose_name_plural = "[L4] 部门"


class OrgRole(models.Model):
    """组织角色定义。定义"组长"、"部门经理"、"基地总经理"等角色及其查找作用域。
    BPMN 工作流通过 WorkflowTaskConfig 关联到此处定义的角色编码。"""

    class Scope(models.TextChoices):
        WORKGROUP = 'workgroup', '工作组级 — 在发起人的工作组中查找该角色'
        DEPARTMENT = 'department', '部门级 — 在发起人的部门中查找该角色'
        SUBSIDIARY = 'subsidiary', '子公司/基地级 — 在发起人的子公司中查找该角色'

    code = models.CharField(
        "角色编码", max_length=50, unique=True,
        help_text=(
            "① 全局唯一标识符，建议用小写英文下划线命名。"
            "② 例如：'group_leader'（组长）、'dept_manager'（部门经理）、'subsidiary_gm'（基地总经理）。"
            "③ 此编码将在 WorkflowTaskConfig 中被引用，请保持稳定不变。"
        ))
    name = models.CharField(
        "角色名称", max_length=50,
        help_text=(
            "① 显示用中文名称。"
            "② 例如：'组长'、'部门经理'、'基地总经理'。"
            "③ 此名称会出现在 Admin 下拉框和列表页中。"
        ))
    scope = models.CharField(
        "查找作用域", max_length=20, choices=Scope.choices,
        help_text=(
            "① 决定引擎在哪个组织层级查找该角色的负责人。\n"
            "② 工作组级：在工作流发起人所属的工作组中查找。\n"
            "③ 部门级：在发起人所属的部门中查找。\n"
            "④ 子公司级：在发起人所属的子公司/基地中查找。\n"
            "⑤ #操作指引：创建角色时，先想清楚这个角色的审批范围是什么层级。"
        ))
    allow_escalation = models.BooleanField(
        "允许逐级向上回退", default=True,
        help_text=(
            "① 开启后，如果在当前作用域找不到指派人，引擎会自动向上一级查找。\n"
            "② 回退链路：工作组 → 部门 → 子公司。\n"
            "③ 例如：「组长」scope=工作组级，某工作组未指派组长时 → 自动在部门级查找 → 仍未找到则在子公司级查找。\n"
            "④ 关闭后，找不到即返回空，走后续的 BPMN 属性 / 发起人兜底逻辑。\n"
            "⑤ #建议：一般保持开启，避免因某个组织单元漏配而导致审批中断。"
        ))
    description = models.TextField(
        "描述", blank=True,
        help_text="可选。补充说明该角色的审批职责和适用范围。")
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "[审批] 组织角色"
        verbose_name_plural = "[审批] 组织角色"
        ordering = ['scope', 'name']

    def __str__(self):
        """返回 '[作用域] 角色名称' 格式。"""
        return f"[{self.get_scope_display()}] {self.name}"


class OrgRoleAssignment(models.Model):
    """用户在特定组织单元中的角色指派。
    例如: 张三 在 配方组 担任 组长；李四 在 研发中心 担任 部门经理。"""

    role = models.ForeignKey(
        OrgRole, on_delete=models.CASCADE, verbose_name="角色",
        help_text=(
            "① 选择要指派的组织角色。\n"
            "② 所选角色的「查找作用域」决定了你需要填写下方哪个组织单元字段。\n"
            "③ #操作指引：先在上方「组织角色」中定义好角色，再来这里做人员指派。"
        ))
    user = models.ForeignKey(
        'User', on_delete=models.CASCADE,
        related_name='org_role_assignments', verbose_name="用户",
        help_text="被指派为该角色负责人的用户。")

    # 三级作用域 — 根据 role.scope 决定填写哪个字段
    subsidiary = models.ForeignKey(
        'Subsidiary', on_delete=models.CASCADE,
        null=True, blank=True, verbose_name="所属子公司",
        help_text=(
            "① 仅当角色的「查找作用域」为「子公司级」时需要填写。\n"
            "② 例如：角色=基地总经理，此处选择「上海总部」。\n"
            "③ #操作指引：先在下方「子公司/基地」管理中创建子公司记录。"
        ))
    department = models.ForeignKey(
        'Department', on_delete=models.CASCADE,
        null=True, blank=True, verbose_name="所属部门",
        help_text=(
            "① 仅当角色的「查找作用域」为「部门级」时需要填写。\n"
            "② 例如：角色=部门经理，此处选择「研发中心」。\n"
            "③ #操作指引：先在下方「[L4] 部门」管理中创建部门记录。"
        ))
    workgroup = models.ForeignKey(
        'WorkGroup', on_delete=models.CASCADE,
        null=True, blank=True, verbose_name="所属工作组",
        help_text=(
            "① 仅当角色的「查找作用域」为「工作组级」时需要填写。\n"
            "② 例如：角色=组长，此处选择「配方组」。\n"
            "③ #操作指引：先在下方「[L5] 工作组」管理中创建工作组记录。"
        ))

    is_primary = models.BooleanField(
        "主负责人", default=True,
        help_text=(
            "① 同一角色在同一组织单元可以有多个指派（如正副职）。\n"
            "② 勾选「主负责人」的用户会优先被引擎匹配。\n"
            "③ 如果该角色只需要一个人，保持勾选即可。"
        ))
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "[审批] 组织角色指派"
        verbose_name_plural = "[审批] 组织角色指派"
        constraints = [
            models.UniqueConstraint(
                fields=['role', 'user', 'subsidiary'],
                name='unique_role_user_subsidiary',
            ),
            models.UniqueConstraint(
                fields=['role', 'user', 'department'],
                name='unique_role_user_department',
            ),
            models.UniqueConstraint(
                fields=['role', 'user', 'workgroup'],
                name='unique_role_user_workgroup',
            ),
        ]

    def clean(self):
        """校验：填写的组织单元层级必须匹配 role.scope。"""
        from django.core.exceptions import ValidationError
        if self.role.scope == 'workgroup' and not self.workgroup:
            raise ValidationError("工作组级角色必须指定 workgroup")
        if self.role.scope == 'department' and not self.department:
            raise ValidationError("部门级角色必须指定 department")
        if self.role.scope == 'subsidiary' and not self.subsidiary:
            raise ValidationError("子公司级角色必须指定 subsidiary")

    def __str__(self):
        """返回 '组织单元 → 角色: 用户名' 格式。"""
        unit = self.workgroup or self.department or self.subsidiary
        return f"{unit} → {self.role.name}: {self.user.username}"


class ReviewGroup(models.Model):
    """审核组：为工作流审批提供可管理的用户分组。"""
    name = models.CharField("组名称", max_length=150, unique=True)
    description = models.TextField("描述", blank=True)
    members = models.ManyToManyField(
        'User',
        related_name='review_groups',
        blank=True,
        verbose_name="组成员",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="所属部门",
        help_text="限定该审核组的部门作用域（留空表示跨部门）",
    )
    is_active = models.BooleanField("是否启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "[审批] 审核组"
        verbose_name_plural = "[审批] 审核组"
        ordering = ['name']

    def __str__(self):
        """返回审核组名称。"""
        return self.name


class WorkGroup(models.Model):
    """工作组：部门内部的团队划分，用于 L5 数据资产隔离。"""
    name = models.CharField("组名称", max_length=150)
    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        verbose_name="所属部门",
    )
    members = models.ManyToManyField(
        'User',
        related_name='work_groups',
        blank=True,
        verbose_name="组成员",
    )
    description = models.TextField("描述", blank=True)
    is_active = models.BooleanField("是否启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "[L5] 工作组"
        verbose_name_plural = "[L5] 工作组"
        ordering = ['department', 'name']
        unique_together = [('name', 'department')]

    def __str__(self):
        """返回 "[部门] 名称" 格式的字符串。"""
        return f"[{self.department.name}] {self.name}"


class UserRole(models.Model):
    """[L1] 用户角色定义 — 替代原 User.UserType 枚举。

    每个角色对应一个唯一的 code，作为权限判断的标识符。
    Admin 可随时新增、禁用角色，无需改代码或 migration。
    """
    code = models.CharField("角色编码", max_length=50, primary_key=True,
                            help_text="全局唯一标识符，如 'ENGINEER'、'SALES'。")
    name = models.CharField("角色名称", max_length=50,
                            help_text="如 '研发工程师'、'业务员'。")
    is_internal = models.BooleanField("内部角色", default=True,
                                      help_text="内部员工角色可登录管理系统；外部角色（客户/OEM）仅可访问电子手册。")
    sort_order = models.IntegerField("排序", default=0)
    is_active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "[L1] 用户角色"
        verbose_name_plural = "[L1] 用户角色"
        ordering = ['sort_order', 'code']

    def __eq__(self, other):
        """支持与字符串比较: user.user_type == 'ENGINEER' 正常工作。"""
        if isinstance(other, str):
            return self.code == other
        return super().__eq__(other)

    def __hash__(self):
        return hash(self.code)

    def __str__(self):
        return self.name


class User(AbstractUser):
    """
    自定义用户模型，集成了研发、工艺、销售、采购、管理等核心业务角色。
    """
    # --- 1. 核心权限决策字段 ---
    user_type = models.ForeignKey(
        UserRole, on_delete=models.PROTECT, verbose_name="用户角色",
        null=True, blank=True,
        help_text="决定 L1 角色白名单准入权限。留空则该用户无任何模块访问权限。"
    )
    user_level = models.PositiveIntegerField("用户等级", default=1)
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="所属部门")
    subsidiary = models.ForeignKey(
        'Subsidiary',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="所属子公司/基地",
        help_text="员工所在的子公司或办公基地（仅用于统计，不影响权限）",
    )

    # --- 外部系统核心识别码 (从业务表迁移至此) ---
    member_token = models.UUIDField("外部唯一令牌", default=uuid.uuid4, editable=False, unique=True)

    # --- 公司归属关联 ---
    associated_customer = models.ForeignKey('app_repository.Customer', on_delete=models.SET_NULL, null=True, blank=True, related_name='members', verbose_name="所属客户公司")
    associated_oem = models.ForeignKey('app_repository.OEM', on_delete=models.SET_NULL, null=True, blank=True, related_name='members', verbose_name="所属主机厂")

    job_title = models.CharField("职称/职位", max_length=50, blank=True)
    phone = models.CharField("个人电话", max_length=20, blank=True)
    employee_no = models.CharField(
        "工号", max_length=32, unique=True, null=True, blank=True,
        help_text="IT / HR 工号，管理系统登录账号，对应 JWT employeeNo。未填则无法登录管理系统，MCP 也无法用工号映射。",
    )
    email = models.EmailField("电子邮箱", unique=True,
                              help_text="必填且唯一。用于注册、找回密码和外部接口认证。历史缺失/重复邮箱已由迁移自动补齐。")
    address = models.CharField("联系地址", max_length=255, blank=True)
    description = models.TextField("个人备注", blank=True)

    mcp_api_key_enabled = models.BooleanField(
        "允许个人 MCP API Key", default=False,
        help_text="关闭后个人中心不能生成/刷新，已有 Key 立即失效。不影响 IT JWT。",
    )
    mcp_api_key_hash = models.CharField(
        max_length=64, unique=True, null=True, blank=True, editable=False,
    )
    mcp_api_key_prefix = models.CharField(
        "MCP Key 前缀", max_length=16, blank=True, editable=False,
    )
    mcp_api_key_expires_at = models.DateTimeField(
        "MCP Key 过期时间", null=True, blank=True,
    )

    class Meta:
        verbose_name = "用户"
        verbose_name_plural = "用户"

    def save(self, *args, **kwargs):
        """空工号 / 空 key 哈希存 NULL，避免多个空串撞 unique。"""
        if isinstance(self.employee_no, str):
            self.employee_no = self.employee_no.strip() or None
        if isinstance(self.mcp_api_key_hash, str):
            self.mcp_api_key_hash = self.mcp_api_key_hash.strip() or None
        super().save(*args, **kwargs)

    def __str__(self):
        """返回 "[部门] 角色 - 用户名" 格式。"""
        dept_str = f"[{self.department.name}]" if self.department else ""
        role_name = self.user_type.name if self.user_type_id else '未分配角色'
        return f"{dept_str} {role_name} - {self.username}"


# ============================================================
# 动态 RBAC 权限体系 — 以下模型替代原硬编码的 IdentityConfig / MenuModule / init_permissions
# ============================================================

class RoleGroup(models.Model):
    """[L1 分组] 角色分组 — 替代原 IdentityConfig 静态常量。

    将多个 UserRole 归入一个命名的权限组（如 TECH_CORE、RND_ONLY），
    然后通过 ModuleAccessConfig 分配给各业务模块。
    """
    code = models.CharField("分组编码", max_length=50, unique=True,
                            help_text="如 'TECH_CORE'、'RND_ONLY'。")
    name = models.CharField("分组名称", max_length=50,
                            help_text="如 '技术核心组'、'纯研发组'。")
    description = models.TextField("描述", blank=True)
    roles = models.ManyToManyField(UserRole, verbose_name="包含角色",
                                   related_name='groups',
                                   blank=True,
                                   help_text="本分组包含的角色。留空 = 空分组（引用它的模块将为 fail-closed，拒绝所有非超管用户访问）。")
    is_active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "[L1 分组] 角色分组"
        verbose_name_plural = "[L1 分组] 角色分组"
        ordering = ['code']

    def __str__(self):
        return f"{self.name} ({self.code})"


class EditMode(models.TextChoices):
    """对象级编辑权的隔离模式（与可见性的 _isolation_mode() 对称）。"""
    OWNER = 'owner', '仅数据所有者'
    DEPT = 'dept', '所有者或同部门'
    GROUP = 'group', '所有者或同工作组'
    OPEN = 'open', '准入即可编辑'
    OWNER_OR_ORPHAN = 'owner_or_orphan', '无所有者时放行，有所有者时仅本人'


class ModuleAccessConfig(models.Model):
    """[L1~L5 配置] 模块权限配置 — 核心枢纽。

    每个业务模块对应一条记录，声明：
    - 哪些 RoleGroup 可以访问（L1）
    - 最低用户等级（L2）
    - 是否启用部门隔离（L4）
    - 是否启用工作组隔离（L5）
    - 对象级编辑权的隔离模式（edit_mode）

    mixin 通过 module_code 查找对应记录，动态获取全部权限配置。
    """
    module_code = models.CharField("模块编码", max_length=80, unique=True,
                                   help_text="如 'formula'、'trial_production.extrusion_task'。")
    module_name = models.CharField("模块名称", max_length=50,
                                   help_text="如 '实验配方库'。")
    module_description = models.TextField("配置说明", blank=True, default='',
                                          help_text="该模块权限的一句话功能概括（列表页可读，建议 ≤120 字符）。由 sync_rbac_modules 从 mixin 声明的 module_description 覆盖同步。")
    module_notes = models.TextField(
        "技术详注", blank=True, default='',
        help_text="该模块权限的完整技术说明：控制的视图清单、非视图消费点"
                  "（自动补全/附件/MCP 工具/模板按钮显隐）、覆写方法语义、当前配置快照、已知陷阱。"
                  "由 sync_rbac_modules 从 mixin 的 module_notes 覆盖同步（代码是唯一真相）。",
    )
    role_groups = models.ManyToManyField(RoleGroup, verbose_name="允许访问的角色组",
                                         blank=True,
                                         help_text="用户所属角色在任一勾选组中即可访问本模块。"
                                                   "留空 = 拒绝所有非超管用户访问（fail-closed）。"
                                                   "「额外准入用户」命中时同样放行，两者是或关系。")
    allowed_users = models.ManyToManyField(
        'User', verbose_name="额外准入用户", blank=True,
        related_name='extra_module_access',
        help_text="点名的用户即使角色不在上方角色组里，也视同通过 L1 角色白名单。"
                  "不跳过 L2 等级和 L3 权限码，也不豁免数据隔离与编辑权。"
                  "留空 = 只按角色组准入。",
    )
    min_level = models.PositiveIntegerField("最低等级", default=1,
                                            help_text="L2 用户等级门槛。")
    enforce_dept_isolation = models.BooleanField("部门隔离 (L4)", default=True)
    enforce_group_isolation = models.BooleanField("工作组隔离 (L5)", default=False)
    l4_bypass_min_level = models.PositiveIntegerField(
        "部门隔离跳过等级(L4)", null=True, blank=True,
        help_text="用户等级 ≥ 该值则跳过 L4 部门隔离。留空或 0 = 不启用。",
    )
    l5_bypass_min_level = models.PositiveIntegerField(
        "工作组隔离跳过等级(L5)", null=True, blank=True,
        help_text="用户等级 ≥ 该值则跳过 L5 工作组隔离。留空或 0 = 不启用。",
    )
    enforce_owner_isolation = models.BooleanField(
        "所有者隔离", default=False,
        help_text="最严格：仅数据所有者本人可见/可操作。优先级高于 L4/L5，开启后 L4/L5 门控失效。"
                  "探测不到 owner 字段时 fail-closed：列表返回空，对象级抛 PermissionDenied。"
                  "若同时打开「共享只读」，协同成员仍可查看，但其他人不行。",
    )
    edit_mode = models.CharField(
        "编辑隔离模式", max_length=20,
        choices=EditMode.choices, default=EditMode.OWNER,
        help_text="对象级编辑权。owner=仅所有者（默认）；dept=所有者或同部门；"
                  "group=所有者或同工作组；open=通过 L1-L3 准入即可改；"
                  "owner_or_orphan=无 owner 字段的记录放行、有 owner 的仅本人。"
                  "与 edit_role_groups 是 OR 关系：命中任一即放行。"
                  "探测不到 owner 时 owner/dept/group 一律拒绝（fail-closed）。"
                  "注意：bypass_role_groups 只跳过可见性，不豁免本检查。",
    )
    edit_role_groups = models.ManyToManyField(
        RoleGroup, verbose_name="可编辑的角色组", blank=True,
        related_name='edit_module_configs',
        help_text="命中任一组的角色，可越过「仅所有者可编辑」校验。"
                  "用于原材料/供应商等无归属的共享参考数据。留空 = 仅所有者可编辑。",
    )
    bypass_role_groups = models.ManyToManyField(
        RoleGroup, verbose_name="豁免数据隔离的角色组", blank=True,
        related_name='bypass_module_configs',
        help_text="命中任一组的角色，跳过全部数据隔离（L4/L5/所有者/项目视野），可见全部数据。"
                  "用于「车间共享 / 团队共享」。留空 = 不豁免。",
    )
    share_read = models.BooleanField(
        "共享只读", default=False,
        help_text="打开后，模块声明的协同成员可以查看记录，加在 L4/L5/所有者隔离的结果上。"
                  "关闭 = 不按协同成员放行。全开放或豁免隔离的角色本来就能看全部，此开关无额外效果。",
    )
    share_edit = models.BooleanField(
        "共享编辑", default=False,
        help_text="打开后，协同成员可以编辑，与编辑隔离模式、可编辑角色组是或关系。"
                  "必须同时打开共享只读，否则看不见记录，编辑开关无效。关闭 = 协同成员只读（若共享只读开着）。",
    )
    is_active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)
    updated_at = models.DateTimeField("更新时间", auto_now=True)

    class Meta:
        verbose_name = "[L1~L5] 模块权限配置"
        verbose_name_plural = "[L1~L5] 模块权限配置"
        ordering = ['module_code']

    def clean(self):
        """跨字段校验：L4 跳过等级 ≥ L5 跳过等级；所有者隔离与编辑放宽互斥。"""
        super().clean()
        from django.core.exceptions import ValidationError
        if (self.l4_bypass_min_level and self.l5_bypass_min_level
                and self.l4_bypass_min_level < self.l5_bypass_min_level):
            raise ValidationError({
                'l4_bypass_min_level': '部门隔离跳过等级(L4)必须大于等于工作组隔离跳过等级(L5)。',
            })
        # 所有者隔离 = 最严格可见性，此时放宽编辑权会造成「看不见却能改」的绕过
        # （部分写路径/附件适配器只调 check_edit_permission，不调 check_object_permission）。
        if self.enforce_owner_isolation and self.edit_mode != EditMode.OWNER:
            raise ValidationError({
                'edit_mode': '开启所有者隔离时，编辑隔离模式只能是「仅数据所有者」——'
                             '非所有者看不见该记录，放宽编辑权只会造成越权。',
            })
        if self.share_edit and not self.share_read:
            raise ValidationError({
                'share_edit': '打开共享编辑必须同时打开共享只读，否则协同成员看不见记录，编辑开关无效。',
            })

    def __str__(self):
        return f"{self.module_name} ({self.module_code})"


class SidebarModule(models.Model):
    """[菜单] 侧边栏模块 — 替代原 MenuModule.get_*() 静态方法。

    每个顶级菜单项对应一条记录，通过 module_access 关联到 ModuleAccessConfig，
    共用同一套 L1 角色白名单，确保菜单可见性与视图层权限一致。
    """
    code = models.CharField("菜单编码", max_length=50, unique=True,
                            help_text="如 'dashboard'、'formula'。")
    name = models.CharField("菜单名称", max_length=50)
    icon = models.CharField("图标", max_length=50,
                            help_text="Tabler Icons 类名，不含 'ti-' 前缀，如 'ti-test-pipe' 写 'test-pipe'。")
    url_name = models.CharField("URL 名称", max_length=200,
                                help_text="Django URL name，用于 reverse() 解析。")
    module_access = models.ForeignKey(ModuleAccessConfig, on_delete=models.SET_NULL,
                                      null=True, blank=True, verbose_name="关联权限配置",
                                      help_text="共用 ModuleAccessConfig 的 L1 角色白名单。")
    sort_order = models.IntegerField("排序", default=0)
    is_active = models.BooleanField("启用", default=True)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "[菜单] 侧边栏模块"
        verbose_name_plural = "[菜单] 侧边栏模块"
        ordering = ['sort_order', 'code']

    def __str__(self):
        return self.name


class SidebarSubItem(models.Model):
    """[菜单] 侧边栏子项 — 替代原子菜单 dict。

    支持独立覆盖 L1（窄于模块级）、L2（min_level）、L3（Django 权限码）。
    """
    module = models.ForeignKey(SidebarModule, on_delete=models.CASCADE,
                               related_name='sub_items', verbose_name="所属模块")
    name = models.CharField("子项名称", max_length=50)
    url_name = models.CharField("URL 名称", max_length=200)
    role_groups = models.ManyToManyField(RoleGroup, blank=True, verbose_name="L1 角色覆盖",
                                         related_name="sub_items",
                                         help_text="任一勾选组命中即对本子项可见。留空则继承父模块的可见角色。")
    min_level = models.PositiveIntegerField("最低等级 (L2)", null=True, blank=True,
                                            help_text="留空则不检查等级。")
    permissions = models.JSONField("权限码 (L3)", default=list, blank=True,
                                   help_text="Django 权限码列表，如 ['app_formula.view_labformula']。")
    sort_order = models.IntegerField("排序", default=0)
    is_active = models.BooleanField("启用", default=True)

    class Meta:
        verbose_name = "[菜单] 侧边栏子项"
        verbose_name_plural = "[菜单] 侧边栏子项"
        ordering = ['module', 'sort_order']

    def __str__(self):
        return f"{self.module.name} > {self.name}"


class ServiceApiKey(models.Model):
    """CRM 等外部系统调用目录 API 的服务端密钥。

    不挂到 User，避免这把钥匙能登录后台。expires_at 为空表示永不过期。
    明文只在生成时出现一次，库里只存 SHA-256。
    """

    name = models.CharField("名称", max_length=100, help_text="例如：CRM 官网")
    key_prefix = models.CharField("密钥前缀", max_length=16, editable=False)
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    is_active = models.BooleanField("启用", default=True)
    expires_at = models.DateTimeField(
        "过期时间", null=True, blank=True,
        help_text="留空表示永不过期。填写后到期即拒绝。",
    )
    last_used_at = models.DateTimeField("最近使用", null=True, blank=True, editable=False)
    created_at = models.DateTimeField("创建时间", auto_now_add=True)

    class Meta:
        verbose_name = "服务端 API 密钥"
        verbose_name_plural = "服务端 API 密钥"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.name} ({self.key_prefix})"


