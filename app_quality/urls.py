from django.urls import path

from app_quality.views import (
    QualityStandardCompareView, QualityStandardCreateView, QualityStandardDeleteDraftView,
    QualityStandardDetailView, QualityStandardEditView, QualityStandardListView,
    QualityStandardMaterialView, QualityStandardPrintView,
)

urlpatterns = [
    path('materials/', QualityStandardListView.as_view(), name='quality_standard_list'),
    path('materials/add/', QualityStandardCreateView.as_view(), name='quality_standard_add'),
    path('materials/<int:material_pk>/', QualityStandardMaterialView.as_view(), name='quality_standard_material'),
    path('materials/<int:material_pk>/standards/<int:pk>/', QualityStandardDetailView.as_view(), name='quality_standard_detail'),
    path('materials/<int:material_pk>/standards/<int:pk>/print/', QualityStandardPrintView.as_view(), name='quality_standard_print'),
    path('materials/<int:material_pk>/standards/<int:pk>/edit/', QualityStandardEditView.as_view(), name='quality_standard_edit'),
    path('materials/<int:material_pk>/standards/<int:pk>/delete-draft/', QualityStandardDeleteDraftView.as_view(), name='quality_standard_delete_draft'),
    path('materials/<int:material_pk>/standards/<int:pk>/compare/', QualityStandardCompareView.as_view(), name='quality_standard_compare'),
]
