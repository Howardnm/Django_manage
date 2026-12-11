from django.urls import path

from app_quality.views import (
    QualityFieldCreateView, QualityFieldListView, QualityFieldUpdateView,
    QualityStandardCompareView, QualityStandardCreateView, QualityStandardDeleteDraftView,
    QualityStandardDetailView, QualityStandardEditView, QualityStandardListView,
)

urlpatterns = [
    path('standards/', QualityStandardListView.as_view(), name='quality_standard_list'),
    path('standards/add/', QualityStandardCreateView.as_view(), name='quality_standard_add'),
    path('standards/<int:pk>/', QualityStandardDetailView.as_view(), name='quality_standard_detail'),
    path('standards/<int:pk>/edit/', QualityStandardEditView.as_view(), name='quality_standard_edit'),
    path('standards/<int:pk>/delete-draft/', QualityStandardDeleteDraftView.as_view(), name='quality_standard_delete_draft'),
    path('standards/<int:pk>/compare/', QualityStandardCompareView.as_view(), name='quality_standard_compare'),
    path('fields/', QualityFieldListView.as_view(), name='quality_field_list'),
    path('fields/add/', QualityFieldCreateView.as_view(), name='quality_field_add'),
    path('fields/<int:pk>/edit/', QualityFieldUpdateView.as_view(), name='quality_field_edit'),
]
