from django.urls import path
from .views import (
    ResearchProjectListView,
    ResearchProjectCreateView,
    ResearchProjectUpdateView,
    ResearchProjectDetailView,
    ResearchProjectFileView,
    ResearchProjectNodeUpdateView,
    ResearchNodeFailedView,
)
from .views_process import (
    ResearchFormulaProcessView,
    ResearchFormulaPrepareView,
    ResearchFormulaMeanWritebackView,
    ResearchFormulaTestReturnView,
)
from app_form_management.views import ResearchFormListView

urlpatterns = [
    path('list/', ResearchProjectListView.as_view(), name='basic_research_list'),
    path('create/', ResearchProjectCreateView.as_view(), name='basic_research_create'),
    path('<int:pk>/', ResearchProjectDetailView.as_view(), name='basic_research_detail'),
    path('<int:pk>/forms/', ResearchFormListView.as_view(), name='basic_research_form_list'),
    path('<int:pk>/files/', ResearchProjectFileView.as_view(), name='basic_research_file_list'),
    path('<int:pk>/edit/', ResearchProjectUpdateView.as_view(), name='basic_research_edit'),
    path('<int:pk>/formula-process/', ResearchFormulaProcessView.as_view(), name='basic_research_formula_process'),
    path('<int:pk>/formula-process/prepare/', ResearchFormulaPrepareView.as_view(), name='basic_research_formula_prepare'),
    path('<int:pk>/formula-process/mean-writeback/<str:formula_code>/', ResearchFormulaMeanWritebackView.as_view(), name='basic_research_formula_mean_writeback'),
    path('<int:pk>/formula-process/test-return/<int:formula_pk>/<int:order_pk>/', ResearchFormulaTestReturnView.as_view(), name='basic_research_formula_test_return'),

    path('node/<int:pk>/update/', ResearchProjectNodeUpdateView.as_view(), name='basic_research_node_update'),
    path('node/<int:pk>/failed/', ResearchNodeFailedView.as_view(), name='basic_research_node_failed'),
]
