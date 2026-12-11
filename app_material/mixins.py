from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.utils.safestring import mark_safe

from app_user.mixins import UnifiedAccessMixin

class MaterialAccessMixin(UnifiedAccessMixin):
    """材料库模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'material'
    module_name = '材料成品库'
    module_description = (
        '材料成品库。控制成品材料增删改查与导入、五类字典维护、批量发布下架、TDS 导出。'
        '当前不做数据隔离。'
    )
    module_notes = """
【视图】23 个，跨 7 个子模块（app_material/views/）
  · 成品材料 列表/录入/编辑/详情、导入数据预填与落库、批量发布下架（Material.py）
  · TDS docx 导出（MaterialTds.py）
  · 五类字典各 3 个视图（List/Create/Update）：
    材料分类 MaterialType.py、材料特征 Characteristic.py、应用场景 Scenario.py、
    测试配置 TestConfig.py、测试分类 MetricCategory.py

【非视图消费点】
  · 自动补全 3 个 key（apps.py:27/79/142）：material、material_import、material_project
  · 附件：MaterialLibrary（apps.py:175，分类 TDS/MSDS/RoHS/UL/REACH/COC/SPEC/OTHER）
    + ApplicationScenario / MaterialType / MaterialCharacteristic 的背景图
    （apps.py:198 的 _register_background，各限 1 张）
  · MCP 工具：search_material_library、get_material_and_formulas
    （app_mcp_server/tools/materials.py:73,104）
  · 菜单：顶级「材料成品库」+ 6 个子菜单

【覆写方法】
  · check_publish_permission(obj, *, user_wg_ids, privileged)（:18-39，自定义方法，
    不替代 check_edit_permission）：放行 = 超管 OR privileged（material.management
    角色组）OR owner 本人 OR 与 owner 有启用工作组交集；否则拒绝
    「仅创建人、同工作组成员或管理层可发布/下架此材料。」
    唯一调用点：Material.py:470（批量发布/下架）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 研发工程师组 + 研发管理层组
  L4=关  L5=关  所有者隔离=关  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 旧描述写「按创建人(creator)隔离」与实际不符：L4/L5 全关 → 列表与详情
    无任何隔离，准入成员可见全部材料。owner 语义只在编辑路径
    （edit_mode=owner）与 check_publish_permission 生效
  · 🔴 edit_mode 保持 owner：Material.py:263/323 已有 2 处 check_edit_permission
    依赖 owner 语义，改 open 会放宽这两处
  · 附件 4 个父模型中 3 个（ApplicationScenario / MaterialType /
    MaterialCharacteristic）无 owner 字段 → 附件写动作的编辑检查默认关闭
    （AttachmentConfig.write_requires_edit_permission=False）
"""
    user_link_fields = ['creator']

    def check_publish_permission(self, obj, *, user_wg_ids, privileged):
        """发布/下架的对象级权限。不替代 check_edit_permission。

        放行：超管、管理层身份（privileged）、创建人、与创建人有启用工作组交集的人。
        创建人为空，或双方没有启用中的工作组交集时，工作组这一条不成立。
        user_wg_ids 由调用方按当前用户算一次；obj 的创建人工作组应预取为启用组。

        Raises: PermissionDenied
        """
        user = self.request.user
        if user.is_superuser or privileged:
            return

        owner = self._resolve_owner(obj)
        if owner and owner == user:
            return
        if owner and user_wg_ids:
            owner_wg_ids = {wg.pk for wg in owner.work_groups.all() if wg.is_active}
            if user_wg_ids.intersection(owner_wg_ids):
                return

        raise PermissionDenied("仅创建人、同工作组成员或管理层可发布/下架此材料。")


class MaterialManagementAccessMixin(MaterialAccessMixin):
    """管理层身份标识。不被视图继承。

    Admin 把允许跨归属发布/下架的角色组配到 module_code='material.management'。
    角色组留空时 fail-closed，仅超管被 user_has_access 判为真。
    """

    module_code = 'material.management'
    module_name = '材料成品库-管理层'
    module_description = (
        '材料管理层身份标识（不被视图继承）。仅判定「可跨归属批量发布/下架」身份。'
    )
    module_notes = """
【视图】无（0 个视图继承）—— 纯身份标识 mixin

【非视图消费点】
  · 唯一消费点：app_material/views/Material.py:466
    privileged = MaterialManagementAccessMixin.user_has_access(request.user)
    作为 MaterialAccessMixin.check_publish_permission(..., privileged=...) 的入参，
    决定批量发布/下架时能否跨归属操作

【覆写方法】无（仅重声明 module_code / module_name / module_description / module_notes）

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 空 → fail-closed，仅超管的 user_has_access 为真
  L4=开（死配置：本 mixin 从不被实例化）  L5=关  所有者隔离=关  edit_mode=owner

【注意】
  · 🔴 当前 role_groups 为空 → 除超管外无人被判定为管理层，
    批量发布/下架对非超管一律 PermissionDenied。要启用需在 Admin 配角色组
  · 不要把本 code 的角色组配成 material 的角色组 —— 语义是「跨归属发布权限」，
    不是「材料模块准入」（那是 material 的 role_groups）
  · L4=True 是死配置：本 mixin 无视图继承，从不被实例化
"""


class MaterialFormErrorMixin:
    """把表单/表单集错误汇总成一条 message 回显。

    录入页的物性明细是 inline formset，其错误（如「最小值不能大于最大值」）落在
    子表单的 non_field_errors 上。模板只逐行渲染 value/test_config 的字段错误，
    不会渲染 `__all__`，因此这类错误必须经 messages 才能让用户看到 —— 否则表单
    静默弹回，用户不知道哪里填错了。

    新增页与编辑页都必须挂上：只在编辑页挂会让新增页的校验失败无声无息。
    """

    def _build_error_message(self, form, formset=None):
        """构建详细的字段错误信息"""
        lines = ['<strong>保存失败，请修正以下问题：</strong>']

        for field_name, errs in form.errors.items():
            label = form[field_name].label if field_name != '__all__' and field_name in form.fields else field_name
            for e in errs:
                lines.append(f'• {label}: {e}')

        if formset:
            for i, sf in enumerate(formset):
                if not sf.errors:
                    continue
                for field_name, errs in sf.errors.items():
                    if field_name == '__all__':
                        for e in errs:
                            lines.append(f'• 第{i+1}行: {e}')
                    else:
                        label = sf[field_name].label if field_name in sf.fields else field_name
                        for e in errs:
                            lines.append(f'• 第{i+1}行 {label}: {e}')

        return mark_safe('<br>'.join(lines))

    def form_invalid(self, form):
        """主表单自身校验失败时也要给出提示，否则同样是静默弹回。"""
        messages.error(self.request, self._build_error_message(form))
        return super().form_invalid(form)
