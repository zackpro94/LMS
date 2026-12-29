"""
System Settings → API Keys: super admins create and manage the keys that let
other company apps (e.g. the auction report app) register outgoing letters.

The plain key is only ever rendered in the response to the request that made
it; it is never stored, logged or put in the session.
"""
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.models import User
from django.db.models import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from .models import ApiKey, Department
from .permissions import SuperuserRequiredMixin


class ApiKeyForm(forms.ModelForm):
    class Meta:
        model = ApiKey
        fields = ('name', 'department', 'acting_user')
        labels = {
            'name': 'App name',
            'department': 'Department',
            'acting_user': 'Recorded as "created by"',
        }
        help_texts = {
            'name': 'Which app uses this key, e.g. Auction report.',
            'department': 'Letters registered with this key get this department and its reference numbers.',
            'acting_user': 'Shown as the person who registered the letter.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['name'].widget.attrs.update(
            {'class': 'form-control', 'placeholder': 'e.g. Auction report', 'maxlength': 100})
        self.fields['department'].queryset = Department.objects.order_by('name')
        self.fields['department'].widget.attrs['class'] = 'form-select'
        self.fields['acting_user'].queryset = User.objects.filter(is_active=True).order_by(
            'first_name', 'last_name', 'username')
        self.fields['acting_user'].label_from_instance = (
            lambda u: f'{u.get_full_name() or u.username} ({u.username})')
        self.fields['acting_user'].widget.attrs['class'] = 'form-select'

    def clean_name(self):
        return self.cleaned_data['name'].strip()


def _api_base_url(request):
    return request.build_absolute_uri('/').rstrip('/')


class ApiKeyListView(LoginRequiredMixin, SuperuserRequiredMixin, View):
    template_name = 'admin_dashboard/api_keys.html'

    def _render(self, request, form=None, new_key=None, new_key_obj=None, status=200):
        keys = ApiKey.objects.select_related('department', 'acting_user').order_by('-is_active', 'name')
        return render(request, self.template_name, {
            'form': form or ApiKeyForm(),
            'api_keys': keys,
            'active_count': sum(1 for k in keys if k.is_active),
            'new_key': new_key,
            'new_key_obj': new_key_obj,
            'api_base_url': _api_base_url(request),
        }, status=status)

    def get(self, request):
        return self._render(request)

    def post(self, request):
        form = ApiKeyForm(request.POST)
        if not form.is_valid():
            messages.error(request, 'Please correct the highlighted fields.')
            return self._render(request, form=form, status=400)
        api_key = form.save(commit=False)
        raw_key = api_key.set_new_key()
        api_key.save()
        messages.success(request, f'API key for "{api_key.name}" created. Copy it now: it is shown only once.')
        return self._render(request, new_key=raw_key, new_key_obj=api_key)


class ApiKeyActionView(LoginRequiredMixin, SuperuserRequiredMixin, View):
    """POST actions on one key: deactivate, activate, regenerate, delete."""

    def post(self, request, pk, action):
        api_key = get_object_or_404(ApiKey, pk=pk)
        list_url = reverse('letters:admin_api_keys')

        if action == 'deactivate':
            api_key.is_active = False
            api_key.save(update_fields=['is_active'])
            messages.success(request, f'"{api_key.name}" is turned off. Calls with its key are refused now.')
        elif action == 'activate':
            api_key.is_active = True
            api_key.save(update_fields=['is_active'])
            messages.success(request, f'"{api_key.name}" is turned on again.')
        elif action == 'regenerate':
            raw_key = api_key.set_new_key()
            api_key.save(update_fields=['prefix', 'key_hash'])
            messages.success(
                request,
                f'New key made for "{api_key.name}". The old key stopped working. Copy the new one now.')
            return ApiKeyListView()._render(request, new_key=raw_key, new_key_obj=api_key)
        elif action == 'delete':
            name = api_key.name
            try:
                api_key.delete()
            except ProtectedError:
                messages.error(request, f'"{name}" could not be deleted. Turn it off instead.')
            else:
                messages.success(request, f'"{name}" was deleted. Its key no longer works.')
        else:
            messages.error(request, 'Unknown action.')
        return redirect(list_url)
