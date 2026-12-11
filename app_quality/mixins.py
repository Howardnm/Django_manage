from app_user.mixins import UnifiedAccessMixin


class QualityAccessMixin(UnifiedAccessMixin):
    """成品质量标准模块权限。与材料库的 material 权限互不代替。"""

    module_code = 'quality'
    module_name = '成品质量标准'
    module_description = '成品内部控制指标与客户控制指标。按创建人隔离。'
    user_link_fields = ['created_by']
