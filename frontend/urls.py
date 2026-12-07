from django.urls import path

from . import views

app_name = "frontend"

urlpatterns = [
    path("", views.HomePageView.as_view(), name="home"),
    path("login/", views.LoginPageView.as_view(), name="login"),
    path("register/", views.RegisterPageView.as_view(), name="register"),
    path("dashboard/", views.DashboardPageView.as_view(), name="dashboard"),
    path("tickets/", views.TicketListPageView.as_view(), name="tickets"),
    path("tickets/new/", views.TicketCreatePageView.as_view(), name="ticket_new"),
    path("tickets/<int:ticket_id>/", views.TicketPageView.as_view(), name="ticket"),
    path("assistant/", views.AssistantPageView.as_view(), name="assistant"),
]
