from django.urls import path
from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register_view, name='register'),
    path('logout/', views.logout_view, name='logout'),
    path('session/new/', views.new_session, name='new_session'),
    path('session/<int:session_id>/', views.load_session, name='load_session'),
    path('session/<int:session_id>/delete/', views.delete_session, name='delete_session'),
    path('session/<int:session_id>/rename/', views.rename_session, name='rename_session'),
    path('api/models/', views.get_models, name='get_models'),   # new
    path('api/upload/', views.upload_attachment, name='upload_attachment'),
    path('api/generate-file/', views.generate_file, name='generate_file'),
]
