from django.urls import path

from . import views

app_name = 'employees'

urlpatterns = [
    path('', views.who_view, name='who'),
    path('all/', views.employee_list_view, name='list'),
]
