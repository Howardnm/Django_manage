from django.urls import path
from .views import (
    ResearchProjectListView,
    ResearchProjectCreateView,
    ResearchProjectUpdateView,
    ResearchProjectDetailView,
    ResearchProjectNodeUpdateView,
    ResearchNodeFailedView,
)
from .views_config import (
    ResearchCategoryListView,
    ResearchCategoryCreateView,
    ResearchCategoryUpdateView,
    ResearchCategoryDeleteView,
)
from .views_process import (
    ResearchFormulaProcessView,
    ResearchFormulaPrepareView,
    ResearchFormulaMeanWritebackView,
    ResearchFormulaTestReturnView,
)

urlpatterns = [
    path('list/', ResearchProjectListView.as_view(), name='basic_research_list'),
    path('create/', ResearchProjectCreateView.as_view(), name='basic_research_create'),
    path('<int:pk>/', ResearchProjectDetailView.as_view(), name='basic_research_detail'),
    path('<int:pk>/edit/', ResearchProjectUpdateView.as_view(), name='basic_research_edit'),
    path('<int:pk>/formula-process/', ResearchFormulaProcessView.as_view(), name='basic_research_formula_process'),
    path('<int:pk>/formula-process/prepare/', ResearchFormulaPrepareView.as_view(), name='basic_research_formula_prepare'),
    path('<int:pk>/formula-process/mean-writeback/<str:formula_code>/', ResearchFormulaMeanWritebackView.as_view(), name='basic_research_formula_mean_writeback'),
    path('<int:pk>/formula-process/test-return/<int:formula_pk>/<int:order_pk>/', ResearchFormulaTestReturnView.as_view(), name='basic_research_formula_test_return'),

    path('categories/', ResearchCategoryListView.as_view(), name='basic_research_category_list'),
    path('categories/create/', ResearchCategoryCreateView.as_view(), name='basic_research_category_create'),
    path('categories/<int:pk>/edit/', ResearchCategoryUpdateView.as_view(), name='basic_research_category_edit'),
    path('categories/<int:pk>/delete/', ResearchCategoryDeleteView.as_view(), name='basic_research_category_delete'),

    path('node/<int:pk>/update/', ResearchProjectNodeUpdateView.as_view(), name='basic_research_node_update'),
    path('node/<int:pk>/failed/', ResearchNodeFailedView.as_view(), name='basic_research_node_failed'),
]
