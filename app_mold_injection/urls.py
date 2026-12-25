from django.urls import path
from app_mold_injection.views.injection import (
    InjectionTaskListView, InjectionDetailView,
    InjectionCompleteView,
)
from app_mold_injection.views.mold import (
    MoldTypeListView, MoldTypeCreateView, MoldTypeUpdateView,
)
from app_mold_injection.views.package import (
    MoldPackageListView, MoldPackageCreateView, MoldPackageUpdateView,
    MoldPackageDeleteView,
)
app_name = 'mold_injection'

urlpatterns = [
    # Injection tasks
    path('tasks/', InjectionTaskListView.as_view(), name='task_list'),
    path('tasks/<int:pk>/', InjectionDetailView.as_view(), name='task_detail'),
    path('tasks/<int:pk>/complete/', InjectionCompleteView.as_view(), name='task_complete'),

    # Mold types
    path('molds/', MoldTypeListView.as_view(), name='mold_list'),
    path('molds/add/', MoldTypeCreateView.as_view(), name='mold_add'),
    path('molds/<int:pk>/edit/', MoldTypeUpdateView.as_view(), name='mold_edit'),

    # 注塑需求预选组合包
    path('mold-packages/', MoldPackageListView.as_view(), name='mold_package_list'),
    path('mold-packages/add/', MoldPackageCreateView.as_view(), name='mold_package_add'),
    path('mold-packages/<int:pk>/edit/', MoldPackageUpdateView.as_view(), name='mold_package_edit'),
    path('mold-packages/<int:pk>/delete/', MoldPackageDeleteView.as_view(), name='mold_package_delete'),

]
