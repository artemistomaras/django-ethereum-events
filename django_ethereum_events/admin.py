from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib import admin
from solo.admin import SingletonModelAdmin

from .forms import MonitoredEventEditForm, MonitoredEventForm
from .models import Daemon, FailedEventLog, MonitoredEvent

if TYPE_CHECKING:
    from django import forms
    from django.http import HttpRequest

    _MonitoredEventModelAdmin = admin.ModelAdmin[MonitoredEvent]
    _FailedEventLogModelAdmin = admin.ModelAdmin[FailedEventLog]
else:
    _MonitoredEventModelAdmin = admin.ModelAdmin
    _FailedEventLogModelAdmin = admin.ModelAdmin

admin.site.register(Daemon, SingletonModelAdmin)


class MonitoredEventAdmin(_MonitoredEventModelAdmin):
    list_display = ["id", "name", "contract_address", "topic", "event_receiver", "monitored_from"]
    list_filter = ["contract_address"]
    search_fields = ["name", "contract_address"]

    form = MonitoredEventEditForm
    add_form = MonitoredEventForm

    def get_form(
        self,
        request: HttpRequest,
        obj: MonitoredEvent | None = None,
        change: bool = False,
        **kwargs: Any,
    ) -> type[forms.ModelForm[MonitoredEvent]]:
        defaults: dict[str, Any] = {}
        if obj is None:
            defaults["form"] = self.add_form
        defaults.update(kwargs)
        return super().get_form(request, obj, change=change, **defaults)


admin.site.register(MonitoredEvent, MonitoredEventAdmin)


class FailedEventLogAdmin(_FailedEventLogModelAdmin):
    list_display = [
        "id",
        "event",
        "block_number",
        "log_index",
        "address",
        "transaction_hash",
        "created",
    ]
    list_filter = ["address"]
    search_fields = ["event"]


admin.site.register(FailedEventLog, FailedEventLogAdmin)
