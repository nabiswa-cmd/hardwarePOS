import json
import os
import subprocess

from django.conf import settings
from django.db import connection
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from sales import printing
from sales.models import ReceiptPrintJob
from tills.models import Till

from . import audit
from . import receipt_agent
from .decorators import perm_required
from .device_views import clean_printer_names
from .http import client_ip, login_required_json
from .models import ReceiptAgentDevice, ReceiptSettings, ShopSettings

AREAS = {
    "pos": "OPEN POS / CASHIER",
    "manager": "MANAGER LOGIN",
    "receiving": "STOCK RECEIVING",
}


def home(request):
    return redirect("app", mode="manager")


@ensure_csrf_cookie
@require_GET
def app(request, mode):
    if mode not in AREAS:
        raise Http404
    shop = ShopSettings.load()
    return render(request, "core/app.html", {
        "mode": mode,
        "area_title": AREAS[mode],
        "shop_name": shop.shop_name,
        "biometric": settings.BIOMETRIC_ENABLED,
    })


@require_GET
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"ok": True})


def _available_local_printers():
    if os.name != "nt":
        return [], "Printer discovery is available on the Windows POS computer."

    command = (
        "$ErrorActionPreference='Stop'; "
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding; "
        "$p=Get-Printer -ErrorAction SilentlyContinue; "
        "if (!$p) {$p=Get-CimInstance Win32_Printer -ErrorAction SilentlyContinue}; "
        "if ($p) {$p | ForEach-Object {$_.Name}}"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return [], "Listing installed printers timed out. Check the Windows print service and try again."
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = str(getattr(exc, "stderr", "") or "").strip()
        message = f"Could not list installed printers: {detail[:240]}" if detail else "Could not list installed printers."
        return [], message

    names = {line.strip().lstrip("\ufeff") for line in result.stdout.splitlines() if line.strip()}
    names = {name for name in names if len(name) <= 120}
    return sorted(names, key=str.casefold), ""


@require_http_methods(["GET", "POST"])
@perm_required("settings.manage")
def printer_settings(request):
    printers, discovery_error = _available_local_printers()
    receipt_settings = ReceiptSettings.load()
    environment_printer = os.environ.get("WINESPOS_RECEIPT_PRINTER", "").strip()
    selected_printer = receipt_settings.printer_name.strip() or environment_printer
    error = ""
    saved = False

    tills = list(Till.objects.filter(active=True))

    if request.method == "POST" and request.POST.get("form") == "tills":
        chosen = set(request.POST.getlist("server_printing"))
        for till in tills:
            wanted = str(till.pk) in chosen
            if till.server_printing != wanted:
                till.server_printing = wanted
                till.save(update_fields=["server_printing"])
                audit.record(
                    "settings.till_print_mode_changed", actor=request.user, object_type="till",
                    object_ref=till.number, previous={"server_printing": not wanted},
                    new={"server_printing": wanted}, ip=client_ip(request),
                )
        saved = True
    elif request.method == "POST":
        requested_printer = request.POST.get("printer_name", "").strip()
        if not discovery_error and requested_printer and requested_printer not in printers:
            error = "Choose one of the printers detected on this computer."
        elif not discovery_error:
            previous_printer = receipt_settings.printer_name.strip()
            receipt_settings.printer_name = requested_printer
            receipt_settings.save(update_fields=["printer_name"])
            if previous_printer != requested_printer:
                audit.record(
                    "settings.receipt_printer_changed",
                    actor=request.user,
                    object_type="receipt_settings",
                    object_ref="1",
                    previous={"printer_name": previous_printer},
                    new={"printer_name": requested_printer},
                    ip=client_ip(request),
                )
            selected_printer = requested_printer or environment_printer
            saved = True

    response = render(request, "core/printer_settings.html", {
        "tills": tills,
        "printers": printers,
        "selected_printer": selected_printer,
        "environment_printer": environment_printer,
        "discovery_error": discovery_error,
        "error": error,
        "saved": saved,
    })
    response["Cache-Control"] = "no-store"
    return response


@require_GET
@login_required_json
def receipt_printer(request):
    configured = ReceiptSettings.load().printer_name.strip()
    shared_agent = False
    agent_online = False
    if request.headers.get("X-WinesPOS-Client") == "desktop":
        till_number = request.session.get("pos_till")
        if till_number:
            local_device = (ReceiptAgentDevice.objects.filter(
                tills__number=till_number,
                active=True,
                printer_type=ReceiptAgentDevice.PRINTER_RECEIPT,
            ).exclude(printer_name="").first())
            if local_device:
                configured = local_device.printer_name
                shared_agent = True
                agent_online = receipt_agent.device_is_online(local_device)
    response = JsonResponse({
        "ok": True,
        "printer_name": configured or os.environ.get("WINESPOS_RECEIPT_PRINTER", "").strip(),
        "shared_agent": shared_agent,
        "agent_online": agent_online,
    })
    response["Cache-Control"] = "no-store"
    return response


def _receipt_agent_authorized(request):
    if not request.is_secure():
        return JsonResponse({"ok": False, "error": "Receipt-agent requests require HTTPS."}, status=400)
    if not receipt_agent.request_is_authorized(request):
        return JsonResponse({"ok": False, "error": "Printer agent authentication failed."}, status=401)
    return receipt_agent.device_for_request(request)


@csrf_exempt
@require_POST
def receipt_agent_claim(request):
    device = _receipt_agent_authorized(request)
    if isinstance(device, JsonResponse):
        return device

    if device:
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({"ok": False, "error": "Invalid device status."}, status=400)
        try:
            printers = clean_printer_names(data.get("printers", []))
        except ValueError as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        device.available_printers = printers
        device.last_seen = timezone.now()
        device.save(update_fields=["available_printers", "last_seen", "updated_at"])
        device_till_ids = list(device.tills.values_list("pk", flat=True)) if device else None
        if (not device_till_ids or device.printer_type != ReceiptAgentDevice.PRINTER_RECEIPT
                or not device.printer_name or device.printer_name not in printers):
            return JsonResponse({"ok": True, "job": None})
    else:
        device_till_ids = None

    job_id = printing.claim_receipt_print_job(
        target=ReceiptPrintJob.LOCAL_AGENT,
        till_ids=device_till_ids,
    )
    if job_id is None:
        return JsonResponse({"ok": True, "job": None})
    job = ReceiptPrintJob.objects.only("id", "kind", "payload").get(pk=job_id)
    job_data = {"id": job.pk, "kind": job.kind, "payload": job.payload}
    if device:
        job_data["printer_name"] = device.printer_name
    return JsonResponse({"ok": True, "job": job_data})


@csrf_exempt
@require_POST
def receipt_agent_finish(request, job_id):
    device = _receipt_agent_authorized(request)
    if isinstance(device, JsonResponse):
        return device
    device_till_ids = list(device.tills.values_list("pk", flat=True)) if device else None
    if device and not device_till_ids:
        return JsonResponse({"ok": False, "error": "Assign this printer agent to at least one till before finishing jobs."}, status=409)
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid JSON."}, status=400)
    if not isinstance(data, dict) or not isinstance(data.get("error", ""), str):
        return JsonResponse({"ok": False, "error": "Invalid print result."}, status=400)

    if len(data.get("error", "")) > 1000:
        return JsonResponse({"ok": False, "error": "Print error is too long."}, status=400)
    updated = printing.finish_receipt_print_job(
        job_id,
        error=data.get("error", ""),
        target=ReceiptPrintJob.LOCAL_AGENT,
        till_ids=device_till_ids,
    )
    if not updated:
        return JsonResponse({"ok": False, "error": "This print job is no longer in progress."}, status=409)
    return JsonResponse({"ok": True})


@require_GET
def offline(request):
    return render(request, "core/offline.html")


@require_GET
def manifest(request):
    return render(request, "core/manifest.webmanifest", content_type="application/manifest+json")


@require_GET
def service_worker(request):
    response = render(request, "core/service-worker.js", content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


@require_http_methods(["GET", "POST"])
@perm_required("settings.manage")
def interface_settings(request):
    """Manage business mode, liquid selling and remote authorization settings."""
    shop = ShopSettings.load()
    error = ""
    saved = False
    if request.method == "POST":
        email = request.POST.get("remote_approval_email", "").strip()
        business_type = request.POST.get("business_type", shop.business_type)
        partial_liquid_selling_enabled = (
            request.POST.get("partial_liquid_selling_enabled") == "on"
            if "business_type" in request.POST else shop.partial_liquid_selling_enabled
        )
        from django.core.validators import validate_email
        from django.core.exceptions import ValidationError
        try:
            if email:
                validate_email(email)
        except ValidationError:
            error = "Enter a valid manager email address."
        if business_type not in (ShopSettings.BUSINESS_WINES, ShopSettings.BUSINESS_HARDWARE):
            error = "Choose Wines & Spirits or Hardware shop."
        if error:
            shop.remote_approval_email = email
            if business_type in (ShopSettings.BUSINESS_WINES, ShopSettings.BUSINESS_HARDWARE):
                shop.business_type = business_type
            shop.partial_liquid_selling_enabled = partial_liquid_selling_enabled
        else:
            shop.remote_approval_email = email
            shop.business_type = business_type
            shop.partial_liquid_selling_enabled = partial_liquid_selling_enabled
            shop.save(update_fields=["remote_approval_email", "business_type", "partial_liquid_selling_enabled"])
            saved = True
    return render(request, "core/interface_settings.html", {
        "shop": shop, "saved": saved, "error": error,
    })


@require_GET
def latest_desktop_update(request):
    """
    Return the latest published desktop release.
    Only managers can access update information.
    """

    from pathlib import Path

    if not request.user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": "Authentication required."},
            status=401,
        )

    if not getattr(request.user, "is_manager", False):
        return JsonResponse(
            {"ok": False, "error": "Manager access required."},
            status=403,
        )

    manifest_path = Path(settings.BASE_DIR) / "updates" / "latest.json"

    if not manifest_path.is_file():
        return JsonResponse({
            "ok": True,
            "update_available": False,
            "message": "No desktop release has been published.",
        })

    try:
        with manifest_path.open("r", encoding="utf-8") as manifest_file:
            release = json.load(manifest_file)

        version = str(release.get("version", "")).strip()
        installer_url = str(release.get("installer_url", "")).strip()
        sha256 = str(release.get("sha256", "")).strip().lower()

        import re
        from urllib.parse import urlparse

        parsed_url = urlparse(installer_url)

        if (
            not version
            or parsed_url.scheme != "https"
            or parsed_url.hostname != "k8systems.duckdns.org"
            or not re.fullmatch(r"[a-f0-9]{64}", sha256)
        ):
            raise ValueError("Invalid release manifest.")

        return JsonResponse({
            "ok": True,
            "update_available": True,
            "version": version,
            "installer_url": installer_url,
            "sha256": sha256,
            "release_notes": str(release.get("release_notes", "")),
            "mandatory": bool(release.get("mandatory", False)),
        })

    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return JsonResponse(
            {"ok": False, "error": "The release information is invalid or unavailable."},
            status=500,
        )

