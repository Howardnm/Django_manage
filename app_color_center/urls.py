from django.urls import path
from app_color_center.views import (
    TaskListView, ProjectListPageView, ProjectColorView, ProjectColorSaveView,
    ResearchProjectListPageView, ResearchColorView, ResearchColorSaveView,
    ColorBomPasteRecognizeView,
)

app_name = 'color_center'

urlpatterns = [
    path('', TaskListView.as_view(), name='list'),
    path('projects/', ProjectListPageView.as_view(), name='project_list'),
    path('project/<int:project_pk>/', ProjectColorView.as_view(), name='project'),
    path('project/<int:project_pk>/save/', ProjectColorSaveView.as_view(), name='project_save'),
    path('research-projects/', ResearchProjectListPageView.as_view(), name='research_project_list'),
    path('research/<int:project_pk>/', ResearchColorView.as_view(), name='research_project'),
    path('research/<int:project_pk>/save/', ResearchColorSaveView.as_view(), name='research_project_save'),
    path('api/bom-paste/', ColorBomPasteRecognizeView.as_view(), name='bom_paste'),
]
