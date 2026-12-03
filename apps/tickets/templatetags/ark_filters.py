from django import template

register = template.Library()


@register.simple_tag
def multi_select_label(options, selected, label_all):
    """Texto do botão do filtro de seleção múltipla.

    Nenhuma opção marcada -> label_all; uma -> rótulo dela; várias -> "N selecionados".
    Conta só valores que existem nas opções, igual ao que o ark.js faz com os checkboxes.
    """
    selected_set = {str(v) for v in (selected or [])}
    checked = [label for value, label in (options or []) if str(value) in selected_set]
    if not checked:
        return label_all
    if len(checked) == 1:
        return checked[0]
    return f"{len(checked)} selecionados"
