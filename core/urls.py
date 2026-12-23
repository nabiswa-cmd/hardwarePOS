
from django.urls import path

from . import device_views
from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("health/", views.health, name="health"),

    # Receipt printing
    path("api/receipt/printer/", views.receipt_printer, name="receipt-printer"),
    path("app/settings/printer/", views.printer_settings, name="printer-settings"),

    # Interface settings
    path("manage/interface-settings/", views.interface_settings, name="interface-settings"),

    # Receipt agent
    path("api/receipt-agent/pair/", device_views.receipt_agent_pair, name="receipt-agent-pair"),
    path("api/receipt-agent/claim/", views.receipt_agent_claim, name="receipt-agent-claim"),
    path(
        "api/receipt-agent/jobs/<int:job_id>/finish/",
        views.receipt_agent_finish,
        name="receipt-agent-finish",
    ),

    # Offline/PWA
    path("offline/", views.offline, name="offline"),
    path("manifest.webmanifest", views.manifest, name="pwa-manifest"),
    path("service-worker.js", views.service_worker, name="service-worker"),

    # Desktop application
    path("app/<str:mode>/", views.app, name="app"),

    # Phone scanner
    path("phone/connect/", device_views.phone_connect, name="phone-connect"),
    path("api/phone-scanner/scan/", device_views.phone_scanner_scan, name="phone-scanner-scan"),

    # Devices
    path("manage/devices/", device_views.receipt_devices, name="receipt-devices"),

    # Desktop application updates
    path("api/updates/latest/", views.latest_desktop_update, name="latest-desktop-update"),
]
