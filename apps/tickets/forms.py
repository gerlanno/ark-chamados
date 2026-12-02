from django import forms
from django.utils import timezone

from .models import ClosureClassification, Department, Ticket


class NewTicketForm(forms.Form):
    """Formulário de abertura de novo chamado."""

    client_code = forms.CharField(label="Código Cliente", max_length=60)
    designator = forms.CharField(label="Designador", max_length=80)
    bdesk_ticket = forms.CharField(label="Ticket Bdesk", max_length=60, required=False)
    contact_email = forms.EmailField(label="E-mail")
    contact_info = forms.CharField(label="Contato", max_length=160)
    solver_department = forms.ModelChoiceField(
        label="Departamento Solucionador",
        queryset=Department.objects.filter(is_active=True),
        empty_label="Selecione um departamento...",
    )
    classification = forms.CharField(label="Classificação", max_length=200)
    priority = forms.ChoiceField(label="Prioridade", choices=Ticket.Priority.choices)
    subject = forms.CharField(label="Assunto", max_length=200)
    description = forms.CharField(label="Descrição", widget=forms.Textarea)

    def clean_client_code(self):
        return self.cleaned_data["client_code"].strip()

    def clean_designator(self):
        return self.cleaned_data["designator"].strip()

    def clean_bdesk_ticket(self):
        return (self.cleaned_data.get("bdesk_ticket") or "").strip()

    def clean_contact_email(self):
        return self.cleaned_data["contact_email"].strip().lower()

    def clean_contact_info(self):
        return self.cleaned_data["contact_info"].strip()

    def clean_classification(self):
        val = self.cleaned_data["classification"].strip()
        if not val:
            raise forms.ValidationError("Selecione a classificação do chamado.")
        return val

    def clean_subject(self):
        return self.cleaned_data["subject"].strip()

    def clean_description(self):
        return self.cleaned_data["description"].strip()


class EditTicketDetailsForm(forms.Form):
    """Formulário de edição dos dados cadastrais do chamado após abertura."""

    client_code = forms.CharField(label="Código Cliente", max_length=60)
    designator = forms.CharField(label="Designador", max_length=80)
    contact_email = forms.EmailField(label="E-mail")
    contact_info = forms.CharField(label="Contato", max_length=160)
    classification = forms.CharField(label="Classificação", max_length=200)

    def clean_client_code(self):
        return self.cleaned_data["client_code"].strip()

    def clean_designator(self):
        return self.cleaned_data["designator"].strip()

    def clean_contact_email(self):
        return self.cleaned_data["contact_email"].strip().lower()

    def clean_contact_info(self):
        return self.cleaned_data["contact_info"].strip()

    def clean_classification(self):
        return self.cleaned_data["classification"].strip()


class CloseTicketForm(forms.Form):
    """Formulário de encerramento de chamado."""

    normalization_at = forms.DateTimeField(
        label="Data de normalização",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"],
    )
    closure_classification = forms.ModelChoiceField(
        label="Classificação de encerramento",
        queryset=ClosureClassification.objects.filter(is_active=True),
    )

    def __init__(self, *args, department: Department | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        if department is not None:
            self.fields["closure_classification"].queryset = ClosureClassification.objects.filter(
                is_active=True,
                department=department,
            )

    def clean_normalization_at(self):
        dt = self.cleaned_data["normalization_at"]
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())
        return dt
