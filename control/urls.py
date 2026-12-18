from django.urls import path

from control import views

app_name = "control"

urlpatterns = [
    path("", views.signup, name="signup"),
    path("sent/", views.signup_sent, name="signup_sent"),
    path("verify/<str:token>/", views.verify, name="verify"),
    path("workspace/<str:token>/", views.status, name="status"),
    path("workspace/<str:token>/status.json", views.status_json, name="status_json"),
    path("workspace/<str:token>/checkout/", views.checkout, name="checkout"),
    path("billing/webhook/", views.paystack_webhook, name="paystack_webhook"),
]
