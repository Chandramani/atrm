"""Sequential-run budget reservations; unknown request outcomes retain their reserve."""
import json
import math
from pathlib import Path
from types import SimpleNamespace


class BudgetExceeded(RuntimeError):
    pass


# Dollars per million tokens: (input held back before a request, input charged after it, output).
# The held rate is set above the published price so the guard errs towards stopping early.
RATES = {'claude-sonnet-5-5': (4, 2, 10)}


class BudgetedClient:
    def __init__(self, client, path, limit=5, rates=None):
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError("Budget must be a positive finite amount")
        self.client, self.path, self.limit = client, Path(path), limit
        # A model with no rate is refused, not guessed at. A rate given as (input, output) is used
        # both to hold back and to charge.
        self.rates = dict(RATES, **{model: (r[0], r[0], r[1]) if len(r) == 2 else tuple(r) for model, r in (rates or {}).items()})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {"spent": 0, "held": 0, "calls": []}
        self.messages = SimpleNamespace(create=self.create)

    def save(self):
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.state, indent=2)+'\n')
        temporary.replace(self.path)

    async def create(self, **kwargs):
        if kwargs['model'] not in self.rates:
            raise ValueError(f"No budget rate for {kwargs['model']}: pass one with --rate INPUT,OUTPUT")
        price_in, charged_in, price_out = self.rates[kwargs['model']]
        fields = {k:v for k,v in kwargs.items() if k in ('model','messages','system','tools','tool_choice','thinking')}
        if hasattr(self.client.messages, 'count_tokens'):
            tokens = (await self.client.messages.count_tokens(**fields)).input_tokens
        else:  # a provider with no counting call: two characters a token overstates ordinary text
            tokens = len(json.dumps(fields, ensure_ascii=False, default=str)) / 2
        # Conservative input price covers cache writes; extra token margin covers counting variance.
        reserve = ((tokens * 1.2 + 1024)*price_in + kwargs['max_tokens']*price_out)/1_000_000
        if self.state['spent'] + self.state['held'] + reserve > self.limit:
            raise BudgetExceeded('Insufficient budget for the next bounded request')
        self.state['held'] += reserve
        self.save()
        # If the request fails, its reserve stays held: do not assume it was unbilled.
        response = await self.client.messages.create(**kwargs)
        usage = response.usage
        # Cached input is charged here at the full input rate, and a cache write at the held rate.
        actual = ((usage.input_tokens + getattr(usage,'cache_read_input_tokens',0))*charged_in
                  + getattr(usage,'cache_creation_input_tokens',0)*price_in + usage.output_tokens*price_out)/1_000_000
        self.state['held'] -= reserve
        self.state['spent'] += actual
        self.state['calls'].append({'input':usage.input_tokens,'output':usage.output_tokens,
            'cache_read':getattr(usage,'cache_read_input_tokens',0),
            'cache_write':getattr(usage,'cache_creation_input_tokens',0), 'conservative_cost':actual})
        self.save()
        return response
