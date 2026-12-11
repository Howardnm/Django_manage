"""
URL configuration for Django_manage project.
"""
from django.contrib import admin
from django.urls import path, include
from django.shortcuts import render
from debug_toolbar.toolbar import debug_toolbar_urls

from Django_manage.admin_order import install_admin_app_order

# 自定义 Admin 站点标题与首页分组顺序
admin.site.site_header = "项目管理系统后台"
admin.site.site_title = "项目管理系统"
admin.site.index_title = "欢迎使用项目管理系统"
install_admin_app_order(admin.site)

def permission_denied_view(request):
    return render(request, 'permission_denied.html', status=403)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('app_panel.urls')),
    path('api/catalog/v1/', include('app_catalog.urls')),
    path('project/', include('app_project.urls')),
    path('workflow/', include('app_workflow.urls')), # 【新增】工作流中心
    path('research/', include('app_basic_research.urls')),
    path('user/', include('app_user.urls')),
    path('repository/', include('app_repository.urls')),
    path('material/', include('app_material.urls')),
    path('quality/', include('app_quality.urls')),
    path('raw-material/', include('app_raw_material.urls')),
    path('process/', include('app_process.urls')),
    path('formula/', include('app_formula.urls')),
    path('forms/', include('app_form_management.urls')),
    path('common/', include('common_utils.urls')),
    path('notifications/', include('app_notification.urls')),
    
    # SAP BOM。会话登录，不走对外令牌。
    path('api/sap/', include('app_sap_services.api.urls')),

    # 成品 BOM 发布页的本地数据。SAP 读写仍走上面的接口。
    path('api/material/', include('app_material.api.urls')),

    # 试验排产模块
    path('trial-production/', include('app_trial_production.urls')),

    # 配色中心
    path('color-center/', include('app_color_center.urls')),

    # 材料测试中心
    path('material-testing/', include('app_material_testing.urls')),

    # 模具注塑中心
    path('mold-injection/', include('app_mold_injection.urls')),

    # 附件管理模块（统一上传/下载/删除）
    path('attachment/', include('app_attachment.urls')),

    path('permission-denied/', permission_denied_view, name='permission_denied'),
] + debug_toolbar_urls()
