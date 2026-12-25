from django.urls import path
from .views.FinishedBomSync import FinishedBomSyncView
from .views.Material import *
from .views.MaterialTds import *
from .views.MaterialType import *
from .views.Scenario import *
from .views.TestConfig import *
from .views.TestConfigPackage import *
from .views.Characteristic import *
from .views.MetricCategory import *
from common_utils.views import MaterialAutocompleteView

urlpatterns = [

    # 成品 BOM 发布 / 下架。独立页面，不进材料库列表。
    path('finished-bom-sync/', FinishedBomSyncView.as_view(), name='finished_bom_sync'),

    # 1. 材料库 (Material)
    path('materials/', MaterialListView.as_view(), name='material_list'),
    path('materials/add/', MaterialCreateView.as_view(), name='material_add'),
    # 「导入数据」：新增页走 prepare（写 session 预填），编辑页走 <pk>/import（事务内替换）
    path('materials/import/prepare/', MaterialImportPrepareView.as_view(), name='material_import_prepare'),
    path('materials/<int:pk>/', MaterialDetailView.as_view(), name='material_detail'),
    path('materials/<int:pk>/edit/', MaterialUpdateView.as_view(), name='material_edit'),
    path('materials/<int:pk>/import/', MaterialImportFromView.as_view(), name='material_import'),
    path('materials/<int:pk>/export-tds/', MaterialTdsExportView.as_view(), name='material_export_tds'),

    # 【新增】批量发布/下架
    path('materials/bulk-publish/', MaterialBulkPublishView.as_view(), name='material_bulk_publish'),

    # 异步搜索 API (用于 TomSelect)
    path('api/search/', MaterialAutocompleteView.as_view(), name='material_api_search'),

    # 2. 材料特征属性 (MaterialCharacteristic)
    path('characteristics/', CharacteristicListView.as_view(), name='characteristic_list'),
    path('characteristics/add/', CharacteristicCreateView.as_view(), name='characteristic_add'),
    path('characteristics/<int:pk>/edit/', CharacteristicUpdateView.as_view(), name='characteristic_edit'),

    # 3. 材料类型 (MaterialType)
    path('types/', MaterialTypeListView.as_view(), name='type_list'),
    path('types/add/', MaterialTypeCreateView.as_view(), name='type_add'),
    path('types/<int:pk>/edit/', MaterialTypeUpdateView.as_view(), name='type_edit'),

    # 4. 应用场景 (ApplicationScenario)
    path('scenarios/', ScenarioListView.as_view(), name='scenario_list'),
    path('scenarios/add/', ScenarioCreateView.as_view(), name='scenario_add'),
    path('scenarios/<int:pk>/edit/', ScenarioUpdateView.as_view(), name='scenario_edit'),

    # 5. 测试标准配置 (TestConfig)
    path('test-configs/', TestConfigListView.as_view(), name='test_config_list'),
    path('test-configs/add/', TestConfigCreateView.as_view(), name='test_config_add'),
    path('test-configs/<int:pk>/edit/', TestConfigUpdateView.as_view(), name='test_config_edit'),

    # 5.1 测试组合包 (TestConfigPackage)
    path('test-config-packages/', TestConfigPackageListView.as_view(), name='test_config_package_list'),
    path('test-config-packages/add/', TestConfigPackageCreateView.as_view(), name='test_config_package_add'),
    path('test-config-packages/<int:pk>/edit/', TestConfigPackageUpdateView.as_view(), name='test_config_package_edit'),
    path('test-config-packages/<int:pk>/delete/', TestConfigPackageDeleteView.as_view(), name='test_config_package_delete'),

    # 6. 测试分类 (MetricCategory)
    path('metric-categories/', MetricCategoryListView.as_view(), name='metric_category_list'),
    path('metric-categories/add/', MetricCategoryCreateView.as_view(), name='metric_category_add'),
    path('metric-categories/<int:pk>/edit/', MetricCategoryUpdateView.as_view(), name='metric_category_edit'),

]
