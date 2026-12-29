"""Sync the registration form and its validation to the running identity service. Safe to repeat.

The prompts and policy live once, in bootstrap.py; this reads them from a copy:
docker cp deploy/authentik/bootstrap.py <authentik-server>:/tmp/bootstrap.py
docker exec -i <authentik-server> ak shell < deploy/authentik/enrollment.py
"""
from pathlib import Path

from authentik.policies.expression.models import ExpressionPolicy
from authentik.stages.prompt.models import Prompt, PromptStage

source = Path('/tmp/bootstrap.py').read_text()
start = source.index('ENROLLMENT_PROMPTS = [')
end = source.index("'''", source.index("ENROLLMENT_POLICY = '''") + len("ENROLLMENT_POLICY = '''")) + 3
spec = {}
exec(source[start:end], spec)

prompts = []
for order, (field, label, kind, hint) in enumerate(spec['ENROLLMENT_PROMPTS']):
    prompt, _ = Prompt.objects.update_or_create(name='portal-' + field, defaults={
        'field_key': field, 'label': label, 'type': kind, 'required': True,
        'order': order, 'placeholder': '', 'sub_text': hint})
    prompts.append(prompt)
PromptStage.objects.get(name='portal-enrollment-prompt').fields.set(prompts)
ExpressionPolicy.objects.filter(name='portal-enrollment-validation').update(expression=spec['ENROLLMENT_POLICY'])
print('Registration form synced: ' + ', '.join(p.field_key for p in prompts))
