"""Sequential-run budget reservations; unknown request outcomes retain their reserve."""
import json
import math
from pathlib import Path
from types import SimpleNamespace


class BudgetExceeded(RuntimeError):
    pass


class BudgetedClient:
    def __init__(self, client, path, limit=5):
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError("Budget must be a positive finite amount")
        self.client, self.path, self.limit = client, Path(path), limit
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {"spent": 0, "held": 0, "calls": []}
        self.messages = SimpleNamespace(create=self.create)

    def save(self):
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.state, indent=2)+'\n')
        temporary.replace(self.path)

    async def create(self, **kwargs):
        if kwargs['model'] != 'claude-sonnet-5-5':
            raise ValueError('Budget rates verified only for claude-sonnet-5-5')
        fields = {k:v for k,v in kwargs.items() if k in ('model','messages','system','tools','tool_choice','thinking')}
        counted = await self.client.messages.count_tokens(**fields)
        # Conservative input price covers cache writes; extra token margin covers counting variance.
        reserve = ((counted.input_tokens * 1.2 + 1024)*4 + kwargs['max_tokens']*10)/1_000_000
        if self.state['spent'] + self.state['held'] + reserve > self.limit:
            raise BudgetExceeded('Insufficient budget for the next bounded request')
        self.state['held'] += reserve
        self.save()
        # If the request fails, its reserve stays held: do not assume it was unbilled.
        response = await self.client.messages.create(**kwargs)
        usage = response.usage
        actual = ((usage.input_tokens + getattr(usage,'cache_read_input_tokens',0))*2
                  + getattr(usage,'cache_creation_input_tokens',0)*4 + usage.output_tokens*10)/1_000_000
        self.state['held'] -= reserve
        self.state['spent'] += actual
        self.state['calls'].append({'input':usage.input_tokens,'output':usage.output_tokens,
            'cache_read':getattr(usage,'cache_read_input_tokens',0),
            'cache_write':getattr(usage,'cache_creation_input_tokens',0), 'conservative_cost':actual})
        self.save()
        return response
