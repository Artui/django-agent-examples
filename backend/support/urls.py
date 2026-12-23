from __future__ import annotations

from django.urls import path

from support.views import start, stop, support

urlpatterns = [
    path("", support, name="support"),
    path("start/<int:pk>/", start, name="support-start"),
    path("stop/", stop, name="support-stop"),
]
