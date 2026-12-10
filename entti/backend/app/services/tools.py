"""Selected intubation tools, compatible with legacy single-string answers."""
def selected_tools(value):
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return list(dict.fromkeys(v for v in values if isinstance(v, str) and v))


def case_tools(case):
    answers = case.form_json or {}
    return selected_tools(answers['tool'] if 'tool' in answers else case.tool)
